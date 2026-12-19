"""Explicit closed missions only. No writes to input archives."""
import argparse, shutil
from collections import Counter
from itertools import permutations
import numpy as np
from role14_access import *
from benchmark_split import verify_groups
from role14_review import Review,RULES

def write(p,x):
    p.parent.mkdir(parents=True,exist_ok=True)
    with p.open('x',encoding='utf8') as f:f.write(encode(x)+'\n')

def matrix():
    combos=POLICY['rotations']
    check({tuple(x['roles']) for x in combos}==set(permutations(RULE)) and len(combos)==6,'six assignments')
    return [dict(rotation=r['name'],assignment=dict(zip(sorted(BOATS),r['roles'])),camera=c,delay_ms=d,
        pair='same_layout_seed',execute=False) for r in combos for c in ('physical_fixed','identical') for d in (60,240)]

def inspect(a):
    a.labels=defaultdict(dict);a.cam={};a.poses={};a.features={};a.parts=set();a.assets=set();a.moves=set()
    for c in rows(a.p/'GroundTruth/cameras.csv'):
        u=c['usv_id']
        if u not in BOATS:continue
        i=int(c['frame_id']);k=u,i
        check(k not in a.cam and c['timestamp_utc']==a.sensors[u,'rgb'][i-1]['timestamp_utc'] and c['mission_id']==a.mid,'camera key')
        check(all(math.isfinite(float(c[t])) for t in 'fx fy cx cy hfov_deg vfov_deg mount_x mount_y mount_z mount_qx mount_qy mount_qz mount_qw world_x world_y world_z world_qx world_qy world_qz world_qw'.split()) and min(float(c[t]) for t in ['fx','fy'])>0,'calibration')
        a.cam[k]=c
    for t in lines(a.p/'TargetTrajectories/rgb_poses.jsonl'):
        k=t['simulation_tick'],t['target_id']
        check(t['mission_id']==a.mid and k not in a.poses and ns(t['timestamp_utc'])==a.clock(k[0]),'pose key')
        a.poses[k]=t
    identity={}
    for x in lines(a.p/'TargetAnnotations/instances.jsonl'):
        u,i,t=x['usv_id'],x['frame_id'],x['target_id'];k=u,i
        c=a.cam[k];tick=x['simulation_tick'];b=x['bbox_xyxy']
        pose=a.poses[tick,t]
        check(x['mission_id']==a.mid and x['scenario_id']==a.sc and x['timestamp_utc']==c['timestamp_utc']==pose['timestamp_utc'] and
            x['role_id']==a.mapping[u] and t not in a.labels[k] and x['image_ref']==f'{u}/RGB/frame_{i:06d}.png' and
            all(abs(x['position'][z]-pose[z])<.001 for z in 'xyz'),'label alignment')
        check(identity.setdefault(t,(x['instance_id'],x['asset'],x['visual_class']))==(x['instance_id'],x['asset'],x['visual_class']),'identity switch')
        check(bool(b)==x['target_visible']==(x['visible_pixels']>0) and (not b or
              (0<=b[0]<b[2]<=int(c['width']) and 0<=b[1]<b[3]<=int(c['height']) and 0<=x['occlusion_ratio']<=1)),'invalid bbox')
        if x['mask_ref']:
            with Image.open(trusted_file(a.p,x['mask_ref'])) as mask:
                mask.load()
                check(mask.size==(int(c['width']),int(c['height'])) and mask.format=='PNG','mask')
        else:check(not b,'missing mask')
        a.labels[k][t]=x;a.parts.add(x['instance_id']);a.assets.add(x['asset']);a.moves.add(x['motion'])
    check(len(a.parts)==len(identity)>0,'nonunique instance')
    a.nav=defaultdict(dict)
    for x in lines(a.p/'NavigationLogs/state.jsonl'):a.nav[x['usv_id']][x['simulation_tick']]=x['avoidance']
    a.states={}
    for u in sorted(BOATS):
        a.states[u]=rows(a.p/u/'Platform/state.csv')
        for i,r in enumerate(a.sensors[u,'rgb'],1):
            c=a.cam[u,i]
            check(a.labels[u,i].keys()==identity.keys(),'missing labels')
            with Image.open(a.image(u,i)) as im:
                im.load()
                check(im.format=='PNG' and im.size==(int(c['width']),int(c['height'])) and im.mode in ('RGB','RGBA'),'decode')
                thumb=np.asarray(im.convert('L').resize((17,12)))
                a.features[u,i]=(thumb[:,1:]>thumb[:,:-1],float(thumb.mean()),float((thumb>=248).mean()))
        for sensor in ['gps','imu']:
            gt=rows(a.p/u/'GroundTruth'/(sensor+'.csv'))
            check([r['timestamp_utc'] for r in gt]==[r['timestamp_utc'] for r in a.sensors[u,sensor]],'ideal sync')
    a.port_events=defaultdict(list);a.static=[]
    if a.settings.get('portTask') and a.new and (a.p/'GroundTruth/objects.jsonl').is_file() and all((a.p/u/'TaskEvents.jsonl').is_file() for u in BOATS):
        a.static=list(lines(a.p/'GroundTruth/objects.jsonl'))
        for u in sorted(BOATS):
            for event in lines(a.p/u/'TaskEvents.jsonl'):
                check(event['usv_id']==u and event['role_id']==a.mapping[u] and event['mission_id']==a.mid and
                      event['protocol_id']=='sensor_based' and event['timestamp_ns']==a.clock(event['simulation_tick']),'role evidence')
                t=event['simulation_tick'];i=event['frame_id']
                check(1<=i<=len(a.sensors[u,'rgb']) and i==t*a.boats[u]['camera']['hz']//a.hz+1 and
                      event['rgb_tick']==int(a.sensors[u,'rgb'][i-1]['simulation_tick']) and event['scenario_id']==a.sc and
                      event['measurement_tick']<=t,'event time')
                if event.get('candidate_bbox'):
                    x,y,r,b=event['candidate_bbox']
                    check(0<=x<r<=int(a.cam[u,i]['width']) and 0<=y<b<=int(a.cam[u,i]['height']),'candidate bounds')
                a.port_events[u,i].append(event)
    a.layout=sha([a.sc,a.scene['pieces'],a.env['region']])
    a.conditions=dict(environment=[a.scene[k] for k in ('weather','light','seaState')],scenario=[a.sc],
        motion=sorted(a.moves),asset=sorted(a.assets),camera=[sha(b['camera']) for b in a.boats.values()])

