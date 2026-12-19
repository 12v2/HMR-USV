"""Targeted checks on a closed preview. All negative examples exist in memory only."""
from copy import deepcopy
from collections import Counter
from jsonschema import ValidationError
from role14_loader import *
from role14_build import matrix,footprint
import sys

def verify(root):
    loader=Release(root);tests=[];counts=Counter();role_ids=set();mixed=set();examples={}
    def reject(name,fn):
        try:fn()
        except (ValueError,ValidationError):tests.append(name);return
        raise AssertionError('Accepted '+name)
    reject('preview_gate',lambda:next(loader.checked('S','train')))
    targets=defaultdict(set);cells=defaultdict(set)
    for ds in ('S','R','T','Mixed'):
        for row,a in loader.checked(ds,'train',True):
            if ds=='Mixed':
                mixed.add(row['sample_id']);continue
            role_ids.add(row['sample_id'])
            s=row['sample_type'];counts[ds+'/'+s]+=1
            if s!='role_specific':continue
            u=row['usv_id'];label=row['supervision']['labels']
            if ds=='S':
                if row['task_type']=='region_assessment':
                    key=a.mid,u
                    check(not targets[key].intersection(label['first_discovery']) and targets[key].issuperset(label['repeated_discovery']),'first vs repeated')
                    targets[key].update(label['first_discovery'])
                n=label['search_grid'][0]
                check(len(set(label['observed_cells']))/n**2==label['coverage_ratio'] and
                      set(label['observed_cells']).union(label['unobserved_cells'])==set(range(n*n)),'cell counts')
                if row['input']['received_messages'] and row['input']['history']:examples.setdefault('probe',(row,a))
            if ds=='T':
                times=label['timestamps_ns']
                if row['provenance'].get('task_ref'):
                    local_id=label['local_track_id']
                    if local_id is not None:
                        check(re.fullmatch(rf'{re.escape(u)}-L[0-9]+',local_id) is not None,'invalid local_track_id')
                        check(local_id not in label['visibility_sequence'],'local_track_id leaked target_id')
                        check(all(local_id!=v['instance_id'] for v in label['visibility_sequence'].values()),'local_track_id leaked instance_id')
                else:
                    check(label['local_track_id'] is None,'legacy local_track_id')
                check(len(set(y-x for x,y in zip(times,times[1:])))==1 and
                      times[-1]==row['decision_timestamp_ns'] and all(x['timestamp_ns']>times[-1] for x in label['future_trajectory']),'time leak')
                counts['forecast_valid']+=int(label['forecast_valid'])
            if ds=='R':
                allowed_sources=('full_frame','bearing_gate_unverified') if row['provenance'].get('task_ref') else ('full_frame',)
                check(label['candidate_source'] in allowed_sources and label['target_crop_ref'] is None,'GT crop in deployment')
                crop_ref=label.get('candidate_crop_ref')
                if crop_ref:
                    check(label['candidate_source']=='bearing_gate_unverified','candidate_crop_ref without bearing_gate_unverified source')
                    check(trusted_file(Path(root).absolute(),crop_ref).is_file(),'missing candidate crop '+crop_ref)
            if a.new:examples.setdefault(ds,(row,a))
    check(mixed==role_ids and len(mixed)==loader.manifest['mixed'],'mixed set')
    from role14_prompts import format_vlm_messages
    for d in 'SRT':
        x,a=examples[d];data=get_inference_input(x,a)
        check(all(b.startswith(b'\x89PNG') for b in data['images']) and len(as_qwen3_vl(data))==1,'model interface')
        vlm_msgs=format_vlm_messages(data,role_id=x['role_id'],mode='role_specialized',image_format='pil')
        check(len(vlm_msgs)==2 and vlm_msgs[0]['role']=='system' and vlm_msgs[1]['role']=='user','vlm prompt interface')
    x,a=examples['probe']
    projection=get_inference_input(x,a)
    allowed_msg_types=set(RULE[a.mapping[x['usv_id']]]['allowed_messages'])
    check(projection['received_messages'] and all(set(m)=={'sender','message_type','payload','capture_ns','available_ns'} and
        m['message_type'] in allowed_msg_types and
        m['capture_ns']<=m['available_ns']<=projection['observation_times_ns'][-1]
        for m in projection['received_messages']),'explicit age leak or late packet')
    for name,part,patch in [
        ('center','images',dict(target_center=[1,2])),('category','images',dict(category='Tug')),
        ('bbox','images',dict(bbox=[0,0,1,1])),('unarrived','received_messages',dict(available_time=x['decision_timestamp_ns']+1)),
        ('future','history',dict(future_trajectory=[[1,2]])),('foreign','images',dict(source_usv_id=next(iter(BOATS-{x['usv_id']})))),
        ('overview','images',dict(source_sensor_id='OVERVIEW')),('wrong_role','sensor_records',dict(recognition_response=True)),
        ('truth_message','received_messages',dict(derived_from=['GroundTruth/objects.jsonl'])),
        ('unauthorized_role_message','received_messages',dict(semantic_type='HANDOFF_REQUEST')),
        ('truth_task_payload','received_messages',dict(value=dict(visual_class='CargoShip',instance_id='secret_inst'))),
        ('filename','images',dict(value=dict(path='target_DYN_01.png'))),
        ('aliased_truth','history',dict(derived_from=['oracle/renamed_position'])),
        ('same_tick','images',dict(event_order=4))]:
        bad=deepcopy(x);bad['input'][part][0].update(patch)
        reject(name,lambda:get_inference_input(bad,a))
    g=dict(missions=['one'],seeds=[1],instances=[],links=['event:1'],split='train')
    reject('same_mission',lambda:prevent_overlap([g,dict(g,seeds=[2],links=[],split='test')]))
    reject('same_event',lambda:prevent_overlap([g,dict(g,missions=['two'],seeds=[2],split='test')]))
    oracle_rows=[r for s in ('train','val','test','ood_test') if (Path(root)/f'Oracle_R/{s}.jsonl').is_file() for r in lines(Path(root)/f'Oracle_R/{s}.jsonl')]
    if oracle_rows:
        row=oracle_rows[0]
        reject('oracle_gate',lambda:authorize(row,loader.archive(row['mission_id'])))
        check(oracle_crop(row,root).startswith(b'\x89PNG'),'oracle image')
    return dict(negative_rejected=tests,positive=['local history','delivered status','adapter','oracle separate','Mixed equality'],
        samples=dict(counts),matrix_configs=len(matrix()),mixed=len(mixed),examples={d:examples[d][0]['sample_id'] for d in 'SRT'})
if __name__=='__main__':print(encode(verify(sys.argv[1])))
