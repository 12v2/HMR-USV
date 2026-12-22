"""Build bounded, inclusive observation intervals. Geometry and future context are offline-only."""
from common import *
from frames import summary,mark,note
from itertools import groupby,combinations
import math,bisect

def spans(frames,key):
    for value,items in groupby(frames,key):
        if value: yield value,list(items)

def event(family,kind,seq,oid=None,**extra):
    a,b=seq[0],seq[-1]
    targets=[t for t in (oid,extra.get('other_target_id')) if t]
    visibility=Counter(f['labels'][o]['state'] for f in seq for o in targets)
    key='e_'+ident(a['mission_id'],a['usv_id'],family,kind,targets,a['simulation_tick'],b['simulation_tick'],
                   extra.get('observers'),extra.get('source_tick'))
    e=dict(event_id=key,mission_id=a['mission_id'],scenario_id=a['scenario_id'],usv_id=a['usv_id'],
           role_id=a['role_id'],sensor_id='rgb',group=a['group'],target_id=oid,
           instance_id=a['labels'][oid]['instance_id'] if oid else None,
           start_timestamp=a['timestamp_utc'],end_timestamp=b['timestamp_utc'],
           start_tick=a['simulation_tick'],end_tick=b['simulation_tick'],start_frame_id=a['frame_id'],end_frame_id=b['frame_id'],
           start_image_ref=a['image_ref'],end_image_ref=b['image_ref'],event_type=kind,family=family,
           visibility=dict(visibility) if targets else {'not_applicable':len(seq)},annotation_status='pending',
           source='offline_geometry' if targets else 'offline_metadata',allowed_for_inference=False,**extra)
    for f in seq:f['event_ids'].append(key)
    return e

def single(frames,ids,events):
    for oid in ids:
        last=None; blocked=False; gap=0; gap_states=set()
        for f in frames:
            l=f['labels'][oid]
            if l['target_visible']:
                if last is None:
                    mark(f,'K01',oid);note(f,'first_visible',oid)
                    events.append(event(EVENTS[0],'first_visible',[f],oid))
                elif gap:
                    mark(f,'K15',oid);note(f,'return_after_gap',oid);note(last,'before_gap',oid)
                    # D1 requires an uninterrupted, supported gap. Legacy V13 keeps its original policy.
                    audited='annotation_confidence' in l
                    if audited:blocked=gap_states=={'full'}
                    kind='return_after_occlusion' if blocked else 'return_after_no_projection'
                    if audited and not blocked and gap_states!={'no_projection'}:
                        kind='return_after_mixed_or_unresolved_gap'
                    if blocked:mark(f,'K09',oid)
                    events.append(event(EVENTS[4],kind,
                                        [f],oid,prior_visible_tick=last['simulation_tick'],missing_frames=gap,was_occluded=blocked))
                last=f;blocked=False;gap=0;gap_states.clear()
            elif last is not None:
                gap+=1; blocked|=l['state']=='full';gap_states.add(l['state'])
        for typ,seq in spans(frames,lambda f:f['labels'][oid]['state'] if f['labels'][oid]['state'] in ('full','no_projection') else None):
            if typ=='no_projection':
                if seq[0] is not frames[0]:note(seq[0],'left_projection',oid)
                continue
            note(seq[0],'occlusion_start',oid);note(seq[-1],'occlusion_end',oid)
            events.append(event(EVENTS[3],'full_occlusion',seq,oid))
        for typ,seq in spans(frames,lambda f:oid in f['tags'].get('K07',())):
            note(seq[0],'partial_onset',oid)
            events.append(event(EVENTS[3],'partial_occlusion',seq,oid))
        for tag,idx in [('K05',1),('K06',2)]:
            def motion(f):
                if oid not in f['tags'].get(tag,()):return None
                if tag=='K05':return 'turning'
                return 'acceleration' if f['labels'][oid]['speed_change_mps2']>0 else 'deceleration'
            for typ,seq in spans(frames,motion):
                visible=[f for f in seq if f['labels'][oid]['target_visible']]
                if visible:note(visible[0],'motion_'+typ,oid)
                measure='turn_rate_deg_s' if tag=='K05' else 'speed_change_mps2'
                events.append(event(EVENTS[idx],typ,seq,oid,peak_abs=max(abs(f['labels'][oid][measure]) for f in seq),
                                    measure=measure,visible_frames=len(visible)))
    for tag,typ in [('K12','complex_layout'),('K13','low_visibility'),('K14','glint_candidate')]:
        for _,seq in spans(frames,lambda f:tag in f['tags']):
            if tag=='K14':note(max(seq,key=lambda f:f['attributes']['glint_score']),'bright_patch')
            events.append(event(EVENTS[7],typ,seq,method='water_band_brightness_proxy' if tag=='K14' else 'scene_config'))
    for _,seq in spans(frames,lambda f:f.get('coverage',{}).get('new_cells',0)>0):
        events.append(event(EVENTS[8],'new_frustum_cells',seq,new_cells=sum(f['coverage']['new_cells'] for f in seq),
                            covered=seq[-1]['coverage']['covered_cells'],cells=seq[-1]['coverage']['cells']))
        note(max(seq,key=lambda f:f['coverage']['new_cells']),'coverage_growth')

