"""Read one completed E1 capture and write a new audit JSON outside the raw tree."""
import argparse
import hashlib
import math
from collections import Counter

from PIL import Image, ImageChops

from hmr_storage import arg, paths
from role14_access import ROOT, check, lines, read, rows, trusted_file
from role14_build import Archive, inspect, write
from role14_keyframes import Diagnostics


def compare(a, before):
    """Compare the camera configuration and same-frame intrinsics, not historical RGB."""
    if not before:
        return None
    check(before.resolve() == before and before.is_relative_to(paths().raw) and before != a.p,
          'expected a different raw archive')
    cfg = read(trusted_file(before, 'mission_config.json'))
    old = {b['id']: b for b in cfg['usvs']}
    prior = {(r['usv_id'], int(r['frame_id'])): r
             for r in rows(trusted_file(before, 'GroundTruth/cameras.csv')) if r['usv_id'] in a.boats}
    check(old.keys() == a.boats.keys() and prior and all(
          c['mission_id'] == before.name and c['scenario_id'] == a.sc for c in prior.values()),
          'different baseline scenario or boat set')
    result = {}
    for u, b in a.boats.items():
        common = [k for k in prior if k[0] == u and k in a.cam]
        check(common and old[u]['camera']['hz'] == b['camera']['hz'], 'incompatible RGB time base')
        def changes(keys):
            return sum(any(not math.isclose(float(prior[k][field]), float(a.cam[k][field]),
                                            abs_tol=1e-5, rel_tol=1e-6) for field in keys.split())
                       for k in common)
        result[u] = dict(camera_config_changed=b['camera'] != old[u]['camera'],
                         role_changed=b['role'] != old[u]['role'], common_frames=len(common),
                         intrinsics_changed_frames=changes('width height fx fy cx cy hfov_deg vfov_deg'),
                         mount_changed_frames=changes('mount_x mount_y mount_z mount_qx mount_qy mount_qz mount_qw'))
    return dict(mission_id=before.name, boats=result)