def prevent_overlap(groups):
    verify_groups(groups);seen={}
    for g in groups:
        for tag in g['links']:check(seen.setdefault(tag,g['split'])==g['split'],'linked event or replay crossed split')

def register(archives,cfg):
    components=[]
    check(cfg['split_mode'] in ('mission','layout'),'unknown split mode')
    for a in archives:
        links={'seed:'+str(a.scene['seed']),'layout:'+a.layout,'mission:'+a.mid}|{'instance:'+s for s in a.parts}
        for kind in ('pairs','replays','linked_events'):
            links.update(kind+':'+key for key,mids in cfg[kind].items() if a.mid in mids)
        for other in components[:]:
            if links & other[0]:
                links.update(other[0]);components.remove(other)
        components.append((links,a.mid))
    groups=[];ordinal=0
    for links,_ in sorted(components,key=lambda x:sorted(x[0])):
        members=[a for a in archives if 'mission:'+a.mid in links]
        hits={a.mid:[k for k,v in cfg['ood'].items() if set(a.conditions[k])&set(v)] for a in members}
        check(all(hits.values()) or not any(hits.values()),'mixed OOD component: isolate pairs first')
        if any(hits.values()):split='ood_test'
        else:
            split=['train','test','val','train','train'][ordinal%5];ordinal+=1
        for a in members:a.split=split
        groups.append(dict(missions=sorted(hits),seeds=sorted({a.scene['seed'] for a in members}),
            instances=sorted(set.union(*(a.parts for a in members))),links=sorted(links),split=split,ood=hits))
    prevent_overlap(groups)
    return groups

def footprint(c,r,n,radius):
    # role_samples.footprint extended to a non-square assigned rectangle
    x,z=np.meshgrid(*[r[o]+((np.arange(n)+.5)/n-.5)*r[s] for o,s in [('x','width'),('y','height')]])
    delta=np.column_stack((x.ravel(),np.zeros(n*n),z.ravel()))-[float(c['world_'+k]) for k in 'xyz']
    q=np.array([float(c['world_q'+k]) for k in 'xyzw'])
    check(abs(np.linalg.norm(q)-1)<.001,'quaternion')
    v=2*np.cross(-q[:3],delta);local=delta+q[3]*v+np.cross(-q[:3],v)
    valid=(local[:,2]>0)&(np.linalg.norm(delta,axis=1)<=radius)
    for j,(f,w) in enumerate([('fx','width'),('fy','height')]):
        valid &= abs(local[:,j])*float(c[f])<=local[:,2]*float(c[w])/2
    return set(np.flatnonzero(valid).tolist())

def state(x):
    if not x['target_visible']:return 'fully_occluded' if x['projected_pixels'] else 'not_projected'
    return 'partial' if x['occlusion_ratio']>.2 else 'visible'

def _sector(bbox,width):
    if not bbox or width<=0:return 'unknown'
    cx=(bbox[0]+bbox[2])*0.5
    if cx<width/3:return 'left'
    if cx<2*width/3:return 'center'
    return 'right'

def _distance_band(d):
    if d<40:return 'near'
    if d<80:return 'medium'
    return 'far'

def _aspect_bucket(deg):
    a=abs((deg+180)%360-180)
    if a<=30:return 'bow'
    if a<=60:return 'bow_quarter'
    if a<=120:return 'beam'
    if a<=150:return 'stern_quarter'
    return 'stern'

def _quadrant_stats(counts,n):
    half=n/2.0
    totals={'SW':0,'SE':0,'NW':0,'NE':0}
    observed={'SW':0,'SE':0,'NW':0,'NE':0}
    for cell in range(n*n):
        cx=cell%n
        cz=cell//n
        q=('N' if cz>=half else 'S')+('E' if cx>=half else 'W')
        totals[q]+=1
        if cell in counts:observed[q]+=1
    quad_cov={q:round(observed[q]/totals[q],4) if totals[q] else 0.0 for q in ('NE','NW','SE','SW')}
    blind=sorted(q for q,v in quad_cov.items() if v<0.5)
    unseen_by_q={q:totals[q]-observed[q] for q in ('NE','NW','SE','SW')}
    max_unseen=max(unseen_by_q.values())
    next_q='NONE' if max_unseen<=0 else sorted(q for q,v in unseen_by_q.items() if v==max_unseen)[0]
    return quad_cov,blind,next_q

