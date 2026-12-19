"""Deterministic language sidecar. Source Release remains immutable."""
import argparse, json, re
from collections import Counter,defaultdict
from difflib import SequenceMatcher
from statistics import mean
from role14_access import ROOT,sha,encode,read,check,Path,authorize,get_inference_input,Draft202012Validator
from role14_loader import Release
from role14_templates import REGISTRY,SCHEMA,compile_tasks
from role14_review import RULES,EXTRA

templates=read(REGISTRY)
schema=read(SCHEMA)
contracts={k:Draft202012Validator(v) for k,v in schema['$defs'].items()}
def validate_registry():
    check((templates,schema)==compile_tasks(),'registry and source disagree')
    check(len({t['instruction_id'] for t in templates})==len(templates),'duplicate instruction')
    for name,c in contracts.items():
        c.check_schema(c.schema)
        texts=[re.sub(r'\W','',t['instruction'].replace(t['task_definition'],'')) for t in templates if t['task_type']==name]
        check(len(texts)==5 and max(SequenceMatcher(None,x,texts[-1]).ratio() for x in texts[:-1])<.8,'template overlap')
    return True

def proposals(row,a):
    task=row['task_type'];s=row['supervision'];l=s['labels'];answer=s['answer']
    issued=row['input'];now=row['decision_timestamp_ns'];u=row['usv_id']
    sent=[m for m in a.tasks.values() if m['sender']==u and m['creation_timestamp_ns']==now]
    # Avoid inferring a negative from absent communication logs.
    if task=='region_assessment':
        n=len(l['visible_targets'])
        yield 'candidate_discovery',bool(n)
        yield 'candidate_counting',n
        yield 'relative_direction',answer['occupied_sectors']
        yield 'environment_understanding',len(answer['occupied_sectors'])>=2
        if row['provenance']['source_frame_ids'][0]==1:
            yield 'first_discovery',len(l['first_discovery'])
            yield 'repeated_discovery',len(l['repeated_discovery'])
            yield 'coverage_estimation',l['coverage_ratio']
            yield 'region_assessment',l['repeated_coverage_ratio']
            yield 'blind_region_assessment',l['blind_regions']
    if task in ('region_assessment','vessel_classification') and a.settings.get('portTask') and sent:
        name='recognition_request' if task=='region_assessment' else 'tracking_request'
        yield name,any(m['message_type']==name.upper() for m in sent)
    if task=='hard_negative_rejection':
        if l.get('unseen_observations') is not None:
            states={o['expected_response'] for o in l['unseen_observations']}
            if states<=set(['no_target','occluded']):yield task,'occluded' if 'occluded' in states else 'no_target'
    if task=='vessel_classification' and len(l['instances'])==1:
        x=l['instances'][0];state=x.get('expected_response')
        if not state:return
        yield 'target_verification',state
        yield 'insufficient_evidence_rejection',state
        if state=='unknown_class':yield 'unknown_class_rejection',state
        if state=='abstain':yield 'vessel_classification',None
        if state=='classify' and x.get('fine_grained_eligible') and x.get('asset_review_status')=='approved' and x.get('attribute_review_status')=='approved' and x.get('recognizability_source')=='human_reviewed':
            if x.get('semantic_class') not in (None,'unknown','unreviewed'):yield task,x['semantic_class']
            attrs={k:v for k,v in x['approved_attributes'].items() if k in EXTRA or k in ('vessel_subcategory','hull_type','cabin','hull_structure','hull_color','dominant_color','secondary_color')}
            for k,n in [('vessel_subcategory','vessel_subcategory'),('hull_color','hull_color_recognition'),('hull_structure','structure_recognition')]:
                if k in attrs:yield n,attrs[k]
            if attrs:yield 'attribute_recognition',attrs
    if task=='motion_understanding':
        visible=[(k,t) for k,t in l['visibility_sequence'].items() if t['valid_frame_indices']]
        if len(visible)==1 and len(issued['history']):
            k,t=visible[0];idx=t['valid_frame_indices'];seq=t['visibility_sequence'];hist=t['ground_truth_history']
            yield 'identity_continuity',len(idx)==len(seq)
            yield 'occlusion_reasoning','fully_occluded' in seq
            yield 'target_loss',idx[-1]<len(seq)-1
            yield 'reacquisition',any(j>i+1 for i,j in zip(idx,idx[1:]))
            if len(idx)>=2:
                points=[]
                for i in idx:
                    x,y,r,b=hist[i]['bbox'];points.append(dict(index=i,x=(x+r)/2,y=(y+b)/2))
                dx=points[-1]['x']-points[0]['x']
                yield 'trajectory_estimation',points
                yield 'motion_direction','stationary' if abs(dx)<=2 else 'left' if dx<0 else 'right'
                yield 'movement_state','stationary' if abs(dx)<=2 else 'moving'
                if all(hist[i].get('heading_deg') is not None for i in idx) and len(idx)==len(seq):
                    yield 'turning_detection',any(abs((hist[i]['heading_deg']-hist[i-1]['heading_deg']+180)%360-180)>=10 for i in idx[1:])
                if idx[-1]==len(seq)-1 and l['forecast_valid']:
                    future=next((p for p in l['future_trajectory'] if p['target']==k and p['timestamp_ns']==now+l['prediction_horizon_ms']*10**6>now),None)
                    if future:
                        pos=hist[-1]['position']
                        yield 'trajectory_prediction',dict(east=future['x']-pos['x'],north=future['z']-pos['z'])
        if l.get('local_track_history'):yield 'tracking_failure',any(i['state']=='TRACK_FAILED' for i in l['local_track_history'])
    if task in ('motion_understanding','region_assessment','vessel_classification','hard_negative_rejection'):
        inbox={m['semantic_type'] for m in issued['received_messages']}
        for t in templates:
            if not t['required_messages'] or not t['instruction_id'].endswith('.1'):continue
            if t['group']=='T' and task!='motion_understanding':continue
            matches=inbox.intersection(t['required_messages'])
            if not matches:continue
            if t['task_type']=='recognition_request_decision':
                if task=='region_assessment' and sent:yield t['task_type'],any(m['message_type']=='RECOGNITION_REQUEST' for m in sent)
            else:yield t['task_type'],sorted(matches)

