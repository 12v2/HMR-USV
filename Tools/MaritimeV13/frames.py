"""Align onboard exposure, calibration, geometry and behavior on the original clock."""
from common import *
import sys, math, numpy as np
from itertools import chain

def tools_at(folder):
    sys.path.insert(0,str(folder))
    from input_policy import instant,field,validate_inputs
    return instant,field,validate_inputs

def deg(a,b):
    return abs((a-b+180)%360-180)
def delta(a,b):
    return round(float(np.mean(np.abs(a-b)))/255,7)
def state(l):
    if not l['target_visible']:return 'full' if l['projected_pixels'] else 'no_projection'
    return 'partial' if l['visible_pixels']<l['projected_pixels'] else 'visible'
def mark(f,k,target=None):
    bucket=f['tags'].setdefault(k,set())
    if target:bucket.add(target)
def summary(f):
    return {k:f[k] for k in ('mission_id','scenario_id','group','usv_id','role_id','sensor_id',
                            'frame_id','simulation_tick','timestamp_utc','image_ref','sequence_id','frame_uid')}
def note(f,name,*ids):
    f['reasons'].setdefault(name,set()).update(ids)
def raw_time(instant,rep,ts,t):
    return abs(instant(ts)-instant(rep['epochUtc'])-t*200000)<=1

