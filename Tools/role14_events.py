"""Offline mission events. Never feed evaluator events into the radio or controller."""
from collections import Counter
from role14_access import Path,read,sha,lines,ns,check,json

TYPES="""SEARCH_STARTED FIRST_VISIBLE FIRST_REPORT NEW_REGION_OBSERVED REPEATED_DISCOVERY SEARCH_TIMEOUT
RECOGNITION_REQUESTED CANDIDATE_RECEIVED MULTIVIEW_OBSERVATION TARGET_CONFIRMED TARGET_REJECTED INSUFFICIENT_EVIDENCE
TRACK_ACQUIRED TARGET_TURN OCCLUSION_STARTED OCCLUSION_ENDED TRACK_LOST REACQUIRED IDENTITY_SWITCH TRACK_FAILED
HANDOFF_REQUEST HANDOFF_ACCEPTED HANDOFF_COMPLETED HANDOFF_FAILED REACQUISITION_REQUEST COLLABORATIVE_RECOVERY""".split()
STATES=dict(PATROL='SEARCH_STARTED',ACQUIRE_TARGET='TRACK_ACQUIRED',TEMPORARILY_LOST='TRACK_LOST',
            REACQUIRE='REACQUIRED',TRACK_FAILED='TRACK_FAILED',HANDOFF_FAILED='HANDOFF_FAILED')
PROTOCOLS={'sensor_based','sensor_based_with_safety_shield','scripted_oracle','human_assisted','mixed_dependency'}

def intervals(spans,limit):
    total=last=0
    for a,b in sorted(spans):
        check(b>=a,'negative intervention')
        total+=max(0,min(limit,b)-max(a,last))
        last=max(last,b)
    return total

def classify(settings,shield):
    code=settings.get('protocol_id')
    if code not in PROTOCOLS:return 'unavailable'
    deps=sum([code=='human_assisted' or bool(settings.get('human_assisted')),
              code=='scripted_oracle' or bool(settings.get('oracle_high_level_dependency_count'))])
    if deps>1 or code=='mixed_dependency':return 'mixed_dependency'
    if code=='human_assisted' or settings.get('human_assisted'):return 'human_assisted'
    if deps:return 'scripted_oracle'
    return 'sensor_based_with_safety_shield' if shield else code

