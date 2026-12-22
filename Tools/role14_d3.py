"""D3: derive unsplit role supervision from one immutable, audited keyframe edition."""
import argparse
import hashlib
import math
from collections import Counter
from pathlib import Path

from hmr_storage import paths, safe_join
from role14_access import (Archive, DS, read, lines, encode, sha, ns, trusted_file,
                           authorize, get_inference_input, check)
from role14_build import (footprint, _sector, _quadrant_stats, _aspect_bucket, inspect, write)

ROOT = Path(__file__).resolve().parents[1]
RULES = read(ROOT/'Configs/role14_d3.json')
GRID = read(ROOT/'Configs/role_build.json')
VERSION = 'Role14-D3.1'
TASKS = RULES['tasks']


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def ordered(frame):
    def order(o):
        x,y,r,b = frame['labels'][o]['bbox_xyxy']
        return (x+r, y+b, x, y, r, b)
    return sorted(frame['visible'], key=order)


def check_source(src, storage):
    base = storage.datasets/'Role14'/'Keyframes'
    src = Path(src).resolve(strict=True)
    check(src.parent.parent==base.resolve(),'choose an existing Role14 keyframe edition')
    meta = read(trusted_file(src,'manifest.json'))
    check(meta['annotation']['version']=='Role14-D1D2.1' and meta['allowed_for_inference'] is False,
          'D1/D2 labels required')
    for name in ('frames.jsonl','events.jsonl','review_queue.jsonl'):
        check(digest(trusted_file(src,name))==meta['checksum'][name], 'changed '+name)
    a = Archive(safe_join(storage.raw,meta['source']))
    check(a.mid==src.parent.name==meta['mission_id'] and a.sc==meta['scenario_id'] and
          a.mapping==meta['role_assignment'] and a.hz==meta['clock_hz'],'mission mismatch')
    inspect(a)
    check(digest(a.p/'TargetAnnotations/visibility_audit.jsonl')==meta['annotation']['audit_sha256'],
          'visibility evidence missing or changed')
    by_usv = {u:[] for u in sorted(a.mapping)}
    for f in lines(src/'frames.jsonl'):
        u,i = f['usv_id'],f['frame_id']
        rgb = a.sensors[u,'rgb'][i-1]
        check(i==len(by_usv[u])+1 and f['mission_id']==a.mid and f['scenario_id']==a.sc and
              f['role_id']==a.mapping[u] and f['timestamp_utc']==rgb['timestamp_utc'] and
              f['simulation_tick']==int(rgb['simulation_tick']) and not f['allowed_for_inference'] and
              f['image_ref']==a.image(u,i).relative_to(storage.raw).as_posix(),'frame mismatch')
        check(f['labels'].keys()==a.labels[u,i].keys() and
              sorted(f['visible'])==sorted(o for o,l in f['labels'].items() if l['target_visible']),
              'visible set mismatch')
        for o,l in f['labels'].items():
            check(all(l[k]==v for k,v in a.labels[u,i][o].items()) and
                  l['semantic']['allowed_for_inference'] is False and not l['allowed_for_inference'],
                  'changed truth or unsafe label')
        by_usv[u].append(f)
    check(all(len(seq)==len(a.sensors[u,'rgb']) for u,seq in by_usv.items()),'incomplete history')
    return src, a, by_usv


