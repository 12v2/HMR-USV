"""P2d offline evaluation. Future truth is accessed only after a mission closes."""
import json
import argparse
import math
import numpy as np
from pathlib import Path
from collections import Counter,defaultdict
from PIL import Image
from verify_motion import read, rows, lines, inspect_boat, instant, check, vector
from verify_planning import clearances


def xy(v):
    return [v["x"],v["y"]]


def swept(a,b):
    diff=a-b
    dv=np.diff(diff,axis=0)
    t=np.clip(-np.sum(diff[:-1]*dv,axis=1)/np.maximum(np.sum(dv*dv,axis=1),1e-20),0,1)
    return np.linalg.norm(diff[:-1]+t[:,None]*dv,axis=1)


def events(condition):
    return int(np.sum(condition & ~np.r_[False,condition[:-1]]))


def stop_count(folder, k):
    """Distinct emergency command episodes in which speed reaches 0.03 m/s or less."""
    speed=np.array([r["state"]["ground_speed"] for r in lines(folder/k/"GroundTruth/motion.jsonl")])
    pending=False
    counted=False
    total=0
    for r in lines(folder/"AvoidanceDecisions/records.jsonl"):
        if r["usv_id"]!=k:continue
        active=r["data"]["avoidance_action"]=="EmergencyBrake"
        if active and not pending:counted=False
        pending=active
        t=r["simulation_tick"]
        if active and not counted and speed[t]<=.03:
            counted=True
            total+=1
    return total


