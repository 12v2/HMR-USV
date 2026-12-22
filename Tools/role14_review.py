"""Versioned review sidecar. All IDs and files are used offline only."""
import json, hashlib, sqlite3, io, random
from pathlib import Path
from datetime import datetime,timezone
from collections import defaultdict, Counter
from PIL import Image, ImageDraw
from jsonschema import validate
from role14_inventory import ROOT,OUT,REG,read,preview_bundle,preview_bytes
from hmr_storage import paths,safe_join
from stage2_qa import check

RULES=read(ROOT/'Configs/role14_quality.json')
STATES=['clearly_recognizable','partially_recognizable','insufficient_evidence','fully_occluded','out_of_view','unreviewed']
STATUS=['unreviewed','approved','needs_correction','ambiguous','rejected']
FIELDS=['semantic_superclass','semantic_class','vessel_subcategory','hull_type','hull_color','hull_structure','cabin','dominant_color','secondary_color']
FLAGS=['eligible_for_training','eligible_for_evaluation','semantic_conflict']
EXCEPTIONS=['non_target','unknown_class','annotation_conflict','invalid_candidate']
EXTRA=['mast','antenna','crane','fishing_equipment','container_stack','rescue_equipment']
def schema(kind):
    props={'reviewed_by':{'type':'string','pattern':r'\S','maxLength':100},'review_notes':{'type':'string','maxLength':3000},
           'visible_attributes':{'type':'array','items':{'type':'string','minLength':1},'uniqueItems':True},
           'semantic_review_status':{'enum':STATUS}}
    if kind=='asset':
        props.update({k:{'type':['string','null'],'minLength':1} for k in FIELDS})
        props.update({k:{'type':'boolean'} for k in FLAGS})
    else:
        props.update(recognizability={'enum':STATES},observed_class={'type':'string'},
                     exception={'enum':['']+EXCEPTIONS},annotation_correct={'enum':['yes','no','unreviewed']})
    required=list(props)
    if kind=='asset':
        props.update({k:{'enum':['unknown','present','absent','not_applicable']} for k in EXTRA})
    return dict(type='object',properties=props,required=required,additionalProperties=False)

def key(x):
    return '/'.join(str(x[k]) for k in ['mission_id','usv_id','frame_id','target_id'])