def _motion_trend(hist,valid_indices):
    if not valid_indices:return 'stationary','stationary'
    speeds=[]
    for j in valid_indices:
        v=hist[j]['velocity']
        speeds.append(math.hypot(v['x'],v['z']))
    mean_spd=sum(speeds)/len(speeds)
    if mean_spd<0.3:speed_band='stationary'
    elif mean_spd<2.0:speed_band='slow'
    elif mean_spd<4.5:speed_band='moderate'
    else:speed_band='fast'
    if speed_band=='stationary' or len(valid_indices)<2:
        return 'stationary',speed_band
    first=hist[valid_indices[0]]
    last=hist[valid_indices[-1]]
    dx=last['position']['x']-first['position']['x']
    dz=last['position']['z']-first['position']['z']
    b0,b1=first.get('bbox'),last.get('bbox')
    if b0 and b1:
        dcx=((b1[0]+b1[2])-(b0[0]+b0[2]))*0.5
        if abs(dcx)>=2.0:
            return ('crossing_right' if dcx>0 else 'crossing_left'),speed_band
    if abs(dz)>=abs(dx):
        return ('receding' if dz>0 else 'approaching'),speed_band
    return ('crossing_right' if dx>0 else 'crossing_left'),speed_band

def _continuity_state(seq):
    vis=[s in ('visible','partial') for s in seq]
    if all(vis):return 'continuous'
    if not vis[-1]:return 'lost'
    if vis[0] and any(not v for v in vis[1:-1]):return 'reacquired'
    return 'newly_entered'

