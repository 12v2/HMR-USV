"""Offline, one closed Role14 mission at a time. Never write into the archive."""
import argparse
from collections import Counter, defaultdict
import json
import math
import os
from pathlib import Path
import sys
import numpy as np
from PIL import Image
from role14_access import Archive, trusted_file
from role14_build import inspect
from role14_review import Review, RULES, key, schema, FIELDS, EXTRA
from jsonschema import validate
from hmr_storage import paths

V13 = Path(__file__).resolve().parent / "MaritimeV13"
sys.path.insert(0, str(V13))
import events
from common import KEYS, check, create, ident, pack, parts, protect, read, records, save, sha
from features import analyze
from frames import deg, delta, mark, note, summary
from selection import select
from role14_semantics import Diagnostics

ROLES = ("environment_search", "target_recognition", "target_tracking")
PROMPTS = {
    ROLES[0]: ["first_in_view", "already_visible", "multiple_contacts", "no_visible_contact"],
    ROLES[1]: ["identifiable", "partial_evidence", "abstain", "non_target"],
    ROLES[2]: ["acquired", "continuous", "occluded", "lost", "reappeared", "identity_uncertain"]
}
HIGHLIGHTS = {"REPORT_CANDIDATE","REDISCOVERED","REQUEST_TRACKING","ACQUIRE_TARGET",
              "TEMPORARILY_LOST","REACQUIRE","TRACK_FAILED","FAILED"}


def mask_check(a, rgb, x):
    """Match visible channel to half-open boxes. Compare mirrored boundaries as an orientation alarm."""
    if not x["mask_ref"]:
        check(not x["projected_pixels"] and not x["target_visible"], "missing mask")
        return None
    with Image.open(trusted_file(a.p, x["mask_ref"])) as im:
        g = im.getchannel("G")
        check(g.histogram()[255] == x["visible_pixels"] and
              im.getchannel("R").histogram()[255] == x["projected_pixels"], "mask area")
        check(list(g.getbbox() or []) == (x["bbox_xyxy"] or []), "mask box")
        b = np.asarray(g)
        y, z = np.nonzero((b[1:,1:] != b[1:,:-1]) | (b[1:,1:] != b[:-1,1:]))
        if len(y) < 20:
            return None
        def strength(r):
            c = rgb[r,z+1].astype(np.int16)
            return float(np.maximum(abs(c-rgb[r,z]), abs(c-rgb[r-1,z+1])).max(axis=1).mean())
        return strength(y+1), strength(len(b)-1-y)