def choose(source,task,heldout,variants):
    check(not heldout or source['split'] in ('test','ood_test'),'test-only template')
    pool=[t for t in templates if t['task_type']==task and (t['template_split']=='heldout')==heldout]
    return sorted(pool,key=lambda t:sha([RULES['seed'],source['sample_id'],t['instruction_id']]))[:variants]

def render(t,row):
    inp=row['input'];frames=inp['history']+inp['images'];l=row['supervision']['labels']
    delta=frames[-1]['capture_time']-frames[0]['capture_time']
    check(delta>=0,'window order')
    if '{future}' in t['instruction']:
        check(type(l.get('prediction_horizon_ms')) is int and 0<l['prediction_horizon_ms']<=60000,'invalid horizon')
    return dict(instruction_id=t['instruction_id'],template_family_id=t['template_family_id'],language=t['language'],
        text=t['instruction'].format(seconds=f'{delta/1e9:g}',future=f"{l.get('prediction_horizon_ms',0)/1000:g}"))

def inference(sample,source,archive):
    # Reconstruct, do not reuse a serialized instruction, sensor value, identifier or image path.
    inp=get_inference_input(source,archive)
    check(source['sample_id']==sample['source_sample_id'] and source['split']==sample['split'],'source mismatch')
    t=next(t for t in templates if t['instruction_id']==sample['instruction']['instruction_id'])
    check(t['task_type']==sample['task_type'] and t['role_id'] in (source['role_id'],'authorized_recipient'),'task')
    check(t['template_split']=='standard' or source['split'] in ('test','ood_test'),'template contamination')
    if t['group']=='T':check(source['task_type']=='motion_understanding' and bool(source['input']['history']),'incomplete temporal source')
    if t['task_type'] in ('first_discovery','repeated_discovery','coverage_estimation','region_assessment','blind_region_assessment'):
        check(source['provenance']['source_frame_ids'][0]==1,'incomplete history')
    if t['required_messages']:check(set(t['required_messages']).intersection(m['message_type'] for m in inp['received_messages']),'no authorized message')
    check(sample['instruction']==render(t,source),'untrusted prompt')
    inp['instruction']=sample['instruction']['text']
    return inp

def derive(row,a,heldout=False,variants=1):
    issued=authorize(row,a)
    p=row['provenance'];l=row['supervision']['labels'];split=row['split']
    refs=[m['derived_from'][0] for m in issued['received_messages'] if m['semantic_type']!='PEER_STATUS']
    refs.extend(l.get('task_messages',[]))
    refs.extend(m['message_id'] for m in a.tasks.values() if m['sender']==row['usv_id'] and m['creation_timestamp_ns']==row['decision_timestamp_ns'])
    for task,val in proposals(row,a):
        props=contracts[task].schema['properties']
        ans=dict(task=task,unit=props['unit']['const'],coordinate_system=props['coordinate_system']['const'],
                 result=dict(status='ok' if val is not None else 'abstain',value=val))
        contracts[task].validate(ans)
        for t in choose(row,task,heldout,variants):
            obj=l.get('instances',[])
            x=obj[0] if len(obj)==1 else {}
            sid=row['sample_id']
            yield dict(sample_id=sha([sid,t['instruction_id']]),source_sample_id=sid,role_id=row['role_id'],
                usv_id=row['usv_id'],task_type=task,scenario_id=a.sc,mission_id=a.mid,protocol_id=row['protocol_id'],
                split=split,instruction=render(t,row),input={k:v for k,v in issued.items() if k!='instruction'},
                supervision=dict(answer=ans,answer_schema=task,label_source=t['supervision_source'],
                    evidence_refs=p['image_refs']+[sid]+refs),
                quality=dict(annotation_status=x.get('attribute_review_status','unreviewed'),
                    recognizability=x.get('recognizability','unavailable'),review_status=x.get('asset_review_status','unreviewed')),
                provenance=dict(source_frame_ids=p['source_frame_ids'],source_event_ids=p['source_event_ids']+refs,
                    asset_id=x.get('asset_id'),generator_version='role14.quality.1',media=p['image_refs']))

