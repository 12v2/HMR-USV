"""V1.3 writer. Never alter a source or reuse an existing output."""
from common import *
from frames import align,tools_at,summary
from selection import select
from events import derive
import argparse,shutil,sys,os
from bisect import bisect_right

class Writer:
    def __init__(self,root):
        self.root=root;self.streams={};self.counts=Counter()
    def open(self,rel):
        if rel not in self.streams:
            self.streams[rel]=create(self.root/rel)
            self.counts[rel]=0
        return self.streams[rel]
    def add(self,rel,value):
        self.open(rel).write(pack(value)+'\n')
        self.counts[rel]+=1
    def close(self):
        for f in self.streams.values():f.close()

def observation(frame,oid):
    return dict(summary(frame),calibration=frame['calibration'],target=frame['labels'][oid],
                temporal_ref=frame['temporal_ref'],truth_ref=frame['truth_ref'],mask_ref=frame['labels'][oid]['mask_ref'])

def derived(frame):
    return dict(summary(frame),allowed_for_inference=False,annotation_status='pending',temporal_ref=frame['temporal_ref'],
                truth_ref=frame['truth_ref'],label_ref=frame['label_ref'],event_ids=frame['event_ids'],
                keyframe_tags=frame['tags'],selection=frame['selection'],inputs=frame['inputs'])

def send_role(w,f,settings,task_counts):
    role=f['role_id'];ls=f['labels'];key=derived(f)
    name=DATASETS[f['usv_id']]
    key['sample_id']=name+'_'+f['frame_uid']
    if role=='environment_search':
        sample=dict(key,task='sector_search',supervision=dict(coverage=f['coverage'],visible_targets=f['visible'],
                    newly_visible=f['tags'].get('K01',[]),far_small=f['tags'].get('K03',[]),
                    environment_tags=sorted(set(f['tags'])&{'K12','K13','K14'}),region_ref=settings['scene_ref']))
        w.add(name+'/samples.jsonl',sample);task_counts[name]+=1
    elif role=='target_recognition':
        for oid in f['visible']:
            label=ls[oid]
            peers=[other for other in f['visible'] if other!=oid and ls[other]['visual_class']==label['visual_class']]
            a=dict(key,task='visual_identification',target_id=oid,supervision=dict(label,similar_class_ids=peers,
                   visual_label_status='geometry_only',class_ref=settings['labels_ref']))
            a['sample_id']+='_'+oid
            w.add(name+'/samples.jsonl',a);task_counts[name]+=1
    elif role=='target_tracking':
        a=dict(key,task='temporal_tracking',supervision=dict(targets=ls,visible=f['visible'],
               trajectory_ref=settings['trajectory_ref'],sequence_position=f['frame_id']-1))
        w.add(name+'/keyframes.jsonl',a);task_counts[name]+=1
    else:raise ValueError(role)
    auto=[dict(target_id=k,instance_id=l['instance_id'],bbox=l['bbox_xyxy'],auto_state=l['state'],
               visual_class=l['visual_class'],occlusion_ratio=l['occlusion_ratio']) for k,l in sorted(ls.items())
               if l['state']!='no_projection' or role=='target_tracking']
    w.add('ManualReview/tasks.jsonl',dict(summary(f),task_id='review_'+f['frame_uid'],target_ids=[a['target_id'] for a in auto],
           geometric_suggestions=auto,task_status='pending',human_annotation=None,
           event_ids=f['event_ids'],keyframe_tags=sorted(f['tags']),temporal_ref=f['temporal_ref'],
           label_ref=f['label_ref'],allowed_for_inference=False))

