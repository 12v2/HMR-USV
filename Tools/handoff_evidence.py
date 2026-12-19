"""Build a review plate from archived RGB frames and their measured boxes."""
import csv,sys
from pathlib import Path
from PIL import Image,ImageDraw
from hmr_storage import paths
p=paths().resolve(sys.argv[1],'raw')
out=paths().resolve(sys.argv[2],'experiments',True)
if out.exists():raise FileExistsError(out)
out.parent.mkdir(parents=True,exist_ok=True)
events=list(csv.DictReader((p/'GroundTruth/lifecycle.csv').open()))
annotations=list(csv.DictReader((p/'GroundTruth/visibility.csv').open()))
canvas=Image.new('RGB',(1050,235),'#162732')
stages=[next(r for r in events if r['event']==name and r['observer_usv_id']==boat) for name,boat in [('reported','USV_01'),('lost','USV_01'),('reacquired','USV_02')]]
for i,r in enumerate(stages):
    boat=r['observer_usv_id'];frame=int(r['frame_id'])
    a=next(a for a in annotations if a['observer_usv_id']==boat and a['frame_id']==r['frame_id'] and a['target_id']==r['target_id'])
    with Image.open(p/boat/'RGB'/f'frame_{frame:06d}.png') as raw:
        rgb=raw.convert('RGB')
        if a['bbox']:ImageDraw.Draw(rgb).rectangle(list(map(int,a['bbox'].split())),outline='#ffb000',width=3)
        rgb.thumbnail((350,197));canvas.paste(rgb,(i*350,0))
    ImageDraw.Draw(canvas).text((i*350+8,203),f"{boat}   {r['event']}   frame {frame}",fill='white')
canvas.save(out)
