"""Generate a local review queue and validate human submissions without touching automatic data."""
from common import *
import argparse,os
import jsonschema

def obj(fields):
    return dict(type='object',additionalProperties=False,required=list(fields),properties=fields)
text=dict(type='string',minLength=1,maxLength=500,pattern=r'\S')
options=lambda *v:dict(type='string',enum=list(v))
scene=dict(environment_class=text,weather=text,lighting=text,scene_risk=text)
target=dict(target_id=text,vessel_class=text,fine_class=text,attributes=text,visibility=options('visible','partial','hidden','unknown'),
            occlusion_degree=options('none','light','moderate','severe','full','unknown'),
            truncation=options('yes','no','unknown'),behavior=text)
schema=obj(dict(task_id=text,frame_uid=text,reviewer=text,reviewed_utc=dict(type='string',format='date-time',pattern='Z$'),
                source=dict(const='human'),status=options('confirmed','corrected','uncertain'),image_clarity=options('clear','soft','blurred','unknown'),
                **scene,targets=dict(type='array',items=obj(target)),note=dict(type='string',maxLength=2000)))
schema['$schema']='https://json-schema.org/draft/2020-12/schema'
def export_ui(ds,workspace=None):
    base=workspace or ds/'ManualReview'
    tasks_file=ds/'ManualReview/tasks.jsonl' 
    check(read(ds/'manifest.json')['version']=='MaritimeV1.3' and tasks_file.is_file(),'not a V1.3 review queue')
    check(not (base/'Review.html').exists() and not (base/'response.schema.json').exists(),'review already exported')
    save(base/'response.schema.json',schema)
    tasks=[]
    for r in records(tasks_file):
        tasks.append([r['task_id'],r['frame_uid'],r['scenario_id'],r['usv_id'],r['frame_id'],r['timestamp_utc'],
                      r['image_ref'],r['keyframe_tags'],r['group'],[[x['target_id'],x['bbox'],x['auto_state'],x['visual_class']]for x in r['geometric_suggestions']]])
    tasks.sort(key=lambda q:(q[8]!='survey',q[2],q[5],q[3]))
    html=load(HOME/'review.template.html')
    for k,field in [('TASKS',tasks),('TAGS',KEYS),('ROOT',Path(os.path.relpath(paths().dataset_root(ds),base.parent)).as_posix()),('SIGNATURE',sha(tasks_file))]:
        html=html.replace('@@'+k+'@@',pack(field).replace('<',r'\u003c'))
    with create(base/'Review.html') as f:f.write(html)

def validate(ds,submission):
    task={r['task_id']:r for r in records(ds/'ManualReview/tasks.jsonl')}
    validate=jsonschema.Draft202012Validator(schema,format_checker=jsonschema.FormatChecker()).validate
    results=Counter(); seen=set(); covered=set()
    data=submission if isinstance(submission,bytes) else Path(submission).read_bytes()
    for line in data.decode('utf-8-sig').splitlines():
        r=json.loads(line)
        validate(r);k=r['task_id']
        check(k in task and k not in seen,'unknown or duplicate review')
        seen.add(k)
        check(task[k]['frame_uid']==r['frame_uid'],'wrong frame')
        check(sorted(t['target_id'] for t in r['targets'])==sorted(task[k]['target_ids']),'incomplete or foreign target')
        results[r['status']]+=1
        if r['status']!='uncertain':covered.update(task[k]['event_ids'])
    return dict(tasks=len(task),submitted=len(seen),resolved=len(seen)-results['uncertain'],
                submitted_fraction=len(seen)/len(task),resolved_fraction=(len(seen)-results['uncertain'])/len(task),
                statuses=results,linked_events=len(covered),submission_sha256=hashlib.sha256(data).hexdigest())
def archive(store,ds,data):
    result=validate(ds,data)
    check(result['submitted']>0,'empty review')
    folder=store.resolve(store.review/'Submissions','annotations',True)
    folder.mkdir(exist_ok=True,parents=True)
    dest=folder/(result['submission_sha256']+'.jsonl')
    try:
        with dest.open('xb')as f:f.write(data)
    except FileExistsError:pass
    check(sha(dest)==result['submission_sha256'],'annotation changed')
    result['archived']=str(dest)
    return result

if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('dataset',type=arg('datasets'),nargs='?',default=paths().dataset('V1.3'));cli.add_argument('--submission',type=Path)
    cli.add_argument('--archive',action='store_true')
    args=cli.parse_args()
    if args.archive and args.submission is None:cli.error('specify --submission')
    store=paths()
    if args.submission is None:
        export_ui(args.dataset,store.resolve(store.review,'annotations',True))
    else:
        source=store.resolve(args.submission,'annotations')
        if args.archive:
            check(args.dataset.resolve()==store.dataset(store.cfg['annotationVersion']).resolve(),'Wrong annotation version')
            print(pack(archive(store,args.dataset,source.read_bytes())))
        else:print(pack(validate(args.dataset,source)))
