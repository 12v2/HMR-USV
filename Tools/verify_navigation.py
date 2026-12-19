"""Read-only audit of a completed MainOcean P2b mission, including the P2a sensor checks."""
import argparse
import json
from pathlib import Path
import numpy as np
from PIL import Image
from verify_motion import audit, read, lines, rows, vector, check


def clearance(points, grid):
    # Each 20 ms swept segment lies inside the rectangle of its endpoints.
    # Distance to that rectangle minus the hull radius is a conservative lower bound.
    lo=np.minimum(points[1:],points[:-1])
    hi=np.maximum(points[1:],points[:-1])
    radius=grid["hull_radius_m"]
    by_type={"boundary":grid["area_m"]*.5-float(np.abs(points).max())-radius}
    gaps=np.full(len(lo),np.inf)
    for o in grid["objects"]:
        if o["navigation"]!="blocked":
            continue
        center=vector(o["position"],fields="xz")
        extent=vector(o["size"],fields="xz")/2
        delta=np.maximum(0,np.maximum(center-extent-hi,lo-center-extent))
        gap=np.linalg.norm(delta,axis=1)-radius
        check(np.all(delta.max(axis=1)>radius+grid["clearance_m"]),o["object_id"]+" margin")
        kind=o["object_type"]
        by_type[kind]=min(by_type.get(kind,np.inf),float(gap.min()))
        gaps=np.minimum(gaps,gap)
    check(by_type["boundary"]>=grid["clearance_m"],"boundary margin")
    return by_type,gaps


def inspect(root,boat,profile,grid):
    folder=root/boat/"GroundTruth"
    plan=read(folder/"planned_path.json")
    actual=lines(folder/"actual_path.jsonl")
    truth=lines(folder/"motion.jsonl")
    events=lines(folder/"waypoint_arrivals.jsonl")
    samples=plan["samples"]
    keys=("mission_id","scenario_id","usv_id","role_id","frame_id","simulation_tick","timestamp_utc")

    def match(r,tick,sensor):
        check(0<=tick<len(truth) and r["sensor_id"]==sensor and
              all(r[k]==truth[tick][k] for k in keys),"navigation join")
    match(plan,0,"planned_path")
    check(len(actual)==len(truth) and len(events)==len(profile["waypoints"]),"record count")
    for i,r in enumerate(actual):
        match(r,i,"actual_path")
        state=truth[i]["state"]
        check((r["x"],r["z"],r["yaw_rad"],r["ground_speed_m_s"],r["waypoints_reached"])==
              (state["x"],state["z"],state["yaw"],state["ground_speed"],state["waypoint"]),"motion join")
        status="Completed" if state["arrived"] else "Stopping" if state["waypoint"]==len(events) else "Following"
        check(r["navigation_status"]==status,"wrong navigation status")
    target=np.array([vector(q,fields="xz") for q in profile["waypoints"]])
    knots=[r for r in samples if r["waypoint"]]
    check([q["waypoint"] for q in knots]==list(range(1,len(target)+1)) and
          np.allclose([vector(q,fields="xz") for q in knots],target,rtol=0,atol=1e-6),"reference knots")
    pos=np.array([vector(r,fields="xz") for r in actual])
    ref=np.array([vector(r,fields="xz") for r in samples])
    station=np.array([r["s"] for r in samples])
    check(station[0]==0 and np.all(np.diff(station)>0) and
          np.allclose(np.diff(station),np.linalg.norm(np.diff(ref,axis=0),axis=1),atol=1e-8),"arc length")
    check(max(abs(q["curvature"]) for q in samples)*profile["minRadius"]<=1.00001,"path curvature")
    clearance(ref,grid)
    remaining,gaps=clearance(pos,grid)
    s=np.array([r["station_m"] for r in actual])
    check(np.all((s>=0)&(s<=station[-1]+1e-7)),"station out of range")
    on_path=np.column_stack([np.interp(s,station,a) for a in ref.T])
    tangent=np.interp(s,station,np.unwrap([r["yaw"] for r in samples]))
    yaw=np.array([r["yaw_rad"] for r in actual])
    heading=np.angle(np.exp(1j*(tangent-yaw)))
    cross=np.sum((pos-on_path)*np.column_stack([np.cos(tangent),-np.sin(tangent)]),axis=1)
    check(np.allclose(cross,[r["cross_track_error_m"] for r in actual],atol=1e-7) and
          np.allclose(heading,[r["heading_error_rad"] for r in actual],atol=1e-7),"path error mismatch")
    check(np.allclose(np.interp(s,station,[r["speed"] for r in samples]),
                      [r["reference_speed_m_s"] for r in actual],atol=1e-7),"speed reference")
    counts=np.array([r["waypoints_reached"] for r in actual])
    check(np.all(np.diff(counts)>=0) and counts[-1]==len(events),"arrival order")
    for n,(r,end) in enumerate(zip(events,target,strict=True),1):
        tick=int(np.argmax(counts>=n))
        match(r,tick,"waypoint_arrival")
        distance=np.linalg.norm(pos[tick]-end)
        check(r["waypoint"]==n and r["arrival_time_s"]==tick/50 and
              abs(r["distance_m"]-distance)<1e-6 and distance<=profile["waypointTolerance"],"arrival error")
    done=np.array([r["navigation_status"]=="Completed" for r in actual])
    check(done[-1] and np.all(done[np.argmax(done):]) and np.all(
          np.linalg.norm(pos[done]-target[-1],axis=1)<=profile["waypointTolerance"]) and
          max(r["ground_speed_m_s"] for r in actual if r["navigation_status"]=="Completed")<.03,"terminal stop")
    turn=np.abs([r["state"]["yaw_rate"] for r in truth[1:]])>np.deg2rad(1)
    return dict(waypoints=len(events),arrivals_s=[r["arrival_time_s"] for r in events],
                stop_s=int(np.argmax(done))/50,end_error_m=float(np.linalg.norm(pos[-1]-target[-1])),
                cte_rmse_m=float(np.sqrt(np.mean(cross**2))),cte_peak_m=float(np.max(abs(cross))),
                heading_peak_deg=float(np.rad2deg(abs(heading)).max()),clearance_m=remaining,
                turning_clearance_m=float(gaps[turn].min()) if np.any(turn) and np.isfinite(gaps[turn].min()) else None)


def verify(root):
    stats=audit(root)
    grid=read(root/"waterway.json")
    profiles=read(root/"motion_profiles.json")
    check(profiles["version"]==2 and profiles["scenario"]==grid["scenario_id"],"P2b scenario")
    for boat,p in zip(stats["boats"],profiles["boats"],strict=True):
        check(p["id"]==boat["boat"],"boat identity")
        boat["navigation"]=inspect(root,p["id"],p,grid)
    overview=root/"Overview"/"RGB"
    frames=rows(overview/"frames.csv")
    check(len(frames)==read(root/"mission_report.json")["overviewFrames"],"overview count")
    for r in frames:
        with Image.open(overview/r["file"]) as image:
            image.load()
    stats["overview_frames"]=len(frames)
    return stats


from hmr_storage import paths, arg
if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mission",type=arg("raw",False))
    print(json.dumps(verify(parser.parse_args().mission),indent=2,allow_nan=False))