def emit_mission(w,raw,m,settings,seqs,evs,links,chains,rules):
    mid=m['mission_id'];root=m['source'];scenario=m['scenario_id']
    cfg=read(raw/root/'mission_config.json');local=Counter()
    for e in evs:w.add('Events/'+e['family']+'/events.jsonl',e)
    for b,seq in seqs.items():
        select(seq,rules)
        rel='TemporalDataset/'+mid+'/'+b+'.jsonl'
        sensor=next(c for c in cfg['usvs'] if c['id']==b)
        keys=[]
        for f in seq:
            f.update(temporal_ref=rel,truth_ref=settings['truth_ref'],label_ref=settings['labels_ref'],
                     trajectory_ref=settings['trajectory_ref'],camera_ref=settings['camera_ref'],
                     source='simulation',annotation_status='pending',allowed_for_inference=False)
            w.add(rel,f)
            if f['keyframe']:
                keys.append(f['frame_id'])
                w.add('Keyframes/frames.jsonl',dict(derived(f),visible=f['visible'],selection_class=f['selection_class'],
                    adjacent_mad=f['adjacent_mad'],reference_mad=f['reference_mad'],reference_frame=f['reference_frame'],
                    change=f['change'],reasons=f['reasons'],glint_score=f['attributes']['glint_score']))
                send_role(w,f,settings,local)
        index=dict(sequence_id=seq[0]['sequence_id'],mission_id=mid,scenario_id=scenario,group=m['group'],usv_id=b,
                   role_id=seq[0]['role_id'],sensor_id='rgb',frames_ref=rel,frame_count=len(seq),
                   start_frame_id=1,end_frame_id=len(seq),start_timestamp=seq[0]['timestamp_utc'],end_timestamp=seq[-1]['timestamp_utc'],
                   utc_basis='simulation_tick/50',tick_stride=50//sensor['camera']['hz'],sensors=sensor,calibration_ref=settings['camera_ref'],
                   keyframe_ids=keys,instance_ids=settings['instance_ids'],trajectory_ref=settings['trajectory_ref'],
                   labels_ref=settings['labels_ref'],truth_ref=settings['truth_ref'],event_ids=sorted({v for f in seq for v in f['event_ids']}),
                   first_image_ref=seq[0]['image_ref'],last_image_ref=seq[-1]['image_ref'],allowed_for_inference=False)
        w.add('TemporalDataset/sequences.jsonl',index)
        if b=='USV_03':
            for oid,instance in sorted(settings['instance_ids'].items()):
                rec=dict(index,target_id=oid,instance_id=instance,track_id='t_'+ident(mid,b,instance),
                         task='continuous_track',sample_id='track_'+ident(mid,b,oid),
                         trajectory_selector='labels.'+oid,visible_samples=sum(oid in f['visible'] for f in seq),
                         states=Counter(f['labels'][oid]['state'] for f in seq))
                w.add(DATASETS[b]+'/sequences.jsonl',rec)
    for members,oid,angle,event_id in links:
        f=members[0]
        w.add('MultiViewCorrespondenceDataset/observations.jsonl',
              dict(summary(f),sample_id='mv_'+ident(mid,f['simulation_tick'],oid),event_id=event_id,
                   maximum_aspect_difference=angle,observers=[x['usv_id'] for x in members],
                   target_id=oid,instance_id=f['labels'][oid]['instance_id'],
                   views=[observation(x,oid)for x in members],annotation_status='pending',allowed_for_inference=False))
    for oid,members in chains:
        w.add('MultiViewCorrespondenceDataset/role_chains.jsonl',
              dict(summary(members[0]),sample_id='chain_'+ident(mid,oid),target_id=oid,
                   instance_id=members[0]['labels'][oid]['instance_id'],stage='search_clear_continuity',
                   views=[observation(x,oid)for x in members],annotation_status='pending',allowed_for_inference=False))
    w.add('MissionMetadata/missions.jsonl',settings)
    return local

