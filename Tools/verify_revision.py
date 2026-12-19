"""Independent offline P2d-R audit. Never writes to the mission."""
from pathlib import Path
from collections import Counter, defaultdict
import argparse, json, math, numpy as np
from PIL import Image
from verify_dynamic import events, swept, xy
from verify_motion import check, inspect_boat, read, rows, lines, instant


def segments(path, center, half):
    # Vectorized segment versus expanded AABB. Matches the chart's conservative square expansion.
    x = path[:-1] - center
    d = np.diff(path,axis=0)
    parallel = np.abs(d)<1e-7
    scale = np.where(parallel,1,d)
    a = (-half-x)/scale
    b = (half-x)/scale
    lo = np.where(parallel,0,np.minimum(a,b)).max(axis=1)
    hi = np.where(parallel,1,np.maximum(a,b)).min(axis=1)
    return (np.maximum(0,lo)<=np.minimum(1,hi)) & ~np.any(parallel & (np.abs(x)>half),axis=1)


def review(root):
    session,mission,config,grid,rev,settings,motion,rules = [read(root/(p+".json")) for p in
        ("dynamic_report","mission_report","mission_config","waterway","revision","planner_statistics","motion_profiles","dynamic_config")]
    rules=rules["rules"]
    n=round(mission["elapsedSeconds"]*50)
    epoch=instant(mission["epochUtc"])
    check(session["mission_id"]==mission["missionId"]==root.name and session["layout_seed"]==grid["seed"]
          and mission["unityVersion"]=="6000.3.23f1" and mission["scene"]=="MainOcean" and
          mission["simulationHz"]==50 and session["status"]==mission["status"] and n>=2,"mission")
    check(rules["buffer"]==1.1 and rules["nearMargin"]==1,"changed safety threshold")
    def stream(name):
        for row in lines(root/name/"records.jsonl"):
            t=row["simulation_tick"]
            check(row["mission_id"]==root.name and row["sensor_id"]==name and row["case_id"]==session["case_id"]
                  and row["scenario_id"]==grid["scenario_id"] and row["frame_id"]==t+1
                  and 0<=t<=n and instant(row["timestamp_utc"])==epoch+t*200000,name+" provenance")
            yield row["usv_id"],t,row["data"]
    def continuous(name):
        data=list(stream(name))
        check(len(data)==n and all(t==j and k=="SCENE" for j,(k,t,_) in enumerate(data)),name)
        return [z for k,t,z in data]
    truth=continuous("DynamicObstacleGroundTruth")
    perf=continuous("DynamicPerformance")
    alarms=list(stream("SafetyEvaluation"))
    veto=list(stream("ShieldInterceptions"))
    check(alarms==list(stream("FailureEvaluation")) and veto==(alarms if rev["mode"]=="Oracle" else []),"shield audit")
    check(all(v["candidate_tick"]==t and v["subject"]==k and v["intercepted"]==bool(veto)
              and t==(n if veto else min(t,n-1)) for k,t,v in alarms),"candidate status")
    cameras={(r["usv_id"],r["frame_id"]):r for r in rows(root/"GroundTruth/cameras.csv")}
    for im in (root/"Overview/RGB").glob("*.png"):
        with Image.open(im) as x:x.load()
    pos={};radius={};kind={};actors={};hull={};details=[];speed={};stopped={}
    for j,obj in enumerate(truth[0]):
        key=obj["object_id"]
        check(all(a[j]["object_id"]==key and a[j]["physical_instance_id"]==obj["physical_instance_id"] and
                  a[j]["state"]["simulation_tick"]==i for i,a in enumerate(truth)),"unstable identity")
        actors[key]=[a[j]["state"] for a in truth]
        pos[key]=np.array([xy(o["position"]) for o in actors[key]])
        radius[key]=math.hypot(obj["physical_length"],obj["physical_width"])*.5
        kind[key]=obj["obstacle_type"]
        stopped[key]=[x[j]["simulator_halt"] for x in truth]
    for b,p,s in zip(config["usvs"],motion["boats"],settings["boats"],strict=True):
        k=b["id"]
        # Isolate legacy sensor checks. Static collisions are evaluated below, including failed runs.
        stats,path=inspect_boat(root,b,p,dict(config,durationSeconds=(n-.1)/50),mission,cameras,dict(grid,objects=[]))
        for sensor,key in (("gps","gps"),("imu","imu"),("rgb","camera")):
            check(stats[sensor]==math.ceil(n*b[key]["hz"]/50),"sample count")
        details.append(stats)
        pos[k]=path
        hull[k]=s["hull"]["sweptRadius"]
        radius[k]=s["hull"]["radius"]
        kind[k]="Peer"
        speed[k]=np.array([r["state"]["ground_speed"] for r in lines(root/k/"GroundTruth/motion.jsonl")])
    collisions=near=violation=0
    gaps=[];bad=set()
    for k in hull:
        for obj in grid["objects"]:
            if obj["navigation"]!="blocked":continue
            c,e=[np.array([obj[a][x] for x in "xz"]) for a in ("position","size")]
            hit=segments(pos[k],c,e*.5+hull[k])
            violation+=events(hit)
            bad.update((k,i+1,obj["object_id"]) for i in np.flatnonzero(hit))
            collisions+=events(segments(pos[k],c,e*.5+radius[k]))
        for j in pos:
            if j in hull and j>=k:continue
            gap=swept(pos[k],pos[j])-radius[k]-radius[j]
            near+=events(gap<2.1)
            collisions+=events(gap<=0)
            gaps.append(float(gap.min()))
            hit=gap<=(hull[k]+hull[j]-radius[k]-radius[j] if j in hull else 1.1)
            violation+=events(hit)
            bad.update((k,i+1,j) for i in np.flatnonzero(hit))
    check(bad=={(k,t,v["other"]) for k,t,v in alarms if t<n},"safety replay mismatch")
    valid=session["status"]=="Completed" and not alarms and not collisions and all(b["arrived"] for b in details)
    check(valid==(session["status"]=="Completed"),"unsafe credit")
    decisions={(k,t):a for k,t,a in stream("AvoidanceDecisions")}
    keys=set(decisions)
    check(keys=={(k,t) for k in hull for t in range(0,n if veto else n-1,10)},"decision grid")
    channels=[];edges=multi=attempts=proposals=joint=0
    for k,t,g in stream("ConflictGraph"):
        check((k,t) in keys and g["selected"]==decisions[k,t]["avoidance_action"],"graph join")
        check(g["priority"]==len(g["received"]) and k not in g["received"],"intent")
        obs={x["obstacle"] for x in g["edges"] if x["obstacle"] not in ("Chart","OneWay","PathLimit")}
        edges+=len(g["edges"]);multi+=int(len(obs)>1)
        attempts+=g["candidates"];proposals+=int(not decisions[k,t]["safe_candidate"])
        joint+=sum(x["obstacle"].startswith("Intent/") for x in g["edges"])
        p=g.get("passage")
        if p and p["encounter"]:channels.append(p)
    for b in details:
        k=b["boat"]
        a=[(t,v["avoidance_action"]) for (i,t),v in decisions.items() if i==k]
        b["actions"]=dict(Counter(v for t,v in a))
        b["challenged"]=any(v not in ("Follow","Resume") for t,v in a)
        b["stopped"]=any(v in ("Wait","EmergencyBrake") and speed[k][t]<=.03 and
                         max(speed[k][max(0,t-200):t+1])>.1 for t,v in a)
    mapping={};delivery=Counter();coast=switches=0;hist={};selected=Counter()
    degraded=rev["observations"]=="Realistic"
    for k,t,ledger in stream("DeliveryEvaluation"):
        for a in ledger:
            if a["outcome"]=="Queued":continue
            delivery[a["outcome"]]+=1
            if a["outcome"]=="Delivered":
                check(a["sampled"]<=a["arrival"]<=t,"latency")
                if a["ambiguous"]:delivery["ambiguous"]+=1
                if a["reappeared"]:delivery["reappeared"]+=1
                pid=a["track_id"]
                mapping[k,pid,a["sampled"]]=a["truth_id"]
                if hist.get((k,pid),a["truth_id"])!=a["truth_id"]:switches+=1
                hist[k,pid]=a["truth_id"]
    allowed={"obstacle_id","observation_tick","arrival_tick","observation_timestamp","position","velocity","heading","length","width","peer"}
    plots=set()
    for k,t,data in stream("DynamicObstacleObservations"):
        for f in data:
            check(set(f)==allowed and f["observation_tick"]<=f["arrival_tick"]<=t and
                  math.isclose(f["observation_tick"]*.02,f["observation_timestamp"],abs_tol=1e-8),"noncausal plot")
            check(not degraded or f["peer"] or f["obstacle_id"].startswith("L"),"private id")
            plots.add((k,f["obstacle_id"],f["observation_tick"]))
    labels={};deriv=defaultdict(lambda:[0,0.,0.])
    for k,t,tracks in stream("ObstacleTracks"):
        for o in tracks:
            stamp=o["observation_tick"];tid=o["obstacle_id"]
            check((k,tid,stamp) in plots and stamp<=t and t-stamp<=rev["coastTicks"],"unknown track")
            j=mapping[k,tid,stamp] if degraded else tid
            labels[k,t,tid]=j
            selected[o["model"]]+=1
            if stamp<t:coast+=1
            if j in actors:
                gt=actors[j][stamp];v=deriv[kind[j]]
                v[0]+=1;v[1]+=abs(o["turn_rate"]-gt["angular_velocity"])
                v[2]+=math.dist(xy(o["estimated_acceleration"]),xy(gt["acceleration"]))
    errors=defaultdict(lambda:[0,0.,0,0.,0.])
    # n, sum displacement, 90% coverage count, complete-window ADE sum and FDE sum.
    full=Counter()
    for name in ("MotionPredictions","ModelComparison"):
        seen=set()
        for k,t,items in stream(name):
            seen.add((k,t))
            seq=defaultdict(list)
            for f in items:
                j=labels[k,t,f["obstacle_id"]]
                h=round(f["prediction_horizon"]);end=t+h*50
                if end>=n:continue
                name_model="Adaptive" if name=="MotionPredictions" else f["model"]
                err=math.dist(xy(f["predicted_position"]),pos[j][end])
                cls=kind[j]
                if cls=="Peer":
                    action=any(decisions[j,a]["avoidance_action"] not in ("Follow","Resume") for a in range(t,end,10))
                    cls="PeerAction" if action else "PeerNominal"
                elif stopped[j][end] and not stopped[j][t]:cls2="ActorHalt"
                else:cls2="NoHalt"
                for group in ([cls] if j in hull else [cls,"All",cls2]):
                    tag=f"{name_model}/{group}"
                    row=errors[tag+"/"+str(h)]
                    row[0]+=1;row[1]+=err;row[2]+=int(err<=2.145966*math.sqrt(f["predicted_covariance"]))
                    seq[tag,j,f["obstacle_id"]].append(err)
            for (tag,j,_),a in seq.items():
                if len(a)==len(rules["horizons"]):
                    full[tag]+=1
                    v=errors[tag+"/20"];v[3]+=sum(a)/len(a);v[4]+=a[-1]
        check(seen==keys,"forecast grid")
    plans=[o for k,t,o in stream("ReplanningEvents")]
    check(all((p["status"]=="Accepted")== (p["new_version"]==p["previous_version"]+1) for p in plans),"version")
    for sensor in ("CollisionRisk","USVInteraction","DynamicObstacleObservations","ObstacleTracks","ConflictGraph","DeliveryEvaluation"):
        check([(k,t) for k,t,x in stream(sensor)]==list(decisions),sensor+" join")
    return dict(session,mode=rev["mode"],observations=rev["observations"],valid=valid,ticks=n,
                error=(mission["error"] or "").split("\n")[0],boats=details,minimum=min(gaps),near=near,collisions=collisions,
                violations=violation,alarm_ticks=len(alarms),intercepts=len(veto),first=alarms[:1],forecasts=errors,
                windows=full,models=selected,derivatives=deriv,delivery=delivery,switches=switches,aged=coast,
                decisions=len(keys),candidates=attempts,multi=multi,edges=edges,peer_edges=joint,unsafe=proposals,
                min_width=min((p["width"] for p in channels),default=None),
                pair_width=max((p["required_pair"] for p in channels),default=None),
                one_way=sum(p["one_way"] for p in channels),
                replans=dict(Counter(a["status"] for a in plans)),latency=sum(a["latency_ms"] for a in plans),
                compute_ms=float(np.mean([v["calculation_ms"] for v in perf])),
                p95_ms=float(np.percentile([v["step_ms"] for v in perf],95)),
                p99_compute_ms=float(np.percentile([v["calculation_ms"] for v in perf],99)))


from hmr_storage import paths, arg
if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mission",type=arg("raw",False))
    print(json.dumps(review(parser.parse_args().mission),indent=2,allow_nan=False))

