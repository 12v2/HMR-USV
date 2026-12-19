"""Derive synchronized evaluation tables and aggregate lifecycle events from archived observations."""
from collections import defaultdict
from pathlib import Path
import csv,json
from stage2_qa import rows
from hmr_storage import paths

def derive(m):
    gt=m/'GroundTruth'
    result=paths().qa_folder(m)
    result.mkdir(parents=True,exist_ok=True)
    stream=rows(gt/'visibility.csv')
    from benchmark_archive import pose_stream
    poses, _ = pose_stream(m)
    trajectories={(r['target_id'],r['timestamp_utc']):r for r in poses}
    with (result/'trajectory_visibility.csv').open('w',newline='') as f:
        w=csv.writer(f);w.writerow(['target_id','timestamp_utc','observer_usv_id','frame_id','target_visible','occlusion_state','matched_trajectory_frame','matched_sensor_id'])
        for r in stream:
            tr=trajectories.get((r['target_id'],r['timestamp_utc']))
            state='outside_or_subpixel' if int(r['reference_pixels'])==0 else ('fully_occluded' if not int(r['visible_pixels']) else 'partial' if float(r['occlusion_ratio'])>0 else 'clear')
            w.writerow([r['target_id'],r['timestamp_utc'],r['observer_usv_id'],r['frame_id'],r['target_visible'],state,tr['frame_id'] if tr else '',tr['sensor_id'] if tr else ''])
    p=gt/'lifecycle.csv'
    events=rows(p) if p.exists() else []
    registry={}
    for e in events:
        key=e['target_id']
        life=registry.setdefault(key,dict(first_visible_time=None,first_report_time=None,lost=[],re_acquisitions=[]))
        t=e['timestamp_utc']
        if e['event']=='visible' and life['first_visible_time'] is None:life['first_visible_time']=t
        elif e['event']=='reported' and life['first_report_time'] is None:life['first_report_time']=t
        elif e['event']=='lost':life['lost'].append(e)
        elif e['event']=='reacquired':life['re_acquisitions'].append(e)
    for r in stream:
        if r["target_visible"]!="1":continue
        life=registry.setdefault(r['target_id'],dict(first_visible_time=None,first_report_time=None,lost=[],re_acquisitions=[]))
        if life["first_visible_time"] is None or r['timestamp_utc']<life["first_visible_time"]:life["first_visible_time"]=r['timestamp_utc']
    (result/'lifecycle_summary.json').write_text(json.dumps(registry,indent=2))