def search(a, seq):
    """Window-relative novelty; never claim a discovery before the recording started."""
    f = seq[-1]
    u = f['usv_id']
    now = ordered(f)
    history = {o for g in seq[:-1] for o in g['visible']}
    previous = set(seq[-2]['visible']) if len(seq)>1 else set()
    sectors = {k:0 for k in ('left','center','right')}
    contacts = []
    for rank,o in enumerate(now,1):
        l = f['labels'][o]
        sector = _sector(l['bbox_xyxy'],f['calibration']['width'])
        sectors[sector]+=1
        status = ('initial' if len(seq)==1 else 'continued' if o in previous else
                  'returned' if o in history else 'new_in_window')
        contacts.append(dict(rank=rank,sector=sector,visibility_history=status,
                             far_small=o in f['tags'].get('K03',[])))
    n = GRID['grid']
    cells = set()
    for g in seq:
        cells.update(footprint(a.cam[u,g['frame_id']],a.env['region'],n,GRID['range_m']))
    quadrants,blind,direction = _quadrant_stats(cells,n)
    labels = dict(search_region_id=a.sc+'/task_region',observed_cells=sorted(cells),
                  coverage_ratio=len(cells)/(n*n),grid_side=n,range_m=GRID['range_m'],
                  coverage_method='window_frustum_no_occlusion',capture_coverage=f['coverage'],
                  sector_basis='bbox_center_image_thirds')
    answers = dict(
        scene_understanding=dict(scene=a.env['title'],sectors=sectors,visible_count=len(now),
                                 far_small_sectors=[x['sector'] for x in contacts if x['far_small']]),
        candidate_discovery=dict(contacts=contacts,scope='provided_frames_only'),
        region_assessment=dict(coverage_ratio=round(labels['coverage_ratio'],4),quadrants=quadrants,
                               below_half=blind,suggested_quadrant=direction,method='most_unseen_cells'))
    return now,labels,answers


def recognition(a, seq):
    """Full-frame input. The order, crops, reasons and taxonomy remain offline."""
    f = seq[-1]
    now = ordered(f)
    classes,attributes,decisions = [],[],[]
    for rank,o in enumerate(now,1):
        l = f['labels'][o]
        s = l['semantic']
        x,y,r,b = l['bbox_xyxy']
        reasons = []
        if l['truncated']:reasons.append('frame_edge')
        if l['state']=='partial':reasons.append('additional_occlusion')
        if l['state']=='unresolved':reasons.append('unresolved_geometry')
        if not l['clear'] and not reasons:reasons.append('limited_pixels_or_extent')
        if s['mapping_status']=='unmapped':reasons.append('unmapped_asset')
        decision = 'abstain' if reasons else 'coarse_only' if s['mapping_status']=='coarse_only' else 'candidate'
        category = None if decision=='abstain' else s['class_id']
        classes.append(dict(rank=rank,sector=_sector(l['bbox_xyxy'],f['calibration']['width']),
                            category_candidate=category,decision=decision,
                            aspect=_aspect_bucket(l['aspect_deg']),distance_band=l['distance_band']))
        attributes.append(dict(rank=rank,width_px=r-x,height_px=b-y,
                               elongation='horizontal' if r-x>b-y else 'vertical' if r-x<b-y else 'square',
                               truncated=l['truncated'],extra_occlusion=l['object_occlusion_ratio'],
                               human_attributes=None))
        decisions.append(dict(rank=rank,decision=decision,reasons=reasons or
                              (['catalog_coarse_only'] if decision=='coarse_only' else ['geometry_clear'])))
    labels = dict(vessel_category=[c['category_candidate'] for c in classes],
                  bbox_source='supervision_only',target_pixel_area=[f['labels'][o]['visible_pixels'] for o in now],
                  recognizability=[f['labels'][o]['recognizability'] for o in now],
                  catalog_truth=[f['labels'][o]['semantic'] for o in now],
                  target_order='current_frame_left_to_right')
    answers = dict(vessel_classification=dict(detections=classes,visible_annotated_count=len(now)),
                   attribute_recognition=dict(projected_attributes=attributes),
                   insufficient_evidence_rejection=dict(decisions=decisions,empty_annotated_set=not now))
    return now,labels,answers

def gaps(track):
    """Treat a no-projection interval separately from full occlusion."""
    episodes=[]
    begin=None
    for j,l in enumerate(track):
        if not l['target_visible'] and begin is None:
            begin=j
        if l['target_visible'] and begin is not None:
            states={x['state'] for x in track[begin:j]}
            cause=('full_occlusion' if states=={'full'} else 'no_projection' if states=={'no_projection'}
                   else 'mixed_or_unknown')
            episodes.append(dict(start=begin,return_index=j,preceding_gap=cause))
            begin=None
    return episodes,begin


