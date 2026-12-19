"""Offline release acceptance. All negative probes operate on memory copies."""
import argparse
from collections import Counter
from copy import deepcopy
from pathlib import Path

from PIL import Image
from benchmark_qa import check_sample, validator
from benchmark_release import audit_paths, digest, dump, inputs_for
from benchmark_split import FILES, verify_groups
from input_policy import field, instant
from research_data import load, ROLES
from stage2_qa import check, read


def leakage_probes(sample):
    results = {}
    t = sample["decision_timestamp"]
    future = "9999-01-01T00:00:00Z"
    source = next(b for b in ("USV_01", "USV_02", "USV_03") if b != sample["usv_id"])

    def rejected(name, row):
        try:
            inputs_for(row, history=True, messages=True)
        except ValueError as error:
            results[name] = dict(rejected=True, reason=str(error))
        else:
            raise ValueError(f"Leakage accepted: {name}")

    inputs_for(sample)
    for name, values in [
        ("current_target_center", {"image_u": .25, "image_v": .5}),
        ("current_recognition", {"class_id": sample["class_id"], "bbox": sample["bbox"]}),
    ]:
        row = deepcopy(sample)
        row["local_observation"][0]["value"].update(values)
        rejected(name, row)
    row = deepcopy(sample)
    row["local_observation"].append(field("gps", sample["usv_id"], future, t, {"trajectory": [0, 1]}))
    rejected("future_trajectory", row)
    row = deepcopy(sample)
    msg = field("p2p", source, t, t, dict(recipient=sample["usv_id"], speed_m_s=1, heading_deg=0))
    row["local_observation"].append(msg)
    check(len(inputs_for(row, messages=True)["inbox"]) == 1, "On-time peer control rejected")
    msg["arrival_timestamp"] = future
    rejected("future_peer_arrival", row)
    row = deepcopy(sample)
    row["local_observation"][0]["source_usv"] = "OVERVIEW"
    rejected("global_camera", row)
    return results


def verify_release(root):
    root = Path(root)
    manifest = read(root / "manifest.json")
    for name, expected in manifest["files"].items():
        path = root / name
        check(path.resolve().is_relative_to(root.resolve()) and digest(path) == expected, f"Changed file: {name}")
    groups = read(root / "reports/splits.json")["groups"]
    counts = verify_groups(groups)
    assigned = {m: g["split"] for g in groups for m in g["missions"]}
    instances = {i: g["split"] for g in groups for i in g["instances"]}
    sync = read(root / "reports/synchronization.json")["missions"]
    checks = {}
    probes = None
    for role in ROLES:
        ds = role.replace("-", "_")
        quality = read(root / ds / "quality.json")
        approved = {m["mission_id"] for m in quality["missions"] if m["status"] == "benchmark_approved"}
        stats = Counter()
        submitted = set()
        schema = validator(ds)
        for split in FILES:
            records = list(load(root, role, split, include_supervision=True))
            observed = list(load(root, ds, split, history=True, messages=True))
            check(len(records) == manifest["samples"][ds][split] == len(observed), "Count mismatch")
            stats[split] = len(records)
            for row, model in zip(records, observed, strict=True):
                check_sample(row, schema)
                check(row["sample_id"] not in submitted, "Duplicate sample")
                submitted.add(row["sample_id"])
                mid = row["mission_id"]
                check(assigned[mid] == split and mid in approved, "Unapproved mission or cross-split leak")
                check(model["path"] == row["local_observation"][
                    len(row.get("ordered_frame_refs", [None]))-1]["value"]["path"], "Wrong camera input")
                check(set(model) == {"path", "role", "frame_id", "usv_id", "timestamp_utc", "inputs",
                                     "history", "inbox"}, "Unexpected model field")
                check(all(instant(r["timestamp_utc"]) < instant(row["decision_timestamp"])
                          for r in model["history"]), "Future or current history")
                if "instance_id" in row:
                    check(instances[row["instance_id"]] == split, "Instance crossed split")
                if ds == "Dataset_R":
                    if probes is None:
                        probes = leakage_probes(row)
                    with Image.open(root / row["image_ref"]) as im, Image.open(root / row["target_crop_ref"]) as crop:
                        check(im.crop(row["bbox"]).tobytes() == crop.tobytes(), "Crop differs from source")
                if ds == "Dataset_T":
                    for ref in row["event_refs"]:
                        event = read(root / ref)
                        check(event["mission_id"] == mid and instant(event["timestamp_utc"]) <=
                              instant(row["decision_timestamp"]), "Future or foreign event")
        checks[ds] = dict(samples=stats, approved_missions=len(approved))
    paths = audit_paths(root)
    check(paths == read(root / "reports/paths.json"), "Path report mismatch")
    return dict(roles=checks, paths=paths, file_hashes_checked=len(manifest["files"]),
                independent_groups=counts, leak_tests=probes or "no eligible R samples",
                missing_splits={ds: [s for s, n in result["samples"].items() if not n]
                                for ds, result in checks.items()},
                rgb_tick_runs=[m for m in sync if m["method"] == "simulation_tick"])


from hmr_storage import paths, arg
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=arg("roles",False))
    parser.add_argument("--report", type=arg("experiments",True))
    args = parser.parse_args()
    result = verify_release(args.release)
    if args.report:
        check(not args.report.resolve().is_relative_to(args.release.resolve()), "Write reports outside frozen data")
        dump(args.report, result)
    print(result)
