"""Offline E3-A cohort audit. Output is append-only and never a training release."""
import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from pathlib import Path
from datetime import datetime,timezone
from hmr_storage import paths, safe_join
from role14_access import Archive,ROOT,check,encode,lines,read
from role14_e3a_events import index,intervals,multiview,summarize,RULES,MOTION
from role14_e3a_temporal import audit_temporal
from role14_e3a_chains import audit_chains

def digest(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()


def snapshot(raw):
    # Read-only guard covering all files. Digests of individual RGBs are in frames.jsonl.
    h=hashlib.sha256()
    for p in sorted(raw.rglob('*')):
        if p.is_file():
            stat=p.stat()
            h.update(encode([p.relative_to(raw).as_posix(),stat.st_size,stat.st_mtime_ns]).encode())
    return h.hexdigest()


def dump(out,obj):
    with out.open('x',encoding='utf8',newline='\n') as fp:
        json.dump(obj,fp,ensure_ascii=False,allow_nan=False,indent=2)
        fp.write('\n')


def write_rows(out,rows,common):
    with out.open('x',encoding='utf8',newline='\n') as fp:
        for row in rows:
            fp.write(encode({**row,**common})+'\n')


def gap_details(seq,runs,missing,hz):
    lookup={(r['usv_id'],r['target_id'],r['end_frame']):r for r in runs}
    onset={(r['usv_id'],r['target_id'],r['start_frame']):r for r in runs}
    for g in missing:
        u,t=g['usv_id'],g['target_id']
        fs=seq[u]
        g['context_222']=False
        if g['kind']!='reappearance':continue
        before=lookup[u,t,g['before_frame']]
        after=onset[u,t,g['after_frame']]
        g.update(before_frames=before['frames'],after_frames=after['frames'],
                 lower_bound_s=(fs[g['last_missing_frame']-1]['simulation_tick']-g['first_missing_tick'])/hz,
                 upper_bound_s=(after['start_tick']-before['end_tick'])/hz,
                 context_222=min(before['frames'],g['missing_frames'],after['frames'])>=2)


def check_d4(storage,cfg,a,missing,groups,chain):
    old=storage.resolve(cfg['historical_d4']+'/'+a.mid,'roles')
    historical=read(old/'manifest.json')
    check(historical['mission_id']==a.mid,'wrong D4 manifest')
    def signature(g):
        return (g['usv_id'],g['target_id'],g['kind'],g['cause'],g['first_missing_tick'],len(g['missing_uids']))
    check(Counter(map(signature,missing))==Counter(map(signature,lines(old/'gaps.jsonl'))),'D4 gap drift')
    def pair(g): return (g['simulation_tick'],g['target_id'])
    check(Counter(map(pair,groups))==Counter(map(pair,lines(old/'multiview.jsonl'))),'D4 multiview drift')
    check({c['correlation_id']:(c['status'],c['classification'],c['anchors_all_visible']) for c in chain['chains']}==
          {c['correlation_id']:(c['outcome'],c['classification_result'],c['anchor_rgb_all_visible']) for c in lines(old/'chains.jsonl')},'D4 task drift')


def run_one(storage,cfg,code,raw,out):
    a=Archive(raw)
    check(a.sc==cfg['scenario_id'],'scenario mismatch')
    starting=snapshot(raw)
    print(code,'geometry, masks, target poses',flush=True)
    seq,problems=index(a)
    frames=[f for fs in seq.values() for f in fs]
    common=dict(mission_id=a.mid,scenario_id=a.sc,source_edition=code,allowed_for_inference=False,
                human_verified=False,scope='offline_audit_only')
    dest=safe_join(out,code)
    dest.mkdir()
    print(code,'RGB and temporal checks',flush=True)
    temporal=audit_temporal(raw,frames)
    problems.extend(dict(error=s) for s in temporal['issues'])
    for f,x in zip(frames,temporal.pop('frames'),strict=True):
        check((x['usv_id'],x['frame_id'])==(f['usv_id'],f['frame_id']),'wrong frame')
        f.update(x)
        if not x['valid']:
            for lab in f['labels'].values():
                lab.update(grade='D',flags=['invalid_rgb'])
    write_rows(dest/'frames.jsonl',frames,common)
    write_rows(dest/'issues.jsonl',problems,common)
    # Never bridge invalid frames into a gap/return or promote a damaged timeline.
    check(not problems,'invalid evidence; inspect quarantined rows in '+str(dest))
    runs,missing=intervals(seq,a.hz)
    gap_details(seq,runs,missing,a.hz)
    groups=multiview(seq)
    stats,targets=summarize(seq,runs,missing,groups)
    chains=audit_chains(raw,frames)
    if code=='D':
        check(temporal['windows']['d3_verified'],'reference D3 is required')
        check_d4(storage,cfg,a,missing,groups,chains)
    for name,items in [('visibility',runs),('gaps',missing),('multiview',groups),
                       ('targets',targets),('task_timeline',chains['timeline']),('chains',chains['chains'])]:
        write_rows(dest/(name+'.jsonl'),items,common)
    tc=next(u for u,v in a.mapping.items() if v=='target_tracking')
    returns=[g for g in missing if g['kind']=='reappearance']
    focus=[g for g in returns if g['usv_id']==tc and g['cause']=='full_occlusion']
    three=[g for g in groups if len(g['visible_usvs'])==3]
    check(len(frames)*a.report['targets']==stats['labels'] and stats['visible']==sum(r['frames'] for r in runs)
          and len(three)==sum(stats['qualified_hist'].values()),'bad denominators')
    source_hash={rel:digest(raw/rel) for rel in ['mission_report.json','mission_config.json',
        'TargetAnnotations/instances.jsonl','TargetAnnotations/visibility_audit.jsonl','TargetTrajectories/rgb_poses.jsonl',
        'GroundTruth/cameras.csv','DynamicObstacleObservations/records.jsonl','DynamicObstacleGroundTruth/records.jsonl']+
        [u+'/'+rel for u in sorted(a.mapping) for rel in ('RGB/frames.csv','TaskEvents.jsonl','Communication/messages.jsonl')]}
    check(snapshot(raw)==starting,'source changed during audit')
    result=dict(**common,clock_hz=a.hz,seconds=a.report['elapsedSeconds'],target_count=a.report['targets'],
        raw_ref=raw.relative_to(storage.raw).as_posix(),file_metadata_digest=starting,source_sha256=source_hash,
        rgb=len(frames),mask_count=sum(bool(l['mask_ref']) for f in frames for l in f['labels'].values()),
        gps=sum(len(a.sensors[u,'gps']) for u in seq),imu=sum(len(a.sensors[u,'imu']) for u in seq),
        tracking_boat=tc,temporal=temporal,communication=chains['summary'],stats=stats,
        returns=len(returns),tracking_full=len(focus),tracking_context=sum(g['context_222'] for g in focus),
        gap_types=Counter(g['kind'] for g in missing),d4_crosscheck=code=='D',
        all_visible_chains=sum(c['anchors_all_visible'] is True and c['same_instance'] is True for c in chains['chains']))
    dump(dest/'summary.json',result)
    print(code,len(frames),stats['grades'],result['returns'],result['tracking_context'],chains['summary'],flush=True)
    return result


def run(cfg_path,name):
    storage=paths()
    cfg=read(cfg_path)
    check(list(cfg['missions'])==['D','E1','E2'] and len(set(cfg['missions'].values()))==3,'cohort')
    check(not set(cfg['excluded']) & set(cfg['missions'].values()),'overlapping exclusions')
    raw_root=cfg['collection']+'/'+cfg['scenario_id']+'/'
    out=storage.resolve(cfg['report_root']+'/'+name,'experiments',True)
    out.mkdir(exist_ok=False,parents=True)
    try:
        dump(out/'cohort.json',cfg)
        excluded=[]
        for mid in cfg['excluded']:
            folder=storage.raw_ref(raw_root+mid)
            r=read(folder/'mission_report.json')
            check(r['missionId']==mid and r['status']!='Completed','unexpected exclusion')
            excluded.append(dict(mission_id=mid,status=r['status'],seconds=r['elapsedSeconds'],
                            rgb=len(list(folder.glob('USV_*/RGB/frame_*.png'))),reason=r.get('error') or None))
        runs={code:run_one(storage,cfg,code,storage.raw_ref(raw_root+mid),out)
              for code,mid in cfg['missions'].items()}
        dump(out/'audit.json',dict(version=cfg['version'],scope='offline_audit_only',allowed_for_inference=False,
            human_verified=False,rules=RULES,partial_threshold=MOTION['min_partial_occlusion'],
            excluded=excluded,runs=runs,relative_raw=Path(os.path.relpath(storage.raw,out)).as_posix()))
        print(out,flush=True)
    except Exception as exc:
        dump(out/'FAILED.json',dict(status='invalid_or_interrupted',reason=str(exc),allowed_for_inference=False))
        raise
    return out


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--config',type=Path,default=ROOT/'Configs/role14_e3a.json')
    p.add_argument('--edition',default='audit_'+datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S_%f'))
    p.add_argument('--data-only',action='store_true')
    args=p.parse_args()
    result=run(args.config,args.edition)
    if not args.data_only:
        from role14_e3a_report import publish
        publish(result)
