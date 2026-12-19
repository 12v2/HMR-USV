"""Read-only P2c audit. Use on completed MainOcean missions."""
import argparse
import json
from pathlib import Path
import numpy as np
from verify_navigation import verify as verify_navigation, read, lines, check, vector


def points(seq):
    return np.array([vector(v,fields="xz") for v in seq])


def clearances(path, boxes, half, hull, name):
    """Independent continuous segment vs expanded box check, including parallel axes."""
    radius=hull["radius"]
    r=hull["sweptRadius"]
    check(np.max(abs(path))+r<=half+1e-5, name+" boundary")
    a=path[:-1]
    d=np.diff(path,axis=0)
    gap=np.inf
    for lo,hi in boxes:
        dist=np.maximum(0,np.maximum(lo-np.maximum(a,a+d),np.minimum(a,a+d)-hi))
        gap=min(gap,np.linalg.norm(dist,axis=1).min()-radius)
        left=np.zeros(len(d))
        right=np.ones(len(d))
        for j in range(2):
            moving=abs(d[:,j])>1e-9
            left[~moving & ((a[:,j]<lo[j]-r)|(a[:,j]>hi[j]+r))]=np.inf
            t0=(lo[j]-r-a[moving,j])/d[moving,j]
            t1=(hi[j]+r-a[moving,j])/d[moving,j]
            left[moving]=np.maximum(left[moving],np.minimum(t0,t1))
            right[moving]=np.minimum(right[moving],np.maximum(t0,t1))
        check(not np.any(left<=right),name+" intersection")
    return float(gap)


def verify(root):
    result=verify_navigation(root)
    world=read(root/"waterway.json")
    plan,stats,validation=[read(root/(key+".json")) for key in
                          ["planned_global_path","planner_statistics","path_validation"]]
    for r in (plan,stats,validation):
        check(r["mission_id"]==root.name and r["simulation_tick"]==0 and
              r["scenario_id"]==world["scenario_id"] and r["layout_seed"]==world["seed"],"planner join")
    settings=plan["settings"]
    check(validation["status"]=="Feasible" and settings["scenario"]==world["scenario_id"],"mission rejected")
    result.update(seed=world["seed"],scenario=world["scenario_id"],validation_ms=validation["validation_ms"])
    static,all_boxes=[],[]
    for o in world["objects"]:
        if o["navigation"]!="blocked":
            continue
        center=vector(o["position"],fields="xz")
        e=vector(o["size"],fields="xz")*.5
        box=(center-e,center+e)
        all_boxes.append(box)
        if o["kind"]=="obstacle" and o["motion_state"] in ("stationary","region"):
            static.append(box)
    half=world["area_m"]*.5
    tracks=[]
    for b,p,s,v,opt in zip(result["boats"],plan["boats"],stats["boats"],validation["boats"],settings["boats"],strict=True):
        check(b["boat"]==s["usv_id"]==p["usv_id"]==v["usv_id"]==opt["id"],"boat ID")
        check(s["status"]==v["status"]=="Feasible" and v["full_route_checked"] and
              s["nodes_expanded"]>0 and 0<=s["planning_ms"]<=settings["timeoutMs"]+1,"status / budget")
        h=s["hull"]
        expected=max(world["hull_radius_m"],np.hypot(opt["length"],opt["beam"])/2)
        check(abs(h["radius"]-expected)<1e-5 and abs(h["sweptRadius"]-expected-
              max(opt["safety"],world["clearance_m"])-opt["turnReserve"])<1e-5,"inflation")
        folder=root/b["boat"]/"GroundTruth"
        actual=points(lines(folder/"actual_path.jsonl"))
        ref=read(folder/"planned_path.json")["samples"]
        check(p["smooth"]==ref,"P2b reference mismatch")
        raw=points(p["raw"])
        smooth=points(ref)
        straight=points([p["start"],p["goal"]])
        check(np.allclose(straight[0],actual[0]) and np.allclose(straight[1],points([opt["goal"]])[0]),"endpoints")
        for line,k in [(raw,"raw_length_m"),(smooth,"smoothed_length_m")]:
            check(np.allclose(line[[0,-1]],straight) and
                  abs(np.linalg.norm(np.diff(line,axis=0),axis=1).sum()-s[k])<.001,"path length")
        blocked=False
        try:
            clearances(straight,static,half,h,"direct")
        except ValueError as exc:
            if str(exc)!="direct intersection":
                raise
            blocked=True
        check(s["direct_blocked"]==blocked,"straight baseline")
        clearances(raw,static,half,h,"raw")
        predicted=clearances(smooth,static,half,h,"smooth")
        check(abs(predicted-s["min_clearance_m"])<.001,"planned minimum gap")
        clearances(smooth,all_boxes,half,h,"simulator plan")
        gap=clearances(actual,all_boxes,half,h,"execution")
        for other,r in tracks:
            diff=actual-other
            delta=np.diff(diff,axis=0)
            t=np.clip(-np.sum(diff[:-1]*delta,axis=1)/np.maximum(np.sum(delta**2,axis=1),1e-20),0,1)
            check(np.linalg.norm(diff[:-1]+t[:,None]*delta,axis=1).min()>r+h["sweptRadius"],"peer")
        tracks.append((actual,h["sweptRadius"]))
        k=np.array([r["curvature"] for r in ref])
        check(abs(abs(k).max()-s["max_curvature"])<1e-8 and
              abs(np.diff(k)).max()<=settings["maxCurvatureStep"] and
              abs(k).max()*s["min_radius_m"]<=1.00001,"curvature")
        check(v["stop_tick"]/50==s["eta_s"]==b["navigation"]["stop_s"] and
              validation["rollout_steps"]==b["ticks"]-1,"predicted vs actual stop")
        b.update(actual_clearance_m=gap,planner=s)
    return result


from hmr_storage import paths, arg
if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mission",type=arg("raw",False))
    print(json.dumps(verify(parser.parse_args().mission),indent=2,allow_nan=False))