def audit(folder, before=None, *, e2=False):
    a = Archive(folder)
    inspect(a)
    config = read(trusted_file(a.p,'EnvironmentMetadata/role14_e1.json'))
    catalog = Diagnostics(a.p).catalog
    static = {x['visual'] for x in lines(a.p/'GroundTruth/objects.jsonl')}
    check(config['scenario']==a.sc=='S02' and len(config['assets'])==6,'wrong E1 catalog')
    entries = list(config['assets'])
    if e2:
        extra = read(trusted_file(a.p,'EnvironmentMetadata/role14_e2.json'))
        rendering = read(trusted_file(a.p,'EnvironmentMetadata/e2_rendering.json'))
        check(extra['scenario']==a.sc and extra['version']==rendering['version']=='E2.0' and
              extra['baseCatalog']==config['version'] and len(extra['assets'])==5 and
              extra['rgbScale']==rendering['rgbScale'] and rendering['opaqueOcean'], 'wrong E2 setup')
        entries.extend(extra['assets'])
    for item in entries:
        check(item['mesh'] in (a.assets if item['appearance'] else static),'unused E1 pack')
        pack = trusted_file(ROOT/'Assets/Resources/Maritime',item['mesh'][8:]+'.bytes')
        check(hashlib.sha256(pack.read_bytes()).hexdigest()==item['sha256'], 'pack digest mismatch')
    water = {}
    for row in lines(trusted_file(a.p, 'TargetAnnotations/visibility_audit.jsonl')):
        key = row['usv_id'], row['frame_id'], row['target_id']
        check(key not in water and row['scope'] == 'annotation_only', 'duplicate or non-annotation audit')
        water[key] = row
    methods, totals = Counter(), Counter()
    boats, assets, identity, problems = {}, {}, {}, []
    for u in sorted(a.boats):
        counts = {s: len(a.sensors[u, s]) for s in ('rgb','gps','imu')}
        totals.update(counts)
        camera = a.boats[u]['camera']
        targets = {}
        boats[u] = dict(role_id=a.mapping[u], camera=camera, counts=counts, targets=targets)
        check(len(list((a.p/u/'RGB').glob('*.png'))) == counts['rgb'], 'unexpected RGB files')
        for i in range(1, counts['rgb'] + 1):
            c = a.cam[u, i]
            check((int(c['width']), int(c['height'])) == (camera['width'], camera['height'])
                  and c['scenario_id'] == a.sc and c['sensor_id'] == 'rgb', 'RGB calibration')
            union = Image.new('L', (camera['width'], camera['height']))
            for t, x in a.labels[u, i].items():
                key = u, i, t
                totals['annotations'] += 1
                sig = {k:x[k] for k in ('instance_id','asset','mesh_hash','visual_class','simulator_type')}
                sig['semantic_class'] = catalog.semantic(x)['class_id']
                check(sig['semantic_class']!='unknown', 'unmapped asset')
                check(identity.setdefault(t, sig) == sig, f'identity drift {key}')
                asset = x['asset']
                if asset not in assets:
                    check(asset.startswith('library/'), 'non-library target')
                    mesh = trusted_file(ROOT/'Assets/Resources/Maritime', asset[8:]+'.bytes')
                    with mesh.open('rb') as fp:
                        assets[asset] = hashlib.file_digest(fp, 'sha256').hexdigest()
                check(x['mesh_hash'] == assets[asset], f'asset digest {asset}')
                w = water.pop(key)
                check(x['scope']=='annotation_only' and x['source']=='unity_geometry' and
                      x['sensor_id']=='rgb' and all(w[k]==x[k] for k in (
                          'mission_id','scenario_id','instance_id','sensor_id','timestamp_utc',
                          'simulation_tick','role_id','visible_pixels','projected_pixels')), f'audit join {key}')
                p, v, n = x['projected_pixels'], x['visible_pixels'], w['water_reference_pixels']
                methods[w['method']] += 1
                valid = (w['method']=='target_water_scene' and 0 <= v <= n <= p and
                         math.isclose(w['water_loss_fraction'], 1-n/p, abs_tol=1e-6) and
                         math.isclose(w['additional_occlusion'], 1-v/n if n else -1, abs_tol=1e-6)
                         if p else w['method']=='no_projection' and v==0)
                totals['water_disagreement_pixels'] += w['disagreement_pixels']
                if not valid or w['disagreement_pixels']:
                    problems.append(dict(key=key, issue='water', method=w['method'], projected=p,
                                         water_reference=n, visible=v, disagreement=w['disagreement_pixels']))
                check(bool(p) == bool(x['mask_ref']), f'mask reference {key}')
                if p:
                    totals['masks'] += 1
                    with Image.open(trusted_file(a.p, x['mask_ref'])) as mask:
                        red, green = mask.getchannel('R'), mask.getchannel('G')
                    check(red.histogram()[255]==p and green.histogram()[255]==v and
                          list(green.getbbox() or [])==x['bbox_xyxy'] and
                          not ImageChops.subtract(green,red).getbbox(), f'mask or bbox {key}')
                    overlap = ImageChops.darker(union,green).histogram()[255]
                    totals['visible_overlap_pixels'] += overlap
                    if overlap:
                        problems.append(dict(key=key, issue='visible_overlap', pixels=overlap))
                    union = ImageChops.lighter(union,green)
                obj = targets.setdefault(t,dict(**sig,visible_frames=0,visible_pixels=0,
                                                first_visible=None,best=None))
                ref = {k:x[k] for k in ('frame_id','simulation_tick','timestamp_utc','image_ref','mask_ref',
                                        'bbox_xyxy','visible_pixels','distance_m','truncated')}
                ref['additional_occlusion'] = w['additional_occlusion'] if valid and n>0 else None
                if i == 1:
                    obj['first_frame'] = ref
                if v:
                    totals['visible_annotations'] += 1
                    obj['visible_frames'] += 1
                    obj['visible_pixels'] += v
                    obj['first_visible'] = obj['first_visible'] or ref
                    def rank(r):
                        loss = r['additional_occlusion']
                        return (not r['truncated'] and loss is not None and loss<=0.2, r['visible_pixels'])
                    if not obj['best'] or rank(ref)>rank(obj['best']):
                        obj['best'] = ref
    check(not water and len(a.cam)==totals['rgb'], 'orphan audit or camera')
    return dict(passed=not problems, mission_id=a.mid, scenario_id=a.sc, elapsed_seconds=a.report['elapsedSeconds'],
                raw_path=a.p.relative_to(paths().raw).as_posix(), comparison=compare(a,before),
                totals=totals, assets=assets, boats=boats, allowed_for_inference=False,
                audit=dict(methods=methods, anomalies=len(problems), examples=problems[:20]),
                best_rule='Prefer untruncated and additional occlusion <=20%, then most visible pixels. Geometry only.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mission', type=arg('raw'))
    parser.add_argument('--before', type=arg('raw'))
    parser.add_argument('--out', type=arg('experiments',True), required=True)
    args = parser.parse_args()
    check(args.out.suffix.lower()=='.json' and not args.out.exists(), 'choose a new experiments JSON')
    result = audit(args.mission,args.before)
    write(args.out,result)
    print(args.out, result['totals'], result['audit']['anomalies'])
    raise SystemExit(0 if result['passed'] else 1)