def audit(root):
    root=Path(root)
    def stream(name):return lines(root/name) if (root/name).is_file() else ()
    r=read(root/'mission_report.json');mid=r['missionId'];hz=r['simulationHz']
    start=ns(r['epochUtc']) if r.get('epochUtc') else 0
    at=lambda t:start+int(t)*10**9//hz
    end=start+round(r['elapsedSeconds']*1e9)
    roles={x['usvId']:x['role'] for x in r['usvs']}
    events={};frames={};active={};reports=set()
    settings=read(root/'capture_settings.json') if (root/'capture_settings.json').exists() else {}
    def emit(kind,source,u,when,ref):
        eid=sha([mid,u,source,kind,ref])
        events.setdefault(eid,dict(event_id=eid,event_type=kind,source_type=source,usv_id=u,
            role_id=roles.get(u),mission_id=mid,timestamp_ns=when,source_ref=ref))
    for u,role in roles.items():
        last=None;times=set()
        for x in stream(u+'/TaskEvents.jsonl'):
            check(x['mission_id']==mid and x['usv_id']==u,'foreign task')
            state=x['event_type'];k=(state,x.get('correlation_id'))
            times.add(x['simulation_tick'])
            if last!=k and state in STATES:
                emit(STATES[state],'local_algorithm',u,x['timestamp_ns'],x['event_id'])
            last=k
        active[role]=sum(min(10,max(0,round(r['elapsedSeconds']*hz)-t)) for t in times)/hz if times else None
        if role=='environment_search' and r['status']=='Timeout' and (root/'duration_profile.json').exists() and read(root/'duration_profile.json')['name']=='Search':
            emit('SEARCH_TIMEOUT','schedule',u,end,'duration_profile')
        for m in stream(u+'/Communication/messages.jsonl'):
            typ=m['message_type'];direction=m['direction'];kind=None
            if direction=='receive' and typ=='RECOGNITION_REQUEST':kind='CANDIDATE_RECEIVED'
            if direction=='send':
                kind={'RECOGNITION_REQUEST':'RECOGNITION_REQUESTED','HANDOFF_ACK':'HANDOFF_ACCEPTED',
                      'HANDOFF_REQUEST':'HANDOFF_REQUEST','REACQUISITION_REQUEST':'REACQUISITION_REQUEST'}.get(typ)
                if typ=='CANDIDATE_DISCOVERED' and u not in reports:reports.add(u);kind='FIRST_REPORT'
                if typ=='RECOGNITION_RESPONSE' and json.loads(m['payload']).get('result')=='insufficient_evidence':
                    kind='INSUFFICIENT_EVIDENCE'
            if kind:emit(kind,'role_message',u,m['creation_timestamp_ns' if direction=='send' else 'available_timestamp_ns'],m['message_id'])
    prev={};seen=set();views={};angles={};turning=set()
    for x in stream('TargetAnnotations/instances.jsonl'):
        u=x['usv_id'];t=x['simulation_tick'];target=x['target_id'];key=(u,target)
        check(x['mission_id']==mid,'foreign visibility')
        frames[u,x['frame_id']]=at(t)
        visible=x['target_visible'];occ=not visible and x.get('projected_pixels',0)>0
        was,blocked=prev.get(key,(False,False))
        viewers=views.setdefault((target,t),set())
        if visible:
            viewers.add(u)
            if x.get('heading_deg') is not None:
                heading=x['heading_deg']
                changed=was and key in angles and abs((heading-angles[key]+180)%360-180)>=10
                if changed and key not in turning:emit('TARGET_TURN','ground_truth',u,at(t),[target,t])
                if changed:turning.add(key)
                else:turning.discard(key)
                angles[key]=heading
            if not was:emit('REPEATED_DISCOVERY' if key in seen else 'FIRST_VISIBLE','ground_truth',u,at(t),[target,t])
            seen.add(key)
        if occ and not blocked:emit('OCCLUSION_STARTED','ground_truth',u,at(t),[target,t])
        if visible and blocked:emit('OCCLUSION_ENDED','ground_truth',u,at(t),[target,t])
        prev[key]=visible,occ
    last={}
    for (target,t),group in sorted(views.items()):
        if len(group)>1 and not last.get(target,False):emit('MULTIVIEW_OBSERVATION','ground_truth',None,at(t),[target,t,sorted(group)])
        last[target]=len(group)>1
    sh='ShieldInterceptions/records.jsonl'
    known=(root/sh).exists()
    if (root/'oracle_intervention_report.json').exists():
        record=read(root/'oracle_intervention_report.json')
        check(record['mission_id']==mid,'oracle summary mission')
        check(known and record['oracle_intervention_count']==sum(1 for _ in stream(sh)),'incomplete intervention log')
    interventions=[];spans=[];ef=set();ee=set()
    for i,x in enumerate(stream(sh)):
        u=x['usv_id'];tick=x['simulation_tick'];d=x['data'];a=at(tick);b=d.get('end_timestamp_ns')
        if b is not None:spans.append((a,b))
        affected=lambda ts:a<=ts and (b is None or ts<b)
        ff=sorted(f'{v}/{f}' for (v,f),s in frames.items() if affected(s))
        ev=sorted(k for k,e in events.items() if affected(e['timestamp_ns']))
        ef.update(ff);ee.update(ev)
        interventions.append(dict(intervention_id=sha([mid,i,x]),mission_id=mid,usv_id=u,role_id=roles.get(u),
            simulation_tick=tick,timestamp_ns=a,intervention_type='candidate_veto',intervention_reason=d.get('kind'),
            controller_source='SafetyAudit',original_control_command=None,overridden_control_command=None,
            intervention_start_time=a,intervention_end_time=b,intervention_duration=None if b is None else (b-a)/1e9,
            affected_frame_ids=ff,affected_task_event_ids=ev,oracle_dependency='C',impact='potential_impact',
            recovery_status='unavailable'))
    duration=intervals(spans,end)/1e9 if known and len(spans)==len(interventions) else None
    seconds=r['elapsedSeconds'];counts=Counter(e['event_type'] for e in events.values())
    return dict(mission_id=mid,protocol_id=classify(settings,interventions),task_start_ns=start or None,task_end_ns=end if start else None,
        status=r['status'],outcomes={k:int(r['status']==k) for k in ['Completed','Failed','Timeout','Stopped']},
        role_active_seconds_estimate=active,event_count=len(events),events_per_minute=len(events)*60/seconds if seconds else None,
        counts={k:counts[k] for k in TYPES},events=sorted(events.values(),key=lambda e:e['timestamp_ns']),
        interventions=interventions,oracle_intervention_count=len(interventions) if known else None,
        oracle_intervention_duration_s=duration,oracle_intervention_ratio=duration/seconds if seconds and duration is not None else None,
        oracle_affected_frame_count=len(ef) if known else None,oracle_affected_event_count=len(ee) if known else None,
        oracle_control_override_count=0 if known else None,oracle_high_level_dependency_count=settings.get('oracle_high_level_dependency_count'))

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument('mission');p.add_argument('output');p.add_argument('--protocol',choices=sorted(PROTOCOLS))
    args=p.parse_args();data=audit(args.mission)
    check(not args.protocol or args.protocol==data['protocol_id'],'protocol mismatch')
    with Path(args.output).open('x',encoding='utf8') as f:json.dump(data,f,ensure_ascii=False,indent=2)
