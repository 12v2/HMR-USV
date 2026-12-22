"""D1/D2 offline annotation. No inference-time dependencies or review votes."""
from pathlib import Path
from math import isclose
from common import check, read, records, sha

CONFIG = Path(__file__).resolve().parents[1]/"Configs"


class Taxonomy:
    def __init__(self, mission=None):
        source = CONFIG/"maritime_taxonomy.json"
        assets = CONFIG/"MaritimeV12"/"library.json"
        self.rules = read(source)
        lib = read(assets)
        self.hashes = {p.name: sha(p) for p in [source,assets]}
        self.bindings = {}
        surfaces = {r['id']:r for r in lib['visuals']}
        for entry in lib['entries']:
            v = surfaces[entry['visual']]
            key = entry['type'],v['appearance'],v['mesh']
            check(key not in self.bindings, 'duplicate catalog binding')
            self.bindings[key] = self.rules['bindings'][entry['type']]
        self.e1_hashes = {}
        for series, version in (('E1','E1.1'),('E2','E2.0')):
            overlay = mission/'EnvironmentMetadata'/('role14_'+series.lower()+'.json') if mission else None
            if not overlay or not overlay.exists():
                continue
            profile = read(overlay)
            check(profile['version']==version and profile['scenario']=='S02','unknown asset profile')
            if series=='E2':
                check('role14_e1.json' in self.hashes and profile['baseCatalog']=='E1.1','missing E1 base')
            self.hashes[overlay.name] = sha(overlay)
            for item in profile['assets']:
                if not item['appearance']:
                    continue
                key = item['type'],item['appearance'],item['mesh']
                check(item['mesh'].startswith('library/'+series+'/') and key not in self.bindings and
                      any(k[:2]==key[:2] for k in self.bindings),'unknown E1 identity')
                self.e1_hashes[key] = item['sha256']
                self.bindings[key] = self.rules['bindings'][key[0]]
        for code in self.rules['bindings'].values():
            check(code in self.rules['classes'], 'missing semantic category')

    def semantic(self, l):
        key = l['simulator_type'],l['visual_class'],l['asset']
        if key[2].startswith(('library/E1/','library/E2/')):
            check(key in self.e1_hashes and l['mesh_hash']==self.e1_hashes[key], 'Detailed catalog/pack mismatch')
        code = self.bindings.get(key,'unknown')
        root,group,name = self.rules['classes'][code]
        ambiguous = self.rules['limitations'].get(key[0])
        return dict(taxonomy_version=self.rules['version'], class_id=code, class_name=name,
                    hierarchy=[root, group, code], mapping_status='unmapped' if code=='unknown'
                    else 'coarse_only' if ambiguous else 'catalog_mapping',
                    limitation=ambiguous, source='simulation_catalog', human_class=None,
                    human_verified=False, allowed_for_inference=False)


def geometry(l, audit, quality, partial):
    """P is in-frame projection, W visible after water alone, V visible in scene."""
    p,v = l['projected_pixels'],l['visible_pixels']
    check(0<=v<=p and bool(v)==l['target_visible'], 'invalid visible area')
    edge = audit['edge_test'] if audit else 'untested'
    method = audit['method'] if audit else 'unavailable'
    water = extra = above = None
    if method == 'target_water_scene':
        w = audit['water_reference_pixels']
        check(p>0 and v<=w<=p and not audit['disagreement_pixels'], 'non-nested visibility')
        water = (p-w)/p
        check(isclose(audit['water_loss_fraction'],water,abs_tol=1e-6), 'water ratio mismatch')
        if w:
            extra,above = (w-v)/w,v/w
            check(isclose(audit['additional_occlusion'],extra,abs_tol=1e-6),'extra ratio mismatch')
    # A clipped mask has no area outside the image. Never estimate a missing denominator.
    truncation = None if not p or l['truncated'] or edge=='confirmed_outside' else 0.0
    if not p:
        status='no_projection'
    elif water==1:
        status='water_only'
    elif extra is None:
        status='unresolved'
    elif not v:
        status='full'
    elif extra>=partial:
        status='partial'
    else:
        status='visible'
    eligible = status=='visible' and truncation==0 and extra<=quality['max_clear_occlusion']
    b = l['bbox_xyxy']
    if v:
        check(b and b[2]>b[0] and b[3]>b[1], 'bad box')
        short = min(b[2]-b[0],b[3]-b[1])
    if status=='unresolved':
        proxy='unreviewed'
    elif status=='no_projection':
        proxy='no_projection'
    elif status=='full':
        proxy='fully_occluded'
    elif not v or short<quality['min_side'] or v<quality['min_pixels'] or extra>quality['max_partial_occlusion']:
        proxy='insufficient_evidence'
    elif eligible and v>=quality['clear_pixels']:
        proxy='clearly_recognizable'
    else:
        proxy='partially_recognizable'
    return dict(state=status, clear=proxy=='clearly_recognizable', recognizability=proxy,
                recognizability_source='geometric_proxy', water_occlusion_ratio=water,
                object_occlusion_ratio=extra, visible_ratio_above_water=above,
                truncation_ratio=truncation, truncation_reason='no_projection' if not p else
                'missing_unclipped_area' if truncation is None else 'not_truncated',
                annotation_confidence=dict(geometry='nested_masks' if water is not None else method,
                                           semantic='not_human_verified', calibrated_probability=None),
                water_audit=dict(method=method, edge_test=edge, water_loss=water, extra=extra))


class Diagnostics:
    def __init__(self, path):
        self.catalog = Taxonomy(path)
        self.audit = {}
        self.identity = {}
        self.path = path/'TargetAnnotations/visibility_audit.jsonl'
        self.available = self.path.is_file()
        if self.available:
            for a in records(self.path):
                k = a['usv_id'],a['frame_id'],a['target_id']
                check(k not in self.audit and a['scope']=='annotation_only','duplicate or invalid audit')
                self.audit[k] = a

    def label(self, l, quality, partial):
        k = l['usv_id'],l['frame_id'],l['target_id']
        a = self.audit.pop(k,None)
        if self.available:
            check(a and all(a[i]==l[i] for i in ('mission_id','scenario_id','instance_id','sensor_id',
                  'timestamp_utc','simulation_tick','role_id','visible_pixels','projected_pixels')), ('audit mismatch',k))
        sig = tuple(l[i] for i in ('instance_id','mesh_hash','simulator_type','visual_class','asset'))
        check(self.identity.setdefault(k[2],sig)==sig, ('identity drift',k))
        l['semantic'] = self.catalog.semantic(l)
        l.update(geometry(l,a,quality,partial))
        l['allowed_for_inference'] = False
        l['annotation_source'] = 'automatic_annotation'

    def metadata(self):
        check(not self.audit,'unmatched visibility audit')
        return dict(version='Role14-D1D2.1', taxonomy=self.catalog.rules, config_sha256=self.catalog.hashes,
                    audit_sha256=sha(self.path) if self.available else None,
                    object_occlusion_basis='additional scene loss relative to above-water projection, occluder type unknown',
                    original_occlusion='occlusion_ratio retained verbatim including water',
                    clear='geometric candidate only', truncation='null when outside area cannot be measured')