def cross(a,b):
    return a[0]*b[1]-a[1]*b[0]
def sub(a,b):return a[0]-b[0],a[1]-b[1]
def intersection(a,b,c,d):
    u,v=sub(b,a),sub(d,c);det=cross(u,v)
    if abs(det)<1e-9 or abs(det)<.5*math.hypot(*u)*math.hypot(*v):return None
    w=sub(c,a);r,s=cross(w,v)/det,cross(w,u)/det
    if 0<=r<=1 and 0<=s<=1:return r,s
    return None

def crossings(tracks,rules):
    # Offline piecewise-linear intersections of the stored ground track segments, never fed to decisions.
    frames=tracks['USV_03']; horizon=int(rules['crossing_window_seconds']*50)
    def point(f,o):
        p=f['labels'][o]['position']
        return p['x'],p['z']
    times=[f['simulation_tick'] for f in frames]
    for a,b in combinations(sorted(frames[0]['labels']),2):
        last=-999
        for i in range(len(frames)-1):
            if times[i]-last<50:continue
            aa,ab=point(frames[i],a),point(frames[i+1],a)
            if math.dist(aa,ab)<.02:continue
            lo=bisect.bisect_left(times,times[i]-horizon)
            hi=min(len(times)-1,bisect.bisect_right(times,times[i]+horizon))
            for j in range(lo,hi):
                ba,bb=point(frames[j],b),point(frames[j+1],b)
                if math.dist(ba,bb)<.02:continue
                found=intersection(aa,ab,ba,bb)
                if not found:continue
                r,s=found
                t1=times[i]+r*(times[i+1]-times[i]);t2=times[j]+s*(times[j+1]-times[j])
                if abs(t1-t2)>50*rules['crossing_time_gap_seconds']:continue
                last=times[i]
                yield a,b,t1,t2
                break

def interactions(p,tracks,events,rules):
    for seq in tracks.values():
        ticks=[f['simulation_tick'] for f in seq]
        # Preserve every source relation instant, anchoring to the first onboard exposure at or after it.
        for a in parts(p/'MultiObjectInteraction'):
            t=a['simulation_tick'];i=bisect.bisect_left(ticks,t)
            if i==len(seq):continue
            first=seq[i];oid=a['target_id'];other=a['other_id']
            check(a['mission_id']==first['mission_id'] and a['scenario_id']==first['scenario_id'] and oid!=other,'interaction ID')
            if oid in first['visible'] and other in first['visible']:note(first,'traffic_relation',oid,other)
            events.append(event(EVENTS[5],a['behavior'],[first],oid,other_target_id=other,source_tick=t,
                                source_timestamp=a['timestamp_utc'],matching_error_s=(ticks[i]-t)/50))
    for a,b,t1,t2 in crossings(tracks,rules):
        for seq in tracks.values():
            block=[f for f in seq if min(t1,t2)-50*rules['interaction_seconds']<=f['simulation_tick']<=max(t1,t2)+50*rules['interaction_seconds']]
            if not block:continue
            joint=[f for f in block if a in f['visible'] and b in f['visible']]
            for f in joint:mark(f,'K10',a);mark(f,'K10',b)
            if joint:note(min(joint,key=lambda f:abs(f['simulation_tick']-(t1+t2)/2)),'track_intersection',a,b)
            events.append(event(EVENTS[5],'ground_track_intersection',block,a,other_target_id=b,passage_seconds=[t1/50,t2/50],
                                joint_frames=len(joint),method='observed_trajectory_segments_xz'))

