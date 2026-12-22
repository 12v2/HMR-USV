"""E3-D1. Task-specific offline audit of a sealed E3-C run. No training inputs."""
import argparse
import os
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from hmr_storage import paths, safe_join
from role14_access import check, read, lines, trusted_file, ns, encode
from role14_e3a import digest, dump, snapshot, write_rows
from role14_e3b import S, R, T, OFFLINE

HERE = Path(__file__).resolve()
ROLE_KEYS = ('mission_id','scenario_id','usv_id','role_id','sensor_id','frame_id',
             'frame_uid','simulation_tick','timestamp_utc','image_ref')
REQUESTS = {R: {'RECOGNITION_REQUEST'}, T: {'TRACKING_REQUEST','HANDOFF_REQUEST'}}
INSPECT = {'inspect_context','inspect_pass','inspect_detail'}


def unique(rows, key):
    result = {}
    for x in rows:
        k = key(x)
        check(k not in result, 'duplicate key '+str(k))
        result[k] = x
    return result


def seal(folder):
    hashes = {}
    for line in trusted_file(folder,'SHA256SUMS').read_text(encoding='utf8').splitlines():
        h,name = line.split('  ',1)
        check(name not in hashes and digest(trusted_file(folder,name))==h,'source digest '+name)
        hashes[name] = h
    check(not (folder/'FAILED.json').exists(),'failed E3-C run')
    return hashes


def clock(event):
    """Exposure precedes Capture and Sense in a single MissionRunner tick."""
    rgb,t,m = event['rgb_tick'],event['tick'],event['measurement_tick']
    check(0 <= rgb <= t and -1 <= m <= t,'invalid task clock')
    return dict(event_after_rgb=t>rgb, measurement_after_rgb=m>rgb,
                same_tick_post_exposure=t==rgb, usable_at_linked_exposure=False,
                earliest_later_tick=t+1)


def arrived(msg, boat, cid, decision_ns):
    # The request initiates a persistent task. Expiry applies to reception, not its subsequent history.
    return (msg['recipient']==boat and msg['correlation_id']==cid and
            msg['creation_timestamp_ns']<=msg['send_timestamp_ns']<=msg['receive_timestamp_ns']
            <=msg['available_timestamp_ns']<msg['expiry_timestamp_ns'] and
            msg['available_timestamp_ns']<decision_ns)


def search(f):
    if not f['visible_ids']:
        return 'empty_context'
    if f['first_ids']:
        return 'first_visible'
    return 'multiple' if len(f['visible_ids'])>1 else 'single'


def score(group):
    # Classify only the assigned instance; never substitute another visible vessel.
    if not all(x['policy']=='track_hold' for x in group):
        return 'not_hold'
    keys = {(x['correlation_id'],x['local_track_id'],x['target_id'],x['instance_id']) for x in group}
    if len(keys)!=1 or not all(next(iter(keys))) or any(x['binding']!='matched' for x in group):
        return 'unresolved'
    grades = [x['evidence'] for x in group]
    if 'N' in grades:
        return 'gap'
    if any(g not in ('A','B','C') for g in grades):
        return 'unresolved'
    return max(grades)


def classify_views(v,chains):
    candidates = [c for c in chains if c['same_instance'] is True and c['communication_closed']
                  and not c['track_conflicts'] and c['target_id']==v['target_id']
                  and any(s['instance_id']==v['instance_id'] for s in c['stages'])]
    # The last tracking update is not part of the handoff interval.
    return [c['correlation_id'] for c in candidates if c['ack_tick'] is not None
            and c['start_tick']<=v['simulation_tick']<=c['ack_tick']]