class Metrics:
    def __init__(self):
        self.sets=defaultdict(set);self.tasks=Counter();self.values=defaultdict(list)
    def add(self,out,row,a):
        s=self.sets;v=self.values;ip=out['input'];images=ip['history']+ip['images'];self.tasks[out['task_type']]+=1
        hashes=tuple(x['value']['sha256'] for x in images)
        s['image'].update(hashes);s['visual'].add(hashes);s['task'].add((hashes,out['task_type']))
        s['source'].add((out['source_sample_id'],out['task_type']))
        s['mission'].add(a.mid);s['layout_group'].add(sha([a.sc,a.scene['pieces'],a.env['region']]))
        s['event'].update(out['provenance']['source_event_ids']);s['template'].add(out['instruction']['instruction_id'])
        for x in row['supervision']['labels'].get('instances',[]):
            for field,k in [('asset_id','asset'),('geometry_group_id','geometry'),('semantic_class','semantic_class')]:
                if x.get(field) not in [None,'unknown','unreviewed']:s[k].add(x[field])
            if 'approved_attributes' in x:
                v['attribute_completion_rate'].append(bool(x['approved_attributes']))
                v['human_review_rate'].append(x['recognizability_source']=='human_reviewed')
                v['insufficient_evidence_rate'].append(x['recognizability']=='insufficient_evidence')
        if (a.p/'ShieldInterceptions/records.jsonl').is_file():v['oracle_dependency_ratio'].append(0)
        v['frames_per_sample'].append(len(images))
        v['history_duration_s'].append((images[-1]['capture_time']-images[0]['capture_time'])/1e9)
        v['instruction_length'].append(len(out['instruction']['text']))
        v['response_length'].append(len(encode(out['supervision']['answer'])))
        cam=a.boats[out['usv_id']]['camera']
        v['input_pixel_count'].append(len(images)*cam['width']*cam['height'])
    def result(self):
        s=self.sets;n=sum(self.tasks.values());v=self.values
        result={k:mean(v[k]) if v[k] else None for k in ('attribute_completion_rate','human_review_rate','insufficient_evidence_rate','frames_per_sample','history_duration_s','instruction_length','response_length','input_pixel_count')}
        result.update({'unique_'+k+'_count':len(s[k]) for k in ['image','visual','mission','layout_group','event','asset','geometry','task']})
        return dict(result,sample_count=n,semantic_class_count=len(s['semantic_class']),task_distribution=dict(self.tasks),
            unknown_attribute_rate=1-mean(v['attribute_completion_rate']) if v['attribute_completion_rate'] else None,
            instruction_template_count=len(s['template']),instruction_count=n,rewrites=n-len(s['source']),
            sample_duplicate_ratio=1-len(s['task'])/n if n else None,oracle_dependency_ratio=mean(v['oracle_dependency_ratio']) if v['oracle_dependency_ratio'] else None,token_count=None)

def export(root,out,preview=False,language_ood=False,variants=1):
    check(1<=variants<=4,'invalid variants')
    validate_registry();release=Release(root);out=Path(out);out.mkdir(parents=True,exist_ok=False)
    owners={};report={}
    for ds in ['S','R','T','Mixed']:
        stats=Metrics()
        for split in (['train'] if ds=='Mixed' else ['train','val','test','ood_test']):
            held=language_ood and split in ('test','ood_test')
            p=out/('Dataset_'+ds)/(split+'.jsonl');p.parent.mkdir(exist_ok=True)
            with p.open('x',encoding='utf8') as f:
                if not (release.p/p.relative_to(out)).exists():
                    check(not any(v==split for v in release.splits.values()),'missing source split')
                    continue
                for row,a in release.checked(ds,split,preview):
                    for sample in derive(row,a,held,variants):
                        ip=sample['input']
                        for key in [x['value']['sha256'] for x in ip['images']+ip['history']]+sample['provenance']['source_event_ids']:
                            check(owners.setdefault(key,split)==split,'media/event crosses splits')
                        stats.add(sample,row,a);f.write(encode(sample)+'\n')
        report[ds]=stats.result()
    data=dict(preview=preview,language_ood=language_ood,variants=variants,seed=RULES['seed'],template_digest=sha(templates),datasets=report)
    (out/'DATASET_QUALITY_REPORT.json').write_text(json.dumps(data,indent=2),encoding='utf8')
    return data
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('release');parser.add_argument('output');parser.add_argument('--preview',action='store_true')
    parser.add_argument('--language-ood',action='store_true')
    parser.add_argument('--variants',type=int,choices=range(1,5),default=RULES['language_variants'])
    args=parser.parse_args()
    export(args.release,args.output,args.preview,args.language_ood,args.variants)
