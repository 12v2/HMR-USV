"""End-to-end Step 2 tests for HMR-USV Role14 benchmark upgrades.

Tests:
- Multi-scenario build spanning train, val, test, and ood_test (with zero split leakage)
- Causal non-GT task messages entering received_messages in get_inference_input()
- Structured multi-subtask supervision for S, R (incl. empty/insufficient), and T (incl. occlusion/handoff)
- VLM prompt & SFT JSONL export (role_specialized, mixed_no_role, mixed_with_role)
- Batch plan validation via role14_batch.py --dry-run
- Publication-grade role divergence & quality stats via role14_stats.py --preview --run-verify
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


def _make_png(path: Path, width: int, height: int, color):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", (width, height), color).save(path, "PNG")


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
    _write_json(cfg_path, {
        "schemaVersion": 1,
        "root": str(tmp_root / "store"),
        "raw": "02_Raw_Data",
        "datasets": "03_Dataset",
        "roles": "04_Role_Datasets",
        "annotations": "05_Annotations",
        "experiments": "06_Experiments",
        "models": "07_Models",
        "versions": {"V1": "V1", "V1.2": "V1.2", "V1.3": "V1.3/MaritimeV13"},
        "roleVersion": "V1.3",
        "legacyRoles": "Phase2",
        "annotationVersion": "V1.3",
    })
    for sub in ("02_Raw_Data", "03_Dataset", "04_Role_Datasets", "05_Annotations", "06_Experiments", "07_Models"):
        (tmp_root / "store" / sub).mkdir(parents=True, exist_ok=True)
    return cfg_path


def _create_rich_mission(
    store_raw: Path,
    *,
    scenario: str,
    mission_id: str,
    seed: int,
    vessel_class: str,
    asset: str,
    rotation: str = "A",
    seconds: int = 4,
) -> Path:
    hz = 50
    total_ticks = seconds * hz
    epoch = datetime(2026, 12, 19, 9, 0, 0, tzinfo=timezone.utc)
    policy = json.loads((ROOT / "Configs/roles.json").read_text(encoding="utf-8-sig"))
    rot_roles = next(x["roles"] for x in policy["rotations"] if x["name"] == rotation)
    boats_order = ["USV_01", "USV_02", "USV_03"]
    role_map = dict(zip(boats_order, rot_roles))
    inv_role = {r: u for u, r in role_map.items()}

    # Distinct visual palettes per role to produce measurable JSD divergence
    role_colors = {
        "environment_search": (25, 65, 130, 255),
        "target_recognition": (180, 145, 95, 255),
        "target_tracking": (95, 135, 105, 255),
    }
    cam_specs = {
        "environment_search": {"width": 64, "height": 48, "verticalFovDeg": 74, "hz": 2},
        "target_recognition": {"width": 96, "height": 54, "verticalFovDeg": 27, "hz": 1},
        "target_tracking": {"width": 80, "height": 45, "verticalFovDeg": 49, "hz": 5},
    }
    boats_cfg = [
        {"id": u, "role": role_map[u], "camera": cam_specs[role_map[u]], "gps": {"hz": 5}, "imu": {"hz": 10}}
        for u in boats_order
    ]

    m_dir = store_raw / "MaritimeV12" / scenario / mission_id
    m_dir.mkdir(parents=True, exist_ok=True)
    _make_png(m_dir / "MainOcean.png", 64, 48, (30, 80, 120, 255))
    _write_json(m_dir / "role_policy.json", policy)
    _write_json(m_dir / "mission_config.json", {"simulationHz": hz, "usvs": boats_cfg})
    _write_json(m_dir / "scenario.json", {
        "id": scenario, "seed": seed, "difficulty": "Medium",
        "weather": "Storm" if scenario in ("S09", "S10") else "Clear",
        "light": "Dusk" if scenario in ("S09", "S10") else "Morning",
        "seaState": "Rough" if scenario in ("S09", "S10") else "Calm",
        "pieces": [{"type": "buoy", "x": seed % 30, "z": 10}],
    })
    _write_json(m_dir / "EnvironmentMetadata" / f"{scenario}.json", {
        "revision": "MaritimeV1.2",
        "region": {"x": 0, "y": 10, "width": 140, "height": 140},
    })
    _write_json(m_dir / "capture_settings.json", {
        "revision": "1.4.2", "mode": "Collection", "portTask": True, "protocol_id": "sensor_based", "queueLimit": 10,
    })

    target_id = "DYN_01"
    instance_id = f"{scenario}_inst_{seed}"
    usv_counts, assignments, cam_rows, instances_rows, nav_rows = [], [], [], [], []
    pose_ticks = set()

    for b in boats_cfg:
        u = b["id"]
        role = b["role"]
        w, h = b["camera"]["width"], b["camera"]["height"]
        aid = f"{mission_id}/{u}/0"
        assignments.append({
            "usv_id": u, "role_id": role, "rotation": rotation, "role_assignment_id": aid,
            "effective_ns": _ns(epoch, 0, hz), "end_ns": -1, "simulation_tick": 0,
        })
        assignments.append({
            "usv_id": u, "role_id": role, "rotation": rotation, "role_assignment_id": aid,
            "effective_ns": _ns(epoch, 0, hz), "end_ns": _ns(epoch, total_ticks, hz), "simulation_tick": total_ticks,
        })
        rgb_hz = b["camera"]["hz"]
        rgb_count = round(seconds * rgb_hz)
        gps_count = round(seconds * b["gps"]["hz"])
        imu_count = round(seconds * b["imu"]["hz"])

        rgb_rows, role_events, task_events = [], [], []
        for idx in range(rgb_count):
            tick = idx * (hz // rgb_hz)
            fid = idx + 1
            utc = _utc(epoch, tick, hz)
            fname = f"frame_{fid:06d}.png"
            rc = role_colors[role]
            _make_png(m_dir / u / "RGB" / fname, w, h, (min(255, rc[0] + fid * 2), rc[1], rc[2], 255))
            pose_ticks.add(tick)
            rgb_rows.append({
                "mission_id": mission_id, "usv_id": u, "timestamp_utc": utc, "simulation_tick": tick,
                "elapsed_s": f"{tick / hz:.9f}", "scenario_id": scenario, "sensor_id": "rgb",
                "frame_id": fid, "file": fname, "width_px": w, "height_px": h,
                "vertical_fov_deg": b["camera"]["verticalFovDeg"],
            })
            role_events.append({
                "mission_id": mission_id, "scenario_id": scenario, "usv_id": u, "role_id": role,
                "role_assignment_id": aid, "rotation": rotation, "frame_id": fid,
                "event_type": next(r["recording_policy"] for r in policy["roles"] if r["role_id"] == role),
                "timestamp_ns": _ns(epoch, tick, hz), "simulation_tick": tick,
            })
            cam_rows.append({
                "mission_id": mission_id, "usv_id": u, "scenario_id": scenario, "sensor_id": "rgb",
                "frame_id": fid, "timestamp_utc": utc, "width": w, "height": h,
                "fx": 50.0, "fy": 50.0, "cx": w / 2.0, "cy": h / 2.0, "hfov_deg": 65.0, "vfov_deg": 50.0,
                "mount_x": 0.0, "mount_y": 2.5, "mount_z": 1.0,
                "mount_qx": 0.0, "mount_qy": 0.0, "mount_qz": 0.0, "mount_qw": 1.0,
                "world_x": 0.0, "world_y": 2.5, "world_z": -20.0,
                "world_qx": 0.0, "world_qy": 0.0, "world_qz": 0.0, "world_qw": 1.0,
            })

            # Engineer rich per-role visibility patterns:
            # - R: frame 1 clear, frame 2 insufficient_evidence (<32 px), frame 3 empty negative, frame 4 difficult occluded
            # - T: target partially occluded around frames 5..7 then reacquired
            visible = True
            occ = 0.0
            trunc = False
            bbox = [10, 10, 26, 26]
            proj = 256
            vis_px = 256
            if role == "target_recognition":
                if fid == 2:
                    bbox = [12, 12, 16, 16]
                    proj = 16
                    vis_px = 16
                elif fid == 3:
                    visible = False
                    bbox = []
                    proj = 0
                    vis_px = 0
                elif fid == 4:
                    bbox = [20, 12, 36, 28]
                    occ = 0.35
                    proj = 256
                    vis_px = 166
            elif role == "target_tracking":
                if fid in (5, 6):
                    visible = False
                    bbox = []
                    proj = 180
                    vis_px = 0
                    occ = 1.0
                elif fid == 7:
                    bbox = [22 + fid, 12, 38 + fid, 28]
                    occ = 0.3
                    proj = 256
                    vis_px = 179
                else:
                    bbox = [10 + fid, 12, 26 + fid, 28]

            mask_rel = ""
            if proj > 0:
                mask_rel = f"GroundTruth/Masks/{u}/frame_{fid:06d}_{target_id}.png"
                if visible:
                    _make_mask(m_dir / mask_rel, w, h, bbox)
                else:
                    _make_png(m_dir / mask_rel, w, h, (255, 0, 0, 255))

            instances_rows.append({
                "mission_id": mission_id, "scenario_id": scenario, "usv_id": u, "role_id": role,
                "frame_id": fid, "simulation_tick": tick, "timestamp_utc": utc,
                "image_ref": f"{u}/RGB/{fname}", "mask_ref": mask_rel,
                "target_id": target_id, "instance_id": instance_id,
                "asset": asset, "visual_class": vessel_class, "motion": "Voyage",
                "position": {"x": 0.1, "y": 1.0, "z": 10.0 + tick * 0.05},
                "velocity": {"x": 0.5, "y": 0.0, "z": 2.5},
                "dimensions": {"x": 4.0, "y": 3.0, "z": 10.0},
                "heading_deg": 10.0, "aspect_deg": 45.0, "distance_m": 35.0,
                "visible_pixels": vis_px, "projected_pixels": proj,
                "target_visible": visible, "truncated": trunc, "occlusion_ratio": occ,
                "bbox_xyxy": bbox,
            })
            nav_rows.append({"usv_id": u, "simulation_tick": tick, "avoidance": "None"})
            task_events.append({
                "mission_id": mission_id, "scenario_id": scenario, "usv_id": u, "role_id": role,
                "task_id": f"{mission_id}/port", "event_id": f"{u}/{tick}", "parent_event_id": "",
                "correlation_id": "", "protocol_id": "sensor_based", "local_track_id": f"{u}-L10",
                "source_type": "simulated_radar_rule", "event_type": "PATROL",
                "completion_status": "observed", "action": "None", "simulation_tick": tick,
                "frame_id": fid, "measurement_tick": tick, "rgb_tick": tick,
                "timestamp_ns": _ns(epoch, tick, hz), "observation": {"x": 0.5, "z": 10.0, "vx": 0.5, "vz": 2.5, "sample": tick, "candidate": "cue-10", "result": "moving_contact"},
                "candidate_bbox": bbox if (role == "target_recognition" and bbox) else [],
                "bbox_source": "bearing_gate_unverified",
            })

        _write_csv(m_dir / u / "RGB/frames.csv", list(rgb_rows[0].keys()), rgb_rows)
        _write_jsonl(m_dir / u / "RoleEvents.jsonl", role_events)
        _write_jsonl(m_dir / u / "TaskEvents.jsonl", task_events)

        gps_rows = [{
            "mission_id": mission_id, "usv_id": u, "timestamp_utc": _utc(epoch, idx * (hz // b["gps"]["hz"]), hz),
            "simulation_tick": idx * (hz // b["gps"]["hz"]), "scenario_id": scenario, "sensor_id": "gps",
            "frame_id": idx + 1, "source": "SIM_GPS", "longitude_deg": 120.0, "latitude_deg": 30.0, "altitude_wgs84_m": 2.0,
        } for idx in range(gps_count)]
        _write_csv(m_dir / u / "GPS/gps.csv", list(gps_rows[0].keys()), gps_rows)
        _write_csv(m_dir / u / "GroundTruth/gps.csv", list(gps_rows[0].keys()), gps_rows)

        imu_rows = [{
            "mission_id": mission_id, "usv_id": u, "timestamp_utc": _utc(epoch, idx * (hz // b["imu"]["hz"]), hz),
            "simulation_tick": idx * (hz // b["imu"]["hz"]), "scenario_id": scenario, "sensor_id": "imu",
            "frame_id": idx + 1, "source": "SIM_IMU", "qx": 0.0, "qy": 0.0, "qz": 0.0, "qw": 1.0,
            "gyro_body_x_rad_s": 0.0, "gyro_body_y_rad_s": 0.0, "gyro_body_z_rad_s": 0.0,
            "linear_accel_body_x_m_s2": 0.0, "linear_accel_body_y_m_s2": 0.0, "linear_accel_body_z_m_s2": 0.0,
        } for idx in range(imu_count)]
        _write_csv(m_dir / u / "IMU/imu.csv", list(imu_rows[0].keys()), imu_rows)
        _write_csv(m_dir / u / "GroundTruth/imu.csv", list(imu_rows[0].keys()), imu_rows)

        state_rows = [{
            "simulation_tick": idx, "world_x_m": 0.0, "world_y_m": 0.0,
            "world_z_m": -20.0 + idx * 0.02, "heading_deg": 0.0, "speed_m_s": 1.0,
        } for idx in range(total_ticks)]
        _write_csv(m_dir / u / "Platform/state.csv", list(state_rows[0].keys()), state_rows)
        usv_counts.append({"usvId": u, "role": role, "rgb": rgb_count, "gps": gps_count, "imu": imu_count, "platform": total_ticks})

    # Causal messages: PEER_STATUS + full S->R->T->S chain
    msgs = {u: [] for u in boats_order}
    u_s, u_r, u_t = inv_role["environment_search"], inv_role["target_recognition"], inv_role["target_tracking"]

    def _add_status(src, dst, send_tick=0, recv_tick=10):
        mid = f"{mission_id}/{src}/{dst}/{send_tick}"
        s_ns = _ns(epoch, send_tick, hz)
        r_ns = _ns(epoch, recv_tick, hz)
        pkt = {
            "mission_id": mission_id, "scenario_id": scenario, "usv_id": src, "message_id": mid,
            "correlation_id": mid, "parent_message_id": "", "sender": src, "recipient": dst,
            "source_usv_id": src, "destination_usv_id": dst,
            "source_role_id": role_map[src], "destination_role_id": role_map[dst],
            "message_type": "PEER_STATUS", "data_source": "sensor_measurement", "direction": "send",
            "event_order": 4, "send_tick": send_tick, "simulation_tick": send_tick,
            "frame_id": 1 + send_tick * cam_specs[role_map[src]]["hz"] // hz,
            "timestamp_utc": _utc(epoch, send_tick, hz),
            "payload": f"rgb_count={1 + send_tick * cam_specs[role_map[src]]['hz'] // hz}",
            "payload_size_bytes": 11, "creation_timestamp_ns": s_ns, "send_timestamp_ns": s_ns,
            "receive_timestamp_ns": -1, "available_timestamp_ns": -1, "expiry_timestamp_ns": s_ns + 1_500_000_000,
            "packet_lost": False, "delivery_status": "queued", "latency_ms": -1,
        }
        recv = dict(pkt, usv_id=dst, direction="receive", event_order=1, simulation_tick=recv_tick,
                    timestamp_utc=_utc(epoch, recv_tick, hz), receive_timestamp_ns=r_ns - 1_000_000,
                    available_timestamp_ns=r_ns, delivery_status="delivered", latency_ms=(recv_tick - send_tick) * 20)
        msgs[src].append(pkt)
        msgs[dst].append(recv)

    def _add_task(src, dst, mtype, serial, send_tick, recv_tick, result, parent="", corr=""):
        mid = f"{mission_id}/{src}/task/{serial}"
        corr_id = corr or mid
        s_ns = _ns(epoch, send_tick, hz)
        r_ns = _ns(epoch, recv_tick, hz)
        payload = json.dumps({"x": 0.5, "z": 10.0, "vx": 0.5, "vz": 2.5, "sample": max(0, send_tick - 5), "candidate": "cue-10", "result": result})
        pkt = {
            "mission_id": mission_id, "scenario_id": scenario, "usv_id": src, "message_id": mid,
            "correlation_id": corr_id, "parent_message_id": parent, "sender": src, "recipient": dst,
            "source_usv_id": src, "destination_usv_id": dst,
            "source_role_id": role_map[src], "destination_role_id": role_map[dst],
            "message_type": mtype, "data_source": "rule_based_estimate", "direction": "send",
            "event_order": 4, "send_tick": send_tick, "simulation_tick": send_tick,
            "frame_id": 1 + send_tick * cam_specs[role_map[src]]["hz"] // hz,
            "timestamp_utc": _utc(epoch, send_tick, hz), "payload": payload, "payload_size_bytes": len(payload),
            "creation_timestamp_ns": s_ns, "send_timestamp_ns": s_ns,
            "receive_timestamp_ns": -1, "available_timestamp_ns": -1, "expiry_timestamp_ns": s_ns + 1_500_000_000,
            "packet_lost": False, "delivery_status": "queued", "latency_ms": -1,
        }
        recv = dict(pkt, usv_id=dst, direction="receive", event_order=1, simulation_tick=recv_tick,
                    timestamp_utc=_utc(epoch, recv_tick, hz), receive_timestamp_ns=r_ns - 1_000_000,
                    available_timestamp_ns=r_ns, delivery_status="delivered", latency_ms=(recv_tick - send_tick) * 20)
        msgs[src].append(pkt)
        msgs[dst].append(recv)
        return mid, corr_id

    _add_status(u_r, u_s, 0, 10)
    # S -> R delivered before R frame 2 (tick 50)
    m1, c1 = _add_task(u_s, u_r, "RECOGNITION_REQUEST", 1, 25, 35, "unclassified")
    # R -> T delivered before T frame 6 (tick 50)
    m2, _ = _add_task(u_r, u_t, "TRACKING_REQUEST", 1, 40, 48, "track_unclassified_contact", parent=m1, corr=c1)
    # T -> S delivered before S frame 4 (tick 75)
    _add_task(u_t, u_s, "TRACKING_LOST", 1, 60, 68, "no_association", parent=m2, corr=c1)

    for u, recs in msgs.items():
        _write_jsonl(m_dir / u / "Communication/messages.jsonl", recs)

    all_pose_ticks = sorted(set(pose_ticks) | {t + 50 for t in pose_ticks})
    pose_rows = [{
        "mission_id": mission_id, "simulation_tick": t, "target_id": target_id,
        "timestamp_utc": _utc(epoch, t, hz), "x": 0.1, "y": 1.0, "z": 10.0 + t * 0.05,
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


class TestRole14Step2(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name).resolve()
        self.cfg_path = _create_storage_config(self.tmp_path)
        self.old_env = os.environ.get("HMR_USV_STORAGE")
        os.environ["HMR_USV_STORAGE"] = str(self.cfg_path)
        self.store_raw = self.tmp_path / "store/02_Raw_Data"
        self.store_roles = self.tmp_path / "store/04_Role_Datasets"

    def tearDown(self):
        if self.old_env is None:
            os.environ.pop("HMR_USV_STORAGE", None)
        else:
            os.environ["HMR_USV_STORAGE"] = self.old_env
        self.tmp.cleanup()

    def test_full_multi_scenario_step2_pipeline(self):
        from role14_build import build
        from role14_verify import verify
        from role14_prompts import format_vlm_messages, export_vlm_sft_jsonl
        from role14_stats import analyze_release
        from role14_loader import Release
        from role14_access import get_inference_input

        specs = [
            ("S01", "Mission_20261219T090100000Z_11111111111111111111111111111111", 1001, "ContainerShip", "boat-cargo-a", "A"),
            ("S02", "Mission_20261219T090200000Z_22222222222222222222222222222222", 1002, "Tug", "boat-tow-a", "B"),
            ("S03", "Mission_20261219T090300000Z_33333333333333333333333333333333", 1003, "FishingBoat", "boat-fishing-small", "C"),
            ("S04", "Mission_20261219T090400000Z_44444444444444444444444444444444", 1004, "PatrolBoat", "boat-speed-j", "D"),
            ("S09", "Mission_20261219T090900000Z_99999999999999999999999999999999", 2009, "Rescue", "boat-rescue-a", "A"),
            ("S10", "Mission_20261219T091000000Z_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", 2010, "MerchantShip", "boat-merchant-a", "B"),
        ]
        m_dirs = [
            _create_rich_mission(self.store_raw, scenario=sc, mission_id=mid, seed=seed,
                                 vessel_class=vc, asset=asset, rotation=rot)
            for sc, mid, seed, vc, asset, rot in specs
        ]
        build_cfg = json.loads((ROOT / "Configs/role_build.json").read_text(encoding="utf-8"))
        out_dir = self.store_roles / "Role14/Step2Multi"
        build(m_dirs, out_dir, copy.deepcopy(build_cfg))

        # 1. Verify all 4 splits populated with zero overlaps
        rel = Release(out_dir)
        splits_seen = {g["split"] for g in rel.groups}
        self.assertEqual(splits_seen, {"train", "val", "test", "ood_test"})

        # 2. Verify all new structured multi-subtasks exist across splits
        tasks_by_role = {"S": set(), "R": set(), "T": set()}
        collab_msg_types = set()
        for d_key in ("S", "R", "T"):
            for sp in ("train", "val", "test", "ood_test"):
                for row, a in rel.checked(d_key, sp, preview=True):
                    tasks_by_role[d_key].add(row["task_type"])
                    inp = get_inference_input(row, a)
                    for m in inp["received_messages"]:
                        collab_msg_types.add(m["message_type"])

        self.assertTrue({"region_assessment", "blind_region_assessment", "candidate_discovery"}.issubset(tasks_by_role["S"]))
        self.assertTrue({"vessel_classification", "hard_negative_rejection", "insufficient_evidence_rejection", "candidate_verification"}.issubset(tasks_by_role["R"]))
        self.assertTrue({"motion_understanding", "occlusion_reasoning", "cross_usv_handoff"}.issubset(tasks_by_role["T"]))
        self.assertTrue({"PEER_STATUS", "RECOGNITION_REQUEST", "TRACKING_REQUEST", "TRACKING_LOST"}.issubset(collab_msg_types))

        # 3. Verify negative-injection suite including unauthorized_role_message & truth_task_payload
        vres = verify(out_dir)
        self.assertIn("unauthorized_role_message", vres["negative_rejected"])
        self.assertIn("truth_task_payload", vres["negative_rejected"])

        # 4. Verify VLM prompt adapter across all 3 modes and 3 image formats
        sample_row, sample_arch = next(rel.checked("R", "train", preview=True))
        sample_inp = get_inference_input(sample_row, sample_arch)
        for mode in ("role_specialized", "mixed_no_role", "mixed_with_role"):
            for img_fmt in ("bytes", "pil", "base64"):
                msgs = format_vlm_messages(
                    sample_inp,
                    role_id=sample_row["role_id"] if mode != "mixed_no_role" else None,
                    mode=mode,
                    image_format=img_fmt,
                    answer=sample_row["supervision"]["answer"],
                )
                self.assertEqual([m["role"] for m in msgs], ["system", "user", "assistant"])
                parsed = json.loads(msgs[2]["content"])
                self.assertEqual(parsed, sample_row["supervision"]["answer"])

        sft_out = self.tmp_path / "sft_R_train.jsonl"
        exported = export_vlm_sft_jsonl(out_dir, "R", "train", sft_out, mode="role_specialized", preview=True)
        self.assertGreater(exported, 0)
        first_rec = json.loads(sft_out.read_text(encoding="utf-8").splitlines()[0])
        self.assertTrue((self.store_raw / first_rec["images"][0]).is_file())

        # 5. Verify dataset stats & role-divergence audit
        stats = analyze_release(out_dir, preview=True, run_verify=True)
        self.assertEqual(stats["cross_split_overlaps"]["seeds"], 0)
        self.assertEqual(stats["cross_split_overlaps"]["instances"], 0)
        for pair in ("S_R", "S_T", "R_T"):
            self.assertEqual(stats["cross_role_divergence"][pair]["task_jaccard"], 0.0)
            self.assertGreater(stats["cross_role_divergence"][pair]["rgb_jsd"], 0.0)
        self.assertIn("Rescue", stats["role_specific_metrics"]["R"]["ood_unseen_classes"])
        self.assertTrue((out_dir / "quality_validation.json").is_file())
        self.assertTrue((out_dir / "DATASET_VALIDATION_REPORT.md").is_file())

    def test_batch_plan_dry_run(self):
        proc = subprocess.run(
            [sys.executable, "-B", str(TOOLS / "role14_batch.py"), "--dry-run"],
            cwd=str(ROOT), capture_output=True, text=True, check=True,
        )
        summary = json.loads(proc.stdout)
        self.assertEqual(summary["total_jobs"], 30)
        self.assertEqual(summary["domains"], {"ID": 24, "OOD": 6})
        self.assertEqual(summary["id_rotations"], {"A": 4, "B": 4, "C": 4, "D": 4, "E": 4, "F": 4})
        self.assertEqual(len(summary["commands"]), 30)


if __name__ == "__main__":
    unittest.main()
