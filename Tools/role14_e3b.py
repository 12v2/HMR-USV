"""E3-B offline quality review. No simulation, release or inference inputs."""
import argparse
import hashlib
import io
import json
import os
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
from PIL import Image, __version__ as pillow_version
import skimage
from skimage.metrics import structural_similarity
from hmr_storage import paths, safe_join
from role14_access import ROOT, check, read, lines, encode, trusted_file
from role14_e3a import digest, dump, snapshot
from role14_e3a_events import unique, RULES, FIELDS
from role14_e3a_temporal import MAD_LIMIT

KEY = ('usv_id','frame_id','target_id')
S,R,T = 'environment_search','target_recognition','target_tracking'
OFFLINE = dict(allowed_for_inference=False, human_verified=False, scope='offline_audit_only')
HERE = Path(__file__).resolve()
def ratio(a,b):
    return round(a/b,7) if b else None

def quant(values):
    items=[x for x in values if x is not None]
    return dict(n=len(items),p10_p50_p90=np.round(np.percentile(items,[10,50,90]),6).tolist() if items else None)

def focus(gray,mask,limit):
    # Only Laplacian stencils wholly inside the foreground. No artificial box border.
    core=mask[1:-1,1:-1]&mask[1:-1,:-2]&mask[1:-1,2:]&mask[:-2,1:-1]&mask[2:,1:-1]
    n=int(core.sum())
    if n<limit:return n,None
    y=gray.astype(np.float32)
    lap=y[1:-1,:-2]+y[1:-1,2:]+y[:-2,1:-1]+y[2:,1:-1]-4*y[1:-1,1:-1]
    return n,round(float(lap[core].var()),4)

