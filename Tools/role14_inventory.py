"""Read Unity's MaritimeMesh triangle streams. No scene or prefab writes."""
from pathlib import Path
import io, base64
import hashlib, json, itertools, re, struct, collections
import numpy as np
from PIL import Image, ImageDraw

ROOT=Path(__file__).resolve().parents[1]
CFG=ROOT/'Configs/MaritimeV12'
OUT=ROOT/'Docs/Role14/Quality'
REG=ROOT/'Configs/asset_semantic_registry.json'
def read(p):return json.loads(p.read_bytes())
def write(p,v):
    p.parent.mkdir(exist_ok=True,parents=True)
    p.write_text(json.dumps(v,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')
def digest(b):return hashlib.sha256(b).hexdigest()
def guid(p):return re.search('guid: (\\w+)',Path(str(p)+'.meta').read_text()).group(1)

def geometry(p):
    data=p.read_bytes()
    if p.suffix=='.obj':
        points=[];faces=[]
        for line in data.decode().splitlines():
            if line.startswith('v '):points.append(list(map(float,line.split()[1:4])))
            if line.startswith('f '):
                ids=[int(x.split('/')[0])-1 for x in line.split()[1:]]
                faces.extend([[ids[0],i,j] for i,j in zip(ids[1:],ids[2:])])
        return np.array(points)[faces],np.full((len(faces),3),171)
    pos=4;vertices=[];colors=[]
    for _ in range(struct.unpack_from('<i',data)[0]):
        rgb=data[pos:pos+3]
        n=struct.unpack_from('<i',data,pos+3)[0];pos+=7
        if n<3 or n%3:raise ValueError(p)
        vertices.append(np.frombuffer(data,'<f4',n*3,pos).reshape(-1,3,3))
        colors.extend([list(rgb)]*(n//3));pos+=n*12
    if pos!=len(data):raise ValueError(p)
    return np.vstack(vertices).astype(float),np.array(colors)

def describe(v):
    low=v.min((0,1));extent=v.max((0,1))-low
    centered=(v-low)/np.maximum(extent,1e-9)
    keys=np.rint(centered*100000).astype('<i4').view('V12').reshape(-1,3)
    canonical=np.sort(np.sort(keys,axis=1).view('V36').ravel())
    # Coarse orthogonal silhouette signatures for manual comparison only.
    signature=[]
    for a,b in [(0,1),(0,2),(2,1)]:
        im=Image.new('1',(32,32));pen=ImageDraw.Draw(im)
        for tri in centered[:,:,[a,b]]*31:pen.polygon(tri.flatten().tolist(),fill=1)
        signature.append(np.array(im).ravel())
    return digest(canonical.tobytes()),extent,np.concatenate(signature)

# Both the static report (file://) and review server consume a single bundle.
PREVIEW_PREFIX = 'window.HmrAssetPreviews = '
def preview_bundle():
    path = OUT/'previews.js'
    if not path.exists():
        return {}
    text = path.read_text(encoding='utf8')
    if not text.startswith(PREVIEW_PREFIX):
        raise ValueError('Invalid preview bundle')
    return json.loads(text[len(PREVIEW_PREFIX):])

def preview_bytes(name, bundle):
    if name in bundle:
        return base64.b64decode(bundle[name], validate=True)
    # Support existing loose PNG inventories, never read outside previews.
    if not re.fullmatch(r'previews/[0-9a-f]{20}\.png', name):
        raise ValueError('Invalid preview key')
    return (OUT/name).read_bytes()

def preview(v,c):
    tile=256;sheet=Image.new('RGB',(tile*3,tile*2),'#dbe4ee')
    v=v-(v.min((0,1))+v.max((0,1)))/2
    normal=np.cross(v[:,1]-v[:,0],v[:,2]-v[:,0])
    normal/=np.maximum(1e-12,np.linalg.norm(normal,axis=1)[:,None])
    palette=np.clip(c*(.68+.36*np.abs(normal@np.array([.3,.85,.4])))[:,None],0,255).astype(int)
    for i,eye in enumerate([[0,0,1],[0,0,-1],[-1,0,0],[1,0,0],[1,.6,1],[0,1,0]]):
        eye=eye/np.linalg.norm(eye)
        right=np.cross([0,1,0] if i!=5 else [0,0,-1],eye)
        right/=np.linalg.norm(right)
        xyz=v@np.stack([right,np.cross(right,eye),eye],axis=1)
        xy=xyz[:,:,:2]
        xy=xy*(.45*tile/np.max(abs(xy)))+tile*.5
        im=Image.new('RGB',(tile,tile),'#dbe4ee');pen=ImageDraw.Draw(im)
        for j in np.argsort(xyz[:,:,2].mean(1)):
            pen.polygon(xy[j].flatten().tolist(),fill=tuple(palette[j]))
        sheet.paste(im,(tile*(i%3),tile*(i//3)))
    buf = io.BytesIO()
    sheet.save(buf, format='PNG')
    return base64.b64encode(buf.getvalue()).decode('ascii')

def audit(rows):
    matches=[]
    for a,b in itertools.combinations(rows,2):
        if not a['geometry_group_id'] or a['geometry_group_id']!=b['geometry_group_id']:continue
        labels=['shared_geometry']
        if a['mesh_hash']==b['mesh_hash']:labels.append('exact_mesh_duplicate')
        scale=any(a['physical_'+x+'_m']!=b['physical_'+x+'_m'] for x in ('width','length','height'))
        material=a['material_id']!=b['material_id']
        if scale and not material:labels.append('scale_only_variant')
        if material and not scale:labels.append('material_only_variant')
        if not scale and not material and a['mesh_hash']==b['mesh_hash']:labels.append('identical_visual')
        if a['semantic_class']!=b['semantic_class']:labels.append('potential_semantic_conflict')
        if {a['ood_assignment'],b['ood_assignment']}=={'ID','asset_ood'}:labels.append('ood_overlap')
        matches.append(dict(pair=[a['asset_id'],b['asset_id']],flags=labels))
    return matches

def main():
    lib=read(CFG/'library.json');sources=read(CFG/'assets.json')
    metas={x['mesh']:x for x in sources['meshes']}
    visuals={x['id']:x for x in lib['visuals']}
    traffic={x['type']:visuals[x['visual']] for x in lib['entries']}
    uses=collections.defaultdict(list)
    for x in read(CFG/'object_catalog.json')['types']:uses[x['visual']].append(x['type'])
    for x in read(CFG/'clearances.json')['spans']:uses['library/'+x['asset']].append('bridge_deck')
    assets=ROOT/'Assets';prefabs=list(sorted(assets.rglob('*.prefab')))
    paths={'library/'+p.stem:p for p in sorted((assets/'Resources/Maritime').glob('*.bytes'))}
    paths['wamv']=next(assets.rglob('WAM-V-Unity.obj'))
    info={};sigs={};registry=[];stats={}
    images=preview_bundle()
    for key,p in paths.items():
        v,c=geometry(p);raw=digest(p.read_bytes())
        g,size,sigs[key]=describe(v)
        meta=metas.get(p.stem)
        if meta and raw!=meta['sha256']:raise ValueError('asset digest mismatch '+key)
        ref=guid(p)
        parents=[f for f in prefabs if ref in f.read_text()]
        used=sorted(set(uses[key]+[t for t,r in traffic.items() if r['mesh']==key]))
        file='previews/'+raw[:20]+'.png'
        if file not in images:
            images[file]=preview(v,c)
        info[key]=dict(mesh_id=key,mesh_hash=raw,geometry_group_id=g,mesh_guid=ref,
            triangles=len(v),raw_extent=size.tolist(),material_id=digest(c.astype('u1').tobytes()) if meta else None,
            palette=sorted(set('#%02x%02x%02x'%tuple(x) for x in c)) if meta else [],
            preview=file,asset_source=meta['source'] if meta else 'VRX',asset_license='CC0-1.0' if meta else 'Apache-2.0',
            prefab_guid=[guid(f) for f in parents],prefabs=[f.stem for f in parents],bindings=used)
    similar=[]
    for a,b in itertools.combinations(info,2):
        score=np.count_nonzero(sigs[a]&sigs[b])/np.count_nonzero(sigs[a]|sigs[b])
        if score>=.78:similar.append(dict(pair=[a,b],silhouette_iou=round(score,4)))
    for t,v in traffic.items():
        k=v['mesh'];floating=t.startswith('Drifting')
        o=info.get(k,{})
        registry.append(dict(asset_id=t,asset_name=v['appearance'],mesh_id=k,mesh_hash=o.get('mesh_hash'),
            prefab_guid=o.get('prefab_guid') or None,geometry_group_id=o.get('geometry_group_id'),
            material_id=o.get('material_id'),appearance_variant_id=v['id'],
            semantic_superclass='floating_object' if floating else 'vessel',semantic_class=v['appearance'],
            vessel_subcategory=None if floating else 'unknown',hull_type=None if floating else 'unknown',
            hull_color=None if floating else 'unknown',hull_structure=None if floating else 'unknown',
            dominant_color='unknown',secondary_color='unknown',visible_attributes=[],cabin='unknown',
            physical_length_m=v['length'],physical_width_m=v['width'],physical_height_m=v['height'],
            asset_source=o.get('asset_source','MaritimeView/debris'),asset_license=o.get('asset_license'),
            asset_version=o.get('mesh_hash'),semantic_review_status='unreviewed',reviewed_by=None,
            review_timestamp=None,review_notes='',eligible_for_training=False,eligible_for_evaluation=False,
            semantic_conflict=False,ood_assignment='asset_ood' if t=='Rescue' else 'ID'))
    # Also make every support mesh browsable. Catalog aliases are not additional traffic classes.
    for k,o in info.items():
        if any(x['mesh_id']==k for x in registry):continue
        classes=sorted(set(uses[k]))
        label=classes[0] if len(classes)==1 else 'unknown'
        group=('vessel' if k=='wamv' else 'navigation_aid' if 'buoy' in label else
               'natural_obstacle' if label in ('rock','reef','island') else
               'maritime_structure' if label!='unknown' else 'unknown')
        registry.append(dict(registry[-1],asset_id=k,asset_name=k,mesh_id=k,mesh_hash=o['mesh_hash'],
            prefab_guid=o['prefab_guid'] or None,geometry_group_id=o['geometry_group_id'],material_id=o['material_id'],
            semantic_superclass=group,semantic_class='unmanned_surface_vehicle' if k=='wamv' else label,
            hull_type=None,hull_color=None,hull_structure=None,cabin=None,vessel_subcategory=None,
            physical_width_m=None,physical_height_m=None,physical_length_m=None,appearance_variant_id=None,
            asset_source=o['asset_source'],asset_license=o['asset_license'],asset_version=o['mesh_hash'],ood_assignment=None))
    for item in registry:
        for field in ['mast','antenna','crane','fishing_equipment','container_stack','rescue_equipment']:
            item[field]='unknown' if item['semantic_superclass']=='vessel' else None
    pairs=audit(registry)
    reused={k:o['bindings'] for k,o in info.items() if len(o['bindings'])>1}
    shared={k:v['prefabs'] for k,v in info.items() if len(v['prefabs'])>1}
    write(REG,registry)
    (OUT/'previews.js').write_text(PREVIEW_PREFIX + json.dumps(images, sort_keys=True, indent=1) + '\n', encoding='utf8')
    write(OUT/'asset_inventory.json',info)
    write(OUT/'asset_duplicate_report.json',dict(matches=pairs,shared_prefabs=shared,catalog_aliases=reused,
        independent_asset=[a['asset_id'] for a in registry if a['mesh_hash'] and not any(a['asset_id'] in x['pair'] for x in pairs)]))
    write(OUT/'asset_semantic_conflicts.json',dict(manual_only=True,similar=similar,aliases=reused,
        potential_semantic_conflict=[x for x in pairs if 'potential_semantic_conflict' in x['flags']],
        role_vs_appearance={a['asset_id']:a['asset_name'] for a in registry if a['asset_id'] in
            ['Rescue','WaterTaxi','BulkCargo','PatrolBoat','WorkBoat','HarborService','CrewTransfer']},
        proxy_review=[x['asset_id'] for x in registry if 'proxy' in x['asset_name']],
        fixed_palette_risk=[a['asset_id'] for a in registry if a['material_id']]))
    stats=dict(scenarios=len(list(CFG.glob('S??.json'))),traffic_types=len(traffic),
        vessel_types=sum(x['semantic_superclass']=='vessel' for x in registry[:len(traffic)]),
        traffic_visual_classes=len(set(v['appearance'] for v in traffic.values())),
        traffic_geometry=len({x['geometry_group_id'] for x in registry[:len(traffic)] if x['mesh_hash']}),
        procedural_proxies=sum(not x['mesh_hash'] for x in registry),library_files=len(metas),
        unique_library_geometry=len(set(o['geometry_group_id'] for k,o in info.items() if k!='wamv')),
        unique_with_wamv=len(set(o['geometry_group_id'] for o in info.values())),
        prefabs=len(prefabs),prefab_guids=len(set(map(guid,prefabs))),review_rows=len(registry),variants=len(visuals),
        similar_pairs=len(similar),approved=0)
    write(OUT/'asset_statistics.json',stats);print(stats)
if __name__=='__main__':main()
