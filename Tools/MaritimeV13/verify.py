"""Independent checks over the emitted files. No relabeling and no re-use of selection logic."""
from common import *
from frames import tools_at
from bisect import bisect_right
from itertools import chain
import argparse

def qc(directory, raw, toolroot):
    man=read(directory/'manifest.json')
    audit=read(directory/'Quality/sources.json')
    check(sha(directory/'Quality/sources.sha256')==audit['snapshot_sha256']==man['source_snapshot'],'raw snapshot')
    check(sha(directory/'config.json')==man['config_hash'],'settings')
    rules=read(directory/'config.json')
    _,_,validate=tools_at(toolroot)
    hashes={p:h for h,p in (s.split('  ',1) for s in load(directory/'Quality/sources.sha256').splitlines())}
    stats=defaultdict(Counter)
    full=defaultdict(Counter); seen=set()
    def add(cat,key,**more):
        val=dict(count=1,**more);stats[cat,str(key)].update(val)
    by_id={};by_key={};frames_by_sequence={}
    missions={s['mission_id']:s for s in records(directory/'MissionMetadata/missions.jsonl')}
    check(set(missions)=={r['mission_id'] for r in audit['missions'] if r['included'] and r['group'] in rules['groups']},'admission')
    by_event={}; links=defaultdict(set)
    for fam in EVENTS:
        for ev in records(directory/'Events'/fam/'events.jsonl'):
            mid=ev['mission_id'];sid=ev['event_id']
            check(sid not in by_event and fam==ev['family'] and mid in missions and ev['start_timestamp']<=ev['end_timestamp']
                  and ev['start_tick']<=ev['end_tick'] and ev['start_frame_id']<=ev['end_frame_id'] and
                  ev['annotation_status']=='pending' and ev['allowed_for_inference'] is False,'event format '+sid)
            check(ev['target_id'] is None or missions[mid]['instance_ids'][ev['target_id']]==ev['instance_id'],sid)
            by_event[sid]=ev
            add('events',fam,**{ev['group']:1});add('event_detail',ev['event_type'],**{ev['group']:1})
    tasks={}; selected=set();unmatched=set()
    for seq in records(directory/'TemporalDataset/sequences.jsonl'):
        b=seq['usv_id'];mid=seq['mission_id'];m=missions[mid];seq_id=seq['sequence_id']
        check(seq_id not in frames_by_sequence and b in BOATS and seq['role_id']==BOATS[b],'sequence')
        root=Path(m['config_ref']).parent
        path=raw/root; tick_stride=seq['tick_stride']; keys=[]; es=set(); order=[]
        entries=list(rows(path/b/'RGB/frames.csv'))
        poses={(a['simulation_tick'],a['target_id']):a for a in records(raw/m['trajectory_ref'])}
        labels={(a['frame_id'],a['target_id']):a for a in records(raw/m['labels_ref']) if a['usv_id']==b}
        cams={int(a['frame_id']):a for a in rows(raw/m['camera_ref']) if a['usv_id']==b}
        check(len(entries)==seq['frame_count']==len(cams) and len(labels)==len(entries)*len(m['instance_ids']),'coverage')
        for f,raw_frame in zip(records(directory/seq['frames_ref']),entries,strict=True):
            n=f['frame_id'];sk=f['frame_uid'];tick=f['simulation_tick'];index=(mid,b,n);key=f['keyframe'];image=f['image_ref']
            check(index not in by_key and sk not in by_id and n==len(order)+1==int(raw_frame['frame_id']) and tick==(n-1)*tick_stride
                  and tick==int(raw_frame['simulation_tick']) and f['timestamp_utc']==raw_frame['timestamp_utc']==cams[n]['timestamp_utc']
                  and f['sequence_id']==seq_id and f['temporal_ref']==seq['frames_ref']
                  and image==(root/b/'RGB'/raw_frame['file']).as_posix() and hashes[image]==f['attributes']['rgb_sha256']
                  and f['mission_id']==mid and f['usv_id']==b and BOATS[b]==f['role_id'] and f['scenario_id']==m['scenario_id'],index)
            check(f['inputs'][0]['value']['path']==image and len(f['inputs'])==1,'incorrect input')
            validate(f['inputs'],b,f['timestamp_utc'],mission=mid,legacy=True)
            check(f['allowed_for_inference'] is False and f['annotation_status']=='pending' and f['truth_ref']==m['truth_ref']
                  and f['trajectory_ref']==m['trajectory_ref'] and f['label_ref']==m['labels_ref'],'truth reference')
            check(len(f['calibration'])==len(cams[n])-6 and all(v==float(cams[n][k]) for k,v in f['calibration'].items()),'calibration')
            if tick%(rules['period_seconds'][BOATS[b]]*50)==0:check(key,'lost periodic frame')
            order.append(sk)
            if key:keys.append(n);selected.add(sk)
            attrs=f['attributes'];h=attrs['rgb_sha256']
            common=dict(kept=int(key),adjacent=int(f['adjacent_similar']),pairs=int(n>1),candidate_glint=int('K14'in f['tags']),
                        exposure_warning=int(attrs['mean']<6 or attrs['mean']>249 or attrs['std']<2))
            for category,val in [('set','all'),('group',m['group']),('scene',m['scenario_id']),('mission',mid),
                                 ('role',BOATS[b]),('lighting',m['light']),('weather',m['weather']),('role_group',m['group']+'/'+b)]:
                add(category,val,**common)
                full[category,str(val)][h]+=1
            for k in f['tags']:add('key',k,kept=int(key),survey=int(key and m['group']=='survey'))
            for sid in f['event_ids']:
                check(sid in by_event and by_event[sid]['mission_id']==mid and
                      by_event[sid]['start_tick']<=tick<=by_event[sid]['end_tick'],'event alignment')
                links[sid].add((b,n));es.add(sid)
            check(set(f['labels'])==set(m['instance_ids']),'missing instance')
            for oid,l in f['labels'].items():
                a=labels.pop((n,oid)); pose=poses[tick,oid]
                check(a['timestamp_utc']==pose['timestamp_utc']==f['timestamp_utc'] and a['instance_id']==l['instance_id']==m['instance_ids'][oid]
                      and a['image_ref']==b+'/RGB/'+raw_frame['file'] and pose['frame_id']==l['trajectory_frame_id']
                      and [pose['q'+axis]for axis in 'xyzw']==l['attitude_xyzw'] and all(l[k]==a[k] for k in (
                          'target_visible','visible_pixels','bbox_xyxy','occlusion_ratio','position','velocity','acceleration','visual_class','distance_m','truncated')),
                      'original supervision mismatch')
                is_visible=l['target_visible'];mask=l['mask_ref']
                check(bool(l['bbox_xyxy'])==is_visible and (not mask and not a['mask_ref'] or
                      mask in hashes and mask==(root/a['mask_ref']).as_posix()),'mask identity')
                if not is_visible:check(l['state'] in ('no_projection','full'),'visibility')
                counts=dict(kept=int(key),visible=int(is_visible),retained_visible=int(key and is_visible))
                add('occlusion',l['state'],**counts)
                add('simulator',l['simulator_type'],**counts)
                add('appearance',l['visual_class'],**counts)
                add('distance',l['distance_band'],**counts)
                if b=='USV_03':add('tracking_states',l['state'],**counts)
                if b=='USV_02' and is_visible and key:unmatched.add((sk,oid))
            by_key[index]=sk;by_id[sk]=f
        check(seq['keyframe_ids']==keys and seq['event_ids']==sorted(es) and not labels and
              seq['start_timestamp']==by_id[order[0]]['timestamp_utc'] and seq['end_timestamp']==by_id[order[-1]]['timestamp_utc'],'sequence completeness')
        frames_by_sequence[seq_id]=order
    def same(x):
        ref=by_id[x['frame_uid']]
        check(all(x[k]==ref[k] for k in ('image_ref','frame_id','sensor_id','timestamp_utc','usv_id','role_id','simulation_tick','mission_id','scenario_id','sequence_id')),'broken derived link')
        if 'inputs' in x:check(x['inputs']==ref['inputs'] and not x['allowed_for_inference'],'supervision entered input')
        return ref
    for sid,e in by_event.items():
        covered=links[sid];mid=e['mission_id']
        for edge in ('start','end'):
            n=e[edge+'_frame_id'];b=e['usv_id'];a=by_id[by_key[mid,b,n]]
            check((b,n) in covered and a['timestamp_utc']==e[edge+'_timestamp'] and a['image_ref']==e[edge+'_image_ref']
                  and a['simulation_tick']==e[edge+'_tick'],sid)
        if e['family']!=EVENTS[6]:
            check(len(covered)==e['end_frame_id']-e['start_frame_id']+1,'event gap')
        else:check(len(covered)==len(e['observers'])*e['observation_count'],'common view segment')
        if e['family']==EVENTS[4]:
            check(e['missing_frames']>0 and e['prior_visible_tick']<e['start_tick'] and
                  e['target_id'] in a['visible'] and (e['target_id']in a['tags'].get('K09',[]))==e['was_occluded'],'return logic')
    refs=set()
    for a in records(directory/'Keyframes/frames.jsonl'):
        src=same(a);key=a['frame_uid']
        check(key in selected and key not in refs and a['keyframe_tags']==src['tags'] and a['selection']==src['selection'] and a['event_ids']==src['event_ids'],'keyframe')
        refs.add(key)
    check(refs==selected,'missing selected frame')
    for b,name in DATASETS.items():
        roster=set()
        for a in records(directory/name/('keyframes.jsonl' if b=='USV_03' else 'samples.jsonl')):
            f=same(a);sid=f['frame_uid']
            check(b==a['usv_id'] and sid in selected and f['event_ids']==a['event_ids'] and a['sample_id'] not in roster,'role scope')
            roster.add(a['sample_id'])
            if b=='USV_01':check(a['supervision']['coverage']==f['coverage'] and a['supervision']['visible_targets']==f['visible'],'search sample')
            if b=='USV_02':
                oid=a['target_id'];unmatched.remove((sid,oid))
                check(oid in f['visible'] and all(a['supervision'][k]==val for k,val in f['labels'][oid].items()),'recognition evidence')
                add('recognition_classes',a['supervision']['visual_class'])
                add('recognition_simulator',a['supervision']['simulator_type'])
            if b=='USV_03':check(a['supervision']['targets']==f['labels'],'tracking labels')
            add('dataset',name,**{f['group']:1})
        if b!='USV_02':check(len(roster)==sum(by_id[i]['usv_id']==b for i in selected),'role cardinality')
    check(not unmatched,'missing recognition samples')
    tracks=set()
    for a in records(directory/'TargetTrackingDataset/sequences.jsonl'):
        seq=a['sequence_id'];oid=a['target_id'];fs=frames_by_sequence[seq]
        check((seq,oid) not in tracks and a['usv_id']=='USV_03' and a['frame_count']==len(fs) and
              a['states']==Counter(by_id[f]['labels'][oid]['state'] for f in fs),'track discontinuity')
        tracks.add((seq,oid))
    check(len(tracks)==sum(x['targets'] for x in missions.values()),'track coverage')
    for source,kind in [('observations','simultaneous'),('role_chains','chain')]:
        found=set()
        for a in records(directory/'MultiViewCorrespondenceDataset'/(source+'.jsonl')):
            oid=a['target_id'];members=[same(v) for v in a['views']]
            check(len(members)==len(set(f['usv_id'] for f in members))>=2 and a['sample_id'] not in found,'multi-view uniqueness')
            found.add(a['sample_id'])
            for v,f in zip(a['views'],members):
                check(f['mission_id']==a['mission_id'] and oid in f['visible'] and v['target']==f['labels'][oid] and
                      v['target']['instance_id']==a['instance_id'] and v['calibration']==f['calibration'] and v['mask_ref']==v['target']['mask_ref'],'multi-view evidence')
            if kind=='simultaneous':
                check(len({f['timestamp_utc']for f in members})==1 and all(a['event_id'] in f['event_ids'] for f in members),'non-synchronous')
            else:
                check([f['usv_id']for f in members]==list(BOATS) and members[0]['simulation_tick']<members[1]['simulation_tick']<members[2]['simulation_tick']
                      and all(f['keyframe']for f in members),'cross-role order')
            add('association',kind,triples=int(len(members)==3),**{a['group']:1})
    for t in records(directory/'ManualReview/tasks.jsonl'):
        f=same(t)
        check(t['task_status']=='pending' and t['human_annotation'] is None and t['frame_uid'] not in tasks and f['keyframe'],'unverified human annotation')
        tasks[t['frame_uid']]=t['task_id']
    check(set(tasks)==selected and len(set(tasks.values()))==len(selected),'review coverage')
    groups=list(records(directory/'SplitMetadata/groups.jsonl'))
    check({s['mission_id'] for s in groups}==set(missions) and all(x['partition'] is None for x in groups),'partition assigned')
    bindings={}
    for g in groups:
        for k in g['group_keys']:check(bindings.setdefault(k,g['group_id'])==g['group_id'],'replay crosses groups')
    for k,v in full.items():stats[k]['duplicates']=sum(v.values())-len(v)
    for k in KEYS:stats['key',k].setdefault('kept',0)
    result=defaultdict(dict)
    for (c,k),v in stats.items():result[c][k]=v
    result['summary']=dict(keyframes=len(selected),frames=len(by_id),tracks=len(tracks),events=len(by_event),
            sequences=len(frames_by_sequence),manual_tasks=len(tasks),manual_reviewed=0,manual_fraction=0,
            split_groups=len(set(g['group_id']for g in groups)),partition_status='not_assigned',integrity='passed',
            checks=['path_and_sha256','frame_clock','calibration','local_input_policy','annotation_pose','event_boundaries',
                    'temporal_continuity','multiview_instance','manual_pending','split_unassigned'])
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('directory',type=arg('datasets'),nargs='?',default=paths().dataset('V1.3'));p.add_argument('--raw',type=arg('raw'))
    p.add_argument('--tools',type=Path,default=HOME.parent)
    p.add_argument('--save',action='store_true')
    a=p.parse_args()
    result=qc(a.directory,a.raw or paths().dataset_root(a.directory),a.tools)
    print(pack(result['summary']))
    if a.save:save(paths().resolve(a.directory,'datasets',True)/'Quality/statistics.json',result)

