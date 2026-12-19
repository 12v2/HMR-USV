"""Aggregate P2d QA outputs without mutating raw data."""
import argparse
import json
from pathlib import Path
import numpy as np


def summarize(records):
    boats=[b for q in records for b in q["boats"]]
    done=[b for b in boats if b["arrived"]]
    exposed=[b for b in boats if b["challenged"]]
    success=sum(b["arrived"] and b["challenged"] and q["status"]=="Completed" and not q["collisions"]
                for q in records for b in q["boats"])
    plans=[event for q in records for event in q["replans"]]
    times=[event[4] for event in plans if event[2]!="RestoreOriginal"]
    n=sum(q["cpa"][0] for q in records)
    preds=[v for q in records for v in q["errors"].values()]
    mean=lambda xs:float(np.mean(xs)) if xs else None
    return dict(missions=len(records),completed_missions=sum(q["status"]=="Completed" for q in records),
        collisions=sum(q["collisions"] for q in records),near_events=sum(q["near"] for q in records),
        minimum_hull_gap_m=min(q["min_gap"] for q in records),
        minimum_margin_m=min(q["safety_margin"] for q in records),
        cpa_count=n,cpa_mae_m=sum(q["cpa"][1] for q in records)/n if n else None,
        tcpa_mae_s=sum(q["cpa"][2] for q in records)/n if n else None,
        prediction_mae_m=sum(v[1] for v in preds)/sum(v[0] for v in preds) if preds else None,
        challenged=len(exposed),avoidance_successes=success,
        avoidance_success_rate=success/len(exposed) if exposed else None,
        arrivals=len(done),navigation_completion_rate=len(done)/len(boats),
        emergency_stops=sum(b["emergency_stops"] for b in boats),emergency_brake_events=sum(b["emergency"] for b in boats),
        replans=len(times),replan_accepted=sum(a[2]!="RestoreOriginal" and a[3]=="Accepted" for a in plans),
        restore_accepted=sum(a[2]=="RestoreOriginal" and a[3]=="Accepted" for a in plans),
        replan_latency_ms=mean(times),mean_navigation_s=mean([b["arrival_s"] for b in done]),
        mean_path_change_m=mean([b["length_increase_m"] for b in done]),
        max_heading_rate_deg_s=max(b["peak_yaw_deg_s"] for b in boats))


from hmr_storage import paths, arg
if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("files",type=arg("experiments",False),nargs="+")
    records=[json.loads(f.read_text(encoding="utf-8-sig")) for f in p.parse_args().files]
    if len({q["mission_id"] for q in records})!=len(records):
        raise ValueError("Duplicate mission")
    print(json.dumps(summarize(records),indent=2,allow_nan=False))
