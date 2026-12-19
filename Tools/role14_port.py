"""Separate evidence for role decisions. Never project task data into model inputs."""
from collections import Counter
from role14_access import encode, ns, Image, check

def unblocked(camera,cells,region,n,static,labels):
    """Offline segment / oriented envelope test. No visibility result is used by a controller."""
    import numpy as np
    if not cells:return set()
    keys=sorted(cells)
    eye=np.array([float(camera['world_'+k]) for k in 'xyz'])
    grid=np.array([[region['x']+((k%n+.5)/n-.5)*region['width'],0,
                    region['y']+((k//n+.5)/n-.5)*region['height']] for k in keys])
    ok=np.ones(len(keys),dtype=bool)
    shapes=[(o['collider_center'],o['local_size'],o['heading']) for o in static if o['kind']=='obstacle']
    shapes.extend((o['position'],o['dimensions'],o['heading_deg']) for o in labels.values())
    for center,size,yaw in shapes:
        half=np.array([size[k] for k in 'xyz'])*.5
        if min(half)<=0:continue
        ang=np.radians(yaw);c,s=np.cos(ang),np.sin(ang)
        rot=np.array([[c,0,s],[0,1,0],[-s,0,c]])
        origin=(eye-[center[k] for k in 'xyz'])@rot
        ray=(grid-eye)@rot
        ray=np.where(np.abs(ray)<1e-10,1e-10,ray)
        a=(-half-origin)/ray;b=(half-origin)/ray
        ok &= np.maximum(1e-6,np.minimum(a,b).max(axis=1))>np.minimum(.999999,np.maximum(a,b).min(axis=1))
    return {j for j,visible in zip(keys,ok) if visible}

def select_tick_event(events,tick):
    exact=[x for x in events if x['simulation_tick']==tick]
    if not exact:return None
    return next((x for x in reversed(exact) if x.get('candidate_bbox')),exact[-1])

def export(archives,out):
    stats=Counter()
    for a in archives:
        if not a.port_events:continue
        folder=out/'PortEvidence'/a.split/a.mid
        folder.mkdir(parents=True)
        with (folder/'task_chain.jsonl').open('x',encoding='utf8') as f:
            for key,m in sorted(a.tasks.items(),key=lambda p:p[1]['creation_timestamp_ns']):
                u=m['sender'];v=m['recipient'];kind=m['message_type']
                receipt=a.receipts.get(key)
                group={'TRACKING_LOST':'collaborative_failure','REACQUISITION_REQUEST':'collaborative_recovery',
                       'HANDOFF_REQUEST':'target_handoff','HANDOFF_FAILED':'collaborative_failure','HANDOFF_ACK':'target_handoff','TRACKING_REQUEST':'target_handoff','RECOGNITION_RESPONSE':'task_response',
                       'TRACKING_UPDATE':'tracking_observation','CANDIDATE_DISCOVERED':'candidate'}.get(kind,'task_request')
                frame=m['frame_id'];r=a.sensors[u,'rgb'][frame-1]
                check(ns(r['timestamp_utc'])<=m['creation_timestamp_ns'],'future evidence')
                item=dict(task_id=a.mid+'/port',event_id=key,parent_event_id=m['parent_message_id'],
                   correlation_id=m['correlation_id'],participating_usvs=[u,v],participating_roles=[a.mapping[u],a.mapping[v]],
                   event_start_time=m['creation_timestamp_ns'],event_end_time=receipt['available_timestamp_ns'] if receipt else None,
                   event_type=kind,event_group=group,source_type=m['data_source'],protocol_id='sensor_based',
                   completion_status='delivered' if receipt else m['delivery_status'],
                   evidence_frame_refs=[u+'/RGB/'+r['file']],frame_id=frame,simulation_tick=m['send_tick'],
                   message_refs=[x+'/Communication/messages.jsonl' for x in (u,v)],
                   history_ref=u+'/TaskEvents.jsonl',control_ref='NavigationLogs/state.jsonl',
                   observation_ref='DynamicObstacleObservations/records.jsonl',truth_ref='TargetAnnotations/instances.jsonl',
                   scope='evaluation_only',mission_id=a.mid,scenario_id=a.sc)
                stats[kind]+=1
                print(encode(item),file=f)
        with (folder/'role_windows.jsonl').open('x',encoding='utf8') as f:
            for (u,i),ev in sorted(a.port_events.items()):
                rgb=a.sensors[u,'rgb'][i-1]
                x=select_tick_event(ev,int(rgb['simulation_tick']))
                if x is None:continue
                y=dict(x);y['image_ref']=u+'/RGB/'+rgb['file']
                y['scope']='evaluation_only';y['crop_ref']=None
                if a.mapping[u]=='target_recognition' and x.get('candidate_bbox'):
                    name=f'candidate_{i:06d}.png'
                    with Image.open(a.image(u,i)) as im:
                        crop=im.crop(x['candidate_bbox']);crop.save(folder/name)
                        with Image.open(folder/name) as saved:check(saved.tobytes()==crop.tobytes(),'candidate crop')
                    y['crop_ref']=name;y['classification']='unknown';stats['candidate_crops']+=1
                print(encode(y),file=f)
    return dict(stats)
