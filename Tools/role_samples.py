"""Construct supervision from Unity measurements, never from model predictions."""
from bisect import bisect_right
import math

import numpy as np
from PIL import Image

from input_policy import CHANNELS, field
from stage2_qa import check

TASKS = {
    "Dataset_S": ["scene_understanding", "search_region_assessment", "target_discovery",
                  "first_discovery", "duplicate_discovery", "search_coverage"],
    "Dataset_R": ["object_classification", "fine_grained_recognition", "attribute_recognition",
                  "unknown_object_recognition"],
    "Dataset_T": ["track_continuity", "motion_state_analysis", "occlusion_reasoning",
                  "target_reacquisition", "cross_usv_handoff"],
}


def rgb_path(mission, boat, frame):
    return f"media/{mission}/{boat}/RGB/{frame['file']}"


def observation(m, b, frames):
    boat = b["id"]
    decision = frames[-1]["timestamp_utc"]
    fields = [field("rgb", boat, f["timestamp_utc"], decision,
                    dict(path=rgb_path(m.name, boat, f), frame_id=int(f["frame_id"]), role=b["role"]))
              for f in frames]
    for sensor in ("gps", "imu"):
        ticks, samples = m.sensors[boat, sensor]
        index = bisect_right(ticks, int(frames[-1]["simulation_tick"])) - 1
        check(index >= 0, "No causal sensor reading")
        record = samples[index]
        value = {k: float(record[k]) if record[k] else None for k in sorted(CHANNELS[sensor][2])}
        fields.append(field(sensor, boat, record["timestamp_utc"], decision, value))
    return fields


def base(m, b, dataset, frames, suffix):
    f = frames[-1]
    return dict(dataset=dataset, sample_id=f"{m.name}/{b['id']}/{f['frame_id']}/{suffix}",
                mission_id=m.name, scenario_id=m.research["scenarioId"],
                experiment_id=m.research["experimentId"], batch_id=m.research["batchId"],
                usv_id=b["id"], role=b["role"], frame_id=int(f["frame_id"]),
                simulation_tick=int(f["simulation_tick"]), timestamp_utc=f["timestamp_utc"],
                decision_timestamp=f["timestamp_utc"], split=m.split,
                provenance_ref=f"evidence/{m.name}/provenance.json",
                ground_truth_ref=f"evidence/{m.name}/visibility.jsonl",
                local_observation=observation(m, b, frames))


def bounds(row):
    return [int(x) for x in row["bbox"].split()] if row["bbox"] else None


def visibility(row):
    if not int(row["reference_pixels"]):
        return "outside_or_subpixel"
    if not int(row["visible_pixels"]):
        return "occluded"
    return "partial" if float(row["occlusion_ratio"]) > 0 else "visible"


def footprint(camera, area, distance, size):
    """Grid centers on the mean water plane, in camera frustum and range. No occlusion claim."""
    axis = ((np.arange(size) + .5) / size - .5) * area
    x, z = np.meshgrid(axis, axis)
    delta = np.column_stack([x.ravel(), np.zeros(x.size), z.ravel()])
    delta -= np.array([float(camera["world_" + k]) for k in "xyz"])
    q = np.array([float(camera["world_q" + k]) for k in "xyzw"])
    check(abs(np.linalg.norm(q) - 1) < .001, "Camera attitude not normalized")
    # Inverse Unity quaternion maps world rays to local camera space (+Z forward).
    axis = -q[:3]
    uv = 2 * np.cross(axis, delta)
    local = delta + q[3] * uv + np.cross(axis, uv)
    inside = (local[:, 2] > 0) & (np.linalg.norm(delta, axis=1) <= distance)
    for i, (focal, dim) in enumerate([("fx", "width"), ("fy", "height")]):
        inside &= np.abs(local[:, i]) * float(camera[focal]) <= local[:, 2] * float(camera[dim]) / 2
    return set(np.flatnonzero(inside).tolist())


def search_samples(m, b, out):
    boat = b["id"]
    area = m.search["areaMeters"]
    radius = m.search["detectionRangeMeters"]
    size = m.policy["grid_size"]
    region = dict(area_m=area, detection_range_m=radius, grid_size=size)
    covered = set()
    encountered = set()
    for f in m.frames[boat]:
        key = boat, f["frame_id"]
        cells = footprint(m.cameras[key], area, radius, size)
        added = cells - covered
        covered.update(cells)
        visible, events = [], []
        for r in m.objects[key]:
            target = r["target_id"]
            if not int(r["visible_pixels"]):
                continue
            visible.append(dict(target_id=target, bbox=bounds(r),
                                visible_ratio=float(r["visible_ratio"]), distance=float(r["target_distance"])))
            if float(r["target_distance"]) > radius:
                continue
            event = m.discovery[(*key, target)]
            if target in encountered:
                kind = "continued_observation"
            elif event["first_discovery"] == "1":
                kind = "first_discovery"
            else:
                kind = "duplicate_discovery"
            events.append(dict(target_id=target, event=kind))
            encountered.add(target)
        if key in m.invalid:
            continue
        yield dict(base(m, b, "Dataset_S", [f], "search"), image_ref=rgb_path(m.name, boat, f),
                   target_id=[r["target_id"] for r in visible], visible_targets=visible,
                   discovery_event=events, search_region=region, tasks=TASKS["Dataset_S"],
                   scene_understanding=dict(visible_count=len(visible), condition=m.condition),
                   coverage_state=dict(method="camera_frustum_water_plane", current_cells=sorted(cells),
                                       new_cells=sorted(added), covered_cells=len(covered),
                                       fraction=len(covered) / size**2))