def facts(a,u,i,config):
    labels=a.labels[u,i];vis={t:x for t,x in labels.items() if x['target_visible']}
    prev=a.labels.get((u,i-1),{})
    tick=next(iter(labels.values()))['simulation_tick']
    events=[];hard=[];h,y,bright=a.features[u,i]
    if not vis:hard.append('no_visible_annotated_target')
    if y<45:hard.append('low_luminance')
    if bright>.2:hard.append('bright_area_candidate')
    if len(vis)>=4:hard.append('dense')
    if len(vis)>len({x['visual_class'] for x in vis.values()}):hard.append('similar_type')
    if a.scene['difficulty'] in ['Hard','Extreme']:hard.append('complex_layout')
    nav=a.nav[u].get(tick)
    if nav and nav not in ('None','Maintain','Keep') and a.nav[u].get(tick-1)!=nav:events.append('avoidance:'+nav)
    for t,x in labels.items():
        old=prev.get(t)
        if old and state(x)!=state(old):events.append(t+':'+state(old)+'>'+state(x))
        if old and abs((x['heading_deg']-old['heading_deg']+180)%360-180)>=config['angle_deg']:events.append(t+':turn')
        if t in vis:
            if x['visible_pixels']<config['small_pixels']:hard.append('small')
            if x['distance_m']>=config['far_m']:hard.append('far')
            if x['truncated']:hard.append('truncated')
            if state(x)=='partial':hard.append('occluded')
            if old and old['target_visible']:
                if abs(old['aspect_deg']-x['aspect_deg'])>=config['angle_deg']:events.append(t+':view_change')
                for b in vis:
                    if b<t and prev[b]['target_visible'] and (sum(x['bbox_xyxy'][::2])-sum(vis[b]['bbox_xyxy'][::2]))*(sum(old['bbox_xyxy'][::2])-sum(prev[b]['bbox_xyxy'][::2]))<0:
                        events.append(t+':image_order_cross:'+b)
    port=a.port_events.get((u,i),[])
    for event in port:
        if event['event_type'] not in ('PATROL','CONTINUE_SEARCH','STANDBY','TRACKING'):
            events.append(event['event_id']+'/'+event['event_type'])
    if not vis and i==1:events.append('initial_empty')
    why=[]
    if i==1 or (tick*1000//a.hz)//config['interval_ms']!=((tick-a.hz//a.boats[u]['camera']['hz'])*1000//a.hz)//config['interval_ms']:why.append('time')
    if i>1 and int((h!=a.features[u,i-1][0]).sum())>=config['hash_change']:why.append('visual')
    if events:why.append('event')
    if hard:why.append('hard')
    return vis,events,sorted(set(hard)),why

def recognition(x):
    kind='insufficient_evidence' if x['visible_pixels']<RULES['min_pixels'] else 'unknown_category' if x['visual_class'] in ('','unknown') else 'difficult_positive' if x['truncated'] or x['occlusion_ratio']>.2 else 'clear_positive'
    return dict(vessel_category=x['visual_class'] or 'unknown',vessel_subcategory='unknown',hull_color='unknown',
        vessel_structure='unknown',visible_attributes=[],observation_angle=x['aspect_deg'],target_pixel_area=x['visible_pixels'],
        distance=x['distance_m'],occlusion_ratio=x['occlusion_ratio'],truncated=x['truncated'],truncation_ratio=None,
        visibility_state=state(x),recognizability='unreviewed',sample_kind=kind,annotation_completeness='geometry_only',
        bbox_source='simulation_ground_truth',ground_truth_bbox=x['bbox_xyxy'],candidate_bbox=None,candidate_local_id=None,
        candidate_source=None,verification_result=None,recognition_response=None,tracking_request=None,mask_ref=x['mask_ref'])

def tracking(a,u,frames,cfg):
    data=[a.labels[u,i] for i in frames]
    ticks=[next(iter(d.values()))['simulation_tick'] for d in data]
    end=ticks[-1];horizon=cfg['future_ms']*a.hz//1000
    check(horizon>0 and cfg['future_ms']*a.hz%1000==0,'horizon precision')
    tracks={};future=[]
    for t in sorted(data[0]):
        seq=[state(d[t]) for d in data]
        hist=[dict(timestamp_ns=a.clock(k),position=d[t]['position'],velocity=d[t]['velocity'],heading_deg=d[t].get('heading_deg'),bbox=d[t]['bbox_xyxy']) for k,d in zip(ticks,data)]
        changes=[(a.clock(k),b) for k,b,c in zip(ticks[1:],seq[1:],seq) if b!=c]
        tracks[t]=dict(instance_id=data[0][t]['instance_id'],ground_truth_history=hist,visibility_sequence=seq,
            transitions=changes,valid_frame_indices=[j for j,d in enumerate(data) if d[t]['target_visible']],
            visibility_fraction=sum(d[t]['target_visible'] for d in data)/len(data))
        for k in range(end+1,end+horizon+1):
            if (k,t) in a.poses:
                pose=a.poses[k,t];future.append(dict(timestamp_ns=ns(pose['timestamp_utc']),target=t,x=pose['x'],z=pose['z']))
    complete=all((end+horizon,t) in a.poses for t in tracks)
    return dict(frame_sequence=frames,timestamps_ns=list(map(a.clock,ticks)),visibility_sequence=tracks,local_track_id=None,
        estimated_motion_state=None,identity_switch=None,track_continuity=None,handoff_request=None,handoff_response=None,
        lost_timestamp=None,reacquisition_timestamp=None,prediction_horizon_ms=cfg['future_ms'],
        future_trajectory=future if complete else [],forecast_valid=complete)

def samples(a,u,cfg,out,stats):
    role=a.mapping[u];ds=DS[role];freq=a.boats[u]['camera']['hz']
    region=a.env['region'];n=cfg['grid']
    check(n>0 and region['width']>0 and region['height']>0,'invalid grid')
    clear=set();seen={};visited=set();counts=Counter();distance=0;last=None;idx=0
    states=a.states[u];events={};inside=False
    window=cfg['window_frames'] if not cfg['window_ms'] else math.ceil(cfg['window_ms']*freq/1000)
    step=cfg['stride'] if not cfg['frequency_hz'] else max(1,round(freq/cfg['frequency_hz']))
    check(step>=1 and window>=2,'window')
    for i,r in enumerate(a.sensors[u,'rgb'],1):
        now=ns(r['timestamp_utc']);tick=int(r['simulation_tick'])
        vis,ev,hard,why=facts(a,u,i,cfg);events[i]=ev
        natural=a.split!='train'
        if natural:why.append('natural')
        def sample(kind,task,frames,label,answer,protocol='deployment',reason=None):
            event_ids=[f'{a.mid}/{u}/{j}/{e}' for j in frames for e in events.get(j,[])]
            sid=sha([a.mid,u,task,frames,protocol,label.get('instance_id')])
            prov=dict(source_frame_ids=frames,source_event_ids=event_ids,generator_version='1.4',label_source='sensor_journal' if kind!='role_specific' else 'simulation_ground_truth',
                selector_name=reason or why,selector_version='1.4',selection_reason=(reason or why)+hard,
                threshold_config={k:v for k,v in cfg.items() if type(v) in (float,int)},source_mission=a.mid,
                raw_path=a.p.relative_to(paths().raw).as_posix(),image_refs=[f'{u}/RGB/frame_{f:06d}.png' for f in frames],
                camera_ref='GroundTruth/cameras.csv',config_ref='mission_config.json')
            if kind=='role_specific' and a.settings.get('portTask') and a.port_events:
                task_events=[x for j in frames for x in a.port_events[u,j] if x['timestamp_ns']<=now]
                label['role_event_refs']=[x['event_id'] for x in task_events]
                label['local_track_history']=[dict(id=x['local_track_id'],tick=x['simulation_tick'],state=x['event_type']) for x in task_events]
                prov['task_ref']=u+'/TaskEvents.jsonl'
                prov['collection_protocol']=a.settings['protocol_id']
                prov['safety_interlock']='oracle_guarded'
                local=next((x for x in reversed(task_events) if x.get('observation')),None)
                linked=[m for m in a.tasks.values() if m['sender']==u and m['creation_timestamp_ns']<=now]
                label['task_messages']=[m['message_id'] for m in linked if m['frame_id'] in frames]
                if ds=='S':
                    report=next((m for m in linked if m['message_type']=='CANDIDATE_DISCOVERED'),None)
                    label.update(geometric_coverage=len(counts)/n**2,occlusion_aware_coverage=len(clear)/n**2,
                        occlusion_aware_area=len(clear)*label['region_area']/n**2,occlusion_basis='offline_3d_box_approximation',
                        first_report_timestamp=report['creation_timestamp_ns'] if report else None,
                        candidate_local_id=local['local_track_id'] if local else None,
                        recognition_request=[m['message_id'] for m in linked if m['message_type']=='RECOGNITION_REQUEST'],
                        never_visible_at_end=sorted(set(a.labels[u,i])-set(seen)) if i==len(a.sensors[u,'rgb']) else None)
                elif ds=='R':
                    from role14_port import select_tick_event
                    exact=select_tick_event(a.port_events.get((u,i),[]),tick)
                    if exact and exact.get('candidate_bbox'):
                        label.update(candidate_bbox=exact['candidate_bbox'],candidate_source=exact['bbox_source'],
                            candidate_local_id=exact['local_track_id'],candidate_crop_ref=f'PortEvidence/{a.split}/{a.mid}/candidate_{i:06d}.png',
                            verification_result='unverified')
                elif ds=='T':
                    label.update(local_track_id=local['local_track_id'] if local else None,
                        estimated_motion=[x['observation'] for x in task_events if x.get('observation')],
                        lost_timestamp=next((x['timestamp_ns'] for x in task_events if x['event_type']=='TEMPORARILY_LOST'),None),
                        reacquisition_timestamp=next((x['timestamp_ns'] for x in task_events if x['event_type']=='REACQUIRE'),None))
            row=dict(sample_id=sid,schema_version='1.4',mission_id=a.mid,scenario_id=a.sc,usv_id=u,role_id=role,role_assignment_id=a.aid(u),
                task_type=task,sample_type=kind,protocol_id=protocol,split=a.split,decision_timestamp_ns=now,input=a.issue(u,frames,task),
                supervision=dict(answer=answer,labels=label,evidence_refs=prov['image_refs']),
                evaluation=dict(ground_truth_refs=['TargetAnnotations/instances.jsonl','TargetTrajectories/rgb_poses.jsonl'],metric_types=RULE[role]['evaluation_metrics'] if kind=='role_specific' else [task]),
                provenance=prov,quality=dict(status='structurally_valid',flags=hard+['unreviewed']))
            if protocol=='deployment':authorize(row,a)
            else:SCHEMA[ds].validate(row)
            return row
        if 'time' in why or natural:
            yield sample('common','sensor_availability',[i],{},dict(gps=True,imu=True),reason=['natural' if natural else 'time'])
            inbox=a.issue(u,[i],'peer_freshness')['received_messages']
            status_inbox=[x for x in inbox if x['semantic_type']=='PEER_STATUS']
            if status_inbox:
                yield sample('collaborative','peer_freshness',[i],{},dict(age_ns=[now-x['capture_time'] for x in status_inbox]),reason=['delivered_status'])
        if ds=='S':
            while idx<len(states) and int(states[idx]['simulation_tick'])<=tick:
                s=states[idx];idx+=1
                pos=[float(s['world_'+k+'_m']) for k in 'xz']
                if last:distance+=math.dist(last,pos)
                last=pos
                x,z=[math.floor(n*((v-region[k])/region[w]+.5)) for v,k,w in zip(pos,'xy',['width','height'])]
                if 0<=x<n and 0<=z<n:
                    visited.add(z*n+x)
                    if not inside:ev.append('REGION_ENTERED')
                    inside=True
                else:inside=False
            cells=footprint(a.cam[u,i],region,n,cfg['range_m'])
            counts.update(cells)
            if a.static:
                from role14_port import unblocked
                clear.update(unblocked(a.cam[u,i],cells,region,n,a.static,a.labels[u,i]))
            first=sorted(set(vis)-seen.keys())
            repeated=sorted(t for t in vis if t in seen and not a.labels[u,i-1][t]['target_visible'])
            if i==1:ev.append('SEARCH_STARTED')
            if i==len(a.sensors[u,'rgb']):ev.append('SEARCH_COMPLETED')
            for t in first:seen[t]=now;ev.append('FIRST_DISCOVERY:'+t)
            for t in repeated:ev.append('REPEATED_DISCOVERY:'+t)
            if ev and 'event' not in why:why.append('event')
            if not why:continue
            unseen=sorted(set(range(n*n))-counts.keys())
            quad_cov,blind_quadrants,next_quadrant=_quadrant_stats(counts,n)
            cam_w=int(a.cam[u,i]['width'])
            occupied_sectors=sorted({_sector(x['bbox_xyxy'],cam_w) for x in vis.values()})
            label=dict(search_region_id=a.sc+'/assigned',search_region_boundary=region,search_grid=[n,n],
                grid_resolution=[region[k]/n for k in ('width','height')],region_area=region['width']*region['height'],
                coverage_basis='offline_frustum_mean_sea_plane',observed_cells=sorted(counts),unobserved_cells=unseen,
                visited_cells=sorted(visited),coverage_ratio=len(counts)/(n*n),repeated_coverage_ratio=sum(v>1 for v in counts.values())/(n*n),
                effective_detection_coverage=None,occlusion_aware_area=None,onboard_estimate=None,blind_regions=blind_quadrants,search_duration=(now-a.base)/1e9,
                search_distance=distance,first_visible_timestamp=dict(seen),discovery_source='geometry_only',first_discovery=first,
                repeated_discovery=repeated,visible_targets=sorted(vis),candidate_local_id=None,first_report_timestamp=None,
                recognition_request=None,duplicate_report=None,missed_target=None,task_transition=ev.copy())
            check(set(first).isdisjoint(repeated) and len(unseen)+len(counts)==n*n,'search definitions')
            stats['geometry']=dict(visible_instances=len(seen),instances=len(a.parts),unseen=len(a.parts)-len(seen),
              first_visible_seconds={k:(v-a.base)/1e9 for k,v in seen.items()},coverage=label['coverage_ratio'],repeat=label['repeated_coverage_ratio'],distance_m=distance)
            s_frames=list(range(max(1,i-2),i+1))
            s_answer=dict(
                task='region_assessment',
                coverage_ratio=round(label['coverage_ratio'],4),
                repeated_coverage_ratio=round(label['repeated_coverage_ratio'],4),
                visible_count=len(vis),
                occupied_sectors=occupied_sectors,
                blind_quadrants=blind_quadrants,
                next_search_quadrant=None,
                discovery_events=dict(first_discovery_count=len(first),repeated_discovery_count=len(repeated)),
                should_request_recognition=None,recommended_action=None,
            )
            yield sample('role_specific','region_assessment',s_frames,label,s_answer)
            if ('time' in why or natural) and unseen:
                blind_label=dict(label,first_discovery=[],repeated_discovery=[],quadrant_coverage=quad_cov,
                    blind_regions=blind_quadrants,next_search_quadrant=None)
                blind_answer=dict(
                    task='blind_region_assessment',
                    quadrant_coverage=quad_cov,
                    blind_quadrants=blind_quadrants,
                    next_search_quadrant=None,
                    coverage_ratio=round(label['coverage_ratio'],4),
                )
                yield sample('role_specific','blind_region_assessment',s_frames,blind_label,blind_answer)
            reacq_msgs=[m for m in a.issue(u,s_frames,'candidate_discovery')['received_messages']
                        if m['semantic_type'] in ('TRACKING_LOST','REACQUISITION_REQUEST')]
            if first or repeated or reacq_msgs:
                cand_answer=dict(
                    task='candidate_discovery',
                    has_new_candidate=bool(first or repeated),
                    has_reacquisition_request=bool(reacq_msgs),
                    candidate_sectors=occupied_sectors,
                    distance_band=_distance_band(min(x['distance_m'] for x in vis.values())) if vis else 'none',
                    dispatch_message=None,
                )
                yield sample('collaborative','candidate_discovery',s_frames,dict(label),cand_answer,
                    reason=['reacquisition_trigger' if reacq_msgs else 'discovery_trigger'])
        if ds=='R' and why:
            cam_w=int(a.cam[u,i]['width'])
            ordered_vis=sorted(vis.values(),key=lambda x:((x['bbox_xyxy'][0]+x['bbox_xyxy'][2])*0.5,x['distance_m']))
            objs=[recognition(x) for x in ordered_vis]
            def evidence(x):
                return a.reviews.observe(dict(x,mission_id=a.mid,usv_id=u,frame_id=i),a.scene['light'],
                    'low' if 'low_luminance' in hard else 'unavailable',a.split)
            for x,obj in zip(ordered_vis,objs):
                obj.update(evidence(x))
                obj.pop('instance_id',None)
                obj.update(obj['approved_attributes'])
                if obj['expected_response']!='classify':obj['sample_kind']='insufficient_evidence'
            unseen_reviews=[evidence(x) for x in a.labels[u,i].values() if not x['target_visible']]
            for obs in unseen_reviews:obs.pop('instance_id',None)
            label=dict(unseen_observations=unseen_reviews,vessel_category=[x['vessel_category'] for x in objs],bbox_source='supervision_only',target_pixel_area=[x['target_pixel_area'] for x in objs],
                       instances=objs,context_frame_ref=f'{u}/RGB/frame_{i:06d}.png',candidate_source='full_frame',target_crop_ref=None,
                       sample_kind='context' if objs else 'empty_negative')
            if objs:
                detections=[]
                for x,obj in zip(ordered_vis,objs):
                    abstain=obj['sample_kind']=='insufficient_evidence'
                    detections.append(dict(
                        sector=_sector(x['bbox_xyxy'],cam_w),
                        vessel_category='abstain' if abstain else obj['vessel_category'],
                        aspect_bucket=_aspect_bucket(obj['observation_angle']),
                        distance_band=_distance_band(obj['distance']),
                        visibility_state=obj['visibility_state'],
                        sample_kind=obj['sample_kind'],
                        abstain=abstain,expected_response=obj['expected_response'],
                    ))
                r_answer=dict(
                    task='vessel_classification',
                    target_count=len(detections),
                    detections=detections,
                    categories=sorted(d['vessel_category'] for d in detections if not d['abstain']),
                    has_insufficient_evidence=any(d['abstain'] for d in detections),
                    should_request_tracking=None,
                )
                yield sample('role_specific','vessel_classification',[i],label,r_answer)
                abstain_count=sum(1 for o in objs if o['sample_kind']=='insufficient_evidence')
                difficult_count=sum(1 for o in objs if o['sample_kind']=='difficult_positive')
                clear_count=sum(1 for o in objs if o['sample_kind']=='clear_positive')
                if abstain_count or difficult_count:
                    reasons=set()
                    for o in objs:
                        if o['sample_kind']=='insufficient_evidence':reasons.add('low_visible_pixels')
                        if o['truncated']:reasons.add('truncated')
                        if o['occlusion_ratio']>0.2:reasons.add('occluded')
                    qual_answer=dict(
                        task='insufficient_evidence_rejection',
                        decision='abstain' if abstain_count>0 and clear_count==0 else ('partial_abstain' if abstain_count>0 else 'cautious_confirm'),
                        abstain_count=abstain_count,
                        difficult_count=difficult_count,
                        clear_count=clear_count,
                        reasons=sorted(reasons),
                    )
                    yield sample('role_specific','insufficient_evidence_rejection',[i],dict(label),qual_answer)
            else:
                stats['unverified_empty']+=1
                stats['empty_negative']=stats.get('empty_negative',0)+1
                neg_answer=dict(
                    task='hard_negative_rejection',
                    has_target=False,
                    decision='occluded' if any(x['expected_response']=='occluded' for x in unseen_reviews) else 'reject_empty',
                    categories=[],
                    should_request_tracking=False,
                )
                yield sample('role_specific','hard_negative_rejection',[i],label,neg_answer)
            req_msgs=[m for m in a.issue(u,[i],'candidate_verification')['received_messages']
                      if m['semantic_type'] in ('CANDIDATE_DISCOVERED','RECOGNITION_REQUEST')]
            if req_msgs:
                ver_answer=dict(
                    task='candidate_verification',
                    incoming_request_types=sorted({m['semantic_type'] for m in req_msgs}),
                    verified_target_count=None,
                    verified_categories=[],
                    verification_decision='unavailable',
                    dispatch_message=None,
                )
                yield sample('collaborative','candidate_verification',[i],dict(label),ver_answer,reason=['incoming_recognition_request'])
            for x,obj in zip(ordered_vis,objs):
                dest=out/'OracleCrops'/a.mid/u/(sha([i,x['instance_id']])+'.png')
                dest.parent.mkdir(parents=True,exist_ok=True)
                with Image.open(a.image(u,i)) as im:
                    crop=im.crop(x['bbox_xyxy'])
                    with dest.open('xb') as f:crop.save(f,'PNG')
                    with Image.open(dest) as saved:check(crop.tobytes()==saved.tobytes(),'crop')
                oracle=dict(obj,instance_id=x['instance_id'],context_frame_ref=label['context_frame_ref'],target_crop_ref=dest.relative_to(out).as_posix())
                yield sample('role_specific','vessel_classification',[i],oracle,dict(category=obj['vessel_category']),'oracle_crop')
        if ds=='T' and i>=window:
            frames=list(range(i-window+1,i+1));has=any(events[j] for j in frames)
            if not natural and not has and (i-window)%step:continue
            labels=tracking(a,u,frames,cfg)
            check(all(v['timestamp_ns']>now for v in labels['future_trajectory']),'future supervision')
            cam_w=int(a.cam[u,i]['width'])
            future_by_t=defaultdict(list)
            for f_item in labels['future_trajectory']:
                future_by_t[f_item['target']].append(f_item)
            tracked_entries=[]
            occ_summary=[]
            occ_events_count=0
            for t_id,info in labels['visibility_sequence'].items():
                valid_idx=info['valid_frame_indices']
                if not valid_idx:continue
                seq=info['visibility_sequence']
                hist=info['ground_truth_history']
                end_bbox=hist[-1].get('bbox')
                end_sec=_sector(end_bbox,cam_w) if end_bbox else 'none'
                sort_cx=(end_bbox[0]+end_bbox[2])*0.5 if end_bbox else float(cam_w)
                cont=_continuity_state(seq)
                trend,spd_band=_motion_trend(hist,valid_idx)
                disp=None
                if labels['forecast_valid'] and future_by_t.get(t_id):
                    last_pos=hist[-1]['position']
                    f_last=future_by_t[t_id][-1]
                    disp=[round(f_last['x']-last_pos['x'],2),round(f_last['z']-last_pos['z'],2)]
                tracked_entries.append((sort_cx,t_id,dict(
                    end_sector=end_sec,
                    visibility_pattern=seq,
                    continuity_state=cont,
                    motion_trend=trend,
                    speed_band=spd_band,
                    forecast_valid=labels['forecast_valid'],
                    future_1s_displacement_xz_m=disp,
                )))
                if info['transitions'] or any(s in ('partial','fully_occluded') for s in seq) or cont in ('lost','reacquired'):
                    occ_events_count+=len(info['transitions'])
                    occ_summary.append(dict(
                        end_sector=end_sec,
                        continuity_state=cont,
                        transitions_count=len(info['transitions']),
                        had_partial='partial' in seq,
                        had_full_occlusion='fully_occluded' in seq,
                    ))
            tracked_entries.sort(key=lambda item:(item[0],item[1]))
            tracked_objects=[item[2] for item in tracked_entries]
            has_occ=bool(occ_summary)
            reacq_count=sum(1 for o in tracked_objects if o['continuity_state']=='reacquired')
            lost_count=sum(1 for o in tracked_objects if o['continuity_state']=='lost')
            t_answer=dict(
                task='motion_understanding',
                visible_at_end=len(vis),
                tracked_objects=tracked_objects,
                has_occlusion_event=has_occ,
                has_target_loss=lost_count>0,
                recommended_action=None,
            )
            yield sample('role_specific','motion_understanding',frames,labels,t_answer,reason=['continuous','event_window' if has else 'natural' if natural else 'fixed'])
            if has_occ:
                occ_answer=dict(
                    task='occlusion_reasoning',
                    occlusion_events_count=occ_events_count,
                    reacquired_count=reacq_count,
                    lost_count=lost_count,
                    occlusion_summary=occ_summary,
                    trigger_reacquisition=lost_count>0,
                )
                yield sample('role_specific','occlusion_reasoning',frames,dict(labels),occ_answer,reason=['occlusion_transition'])
            handoff_msgs=[m for m in a.issue(u,frames,'cross_usv_handoff')['received_messages']
                          if m['semantic_type'] in ('HANDOFF_REQUEST','TRACKING_REQUEST')]
            if handoff_msgs:
                ho_answer=dict(
                    task='cross_usv_handoff',
                    incoming_request_types=sorted({m['semantic_type'] for m in handoff_msgs}),
                    visible_at_end=len(vis),
                    handoff_decision='unavailable',
                    continuity_established=None,
                )
                yield sample('collaborative','cross_usv_handoff',frames,dict(labels),ho_answer,reason=['incoming_handoff'])

def build(dirs,out,cfg):
    archives=[Archive(p) for p in sorted(dirs)]
    check(len({a.mid for a in archives})==len(archives)>0,'duplicate missions')
    reviews=Review()
    for a in archives:
        inspect(a);a.reviews=reviews
    groups=register(archives,cfg)
    out.mkdir(parents=True,exist_ok=False)
    from role14_events import audit
    for a in archives:write(out/'MissionAudits'/(a.mid+'.json'),audit(a.p))
    write(out/'split_registry.json',groups);write(out/'build_config.json',cfg);write(out/'matrix.json',matrix())
    stats={};index=[];counts=Counter();task_counts=Counter();role_counts=Counter();ids=set()
    for a in archives:
        sent=getattr(a,'sent',{})
        lat=[x['latency_ms'] for ms in a.inbox.values() for x in ms]
        metrics=stats[a.mid]=dict(rotation=a.rotation,split=a.split,seconds=a.report['elapsedSeconds'],scenario=a.sc,
            conditions=a.conditions,raw_path=a.p.relative_to(paths().raw).as_posix(),sensors=a.report['usvs'],
            status_packets=len(sent),received=len(lat),payload_bytes=sum(m['payload_size_bytes'] for m in sent.values()),
            mean_latency_ms=sum(lat)/len(lat) if lat else None,model_metrics=None,unverified_empty=0,empty_negative=0,review={})
        for u in sorted(BOATS):
            d=DS[a.mapping[u]];per=Counter()
            for row in samples(a,u,cfg,out,metrics):
                sid=row['sample_id'];check(sid not in ids,'duplicate sample');ids.add(sid)
                folder='Oracle_R' if row['protocol_id']=='oracle_crop' else 'Dataset_'+d
                f=out/folder/(a.split+'.jsonl');f.parent.mkdir(exist_ok=True)
                with f.open('ab') as fp:
                    offset=fp.tell();fp.write((encode(row)+'\n').encode())
                counts[folder]+=1;per[folder+'/'+row['sample_type']]+=1
                if folder!='Oracle_R':
                    role_counts[a.mapping[u]]+=1
                    task_counts[row['role_id']+'/'+row['task_type']]+=1
                if folder!='Oracle_R' and a.split=='train':
                    index.append(dict(sample_id=sid,source_dataset=folder,source_mission=a.mid,offset=offset,role_id=a.mapping[u],
                         split=a.split,task_type=row['task_type'],sample_type=row['sample_type'],provenance=row['provenance']['source_frame_ids']))
            metrics['review'][d]=dict(counts=dict(per),status='structurally_valid' if per['Dataset_'+d+'/role_specific'] else 'recorded',
                benchmark_approved=False)
    for key in ['Dataset_S','Dataset_R','Dataset_T','Dataset_Mixed','Oracle_R']:
        (out/key).mkdir(exist_ok=True)
        for s in (['train'] if key=='Dataset_Mixed' else ['train','val','test','ood_test']):
            (out/key/(s+'.jsonl')).touch(exist_ok=True)
    with (out/'Dataset_Mixed/train.jsonl').open('w',encoding='utf8') as fp:
        for ref in index:fp.write(encode(ref)+'\n')
    check(abs(sum(cfg['ratios'].values())-1)<1e-8,'ratios')
    ordered=sorted(index,key=lambda x:x['sample_id'])
    options={}
    for mode in ['balanced','fixed','ratio']:
        pick=[]
        if mode=='fixed':pick=ordered[:cfg['sample_budget']]
        elif mode=='balanced':
            k=min(sum(x['role_id']==r for x in index) for r in RULE)
            for r in RULE:pick.extend([x for x in ordered if x['role_id']==r][:k])
        else:
            for r in RULE:
                for kind,ratio in cfg['ratios'].items():
                    pick.extend([x for x in ordered if x['role_id']==r and x['sample_type']==kind][:round(cfg['sample_budget']*ratio/3)])
        options[mode]=dict(ids=[x['sample_id'] for x in pick],distribution=dict(Counter(x['sample_type'] for x in pick)))
    write(out/'Dataset_Mixed/options.json',options)
    report=dict(review_snapshot=sha(reviews.votes),review_rules=RULES,asset_registry_digest=sha(reviews.catalog),status='preview',schema='1.4',counts=dict(counts),role_counts=dict(role_counts),
         task_counts=dict(task_counts),mixed=len(index),missions=stats,groups=groups,
         natural=dict(Counter(x['sample_type'] for x in index)),policy_digest=sha(POLICY),model_results=None)
    from role14_port import export
    report['task_events']=export(archives,out)
    for split_name in ('train','val','test','ood_test'):
        r_path=out/'Dataset_R'/(split_name+'.jsonl')
        if not r_path.is_file():continue
        for row in lines(r_path):
            ref=row['supervision']['labels'].get('candidate_crop_ref')
            if ref:check(trusted_file(out,ref).is_file(),'missing candidate crop '+ref)
    write(out/'manifest.json',report)
    return report

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('name');parser.add_argument('missions',nargs='+')
    args=parser.parse_args();target=safe_join(paths().roles,'Role14/'+args.name)
    print(build([safe_join(paths().raw,d) for d in args.missions],target,read(ROOT/'Configs/role_build.json'))['counts'])



