"""E3-A. Offline geometric evidence; no grades or simulator IDs are for inference."""
from collections import Counter, defaultdict
from itertools import groupby
from math import isfinite
from PIL import Image
from role14_access import check, lines, rows, trusted_file, sha
from role14_keyframes import Diagnostics, RULES, V13, read
from role14_d4 import gaps

MOTION = read(V13 / 'rules.json')
FIELDS = 'mission_id scenario_id usv_id role_id sensor_id frame_id simulation_tick timestamp_utc image_ref frame_uid'.split()


def unique(items, fields):
    out = {}
    for row in items:
        key = tuple(row[k] for k in fields)
        check(key not in out, ('duplicate key',key))
        out[key] = row
    return out


def grade(x):
    """Use the E2 gate for A. Keep invisible records outside the visible denominator."""
    if not x['target_visible']:
        return 'N', [x['state']]
    b = x['bbox_xyxy']
    short = min(b[2]-b[0], b[3]-b[1])
    occ = x['object_occlusion_ratio']
    flags = []
    if x['truncated']: flags.append('truncated')
    if x['visible_pixels'] < RULES['clear_pixels']: flags.append('small')
    if short < RULES['min_side']: flags.append('thin')
    if occ is None: flags.append('unresolved')
    elif occ > RULES['max_clear_occlusion']: flags.append('occluded')
    if not flags:
        return 'A', []
    if (occ is None or occ > RULES['max_partial_occlusion'] or
        x['visible_pixels'] < RULES['min_pixels'] or short < RULES['min_side']):
        return 'C', flags
    return 'B', flags


def mask_ok(raw,x,size):
    if not x['mask_ref']:
        return not x['projected_pixels'] and not x['visible_pixels']
    path=trusted_file(raw,x['mask_ref'])
    with Image.open(path) as im:
        if im.size!=size or im.format!='PNG': return False
        im.load()
        g=im.getchannel('G')
        return (g.histogram()[255]==x['visible_pixels'] and
                im.getchannel('R').histogram()[255]==x['projected_pixels'] and
                list(g.getbbox() or [])==list(x['bbox_xyxy'] or []))


def index(archive):
    a=archive
    diag=Diagnostics(a.p)
    check(diag.available,'requires a water audit')
    cams=unique((c for c in rows(a.p/'GroundTruth/cameras.csv') if c['usv_id'] in a.boats),
                ['usv_id','frame_id'])
    poses=unique(lines(a.p/'TargetTrajectories/rgb_poses.jsonl'),['simulation_tick','target_id'])
    seq=defaultdict(list)
    by_id={}
    for u in sorted(a.boats):
        for r in a.sensors[u,'rgb']:
            i=int(r['frame_id'])
            c=cams.pop((u,str(i)))
            size=int(c['width']),int(c['height'])
            check(c['mission_id']==a.mid and c['scenario_id']==a.sc and
                  c['timestamp_utc']==r['timestamp_utc'] and c['sensor_id']=='rgb' and
                  size==(int(r['width_px']),int(r['height_px'])) and
                  all(isfinite(float(c[k])) for k in 'fx fy cx cy vfov_deg hfov_deg mount_x mount_y mount_z mount_qx mount_qy mount_qz mount_qw world_x world_y world_z world_qx world_qy world_qz world_qw'.split())
                  and min(float(c['fx']),float(c['fy']))>0,'camera alignment')
            f=dict(mission_id=a.mid,scenario_id=a.sc,usv_id=u,role_id=a.mapping[u],sensor_id='rgb',
                   simulation_tick=int(r['simulation_tick']),timestamp_utc=r['timestamp_utc'],
                   frame_id=i,image_ref=u+'/RGB/'+r['file'],size=list(size),
                   frame_uid=sha([a.mid,u,i]),labels={},visible_ids=[],qualified_ids=[])
            seq[u].append(f)
            by_id[u,i]=f
    check(not cams,'unmatched cameras')
    issues=[]
    targets={}
    seen=set()
    for x in lines(a.p/'TargetAnnotations/instances.jsonl'):
        u,i,t=x['usv_id'],x['frame_id'],x['target_id']
        f=by_id[u,i]
        check(t not in f['labels'] and all(f[k]==x[k] for k in FIELDS[:-1])
              and x['scope']=='annotation_only' and x['source']=='unity_geometry','label provenance')
        check(targets.setdefault(t,x['instance_id'])==x['instance_id'],'target drift')
        pose=poses[f['simulation_tick'],t]
        seen.add((f['simulation_tick'],t))
        check(pose['timestamp_utc']==f['timestamp_utc'] and pose['mission_id']==a.mid and
              pose['scenario_id']==a.sc and all(abs(pose[k]-x['position'][k])<.001 for k in 'xyz'),
              'pose alignment')
        try:
            diag.label(x,RULES,MOTION['min_partial_occlusion'])
            box=x['bbox_xyxy']
            check(bool(box)==x['target_visible'] and (not box or
                  0<=box[0]<box[2]<=f['size'][0] and 0<=box[1]<box[3]<=f['size'][1]),'invalid bbox')
            check(mask_ok(a.p,x,tuple(f['size'])),'mask mismatch')
            quality,flags=grade(x)
        except (ValueError,AssertionError,KeyError,TypeError,OSError,IndexError,RuntimeError) as err:
            quality,flags='D',['invalid_label']
            issues.append(dict(usv_id=u,frame_id=i,target_id=t,error=str(err)))
        s=x.get('semantic',{})
        l={k:x.get(k) for k in ('instance_id','target_visible','bbox_xyxy','mask_ref','visible_pixels',
           'truncated','distance_m','state','object_occlusion_ratio','visual_class','simulator_type','asset')}
        l.update(grade=quality,flags=flags,class_id=s.get('class_id'),class_name=s.get('class_name'),
                 mapping_status=s.get('mapping_status'))
        f['labels'][t]=l
        if l['target_visible'] and quality!='D': f['visible_ids'].append(t)
        if quality=='A': f['qualified_ids'].append(t)
    check(len(set(targets.values()))==len(targets)==a.report['targets'] and
          all(f['labels'].keys()==targets.keys() for f in by_id.values()),'identity/label coverage')
    check(seen==poses.keys() and not diag.audit,'unmatched pose or water record')
    return seq,issues