def split_interface(w,settings):
    # Connected components are constraints only. No group is ever assigned to a partition.
    components=[]
    for s in settings:
        tokens={'seed:'+str(s['seed']),'scenario:'+s['scenario_id']}|{'instance:'+x for x in s['instance_ids'].values()}
        group={s['mission_id']}
        for keys,ids in list(components):
            if keys&tokens:
                components.remove((keys,ids));tokens|=keys;group|=ids
        components.append((tokens,group))
    for keys,group in components:
        for mid in sorted(group):
            w.add('SplitMetadata/groups.jsonl',dict(mission_id=mid,group_id=ident(sorted(keys)),partition=None,
                  group_keys=sorted(keys),same_group_missions=sorted(group)))
    save(w.root/'SplitMetadata/policy.json',dict(state='not_assigned',allow_frame_split=False,assignments=[],
        constraints=['whole_mission','same_scenario','same_layout_seed','same_instance','continuous_sequences'],
        note='Only grouping constraints. Do not infer any assignment from order.'))

def build(raw,audit,cache,output,rules,toolroot,raw_ref):
    base=read(audit/'sources.json')
    basis=read(cache/'basis.json')
    check(sha(audit/'sources.sha256')==basis['snapshot']==base['snapshot_sha256']
          and basis['rules']==ident(rules) and basis['code']==sha(HOME/'features.py'),'wrong cache origin')
    check(sha(raw/'MaritimeV12Reviews/collection_manifest.json')==base['index_sha256'],'source manifest changed')
    protect(raw,output)
    api=tools_at(toolroot)
    w=Writer(output)
    all_settings=[];tasks=Counter()
    for family in EVENTS:w.open('Events/'+family+'/events.jsonl')
    try:
        for entry in base['missions']:
            if not entry['included'] or entry['group'] not in rules['groups']:
                w.add('Quality/exclusions.jsonl',entry);continue
            check(not entry['problems'] and entry['status']=='Completed','unreviewed mission')
            s,tracks,lookup=align(raw,entry,cache,rules,api)
            evs,links,chains=derive(raw,entry,s,tracks,lookup,rules)
            stat=emit_mission(w,raw,entry,s,tracks,evs,links,chains,rules)
            tasks.update(stat);all_settings.append(s)
            print(s['scenario_id'],s['group'],len(lookup),len(links),len(evs),dict(stat),flush=True)
            del tracks,lookup,evs,links,chains
        split_interface(w,all_settings)
    finally:w.close()
    save(output/'config.json',rules)
    save(output/'Keyframes/taxonomy.json',KEYS)
    for path in ['sources.sha256','sources.json']:shutil.copyfile(audit/path,output/'Quality'/path)
    manifest=dict(version='MaritimeV1.3',source='MaritimeV1.2',raw_root=raw_ref,derived_root='.',
        paths='image, mask, ground truth, camera, scene and trajectory relative to raw_root; temporal and derived files relative to derived_root',
        source_snapshot=base['snapshot_sha256'],role_counts=tasks,files=w.counts,missions=len(all_settings),
        config_hash=sha(output/'config.json'),partition_status='not_assigned',
        inference_contract='Only inputs for the local current exposure. All other records are annotation-only.',
        roles=BOATS,feature_code_sha256=basis['code'],policy_sha256=sha(toolroot/'input_policy.py'))
    save(output/'manifest.json',manifest)
    return manifest

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('raw',type=arg('raw'))
    p.add_argument('audit',type=arg('experiments'))
    p.add_argument('cache',type=arg('experiments'))
    p.add_argument('out',type=arg('datasets',True))
    p.add_argument('--rules',type=Path,default=HOME/'rules.json')
    p.add_argument('--tools',type=Path,default=HOME.parent)
    p.add_argument('--raw-ref')
    p.add_argument('--version',help='Role directory key, defaults to the new output folder name')
    a=p.parse_args()
    from storage_layout import publish_roles
    store=paths()
    version=a.version or a.out.name
    if store.role_dir(version).exists():p.error('Choose a new role version')

    ref=Path(os.path.relpath(a.raw,a.out)).as_posix()
    if a.raw_ref and (a.out/a.raw_ref).resolve()!=a.raw.resolve():p.error('raw-ref must point to the actual source')
    build(a.raw,a.audit,a.cache,a.out,read(a.rules),a.tools,ref)
    publish_roles(store,a.out,version)