def align(raw,entry,cache,rules,api):
    instant,field,validate=api
    root=entry['source'];p=raw/root
    mid=entry['mission_id'];sc=entry['scenario_id']
    report=read(p/'mission_report.json')
    cfg=read(p/'mission_config.json')
    layout=read(p/'scenario.json')
    env=read(p/'EnvironmentMetadata'/(sc+'.json'))
    expected=read(raw/'MaritimeV12Reviews'/mid/'quality.json')
    check(expected['integrity']=='passed' and cfg['simulationHz']==50 and expected['status']=='Completed',mid)
    roles={o['id']:o['role'] for o in cfg['usvs']}
    check(roles==BOATS=={o['usv_id']:o['role_id'] for o in records(p/'Task/role_assignment.jsonl')},'role assignment')
    ids=expected['instance_ids']
    settings=dict(group=entry['group'],scenario_id=sc,mission_id=mid,seed=layout['seed'],light=layout['light'],
                  scene=env['title'],weather=layout['weather'],visibility_m=layout['visibilityMeters'],
                  wave_weight=layout['waveWeight'],reflection=env['reflection'],difficulty=layout['difficulty'],
                  objects=len(layout['pieces']),targets=len(ids),instance_ids=ids,duration_s=expected['seconds'],
                  config_ref=root+'/mission_config.json',scene_ref=root+'/scenario.json',
                  camera_ref=root+'/GroundTruth/cameras.csv',truth_ref=root+'/DynamicObstacleGroundTruth/records.jsonl',
                  labels_ref=root+'/TargetAnnotations/instances.jsonl',trajectory_ref=root+'/TargetTrajectories/rgb_poses.jsonl',
                  experiment=read(p/'research.json'))
    check(settings['experiment']['scenarioVersion']=='MaritimeV1.2','source version')
    cams={}
    for c in rows(p/'GroundTruth/cameras.csv'):
        if c['usv_id']=='OVERVIEW': continue
        k=c['usv_id'],int(c['frame_id'])
        check(c['mission_id']==mid and c['scenario_id']==sc and c['sensor_id']=='rgb' and k not in cams,k)
        cams[k]=c
    poses={}
    for a in records(p/'TargetTrajectories/rgb_poses.jsonl'):
        k=a['simulation_tick'],a['target_id']
        check(a['mission_id']==mid and a['scenario_id']==sc and k not in poses,k)
        poses[k]=a
    group=defaultdict(dict)
    for a in records(p/'TargetAnnotations/instances.jsonl'):
        oid=a['target_id'];b=a['usv_id'];t=a['simulation_tick'];k=b,t
        check(a['mission_id']==mid and a['scenario_id']==sc and a['instance_id']==ids[oid]
              and a['role_id']==roles[b] and a['sensor_id']=='rgb' and a['scope']=='annotation_only' and oid not in group[k],k)
        pose=poses[t,oid]
        check(a['timestamp_utc']==pose['timestamp_utc'] and max(abs(a['position'][v]-pose[v]) for v in 'xyz')<1e-4,'pose')
        check(bool(a['bbox_xyxy'])==a['target_visible']==(a['visible_pixels']>0) and 0<=a['visible_pixels']<=a['projected_pixels'],'box')
        l={k:a[k] for k in ('target_id','instance_id','visual_class','simulator_type','dimensions','visible_pixels',
            'projected_pixels','target_visible','truncated','bbox_xyxy','visible_ratio','occlusion_ratio','distance_m',
            'aspect_deg','heading_deg','position','velocity','acceleration')}
        l['attitude_xyzw']=[pose['q'+v] for v in 'xyzw']
        l['velocity_mps']=math.hypot(pose['vx'],pose['vz'])
        l['mask_ref']=root+'/'+a['mask_ref'] if a['mask_ref'] else None
        l['trajectory_frame_id']=pose['frame_id']
        l['state']=state(l)
        l['distance_band']='far' if l['distance_m']>=rules['far_m'] else 'near' if l['distance_m']<rules['near_m'] else 'middle'
        l['raw_label_frame']=a['frame_id']
        l['utc']=a['timestamp_utc'];l['ref']=a['image_ref']
        group[k][oid]=l
    check(len(poses)==len({k[1] for k in group})*len(ids),'trajectory coverage')
    tracks={b:[] for b in roles};lookup={};features=iter(records(cache/(mid+'.jsonl')))
    for boat in cfg['usvs']:
        b=boat['id'];role=roles[b];freq=boat['camera']['hz']
        sid='seq_'+ident(mid,b,'rgb')
        last=None
        for i,x in enumerate(rows(p/b/'RGB/frames.csv'),1):
            t=int(x['simulation_tick']);ts=x['timestamp_utc'];image_ref=f'{root}/{b}/RGB/{x["file"]}'
            check(x['mission_id']==mid and x['scenario_id']==sc and x['usv_id']==b and x['sensor_id']=='rgb'
                  and i==int(x['frame_id']) and (i-1)*50==t*freq and raw_time(instant,report,ts,t),'frame clock')
            c=cams.pop((b,i))
            check(ts==c['timestamp_utc'] and int(c['width'])==boat['camera']['width'] and int(c['height'])==boat['camera']['height'],'calibration')
            cam={k:float(v) for k,v in c.items() if k not in ('mission_id','usv_id','sensor_id','frame_id','scenario_id','timestamp_utc')}
            labels=group.pop((b,t))
            check(set(labels)==set(ids),'missing target')
            features1=next(features)
            check(features1['usv_id']==b and features1['frame_id']==i and features1['simulation_tick']==t,'feature clock')
            thumb=np.frombuffer(bytes.fromhex(features1.pop('thumb')),np.uint8).astype(np.int16)
            local=field('rgb',b,ts,ts,dict(path=image_ref,role=role,frame_id=i))
            validate([local],b,ts,mission=mid,legacy=True)
            f=dict(mission_id=mid,scenario_id=sc,group=entry['group'],usv_id=b,role_id=role,sensor_id='rgb',simulation_tick=t,
                   frame_id=i,frame_uid='f_'+ident(mid,b,i),sequence_id=sid,timestamp_utc=ts,image_ref=image_ref,calibration=cam,
                   labels=labels,attributes=features1,tags={},reasons={},event_ids=[],inputs=[local],thumb=thumb,
                   visible=sorted(k for k,l in labels.items() if l['target_visible']),adjacent_mad=None if last is None else delta(thumb,last['thumb']))
            area=cam['width']*cam['height']
            for oid,l in labels.items():
                check(l.pop('utc')==ts and root+'/'+l.pop('ref')==image_ref and l.pop('raw_label_frame')==i,'label frame')
                l['clear']=l['target_visible'] and not l['truncated'] and l['visible_pixels']>=rules['clear_pixels'] and l['visible_ratio']>=rules['clear_ratio']
                if l['state']=='full':mark(f,'K08',oid)
                if l['target_visible']:
                    if l['clear']:mark(f,'K02',oid)
                    if l['distance_band']=='far' and l['visible_pixels']/area<=rules['small_area_fraction']:mark(f,'K03',oid)
                    if l['distance_band']=='near':mark(f,'K04',oid)
                    if l['occlusion_ratio']>=rules['min_partial_occlusion']:mark(f,'K07',oid)
                if last:
                    prior=last['labels'][oid]
                    l['speed_change_mps2']=(l['velocity_mps']-prior['velocity_mps'])*freq
                    l['turn_rate_deg_s']=deg(l['heading_deg'],prior['heading_deg'])*freq
                    if l['velocity_mps']>=rules['min_turn_speed'] and l['turn_rate_deg_s']>=rules['yaw_rate_deg_s']:mark(f,'K05',oid)
                    if abs(l['speed_change_mps2'])>=rules['tangential_accel']:mark(f,'K06',oid)
            if layout['difficulty'] in ('Hard','Extreme') or len(layout['pieces'])>=rules['dense_static'] or len(ids)>=rules['dense_traffic']:mark(f,'K12')
            if settings['visibility_m']<=rules['low_visibility_m']:mark(f,'K13')
            if features1['glint_score']>=rules['glint_fraction'] and features1['valid_band_px']>1000:mark(f,'K14')
            tracks[b].append(f);lookup[b,t]=f;last=f
        check(len(tracks[b])==round(expected['seconds']*freq),'incomplete video')
    check(not cams and not group and next(features,None) is None and len(lookup)==entry['onboard'],'unused frames')
    for a in parts(p/'RoleTasks/SearchCoverage'):
        f=lookup[a['usv_id'],a['simulation_tick']]
        check(a['mission_id']==mid and f['frame_id']==a['frame_id'] and f['timestamp_utc']==a['timestamp_utc'],'coverage frame')
        f['coverage']={k:a[k] for k in ['new_cells','covered_cells','cells','first_seen','far_visible','camera_yaw_deg']}
    for f in tracks['USV_01']:check('coverage' in f,'missing coverage')
    for a in parts(p/'LongTermTracking'):
        f=lookup[a['usv_id'],a['simulation_tick']]; l=f['labels'][a['target_id']]
        check(a['mission_id']==mid and f['frame_id']==a['frame_id'] and l['target_visible']==a['visible'] and
              a['physical_instance_id']==l['instance_id'] and 'reported_gap' not in l,'track id')
        l['reported_gap']=a['missed_frames']
    for f in tracks['USV_03']:check(all('reported_gap' in v for v in f['labels'].values()),'missing track')
    return settings,tracks,lookup

