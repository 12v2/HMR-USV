"""Build evidence for a completed V1.2 integrity check. No updates to the mission."""
import argparse
import csv
import json
import os
from pathlib import Path
from maritime_review import digest, read, dump, require


def records(path):
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            yield json.loads(line)


def chains(root):
    roles = {b["role"]:b["id"] for b in read(root/"mission_config.json")["usvs"]}
    flow = [("environment_search","search_tick"),("target_recognition","identification_tick"),
            ("target_tracking","tracking_tick")]
    events = [e for f in sorted((root/"RoleTasks/Sequence").glob("part_*.jsonl")) for e in records(f)]
    requested = {(e["target_id"],roles[role],e[field]) for e in events for role,field in flow}
    frames = {}
    for a in records(root/"TargetAnnotations/instances.jsonl"):
        k = a["target_id"],a["usv_id"],a["simulation_tick"]
        if k in requested:
            require(k not in frames and a["target_visible"] and a["mission_id"]==root.name and
                    a["scope"]=="annotation_only" and a["sensor_id"]=="rgb" and
                    (root/a["image_ref"]).is_file() and (root/a["mask_ref"]).is_file(),"chain frame")
            frames[k] = a
    require(set(frames)==requested,"missing evidence")
    for e in events:
        evidence=[]
        for role,field in flow:
            a=frames[e["target_id"],roles[role],e[field]]
            require(a["instance_id"]==e["physical_instance_id"] and a["role_id"]==role and
                    a["scenario_id"]==e["scenario_id"],"broken association")
            if field=="identification_tick":
                require(a["visible_pixels"]>=100 and a["visible_ratio"]>=.8-1e-6 and not a["truncated"],"weak recognition reference")
            row={k:a[k] for k in ("mission_id","scenario_id","usv_id","role_id","sensor_id","frame_id","timestamp_utc",
                  "simulation_tick","target_id","instance_id","image_ref","mask_ref","visible_pixels","visual_class")}
            row.update(camera_ref="GroundTruth/cameras.csv",label_ref="TargetAnnotations/instances.jsonl",
                       truth_ref="DynamicObstacleGroundTruth/records.jsonl")
            evidence.append(row)
        require(e["search_tick"]<e["identification_tick"]<e["tracking_tick"],"reverse sequence")
        yield dict(e,observations=evidence,scope="annotation_only",allowed_for_inference=False)


def inventory(root, out):
    count=0
    total=0
    with (out/"raw.sha256").open("x",encoding="utf-8",newline="\n") as manifest:
        for folder,subdirs,names in os.walk(root):
            subdirs.sort()
            for name in sorted(names):
                p=Path(folder)/name
                if p.suffix.lower()==".json":
                    read(p)
                elif p.suffix.lower()==".jsonl":
                    for item in records(p):
                        require(isinstance(item,dict),"invalid object "+str(p))
                elif p.suffix.lower()==".csv":
                    with p.open(encoding="utf-8-sig",newline="") as f:
                        rows=csv.reader(f,strict=True)
                        head=next(rows,[])
                        for r in rows:
                            require(len(r)==len(head),"column count "+str(p))
                require(not name.endswith(".partial"),"uncommitted file")
                manifest.write(digest(p)+"  "+p.relative_to(root).as_posix()+"\n")
                count+=1
                total+=p.stat().st_size
    return count,total


def build(root,qa,out,*,published_at=None):
    root=root.resolve()
    check=read(qa)
    require(not out.resolve().is_relative_to(root),"output inside source")
    require(check["mission_id"]==root.name and check["integrity"]=="passed" and
            check["mission_report_sha256"]==digest(root/"mission_report.json"),"not reviewed")
    out.mkdir(parents=True,exist_ok=False)
    # A staging directory can be on another drive. Resolve relative paths at the final location.
    relative=Path(os.path.relpath(root,published_at or out)).as_posix()
    # The evidence files resolve relative to the selected raw mission, never to a global latest link.
    sequences=list(chains(root))
    require(len(sequences)==check["events"].get("RoleTasks/Sequence",0),"missing sequences")
    with (out/"role_chains.jsonl").open("x",encoding="utf-8") as f:
        for e in sequences:
            f.write(json.dumps(e,ensure_ascii=False,allow_nan=False)+"\n")
    n,size=inventory(root,out)
    require(size==check["bytes"],"raw directory changed")
    last={}
    for state in records(root/"NavigationLogs/state.jsonl"):
        last[state["usv_id"]]=state["state"]
    check.update(raw_ref=relative,raw_files=n,
                 final_navigation=last,raw_manifest_sha256=digest(out/"raw.sha256"),
                 role_chains_sha256=digest(out/"role_chains.jsonl"))
    dump(out/"quality.json",check)
    return n


from hmr_storage import paths, arg
if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mission",type=arg("raw",False))
    cli.add_argument("quality",type=arg("experiments",False))
    cli.add_argument("out",type=arg("datasets",True))
    args=cli.parse_args()
    print(args.mission.name,build(args.mission,args.quality,args.out))