def evaluate(root,reference=None):
    mission=read(root/"mission_report.json")
    session=read(root/"dynamic_report.json")
    cfg=read(root/"mission_config.json")
    motion=read(root/"motion_profiles.json")["boats"]
    grid=read(root/"waterway.json")
    plan=read(root/"planner_statistics.json")["boats"]
    rules=read(root/"dynamic_config.json")["rules"]
    dt=50//rules["decisionHz"]
    n=round(mission["elapsedSeconds"]*50)
    epoch=instant(mission["epochUtc"])
    scenario=grid["scenario_id"]
    check(n>1 and mission["scene"]=="MainOcean" and mission["unityVersion"]=="6000.3.23f1" and
          session["status"]==mission["status"] and session["layout_seed"]==grid["seed"],"mission")
    def stream(name):
        for row in lines(root/name/"records.jsonl"):
            tick=row["simulation_tick"]
            check(row["mission_id"]==root.name==session["mission_id"] and
                  row["scenario_id"]==scenario and row["case_id"]==session["case_id"] and
                  row["sensor_id"]==name and row["frame_id"]==tick+1 and 0<=tick<n and
                  instant(row["timestamp_utc"])==epoch+tick*200000,name+" provenance")
            yield row["usv_id"],tick,row["data"]
    def ordered(name):
        result=list(stream(name))
        check(len(result)==n and all(t==i and j=="SCENE" for i,(j,t,_) in enumerate(result)),name+" clock")
        return [r[2] for r in result]
    truth=ordered("DynamicObstacleGroundTruth")
    frames=ordered("DynamicPerformance")
    render=[r["wall_ms"] for _,_,r in stream("RenderedFrames")]
    pos={};radii={};classes={};halts=[]
    summary=dict(session,mission=root.name,ticks=n,difficulty=grid["difficulty"],error=mission["error"].split("\n")[0],
                 frame_ms=float(np.mean(render)) if render else None,render_frames=len(render),
                 fixed_mean_ms=float(np.mean([r["step_ms"] for r in frames])),
                 compute_mean_ms=float(np.mean([r["calculation_ms"] for r in frames])),
                 fixed_p95_ms=float(np.percentile([r["step_ms"] for r in frames],95)),boats=[],traffic=[])
    for j,o in enumerate(truth[0]):
        k=o["object_id"]
        check(all(q[j]["object_id"]==k and q[j]["physical_instance_id"]==o["physical_instance_id"] and
                  q[j]["state"]["simulation_tick"]==i for i,q in enumerate(truth)),"traffic identity")
        pos[k]=np.array([xy(q[j]["state"]["position"]) for q in truth])
        radii[k]=math.hypot(o["physical_length"],o["physical_width"])/2
        classes[k]=o["obstacle_type"]
        if truth[-1][j]["simulator_halt"]:halts.append(k)
        summary["traffic"].append(dict(id=k,kind=classes[k],mode=o["motion_mode"],initial=pos[k][0].tolist(),
                                       initial_velocity=xy(o["state"]["velocity"])))
    check(len(pos)==session["traffic_count"],"actor count")
    summary["actor_halts"]=halts
    dynamic=list(pos)
    cameras={(r["usv_id"],r["frame_id"]):r for r in rows(root/"GroundTruth/cameras.csv")}
    for f in (root/"Overview/RGB").glob("*.png"):
        with Image.open(f) as image:image.load()
    # inspect_boat expects a duration that rounds up to exactly the committed tick count.
    # A vetoed prefix is audited without marking the mission successful or rewriting source data.
    for c,p,h in zip(cfg["usvs"],motion,plan,strict=True):
        k=c["id"]
        b,path=inspect_boat(root,c,p,dict(cfg,durationSeconds=(n-.1)/50),mission,cameras,grid)
        check(b["gps"]==math.ceil(n*c["gps"]["hz"]/50) and b["imu"]==math.ceil(n*c["imu"]["hz"]/50)
              and b["rgb"]==math.ceil(n*c["camera"]["hz"]/50),"sensor counts")
        pos[k]=path;radii[k]=h["hull"]["radius"];classes[k]="PeerUSV"
        states=lines(root/k/"GroundTruth/motion.jsonl")
        done=[i for i,r in enumerate(states) if r["state"]["arrived"]]
        b.update(arrival_s=done[0]/50 if done and b["arrived"] else None,
                 length_increase_m=b["distance_m"]-h["smoothed_length_m"] if b["arrived"] else None)
        summary["boats"].append(b)
    boxes=[]
    for o in grid["objects"]:
        if o["navigation"]=="blocked":
            center=vector(o["position"],fields="xz");e=vector(o["size"],fields="xz")/2
            boxes.append((center-e,center+e))
    gaps={};peer=[];collisions=near=0
    details=defaultdict(lambda:dict(min_gap=1e6,near=0,risk=0,contacts=0,forecast_n=0,forecast_sum=0.))
    for i,(k,a) in enumerate(pos.items()):
        hull=next((h["hull"] for h in plan if h["usv_id"]==k),dict(radius=radii[k],sweptRadius=radii[k]))
        clearances(a,boxes,grid["area_m"]*.5,hull,k)
        for other in list(pos)[:i]:
            gap=swept(a,pos[other])-radii[k]-radii[other]
            collisions+=events(gap<=0)
            if k in dynamic:continue
            cnt=events(gap<rules["buffer"]+rules["nearMargin"])
            near+=cnt
            gaps[k,other]=gaps[other,k]=float(gap.min())
            if other not in dynamic:peer.append(float(gap.min()))
            info=details[classes[other]]
            info["near"]+=cnt;info["min_gap"]=min(info["min_gap"],float(gap.min()))
    summary.update(collisions=collisions,near=near,min_gap=min(gaps.values()),min_peer=min(peer),
                   safety_margin=min(gaps.values())-rules["buffer"])
    check(collisions==0 and summary["safety_margin"]>=-1e-4,"safety")
    obs={(k,t):v for k,t,v in stream("DynamicObstacleObservations")}
    tracks={(k,t):v for k,t,v in stream("ObstacleTracks")}
    decisions={(k,t):v for k,t,v in stream("AvoidanceDecisions")}
    risks={(k,t):v for k,t,v in stream("CollisionRisk")}
    peers={(k,t):v for k,t,v in stream("USVInteraction")}
    check(obs.keys()==tracks.keys()==decisions.keys()==risks.keys()==peers.keys(),"multi-stream join")
    for (k,t),v in obs.items():
        check(all(o["observation_tick"]<=o["arrival_tick"]<=t and
                  abs(o["observation_timestamp"]-o["observation_tick"]/50)<1e-8 and
                  not any(s in o for s in ["motion_mode","future","physical_instance_id","true_position"]) for o in v),
              "future or forbidden observation")
        ids=[i["obstacle_id"] for i in v]
        check(ids==[i["obstacle_id"] for i in tracks[k,t]]==[i["obstacle_id"] for i in risks[k,t]] and
              [j for j in ids if j.startswith("USV_")]==[i["obstacle_id"] for i in peers[k,t]],"contact join")
    errors=defaultdict(list);mae=[];time_mae=[];models=Counter()
    pred_keys=set()
    for k,t,forecast in stream("MotionPredictions"):
        pred_keys.add((k,t))
        check(len(forecast)==len(tracks[k,t])*len(rules["horizons"]),"forecast count")
        for f in forecast:
            h=f["prediction_horizon"];other=f["obstacle_id"];end=t+round(h*50)
            if end>=n or other not in dynamic:continue
            error=float(np.linalg.norm(np.array(xy(f["predicted_position"]))-pos[other][end]))
            errors[str(int(h))].append(error)
            models[f["model"]]+=1
            info=details[classes[other]]
            info["forecast_n"]+=1;info["forecast_sum"]+=error
    check(pred_keys==obs.keys(),"missing predictions")
    window=round(50*rules["lookahead"])
    for (k,t),items in risks.items():
        for item in items:
            other=item["obstacle_id"]
            info=details[classes[other]]
            info["contacts"]+=1;info["risk"]+=int(item["rank"]>=3)
            if t+window>=n or other not in dynamic or item["rank"]<2:continue
            # Compare CV estimate to realized minimum over an equal fully observed forward horizon.
            d=pos[k][t:t+window+1]-pos[other][t:t+window+1]
            gap=np.linalg.norm(d,axis=1)
            limit=min(item["tcpa"],window/50)
            estimate=np.array(xy(item["relative_position"]))+limit*np.array(xy(item["relative_velocity"]))
            mae.append(abs(float(np.linalg.norm(estimate))-float(gap.min())))
            time_mae.append(abs(limit-int(gap.argmin())/50))
    summary["errors"]={h:[len(a),float(np.sum(a))] for h,a in errors.items()}
    summary["models"]=dict(models)
    summary["classes"]=dict(details)
    summary["cpa"]=[len(mae),sum(mae),sum(time_mae)]
    replans=list(stream("ReplanningEvents"))
    summary["replans"]=[(k,t,r["replanning_reason"],r["status"],r["latency_ms"]) for k,t,r in replans]
    for b in summary["boats"]:
        k=b["boat"]
        actions=[v["avoidance_action"] for (a,t),v in decisions.items() if a==k]
        check(len(actions) in (len(range(0,n-1,dt)),len(range(0,n,dt))),"decision frequency")
        emergency=events(np.array([a=="EmergencyBrake" for a in actions]))
        changes=[(t,r) for a,t,r in replans if k==a]
        check(all(t2-t>=rules["cooldown"]*50 for (t,_),(t2,__) in zip(changes,changes[1:])),"cooldown")
        check(all((r["new_version"]==r["previous_version"]+1)==(r["status"]=="Accepted") for _,r in changes),"invalid swap")
        b.update(emergency_stops=stop_count(root,k),near=sum(events(swept(pos[k],pos[j])-radii[k]-radii[j]<rules["buffer"]+rules["nearMargin"])
                          for j in pos if j!=k),
                 minimum_gap=min(gaps[k,j] for j in pos if j!=k),actions=dict(Counter(actions)),emergency=emergency,
                 replans=len(changes),accepted=sum(r["status"]=="Accepted" for _,r in changes),
                 challenged=any(a not in ("Follow","Resume") for a in actions))
    if reference is not None:
        ref=read(reference/f'{scenario}_{session["layout_seed"]}.json')["boats"]
        summary["comparison"]=[]
        for i,b in enumerate(summary["boats"]):
            a=np.array([xy(row) for row in ref[i]["points"]])[:n]
            check(len(a)==n and np.linalg.norm(a[0]-pos[b["boat"]][0])<.01,"baseline start")
            for j in dynamic:
                before=float(swept(a,pos[j]).min()-radii[b["boat"]]-radii[j])
                summary["comparison"].append([b["boat"],j,before,gaps[b["boat"],j]])
    return summary


from hmr_storage import paths, arg
if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mission",type=arg("raw",False))
    parser.add_argument("--reference",type=arg("experiments",False))
    args=parser.parse_args()
    print(json.dumps(evaluate(args.mission,args.reference),indent=2,allow_nan=False))