def frame(a, u, i, prev, rules, source, coverage, orientation, diagnostics):
    row, cam = a.sensors[u,"rgb"][i-1], a.cam[u,i]
    tick = int(row["simulation_tick"])
    labels = a.labels[u,i]
    visible = sorted(o for o,l in labels.items() if l["target_visible"])
    size = int(cam["width"]), int(cam["height"])
    thumb, attrs = analyze(a.image(u,i), size, [labels[o]["bbox_xyxy"] for o in visible], rules)
    thumb = thumb.astype(np.int16)
    role = a.mapping[u]
    ref = source + "/" + next(iter(labels.values()))["image_ref"]
    f = dict(mission_id=a.mid, scenario_id=a.sc, group="Role14", usv_id=u, role_id=role, sensor_id="rgb",
             simulation_tick=tick, frame_id=i, timestamp_utc=row["timestamp_utc"], image_ref=ref,
             sequence_id=ident(a.mid,u), frame_uid=ident(a.mid,u,i), visible=visible, labels=labels,
             tags={}, reasons={}, event_ids=[], calibration=dict(cam,width=size[0],height=size[1]),
             attributes=attrs, thumb=thumb, adjacent_mad=delta(thumb,prev["thumb"]) if prev else None,
             scope="annotation_only", allowed_for_inference=False,
             task_evidence=[{k:e.get(k) for k in ("event_id","event_type","simulation_tick","rgb_tick","correlation_id")}
                            for e in a.port_events.get((u,i),[])])
    if role == ROLES[0]:
        c = coverage[u,tick]
        check((c["mission_id"],c["frame_id"],c["timestamp_utc"]) == (a.mid,i,f["timestamp_utc"]), "coverage")
        f["coverage"] = {k:c[k] for k in ("new_cells","covered_cells","cells","first_seen","camera_yaw_deg")}
    if prev:
        check(tick-prev["simulation_tick"] == 50/a.boats[u]["camera"]["hz"], "non-contiguous RGB")
    scores = []
    with Image.open(a.image(u,i)) as im:
        rgb = np.asarray(im.convert("RGB"))
    for oid, l in labels.items():
        check(l["scope"]=="annotation_only" and l["source"]=="unity_geometry" and l["sensor_id"]=="rgb", "source")
        strength = mask_check(a,rgb,l)
        if strength:
            scores.append(strength)
        l["review_key"] = "image/" + key(l)
        diagnostics.label(l, RULES, rules["min_partial_occlusion"])
        l["velocity_mps"] = math.hypot(l["velocity"]["x"],l["velocity"]["z"])
        l["distance_band"] = "far" if l["distance_m"]>=rules["far_m"] else "near" if l["distance_m"]<rules["near_m"] else "middle"
        b = l["bbox_xyxy"]
        if l["state"]=="full":
            mark(f,"K08",oid)
        if not b:
            continue
        if l["clear"]:
            mark(f,"K02",oid)
        if l["distance_band"]=="far" and l["visible_pixels"]<=math.prod(size)*rules["small_area_fraction"]:
            mark(f,"K03",oid)
        if l["distance_band"]=="near":
            mark(f,"K04",oid)
        if l["state"]=="partial":
            mark(f,"K07",oid)
        if prev and oid in prev["visible"]:
            old = prev["labels"][oid]
            dt = (tick-prev["simulation_tick"])/50
            l["turn_rate_deg_s"] = deg(l["heading_deg"],old["heading_deg"])/dt
            l["speed_change_mps2"] = (l["velocity_mps"]-old["velocity_mps"])/dt
            if l["velocity_mps"]>=rules["min_turn_speed"] and l["turn_rate_deg_s"]>=rules["yaw_rate_deg_s"]:
                mark(f,"K05",oid)
            if abs(l["speed_change_mps2"])>=rules["tangential_accel"]:
                mark(f,"K06",oid)
    if scores:
        orientation[u].append(np.mean(scores, axis=0).tolist())
    if a.scene["difficulty"] in ("Hard","Extreme") or len(a.scene["pieces"])>=rules["dense_static"] or len(labels)>=rules["dense_traffic"]:
        mark(f,"K12")
    if a.scene["visibilityMeters"]<=rules["low_visibility_m"]:
        mark(f,"K13")
    if attrs["glint_score"]>=rules["glint_fraction"] and attrs["valid_band_px"]>1000:
        mark(f,"K14")
    return f


def write_rows(path, items):
    with create(path) as stream:
        for r in items:
            stream.write(pack(r)+"\n")


EVIDENCE = {
    ROLES[0]: {"new_sector":"新区域出现目标", "group":"多船聚集", "distant":"远处轮廓", "blind":"搜索盲区"},
    ROLES[1]: {"hull":"船体轮廓", "equipment":"甲板设备", "superstructure":"上层建筑", "confusable":"相似船型难区分"},
    ROLES[2]: {"motion":"位置连续变化", "turn":"航向变化", "gap":"可见性中断", "reid":"遮挡前后外形一致"}
}