def viewing_angle(camera, pose):
    dx = float(camera["world_x"]) - float(pose["x"])
    dz = float(camera["world_z"]) - float(pose["z"])
    check(math.hypot(dx, dz) > 1e-6, "Degenerate viewpoint")
    azimuth = math.degrees(math.atan2(dx, dz))
    return abs((azimuth - float(pose["heading_deg"]) + 180) % 360 - 180)


def recognition_samples(m, b, out):
    boat = b["id"]
    for f in m.frames[boat]:
        key = boat, f["frame_id"]
        if key in m.invalid:
            continue
        for r in m.objects[key]:
            target = r["target_id"]
            pixels = int(r["visible_pixels"])
            if not pixels:
                continue
            check(m.materials.get(target) == {"WAM-V"} and m.wamv_verified,
                  "Target class has no verified VRX inventory")
            bbox = bounds(r)
            src = rgb_path(m.name, boat, f)
            crop = f"evidence/{m.name}/crops/{boat}_{f['frame_id']}_{target}.png"
            (out / crop).parent.mkdir(parents=True, exist_ok=True)
            with Image.open(m.path / boat / "RGB" / f["file"]) as image:
                image.crop(bbox).save(out / crop)
            limited = r["truncated"] == "1" or float(r["occlusion_ratio"]) > .25
            quality = "limited" if limited else "clear"
            if pixels < m.policy["recognition_min_pixels"]:
                quality = "insufficient"
            tasks = TASKS["Dataset_R"][:3] if quality != "insufficient" else ["unknown_object_recognition"]
            angle = viewing_angle(m.cameras[key], m.poses[target, r["timestamp_utc"]])
            aspect = "bow" if angle < 45 else "stern" if angle > 135 else "beam"
            yield dict(base(m, b, "Dataset_R", [f], target), image_ref=src, target_crop_ref=crop,
                       target_id=target, instance_id=m.instances[target], bbox=bbox, tasks=tasks,
                       class_id="vrx_wamv", class_name="WAM-V",
                       attributes=dict(asset="VRX", hull="twin_pontoon", model="WAM-V", aspect=aspect,
                                       visual_status="abstain" if quality == "insufficient" else "known"),
                       target_pixel_area=pixels, distance=float(r["target_distance"]),
                       view_angle=angle,
                       occlusion_ratio=float(r["occlusion_ratio"]), truncation=r["truncated"] == "1",
                       annotation_quality=quality)


def motion(pose):
    return dict(speed_m_s=math.hypot(float(pose["vx"]), float(pose["vz"])),
                acceleration_m_s2=math.hypot(float(pose["ax"]), float(pose["az"])),
                heading_deg=float(pose["heading_deg"]))


def event_chain(m, target, boat, times):
    local = {i for i, e in enumerate(m.events)
             if e["target_id"] == target and e["observer_usv_id"] == boat and e["timestamp_utc"] in times}
    linked = set(local)
    for i in local:
        event = m.events[i]
        if event["event"] not in ("associated", "reacquired"):
            continue
        # Include the actual reported subject even for a failed association.
        for j, source in enumerate(m.events[:i]):
            if source["event"] == "reported" and source["token"] == event["token"]:
                linked.add(j)
                for k in range(j + 1, i):
                    lost = m.events[k]
                    if (lost["event"] == "lost" and lost["target_id"] == source["target_id"]
                            and lost["observer_usv_id"] == source["observer_usv_id"]):
                        linked.add(k)
    return [f"evidence/{m.name}/events/{i}.json" for i in sorted(linked)]


def tracking_samples(m, b, out):
    boat = b["id"]
    frames = m.frames[boat]
    hz = b["camera"]["hz"]
    width = max(2, int(m.policy["track_window_seconds"] * hz))
    # Fixed temporal boundaries, independent of visibility and future events.
    for start in range(0, len(frames), width):
        window = frames[start:start + width]
        if len(window) < 2 or any((boat, f["frame_id"]) in m.invalid for f in window):
            continue
        times = [f["timestamp_utc"] for f in window]
        for target in sorted(m.instances):
            labels = [m.by_target[boat, f["frame_id"], target] for f in window]
            if sum(bool(r["bbox"]) for r in labels) < 2:
                continue
            track = f"{m.name}/{boat}/{target}"
            refs = event_chain(m, target, boat, times)
            forecast = None
            if start + len(window) < len(frames):
                nxt = frames[start + len(window)]
                if (boat, nxt["frame_id"]) not in m.invalid:
                    t = nxt["timestamp_utc"]
                    pose = m.poses[target, t]
                    forecast = dict(label_timestamp=t, position_m=[float(pose[k]) for k in "xyz"])
            yield dict(base(m, b, "Dataset_T", window, target), sequence_id=f"{track}/{start + 1}",
                       target_id=target, instance_id=m.instances[target], track_id=track,
                       observation_usv=boat, timestamp_sequence=times, tasks=TASKS["Dataset_T"],
                       frame_ids=[int(f["frame_id"]) for f in window],
                       ordered_frame_refs=[rgb_path(m.name, boat, f) for f in window],
                       bbox_sequence=[bounds(r) for r in labels],
                       visibility_sequence=[visibility(r) for r in labels],
                       motion_sequence=[motion(m.poses[target, t]) for t in times],
                       trajectory_ref=f"evidence/{m.name}/trajectory.jsonl",
                       event_refs=refs, forecast=forecast)


BUILDERS = {"Dataset_S": search_samples, "Dataset_R": recognition_samples,
            "Dataset_T": tracking_samples}
