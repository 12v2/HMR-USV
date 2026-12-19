"""Self-contained Step 1 tests for HMR-USV Role14 fixes.

Uses a temporary storage root via HMR_USV_STORAGE and never requires E:/HMR_USV.
"""
import copy
import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "Tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))


def _write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_jsonl(path: Path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for item in records:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")


def _write_csv(path: Path, fieldnames, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def _utc(epoch: datetime, tick: int, hz: int = 50) -> str:
    dt = epoch + timedelta(microseconds=round(tick * 1_000_000 / hz))
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%f") + "0Z"


def _ns(epoch: datetime, tick: int, hz: int = 50) -> int:
    return int(epoch.timestamp()) * 1_000_000_000 + tick * 1_000_000_000 // hz


def _make_png(path: Path, width: int, height: int, color=(60, 120, 180, 255)):
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGBA", (width, height), color)
    im.save(path, "PNG")


def _make_mask(path: Path, width: int, height: int, bbox):
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGBA", (width, height), (0, 0, 0, 255))
    x0, y0, x1, y1 = bbox
    for y in range(y0, y1):
        for x in range(x0, x1):
            im.putpixel((x, y), (255, 255, 0, 255))
    im.save(path, "PNG")


def _create_storage_config(tmp_root: Path) -> Path:
    cfg_path = tmp_root / "storage.json"
    cfg = {
        "schemaVersion": 1,
        "root": str(tmp_root / "store"),
        "raw": "02_Raw_Data",
        "datasets": "03_Dataset",
        "roles": "04_Role_Datasets",
        "annotations": "05_Annotations",
        "experiments": "06_Experiments",
        "models": "07_Models",
        "versions": {
            "V1": "V1",
            "V1.2": "V1.2",
            "V1.3": "V1.3/MaritimeV13",
        },
        "roleVersion": "V1.3",
        "legacyRoles": "Phase2",
        "annotationVersion": "V1.3",
    }
    _write_json(cfg_path, cfg)
    for sub in ("02_Raw_Data", "03_Dataset", "04_Role_Datasets", "05_Annotations", "06_Experiments", "07_Models"):
        (tmp_root / "store" / sub).mkdir(parents=True, exist_ok=True)
    return cfg_path


def _create_synthetic_mission(
    store_raw: Path,
    *,
    scenario: str,
    mission_id: str,
    mode: str = "Collection",
    port_task: bool = True,
    seed: int = 1234,
    seconds: int = 3,
    multi_same_tick_event: bool = False,
) -> Path:
    hz = 50
    total_ticks = seconds * hz
    epoch = datetime(2026, 12, 19, 8, 0, 0, tzinfo=timezone.utc)
    policy = json.loads((ROOT / "Configs/roles.json").read_text(encoding="utf-8-sig"))
    role_map = {"USV_01": "environment_search", "USV_02": "target_recognition", "USV_03": "target_tracking"}
    boats_cfg = [
        {"id": "USV_01", "role": role_map["USV_01"], "camera": {"width": 64, "height": 48, "verticalFovDeg": 70, "hz": 2}, "gps": {"hz": 5}, "imu": {"hz": 10}},
        {"id": "USV_02", "role": role_map["USV_02"], "camera": {"width": 64, "height": 48, "verticalFovDeg": 30, "hz": 1}, "gps": {"hz": 5}, "imu": {"hz": 10}},
        {"id": "USV_03", "role": role_map["USV_03"], "camera": {"width": 64, "height": 48, "verticalFovDeg": 50, "hz": 5}, "gps": {"hz": 5}, "imu": {"hz": 10}},
    ]

    m_dir = store_raw / "MaritimeV12" / scenario / mission_id
    m_dir.mkdir(parents=True, exist_ok=True)

    _make_png(m_dir / "MainOcean.png", 64, 48, (30, 80, 120, 255))
    _make_png(m_dir / "GameView.png", 64, 48, (30, 80, 120, 255))

    _write_json(m_dir / "role_policy.json", policy)
    _write_json(m_dir / "mission_config.json", {"simulationHz": hz, "usvs": boats_cfg})
    _write_json(m_dir / "scenario.json", {
        "id": scenario,
        "seed": seed,
        "difficulty": "Medium",
        "weather": "Clear",
        "light": "Morning",
        "seaState": "Calm",
        "pieces": [{"type": "buoy", "x": 10, "z": 10}],
    })
    _write_json(m_dir / "EnvironmentMetadata" / f"{scenario}.json", {
        "revision": "MaritimeV1.2",
        "region": {"x": 0, "y": 10, "width": 120, "height": 120},
    })
    _write_json(m_dir / "dynamic_config.json", {"version": 1, "scenarios": [{"id": f"Sea_{scenario}", "map": scenario, "obstacles": []}]})
    settings = {
        "revision": "1.4.1",
        "mode": mode,
        "portTask": port_task,
        "protocol_id": "sensor_based",
        "queueLimit": 10,
    }
    _write_json(m_dir / "capture_settings.json", settings)
    total_images = sum(round(seconds * b["camera"]["hz"]) for b in boats_cfg)
    _write_json(m_dir / "performance.json", {
        "mode": mode,
        "options": settings,
        "submitted": total_images,
        "finished": total_images,
        "peakQueue": 2,
        "backpressure": 0,
        "fps": 30.0,
        "p95FrameMs": 35.0,
        "maxFrameMs": 45.0,
        "cpuOnly": "unavailable",
        "gpuMs": "unavailable",
        "readMs": 10.0,
        "asyncCompletionMs": 12.0,
        "encodeMs": 5.0,
        "writeMs": 2.0,
        "maskMs": 4.0,
        "allocatedMainBytes": 1024,
        "peakWorkingSet": 2048,
        "simulation": float(seconds),
        "elapsed": float(seconds),
        "rtf": 1.0,
    })

    usv_counts = []
    assignments = []
    cam_rows = []
    instances_rows = []
    pose_ticks = set()
    nav_rows = []

    bbox = [16, 12, 32, 28]
    vis_pixels = (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])
    target_id = "DYN_01"
    instance_id = f"{scenario}_inst_01_{seed}"

    for b in boats_cfg:
        u = b["id"]
        role = b["role"]
        aid = f"{mission_id}/{u}/0"
        assignments.append({
            "usv_id": u, "role_id": role, "rotation": "A", "role_assignment_id": aid,
            "effective_ns": _ns(epoch, 0, hz), "end_ns": -1, "simulation_tick": 0,
        })
        assignments.append({
            "usv_id": u, "role_id": role, "rotation": "A", "role_assignment_id": aid,
            "effective_ns": _ns(epoch, 0, hz), "end_ns": _ns(epoch, total_ticks, hz), "simulation_tick": total_ticks,
        })

        rgb_hz = b["camera"]["hz"]
        gps_hz = b["gps"]["hz"]
        imu_hz = b["imu"]["hz"]
        rgb_count = round(seconds * rgb_hz)
        gps_count = round(seconds * gps_hz)
        imu_count = round(seconds * imu_hz)

        rgb_rows = []
        role_events = []
        task_events = []
        for idx in range(rgb_count):
            tick = idx * (hz // rgb_hz)
            frame_id = idx + 1
            utc = _utc(epoch, tick, hz)
            fname = f"frame_{frame_id:06d}.png"
            _make_png(m_dir / u / "RGB" / fname, 64, 48, (40 + frame_id, 100, 150, 255))
            pose_ticks.add(tick)
            rgb_rows.append({
                "mission_id": mission_id, "usv_id": u, "timestamp_utc": utc, "simulation_tick": tick,
                "elapsed_s": f"{tick / hz:.9f}", "scenario_id": scenario, "sensor_id": "rgb",
                "frame_id": frame_id, "file": fname, "width_px": 64, "height_px": 48,
                "vertical_fov_deg": b["camera"]["verticalFovDeg"],
            })
            role_events.append({
                "mission_id": mission_id, "scenario_id": scenario, "usv_id": u, "role_id": role,
                "role_assignment_id": aid, "rotation": "A", "frame_id": frame_id,
                "event_type": next(r["recording_policy"] for r in policy["roles"] if r["role_id"] == role),
                "timestamp_ns": _ns(epoch, tick, hz), "simulation_tick": tick,
            })
            cam_rows.append({
                "mission_id": mission_id, "usv_id": u, "scenario_id": scenario, "sensor_id": "rgb",
                "frame_id": frame_id, "timestamp_utc": utc, "width": 64, "height": 48,
                "fx": 50.0, "fy": 50.0, "cx": 32.0, "cy": 24.0, "hfov_deg": 65.0, "vfov_deg": 50.0,
                "mount_x": 0.0, "mount_y": 2.5, "mount_z": 1.0,
                "mount_qx": 0.0, "mount_qy": 0.0, "mount_qz": 0.0, "mount_qw": 1.0,
                "world_x": 0.0, "world_y": 2.5, "world_z": -20.0,
                "world_qx": 0.0, "world_qy": 0.0, "world_qz": 0.0, "world_qw": 1.0,
            })
            mask_rel = f"GroundTruth/Masks/{u}/frame_{frame_id:06d}_{target_id}.png"
            _make_mask(m_dir / mask_rel, 64, 48, bbox)
            instances_rows.append({
                "mission_id": mission_id, "scenario_id": scenario, "usv_id": u, "role_id": role,
                "frame_id": frame_id, "simulation_tick": tick, "timestamp_utc": utc,
                "image_ref": f"{u}/RGB/{fname}", "mask_ref": mask_rel,
                "target_id": target_id, "instance_id": instance_id,
                "asset": "boat-cargo-a", "visual_class": "CargoShip", "motion": "Voyage",
                "position": {"x": 0.0, "y": 1.0, "z": 10.0 + tick * 0.02},
                "velocity": {"x": 0.0, "y": 0.0, "z": 1.0},
                "dimensions": {"x": 4.0, "y": 3.0, "z": 10.0},
                "heading_deg": 0.0, "aspect_deg": 180.0, "distance_m": 30.0,
                "visible_pixels": vis_pixels, "projected_pixels": vis_pixels,
                "target_visible": True, "truncated": False, "occlusion_ratio": 0.0,
                "bbox_xyxy": bbox,
            })
            nav_rows.append({"usv_id": u, "simulation_tick": tick, "avoidance": "None"})

            if port_task:
                local_id = f"{u}-L50"
                obs = {"x": 0.2, "z": 10.1, "vx": 0.0, "vz": 1.0, "sample": tick, "candidate": "cue-50", "result": "moving_contact"}
                if multi_same_tick_event and u == "USV_02" and frame_id == 1:
                    task_events.append({
                        "mission_id": mission_id, "scenario_id": scenario, "usv_id": u, "role_id": role,
                        "task_id": f"{mission_id}/port", "event_id": f"{u}/{tick}/a", "parent_event_id": "",
                        "correlation_id": "", "protocol_id": "sensor_based", "local_track_id": local_id,
                        "source_type": "simulated_radar_rule", "event_type": "STANDBY",
                        "completion_status": "observed", "action": "None", "simulation_tick": tick,
                        "frame_id": frame_id, "measurement_tick": tick, "rgb_tick": tick,
                        "timestamp_ns": _ns(epoch, tick, hz), "observation": None,
                        "candidate_bbox": [], "bbox_source": "bearing_gate_unverified",
                    })
                task_events.append({
                    "mission_id": mission_id, "scenario_id": scenario, "usv_id": u, "role_id": role,
                    "task_id": f"{mission_id}/port", "event_id": f"{u}/{tick}", "parent_event_id": "",
                    "correlation_id": "", "protocol_id": "sensor_based", "local_track_id": local_id,
                    "source_type": "simulated_radar_rule",
                    "event_type": "PATROL" if role == "environment_search" else ("OBSERVE_TARGET" if role == "target_recognition" else "TRACKING"),
                    "completion_status": "observed", "action": "None", "simulation_tick": tick,
                    "frame_id": frame_id, "measurement_tick": tick, "rgb_tick": tick,
                    "timestamp_ns": _ns(epoch, tick, hz), "observation": obs,
                    "candidate_bbox": bbox if role == "target_recognition" else [],
                    "bbox_source": "bearing_gate_unverified",
                })

        _write_csv(m_dir / u / "RGB/frames.csv",
                   ["mission_id", "usv_id", "timestamp_utc", "simulation_tick", "elapsed_s", "scenario_id", "sensor_id",
                    "frame_id", "file", "width_px", "height_px", "vertical_fov_deg"], rgb_rows)
        _write_jsonl(m_dir / u / "RoleEvents.jsonl", role_events)
        if port_task:
            _write_jsonl(m_dir / u / "TaskEvents.jsonl", task_events)

        gps_rows = []
        gps_gt = []
        for idx in range(gps_count):
            tick = idx * (hz // gps_hz)
            utc = _utc(epoch, tick, hz)
            row = {
                "mission_id": mission_id, "usv_id": u, "timestamp_utc": utc, "simulation_tick": tick,
                "scenario_id": scenario, "sensor_id": "gps", "frame_id": idx + 1, "source": "SIM_GPS",
                "longitude_deg": 120.0, "latitude_deg": 30.0, "altitude_wgs84_m": 2.0,
            }
            gps_rows.append(row)
            gps_gt.append(row)
        _write_csv(m_dir / u / "GPS/gps.csv", list(gps_rows[0].keys()), gps_rows)
        _write_csv(m_dir / u / "GroundTruth/gps.csv", list(gps_gt[0].keys()), gps_gt)

        imu_rows = []
        imu_gt = []
        for idx in range(imu_count):
            tick = idx * (hz // imu_hz)
            utc = _utc(epoch, tick, hz)
            row = {
                "mission_id": mission_id, "usv_id": u, "timestamp_utc": utc, "simulation_tick": tick,
                "scenario_id": scenario, "sensor_id": "imu", "frame_id": idx + 1, "source": "SIM_IMU",
                "qx": 0.0, "qy": 0.0, "qz": 0.0, "qw": 1.0,
                "gyro_body_x_rad_s": 0.0, "gyro_body_y_rad_s": 0.0, "gyro_body_z_rad_s": 0.0,
                "linear_accel_body_x_m_s2": 0.0, "linear_accel_body_y_m_s2": 0.0, "linear_accel_body_z_m_s2": 0.0,
            }
            imu_rows.append(row)
            imu_gt.append(row)
        _write_csv(m_dir / u / "IMU/imu.csv", list(imu_rows[0].keys()), imu_rows)
        _write_csv(m_dir / u / "GroundTruth/imu.csv", list(imu_gt[0].keys()), imu_gt)

        state_rows = []
        for idx in range(total_ticks):
            state_rows.append({
                "simulation_tick": idx, "world_x_m": 0.0, "world_y_m": 0.0,
                "world_z_m": -20.0 + idx * 0.02, "heading_deg": 0.0, "speed_m_s": 1.0,
            })
        _write_csv(m_dir / u / "Platform/state.csv", list(state_rows[0].keys()), state_rows)

        usv_counts.append({"usvId": u, "role": role, "rgb": rgb_count, "gps": gps_count, "imu": imu_count, "platform": total_ticks})

    # Messages: PEER_STATUS + optional S->R->T task chain
    msgs = {u: [] for u in ("USV_01", "USV_02", "USV_03")}
    # PEER_STATUS from USV_02 to USV_01 at tick 0 delivered at tick 10
    status_id = f"{mission_id}/USV_02/USV_01/0"
    send_ns = _ns(epoch, 0, hz)
    recv_ns = _ns(epoch, 10, hz)
    exp_ns = send_ns + 1_500_000_000
    status_send = {
        "mission_id": mission_id, "scenario_id": scenario, "usv_id": "USV_02", "message_id": status_id,
        "correlation_id": status_id, "parent_message_id": "", "sender": "USV_02", "recipient": "USV_01",
        "source_usv_id": "USV_02", "destination_usv_id": "USV_01",
        "source_role_id": role_map["USV_02"], "destination_role_id": role_map["USV_01"],
        "message_type": "PEER_STATUS", "data_source": "sensor_measurement", "direction": "send",
        "event_order": 4, "send_tick": 0, "simulation_tick": 0, "frame_id": 1,
        "timestamp_utc": _utc(epoch, 0, hz), "payload": "rgb_count=1", "payload_size_bytes": 11,
        "creation_timestamp_ns": send_ns, "send_timestamp_ns": send_ns, "receive_timestamp_ns": -1,
        "available_timestamp_ns": -1, "expiry_timestamp_ns": exp_ns, "packet_lost": False,
        "delivery_status": "queued", "latency_ms": -1,
    }
    status_recv = dict(status_send, usv_id="USV_01", direction="receive", event_order=1,
                       simulation_tick=10, timestamp_utc=_utc(epoch, 10, hz),
                       receive_timestamp_ns=recv_ns - 1_000_000, available_timestamp_ns=recv_ns,
                       delivery_status="delivered", latency_ms=200)
    msgs["USV_02"].append(status_send)
    msgs["USV_01"].append(status_recv)

    if port_task:
        t1_id = f"{mission_id}/USV_01/task/1"
        t2_id = f"{mission_id}/USV_02/task/1"
        p1 = json.dumps({"x": 0.2, "z": 10.1, "vx": 0.0, "vz": 1.0, "sample": 10, "candidate": "cue-10", "result": "unclassified"})
        m1_send = {
            "mission_id": mission_id, "scenario_id": scenario, "usv_id": "USV_01", "message_id": t1_id,
            "correlation_id": t1_id, "parent_message_id": "", "sender": "USV_01", "recipient": "USV_02",
            "source_usv_id": "USV_01", "destination_usv_id": "USV_02",
            "source_role_id": role_map["USV_01"], "destination_role_id": role_map["USV_02"],
            "message_type": "RECOGNITION_REQUEST", "data_source": "rule_based_estimate", "direction": "send",
            "event_order": 4, "send_tick": 25, "simulation_tick": 25, "frame_id": 2,
            "timestamp_utc": _utc(epoch, 25, hz), "payload": p1, "payload_size_bytes": len(p1),
            "creation_timestamp_ns": _ns(epoch, 25, hz), "send_timestamp_ns": _ns(epoch, 25, hz),
            "receive_timestamp_ns": -1, "available_timestamp_ns": -1,
            "expiry_timestamp_ns": _ns(epoch, 25, hz) + 1_500_000_000, "packet_lost": False,
            "delivery_status": "queued", "latency_ms": -1,
        }
        m1_recv = dict(m1_send, usv_id="USV_02", direction="receive", event_order=1,
                       simulation_tick=30, timestamp_utc=_utc(epoch, 30, hz),
                       receive_timestamp_ns=_ns(epoch, 29, hz), available_timestamp_ns=_ns(epoch, 30, hz),
                       delivery_status="delivered", latency_ms=100)
        p2 = json.dumps({"x": 0.2, "z": 10.1, "vx": 0.0, "vz": 1.0, "sample": 30, "candidate": "cue-10", "result": "track_unclassified_contact"})
        m2_send = {
            "mission_id": mission_id, "scenario_id": scenario, "usv_id": "USV_02", "message_id": t2_id,
            "correlation_id": t1_id, "parent_message_id": t1_id, "sender": "USV_02", "recipient": "USV_03",
            "source_usv_id": "USV_02", "destination_usv_id": "USV_03",
            "source_role_id": role_map["USV_02"], "destination_role_id": role_map["USV_03"],
            "message_type": "TRACKING_REQUEST", "data_source": "rule_based_estimate", "direction": "send",
            "event_order": 4, "send_tick": 50, "simulation_tick": 50, "frame_id": 2,
            "timestamp_utc": _utc(epoch, 50, hz), "payload": p2, "payload_size_bytes": len(p2),
            "creation_timestamp_ns": _ns(epoch, 50, hz), "send_timestamp_ns": _ns(epoch, 50, hz),
            "receive_timestamp_ns": -1, "available_timestamp_ns": -1,
            "expiry_timestamp_ns": _ns(epoch, 50, hz) + 1_500_000_000, "packet_lost": False,
            "delivery_status": "queued", "latency_ms": -1,
        }
        m2_recv = dict(m2_send, usv_id="USV_03", direction="receive", event_order=1,
                       simulation_tick=55, timestamp_utc=_utc(epoch, 55, hz),
                       receive_timestamp_ns=_ns(epoch, 54, hz), available_timestamp_ns=_ns(epoch, 55, hz),
                       delivery_status="delivered", latency_ms=100)
        msgs["USV_01"].append(m1_send)
        msgs["USV_02"].extend([m1_recv, m2_send])
        msgs["USV_03"].append(m2_recv)

    for u, records in msgs.items():
        _write_jsonl(m_dir / u / "Communication/messages.jsonl", records)

    # Ensure pose ticks cover both RGB ticks and forecast horizon (+50 ticks = 1 s)
    all_pose_ticks = sorted(set(pose_ticks) | {t + 50 for t in pose_ticks})
    pose_rows = [{
        "mission_id": mission_id, "simulation_tick": t, "target_id": target_id,
        "timestamp_utc": _utc(epoch, t, hz), "x": 0.0, "y": 1.0, "z": 10.0 + t * 0.02,
    } for t in all_pose_ticks]

    _write_jsonl(m_dir / "role_assignments.jsonl", assignments)
    _write_csv(m_dir / "GroundTruth/cameras.csv", list(cam_rows[0].keys()), cam_rows)
    _write_jsonl(m_dir / "GroundTruth/objects.jsonl", [])
    _write_jsonl(m_dir / "TargetAnnotations/instances.jsonl", instances_rows)
    _write_jsonl(m_dir / "TargetTrajectories/rgb_poses.jsonl", pose_rows)
    _write_jsonl(m_dir / "NavigationLogs/state.jsonl", nav_rows)
    _write_json(m_dir / "mission_report.json", {
        "missionId": mission_id, "status": "Completed", "error": "",
        "epochUtc": _utc(epoch, 0, hz), "simulationHz": hz, "elapsedSeconds": seconds,
        "usvs": usv_counts,
    })
    return m_dir


class TestRole14Step1(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name).resolve()
        self.cfg_path = _create_storage_config(self.tmp_path)
        self.old_env = os.environ.get("HMR_USV_STORAGE")
        os.environ["HMR_USV_STORAGE"] = str(self.cfg_path)
        self.store_raw = self.tmp_path / "store/02_Raw_Data"
        self.store_roles = self.tmp_path / "store/04_Role_Datasets"
        self.store_exp = self.tmp_path / "store/06_Experiments"

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop("HMR_USV_STORAGE", None)
        else:
            os.environ["HMR_USV_STORAGE"] = self.old_env
        self.tmp.cleanup()

    def test_port_files_and_config(self):
        port_cfg = json.loads((ROOT / "Configs/role14_port.json").read_text(encoding="utf-8"))
        self.assertEqual(port_cfg["scenarios"], [f"S{i:02d}" for i in range(1, 11)])
        self.assertEqual(port_cfg["guideMaxTick"], 0)
        self.assertGreater(port_cfg["searchReportCooldownTicks"], 0)
        self.assertGreater(port_cfg["recognitionResetTicks"], 0)

        manifest = json.loads((ROOT / "Docs/Role14/PortFiles.json").read_text(encoding="utf-8"))
        self.assertTrue(len(manifest) >= 15)
        for rel in manifest:
            self.assertTrue((ROOT / rel).is_file(), f"Missing file in PortFiles.json: {rel}")

    def test_csharp_static_sanity(self):
        checks = {
            "Assets/Scripts/Sensors/RgbCapture.cs": ["PoolSize = 3", "WaitForRenderTexture", "targets[asyncMode?slot:0]"],
            "Assets/Scripts/DataCollection/CapturePipeline.cs": ["AllowsScenario", "WaitForRenderTexture", "graphicsUVStartsAtTop", "guideMaxTick", "Buffer.BlockCopy"],
            "Assets/Scripts/DataCollection/BoatLog.cs": ["public Quaternion Attitude", "public float Altitude", "Attitude=q;", "Altitude=noisy.y;"],
            "Assets/Scripts/DataCollection/MissionRunner.cs": ["view.AllowsScenario(seaCode)"],
            "Assets/Scripts/Communication/PortTasks.cs": ["searchReportCooldownTicks", "recognitionResetTicks", "log.Attitude", "opt.guideMaxTick"],
        }
        for rel, symbols in checks.items():
            text = (ROOT / rel).read_text(encoding="utf-8-sig")
            self.assertEqual(text.count("{"), text.count("}"), f"Unbalanced braces in {rel}")
            self.assertEqual(text.count("("), text.count(")"), f"Unbalanced parens in {rel}")
            for sym in symbols:
                self.assertIn(sym, text, f"Missing symbol {sym!r} in {rel}")

    def test_select_tick_event_prefers_bbox_event(self):
        from role14_port import select_tick_event

        events = [
            {"simulation_tick": 10, "event_id": "a", "candidate_bbox": []},
            {"simulation_tick": 10, "event_id": "b", "candidate_bbox": [1, 2, 10, 12]},
            {"simulation_tick": 10, "event_id": "c", "candidate_bbox": []},
        ]
        chosen = select_tick_event(events, 10)
        self.assertEqual(chosen["event_id"], "b")
        self.assertIsNone(select_tick_event(events, 99))

    def test_build_and_verify_port_s02_and_s01(self):
        from role14_build import build
        from role14_verify import verify

        build_cfg = json.loads((ROOT / "Configs/role_build.json").read_text(encoding="utf-8"))
        for scenario, m_id, seed in (
            ("S02", "Mission_20261219T080000000Z_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", 101),
            ("S01", "Mission_20261219T080100000Z_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", 202),
        ):
            m_dir = _create_synthetic_mission(
                self.store_raw, scenario=scenario, mission_id=m_id,
                mode="Collection", port_task=True, seed=seed, multi_same_tick_event=True,
            )
            out_dir = self.store_roles / f"Role14/{scenario}_Test"
            report = build([m_dir], out_dir, copy.deepcopy(build_cfg))
            self.assertEqual(report["status"], "preview")
            self.assertGreater(report["task_events"].get("candidate_crops", 0), 0)

            res = verify(out_dir)
            self.assertIn("oracle_gate", res["negative_rejected"])
            self.assertIn("same_tick", res["negative_rejected"])

            # Ensure Dataset_T actually contains non-null local_track_id and passed verify
            t_rows = [json.loads(line) for line in (out_dir / "Dataset_T/train.jsonl").read_text(encoding="utf-8").splitlines() if line]
            role_t = [r for r in t_rows if r["sample_type"] == "role_specific"]
            self.assertTrue(role_t)
            self.assertTrue(all(r["supervision"]["labels"]["local_track_id"] == "USV_03-L50" for r in role_t))

            # Ensure tampering local_track_id to a GT target_id fails verify
            bad_out = self.store_roles / f"Role14/{scenario}_BadT"
            bad_out.mkdir(parents=True)
            import shutil
            shutil.copytree(out_dir, bad_out, dirs_exist_ok=True)
            tampered = []
            for line in (bad_out / "Dataset_T/train.jsonl").read_text(encoding="utf-8").splitlines():
                row = json.loads(line)
                if row["sample_type"] == "role_specific":
                    row["supervision"]["labels"]["local_track_id"] = "DYN_01"
                tampered.append(json.dumps(row))
            (bad_out / "Dataset_T/train.jsonl").write_text("\n".join(tampered) + "\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                verify(bad_out)

    def test_build_and_verify_legacy_non_port(self):
        from role14_build import build
        from role14_verify import verify

        build_cfg = json.loads((ROOT / "Configs/role_build.json").read_text(encoding="utf-8"))
        m_dir = _create_synthetic_mission(
            self.store_raw, scenario="S02",
            mission_id="Mission_20261219T080200000Z_cccccccccccccccccccccccccccccccc",
            mode="Collection", port_task=False, seed=303,
        )
        out_dir = self.store_roles / "Role14/S02_Legacy"
        build([m_dir], out_dir, copy.deepcopy(build_cfg))
        res = verify(out_dir)
        self.assertGreater(res["mixed"], 0)

    def test_port_report_pair_derive_without_hardcoded_history(self):
        mid_a = "Mission_20261219T080300000Z_dddddddddddddddddddddddddddddddd"
        mid_b = "Mission_20261219T080400000Z_eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee"
        _create_synthetic_mission(self.store_raw, scenario="S01", mission_id=mid_a, mode="Baseline", port_task=True, seed=404)
        _create_synthetic_mission(self.store_raw, scenario="S01", mission_id=mid_b, mode="Collection", port_task=True, seed=404)

        env = dict(os.environ)
        env["HMR_USV_STORAGE"] = str(self.cfg_path)
        proc = subprocess.run(
            [sys.executable, "-B", str(TOOLS / "role14_port_report.py"),
             "--scenario", "S01", "--pair", mid_a, mid_b, "--derive"],
            cwd=str(ROOT), env=env, capture_output=True, text=True, check=True,
        )
        report_html = Path(proc.stdout.strip())
        self.assertTrue(report_html.is_file())
        self.assertTrue((report_html.parent / "sha256.json").is_file())
        html_text = report_html.read_text(encoding="utf-8")
        self.assertIn("S01", html_text)
        self.assertIn("无历史基线", html_text)
        self.assertIn("Tools/role14_port_report.py", html_text)


if __name__ == "__main__":
    unittest.main()
