"""Create a read-only, self-contained HTML interface with relative links to raw RGB."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path
from hmr_storage import paths
from role14_access import ROOT,read,lines,check,encode
from role14_e3a import digest,write_rows,dump

HERE=Path(__file__).resolve().parent
ANCHORS=('CANDIDATE_DISCOVERED','RECOGNITION_RESPONSE','HANDOFF_ACK')


def select_keys(row,keys):
    return {k:row[k] for k in keys.split()}


def present(root):
    data=read(root/'audit.json')
    check((root/data['relative_raw']).resolve()==paths().raw.resolve(),'storage path changed')
    ids=set();meshes=set();seeds={};unique=Counter();brief=[];links=[]
    for code,r in data['runs'].items():
        folder=root/code
        raw=paths().raw_ref(r['raw_ref'])
        seeds[code]=read(raw/'scenario.json')['seed']
        for rel,expected in r['source_sha256'].items():
            check(digest(raw/rel)==expected,'source changed: '+rel)
        geo=list(lines(raw/'TargetAnnotations/instances.jsonl'))
        ids.update(x['instance_id'] for x in geo)
        meshes.update(x['mesh_hash'] for x in geo)
        r['meshes']=len(set(x['mesh_hash'] for x in geo))
        fs=defaultdict(list)
        common=dict(mission_id=r['mission_id'],scenario_id=r['scenario_id'],edition=code,
                    allowed_for_inference=False,human_verified=False)
        ref={}
        if code=='D':
            d4=paths().resolve(read(root/'cohort.json')['historical_d4']+'/'+r['mission_id'],'roles')
            ref={(f['usv_id'],f['frame_id']):f['frame_uid'] for f in lines(d4/'frames.jsonl')}
        for f in lines(folder/'frames.jsonl'):
            u,i=f['usv_id'],f['frame_id']
            check(f['mission_id']==r['mission_id'] and (raw/f['image_ref']).is_file(),'frame origin')
            d4uid=ref.get((u,i))
            if code=='D':check(d4uid and f['frame_uid'].startswith(d4uid),'D4 UID mapping')
            links.append(dict(**common,usv_id=u,role_id=f['role_id'],frame_id=i,sensor_id='rgb',
                simulation_tick=f['simulation_tick'],timestamp_utc=f['timestamp_utc'],image_ref=f['image_ref'],
                e3a_frame_uid=f['frame_uid'],timeline_frame_uid=f"{r['mission_id']}/{u}/{i}",d4_frame_uid=d4uid))
            fs[u].append(dict(i=i,t=f['simulation_tick'],file=f['image_ref'],size=f['size'],
                labels={t:[l['grade'],l['bbox_xyxy'],l['visible_pixels'],l['flags'],l['state']]
                        for t,l in f['labels'].items()}))
        r['frames']=fs
        r['targets']=list(lines(folder/'targets.jsonl'))
        r['gaps']=[select_keys(g,'gap_id target_id usv_id cause before_frame after_frame before_frames after_frames missing_frames lower_bound_s upper_bound_s context_222 first_missing_tick return_tick') for g in lines(folder/'gaps.jsonl') if g['kind']=='reappearance']
        r['views']=[select_keys(g,'simulation_tick target_id visible_usvs qualified_usvs event_id') for g in lines(folder/'multiview.jsonl')]
        r['runs']=[select_keys(g,'usv_id target_id start_frame end_frame best_frame frames qualified span_s start_tick end_tick event_id') for g in lines(folder/'visibility.jsonl')]
        r['chains']=[]
        coverage=Counter()
        checked=Counter()
        def entry(kind,oid,t,uid,tick,why):
            f=next(x for x in r['targets'] if x['target_id']==t and x['usv_id']==uid)
            fr=next(x for x in reversed(fs[uid]) if x['t']<=tick)
            brief.append(dict(**common,kind=kind,reference=oid,target_id=t,instance_id=f['instance_id'],
                usv_id=uid,role_id=f['role_id'],simulation_tick=tick,rgb_tick=fr['t'],frame_id=fr['i'],
                image_ref=fr['file'],review_reason=why))
        for c in lines(folder/'chains.jsonl'):
            info=select_keys(c,'correlation_id status target_id same_instance classification ack reason start_tick end_tick communication_closed anchors_all_visible')
            info['stages']=[select_keys(v,'usv_id tick rgb_tick frame_id message_type available_tick target_id visible qualified') for v in c['stages']]
            r['chains'].append(info)
            if not c['same_instance']:continue
            anchors=[next(m for m in info['stages'] if m['message_type']==mt) for mt in ANCHORS]
            coverage[c['target_id']]+=1
            checked['all_anchor_A']+=all(x['qualified'] for x in anchors)
            checked['R_A']+=anchors[1]['qualified'] is True
            checked['T_A']+=anchors[2]['qualified'] is True
            checked['T_visible']+=anchors[2]['visible'] is True
            if c['anchors_all_visible'] is not True:
                entry('chain',c['correlation_id'],c['target_id'],anchors[2]['usv_id'],anchors[2]['tick'],'anchor_visibility_gap')
        r['anchor_evidence']=dict(checked)
        r['closed_targets']=coverage
        for g in r['gaps']:
            if g['usv_id']==r['tracking_boat'] and g['cause']=='full_occlusion' and g['context_222']:
                entry('gap',g['gap_id'],g['target_id'],g['usv_id'],g['first_missing_tick'],'tracking_context_222')
        for t in r['targets']:
            if t['role_id']=='target_recognition' and t['visible'] and not t['grade_counts'].get('A',0):
                u=t['usv_id'];target=t['target_id']
                shot=max(fs[u],key=lambda f:f['labels'][target][2])
                entry('visible',target,target,u,shot['t'],'no_A_on_recognition_boat')
        # One synchronous example per qualifying target, never count all frames as unique ships.
        done=set()
        for v in r['views']:
            t=v['target_id']
            if len(v['qualified_usvs'])==3 and t not in done:
                entry('multi',v['event_id'],t,r['tracking_boat'],v['simulation_tick'],'triple_A_example')
                done.add(t)
        unique.update({'rgb':r['rgb'],'masks':r['mask_count'],'target_mission':r['target_count'],
                       'labels':r['stats']['labels'],'visible':r['stats']['visible'],'returns':r['returns'],
                       'visible_runs':r['stats']['visible_runs'],'full':r['stats']['returns'].get('full_occlusion',0),
                       'no_projection':r['stats']['returns'].get('no_projection',0),
                       'mixed':r['stats']['returns'].get('mixed_or_unresolved',0),
                       'context':r['tracking_context'],'matched':r['communication']['same_instance'],
                       'chains':r['communication']['chains'],'replies':r['communication']['replies'],
                       'unknown':r['communication']['unknown_replies'],'events_after_rgb':r['communication']['events_after_rgb'],
                       'measurements_after_rgb':r['communication']['measurements_after_rgb']})
        for cam in r['temporal']['cameras'].values():
            unique.update({k:cam[k] for k in ('pairs','near_pairs','exact_pairs','decoded')})
    unique.update(dict(distinct_instance_strings=len(ids),mesh_hashes=len(meshes)))
    data.update(totals=dict(unique),queue=brief,seeds=seeds)
    return data,links


def publish(root):
    root=Path(root).resolve()
    check(root.is_relative_to(paths().experiments.resolve()) and not (root/'FAILED.json').exists(),'not a finished E3A audit')
    data,links=present(root)
    template=HERE/'role14_e3a.html'
    body=template.read_text(encoding='utf-8')
    check(body.count('/*__E3A__*/')==1,'template slot')
    body=body.replace('/*__E3A__*/',encode(data).replace('<',r'\u003c'))
    with (root/'index.html').open('x',encoding='utf8',newline='\n') as f:f.write(body)
    boundary=dict(allowed_for_inference=False,human_verified=False,scope='audit_only')
    write_rows(root/'frame_links.jsonl',links,boundary)
    write_rows(root/'review_queue.jsonl',data['queue'],boundary)
    dump(root/'overview.json',dict(**boundary,totals=data['totals'],seeds=data['seeds'],
        by_mission={code:select_keys(r,'mission_id anchor_evidence closed_targets meshes')
                    for code,r in data['runs'].items()},suggestions=len(data['queue'])))
    sources=[p for p in HERE.glob('role14_e3a*') if p.suffix in ('.html','.py')]
    sources += [ROOT/'Tools'/(name+'.py') for name in ('role14_d4','role14_semantics','role14_keyframes','role14_access','hmr_storage')]
    sources += [ROOT/'Configs/role14_quality.json',ROOT/'Configs/maritime_taxonomy.json',ROOT/'Tools/MaritimeV13/rules.json']
    dump(root/'tool_hashes.json',{p.name:digest(p) for p in sources})
    with (root/'SHA256SUMS').open('x',encoding='utf8',newline='\n') as fp:
        for p in sorted(root.rglob('*')):
            if p.is_file() and p.name!='SHA256SUMS':
                fp.write(digest(p)+'  '+p.relative_to(root).as_posix()+'\n')
    print(root/'index.html',data['totals'],len(data['queue']))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('audit')
    publish(paths().resolve(p.parse_args().audit,'experiments',True))
