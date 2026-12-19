"""Read a closed MaritimeV1 mission. Write separate, immutable QA + role annotation indices."""
import argparse
import hashlib
import itertools
import json
import math
import os
from collections import Counter, defaultdict
from pathlib import Path
import numpy as np
from PIL import Image
from verify_motion import inspect_boat, read, rows, lines


def require(ok, note):
    if not ok:
        raise ValueError(note)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def dump(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def png(path, size):
    with Image.open(path) as im:
        require(im.format == "PNG" and im.size == size, f"PNG geometry {path.name}")
        im.verify()
    with Image.open(path) as im:
        im.load()
        return im.convert("RGB")


def mask_audit(root, label, size):
    box, n, full = label["bbox_xyxy"], label["visible_pixels"], label["projected_pixels"]
    require(0 <= n <= full and label["target_visible"] == (n > 0), "visibility")
    require(abs(label["visible_ratio"] - n / max(1, full)) < 1e-5, "visible ratio")
    require(abs(label["occlusion_ratio"] - (1-n/full if full else -1)) < 1e-5, "occlusion")
    if full:
        ref = label["mask_ref"]
        require(ref == "GroundTruth/Masks/{}/{:06d}_{}.png".format(label["usv_id"], label["frame_id"], label["target_id"]), "mask path")
        image = png(root/ref, size)
        r, g, _ = image.split()
        require(r.histogram()[255] == full and g.histogram()[255] == n, "mask counts "+ref)
        require(list(g.getbbox() or []) == box, "mask bbox "+ref)
    else:
        require(not box and not label["mask_ref"], "empty projection")
    if not n:
        require(not box, "invisible bounding box")


def check_streams(root, out):
    rep = read(root/"mission_report.json")
    require(rep["missionId"] == root.name and rep["epochUtc"], "No acquisition epoch")
    cfg = read(root/"mission_config.json")
    grid = read(root/"waterway.json")
    code = grid["scenario_id"]
    env = root/"EnvironmentMetadata"
    scene = read(env/(code+".json"))
    roles = {b["id"]: b["role"] for b in cfg["usvs"]}
    tasks = {r["id"]: r for r in read(env/"roles.json")["roles"]}
    require(len(roles)==3 and set(roles.values()) == set(tasks), "role assignment")
    hz = cfg["simulationHz"]
    duration = cfg["durationSeconds"]
    ticks = int(math.ceil(duration*hz))
    gt = lines(root/"DynamicObstacleGroundTruth/records.jsonl")
    require(len(gt) == ticks, "incomplete dynamic timeline")
    objects = {o["object_id"]: o for o in gt[0]["data"]}
    require(len(objects)==rep["targets"]==cfg["search"]["targetCount"]>0, "target count")
    truth = {}
    for t, sample in enumerate(gt):
        require(sample["simulation_tick"]==t and sample["mission_id"]==root.name and sample["scenario_id"]==code
                and sample["frame_id"]==t+1, "ground truth identity")
        require({o["object_id"] for o in sample["data"]} == set(objects) and len(sample["data"])==len(objects), "actor IDs")
        for obj in sample["data"]:
            oid, state = obj["object_id"], obj["state"]
            require(state["simulation_tick"] == t and obj["physical_instance_id"]==objects[oid]["physical_instance_id"], "actor frame")
            truth[t,oid] = state
    def stamp(row):
        t = int(row["simulation_tick"])
        require(row["mission_id"] == root.name and row["scenario_id"] == code and 0<=t<ticks
                and row["timestamp_utc"] == gt[t]["timestamp_utc"], "time or identity "+str(t))
        if row.get("usv_id") in roles:
            require(row.get("role_id", roles[row["usv_id"]]) == roles[row["usv_id"]], "role conflict")
        return t

    cams = {(a["usv_id"], a["frame_id"]):a for a in rows(root/"GroundTruth/cameras.csv")}
    inventory = {(a["object_id"], a["mesh"]) for a in rows(root/"Provenance/objects.csv")}
    loaded = set()
    for obj in list(objects.values())+grid["objects"]:
        asset = obj.get("visual_asset", obj.get("visual"))
        if asset.startswith("library/"):
            mesh = asset.split("/")[1]
            require((obj["object_id"],mesh) in inventory, "unloaded "+mesh)
            loaded.add(mesh)
    hashes = {x["project_relative_path"].replace(chr(92),"/"): x["sha256"] for x in rows(root/"Provenance/sha256.csv")}
    for asset in read(env/"assets.json")["meshes"]:
        require(hashes.get("Assets/Resources/Maritime/"+asset["mesh"]+".bytes")==asset["sha256"], "mesh digest "+asset["mesh"])
    motion = read(root/"motion_profiles.json")
    boat_stats = []
    frames, sync, stats = {}, defaultdict(dict), Counter()
    flags = []
    for b, p in zip(cfg["usvs"],motion["boats"],strict=True):
        boat = b["id"]
        stat,_ = inspect_boat(root,b,p,cfg,rep,cams,grid)
        boat_stats.append(stat)
        for k, count in [("gps",b["gps"]["hz"]),("imu",b["imu"]["hz"]),("rgb",b["camera"]["hz"])]:
            require(stat[k] == math.ceil(duration*count), "sensor rate "+boat+" "+k)
            stats[k] += stat[k]
    for b in cfg["usvs"]+[dict(id="OVERVIEW",camera=dict(width=cfg["overviewWidth"],height=cfg["overviewHeight"],hz=cfg["overviewHz"]))]:
        boat, camera = b["id"], b["camera"]
        path = root/("Overview" if boat=="OVERVIEW" else boat)/"RGB"
        index = rows(path/"frames.csv")
        require(len(index)==len(list(path.glob("*.png")))==math.ceil(duration*camera["hz"]), "RGB count")
        size = camera["width"],camera["height"]
        unique=set()
        for i,x in enumerate(index,1):
            t = stamp(x)
            require(x["usv_id"]==boat and x["sensor_id"]=="rgb" and int(x["frame_id"])==i and
                    t==(i-1)*(hz//camera["hz"]) and x["file"]==f"frame_{i:06d}.png", "frame sequence")
            c = cams[boat,str(i)]
            require(c["timestamp_utc"]==x["timestamp_utc"] and c["mission_id"]==root.name and
                    c["scenario_id"]==code and (int(c["width"]),int(c["height"]))==size, "camera reference")
            for q in ("mount_","world_"):
                require(abs(sum(float(c[q+"q"+a])**2 for a in "xyzw")-1)<1e-4, "quaternion")
            if boat!="OVERVIEW":
                fy = size[1]/(2*math.tan(math.radians(camera["verticalFovDeg"])*.5))
                require(abs(float(c["fx"])-fy)<.002 and abs(float(c["fy"])-fy)<.002, "intrinsics")
            im = png(path/x["file"],size)
            preview = np.asarray(im.resize((64,36)),dtype=float)
            if preview.mean()<6 or preview.mean()>249 or preview.std()<2:
                flags.append([boat,i,"exposure"])
            h = digest(path/x["file"])
            if h in unique:
                flags.append([boat,i,"duplicate"])
            unique.add(h)
            if boat=="OVERVIEW":
                stats["overview"]+=1
            else:
                sync[t][boat]=preview
                frames[boat,i]=(x,size)
    require(len(cams)==len(frames)+stats["overview"], "calibration count")
    if rep["overviewPath"]:
        png(root/rep["overviewPath"],(cfg["overviewWidth"],cfg["overviewHeight"]))
    differences = [float(np.mean(abs(a-b))) for images in sync.values() if len(images)==3
                   for a,b in itertools.combinations(images.values(),2)]
    require(differences and min(differences)>0, "indistinguishable views")
    def key(a):
        t=stamp(a)
        k=a["usv_id"],int(a["frame_id"])
        require(k in frames and t==int(frames[k][0]["simulation_tick"]) and a["sensor_id"]=="rgb", "RGB join")
        return k
    paths = lines(root/"TargetTrajectories/rgb_poses.jsonl")
    poses = {}
    for r in paths:
        t=stamp(r)
        oid=r["target_id"]
        state=truth[t,oid]
        for prefix,name in [("","position"),("v","velocity"),("a","acceleration")]:
            require(max(abs(r[prefix+a]-state[name][b]) for a,b in zip("xz","xy"))<1e-4, "target trajectory")
        require((t,oid) not in poses, "duplicate pose")
        poses[t,oid]=r
    require(len(poses)==len(sync)*len(objects), "RGB pose cardinality")
    coarse = rows(root/"TargetTrajectories/poses.csv")
    stride=hz//read(root/"research.json")["trajectoryHz"]
    require(len(coarse)==len(range(0,ticks,stride))*len(objects),"pose rate")
    for point in coarse:
        t=(int(point["frame_id"])-1)*stride
        s=truth[t,point["target_id"]]
        require(point["timestamp_utc"]==gt[t]["timestamp_utc"] and abs(float(point["x"])-s["position"]["x"])<.0001
                and abs(float(point["z"])-s["position"]["y"])<.0001, "regular pose")
    rendered=defaultdict(dict)
    visibility={(x["observer_usv_id"],int(x["frame_id"]),x["target_id"]):x for x in rows(root/"GroundTruth/visibility.csv")}
    for label in lines(root/"TargetAnnotations/instances.jsonl"):
        k=key(label)
        actor=label["target_id"]
        v=visibility[k[0],k[1],actor]
        stamp(v)
        require(label["scope"]=="annotation_only" and actor not in rendered[k] and
                label["instance_id"]==objects[actor]["physical_instance_id"] and
                label["asset"]==objects[actor]["visual_asset"] and label["simulator_type"]==objects[actor]["obstacle_type"]
                and label["image_ref"]==f"{k[0]}/RGB/"+frames[k][0]["file"],"label identity")
        require(int(v["visible_pixels"])==label["visible_pixels"] and
                [int(w) for w in v["bbox"].split()]==label["bbox_xyxy"], "visibility CSV join")
        pose=poses[label["simulation_tick"],actor]
        require(all(abs(label["position"][axis]-pose[axis])<1e-5 for axis in "xyz"),"annotation position")
        mask_audit(root,label,frames[k][1])
        rendered[k][actor]=label
        stats["annotations"]+=1
        stats["visible"]+=int(label["target_visible"])
        stats["masks"]+=int(bool(label["mask_ref"]))
    require(len(visibility)==stats["annotations"]==len(frames)*len(objects), "label count")
    require(len(list(root.glob("GroundTruth/Masks/**/*.png")))==stats["masks"],"mask files")
    tracks={}
    for name in ["DynamicObstacleObservations","ObstacleTracks","ShieldInterceptions","FailureEvaluation","SafetyEvaluation"]:
        records=lines(root/name/"records.jsonl")
        stats[name]=len(records)
        for s in records:
            t=stamp(s)
            if name=="DynamicObstacleObservations":
                require(all(x["observation_tick"]<=x["arrival_tick"]<=t for x in s["data"]), "late observation")
            if name=="ObstacleTracks":
                tracks[s["usv_id"],t]={x["obstacle_id"]:x for x in s["data"]}
    require(stats["DynamicObstacleObservations"]==stats["ObstacleTracks"]==
            3*math.ceil((ticks-1)/(hz//read(root/"dynamic_config.json")["rules"]["decisionHz"])), "contact cadence")
    seen=set()
    for x in lines(root/"TargetAnnotations/associations.jsonl"):
        k=key(x)
        oid=x["target_id"]
        require(oid in rendered[k] and (k,oid) not in seen and x["scope"]=="evaluation_only","association key")
        seen.add((k,oid))
        if x["track_id"]:
            track=tracks[k[0],x["decision_tick"]][x["track_id"]]
            require(x["track_id"]==oid and track["observation_tick"]==x["observed_tick"]<=x["decision_tick"]<=x["simulation_tick"],"track link")
            stats["linked"]+=1
        stats[x["episode"]]+=1
    require(len(seen)==stats["annotations"], "association count")
    nav={}
    for path in ["NavigationLogs/state","InteractionLogs/peers","InteractionLogs/traffic","InteractionLogs/shared_visibility"]:
        for row in lines(root/(path+".jsonl")):
            t=stamp(row)
            stats[path]+=1
            if path=="NavigationLogs/state":
                nav[row["usv_id"],t]=row
            if path=="InteractionLogs/traffic":
                stats["traffic_yield_ticks"]+=int(row["behavior"]=="yield")
                stats["simulator_interlock_records"]+=int(row["simulator_interlock"])
            if path.endswith("shared_visibility"):
                for eye in (row["usv_id"],row["other_id"]):
                    require(any(rendered[a][row["relation"]]["target_visible"] for a in rendered
                                if a[0]==eye and int(frames[a][0]["simulation_tick"])==t),"co-visibility")
    execution={key(x):x for x in lines(root/"RoleTasks/execution.jsonl")}
    require(set(execution)==set(frames) and len(nav)==len(tracks),"task cadence")
    # Each derived stream has a different unit of annotation. No GT enters runtime observations.
    def base(k, e):
        b, i=k
        t=e["simulation_tick"]
        row=execution[k]
        act=nav.get((b,row["contact_tick"]))
        require(row["contact_tick"]<=t and row["image_ref"]==f"{b}/RGB/frame_{i:06d}.png","behavior link")
        return dict(mission_id=root.name,scenario_id=code,usv_id=b,role_id=roles[b],sensor_id="rgb",
                    frame_id=i,simulation_tick=t,timestamp_utc=e["timestamp_utc"],image_ref=row["image_ref"],
                    camera_ref="GroundTruth/cameras.csv",annotation_ref="TargetAnnotations/instances.jsonl",
                    scope="supervision_only",behavior=row["behavior"],task_state=row["task_status"],
                    observed_risk=act["observed_risk"] if act else None,
                    peer_events_ref="InteractionLogs/peers.jsonl",scene_ref="EnvironmentMetadata/"+code+".json")
    role_keys=set()
    for task,role in [("search","environment_search"),("recognition","target_recognition"),("tracking","target_tracking")]:
        sequences=defaultdict(list)
        with (out/(task+".jsonl")).open("x",encoding="utf-8") as target:
            def emit(o):
                target.write(json.dumps(o,ensure_ascii=False,allow_nan=False)+"\n")
                stats[task]+=1
            for e in lines(root/f"RoleTasks/{task}.jsonl"):
                k=key(e)
                require(k not in role_keys and e["role_id"]==role and e["task"]==task, "role mismatch")
                role_keys.add(k)
                common=base(k,e)
                labels=rendered[k]
                valid={o for o,l in labels.items() if l["visible_pixels"]>=tasks[role]["minPixels"] and
                       (task!="recognition" or (not l["truncated"] and l["visible_ratio"]>=.5))}
                require(valid==set(e["candidates"]), "role evidence")
                if task=="search":
                    emit(dict(**common,region=scene["region"],in_region=e["in_region"],sector_count=e["occupied_sectors"],
                              first_visible=e["first_seen"],candidates=e["candidates"],waterway_ref="waterway.json",
                              description=dict(area=scene["title"],channel=scene["channel"],weather=read(root/"scenario.json")["weather"])))
                if task=="recognition":
                    for oid in e["candidates"]:
                        label=labels[oid]
                        emit(dict(**common,target_id=oid,instance=label["instance_id"],visual_class=label["visual_class"],
                           attributes={a:label[a] for a in ("dimensions","asset","aspect_deg","distance_m","occlusion_ratio")},
                           bbox_xyxy=label["bbox_xyxy"],mask_ref=label["mask_ref"],pixels=label["visible_pixels"]))
                if task=="tracking":
                    for oid,label in labels.items():
                        sequences[oid].append(dict(**common,target_id=oid,visible=label["target_visible"],
                            event=next((a for a in ("first_seen","continued","lost","reacquired") if oid in e[a]),"absent"),
                            bbox_xyxy=label["bbox_xyxy"],position=label["position"],velocity=label["velocity"],motion=label["motion"]))
            for oid, seq in sequences.items():
                require([x["frame_id"] for x in seq]==list(range(1,len(seq)+1)), "track discontinuity")
                if sum(f["visible"] for f in seq)>=2:
                    emit(dict(sequence_id="/".join((root.name,seq[0]["usv_id"],oid)),target_id=oid,
                              trajectory_ref="TargetTrajectories/rgb_poses.jsonl",frames=seq))
    require(role_keys==set(frames), "role omissions")
    # Parse all additional structured files, including empty event streams.
    for file in root.rglob("*"):
        if not file.is_file():
            continue
        if file.suffix==".json":
            read(file)
        elif file.suffix==".jsonl":
            with file.open(encoding="utf-8-sig") as stream:
                for line in stream:
                    json.loads(line)
        elif file.suffix==".csv":
            require(all(None not in row and None not in row.values() for row in rows(file)), "CSV "+file.name)
    return dict(scene=code,title=scene["title"],clock_hz=hz,ticks=ticks,seed=grid["seed"],targets=len(objects),
                static_objects=len(grid["objects"]),roles=roles,loaded_meshes=sorted(loaded),boats=boat_stats,counts=dict(stats),
                common_ticks=len(differences)//3,min_view_difference=min(differences),mean_view_difference=float(np.mean(differences)),
                quality_flags=flags,labels="geometric visibility, not atmospheric recognizability")


def review(root, parent):
    root, parent=Path(root).resolve(),Path(parent).resolve()
    require(root not in parent.parents and parent!=root, "Output must be outside raw mission")
    out=parent/root.name
    out.mkdir(parents=True,exist_ok=False)
    summary=dict(mission_id=root.name,raw_ref=Path(os.path.relpath(root,out)).as_posix(),status="invalid")
    try:
        rep=read(root/"mission_report.json")
        summary.update(navigation=rep["status"],failure=(rep.get("error") or "").split("\n")[0])
        summary.update(check_streams(root,out))
        summary["status"]="review_flags" if summary["quality_flags"] else "integrity_pass"
    except Exception as error:
        summary["error"]=type(error).__name__+" "+str(error)
    with (out/"raw.sha256").open("x", encoding="utf-8") as stream:
        for file in sorted(root.rglob("*")):
            if file.is_file():
                stream.write(digest(file)+"  "+file.relative_to(root).as_posix()+"\n")
    dump(out/"quality.json",summary)
    return summary


from hmr_storage import paths, arg
if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mission",type=arg("raw",False))
    parser.add_argument("output",type=arg("datasets",True))
    options=parser.parse_args()
    result=review(options.mission,options.output)
    print(result["mission_id"],result["status"],result.get("error",""))
    raise SystemExit(int(result["status"]=="invalid"))

