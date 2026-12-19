"""Read-only, one commit at a time. Usage: python maritime12_review.py MISSION --out NEW_DIRECTORY."""
import argparse
import csv
import itertools
import json
import math
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np
from maritime_review import read, rows, dump, digest, require, mask_audit, png

EVENTS = ("MultiViewCorrespondence", "LongTermTracking", "MultiObjectInteraction",
          "OcclusionEvents", "ReappearanceEvents", "DockingEvents", "VesselBehavior",
          "SceneComplexityMetadata", "RoleTasks/SearchCoverage", "RoleTasks/Identification", "RoleTasks/Sequence")


def slices(root, span, name):
    """Do not let a partial final line spill into a previous commit."""
    item = span[name]
    with (root/name).open("rb") as f:
        header = f.readline().decode("utf-8-sig").strip() if name.endswith(".csv") else None
        f.seek(item["first_byte"])
        def lines():
            if item["first_byte"] and header:
                yield header
            while f.tell() < item["end_exclusive"]:
                line = f.readline()
                require(line.endswith(b"\n") and f.tell() <= item["end_exclusive"], "broken record "+name)
                yield line.decode("utf-8-sig")
        if header:
            yield from csv.DictReader(lines())
        else:
            for line in lines():
                yield json.loads(line)


def review(root):
    rep = read(root/"mission_report.json")
    cfg = read(root/"mission_config.json")
    grid = read(root/"waterway.json")
    code = grid["scenario_id"]
    hz = cfg["simulationHz"]
    roles = {b["id"]: b["role"] for b in cfg["usvs"]}
    start = datetime.fromisoformat(rep["epochUtc"].replace("Z", "+00:00"))
    require(root.name == rep["missionId"] and hz == 50 and len(roles) == 3, "mission identity")
    frames_seen, counts, event_count, behavior, motion, flags = [Counter() for _ in range(6)]
    loaded = {(r["object_id"], r["mesh"]) for r in rows(root/"Provenance/objects.csv")}
    traced = {x["project_relative_path"].replace(chr(92), "/"): x["sha256"] for x in rows(root/"Provenance/sha256.csv")}
    meshes = read(root/"EnvironmentMetadata/assets.json")["meshes"]
    for asset in meshes:
        require(traced.get("Assets/Resources/Maritime/"+asset["mesh"]+".bytes")==asset["sha256"], "mesh hash "+asset["mesh"])
    def asset_check(obj):
        asset = obj.get("visual_asset", obj.get("visual"))
        if asset.startswith("library/"):
            require((obj["object_id"], asset.split("/")[1]) in loaded, "missing mesh "+asset)
    for item in grid["objects"]:
        asset_check(item)
    ends, previous, halts, ids, vessels, best = {}, {}, {}, {}, {}, {}
    samples = defaultdict(list)
    unique = defaultdict(set)
    end = 0
    minimum = 255.0
    max_managed = 0
    worst_jump = 0.0
    dirs = sorted((root/"Segments").glob("part_*.json"))
    require(dirs, "no committed segments")
    for part, file in enumerate(dirs, 1):
        seg = read(file)
        lo, hi = seg["start_tick"], seg["end_exclusive"]
        max_managed = max(max_managed, seg["managed_bytes"])
        require(seg["mission_id"] == root.name and seg["scenario_id"] == code and lo == end < hi
                and seg["simulation_tick"] == hi-1 and part == seg["frame_id"], "commit boundary")
        end = hi
        span = {s["path"]:s for s in seg["streams"]}
        for name,s in span.items():
            path = (root/name).resolve()
            require(path.is_relative_to(root.resolve()) and ends.get(name,0) == s["first_byte"]
                    <= s["end_exclusive"] <= path.stat().st_size, "range "+name)
            ends[name] = s["end_exclusive"]
        def records(name):
            return slices(root,span,name)
        times, truth = {}, {}
        def stamp(row):
            t = int(row["simulation_tick"])
            boat = row["usv_id"] if "usv_id" in row else row["observer_usv_id"]
            require(row["mission_id"] == root.name and row["scenario_id"] == code and lo <= t < hi
                    and row["timestamp_utc"] == times[t], "time/identity "+str(t))
            if boat in roles:
                require(row.get("role_id",roles[boat]) == roles[boat], "wrong role")
            return t
        for tick,r in enumerate(records("DynamicObstacleGroundTruth/records.jsonl"),lo):
            times[tick] = r["timestamp_utc"]
            ts = datetime.fromisoformat(times[tick].replace("Z","+00:00"))
            require(stamp(r)==tick and r["frame_id"]==tick+1 and abs((ts-start).total_seconds()-tick/hz)<2e-5,"tick discontinuity")
            if tick == 0:
                for item in r["data"]:
                    asset_check(item)
                    ids[item["object_id"]] = item["physical_instance_id"]
                    vessels[item["object_id"]] = item["obstacle_type"]
                require(len(set(ids.values())) == len(ids) == rep["targets"] > 0, "nonunique actors")
            require(len(r["data"]) == len(ids) and {o["object_id"] for o in r["data"]}==set(ids), "GT cardinality")
            for obj in r["data"]:
                oid, state = obj["object_id"], obj["state"]
                require(ids[oid]==obj["physical_instance_id"] and state["simulation_tick"]==tick and
                        obj["obstacle_type"]==vessels[oid],"GT identity")
                truth[tick,oid] = state
                xy = tuple(state["position"][k] for k in "xy")
                if oid in previous:
                    delta = math.dist(previous[oid],xy)
                    worst_jump = max(delta,worst_jump)
                    require(delta<1.0, f"jump >= 1m per 20ms at {tick}, {oid}")
                    motion[oid] += delta
                previous[oid] = xy
                if obj["simulator_halt"]:
                    halts.setdefault(oid,tick)
        require(len(times)==hi-lo and times[hi-1]==seg["timestamp_utc"], "missing GT step")
        cams = {(r["usv_id"],int(r["frame_id"])):r for r in records("GroundTruth/cameras.csv")}
        frames, sync = {}, defaultdict(dict)
        for b in cfg["usvs"]:
            boat = b["id"]
            for name,sensor,rate in (("GPS/gps","gps",b["gps"]["hz"]),("IMU/imu","imu",b["imu"]["hz"]),
                                     ("GroundTruth/gps","gps_truth",b["gps"]["hz"]),("GroundTruth/imu","imu_truth",b["imu"]["hz"]),
                                     ("Platform/state","platform_truth",cfg["platformHz"])):
                for r in records(boat+"/"+name+".csv"):
                    index = frames_seen[boat,sensor]
                    require(stamp(r)==index*(hz//rate) and int(r["frame_id"])==index+1 and
                            r["usv_id"]==boat and r["sensor_id"]==sensor and all(
                                v and v.lower() not in ("nan","infinity","-infinity") for k,v in r.items()
                                if k!="altitude_wgs84_m"), "lost or invalid "+boat+"/"+sensor)
                    frames_seen[boat,sensor]+=1
                    counts[sensor]+=1
                require(frames_seen[boat,sensor]==math.ceil(hi*rate/hz), "incomplete "+boat+"/"+sensor)
        for b in cfg["usvs"]+[dict(id="OVERVIEW",camera=dict(width=cfg["overviewWidth"],height=cfg["overviewHeight"],hz=cfg["overviewHz"]))]:
            boat, camera = b["id"], b["camera"]
            folder = ("Overview" if boat=="OVERVIEW" else boat)+"/RGB/"
            size = camera["width"],camera["height"]
            for r in records(folder+"frames.csv"):
                t = stamp(r)
                i = frames_seen[boat,"rgb"]+1
                key = boat,i
                require(t==(i-1)*(hz//camera["hz"]) and int(r["frame_id"])==i and r["usv_id"]==boat
                        and r["sensor_id"]=="rgb" and r["file"]==f"frame_{i:06d}.png", "frame sequence "+boat)
                c = cams.pop(key)
                require(c["timestamp_utc"]==times[t] and c["mission_id"]==root.name and c["scenario_id"]==code
                        and (int(c["width"]),int(c["height"]))==size and c["sensor_id"]=="rgb","calibration time")
                for prefix in ("mount_","world_"):
                    require(abs(sum(float(c[prefix+"q"+a])**2 for a in "xyzw")-1)<1e-4, "camera rotation")
                if boat!="OVERVIEW":
                    f = size[1]/(2*math.tan(math.radians(camera["verticalFovDeg"])*.5))
                    require(max(abs(float(c[k])-f) for k in ("fx","fy")) < .003,"intrinsics")
                ref = folder+r["file"]
                im = png(root/ref,size)
                thumb = np.asarray(im.resize((48,27)),dtype=np.int16)
                if thumb.mean()<6 or thumb.mean()>249 or thumb.std()<2:
                    flags["exposure"]+=1
                h = digest(root/ref)
                if h in unique[boat]:
                    flags["duplicate"]+=1
                unique[boat].add(h)
                frames_seen[boat,"rgb"]+=1
                if boat=="OVERVIEW":
                    counts["overview"]+=1
                else:
                    counts["rgb"]+=1
                    frames[key] = t,size,ref
                    sync[t][boat] = thumb
            require(frames_seen[boat,"rgb"]==math.ceil(hi*camera["hz"]/hz), "incomplete "+boat+" RGB")
        require(not cams, "orphan calibration")
        for t,images in sync.items():
            if len(images)==3:
                counts["synchronized"]+=1
                minimum=min(minimum,*(float(np.mean(np.abs(a-b))) for a,b in itertools.combinations(images.values(),2)))
        poses = {}
        for r in records("TargetTrajectories/rgb_poses.jsonl"):
            t,oid = stamp(r),r["target_id"]
            state=truth[t,oid]
            for prefix,name in [("","position"),("v","velocity"),("a","acceleration")]:
                require(max(abs(r[prefix+a]-state[name][b]) for a,b in zip("xz","xy"))<1e-4, "GT/RGB pose")
            require((t,oid) not in poses and t in sync,"pose identity")
            poses[t,oid]=r
        require(len(poses)==len(sync)*len(ids),"missing poses")
        vis = {(x["observer_usv_id"],int(x["frame_id"]),x["target_id"]):x for x in records("GroundTruth/visibility.csv")}
        labels = {}
        for r in records("TargetAnnotations/instances.jsonl"):
            t,oid=stamp(r),r["target_id"]
            k=r["usv_id"],r["frame_id"]
            v=vis.pop(k+(oid,))
            require(stamp(v)==frames[k][0]==t and r["sensor_id"]=="rgb" and r["scope"]=="annotation_only"
                    and r["image_ref"]==frames[k][2] and r["instance_id"]==ids[oid] and
                    r["visible_pixels"]==int(v["visible_pixels"]) and r["bbox_xyxy"]==[int(s) for s in v["bbox"].split()]
                    and all(abs(r["position"][a]-poses[t,oid][a])<.0001 for a in "xyz"), "annotation provenance")
            mask_audit(root,r,frames[k][1])
            labels[k+(oid,)]=r
            counts["labels"]+=1
            counts["visible"]+=int(r["target_visible"])
            counts["partial"]+=int(0<r["visible_pixels"]<r["projected_pixels"])
            counts["masks"]+=int(bool(r["mask_ref"]))
        require(not vis and len(labels)==len(frames)*len(ids),"label matrix")
        def observation(r):
            tick=stamp(r)
            lab=labels[r["usv_id"],r["frame_id"],r["target_id"]]
            require(tick==lab["simulation_tick"] and r["image_ref"]==lab["image_ref"] and
                    r["mask_ref"]==lab["mask_ref"] and r["physical_instance_id"]==lab["instance_id"]
                    and r["visible"]==lab["target_visible"] and r["visible_pixels"]==lab["visible_pixels"]
                    and r["calibration_ref"]=="GroundTruth/cameras.csv" and
                    r["label_ref"]=="TargetAnnotations/instances.jsonl","derived reference")
        for folder in EVENTS:
            for r in records(f"{folder}/part_{part:05d}.jsonl"):
                tick = stamp(r)
                require(r["role_id"] and r["sensor_id"] and r["usv_id"] and r["frame_id"]>0 and
                        r["truth_ref"]=="DynamicObstacleGroundTruth/records.jsonl" and r["source"]=="scene_annotation_only",
                        "annotation scope "+folder)
                if r["target_id"]:
                    require(ids[r["target_id"]]==r["physical_instance_id"],"derived ID")
                event_count[folder]+=1
                if "mask_ref" in r:
                    observation(r)
                if folder=="MultiViewCorrespondence":
                    obs=r["observations"]
                    require(len({v["usv_id"] for v in obs})==len(obs)>=2, "duplicate observer")
                    for v in obs:
                        observation(v)
                        require(v["target_id"]==r["target_id"] and v["simulation_tick"]==tick and v["visible"], "view conflict")
                    if len(obs)==3:
                        counts["triples"]+=1
                        counts["distinct_triples"]+=int(r["stage"]=="three_distinct_views")
                        score=min(x["visible_pixels"] for x in obs)
                        if score>best.get("score",0):
                            best=dict(score=score,target=r["target_id"],tick=tick,angle=r["maximum_aspect_difference"])
                elif folder=="RoleTasks/SearchCoverage":
                    require(frames[r["usv_id"],r["frame_id"]][2]==r["image_ref"],"search frame")
                    counts["discoveries"]+=len(r["first_seen"])
                    counts["far"]+=len(r["far_visible"])
                    counts["covered_cells"]=r["covered_cells"]
                    counts["cells"]=r["cells"]
                elif folder=="RoleTasks/Identification":
                    counts["clear"]+=int(r["clear"])
                    counts["similar"]+=int(r["similar_visible"]>0)
                elif folder=="RoleTasks/Sequence":
                    require(0<=r["search_tick"]<r["identification_tick"]<r["tracking_tick"]==tick,"sequence order")
                elif folder=="ReappearanceEvents":
                    require(r["prior_visible_tick"]<tick and r["missed_frames"]>0,"invalid return")
                    counts["after_occlusion"]+=int(r["was_occluded"])
                if folder in ("MultiObjectInteraction","DockingEvents","VesselBehavior"):
                    behavior[r["behavior"]]+=1
                    if folder!="VesselBehavior" and len(samples[r["behavior"]])<4:
                        samples[r["behavior"]].append([tick,r["target_id"],r["other_id"],r["berth_id"]])
        for folder in ("ShieldInterceptions","FailureEvaluation"):
            counts[folder]+=sum(1 for _ in records(folder+"/records.jsonl"))
        print(f"{code} {part}/{len(dirs)}  {end} ticks",flush=True)
    for path,n in ends.items():
        require((root/path).stat().st_size==n,"uncommitted bytes "+path)
    require(end==round(rep["elapsedSeconds"]*hz) and (rep["status"]!="Completed" or end==round(cfg["durationSeconds"]*hz)), "duration")
    for boat in rep["usvs"]:
        key=boat["usvId"]
        for name in ("gps","imu","rgb","platform"):
            require(frames_seen[key,"platform_truth" if name=="platform" else name]==boat[name],"counter "+key+" "+name)
    for key in list(roles)+["OVERVIEW"]:
        require(sum(1 for _ in (root/("Overview" if key=="OVERVIEW" else key)/"RGB").glob("*.png"))==frames_seen[key,"rgb"],"RGB files")
    require(sum(1 for _ in root.glob("GroundTruth/Masks/**/*.png"))==counts["masks"],"mask files")
    require(counts["synchronized"]>0 and minimum>0,"identical views")
    require(event_count["LongTermTracking"]==len(ids)*frames_seen[next(k for k,v in roles.items() if v=="target_tracking"),"rgb"]
            and event_count["RoleTasks/SearchCoverage"]==frames_seen[next(k for k,v in roles.items() if v=="environment_search"),"rgb"]
            and event_count["SceneComplexityMetadata"]==1,"derived stream coverage")
    size=sum(p.stat().st_size for p in root.rglob("*") if p.is_file())
    return dict(mission_id=root.name,scenario_id=code,integrity="passed",status=rep["status"],
                completed=rep["status"]=="Completed",seconds=end/hz,requested=cfg["durationSeconds"],ticks=end,
                epoch=rep["epochUtc"],actors=vessels,instance_ids=ids,halts=halts,roles=roles,
                actor_displacement_m={k:round(v,2) for k,v in motion.items()},max_step_m=worst_jump,
                meshes=sorted({v for k,v in loaded}),counts=counts,events=event_count,behavior_samples=behavior,
                sample_ticks=samples,best=best,flags=flags,minimum_view_difference=minimum,bytes=size,
                wall_seconds=seg["wall_seconds"],managed_snapshot_max=max_managed,segments=len(dirs),
                mission_report_sha256=digest(root/"mission_report.json"),
                commits_sha256=[digest(f) for f in dirs],streams=len(ends))


from hmr_storage import paths, arg
if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mission",type=arg("raw",False))
    parser.add_argument("--out",type=arg("experiments",True),required=True)
    args=parser.parse_args()
    root=args.mission.resolve()
    require(not args.out.resolve().is_relative_to(root),"output inside mission")
    args.out.mkdir(exist_ok=False,parents=True)
    try:
        result=review(root)
    except Exception as exc:
        dump(args.out/"quality.json",dict(mission_id=root.name,integrity="failed",error=str(exc)))
        raise
    dump(args.out/"quality.json",result)