def movement(track):
    if not all(l['target_visible'] for l in track):
        return dict(image_shift=None,relative_range=None,ground_speed=None,reason='visibility_gap')
    first,last=track[0],track[-1]
    def center(l):
        x,_,r,_=l['bbox_xyxy']
        return (x+r)/2
    dx=center(last)-center(first)
    dr=last['distance_m']-first['distance_m']
    speed=sum(l['velocity_mps'] for l in track)/len(track)
    clipped=any(l['truncated'] or l['state'] in ('unresolved','partial') for l in track)
    return dict(image_shift=None if clipped else 'stable' if abs(dx)<RULES['image_shift_px'] else
                'left' if dx<0 else 'right',
                relative_range='stable' if abs(dr)<0.5 else 'closing' if dr<0 else 'opening',
                ground_speed='stationary' if speed<.3 else 'slow' if speed<2 else 'moderate' if speed<4.5 else 'fast',
                reason='box_center_unreliable' if clipped else 'continuous')


def tracking(a, seq):
    anchors=ordered(seq[0])
    visibility,boxes,continuity,motions,occlusions=[],[],[],[],[]
    for rank,o in enumerate(anchors,1):
        track=[f['labels'][o] for f in seq]
        states=[l['state'] for l in track]
        visibility.append(states)
        boxes.append([l['bbox_xyxy'] or None for l in track])
        episodes,start=gaps(track)
        continuity.append(dict(rank=rank,status='not_visible_now' if start is not None else
                               'returned' if episodes else 'continuous',visible_frames=sum(l['target_visible'] for l in track)))
        motions.append(dict(rank=rank,**movement(track)))
        occlusions.append(dict(rank=rank,states=states,edge_indices=[j for j,l in enumerate(track) if l['truncated']],
                               returns=episodes,open_gap_start=start))
    labels=dict(frame_sequence=[f['frame_id'] for f in seq],visibility_sequence=visibility,
                bbox_sequence=boxes,future_trajectory=None,target_order='first_frame_left_to_right',
                time_seconds=[(f['simulation_tick']-seq[0]['simulation_tick'])/a.hz for f in seq])
    answers=dict(identity_continuity=dict(tracks=continuity),motion_understanding=dict(tracks=motions),
                 occlusion_reasoning=dict(tracks=occlusions))
    return anchors,labels,answers


BUILDERS={'S':search, 'R':recognition, 'T':tracking}


def windows(a,u,seq):
    ds=DS[a.mapping[u]]
    hz=a.boats[u]['camera']['hz']
    length={'S':RULES['search_history_frames'],'R':1,'T':round(hz*RULES['tracking_history_seconds'])+1}[ds]
    check(length>0 and (ds!='T' or length>=2),'bad history length')
    for stop,f in enumerate(seq,1):
        if ds=='T':
            if stop<length:continue
        elif not f['keyframe']:
            continue
        yield seq[max(0,stop-length):stop]


def samples(a,u,seq,src):
    role=a.mapping[u]
    ds=DS[role]
    ids,labels,answers=BUILDERS[ds](a,seq)
    check(answers.keys()==TASKS[role].keys(),'task definitions differ')
    f=seq[-1]
    now=ns(f['timestamp_utc'])
    frames=[g['frame_id'] for g in seq]
    # An RGB frame can own task records written AFTER its exposure. Use event time.
    events=[e['event_id'] for g in seq for e in g['task_evidence'] if e['simulation_tick']<=f['simulation_tick']]
    anchors=seq[0] if ds=='T' else f
    labels['visible_boxes']=[anchors['labels'][o]['bbox_xyxy'] for o in ids]
    labels['annotation_status']='automatic_pending_review'
    labels['allowed_for_inference']=False
    prov=dict(source_frame_ids=frames,source_event_ids=events,generator_version=VERSION,
              label_source='simulation_geometry_and_rules',raw_path=a.p.relative_to(paths().raw).as_posix(),
              image_refs=[g['image_ref'] for g in seq],frame_uids=[g['frame_uid'] for g in seq],
              simulation_ticks=[g['simulation_tick'] for g in seq],timestamp_utc=f['timestamp_utc'],
              sensor_id='rgb',camera_ref='GroundTruth/cameras.csv',config_ref='mission_config.json',
              derived_path=src.relative_to(paths().datasets).as_posix(),derived_ref='frames.jsonl')
    evaluation=dict(ground_truth_refs=['TargetAnnotations/instances.jsonl','TargetTrajectories/rgb_poses.jsonl',
                    'TargetAnnotations/visibility_audit.jsonl'],metric_types=[],allowed_for_inference=False,
                    target_ids=ids,instance_ids=[anchors['labels'][o]['instance_id'] for o in ids],
                    anchor_review_keys=[anchors['labels'][o]['review_key'] for o in ids])
    flags=sorted({l['state'] for g in seq for o in ids for l in [g['labels'][o]] if l['state']!='visible'})
    if not ids:flags.append('no_visible_anchor')
    if any(g['labels'][o]['truncated'] for g in seq for o in ids):flags.append('edge')
    for task,answer in answers.items():
        row=dict(sample_id=sha([VERSION,a.mid,u,task,frames,src.name]),schema_version='1.4',
                 mission_id=a.mid,scenario_id=a.sc,usv_id=u,role_id=role,role_assignment_id=a.aid(u),
                 task_type=task,sample_type='role_specific',protocol_id='deployment',split='unassigned',
                 decision_timestamp_ns=now,input=a.issue(u,frames,task),provenance=prov,evaluation=evaluation,
                 quality=dict(status='preview',flags=flags,human_verified=False),
                 supervision=dict(answer=answer,labels=labels,evidence_refs=prov['frame_uids']))
        authorize(row,a)
        yield row