class Review:
    def __init__(self,db=None):
        self.catalog={x['asset_id']:x for x in read(REG)}
        db=Path(db) if db else paths().annotations/'Role14'/'reviews.sqlite'
        self.db=db;self.votes=defaultdict(dict)
        if db.exists():
            with sqlite3.connect(db) as con:
                for k,user,v in con.execute('select k,user,value from history order by id'):
                    if v:self.votes[k][user]=json.loads(v)
                    else:self.votes[k].pop(user,None)
    def asset_key(self,r):return 'asset/'+r['asset_id']+'/'+str(r['asset_version'])
    def change(self,k,v,undo=False):
        user=v['reviewed_by'].strip();kind=k.split('/')[0]
        if kind=='asset':check(any(k==self.asset_key(a) for a in self.catalog.values()),'version changed')
        validate(v,schema(kind))
        check(set(v['visible_attributes'])<=set(FIELDS+EXTRA),'use approved attribute names')
        if kind=='asset' and (v['semantic_conflict'] or v['semantic_review_status']!='approved'):
            check(not any(v[x] for x in FLAGS[:2]),'conflict or not approved')
        self.db.parent.mkdir(exist_ok=True,parents=True)
        with sqlite3.connect(self.db) as con:
            con.execute('create table if not exists history(id integer primary key,k text,user text,old text,value text,stamp text)')
            con.execute('begin immediate')
            row=con.execute('select old,value from history where k=? and user=? order by id desc limit 1',(k,user)).fetchone()
            old=row[1] if row else None
            now=datetime.now(timezone.utc).isoformat()
            if undo:
                check(row,'no history');value=row[0]
            else:value=json.dumps(dict(v,review_timestamp=now,reviewed_by=user),ensure_ascii=False)
            con.execute('insert into history(k,user,old,value,stamp) values(?,?,?,?,?)',(k,user,old,value,now))
        if value:self.votes[k][user]=json.loads(value)
        else:self.votes[k].pop(user,None)
    def consensus(self,k):
        votes=list(self.votes.get(k,{}).values())
        if any(v.get('semantic_conflict') or v['semantic_review_status'] in ['ambiguous','needs_correction','rejected'] or v.get('annotation_correct')=='no' for v in votes):return {},True
        vs=[v for v in votes if v['semantic_review_status']=='approved']
        if not vs:return {},False
        if any(v.get('annotation_correct','yes')!='yes' for v in vs):return {},False
        equal=lambda v:{i:x for i,x in v.items() if i not in ['reviewed_by','review_timestamp','review_notes']}
        return (vs[0],False) if all(equal(v)==equal(vs[0]) for v in vs) else ({},True)
    def kappa(self,first,second):
        check(first!=second,'distinct reviewers required')
        pairs=[(v[first]['recognizability'],v[second]['recognizability']) for k,v in self.votes.items()
               if k.startswith('image/') and first in v and second in v and all(v[u]['recognizability']!='unreviewed' for u in (first,second))]
        if not pairs:return None
        x,y=map(Counter,zip(*pairs));n=len(pairs)
        pe=sum(x[k]*y[k] for k in x)/n**2
        return (sum(a==b for a,b in pairs)/n-pe)/(1-pe) if pe<1 else None
    def observe(self,x,light=None,quality='unavailable',split='train'):
        a=self.catalog.get(x.get('simulator_type'))
        match=bool(a and a['mesh_id']==x.get('asset') and a['mesh_hash'] and x.get('mesh_hash')==a['mesh_hash'])
        asset,ac=self.consensus(self.asset_key(a)) if match else ({},False)
        image,ic=self.consensus('image/'+key(x))
        b=x['bbox_xyxy'] or [0]*4;w,h=b[2]-b[0],b[3]-b[1]
        px=x['visible_pixels'];occ=x['occlusion_ratio']
        if not px:state='fully_occluded' if x.get('projected_pixels',0) else 'out_of_view'
        elif min(w,h)<RULES['min_side'] or px<RULES['min_pixels'] or occ>RULES['max_partial_occlusion'] or quality=='low':state='insufficient_evidence'
        elif x['truncated'] or occ>RULES['max_clear_occlusion'] or px<RULES['clear_pixels']:state='partially_recognizable'
        else:state='clearly_recognizable'
        human=image.get('recognizability','unreviewed')!='unreviewed'
        if human and px:state=image['recognizability']
        if image.get('recognizability') in ('fully_occluded','out_of_view') and px:ic=True
        conflict=ac or ic or bool(asset and image.get('observed_class') and image['observed_class']!=asset['semantic_class'])
        expected={'fully_occluded':'occluded','out_of_view':'no_target','insufficient_evidence':'abstain'}.get(state,'classify')
        if image.get('exception'):expected=image['exception']
        if match and asset.get('semantic_superclass',a['semantic_superclass'])=='floating_object' and expected=='classify':expected='non_target'
        if conflict:expected='annotation_conflict'
        elif expected=='classify' and x.get('visual_class') in ('','unknown'):expected='unknown_class'
        flag='eligible_for_training' if split=='train' else 'eligible_for_evaluation'
        ok=bool(asset.get(flag) and human and expected=='classify' and px)
        visible={k:asset[k] for k in FIELDS+EXTRA if ok and k in asset['visible_attributes'] and k in image['visible_attributes'] and asset.get(k) not in [None,'unknown','unreviewed','not_applicable']}
        return dict(instance_id=x.get('instance_id'),occlusion_ratio=occ,truncation_ratio=x.get('truncation_ratio'),
            distance_m=x.get('distance_m'),aspect_deg=x.get('aspect_deg'),
            asset_id=a['asset_id'] if match else None,asset_version=a['mesh_hash'] if match else None,
            geometry_group_id=a['geometry_group_id'] if match else None,asset_review_status=asset.get('semantic_review_status','unreviewed'),
            semantic_class=asset.get('semantic_class','unknown'),bbox_width_px=w,bbox_height_px=h,bounding_box_area=w*h,
            visible_pixel_area=px,illumination_condition=light,image_quality=quality,recognizability=state,
            recognizability_source='human_reviewed' if human else 'rule_based_proxy',threshold_version=RULES['threshold_version'],
            attribute_review_status=image.get('semantic_review_status','unreviewed'),visible_attributes=list(visible),
            approved_attributes=visible,expected_response=expected,fine_grained_eligible=ok,review_key=key(x))

