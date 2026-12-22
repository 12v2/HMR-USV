"""Rebuild the six pinned E1 packs offline, from the original GLBs and local decoders."""
from pathlib import Path
from collections import defaultdict
from scipy.spatial.transform import Rotation
import argparse, gzip, hashlib, json, struct, subprocess, shutil
import numpy as np

TOOLS = Path(__file__).resolve().parent
PROJECT = TOOLS.parents[1]
BINDINGS = {
    'container-ship':('ContainerShip','container_vessel',1),
    'tugboat':('Tug','harbour_tug',1),
    'fishing-trawler':('Trawler','stern_trawler',1),
    'rigid-inflatable-boat':('CrewTransfer','motor_launch',1),
    'harbour-crane':('gantry','',2),
    'lighthouse':('lighthouse','',2),
}


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def pack(f,dest,*,binding=None,series="E1",skip_nodes=()):
    data=f.read_bytes()
    n=struct.unpack_from('<I',data,12)[0]
    doc=json.loads(data[20:20+n])
    binary=data[28+n:]
    if 'CC0 1.0' not in doc['asset']['copyright']:
        raise ValueError('license')
    def acc(index):
        a=doc['accessors'][index]
        i=a['bufferView']
        v=doc['bufferViews'][i]
        p=v.get('byteOffset',0)
        buf=Path(str(f)+'.part'+str(i)).read_bytes() if 'EXT_meshopt_compression' in v.get('extensions',{}) else binary[p:p+v['byteLength']]
        dt=np.dtype({5120:'i1',5121:'u1',5122:'<i2',5123:'<u2',5125:'<u4',5126:'<f4'}[a['componentType']])
        width={'SCALAR':1,'VEC2':2,'VEC3':3,'VEC4':4}[a['type']]
        x=np.ndarray((a['count'],width),dt,buffer=buf,offset=a.get('byteOffset',0),
                     strides=(v.get('byteStride',dt.itemsize*width),dt.itemsize))
        if a.get('normalized'):
            x=np.maximum(-1,x.astype(float)/np.iinfo(dt).max)
        return x
    groups=defaultdict(list)
    vertices=[]
    offset=0
    def visit(i,parent):
        nonlocal offset
        node=doc['nodes'][i]
        if node.get('name') in skip_nodes:
            return
        if 'matrix' in node or 'skin' in node:
            raise ValueError('unsupported non-TRS node')
        t=np.eye(4)
        t[:3,:3]=Rotation.from_quat(node.get('rotation',[0,0,0,1])).as_matrix()@np.diag(node.get('scale',[1]*3))
        t[:3,3]=node.get('translation',[0]*3)
        t=parent@t
        if 'mesh' in node:
            for p in doc['meshes'][node['mesh']]['primitives']:
                if p.get('mode',4)!=4: raise ValueError('triangle list required')
                attrib=p['attributes']
                xyz=acc(attrib['POSITION'])@t[:3,:3].T+t[:3,3]
                normal=acc(attrib['NORMAL'])@np.linalg.inv(t[:3,:3])
                normal/=np.maximum(1e-12,np.linalg.norm(normal,axis=1,keepdims=True))
                uv=acc(attrib['TEXCOORD_0']) if 'TEXCOORD_0' in attrib else np.zeros((len(xyz),2))
                color=acc(attrib['COLOR_0'])[:,:3] if 'COLOR_0' in attrib else np.ones_like(xyz)
                idx=acc(p['indices']).reshape(-1,3).astype(np.int32)
                if idx.min()<0 or idx.max()>=len(xyz):raise ValueError('invalid index')
                if np.linalg.det(t[:3,:3])<0:idx=idx[:,::-1]
                vertices.append(np.column_stack([xyz,normal,uv,color]))
                groups[p['material']].append(idx+offset)
                offset+=len(xyz)
        for k in node.get('children',[]):visit(k,t)
    # Local +Z bow; mirror X to convert glTF to Unity. Preserve water datum y=0.
    for i in doc['scenes'][doc.get('scene',0)]['nodes']:visit(i,np.diag([-1.,1.,1.,1.]))
    v=np.vstack(vertices).astype('<f4')
    if not np.isfinite(v).all(): raise ValueError('non-finite attributes')
    count=sum(len(i) for g in groups.values() for i in g)
    textures=doc['textures']
    color_tex={m['pbrMetallicRoughness']['baseColorTexture']['index'] for m in doc['materials']
               if 'baseColorTexture' in m['pbrMetallicRoughness']}
    widths=[]
    with dest.open('wb') as fp,gzip.GzipFile(fileobj=fp,mode='wb',filename='',mtime=0,compresslevel=4) as g:
        def write(fmt,*args):
            g.write(struct.pack('<'+fmt,*args))
        write('4sIII',b'E101',len(v),len(groups),len(textures))
        g.write(v.tobytes())
        for i in range(len(textures)):
            tex=Path(str(f)+'.bc7-'+str(i)).read_bytes()
            w,h,mips=struct.unpack_from('<III',tex)
            widths.append(w)
            total=sum(((max(w>>m,1)+3)//4)*((max(h>>m,1)+3)//4)*16 for m in range(mips))
            if total!=len(tex)-12:raise ValueError('BC7 level sizes')
            write('II',int(i in color_tex),total)
            g.write(tex)
        for i,tri in sorted(groups.items()):
            mat=doc['materials'][i]
            p=mat['pbrMetallicRoughness']
            if mat.get('alphaMode','OPAQUE')!='OPAQUE':raise ValueError('requires matching cutout mask')
            def tex(t):
                if 'extensions' in t: raise ValueError('unhandled UV transform')
                return t.get('index',-1)
            idx=np.vstack(tri).astype('<i4')
            write('iii9fi',tex(p.get('baseColorTexture',{})),tex(mat.get('normalTexture',{})),
                tex(p.get('metallicRoughnessTexture',{})),*p.get('baseColorFactor',[1]*4)[:3],
                p.get('metallicFactor',1),p.get('roughnessFactor',1),mat.get('normalTexture',{}).get('scale',1),
                *mat.get('emissiveFactor',[0,0,0]),idx.size)
            g.write(idx.tobytes())
    kind,appearance,version=binding or BINDINGS[f.stem]
    url='https://tevy.dev/models/'+f.stem
    result=dict(type=kind,appearance=appearance,mesh='library/'+series+'/'+f.stem,
                source=url+'/v'+str(version)+'/lod0.glb',page=url,author='tevy',license='CC0-1.0',
                bytes=f.stat().st_size,source_sha256=sha(f),sha256=sha(dest),pack_bytes=dest.stat().st_size,
                triangles=count,vertices=len(v),materials=len(groups),textures=len(textures),max_width=max(widths),
                min_xyz=v[:,:3].min(0).tolist(),max_xyz=v[:,:3].max(0).tolist())
    print(kind,count,np.round(np.ptp(v[:,:3],axis=0),2),v[:,1].min(),dest.stat().st_size)
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('sources',type=Path)
    p.add_argument('decoder_dir',type=Path)
    p.add_argument('output',type=Path)
    args=p.parse_args()
    files=[args.sources/(stem+'.glb') for stem in BINDINGS]
    pinned=json.loads((TOOLS/'sources.json').read_bytes())
    for f in files:
        if sha(f)!=pinned[f.name]:raise ValueError('unverified '+f.name)
    subprocess.run([shutil.which('node'),TOOLS/'decode.cjs',args.decoder_dir,*files],check=True)
    out=args.output/'Assets/Resources/Maritime/E1'
    out.mkdir(parents=True,exist_ok=True)
    entries=[pack(f,out/(f.stem+'.bytes')) for f in files]
    cfg=args.output/'Configs/role14_e1.json'
    cfg.parent.mkdir(parents=True,exist_ok=True)
    cfg.write_text(json.dumps(dict(version='E1.1',scenario='S02',assets=entries,
                    replaceType='BulkCargo',withType='Trawler'),indent=2)+'\n',encoding='utf8')
