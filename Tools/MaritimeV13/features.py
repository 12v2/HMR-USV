"""Decode each onboard image once. Compact, deterministic image features. No source edits."""
from common import *
import argparse
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from PIL import Image

def analyze(path,size,boxes,rules):
    with Image.open(path) as image:
        check(image.format=='PNG' and image.size==size,path)
        image.load()
        thumb=np.asarray(image.convert('RGB').resize((64,36),Image.Resampling.BOX),np.uint8)
        band=np.asarray(image.convert('RGB').resize((192,108),Image.Resampling.BOX),np.int32)
    # Exclude labeled targets and the sky. A bright, locally contrasted patch is a review candidate only.
    y=(299*band[:,:,0]+587*band[:,:,1]+114*band[:,:,2])//1000
    valid=np.zeros_like(y,dtype=bool)
    valid[int(108*rules['glint_y_start']):int(108*rules['glint_y_end']),:]=True
    for x0,y0,x1,y1 in boxes:
        valid[max(0,int(y0*108/size[1])-1):int(y1*108/size[1])+2,
              max(0,int(x0*192/size[0])-1):int(x1*192/size[0])+2]=False
    med=int(np.median(y[valid])) if valid.any() else 255
    bright=(y>=rules['glint_brightness']) & (y>=med+rules['glint_contrast']) & valid
    pct=float(bright.sum())/max(1,int(valid.sum()))
    return thumb,dict(glint_score=round(pct,7),glint_px=int(bright.sum()),valid_band_px=int(valid.sum()),
                      mean=round(float(thumb.mean()),4),std=round(float(thumb.std()),4),
                      rgb_sha256=sha(path))

def compute(raw,entry,out,rules):
    source=raw/entry['source']
    mid=entry['mission_id']
    fovs=defaultdict(list)
    for label in records(source/'TargetAnnotations/instances.jsonl'):
        if label['target_visible']:fovs[label['usv_id'],label['frame_id']].append(label['bbox_xyxy'])
    with create(out/(mid+'.jsonl')) as stream, ThreadPoolExecutor(max_workers=4) as pool:
        n=0
        for boat in BOATS:
            folder=source/boat/'RGB'
            def run(x):
                num=int(x['frame_id'])
                check(x['mission_id']==mid and x['usv_id']==boat and x['file']==f'frame_{num:06d}.png','image path')
                pic,m=analyze(folder/x['file'],(int(x['width_px']),int(x['height_px'])),fovs[boat,num],rules)
                return dict(m,frame_id=num,usv_id=boat,simulation_tick=int(x['simulation_tick']),thumb=pic.tobytes().hex())
            for record in pool.map(run,rows(folder/'frames.csv')):
                stream.write(pack(record)+'\n')
                n+=1
        check(n==entry['onboard'],mid)
        print(entry['scenario_id'],n,flush=True)
def main(raw,audit,out,rules):
    protect(raw,out)
    for entry in read(audit/'sources.json')['missions']:
        if entry['included'] and entry['group'] in rules['groups']:compute(raw,entry,out,rules)
    save(out/'basis.json',dict(snapshot=sha(audit/'sources.sha256'),rules=ident(rules),code=sha(Path(__file__))))
if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('raw',type=arg('raw'));p.add_argument('audit',type=arg('experiments'));p.add_argument('out',type=arg('experiments',True))
    p.add_argument('--rules',type=Path,default=HOME/'rules.json')
    a=p.parse_args();main(a.raw,a.audit,a.out,read(a.rules))

