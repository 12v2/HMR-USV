"""Read-only P1 acceptance. Give a closed Mission_* path, not the latest view."""
import argparse
import csv
from collections import Counter
from contextlib import redirect_stdout
from io import StringIO
import json
import math
from pathlib import Path

from PIL import Image

from verify_mission import verify, check
from benchmark_qa import check_visibility


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def lines(path):
    return [json.loads(s) for s in path.read_text(encoding="utf-8-sig").splitlines() if s]


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def audit(root):
    root = Path(root)
    with redirect_stdout(StringIO()):
        verify(root.parent, root.name)
    report = read(root / "mission_report.json")
    config = read(root / "mission_config.json")
    profile = read(root / "scenario.json")
    layout = read(root / "search_layout.json")
    water = read(root / "waterway.json")
    grid = read(root / "navigation.json")
    objects = lines(root / "GroundTruth/objects.jsonl")
    check(objects == water["objects"], "Ground truth and waterway disagree")
    check(config["scenarioProfile"] == water["scenario_id"] == profile["id"] ==
          read(root / "research.json")["scenarioId"], "Scenario ID mismatch")
    check("trial" not in config["search"], "Implicit trial in archived configuration")
    check(water["seed"] == profile["seed"] == layout["seed"] == config["search"]["seed"], "Seed mismatch")
    check(len(objects) == len({x["object_id"] for x in objects}) ==
          len({x["physical_instance_id"] for x in objects}), "Duplicate identity")
    check(len(objects) == report["obstacles"] + report["targets"], "Object count mismatch")
    check(len(grid["rows"]) == grid["width"] and grid["free"] == sum(row.count("0") for row in grid["rows"])
          and grid["free"] + grid["blocked"] == grid["width"]**2, "Invalid grid")
    catalog = {o["type"]: o for o in read(root / "object_catalog.json")["types"]}
    by_id = {x["object_id"]: x for x in objects}
    for item in layout["objects"]:
        obj = by_id[item["id"]]
        check(obj["position"] == item["position"] and obj["kind"] == item["kind"], "Layout mismatch")
        check(obj["category"] == catalog[obj["object_type"]]["category"] and obj["visual"] != "pending",
              "Unknown asset")
    targets = {o["object_id"] for o in objects if o["kind"] == "target"}
    check(len(targets) == profile["targetCount"], "Missing targets")
    states = lines(root / "TargetTrajectories/rgb_poses.jsonl")
    poses = {(p["target_id"], p["simulation_tick"]): p["timestamp_utc"] for p in states}
    check(len(poses) == len(states), "Duplicate pose")
    for p in states:
        obj = by_id[p["target_id"]]
        check(all(abs(obj["position"][k] - p[k]) < 1e-4 for k in "xyz"), "Static object drift")
    radius = water["clearance_m"] + water["hull_radius_m"]
    half = water["area_m"]/2
    images = {}
    shape = {}
    fleet = []
    roles = {r["usv_id"]: r["role_id"] for r in lines(root / "Task/role_assignment.jsonl")}
    for b in config["usvs"]:
        boat = b["id"]
        check(roles[boat] == b["role"], "Role mismatch")
        for sensor in ["gps", "imu"]:
            def clock(folder):
                return [(r["simulation_tick"], r["timestamp_utc"]) for r in rows(root / boat / folder / (sensor + ".csv"))]
            check(clock(sensor.upper()) == clock("GroundTruth"), "Sensor truth clock mismatch")
        shape[boat] = (b["camera"]["width"], b["camera"]["height"])
        for f in rows(root / boat / "RGB/frames.csv"):
            with Image.open(root / boat / "RGB" / f["file"]) as im:
                im.load()
                check(im.size == shape[boat], "Wrong RGB size")
            images[boat, f["frame_id"]] = (int(f["simulation_tick"]), f["timestamp_utc"])
        # Independent continuous check for the northbound straight P1 profiles.
        x, z = b["start"]["x"], b["start"]["z"]
        end = z + config["durationSeconds"]*b["speedMetersPerSecond"]
        check(b["headingDeg"] == 0 and max(abs(x), abs(z), abs(end)) <= half-radius, "Route boundary")
        check(all(abs(x-other) > 2*radius for other in fleet), "Lane conflict")
        fleet.append(x)
        for o in objects:
            if o["navigation"] != "blocked":
                continue
            p, size = o["position"], o["size"]
            check(abs(x-p["x"]) > size["x"]/2+radius or end < p["z"]-size["z"]/2-radius or
                  z > p["z"]+size["z"]/2+radius, "Swept conflict with " + o["object_id"])
        for r in rows(root / boat / "Platform/state.csv"):
            check(abs(float(r["world_x_m"])-x) < .001 and
                  abs(float(r["world_z_m"])-z-float(r["elapsed_s"])*b["speedMetersPerSecond"]) < .001,
                  "Recorded route differs from approved route")
    cameras = rows(root / "GroundTruth/cameras.csv")
    check(len(cameras) == len(images)+report["overviewFrames"], "Calibration count")
    for f in rows(root / "Overview/RGB/frames.csv"):
        with Image.open(root / "Overview/RGB" / f["file"]) as im:
            im.load()
    seen = set()
    masks = 0
    for r in rows(root / "GroundTruth/visibility.csv"):
        boat, frame, target = r["observer_usv_id"], r["frame_id"], r["target_id"]
        tick, utc = images[boat, frame]
        key = boat, frame, target
        check(key not in seen and target in targets and tick == int(r["simulation_tick"])
              and poses.get((target,tick)) == r["timestamp_utc"] == utc, "Invalid camera/target pair")
        seen.add(key)
        masks += check_visibility(root, r, shape[boat])
    check(len(seen) == len(images)*len(targets), "Missing label")
    return dict(scenario=profile["id"], mission=root.name, seed=layout["seed"], seconds=report["elapsedSeconds"],
                objects=Counter(o["object_type"] for o in objects), obstacles=report["obstacles"],
                targets=len(targets), discovered=report["discovered"], grid_passage=grid["south_to_north"],
                rgb=len(images), overview=report["overviewFrames"], pairs=len(seen), masks=masks,
                **{s: sum(u[s] for u in report["usvs"]) for s in ("imu", "gps", "platform")})


from hmr_storage import paths, arg
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("missions", type=arg("raw",False), nargs="+")
    print(json.dumps([audit(path) for path in parser.parse_args().missions], indent=2))