def project(row,a):
    """Only this output is model-facing. Never trust free text from a sample."""
    role,task=row['role_id'],row['task_type']
    check(row['split']=='unassigned' and row['provenance']['generator_version']==VERSION and
          task in TASKS[role],'not a D3 preview')
    x=get_inference_input(row,a)
    x['question']=TASKS[role][task]
    return x


def load_preview(folder,ds):
    """Stream input projections without exposing labels, IDs, masks or paths."""
    root=Path(folder).resolve()
    check(ds in BUILDERS and root.is_relative_to(paths().roles.resolve()),'invalid preview path')
    meta=read(trusted_file(root,'manifest.json'))
    check(meta['version']==VERSION and meta['rules']==RULES and meta['split']=='unassigned','wrong version')
    a=Archive(safe_join(paths().raw,meta['raw_path']))
    path=trusted_file(root,f'Dataset_{ds}/samples.jsonl')
    check(digest(path)==meta['sha256'][ds],'changed sample file')
    for row in lines(path):
        check(DS[row['role_id']]==ds,'role mismatch')
        yield project(row,a)


def build(source):
    storage=paths()
    src,a,by_usv=check_source(source,storage)
    root=safe_join(storage.roles,'Role14/'+RULES['edition']+'/'+a.mid)
    check(not root.exists() and root.resolve().is_relative_to(storage.roles.resolve()),'choose a new edition')
    root.mkdir(parents=True,exist_ok=False)
    counts=Counter()
    hashes={}
    spans={}
    for u,seq in by_usv.items():
        ds=DS[a.mapping[u]]
        path=root/f'Dataset_{ds}'/'samples.jsonl'
        path.parent.mkdir()
        windows_seen=0
        with path.open('x',encoding='utf-8',newline='\n') as fp:
            for window in windows(a,u,seq):
                windows_seen+=1
                for row in samples(a,u,window,src):
                    counts[row['task_type']]+=1
                    fp.write(encode(row)+'\n')
        check(windows_seen>0,'empty '+ds)
        hashes[ds]=digest(path)
        spans[ds]=dict(usv_id=u,role_id=a.mapping[u],rgb_frames=len(seq),
                       windows=windows_seen,tasks=len(TASKS[a.mapping[u]]))
    write(root/'manifest.json',dict(version=VERSION,mission_id=a.mid,scenario_id=a.sc,split='unassigned',
          human_verified=False,approved_for_training=False,raw_path=a.p.relative_to(storage.raw).as_posix(),
          derived_path=src.relative_to(storage.datasets).as_posix(),source_digest=digest(src/'manifest.json'),
          generator_digest=digest(Path(__file__)),grid_side=GRID['grid'],range_m=GRID['range_m'],
          rules=RULES,task_counts=counts,roles=spans,sha256=hashes))
    print(root,spans,counts)
    return root


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('source',type=Path,help='D1D2 keyframe edition')
    build(cli.parse_args().source)