def prepare_review(a,frames):
    """Join mask diagnostics and select one candidate per acquisition condition."""
    bins = {}
    for f in frames:
        for oid,l in f["labels"].items():
            l["priority_review"] = False
            if not f["keyframe"] or not l["target_visible"]:
                continue
            angle = int(l["aspect_deg"]%360//45)*45
            k = f["usv_id"],oid,l["distance_band"],angle
            score = (not l["truncated"],l["clear"],l["visible_pixels"],-f["frame_id"])
            if k not in bins or score>bins[k][0]:
                bins[k] = score,f,l
    queue = []
    for (_,oid,band,angle),(_,f,l) in sorted(bins.items()):
        l["priority_review"] = True
        queue.append(dict(**{k:f[k] for k in ("mission_id","scenario_id","usv_id","role_id","sensor_id","frame_id",
            "timestamp_utc","simulation_tick","image_ref","frame_uid")},target_id=oid,instance_id=l["instance_id"],
            review_key=l["review_key"],aspect_bin_start_deg=angle,distance_band=band,asset=l["asset"],
            mesh_hash=l["mesh_hash"],visual_class=l["visual_class"],semantic=l["semantic"],
            state=l["state"],recognizability=l["recognizability"],visible_pixels=l["visible_pixels"],
            truncated=l["truncated"],annotation_status="pending",allowed_for_inference=False))
    return queue


def build(mission, version):
    a = Archive(mission)
    check(a.hz==50 and a.new and a.settings.get("portTask"), "expected Role14 portTask at 50 Hz")
    inspect(a)
    diagnostics = Diagnostics(a.p)
    root = paths()
    source = a.p.relative_to(root.raw).as_posix()
    rules = read(V13/"rules.json")
    rules["clear_pixels"] = max(rules["clear_pixels"], RULES["clear_pixels"])
    cov = {(x["usv_id"],x["simulation_tick"]):x for x in parts(a.p/"RoleTasks/SearchCoverage")}
    tracks, lookup, scores, ev = {}, {}, defaultdict(list), []
    for u in sorted(a.mapping):
        seq = tracks[u] = []
        for i in range(1,len(a.sensors[u,"rgb"])+1):
            f = frame(a,u,i,seq[-1] if seq else None,rules,source,cov,scores,diagnostics)
            lookup[u,f["simulation_tick"]] = f
            seq.append(f)
        check(len(seq)>=2 and seq[0]["simulation_tick"]==0,"need a sequence")
        events.single(seq,sorted(seq[0]["labels"]),ev)
        # Quarantine systematic vertical inversion, never auto-flip archived RGB.
        result = scores[u]
        check(len(result)<5 or sum(y>x for x,y in result)<.8*len(result), "suspected upside-down RGB "+u)
    tracker = next(u for u in tracks if a.mapping[u]==ROLES[2])
    # V1.3 uses USV_03 as the sampling clock for ground track intersections.
    # Swap only the ordered input sequences for this call, retaining physical IDs in every frame.
    interaction_tracks = tracks.copy()
    interaction_tracks["USV_03"],interaction_tracks[tracker] = tracks[tracker],tracks["USV_03"]
    events.interactions(a.p,interaction_tracks,ev,rules)
    links = events.views(a.p,tracks,lookup,ev)
    check(len({e["event_id"] for e in ev})==len(ev),"event collision")
    for seq in tracks.values():
        select(seq,rules)
        last = None
        for f in seq:
            high = sorted({x["event_type"] for x in f["task_evidence"]} & HIGHLIGHTS)
            if high and high!=last:
                f["keyframe"] = True
                f["selection_class"] = "anchor"
                f["selection"].append("task_transition")
            last = high
    frames = sorted(lookup.values(),key=lambda f:(f["simulation_tick"],f["usv_id"]))
    keys = [f for f in frames if f["keyframe"]]
    from hmr_storage import safe_join
    out = safe_join(root.datasets/"Role14"/"Keyframes"/a.mid,version)
    queue = prepare_review(a,frames)
    annotation = diagnostics.metadata()
    protect(root.raw,out)
    write_rows(out/'review_queue.jsonl',queue)
    write_rows(out/"frames.jsonl",frames)
    write_rows(out/"keyframes.jsonl",keys)
    write_rows(out/"events.jsonl",sorted(ev,key=lambda e:(e["start_tick"],e["event_id"])))
    write_rows(out/"multiview.jsonl",(dict(mission_id=a.mid,target_id=o,simulation_tick=ms[0]["simulation_tick"],
               frame_refs=[summary(f) for f in ms],event_id=e,max_angle_deg=angle,allowed_for_inference=False)
               for ms,o,angle,e in links))
    summary_data = dict(annotation=annotation,mission_id=a.mid,scenario_id=a.sc,source=source,frames=len(frames),keyframes=len(keys),
        by_role=Counter(f["role_id"] for f in keys),tag_counts=Counter(t for f in keys for t in f["tags"]),
        event_counts=Counter(e["event_type"] for e in ev),same_tick_groups=len(links),
        reviewable=sum(len(f["visible"])+len(f["tags"].get("K08",[])) for f in keys),
        orientation={u:dict(measured=len(v),mirror_wins=sum(y>x for x,y in v)) for u,v in scores.items()},
        priority_reviews=len(queue),annotation_status="pending",allowed_for_inference=False,rules=rules,quality_rules=RULES,
        role_assignment=a.mapping,clock_hz=50,refs="image_ref relative to raw, nested label references relative to mission",
        labels="TargetAnnotations/instances.jsonl",pose="TargetTrajectories/rgb_poses.jsonl",camera="GroundTruth/cameras.csv",
        checksum={f.name:sha(f) for f in out.glob("*.jsonl")})
    save(out/"manifest.json",summary_data)
    render(out,frames,summary_data)
    print(out)
    print(pack({k:summary_data[k] for k in ("frames","keyframes","by_role","reviewable","tag_counts","same_tick_groups","orientation")}))
    return out


def render(out, frames, meta):
    # Only references, never baked labels or modified pixels.
    data = []
    for f in frames:
        row = {k:f[k] for k in ("frame_uid","frame_id","simulation_tick","timestamp_utc","usv_id","role_id","tags",
                                  "selection","image_ref","task_evidence","keyframe","event_ids")}
        row["size"] = [f["calibration"][k] for k in ("width","height")]
        row["targets"] = [{k:l[k] for k in ("target_id","review_key","visual_class","bbox_xyxy","mask_ref","state",
                           "truncated","visible_pixels","distance_m","occlusion_ratio","clear","velocity_mps","water_audit","priority_review","semantic","recognizability")}
                          for l in f["labels"].values()]
        data.append(row)
    tags = dict(KEYS,K07="画面内额外遮挡",K08="画面内完全遮挡",K09="连续遮挡后可见",K01="本艇首次可见",K02="清晰候选",K11="多艇同刻可见",K15="间隔后再次可见")
    payload = dict(raw=Path(os.path.relpath(paths().raw,out)).as_posix()+"/", source=meta["source"],
                   mid=meta["mission_id"], sc=meta["scenario_id"], frames=data, tags=tags,
                   digest=meta["checksum"]["frames.jsonl"], prompts=PROMPTS, evidence=EVIDENCE, attributes=FIELDS+EXTRA)
    page = Path(__file__).with_suffix(".html").read_text(encoding="utf-8-sig")
    with create(out/"Review.html") as stream:
        stream.write(page.replace("__PAYLOAD__",pack(payload).replace("<","\\u003c")))


def import_notes(out, file, apply=False):
    """Validate the entire offline batch before appending any human votes."""
    root = paths()
    out = Path(out).resolve()
    check(out.is_relative_to((root.datasets/"Role14"/"Keyframes").resolve()), "choose a derived edition")
    meta = read(out/"manifest.json")
    digest = sha(out/"frames.jsonl")
    doc = read(file)
    check(doc["mission_id"]==meta["mission_id"] and doc["digest"]==digest==meta["checksum"]["frames.jsonl"],"wrong mission/version")
    valid = {l["review_key"]: (f,l) for f in records(out/"frames.jsonl") for l in f["labels"].values() if l["state"]!="no_projection"}
    seen, batch = set(), []
    for item in doc["items"]:
        k, vote = item["key"],item["vote"]
        check(k in valid and k not in seen,"unknown/duplicate review")
        f,l = valid[k]
        seen.add(k)
        evidence = item.get("evidence")
        check(evidence is None or evidence in [*EVIDENCE[f["role_id"]],"insufficient"],"wrong role evidence")
        if meta.get("priority_reviews") is not None:
            check(evidence is not None,"missing evidence")
        if "annotation" in meta:
            check(l["state"] not in ("water_only","no_projection") and
                  (l["target_visible"] or l["state"]=="full"),"unresolved invisibility")
            check(vote.get("observed_class","").strip().lower() not in
                  {x["visual_class"].lower() for x in f["labels"].values() if "proxy" in x["visual_class"]},
                  "asset proxy cannot be a human class")
        validate(vote,schema("image"))
        check(set(vote["visible_attributes"])<=set(FIELDS+EXTRA),"attributes")
        check(item["judgment"] in PROMPTS[f["role_id"]]+["uncertain"],"role")
        check(vote["semantic_review_status"] in ("approved","needs_correction","ambiguous","rejected"),"review status")
        if vote["semantic_review_status"]=="approved":
            check(vote["annotation_correct"]=="yes" and vote["recognizability"]!="unreviewed" and
                  (vote["recognizability"]=="fully_occluded")== (l["state"]=="full"),"inconsistent approval")
            check(vote["recognizability"]!="out_of_view","no projection")
            if vote["recognizability"] in ("fully_occluded","insufficient_evidence"):
                check(not vote["observed_class"] and not vote["visible_attributes"],"unobservable attributes")
        batch.append(dict(**summary(f),target_id=l["target_id"],instance_id=l["instance_id"],event_ids=f["event_ids"],
                          edition=out.name,frames_sha256=digest,review_key=k,role_judgment=item["judgment"],evidence=evidence,vote=vote,source="human_review",allowed_for_inference=False))
    check(batch,"empty import")
    folder = root.annotations/"Role14"/meta["mission_id"]
    name = folder/("reviews-"+ident(digest,batch)+".jsonl")
    write_rows(name,batch)
    if apply:
        review = Review()
        for row in batch:
            review.change(row["review_key"],row["vote"])
    print(name)


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder",type=Path,help="mission directory or derived directory for --import-notes")
    parser.add_argument("--version",default="v1")
    parser.add_argument("--import-notes",type=Path)
    parser.add_argument("--apply",action="store_true",help="also append votes to Role14 review history")
    args = parser.parse_args()
    if args.import_notes:
        import_notes(args.folder,args.import_notes,args.apply)
    else:
        build(args.folder,args.version)

