"""Validate a closed archive; approval is explicit and applies to the checked file bytes."""
import argparse
from hmr_storage import paths,arg
import csv
import hashlib
import json
from pathlib import Path
from collections import Counter, defaultdict
from PIL import Image
import numpy as np

def rows(p):
    with p.open(encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))
def read(p):return json.loads(p.read_text(encoding="utf-8-sig"))
def check(ok,msg):
    if not ok: raise ValueError(msg)
def fingerprint(m):
    h=hashlib.sha256()
    for p in sorted(m.rglob("*")):
        if p.is_file() and p.name not in {"quality_review.json","quality_review.tmp"}:
            h.update(p.relative_to(m).as_posix().encode()+b"\0")
            h.update(hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()

def validate(m,approve=False):
    from stage2_report import derive
    review=dict(version=3,status="recorded",mission_id=m.name)
    # Fail closed even if this invocation is a repeat review.
    output=paths().qa_folder(m)
    output.mkdir(parents=True,exist_ok=True)
    path=output/"quality_review.json"
    def save():
        tmp=path.with_suffix(".tmp");tmp.write_text(json.dumps(review,indent=2));tmp.replace(path)
    save()
    try:
        cfg=read(m/"mission_config.json"); research=read(m/"research.json")
        rep=read(m/"mission_report.json");check(rep['status']=='Completed' and not rep['error'],"Incomplete mission")
        ids={o['id'] for o in read(m/"search_layout.json")['objects'] if o['kind']=='target'}
        catalog={}; times={}; roles=Counter(); profiles=Counter()
        from verify_mission import verify
        verify(m.parent,m.name)
        for b in cfg['usvs']:
            for f in rows(m/b['id']/"RGB/frames.csv"):
                key=(b['id'],f['frame_id']);catalog[key]=(int(f['width_px']),int(f['height_px']))
                times[key]=f['timestamp_utc'];roles[b['role']]+=1;profiles[b['id']]+=1
                with Image.open(m/b['id']/"RGB"/f['file']) as im:
                    im.load();check(im.size==catalog[key] and max(hi-lo for lo,hi in im.getextrema())>3,"Broken/blank RGB")
        cal={(r['usv_id'],r['frame_id']):r for r in rows(m/'GroundTruth/cameras.csv')}
        check(all(cal[k]['timestamp_utc']==times[k] for k in catalog),"Calibration mismatch")
        review['status']='structurally_valid';save()
        derive(m)
        hidden_now=set(); previously_seen=set(); occluded=set(); hidden_events=0; emerged=0
        unique=set(); observed=defaultdict(set); concurrent=defaultdict(set); hidden=Counter()
        for r in rows(m/'GroundTruth/visibility.csv'):
            k=r['observer_usv_id'],r['frame_id']; target=r['target_id']; triple=(*k,target)
            check(triple not in unique and target in ids and times[k]==r['timestamp_utc'] and r['mission_id']==m.name and r['scenario_id']==research['scenarioId'],"Broken GT join")
            unique.add(triple)
            ref=int(r['reference_pixels']); seen=int(r['visible_pixels'])
            check((seen>0)==(r['target_visible']=='1') and bool(r['bbox'])==(seen>0) and 0<=seen<=ref,"Invalid visibility semantics")
            if ref:
                with Image.open(m/r['mask']) as im:
                    check(im.size==catalog[k],"Wrong mask dimensions")
                    a=np.asarray(im);v=a[:,:,1]>0;s=a[:,:,0]>0
                    check(not np.any(v & ~s) and int(v.sum())==seen and int(s.sum())==ref,"Mask count mismatch")
                    check(abs(seen/ref-float(r['visible_ratio']))<1e-6 and abs(1-seen/ref-float(r['occlusion_ratio']))<1e-6,"Ratio mismatch")
                    if seen:
                        yy,xx=np.where(v)
                        check(list(map(int,r['bbox'].split()))==[xx.min(),yy.min(),xx.max()+1,yy.max()+1],"Box mismatch")
                    else:
                        hidden[(k[0],target)]+=1
                        if (k[0],target) not in hidden_now:hidden_events+=1
                        hidden_now.add((k[0],target))
                        if (k[0],target) in previously_seen:occluded.add((k[0],target))
                    if seen:previously_seen.add((k[0],target));hidden_now.discard((k[0],target))
                    if seen and (k[0],target) in occluded:
                        emerged+=1;occluded.remove((k[0],target))
            else:
                occluded.discard((k[0],target));previously_seen.discard((k[0],target));hidden_now.discard((k[0],target))
                check(not r['mask'] and not r['occlusion_ratio'],"Invalid out-of-view annotation")
            if seen:
                observed[k[0]].add(target);concurrent[r['simulation_tick'],target].add(k[0])
        check(len(unique)==len(catalog)*len(ids),"Incomplete frame-target matrix")
        tracks=defaultdict(set)
        for r in rows(m/'TargetTrajectories/poses.csv'):tracks[r['target_id']].add((r['x'],r['y'],r['z']))
        life=rows(m/'GroundTruth/lifecycle.csv') if (m/'GroundTruth/lifecycle.csv').exists() else []
        association=[r for r in life if r['event'] in ('associated','reacquired')]
        discovered=defaultdict(set)
        for event in rows(m/'search_observations.csv'):
            discovered[event['usv_id']].add(event['target_id'])
        stats=dict(per_boat={b['id']:len(discovered[b['id']]) for b in cfg['usvs']},
            joint_targets=len({t for (_,t),v in concurrent.items() if len(v)>1}),
            repeated_observers=sum(max(0,sum(t in o for o in discovered.values())-1) for t in ids),
            handoffs=sum(r['event']=='reacquired' and r['identity_correct']=='1' for r in association),
            association_attempts=len(association),association_correct=sum(r['identity_correct']=='1' for r in association),
            occlusion_events=hidden_events,reappearances_after_occlusion=emerged,moving=sum(len(v)>1 for v in tracks.values()),fully_occluded_frames=sum(hidden.values()),
            re_acquisition_events=sum(r['event']=='reacquired' for r in life),role_frames=roles,camera_frames=profiles)
        condition=(cfg['search'].get('trial') or {}).get('condition')
        if condition=='temporary_occlusion':check(emerged>0,"Missing in-view reappearance after complete occlusion")
        if condition=='overlap_observation':check(stats['joint_targets']>0,"No synchronous joint observation")
        if condition=='handoff_experiment' and cfg['search']['trial']['roleGroup']=='A':check(stats['handoffs']>0,"No verified handoff")
        (output/'trial_report.json').write_text(json.dumps(stats,indent=2))
        review.update(status='approved_for_dataset' if approve else 'label_validated',sha256=fingerprint(m))
        save();return stats
    except Exception as e:
        review['reason']=str(e);save();raise
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('mission',type=arg('raw'));p.add_argument('--approve',action='store_true')
    a=p.parse_args();print(validate(a.mission,a.approve))

