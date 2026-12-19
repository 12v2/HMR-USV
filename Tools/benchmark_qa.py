"""Independent role checks for a closed raw archive and its derived samples."""
from collections import Counter, defaultdict
from contextlib import redirect_stdout
import hashlib
import io
import json
import math
from pathlib import Path

from PIL import Image
import numpy as np
from jsonschema import Draft202012Validator

from input_policy import check_prediction, instant, validate_inputs
from role_samples import bounds, visibility, rgb_path
from stage2_qa import check
from verify_mission import verify

ROOT = Path(__file__).resolve().parents[1]


def validator(ds):
    schema = json.loads((ROOT / "Schemas" / (ds + ".schema.json")).read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def image_digest(image, exposure):
    image.load()
    check(image.mode == "RGB", "Expected RGB")
    histogram = image.convert("L").histogram()
    dark = sum(histogram[:exposure["near_black"] + 1])
    bright = sum(histogram[exposure["near_white"]:])
    pixels = image.width * image.height
    check(max(dark, bright) / pixels < exposure["max_clipped_fraction"], "Black or overexposed frame")
    check(max(hi-lo for lo, hi in image.getextrema()) > 3, "Blank frame")
    return hashlib.sha256(image.tobytes()).hexdigest()


def inspect_rgb(m, boat, stats):
    with redirect_stdout(io.StringIO()):
        verify(m.path.parent, m.name, only_boat=boat)
    hashes = {}
    stats.update(decoded=0, duplicate_frames=0, invalid_sync_frames=0, mask_checks=0)
    seen = set()
    for f in m.frames[boat]:
        key = boat, f["frame_id"]
        check(f["scenario_id"] == m.research["scenarioId"] and f["sensor_id"] == "rgb", "RGB source mismatch")
        size = int(f["width_px"]), int(f["height_px"])
        c = m.cameras[key]
        check(c["timestamp_utc"] == f["timestamp_utc"] and c["mission_id"] == m.name
              and c["scenario_id"] == f["scenario_id"] and c["sensor_id"] == "rgb"
              and (int(c["width"]), int(c["height"])) == size, "Calibration mismatch")
        check(all(math.isfinite(float(c[k])) for k in list(c)[6:]) and
              min(float(c["fx"]), float(c["fy"])) > 0, "Invalid intrinsics")
        with Image.open(m.path / boat / "RGB" / f["file"]) as im:
            check(im.size == size and im.format == "PNG", "Invalid PNG dimensions")
            digest = image_digest(im, m.policy["exposure"])
        stats["decoded"] += 1
        stats["duplicate_frames"] += int(digest in seen)
        seen.add(digest)
        hashes[rgb_path(m.name, boat, f)] = digest
        stats["invalid_sync_frames"] += int(key in m.invalid)
    check(len(seen) > 1 or len(hashes) == 1, "All RGB frames are identical")
    for sensor in ("gps", "imu"):
        for s in m.sensors[boat, sensor][1]:
            check(s["source"] == "SIM_" + sensor.upper() and s["sensor_id"] == sensor
                  and s["scenario_id"] == m.research["scenarioId"], "Unexpected sensor source")
    return hashes


def check_visibility(root, row, size):
    reference = int(row["reference_pixels"])
    n = int(row["visible_pixels"])
    check(0 <= n <= reference and row["target_visible"] == str(int(n > 0))
          and bool(bounds(row)) == (n > 0), "Visibility and box disagree")
    check(math.isfinite(float(row["target_distance"])) and float(row["target_distance"]) >= 0,
          "Invalid target distance")
    if not reference:
        check(not row["mask"] and not row["occlusion_ratio"] and float(row["visible_ratio"]) == 0
              and row["visibility_quality"] == "no_projected_pixels", "Unprojected instance has labels")
        return 0
    expected = f"GroundTruth/Masks/{row['observer_usv_id']}/{int(row['frame_id']):06d}_{row['target_id']}.png"
    check(row["mask"] == expected, "Mask identity mismatch")
    with Image.open(root / expected) as im:
        check(im.size == size and im.mode == "RGB", "Wrong mask dimensions or color mode")
        pixels = np.asarray(im)
    shape = pixels[:, :, 0] > 0
    visible = pixels[:, :, 1] > 0
    check(not np.any(visible & ~shape) and int(shape.sum()) == reference and int(visible.sum()) == n,
          "Mask count mismatch")
    border = any(axis.any() for axis in (shape[0], shape[-1], shape[:, 0], shape[:, -1]))
    check(row["truncated"] == str(int(border)), "Truncation mismatch")
    check(abs(n / reference - float(row["visible_ratio"])) < 1e-6
          and abs(1 - n / reference - float(row["occlusion_ratio"])) < 1e-6, "Occlusion mismatch")
    check(row["visibility_quality"] == ("instance_pixels" if n else "fully_occluded"), "Bad visibility flag")
    if n:
        y, x = np.where(visible)
        check(bounds(row) == [x.min(), y.min(), x.max()+1, y.max()+1], "Bounding box mismatch")
    return 1


def inspect_labels(m, boat, stats):
    selected = [r for r in m.visibility if r["observer_usv_id"] == boat]
    check(len(selected) == len(m.frames[boat]) * len(m.instances), "Incomplete visibility matrix")
    for f in m.frames[boat]:
        key = boat, f["frame_id"]
        size = int(f["width_px"]), int(f["height_px"])
        check({r["target_id"] for r in m.objects[key]} == set(m.instances), "Missing frame target")
        for r in m.objects[key]:
            check(r["mission_id"] == m.name and r["scenario_id"] == m.research["scenarioId"]
                  and r["camera_id"] == "rgb" and r["timestamp_utc"] == f["timestamp_utc"]
                  and r["simulation_tick"] == f["simulation_tick"], "Visibility clock/ID mismatch")
            stats["mask_checks"] += check_visibility(m.path, r, size)


def inspect_discoveries(m):
    found = set()
    keys = set()
    for row in m.visibility:
        if not int(row["visible_pixels"]) or float(row["target_distance"]) > m.search["detectionRangeMeters"]:
            continue
        target = row["target_id"]
        key = row["observer_usv_id"], row["frame_id"], target
        record = m.discovery[key]
        check(record["timestamp_utc"] == row["timestamp_utc"] and
              record["first_discovery"] == str(int(target not in found)), "First discovery mismatch")
        found.add(target)
        keys.add(key)
    check(keys == set(m.discovery), "Spurious discovery")


def inspect_handoffs(m):
    reports = {}
    lost = set()
    messages = defaultdict(list)
    for path in sorted(m.path.glob("USV_*/Communication/messages.jsonl")):
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            msg = json.loads(line)
            local = msg["sender"] if msg["direction"] == "send" else msg["recipient"]
            check(msg["usv_id"] == path.parents[1].name == local and msg["mission_id"] == m.name
                  and msg["scenario_id"] == m.research["scenarioId"], "Wrong peer journal")
            messages[msg["message_id"]].append(msg)
    delivered = {}
    for pair in messages.values():
        check(len(pair) == 2 and {r["direction"] for r in pair} == {"send", "receive"}, "Missing peer receipt")
        sent, received = sorted(pair, key=lambda r: r["direction"] != "send")
        check(all(sent[k] == received[k] for k in ("payload", "sender", "recipient", "message_type"))
              and instant(sent["timestamp_utc"]) <= instant(received["timestamp_utc"]), "Peer pair mismatch")
        token = sent["payload"].split("|")[0]
        delivered[token, sent["sender"], sent["recipient"]] = instant(received["timestamp_utc"])
    counts = Counter()
    for e in m.events:
        boat, target, token = e["observer_usv_id"], e["target_id"], e["token"]
        v = m.by_target[boat, e["frame_id"], target]
        check(v["timestamp_utc"] == e["timestamp_utc"], "Wrong lifecycle frame")
        time = instant(e["timestamp_utc"])
        event = e["event"]
        check(event in {"visible", "reported", "lost", "associated", "reacquired"}, "Unknown event")
        check((v["target_visible"] == "1") == (event != "lost"), "Event/visibility mismatch")
        if event == "reported":
            check(token and token not in reports, "Duplicate report")
            reports[token] = (boat, target, time)
        elif event == "lost":
            lost.update(k for k, (sender, subject, _) in reports.items() if (sender, subject) == (boat, target))
        elif event in ("associated", "reacquired"):
            sender, subject, reported = reports[token]
            check(sender != boat and reported <= delivered[token, sender, boat] <= time, "Undelivered report")
            check((event == "reacquired") == (token in lost), "Missing loss before reacquisition")
            correct = subject == target
            check(e["identity_correct"] == str(int(correct)), "Inconsistent cross-USV identity")
            # Keep genuine association failures as negative examples, never call them successes.
            counts["correct" if correct else "incorrect"] += 1
            if correct and event == "reacquired":
                counts["correct_handoffs"] += 1
    return dict(counts)


def check_sequence(row, m, boat):
    ids = row["frame_ids"]
    target = row["target_id"]
    check(ids == list(range(ids[0], ids[-1]+1)) and ids[-1] == row["frame_id"], "Track gap")
    check(row["track_id"] == f"{m.name}/{boat}/{target}" and row["instance_id"] == m.instances[target]
          and row["observation_usv"] == boat, "Track identity mismatch")
    check(all(len(row[k]) == len(ids) for k in ("timestamp_sequence", "ordered_frame_refs", "bbox_sequence",
                                                "visibility_sequence", "motion_sequence")), "Incomplete track")
    for n, frame in enumerate(ids):
        source = m.frames[boat][frame-1]
        v = m.by_target[boat, str(frame), target]
        check(row["timestamp_sequence"][n] == source["timestamp_utc"]
              and row["ordered_frame_refs"][n] == rgb_path(m.name, boat, source)
              and row["bbox_sequence"][n] == bounds(v) and row["visibility_sequence"][n] == visibility(v)
              and (boat, str(frame)) not in m.invalid, "Broken track alignment")
    if row["forecast"]:
        check_prediction(row["forecast"]["label_timestamp"], row["decision_timestamp"])


def check_sample(row, schema):
    schema.validate(row)
    check(row["decision_timestamp"] == row["timestamp_utc"], "Decision/frame clock mismatch")
    rgb = validate_inputs(row["local_observation"], row["usv_id"], row["decision_timestamp"],
                          mission=row["mission_id"])
    refs = row["ordered_frame_refs"] if "ordered_frame_refs" in row else [row["image_ref"]]
    check([r["value"]["path"] for r in rgb] == refs and rgb[-1]["value"]["frame_id"] == row["frame_id"],
          "Image sources disagree")
    check([r["observation_timestamp"] for r in rgb] == row.get("timestamp_sequence", [row["timestamp_utc"]]),
          "Image clock mismatch")
    if row.get("forecast"):
        check_prediction(row["forecast"]["label_timestamp"], row["decision_timestamp"])