def context(gray,fg,c):
    y=gray.astype(np.int16)
    bg=~fg
    # Forward differences, both endpoints outside the union of task masks.
    region=bg[:-1,:-1]&bg[1:,:-1]&bg[:-1,1:]
    gx=abs(y[:-1,1:]-y[:-1,:-1])
    gy=abs(y[1:,:-1]-y[:-1,:-1])
    lower=bg.copy()
    lower[:len(bg)//2]=False
    return dict(luma_mean=round(float(y.mean()),3),dark_fraction=float((y<=c['dark_luma']).mean()),
                bright_fraction=float((y>=c['bright_luma']).mean()),
                background_edges=ratio(int(((np.maximum(gx,gy)>=c['edge_threshold'])&region).sum()),int(region.sum())),
                lower_highlights=ratio(int(((y>=c['lower_highlight_luma'])&lower).sum()),int(lower.sum())))

def band(x,bins):
    return 0 if x<bins[0] else 1 if x<bins[1] else 2

def comparable(a,b):
    return round(float(structural_similarity(a,b,data_range=255,gaussian_weights=True,
                        sigma=1.5,use_sample_covariance=False)),7)

def target_metrics(raw,f,t,l,x,v,gray,fg,c):
    for src in (x,v):
        check(all(src[k]==f[k] for k in FIELDS[:8]) and src['instance_id']==l['instance_id'] and
              src['target_id']==t and src['visible_pixels']==l['visible_pixels'] and
              src['projected_pixels']==x['projected_pixels'],'identity or timing conflict')
    check(all(x[k]==l[k] for k in ('bbox_xyxy','truncated','distance_m','mask_ref','target_visible'))
          and x['image_ref']==f['image_ref'],'geometry mismatch')
    pix=x['visible_pixels']
    proj=x['projected_pixels']
    vis=ratio(pix,proj)
    check(0<=pix<=proj and bool(pix)==x['target_visible'] and
          (not proj or abs(vis-x['visible_ratio'])<1e-5),'pixel counts')
    row=dict(l,target_id=t,projected_pixels=proj,visible_ratio=vis,
             total_loss_ratio=ratio(proj-pix,proj),water_loss_ratio=v['water_loss_fraction'] if v['method']=='target_water_scene' else None,
             edge_test=v['edge_test'],truncation_area_ratio=None,
             aspect_deg=x['aspect_deg'],angle_band=['bow','side','stern'][band(abs(x['aspect_deg']),c['aspect_degrees'])],
             distance_band=['near','middle','far'][band(x['distance_m'],c['distance_m'])],
             image_share=ratio(pix,gray.size),bbox_share=None,focus_support=0,focus_lap_var=None,
             geometry_grade=l['grade'],mask_sha256=None)
    if not proj:
        check(not x['mask_ref'] and not pix,'unexpected empty mask')
        return row
    content=trusted_file(raw,x['mask_ref']).read_bytes()
    row['mask_sha256']=hashlib.sha256(content).hexdigest()
    with Image.open(io.BytesIO(content)) as im:
        check(im.format=='PNG' and im.size==tuple(f['size']),'mask size')
        g=im.getchannel('G')
        check(g.histogram()[255]==pix and im.getchannel('R').histogram()[255]==proj
              and list(g.getbbox() or [])==x['bbox_xyxy'],'mask pixels or box')
        if pix:
            a,b,r,d=x['bbox_xyxy']
            patch=np.asarray(g.crop((a,b,r,d)))==255
            fg[b:d,a:r]|=patch
            row['bbox_share']=ratio((r-a)*(d-b),gray.size)
            row['focus_support'],row['focus_lap_var']=focus(gray[b:d,a:r],patch,c['min_focus_support'])
    return row

def search_grade(frame):
    if frame['adjacent_exact']:return 'C','exact_repeat'
    if not frame['visible_ids']:return 'C','empty_context'
    if frame['first_ids'] or frame['far_ids'] or len(frame['visible_ids'])>=2:
        return 'A','discovery_distance_or_multiple'
    return 'B','single_context'

def recognition_grade(l):
    if not l['target_visible']:return 'N'
    if l['grade']=='C' or l['focus_lap_var'] is None:return 'C'
    return l['grade']

def window(group,hz):
    first,last=group[0],group[-1]
    check(last['simulation_tick']-first['simulation_tick']==hz and
          all(b['frame_id']==a['frame_id']+1 and b['simulation_tick']>a['simulation_tick'] and
              a['usv_id']==b['usv_id'] and b['role_id']==a['role_id']==T for a,b in zip(group,group[1:])),
          'tracking discontinuity')
    seen=[set(x['visible_ids']) for x in group]
    continuous=sorted(set.intersection(*seen))
    good=sorted(set.intersection(*(set(x['qualified_ids']) for x in group)))
    returned=[]
    for t in set.union(*seen):
        flags=''.join('1' if t in v else '0' for v in seen)
        if re.search('10+1',flags):returned.append(t)
    return dict({k:first[k] for k in FIELDS},**OFFLINE,end_frame_id=last['frame_id'],end_tick=last['simulation_tick'],
        end_timestamp_utc=last['timestamp_utc'],frame_uids=[x['frame_uid'] for x in group],
        ordered_frame_refs=[x['image_ref'] for x in group],continuous_ids=continuous,continuous_A_ids=good,
        gap_return_ids=sorted(returned),grade='A' if good else 'B' if continuous else 'C')

def verified_source(st,c):
    folder=safe_join(st.experiments,c['audit'])
    code=c['edition']
    checksums={k:v for v,k in (line.split('  ',1) for line in (folder/'SHA256SUMS').read_text().splitlines())}
    def verified(name):
        f=trusted_file(folder,code+'/'+name)
        check(digest(f)==checksums[code+'/'+name],name+' audit digest')
        return f
    sm=read(verified('summary.json'))
    check(sm['source_edition']==code and sm['allowed_for_inference'] is False,'source edition')
    raw=st.raw_ref(sm['raw_ref'])
    check(raw.name==sm['mission_id'] and read(raw/'mission_report.json')['status']=='Completed','source')
    check(snapshot(raw)==sm['file_metadata_digest'],'E3-A source changed, re-audit')
    for k,v in sm['source_sha256'].items():
        check(digest(trusted_file(raw,k))==v,k)
    check(not verified('issues.jsonl').stat().st_size,'quarantined input')
    return raw,sm,verified('frames.jsonl'),verified('multiview.jsonl'),folder

def analyze(st,c,out):
    raw,sm,source,multi,folder=verified_source(st,c)
    frames=list(lines(source))
    check(len(frames)==sm['rgb']==len({r['frame_uid'] for r in frames}),'frame count')
    scene=raw/'EnvironmentMetadata/e2_rendering.json'
    rendering=read(scene) if scene.exists() else None
    instances=unique(lines(raw/'TargetAnnotations/instances.jsonl'),KEY)
    water=unique(lines(raw/'TargetAnnotations/visibility_audit.jsonl'),KEY)
    groups=defaultdict(list)
    objects=[]
    links=defaultdict(list)
    roles={}
    identities={}
    for f in frames:
        u=f['usv_id']
        role=f['role_id']
        check(f['mission_id']==sm['mission_id'] and f['scenario_id']==sm['scenario_id'] and
              f['valid'] and not f['allowed_for_inference'] and len(f['labels'])==sm['target_count'],'frame')
        check(roles.setdefault(u,role)==role and role in (S,R,T),'role change')
        groups[u].append(f)
    check(len(groups)==3 and set(roles.values())=={S,R,T},'roles')
    for u,fs in groups.items():
        prev=None
        observed=set()
        print(u,roles[u],len(fs),flush=True)
        for idx,f in enumerate(fs,1):
            check(f['frame_id']==idx and (idx==1 or fs[idx-2]['simulation_tick']<f['simulation_tick']),'timeline')
            data=trusted_file(raw,f['image_ref']).read_bytes()
            check(hashlib.sha256(data).hexdigest()==f['sha256'],'RGB hash')
            with Image.open(io.BytesIO(data)) as im:
                check(im.format=='PNG' and im.size==tuple(f['size']),'RGB size')
                gray=im.convert('L')
                thumb=np.asarray(gray.resize(tuple(c['similarity_size']),Image.Resampling.BOX))
                y=np.asarray(gray)
            fg=np.zeros(y.shape,bool)
            row={k:f[k] for k in FIELDS}
            ls=[]
            for t,l in sorted(f.pop('labels').items()):
                k=(u,idx,t)
                check(identities.setdefault(t,l['instance_id'])==l['instance_id'],'cross-boat ID mismatch')
                item=target_metrics(raw,f,t,l,instances.pop(k),water.pop(k),y,fg,c)
                item.update(row,**OFFLINE)
                if f['role_id']==R:item['recognition_grade']=recognition_grade(item)
                objects.append(item)
                if item['target_visible']:
                    ls.append(item)
                    links[f['simulation_tick'],t].append(item)
            ids={l['target_id'] for l in ls}
            check(ids==set(f['visible_ids']) and {l['target_id'] for l in ls if l['grade']=='A'}==set(f['qualified_ids']),'visible target mismatch')
            support,lap=focus(y,np.ones(y.shape,bool),c['min_focus_support'])
            ss=comparable(prev,thumb) if prev is not None else None
            f.update(context(y,fg,c),sharpness_lap_var=lap,adjacent_ssim=ss,
                     similarity_alert=ss>=c['similar_ssim'] if ss is not None else None,
                     first_ids=sorted(ids-observed),far_ids=[l['target_id'] for l in ls if l['distance_band']=='far'],
                     visible_count=len(ls))
            if f['role_id']==S:f['search_grade'],f['search_reason']=search_grade(f)
            prev=thumb
            observed|=ids
    check(not instances and not water and len(identities)==len(set(identities.values()))==sm['target_count'],'unmatched annotation')
    ws=sm['temporal']['windows']
    n=ws['length']
    seq=groups[sm['tracking_boat']]
    windows=[window(seq[i:i+n],sm['clock_hz']) for i in range(len(seq)-n+1)]
    check(len(windows)==ws['count'] and sum(bool(w['continuous_A_ids']) for w in windows)==ws['same_qualified_target_all_frames'],'E3-A tracking drift')
    views=[]
    for v in lines(multi):
        items=links[v['simulation_tick'],v['target_id']]
        check(v['mission_id']==sm['mission_id'] and {i['usv_id'] for i in items}==set(v['visible_usvs']) and
              all(i['instance_id']==v['instance_id'] and i['timestamp_utc']==items[0]['timestamp_utc'] for i in items),'view mismatch')
        diffs=[abs((i['aspect_deg']-j['aspect_deg']+180)%360-180) for i in items for j in items]
        views.append(dict(v,max_aspect_gap=max(diffs),views=[{k:i[k] for k in
            ('usv_id','role_id','frame_id','sensor_id','frame_uid','image_ref','aspect_deg','distance_m','visible_pixels','image_share','geometry_grade')} for i in items]))
    check(len(views)==sum(len(it)>1 for it in links.values())==sm['stats']['multi'],'view coverage')
    visible=[x for x in objects if x['target_visible']]
    check(len(visible)==sm['stats']['visible'] and Counter(l['grade'] for l in objects)==sm['stats']['grades'],'label total drift')
    def counts(rows,key):
        return Counter(str(x[key]) for x in rows)
    reports={}
    for u,fs in groups.items():
        vs=[x for x in visible if x['usv_id']==u]
        report=dict(role=roles[u],size=fs[0]['size'],rgb=len(fs),visible=len(vs),distinct=len(counts(vs,'target_id')),
            targets=counts(vs,'target_id'),classes=counts(vs,'class_name'),geometry=counts(vs,'geometry_grade'),
            distance=counts(vs,'distance_band'),aspect=counts(vs,'angle_band'),states=counts(vs,'state'),
            truncation=counts(vs,'edge_test'),confirmed_fraction=ratio(sum(l['edge_test']=='confirmed_outside' for l in vs),len(vs)),
            exact_pairs=sum(bool(f['adjacent_exact']) for f in fs),ssim_alerts=sum(bool(f['similarity_alert']) for f in fs),
            mad_alerts=sum(bool(f['adjacent_near']) for f in fs),pairs=len(fs)-1,
            frame_metrics={k:quant(f[k] for f in fs) for k in ['sharpness_lap_var','background_edges','luma_mean','lower_highlights','bright_fraction','dark_fraction','visible_count','adjacent_ssim']},
            object_metrics={k:quant(l[k] for l in vs) for k in ['visible_pixels','image_share','bbox_share','visible_ratio','object_occlusion_ratio','distance_m','focus_lap_var']})
        if roles[u]==S:
            report.update(samples=counts(fs,'search_grade'),unit='搜索帧',first_frames=sum(bool(f['first_ids']) for f in fs),
                far_frames=sum(bool(f['far_ids']) for f in fs),multiple_frames=sum(len(f['visible_ids'])>=2 for f in fs))
        if roles[u]==R:
            core=[l for l in vs if l['recognition_grade']=='A']
            report.update(samples=counts(vs,'recognition_grade'),unit='可见目标观测',core_classes=counts(core,'class_name'),
                          core_targets=counts(core,'target_id'),core_distance=counts(core,'distance_band'),core_angle=counts(core,'angle_band'))
        if roles[u]==T:
            report.update(samples=counts(windows,'grade'),unit='时间窗',windows=len(windows),
                with_return=sum(bool(w['gap_return_ids']) for w in windows),overlap=ws['adjacent_overlap_rate'],
                continuous_A_instances=sorted(set(t for w in windows for t in w['continuous_A_ids'])))
        reports[u]=report
    overview=dict(**OFFLINE,config=c,mission_id=sm['mission_id'],scenario_id=sm['scenario_id'],source_edition=sm['source_edition'],
        targets=len(identities),seconds=sm['seconds'],rgb=len(frames),object_rows=len(objects),visible=len(visible),
        projected=sum(l['projected_pixels']>0 for l in objects),rendering=rendering,boats=reports,geometry=sm['stats']['grades'],
        multi=len(views),three=sum(len(v['views'])==3 for v in views),three_targets=sorted(set(v['target_id'] for v in views if len(v['views'])==3)),
        three_all_A=sum(len(v['views'])==3 and all(l['geometry_grade']=='A' for l in v['views']) for v in views),
        three_angle=quant(v['max_aspect_gap'] for v in views if len(v['views'])==3),
        role_windows=ws,clock_hz=sm['clock_hz'],raw_ref=sm['raw_ref'],relative_raw=os.path.relpath(raw,out).replace(os.sep,'/'),
        source_hashes=dict(sm['source_sha256'],audit_sha256s=digest(folder/'SHA256SUMS'),
                           rendering=digest(scene) if scene.exists() else None),file_metadata_digest=sm['file_metadata_digest'],
        versions=dict(numpy=np.__version__,pillow=pillow_version,skimage=skimage.__version__),
        rules=RULES,mad_limit=MAD_LIMIT)
    for name,items in [('frames',frames),('objects',objects),('tracking',windows),('multiview',views)]:
        with (out/(name+'.jsonl')).open('x',encoding='utf8',newline='\n') as f:
            for r in items:f.write(encode(r)+'\n')
    check(snapshot(raw)==sm['file_metadata_digest'],'archive changed during review')
    return overview

def publish(out,summary):
    template=HERE.with_suffix('.html')
    summary['tool_sha256']={p.name:digest(p) for p in [HERE,template,ROOT/'Tools/role14_e3a_events.py',
        ROOT/'Tools/role14_e3a_temporal.py',ROOT/'Tools/role14_keyframes.py',ROOT/'Tools/role14_e3a.py']}
    dump(out/'summary.json',summary)
    data={'summary':summary}
    for k in ('frames','objects','tracking','multiview'):
        data[k]=list(lines(out/(k+'.jsonl')))
    page=template.read_text(encoding='utf8').replace('/*DATA*/null',encode(data).replace('<','\\u003c'))
    with (out/'index.html').open('x',encoding='utf8') as fp:fp.write(page)
    with (out/'SHA256SUMS').open('x',encoding='utf8') as fp:
        for f in sorted(out.iterdir()):
            if f.name!='SHA256SUMS':fp.write(digest(f)+'  '+f.name+'\n')

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--config',type=Path,default=ROOT/'Configs/role14_e3b.json')
    args=ap.parse_args()
    c=read(args.config)
    st=paths()
    code=c['edition']
    check(code in ('D','E1','E2') and c['output']=='Role14/E3B','invalid source or output')
    check(all(len(c[k])==2 and 0<c[k][0]<c[k][1] for k in ['distance_m','aspect_degrees'])
          and c['aspect_degrees'][1]<=180 and 0<=c['similar_ssim']<=1 and c['min_focus_support']>0
          and 0<=c['dark_luma']<c['lower_highlight_luma']<=c['bright_luma']<=255 and 0<c['edge_threshold']<=255
          and len(c['similarity_size'])==2 and all(11<=x<=4096 for x in c['similarity_size']),'invalid metric settings')
    name=code+'_'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ')
    out=st.resolve(c['output']+'/'+name,'experiments',True)
    out.mkdir(exist_ok=False,parents=True)
    print(out,flush=True)
    try:
        dump(out/'config.json',c)
        result=analyze(st,c,out)
        publish(out,result)
        print('Verified',result['rgb'],result['visible'],result['three'],out/'index.html')
    except BaseException as exc:
        dump(out/'FAILED.json',dict(status='D',**OFFLINE,error=str(exc),reason='invalid or interrupted audit; do not use'))
        raise

if __name__=='__main__':main()