def sample_images(missions,limit,seed):
    rng=random.Random(seed);groups=defaultdict(list);counts=Counter()
    for folder in missions:
        p=Path(folder).resolve();check(p.is_relative_to(paths().raw.resolve()),'raw only')
        sc=read(p/'scenario.json')
        with (p/'TargetAnnotations/instances.jsonl').open(encoding='utf-8-sig') as f:
            for line in f:
                x=json.loads(line);check(x['mission_id']==p.name,'mission')
                area=x['visible_pixels'];occ=x['occlusion_ratio']
                tags=[x['scenario_id'],x['visual_class'],x['role_id'],x['usv_id']+'/'+x.get('sensor_id','rgb'),
                      'small' if area<500 else 'large','far' if x['distance_m']>80 else 'near',
                      'occluded' if occ>.2 else 'clear',sc['light'],'OOD' if x['scenario_id'] in read_domains else 'ID',
                      'positive' if area else 'hidden' if x.get('projected_pixels') else 'empty']
                k=tuple(tags);counts[k]+=1
                entry=(p,x,tags)
                if len(groups[k])<limit:groups[k].append(entry)
                elif (j:=rng.randrange(counts[k]))<limit:groups[k][j]=entry
    return [x for g in groups.values() for x in g]
read_domains=read(ROOT/'Configs/role_build.json')['ood']['scenario']

def create_app(missions=(),limit=2,seed=1428,db=None):
    import secrets
    from flask import Flask,request,jsonify,send_file,abort
    app=Flask(__name__);app.config['MAX_CONTENT_LENGTH']=32000
    token=secrets.token_hex(24)
    inv=read(OUT/'asset_inventory.json');near=read(OUT/'asset_semantic_conflicts.json')['similar']
    images=preview_bundle()
    samples=sample_images(missions,limit,seed)
    review=Review(db);assets=list(review.catalog.values())
    def item(mode,i):
        if mode=='asset':
            a=assets[i];k=a['mesh_id'];o=inv.get(k,{})
            friends=[next(m for m in x['pair'] if m!=k) for x in near if k in x['pair']]
            return review.asset_key(a),dict(a,shared=o.get('bindings'),prefabs=o.get('prefabs'),similar=friends,preview=o.get('preview'))
        if mode!='image':abort(404)
        p,x,tags=samples[i]
        return 'image/'+key(x),dict(tags=tags,visible_pixels=x['visible_pixels'],distance=x['distance_m'],occlusion=x['occlusion_ratio'],frame=x['frame_id'])
    @app.before_request
    def guard():
        if request.host.split(':')[0]!='127.0.0.1':abort(403)
        if request.method=='POST' and request.headers.get('X-Review')!=token:abort(403)
    @app.get('/')
    def page():return (ROOT/'Tools/role14_review.html').read_text(encoding='utf8').replace('__TOKEN__',token)
    @app.get('/list/<mode>')
    def listing(mode):
        user=request.args.get('user','')
        rows=[]
        for i in range(len(assets if mode=='asset' else samples)):
            k,meta=item(mode,i)
            saved=review.votes.get(k,{}).get(user,{})
            rows.append(dict(i=i,meta=meta,saved=saved,conflict=review.consensus(k)[1] or bool(meta.get('similar'))))
        return jsonify(rows=rows,schema=schema(mode))
    @app.post('/edit/<mode>/<int:i>')
    def update(mode,i):
        try:
            k,_=item(mode,i);review.change(k,request.json['data'],request.json.get('undo'))
            return jsonify(ok=True)
        except Exception as exc:return jsonify(error=str(exc)),400
    @app.get('/media/<mode>/<int:i>')
    def media(mode,i):
        if mode=='asset':
            name=item(mode,i)[1]['preview']
            if not name:abort(404)
            return send_file(io.BytesIO(preview_bytes(name,images)),mimetype='image/png')
        p,x,_=samples[i]
        def local(k):
            path=safe_join(p,x[k]);check(path.resolve().is_relative_to(p),'unsafe path');return path
        with Image.open(local('image_ref')) as src:im=src.convert('RGB')
        if request.args.get('mask')=='1' and x['mask_ref']:
            with Image.open(local('mask_ref')) as m:im.paste((0,255,180),mask=m.convert('RGB').getchannel('G').point(lambda a:a//2))
        if x['bbox_xyxy']:
            if 'crop' in request.args:im=im.crop(x['bbox_xyxy'])
            elif request.args.get('box')=='1':ImageDraw.Draw(im).rectangle(x['bbox_xyxy'],outline='#ffbf48',width=2)
        buf=io.BytesIO();im.save(buf,'PNG');buf.seek(0)
        return send_file(buf,mimetype='image/png')
    return app
if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('missions',nargs='*');parser.add_argument('--per-stratum',type=int,default=2)
    parser.add_argument('--seed',type=int,default=1428)
    args=parser.parse_args()
    create_app(args.missions,args.per_stratum,args.seed).run(host='127.0.0.1',port=8765,threaded=False)
