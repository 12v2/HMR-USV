"""Publish the role benchmark from closed missions. No writes to raw archives."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from jsonschema.exceptions import ValidationError
from PIL import Image

from benchmark_archive import Mission
from benchmark_qa import (ROOT, validator, check_sample, check_sequence, inspect_rgb,
                          inspect_labels, inspect_handoffs, inspect_discoveries)
from benchmark_split import assign, verify_groups, FILES
from input_policy import inference_view
from research_data import ROLES
from role_samples import BUILDERS
from stage2_qa import check, read, fingerprint

LEVELS = ["recorded", "structurally_valid", "label_validated", "benchmark_approved"]


def dump(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")


def write_lines(path, items):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for item in items:
            stream.write(json.dumps(item, sort_keys=True, allow_nan=False) + "\n")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs_for(row, history=False, messages=False):
    return inference_view(row["local_observation"], row["usv_id"], row["decision_timestamp"],
                          row["mission_id"], history=history, messages=messages)


def load_release(root, ds, split, supervision=False, history=False, messages=False):
    directory = Path(root) / ds
    manifest = read(directory / "manifest.json")
    check(manifest["dataset"] == ds and manifest["protocol"] == 4, "Invalid benchmark release")
    file = directory / FILES[split]
    check(digest(file) == manifest["sha256"][file.name], "Changed split file")
    schema = validator(ds)
    with file.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            check(row["split"] == split and row["dataset"] == ds, "Split or role mismatch")
            check_sample(row, schema)
            yield row if supervision else inputs_for(row, history, messages)


def candidates(roots, policy):
    missions, excluded = [], {}
    for root in roots:
        check(root.is_dir(), f"Missing raw directory {root}")
        for directory in sorted(root.glob("Mission_*")):
            if not directory.is_dir():
                continue
            review = directory / "quality_review.json"
            q = read(review) if review.is_file() else {}
            native = (directory / "TargetTrajectories/rgb_poses.jsonl").exists()
            if not (directory / "mission_report.json").exists() or not (directory / "search_layout.json").exists():
                excluded[directory.name] = "missing closed search archive"
                continue
            if q.get("status") == "approved_for_dataset":
                check(q.get("version") == 3 and q.get("mission_id") == directory.name
                      and fingerprint(directory) == q["sha256"], "Changed previously approved raw archive")
            elif not native or q.get("status") not in LEVELS[:3] or q.get("reason"):
                excluded[directory.name] = "prior review: " + q.get("status", "unreviewed")
                continue
            m = Mission(directory, policy)
            if m.report["status"] != "Completed" or not m.instances:
                excluded[m.name] = "incomplete or missing physical instance IDs"
                continue
            check(m.report["missionId"] == m.name and len(m.instances) == m.search["targetCount"]
                  and set(m.instances) == {r["id"] for r in m.layout["objects"] if r["kind"] == "target"},
                  "Object or mission identity mismatch")
            check({b["role"] for b in m.config["usvs"]} == set(ROLES.values()), "Wrong mission roles")
            check(len({(b["camera"]["width"], b["camera"]["height"], b["camera"]["verticalFovDeg"],
                        b["camera"]["hz"]) for b in m.config["usvs"]}) == 3, "Expected three camera profiles")
            check(m.search["seed"] in (0, m.seed), "Layout seed mismatch")
            m.fingerprint = q.get("sha256") if q["status"] == "approved_for_dataset" else fingerprint(directory)
            missions.append(m)
    return sorted(missions, key=lambda m: m.name), excluded


def evidence(m, out):
    directory = out / "evidence" / m.name
    directory.mkdir(parents=True)
    config = dict(m.config)
    config.pop("collectionRoot", None)
    dump(directory / "provenance.json",
         dict(mission_id=m.name, archive_sha256=m.fingerprint, research=m.research,
              config=config, seed=m.seed, layout=m.layout, environment=m.environment,
              instances=m.instances, project_sha256=m.hashes,
              calibration_ref=f"evidence/{m.name}/calibration.jsonl",
              sync_ref=f"evidence/{m.name}/sync.jsonl"))
    write_lines(directory / "trajectory.jsonl", m.trajectory)
    write_lines(directory / "calibration.jsonl", m.cameras.values())
    write_lines(directory / "sync.jsonl", m.sync)
    for i, e in enumerate(m.events):
        dump(directory / "events" / f"{i}.json", dict(e, mission_id=m.name, source_type="ground_truth",
                                                     allowed_for_inference=False))
    # Masks stay in the source archive. The release preserves a key and a digest instead of a dangling path.
    def annotations():
        for label in m.visibility:
            row = dict(label)
            mask = row.pop("mask")
            if mask:
                expected = f"GroundTruth/Masks/{row['observer_usv_id']}/{int(row['frame_id']):06d}_{row['target_id']}.png"
                check(mask == expected, "Unexpected archive mask path")
                row["raw_mask_sha256"] = digest(m.path / mask) if (m.path / mask).is_file() else None
            row.update(allowed_for_inference=False, source_type="ground_truth")
            yield row
    write_lines(directory / "visibility.jsonl", annotations())


def review_role(m, ds, out, schema, approvals):
    boat = next(b for b in m.config["usvs"] if b["role"] == ROLES[ds.replace("_", "-")])
    usv = boat["id"]
    stats = dict(mission_id=m.name, usv_id=usv, split=m.split, status="recorded", samples=0)
    try:
        hashes = inspect_rgb(m, usv, stats)
        stats["status"] = "structurally_valid"
        inspect_labels(m, usv, stats)
        if ds == "Dataset_S":
            inspect_discoveries(m)
        if ds == "Dataset_T":
            stats["mission_associations"] = inspect_handoffs(m)
        samples = list(BUILDERS[ds](m, boat, out))
        check(samples, "No eligible synchronized role samples")
        for row in samples:
            check_sample(row, schema)
            if ds == "Dataset_T":
                check_sequence(row, m, usv)
            elif ds == "Dataset_R":
                with Image.open(out / row["target_crop_ref"]) as crop:
                    x0, y0, x1, y1 = row["bbox"]
                    crop.load()
                    check(crop.size == (x1-x0, y1-y0), "Wrong crop extent")
        stats.update(status="label_validated", samples=len(samples))
        if ds == "Dataset_R":
            stats["visual_quality"] = Counter(r["annotation_quality"] for r in samples)
            stats["class_counts"] = Counter(r["class_id"] for r in samples)
        elif ds == "Dataset_S":
            stats["discoveries"] = Counter(e["event"] for r in samples for e in r["discovery_event"])
        else:
            stats["forecast_labels"] = sum(r["forecast"] is not None for r in samples)
            stats["tracks"] = len({r["track_id"] for r in samples})
        if ds in approvals:
            stats["status"] = "benchmark_approved"
            return stats, samples, hashes
    except (ValueError, TypeError, OSError, KeyError, IndexError, ValidationError) as error:
        stats["reason"] = str(error)[:350]
    return stats, [], {}


def references(row):
    yield row["provenance_ref"]
    yield row["ground_truth_ref"]
    for key in ("image_ref", "target_crop_ref", "trajectory_ref"):
        if key in row:
            yield row[key]
    yield from row.get("ordered_frame_refs", [])
    yield from row.get("event_refs", [])
    for item in row["local_observation"]:
        if item["source_sensor"] == "rgb":
            yield item["value"]["path"]


def audit_paths(out):
    checked, unique, samples = 0, set(), 0

    def resolve(ref):
        nonlocal checked
        checked += 1
        if ref in unique:
            return
        path = out / ref
        check(not Path(ref).is_absolute() and path.resolve().is_relative_to(out.resolve())
              and path.is_file(), f"Broken release reference: {ref}")
        unique.add(ref)

    for provenance in (out / "evidence").glob("*/provenance.json"):
        item = read(provenance)
        resolve(item["calibration_ref"])
        resolve(item["sync_ref"])
    for ds in BUILDERS:
        for split in FILES:
            for row in load_release(out, ds, split, supervision=True):
                samples += 1
                for ref in references(row):
                    resolve(ref)
    return dict(samples=samples, references=checked, unique_files=len(unique), invalid=0)


def copy_media(m, out, samples, hashes, image_splits):
    repeats = 0
    images = {ref for row in samples for ref in references(row) if ref.startswith("media/")}
    for ref in sorted(images):
        sha = hashes[ref]
        if sha in image_splits:
            check(image_splits[sha] == m.split, "Identical decoded RGB image across splits")
            repeats += 1
        image_splits[sha] = m.split
        dest = out / ref
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(m.path / Path(ref).relative_to("media", m.name), dest)
    return repeats


def release(roots, destination, policy_path, approvals):
    roots = [Path(p).resolve() for p in roots]
    destination = Path(destination).resolve()
    check(not destination.exists(), "Choose a new release directory. Published datasets are immutable.")
    check(all(not destination.is_relative_to(root) for root in roots), "Release must be outside raw archives")
    policy = read(policy_path)
    check(policy["protocol"] == 4 and policy["max_sync_error_ms"] >= 0, "Invalid benchmark policy")
    missions, excluded = candidates(roots, policy)
    groups = assign(missions, policy)
    counts = verify_groups(groups)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent, prefix=".hmr-staging-") as temporary:
        out = Path(temporary) / "RoleDatasets"
        out.mkdir()
        schemas = {ds: validator(ds) for ds in BUILDERS}
        splits = {ds: {split: [] for split in FILES} for ds in BUILDERS}
        reviews = {ds: [] for ds in BUILDERS}
        sync, domains, image_splits = [], [], {}
        for m in missions:
            m.read_streams()
            evidence(m, out)
            valid = [r for r in m.sync if r["synchronization_status"] == "valid"]
            sync.append(dict(mission_id=m.name, seed=m.seed, method=m.sync[0]["matching_method"] if m.sync else None,
                             pairs=len(m.sync), valid=len(valid), invalid=len(m.sync)-len(valid),
                             max_error_ms=max((r["matching_error"] for r in valid), default=None),
                             detail=f"evidence/{m.name}/sync.jsonl"))
            domains.append(dict(mission_id=m.name, split=m.split, domain=m.research["domain"],
                                sunIntensity=float(m.environment["sun_intensity"]),
                                waveWeight=float(m.environment["crest_fft_weight"])))
            for ds in BUILDERS:
                stats, samples, hashes = review_role(m, ds, out, schemas[ds], approvals)
                stats["repeated_decoded_media"] = copy_media(m, out, samples, hashes, image_splits)
                reviews[ds].append(stats)
                splits[ds][m.split].extend(samples)
                print(m.name[:26], ds, stats["status"], len(samples), stats.get("reason", ""), flush=True)
            check(fingerprint(m.path) == m.fingerprint, "Raw archive changed during review")
        dump(out / "reports" / "synchronization.json",
             dict(max_allowed_error_ms=policy["max_sync_error_ms"], interpolation=False, missions=sync))
        dump(out / "reports" / "ood.json", dict(declared=policy["ood"], missions=domains,
             unseen_in_id=True, ood_groups=counts["ood_test"]))
        dump(out / "reports" / "splits.json", dict(groups=groups, group_counts=counts,
             excluded=excluded, cross_split_conflicts=0, unique_decoded_images=len(image_splits)))
        dump(out / "policy.json", policy)
        summary = {}
        for ds, records in splits.items():
            directory = out / ds
            directory.mkdir()
            shutil.copyfile(ROOT / "Schemas" / (ds + ".schema.json"), directory / "schema.json")
            for split, samples in records.items():
                write_lines(directory / FILES[split], samples)
            sizes = {s: len(items) for s, items in records.items()}
            summary[ds] = sizes
            missing = [s for s in FILES if not sizes[s]]
            dump(directory / "quality.json", dict(dataset=ds, levels=LEVELS, missions=reviews[ds],
                 status_counts=Counter(r["status"] for r in reviews[ds]), empty_splits=missing,
                 exposure_policy=policy["exposure"]))
            dump(directory / "manifest.json", dict(dataset=ds, protocol=4, counts=sizes,
                 role=ROLES[ds.replace("_", "-")], empty_splits=missing,
                 status="insufficient_data" if missing else "nonempty", path_base="RoleDatasets",
                 sha256={name: digest(directory / name) for name in [*FILES.values(), "schema.json", "quality.json"]}))
            example = next((x for split in ("test", "train", "validation", "ood_test")
                            for x in records[split]), None)
            if example:
                write_lines(out / "examples" / (ds + ".jsonl"), [example])
        dump(out / "reports" / "paths.json", audit_paths(out))
        dump(out / "manifest.json", dict(protocol=4, samples=summary, policy_sha256=digest(out / "policy.json"),
             files={p.relative_to(out).as_posix(): digest(p) for p in sorted(out.rglob("*")) if p.is_file()}))
        out.rename(destination)
    return summary


from hmr_storage import paths, arg
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=arg("roles",True))
    parser.add_argument("--raw", type=arg("raw",False), nargs="+", required=True)
    parser.add_argument("--policy", type=Path, default=ROOT / "Configs/benchmark.json")
    parser.add_argument("--approve", nargs="+", choices=list(BUILDERS), default=[])
    args = parser.parse_args()
    print(json.dumps(release(args.raw, args.destination, args.policy, set(args.approve)), indent=2))