def evaluate(src,out,st):
    hashes=seal(src)
    def source(name):
        check(name in hashes,'unsealed input '+name)
        return trusted_file(src,name)

    summary=read(source('role_summary.json'))
    audit=read(source('audit/E3C/summary.json'))
    review=read(source('review/summary.json'))
    mid,sc=summary['mission_id'],summary['scenario_id']
    common=dict(mission_id=mid,scenario_id=sc,**OFFLINE)
    def rows(name):
        for x in lines(source(name+'.jsonl')):
            check(all(x.get(k)==v for k,v in common.items()),'scope or mission mismatch '+name)
            yield x
    raw=st.raw_ref(review['raw_ref'])
    check(raw.name==mid and all(x['mission_id']==mid and x['scenario_id']==sc for x in (audit,review))
          and review['source_edition']=='E3C' and snapshot(raw)==audit['file_metadata_digest'],'archive drift')
    for name,h in audit['source_sha256'].items():
        check(digest(trusted_file(raw,name))==h,'raw metadata digest '+name)
    hz=review['clock_hz']
    frames=list(rows('review/frames'))
    by_uid=unique(frames,lambda f:f['frame_uid'])
    key=lambda x:(x['usv_id'],x['frame_id'])
    by_key=unique(frames,key)
    check(len(frames)==summary['rgb']==audit['rgb'] and hz==50,'frame total or clock')
    base=ns(frames[0]['timestamp_utc'])-frames[0]['simulation_tick']*1000000000//hz
    def stamp(t):
        return base+t*1000000000//hz
    objects=unique(rows('review/objects'),lambda o:(o['frame_uid'],o['target_id']))
    check(len(objects)==len(frames)*review['targets'],'annotation count')
    for f in frames:
        check(stamp(f['simulation_tick'])==ns(f['timestamp_utc']) and f['valid'],'RGB clock/integrity')
    chains=list(rows('audit/E3C/chains'))
    chain=unique(chains,lambda c:c['correlation_id'])
    timeline=list(rows('audit/E3C/task_timeline'))
    actions={}
    inbox=defaultdict(list)
    received=[]
    for u,stat in summary['actions'].items():
        path=trusted_file(raw,u+'/RoleCapture.jsonl')
        check(digest(path)==stat['sha256'],'changed camera actions')
        for x in lines(path):
            f=by_key[key(x)]
            check(x['usv_id']==u and key(x) not in actions and x['allowed_for_inference'] is False
                  and all(x[k]==f[k] for k in ROLE_KEYS if k not in ('frame_uid','image_ref'))
                  and -1<=x['cue_tick']<=x['simulation_tick'],'action alignment')
            actions[key(x)]=x
        for m in lines(trusted_file(raw,u+'/Communication/messages.jsonl')):
            if m['direction']!='receive' or m['message_type']=='PEER_STATUS':
                continue
            cid=m['correlation_id']
            check(m['mission_id']==mid and m['scenario_id']==sc and m['usv_id']==u
                  and m['delivery_status']=='delivered' and stamp(m['simulation_tick'])==m['available_timestamp_ns']
                  and arrived(m,u,cid,m['available_timestamp_ns']+1),'message clock/recipient')
            inbox[u,cid].append(m)
            received.append(m)
    check(len(actions)==len(frames),'missing exposure actions')
    deliveries=unique(received,lambda m:m['message_id'])
    for c in chains:
        for s in c['stages']:
            if s['available_tick'] is None:
                continue
            m=deliveries[s['message_id']]
            check(m['correlation_id']==c['correlation_id'] and m['message_type']==s['message_type']
                  and m['recipient']==s['recipient'] and m['sender']==s['usv_id']
                  and m['simulation_tick']==s['available_tick'] and m['send_tick']==s['tick'],'stage/receipt')
    timing=[]
    fixes=defaultdict(list)
    for e in timeline:
        f=by_key[key(e)]
        check(e['rgb_tick']==f['simulation_tick'] and e['timestamp_ns']==stamp(e['tick'])
              and e['tick']==e['simulation_tick'] and e['role_id']==f['role_id'],'event time')
        timing.append(dict(e,frame_uid=f['frame_uid'],timestamp_utc=f['timestamp_utc'],sensor_id='rgb',**clock(e)))
        if e['association']=='exact_local_observation':
            fixes[e['usv_id'],e['correlation_id'],e['local_track_id'],e['measurement_tick']].append(e)

    def bind(x):
        u,cid,local,t=x['usv_id'],x['correlation_id'],x['local_track_id'],x['simulation_tick']
        if not cid or cid not in chain:
            return 'no_chain',None
        c=chain[cid]
        if c['same_instance'] is False or c['track_conflicts']:
            return 'identity_conflict',None
        if not any(m['message_type'] in REQUESTS[x['role_id']] and arrived(m,u,cid,stamp(t))
                   for m in inbox[u,cid]):
            return 'request_unavailable',None
        if not local or x['cue_tick']<0:
            return 'awaiting_local',None
        matches=[e for e in fixes[u,cid,local,x['cue_tick']] if e['tick']<t]
        if not matches:
            return 'no_prior_fix',None
        pairs={(e['target_id'],e['instance_id']) for e in matches}
        if len(pairs)!=1 or not c['target_id'] or c['target_id']!=matches[0]['target_id']:
            return 'ambiguous_identity',None
        return 'matched',matches[-1]

    result=[]
    for f in frames:
        x=actions[key(f)]
        row={k:f[k] for k in ROLE_KEYS}
        row.update({k:x[k] for k in ('policy','task_state','correlation_id','local_track_id','cue_tick')})
        row.update(image={k:f[k] for k in ('valid','size','adjacent_exact','similarity_alert',
                   'sharpness_lap_var','luma_mean','dark_fraction','bright_fraction')},
                   binding='not_assigned',target_id=None,instance_id=None,evidence=None,
                   task_type=x['policy'],visual_target_count=len(f['visible_ids']))
        if f['role_id']==S:
            row.update(task_type=search(f),first_ids=f['first_ids'],far_ids=f['far_ids'],
                       visible_ids=f['visible_ids'],legacy_grade=f['search_grade'])
        elif x['policy'] in INSPECT or x['policy']=='track_hold':
            status,e=bind(x)
            row['binding']=status
            if e:
                obj=objects[f['frame_uid'],e['target_id']]
                check(obj['instance_id']==e['instance_id'] and key(obj)==key(f),'target/instance mismatch')
                row.update({k:obj[k] for k in ('target_id','instance_id','class_name','bbox_xyxy',
                    'visible_pixels','state','flags','angle_band','distance_band','geometry_grade')})
                row.update(fix_event_id=e['event_id'],fix_tick=e['tick'],classification_confirmed=False,
                           evidence=obj['recognition_grade'] if f['role_id']==R else obj['grade'])
        result.append(row)
    indexed=unique(result,lambda x:x['frame_uid'])
    windows=[]
    for w in rows('review/tracking'):
        group=[indexed[k] for k in w['frame_uids']]
        first,last=group[0],group[-1]
        check(len(group)==6 and first['frame_uid']==w['frame_uid'] and last['simulation_tick']-first['simulation_tick']==hz
              and last['frame_id']==w['end_frame_id'] and all(x['role_id']==T and x['usv_id']==w['usv_id']
              and x['frame_id']==w['frame_id']+i and x['simulation_tick']==w['simulation_tick']+i*hz//5
              for i,x in enumerate(group)),'window continuity')
        grade=score(group)
        assigned=grade not in ('not_hold','unresolved')
        record={k:w[k] for k in ROLE_KEYS+('end_frame_id','end_tick','end_timestamp_utc','frame_uids','ordered_frame_refs')}
        record.update({k:first[k] if assigned else None for k in ('correlation_id','local_track_id','target_id','instance_id')})
        record.update(task_grade=grade,scene_grade=w['grade'],frame_evidence=[x['evidence'] for x in group],
                      policies=[x['policy'] for x in group],scene_continuous_A_ids=w['continuous_A_ids'])
        windows.append(record)
    tracking=[x for x in result if x['role_id']==T]
    check(len(windows)==max(len(tracking)-5,0) and
          {w['frame_id'] for w in windows}==set(range(1,len(windows)+1)),'window count')

    # One event per uninterrupted local assignment. Sliding windows never increment this count.
    episodes=[]
    prev=None
    for x in sorted(tracking,key=lambda x:x['frame_id']):
        identity=(x['correlation_id'],x['local_track_id'],x['instance_id'])
        if x['binding']!='matched':
            prev=None
            continue
        if prev!=identity:
            episodes.append(dict({k:x[k] for k in ROLE_KEYS+('correlation_id','local_track_id','target_id','instance_id')},
                                 frames=0,visible=0,clear=0))
        ep=episodes[-1]
        ep.update(end_frame_id=x['frame_id'],end_tick=x['simulation_tick'],end_timestamp_utc=x['timestamp_utc'])
        ep['frames']+=1
        ep['visible']+=int(x['evidence']!='N')
        ep['clear']+=int(x['evidence']=='A')
        prev=identity

    views=[]
    for v in rows('review/multiview'):
        links=classify_views(v,chains)
        check(len(v['views']) in (2,3),'multi-view size')
        for z in v['views']:
            o=objects[z['frame_uid'],v['target_id']]
            z.update(target_id=v['target_id'],bbox_xyxy=o['bbox_xyxy'])
            check(o['target_visible'] and o['instance_id']==v['instance_id']
                  and o['simulation_tick']==v['simulation_tick'] and key(o)==key(z),'view identity')
        views.append(dict(v,handoff_chain_ids=links,view_type='handoff_interval' if links else 'ordinary'))
    gaps=[g for g in rows('audit/E3C/gaps') if g['role_id']==T and g['kind']=='reappearance']
    unique(gaps,lambda g:g['gap_id'])
    for name,data in [('frames',result),('windows',windows),('episodes',episodes),('views',views),
                      ('gaps',gaps),('timing',timing)]:
        write_rows(out/(name+'.jsonl'),data,common)
    search_rows=[x for x in result if x['role_id']==S]
    attempts=[x for x in result if x['policy'] in INSPECT]
    valid=[x for x in attempts if x['binding']=='matched']
    three=[v for v in views if len(v['views'])==3]
    hand=[v for v in three if v['handoff_chain_ids']]
    metrics=dict(common,version='E3-D1.1',source=src.relative_to(st.experiments).as_posix(),
        source_manifest_sha256=digest(src/'SHA256SUMS'),tool_sha256=digest(HERE),template_sha256=digest(HERE.with_suffix('.html')),
        rgb=len(result),clock_hz=hz,raw_ref=review['raw_ref'],roles={k:v['role'] for k,v in summary['actions'].items()},
        search=Counter(x['task_type'] for x in search_rows),
        recognition=dict(attempt_frames=len(attempts),binding=Counter(x['binding'] for x in attempts),
                         designated=Counter(x['evidence'] for x in valid),classes=Counter(x['class_name'] for x in valid),
                         scene=next(r['samples'] for r in review['boats'].values() if r['role']==R),
                         confirmed_replies=sum(c['classification_confirmed'] for c in chains)),
        tracking=dict(windows=len(windows),task=Counter(x['task_grade'] for x in windows),
                      scene=Counter(x['scene_grade'] for x in windows),episodes=len(episodes),
                      distinct=len({e['instance_id'] for e in episodes}),returns=Counter(g['cause'] for g in gaps)),
        cooperation=dict(three=len(three),within_handoff=len(hand),other=len(three)-len(hand),
                         chains=len(chains),closed=sum(c['communication_closed'] for c in chains),
                         same_instance=sum(c['same_instance'] is True for c in chains),
                         different_targets=len({c['target_id'] for c in chains if c['same_instance'] is True})),
        timing=dict(events=len(timing),post=sum(x['event_after_rgb'] for x in timing),
                    same_tick=sum(x['same_tick_post_exposure'] for x in timing),
                    later_fix=sum(x['measurement_after_rgb'] for x in timing),task_receipts=len(received)))
    check(snapshot(raw)==audit['file_metadata_digest'],'source changed during review')
    dump(out/'summary.json',metrics)
    return dict(summary=metrics,frames=result,windows=windows,episodes=episodes,
                multi=[{k:v[k] for k in ('simulation_tick','target_id','views','view_type','handoff_chain_ids')} for v in three],
                raw=os.path.relpath(raw,out).replace(os.sep,'/'),source=os.path.relpath(src,out).replace(os.sep,'/'))