def intervals(seq,hz):
    """Maximal observed runs in one camera. No interpolation between exposures."""
    by_uid={f['frame_uid']:f for fs in seq.values() for f in fs}
    runs=[]
    for u,fs in seq.items():
        for t in sorted(fs[0]['labels']):
            for yes,it in groupby(fs, key=lambda f:t in f['visible_ids']):
                group=list(it)
                if not yes:continue
                start,end=group[0],group[-1]
                best=max(group,key=lambda f:(t in f['qualified_ids'],f['labels'][t]['visible_pixels']))
                runs.append(dict(usv_id=u,role_id=start['role_id'],target_id=t,
                    instance_id=start['labels'][t]['instance_id'],event_id=sha([start['frame_uid'],t,'visible']),
                    start_tick=start['simulation_tick'],end_tick=end['simulation_tick'],
                    start_frame=start['frame_id'],end_frame=end['frame_id'],frames=len(group),
                    span_s=(end['simulation_tick']-start['simulation_tick'])/hz,
                    qualified=sum(t in f['qualified_ids'] for f in group),best_frame=best['frame_id']))
    missing=[]
    for g in gaps(seq):
        before=by_uid.get(g['before_uid']); after=by_uid.get(g['after_uid'])
        missing.append(dict(g,first_missing_frame=by_uid[g['missing_uids'][0]]['frame_id'],
            last_missing_frame=by_uid[g['missing_uids'][-1]]['frame_id'],
            missing_frames=len(g['missing_uids']),before_frame=before['frame_id'] if before else None,
            after_frame=after['frame_id'] if after else None,
            return_tick=after['simulation_tick'] if after else None))
    return runs,missing


def multiview(seq):
    """Only truly synchronous target exposures. No nearest-frame substitutions."""
    by_tick=defaultdict(dict)
    for u,fs in seq.items():
        for f in fs:by_tick[f['simulation_tick']][u]=f
    groups=[]
    for tick,views in sorted(by_tick.items()):
        if len(views)<2:continue
        for t in sorted(next(iter(views.values()))['labels']):
            vis=[u for u,f in views.items() if t in f['visible_ids']]
            if len(vis)<2:continue
            good=[u for u in vis if t in views[u]['qualified_ids']]
            ref=views[vis[0]]
            groups.append(dict(event_id=sha([ref['mission_id'],tick,t,'multi']),simulation_tick=tick,
                timestamp_utc=ref['timestamp_utc'],target_id=t,instance_id=ref['labels'][t]['instance_id'],
                visible_usvs=vis,qualified_usvs=good,frame_ids={u:f['frame_id'] for u,f in views.items()},
                flags={u:f['labels'][t]['flags'] for u,f in views.items()}))
    return groups


def summarize(seq,runs,missing,groups):
    counts=Counter();classes=defaultdict(Counter);targets=[];by_boat={}
    for u,fs in seq.items():
        boat=Counter(); oc=Counter()
        for t in sorted(fs[0]['labels']):
            allrows=[f['labels'][t] for f in fs]
            name=allrows[0]['class_name'] or '未映射'
            stats=Counter(l['grade'] for l in allrows)
            boat.update(stats)
            spans=[s for s in runs if (s['usv_id'],s['target_id'])==(u,t)]
            targets.append(dict(usv_id=u,role_id=fs[0]['role_id'],target_id=t,
                instance_id=allrows[0]['instance_id'],class_name=name,
                class_id=allrows[0]['class_id'],visual_class=allrows[0]['visual_class'],
                mapping_status=allrows[0]['mapping_status'],grade_counts=stats,
                visible=sum(s['frames'] for s in spans),runs=len(spans),
                longest_span_s=max((s['span_s'] for s in spans),default=0),
                first_frame=spans[0]['start_frame'] if spans else None))
            if fs[0]['role_id']=='target_recognition':
                classes[name].update(stats)
                classes[name]['instances']+=1
        for gap in missing:
            if gap['usv_id']==u and gap['kind']=='reappearance':
                oc[gap['cause']]+=1
        counts.update(boat)
        by_boat[u]=dict(grades=boat,role=fs[0]['role_id'],returns=oc,
                        frames_with_A=sum(bool(f['qualified_ids']) for f in fs))
    three=[v for v in groups if len(v['visible_usvs'])==3]
    passing=[v for v in three if len(v['qualified_usvs'])==3]
    failures=Counter(flag for g in three for v in g['flags'].values() for flag in v)
    return dict(grades=counts,visible=sum(counts[k] for k in 'ABC'),labels=sum(counts.values()),
        observed_targets=len({r['target_id'] for r in runs}),visible_runs=len(runs),
        returns=Counter(g['cause'] for g in missing if g['kind']=='reappearance'),
        single_gap_returns=sum(g['kind']=='reappearance' and g['missing_frames']==1 for g in missing),
        recognition_by_class=classes,by_boat=by_boat,multi=len(groups),three=len(three),
        three_ticks=len({v['simulation_tick'] for v in three}),
        qualified_hist=Counter(len(v['qualified_usvs']) for v in three),
        all_A=len(passing),all_A_targets=Counter(v['target_id'] for v in passing),
        multi_flags=failures),targets
