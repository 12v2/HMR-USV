"""Read-only checks on a D3 edition. Never submit votes or change a split."""
from copy import deepcopy
import argparse
from collections import Counter
from role14_d3 import (Archive, Path, RULES, TASKS, VERSION, check, digest, lines, ns,
                       paths, read, safe_join, project, load_preview, DS, encode)
from jsonschema import ValidationError


def injections(row,a):
    tests = {
        'current_bbox':lambda x:x['images'][0]['value'].update(bbox_xyxy=[0,0,1,1]),
        'current_answer':lambda x:x['sensor_records'][0]['value'].update(class_id='answer'),
        'future_motion':lambda x:x['history'][0]['value'].update(future_trajectory=[0,1]),
        'late_message':lambda x:x['received_messages'].append(dict(available_time=row['decision_timestamp_ns']+1)),
        'overview':lambda x:x['images'][0].update(source_usv_id='OVERVIEW'),
        'wrong_role':lambda x:x.update(instruction='vessel_classification'),
    }
    for test,inject in tests.items():
        bad=deepcopy(row)
        inject(bad['input'])
        try:
            project(bad,a)
        except (ValidationError,ValueError):
            continue
        raise AssertionError('accepted '+test)
    return list(tests)


def verify(folder):
    root=Path(folder).resolve()
    meta=read(root/'manifest.json')
    check(meta['version']==VERSION and meta['rules']==RULES and not meta['approved_for_training'],'preview only')
    src=safe_join(paths().datasets,meta['derived_path'])
    check(digest(src/'manifest.json')==meta['source_digest'],'edition mismatch')
    check(digest(src/'frames.jsonl')==read(src/'manifest.json')['checksum']['frames.jsonl'],'frame file mismatch')
    frames={(x['usv_id'],x['frame_id']):x for x in lines(src/'frames.jsonl')}
    a=Archive(safe_join(paths().raw,meta['raw_path']))
    seen=set()
    stats=Counter()
    totals=Counter()
    tested=[]
    for ds in 'SRT':
        path=root/f'Dataset_{ds}/samples.jsonl'
        check(digest(path)==meta['sha256'][ds],'sample file digest')
        # Check the actual public loader and first image projection for each role.
        example=next(load_preview(root,ds))
        check(example['images'] and set(example)=={'images','sensor_records','received_messages',
              'instruction','observation_times_ns','question'},'unexpected inference keys')
        covered=set()
        for row in lines(path):
            sid=row['sample_id']
            u=row['usv_id']
            role=row['role_id']
            task=row['task_type']
            prov=row['provenance']
            ids=prov['source_frame_ids']
            now=row['decision_timestamp_ns']
            check(sid not in seen and DS[role]==ds and not row['quality']['human_verified'],'duplicate or role')
            seen.add(sid)
            check(task in TASKS[role] and row['split']=='unassigned','task/split')
            check(not row['evaluation']['allowed_for_inference'] and
                  not row['supervision']['labels']['allowed_for_inference'],'supervision scope')
            check(ids==list(range(ids[0],ids[-1]+1)),'frame gap')
            seq=[frames[u,i] for i in ids]
            check(prov['image_refs']==[f['image_ref'] for f in seq] and
                  prov['frame_uids']==[f['frame_uid'] for f in seq] and
                  now==ns(seq[-1]['timestamp_utc']),'sample provenance')
            check(all(not x['is_ground_truth'] and x['allowed_for_inference'] and
                      x['capture_time']<=x['available_time']<=now for channel in
                      ('images','sensor_records','history','received_messages') for x in row['input'][channel]),
                  'future or disallowed observation')
            check(prov['source_event_ids']==[e['event_id'] for f in seq for e in f['task_evidence']
                  if a.clock(e['simulation_tick'])<=now],'event cutoff')
            projected=project(row,a)
            check(len(projected['images'])==len(ids) and projected['question']==TASKS[role][task],'projection')
            check(not any(x in encode(row['input']) for x in ('DYN_', 'instance_id','bbox_xyxy',
                  'target_id','GroundTruth','semantic_class','future_trajectory')),'label leakage')
            covered.update(ids)
            answer=row['supervision']['answer']
            if ds=='T':
                check(len(ids)==1+round(a.boats[u]['camera']['hz']*RULES['tracking_history_seconds']),'duration')
                check(row['supervision']['labels']['future_trajectory'] is None,'future labels')
                if not tested:tested=injections(row,a)
            if task=='scene_understanding':
                check(sum(answer['sectors'].values())==len(seq[-1]['visible']),'search total')
            if task=='candidate_discovery':
                totals.update(x['visibility_history'] for x in answer['contacts'])
            if task=='vessel_classification':
                anchors=row['evaluation']['target_ids']
                check(len(anchors)==len(answer['detections'])==len(seq[-1]['visible']),'recognition count')
                for o,obj in zip(anchors,answer['detections']):
                    l=seq[-1]['labels'][o]
                    c=obj['category_candidate']
                    check((obj['decision']=='abstain' and c is None) or
                          (obj['decision']!='abstain' and l['clear'] and c==l['semantic']['class_id'] and
                           l['semantic']['mapping_status']!='unmapped'),'unsafe category')
                    totals[obj['decision']]+=1
            if task=='occlusion_reasoning':
                for o,t in zip(row['evaluation']['target_ids'],answer['tracks']):
                    check(t['states']==[f['labels'][o]['state'] for f in seq],'tracking sequence')
                    totals.update(e['preceding_gap'] for e in t['returns'])
            stats[task]+=1
        if ds=='T':check(covered==set(range(1,len(a.sensors[u,'rgb'])+1)),'missing tracking frames')
    check(stats==meta['task_counts'] and tested,'task totals')
    return dict(samples=len(seen),task_counts=dict(stats),observations=dict(totals),rejected_injections=tested)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('folder',type=Path)
    print(encode(verify(cli.parse_args().folder)))
