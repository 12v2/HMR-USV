"""Read Unity archives without editing their reviews, annotations or captures."""
import json
from collections import defaultdict
from pathlib import Path

from stage2_qa import rows, read, check
from input_policy import instant


def pose_stream(root):
    snapshot = root / "TargetTrajectories/rgb_poses.jsonl"
    if snapshot.exists():
        with snapshot.open(encoding="utf-8-sig") as stream:
            return [json.loads(line) for line in stream], "simulation_tick"
    return rows(root / "TargetTrajectories/poses.csv"), "exact_clock"


def synchronize(m):
    """Match each camera/target pair by the simulation clock, never by ordinal frame ID."""
    poses, method = pose_stream(m.path)
    by_tick = {}
    epoch = instant(m.report["epochUtc"])
    hz = m.config["simulationHz"]
    for pose in poses:
        check(pose["mission_id"] == m.name and pose["scenario_id"] == m.research["scenarioId"]
              and pose["target_id"] in m.instances, "Trajectory identity mismatch")
        tick = round((instant(pose["timestamp_utc"]) - epoch) * hz / 10_000_000)
        if method == "simulation_tick":
            check(pose["simulation_tick"] == tick, "Pose clock and simulation_tick disagree")
        key = pose["target_id"], tick
        check(key not in by_tick, "Duplicate pose tick")
        by_tick[key] = pose
    m.sync = []
    m.poses = {}
    m.invalid = set()
    m.trajectory = poses
    for r in m.visibility:
        key = r["observer_usv_id"], r["frame_id"]
        t = r["timestamp_utc"]
        tick = int(r["simulation_tick"])
        target = r["target_id"]
        pose = by_tick.get((target, tick))
        matched = pose["timestamp_utc"] if pose else None
        error = abs(instant(matched) - instant(t)) / 10000 if pose else None
        valid = (pose is not None and error <= m.policy["max_sync_error_ms"]
                 and (method != "exact_clock" or error == 0)
                 and instant(t) - epoch == round(tick * 10_000_000 / hz))
        if valid:
            m.poses[target, t] = pose
        else:
            m.invalid.add(key)
        m.sync.append(dict(mission_id=m.name, usv_id=key[0], frame_id=int(key[1]),
                           simulation_tick=tick, target_id=target, requested_timestamp=t,
                           matched_timestamp=matched, matching_error=error, error_unit="ms",
                           matching_method=method, synchronization_status="valid" if valid else "invalid"))


def keyed(records, *fields):
    result = {}
    for record in records:
        key = tuple(record[k] for k in fields)
        check(key not in result, f"Duplicate record {key}")
        result[key] = record
    return result


class Mission:
    def __init__(self, path, policy):
        self.path = Path(path)
        self.name = self.path.name
        self.policy = policy
        self.config = read(path / "mission_config.json")
        self.report = read(path / "mission_report.json")
        self.research = read(path / "research.json")
        self.search = self.config["search"]
        self.layout = read(path / "search_layout.json")
        self.seed = self.layout["seed"]
        trial = self.search.get("trial") or {}
        self.condition = trial.get("condition", "baseline")
        self.instances = {f"Target_{n:02d}": item["instanceId"]
                          for n, item in enumerate(trial.get("targets", []), 1)}
        self.environment = rows(path / "Provenance/environment.csv")[0]
        self.split = None

    def read_streams(self):
        root = self.path
        self.frames = {}
        self.sensors = {}
        for b in self.config["usvs"]:
            boat = b["id"]
            self.frames[boat] = rows(root / boat / "RGB/frames.csv")
            for sensor in ("gps", "imu"):
                samples = rows(root / boat / sensor.upper() / (sensor + ".csv"))
                self.sensors[boat, sensor] = ([int(r["simulation_tick"]) for r in samples], samples)
        self.cameras = keyed(rows(root / "GroundTruth/cameras.csv"), "usv_id", "frame_id")
        self.discovery = keyed(rows(root / "search_observations.csv"), "usv_id", "frame_id", "target_id")
        self.visibility = rows(root / "GroundTruth/visibility.csv")
        self.by_target = keyed(self.visibility, "observer_usv_id", "frame_id", "target_id")
        self.objects = defaultdict(list)
        for r in self.visibility:
            self.objects[r["observer_usv_id"], r["frame_id"]].append(r)
        self.materials = defaultdict(set)
        for r in rows(root / "Provenance/objects.csv"):
            self.materials[r["object_id"]].add(r["material"])
        self.hashes = {r["project_relative_path"].replace("\\", "/"): r["sha256"]
                       for r in rows(root / "Provenance/sha256.csv")}
        self.wamv_verified = (self.hashes.get("Assets/ThirdParty/VRX/WAMV/WAM-V-Unity.obj")
                              == self.policy["wamv_obj_sha256"])
        lifecycle = root / "GroundTruth/lifecycle.csv"
        self.events = rows(lifecycle) if lifecycle.exists() else []
        synchronize(self)