def views(p,tracks,lookup,events):
    groups=defaultdict(list)
    output=[]
    for bundle in parts(p/'MultiViewCorrespondence'):
        oid=bundle['target_id'];t=bundle['simulation_tick'];members=[]
        for obs in sorted(bundle['observations'],key=lambda v:v['usv_id']):
            f=lookup[obs['usv_id'],t];l=f['labels'][oid]
            check(oid in f['visible'] and f['timestamp_utc']==obs['timestamp_utc']==bundle['timestamp_utc']
                  and l['instance_id']==bundle['physical_instance_id']==obs['physical_instance_id']
                  and obs['mission_id']==f['mission_id']==bundle['mission_id'] and obs['frame_id']==f['frame_id']
                  and obs['target_id']==oid and obs['role_id']==f['role_id'] and f['image_ref'].endswith('/'+obs['image_ref']), 'view mismatch')
            mark(f,'K11',oid)
            members.append(f)
        who=tuple(f['usv_id'] for f in members)
        check(len(who)==len(set(who))>=2 and who==tuple(b for b in tracks if (b,t) in lookup and oid in lookup[b,t]['visible']),'observer set')
        groups[oid,who].append((members,bundle['maximum_aspect_difference']))
    for (oid,who),rows_ in sorted(groups.items()):
        stride=math.lcm(*(tracks[b][1]['simulation_tick'] for b in who))
        for _,seg in groupby(enumerate(rows_),lambda x:x[1][0][0]['simulation_tick']-x[0]*stride):
            group=[q for _,q in seg];seq=[ms[0] for ms,angle in group]
            evidence=[dict(usv_id=b,role_id=ms['role_id'],start_frame_id=ms['frame_id'],end_frame_id=group[-1][0][i]['frame_id'],
                           start_image_ref=ms['image_ref'],end_image_ref=group[-1][0][i]['image_ref'])
                      for i,(b,ms) in enumerate(zip(who,group[0][0]))]
            e=event(EVENTS[6],'same_instance_simultaneous',seq,oid,observers=list(who),observer_ranges=evidence,
                    observation_count=len(group),common_stride_ticks=stride)
            events.append(e)
            for i,(members,angle) in enumerate(group):
                f=members[0]
                for v in members[1:]:v['event_ids'].append(e['event_id'])
                if i==0 or (len(members)==3 and i*stride%500==0):
                    for v in members:note(v,'shared_observation',oid)
                output.append((members,oid,angle,e['event_id']))
    want={(t,o) for b,t in lookup for o in lookup[b,t]['visible'] if sum((other,t) in lookup and o in lookup[other,t]['visible'] for other in BOATS)>=2}
    check(len(want)==len(output) and want=={(ms[0]['simulation_tick'],o)for ms,o,_,_ in output},'missing shared view')
    return sorted(output,key=lambda x:(x[0][0]['simulation_tick'],x[1]))

def derive(raw,m,settings,tracks,lookup,rules):
    evs=[]
    for seq in tracks.values():single(seq,sorted(settings['instance_ids']),evs)
    p=raw/m['source']
    interactions(p,tracks,evs,rules)
    links=views(p,tracks,lookup,evs)
    chains=[]
    for chain in records(raw/'MaritimeV12Reviews'/m['mission_id']/'role_chains.jsonl'):
        oid=chain['target_id']
        members=[lookup[q['usv_id'],q['simulation_tick']] for q in chain['observations']]
        check([q['usv_id']for q in members]==list(BOATS) and members[0]['simulation_tick']<members[1]['simulation_tick']<members[2]['simulation_tick'],'chain order')
        for q,v in zip(members,chain['observations']):
            check(v['mission_id']==q['mission_id'] and v['frame_id']==q['frame_id'] and v['timestamp_utc']==q['timestamp_utc']
                  and oid in q['visible'] and v['target_id']==oid and v['instance_id']==q['labels'][oid]['instance_id']==chain['physical_instance_id'],'chain target')
            mark(q,'K15',oid);note(q,'role_chain',oid)
        chains.append((oid,members))
    for f in lookup.values():
        for tag in ('K05','K06'):
            if tag in f['tags']:
                f['tags'][tag].intersection_update(f['visible'])
                if not f['tags'][tag]:del f['tags'][tag]
    check(len(set(e['event_id']for e in evs))==len(evs),'duplicate event ID')
    return sorted(evs,key=lambda e:(e['start_tick'],e['event_id'])),links,chains

