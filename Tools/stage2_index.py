import csv
import os
import hashlib
import json
from pathlib import Path
from stage2_qa import fingerprint,read,rows
from hmr_storage import paths

def publish(raw,destination,roles):
    storage=paths()
    raw=storage.resolve(raw,'raw').resolve();dst=storage.resolve(destination,'roles').resolve()
    if dst.is_relative_to(storage.root.resolve()):
        storage.resolve(dst,'roles',True)
        if dst==storage.roles or dst.is_relative_to(storage.default_roles) or dst.is_relative_to(storage.legacy_roles) or dst.is_relative_to(storage.roles/'Validation'):
            raise ValueError('Choose a new role release, outside frozen archives')
    if dst==raw or raw in dst.parents:raise ValueError("Separate raw and derived directories required")
    missions=[];parent={}
    def find(k):
        parent.setdefault(k,k)
        while parent[k]!=k:
            parent[k]=parent[parent[k]];k=parent[k]
        return k
    for m in sorted(raw.glob("Mission_*")):
        p=storage.qa_read(m,"quality_review.json")
        if not p.exists():continue
        q=read(p)
        if q.get('status')!='approved_for_dataset' or q.get('version')!=3 or q.get('mission_id')!=m.name:continue
        if fingerprint(m)!=q['sha256']:raise ValueError("Archive changed after QA: "+m.name)
        cfg=read(m/"mission_config.json");research=read(m/"research.json")
        keys=['seed:'+str(read(m/'search_layout.json')['seed'])]
        trial=cfg['search'].get('trial') or {}
        keys+=['instance:'+t['instanceId'] for t in trial.get('targets',[])]
        for k in keys[1:]:
            a,b=find(keys[0]),find(k);parent[max(a,b)]=min(a,b)
        missions.append((m,cfg,research,keys[0]))
    splits={}
    for m,c,r,k in missions:
        g=find(k);n=int(hashlib.sha256(g.encode()).hexdigest(),16)%10
        s='ood_test' if r['domain']=='OOD' else ('test' if n==0 else 'validation' if n==1 else 'train')
        if splits.setdefault(g,s)!=s:raise ValueError("Incompatible domains in shared seed/instance group")
    report={}; audit={}
    for m in sorted(raw.glob("Mission_*")):
        q=storage.qa_read(m,"quality_review.json")
        audit[m.name]=dict(status=read(q)["status"] if q.exists() else "recorded",included=False)
    for dataset,role in roles.items():
        out=dst/dataset;out.mkdir(parents=True,exist_ok=True)
        temp=out/'index.tmp'
        with temp.open('w',encoding='utf-8') as f:
            for m,c,r,k in missions:
                split=splits[find(k)]
                audit[m.name]["included"]=True
                report[m.name]=dict(split=split,group=find(k),batch=r['batchId'],qa=read(m/'quality_review.json')['status'],metrics=read(storage.qa_read(m,'trial_report.json')))
                for b in c['usvs']:
                    if b['role']!=role:continue
                    boat=b['id']
                    def rel(p):return Path(os.path.relpath(m/p,dst)).as_posix()
                    for row in rows(m/boat/"RGB/frames.csv"):
                        sample=dict(row,role=role,split=split,path=rel(Path(boat)/'RGB'/row['file']))
                        # Link supervision separately; never include it in model_inputs().
                        links=dict(camera='GroundTruth/cameras.csv',visibility='GroundTruth/visibility.csv',trajectory='TargetTrajectories/poses.csv',platform=boat+'/Platform/state.csv',scene='mission_config.json',experiment='research.json')
                        sample['local_history']=rel(boat+'/Task/history.csv') if (m/boat/'Task/history.csv').exists() else None
                        sample['peer_messages']=rel(boat+'/Communication/messages.jsonl') if (m/boat/'Communication/messages.jsonl').exists() else None
                        sample['evaluation']={key:rel(p) for key,p in links.items()}
                        f.write(json.dumps(sample)+'\n')
        temp.replace(out/'index.jsonl')
        seal=dict(protocol=3,index_sha256=hashlib.sha256((out/'index.jsonl').read_bytes()).hexdigest())
        receipt=out/'release.tmp';receipt.write_text(json.dumps(seal));receipt.replace(out/'release.json')
    (dst/'batch_report.json').write_text(json.dumps(report,indent=2))
    (dst/'quality_disposition.json').write_text(json.dumps(audit,indent=2))
    batches={}
    for mission,record in report.items():
        batch=batches.setdefault(record["batch"],dict(missions=[],totals={},role_frames={},camera_frames={},per_boat={}))
        batch["missions"].append(dict(mission=mission,split=record["split"],qa=record["qa"]))
        for key,value in record["metrics"].items():
            if isinstance(value,int):batch["totals"][key]=batch["totals"].get(key,0)+value
            elif isinstance(value,dict) and key in batch:
                for k,v in value.items():batch[key][k]=batch[key].get(k,0)+v
    for batch in batches.values():
        totals=batch['totals'];n=totals.get('association_attempts',0)
        batch['association_accuracy']=totals.get('association_correct',0)/n if n else None
    (dst/'batch_summary.json').write_text(json.dumps(batches,indent=2))
    return report

def model_inputs(sample,root=None,history=False,messages=False):
    from input_policy import field, inference_view

    # V3 Task/history and visual_notice were produced from instance masks.
    # They are evaluation evidence even when their clock precedes this frame.
    time = sample["timestamp_utc"]
    rgb = field("rgb", sample["usv_id"], time, time,
                {k: sample[k] for k in ("path", "frame_id", "role")})
    return inference_view([rgb], sample["usv_id"], time, sample["mission_id"],
                          history=history, messages=messages, legacy=True)

