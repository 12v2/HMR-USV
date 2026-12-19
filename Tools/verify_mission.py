"""Verify the output of a completed HMR-USV Play Mode run."""
import argparse
import csv
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import struct


def check(condition, message):
    if not condition:
        raise ValueError(message)


def png_size(path):
    with path.open("rb") as stream:
        header = stream.read(24)
    check(header[:8] == b"\x89PNG\r\n\x1a\n" and header[12:16] == b"IHDR", path)
    return struct.unpack(">II", header[16:24])


def rows(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def verify(root, mission, *, only_boat=None):
    pointer = root / "latest_mission.txt"
    current = pointer.read_text().strip() if pointer.exists() else None
    check(mission or current, "No mission selected")
    mission = mission or current
    archive = root / mission
    report = json.loads((archive / "mission_report.json").read_text())
    config = json.loads((archive / "mission_config.json").read_text())
    check(report["missionId"] == mission and report["status"] == "Completed", "Incomplete mission")
    check(report["scene"] == "MainOcean" and report["unityVersion"] == "6000.3.23f1", "Scene or editor mismatch")
    check(not report["latestPublicationError"], report["latestPublicationError"])
    check(png_size(archive / report["overviewPath"]) ==
          (config["overviewWidth"], config["overviewHeight"]), "Wrong overview size")

    epoch = datetime.fromisoformat(report["epochUtc"])
    hz = config["simulationHz"]
    total_ticks = math.ceil(config["durationSeconds"] * hz)
    print(f"{mission} | {epoch.isoformat()} | {report['elapsedSeconds']:g} simulation seconds")
    camera_configs = set()
    for boat, counts in zip(config["usvs"], report["usvs"], strict=True):
        boat_id = boat["id"]
        if only_boat is not None and boat_id != only_boat:
            continue
        check(boat_id == counts["usvId"] and boat["role"] == counts["role"], "Boat identity mismatch")
        directory = archive / boat_id
        camera = boat["camera"]
        camera_configs.add((camera["width"], camera["height"], camera["verticalFovDeg"], camera["hz"]))
        streams = (
            ("rgb", "RGB/frames.csv", camera["hz"]),
            ("gps", "GPS/gps.csv", boat["gps"]["hz"]),
            ("imu", "IMU/imu.csv", boat["imu"]["hz"]),
            ("platform", "Platform/state.csv", config["platformHz"]),
        )
        for stream, path, rate in streams:
            samples = rows(directory / path)
            ticks = range(0, total_ticks, hz // rate)
            check(len(samples) == len(ticks) == counts[stream], f"{boat_id} {stream} count")
            if mission == current:
                check((root / boat_id / path).read_bytes() == (directory / path).read_bytes(), f"Latest {path}")
            for index, (sample, tick) in enumerate(zip(samples, ticks, strict=True), 1):
                timestamp = datetime.fromisoformat(sample["timestamp_utc"])
                elapsed = tick / hz
                check(sample["mission_id"] == mission and sample["usv_id"] == boat_id, "Row identity")
                check(int(sample["simulation_tick"]) == tick and
                      math.isclose(float(sample["elapsed_s"]), elapsed, abs_tol=1e-8) and
                      abs(timestamp - (epoch + timedelta(seconds=elapsed))) <= timedelta(microseconds=1),
                      f"{boat_id} {stream} timestamp mismatch")
                if stream == "gps":
                    origin = config["origin"]
                    check(sample["source"] == "SIM_GPS" and
                          abs(float(sample["latitude_deg"]) - origin["latitudeDeg"]) < 0.005 and
                          abs(float(sample["longitude_deg"]) - origin["longitudeDeg"]) < 0.005 and
                          bool(sample["altitude_wgs84_m"]) == boat["gps"]["altitudeAvailable"], "Invalid GPS fix")
                    if sample["altitude_wgs84_m"]:
                        check(math.isfinite(float(sample["altitude_wgs84_m"])), "Invalid GPS altitude")
                elif stream == "imu":
                    fields = [name for name in sample if name.startswith(
                        ("q", "gyro_", "linear_accel_", "specific_force_"))]
                    check(sample["source"] == "SIM_IMU" and
                          math.isclose(sum(float(sample[k]) ** 2 for k in ("qx", "qy", "qz", "qw")), 1,
                                       abs_tol=1e-4) and
                          len(fields) == 13 and all(math.isfinite(float(sample[k])) for k in fields),
                          "Invalid IMU reading")
                elif stream == "platform":
                    check(sample["mission_status"] == "Collecting" and
                          sample["role"] == boat["role"] and float(sample["speed_m_s"]) >= 0,
                          "Invalid platform state")
                elif stream == "rgb":
                    name = f"frame_{index:06}.png"
                    check(sample["file"] == name and int(sample["frame_id"]) == index and
                          (int(sample["width_px"]), int(sample["height_px"])) ==
                          (camera["width"], camera["height"]) and
                          float(sample["vertical_fov_deg"]) == camera["verticalFovDeg"] and
                          png_size(directory / "RGB" / name) == (camera["width"], camera["height"]),
                          "Invalid RGB frame")
                    if mission == current:
                        check(png_size(root / boat_id / "RGB" / name) == (camera["width"], camera["height"]),
                              "Latest RGB frame missing or invalid")
        check(len(list((directory / "RGB").glob("*.png"))) == counts["rgb"], "Unexpected PNG count")
        print(f"{boat_id}: {counts['rgb']} PNG, {counts['gps']} GPS, {counts['imu']} IMU, "
              f"{counts['platform']} state rows")
    expected = 1 if only_boat is not None else 3
    check(len(camera_configs) == expected and len(report["usvs"]) == 3, "Unexpected camera configurations")
    print("PASS: all RGB dimensions, sample counts, mission IDs, UTC timelines and latest views verified")


from hmr_storage import paths, arg
if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("collection_root", type=arg("raw",False))
    parser.add_argument("mission_id", nargs="?")
    args = parser.parse_args()
    verify(args.collection_root, args.mission_id)