def generate(src,run_id=None):
    st=paths()
    src=Path(src).resolve()
    check(src.parent==(st.experiments/'Role14/E3C').resolve() and
          re.fullmatch(r'\d{8}T\d{6}_\d{6}Z',src.name),'expected E3C run folder')
    name=run_id or datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ')
    out=st.resolve('Role14/E3D1/'+name,'experiments',True)
    out.mkdir(exist_ok=False,parents=True)
    try:
        data=evaluate(src,out,st)
        page=HERE.with_suffix('.html').read_text(encoding='utf8')
        with (out/'index.html').open('x',encoding='utf8') as fp:
            fp.write(page.replace('/*DATA*/null',encode(data).replace('<','\\u003c')))
        with (out/'SHA256SUMS').open('x',encoding='utf8') as fp:
            for f in sorted(out.iterdir()):
                if f.name!='SHA256SUMS':
                    fp.write(digest(f)+'  '+f.name+'\n')
        print(out/'index.html',flush=True)
        return out
    except BaseException as exc:
        dump(out/'FAILED.json',dict(**OFFLINE,error=str(exc)))
        raise


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run',help='Existing E3-C report directory name, e.g. YYYYMMDDThhmmss_ffffffZ')
    generate(safe_join(paths().experiments/'Role14/E3C',parser.parse_args().run))
