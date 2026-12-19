"""Causal, typed, local observation records. Supervision never enters this API."""
import math
import re
from datetime import datetime, timezone
from pathlib import PurePosixPath

from stage2_qa import check

BOATS = {"USV_01", "USV_02", "USV_03"}
ROLES = {"environment_search", "target_recognition", "target_tracking"}
FIELDS = {"source_type", "source_usv", "source_sensor", "observation_timestamp",
          "arrival_timestamp", "decision_timestamp", "information_scope",
          "allowed_for_inference", "value"}
CHANNELS = {
    "rgb": ("camera", "local", {"path", "frame_id", "role"}),
    "gps": ("simulated_observation", "local", {"longitude_deg", "latitude_deg", "altitude_wgs84_m"}),
    "imu": ("simulated_observation", "local", {
        "qx", "qy", "qz", "qw", "gyro_body_x_rad_s", "gyro_body_y_rad_s", "gyro_body_z_rad_s",
        "linear_accel_body_x_m_s2", "linear_accel_body_y_m_s2", "linear_accel_body_z_m_s2"}),
    "p2p": ("peer_status", "received", {"recipient", "speed_m_s", "heading_deg"}),
}


def instant(value):
    """Exact UTC in 100 ns units, including the seventh Unity fractional digit."""
    match = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d{1,7}))?Z", value)
    check(match, "Expected UTC timestamp")
    dt = datetime.fromisoformat(match[1]).replace(tzinfo=timezone.utc)
    return int(dt.timestamp()) * 10_000_000 + int((match[2] or "").ljust(7, "0"))


def field(sensor, source, observed, decision, value, *, arrived=None):
    kind, scope, _ = CHANNELS[sensor]
    return dict(source_sensor=sensor, source_usv=source, source_type=kind,
                observation_timestamp=observed, arrival_timestamp=arrived or observed,
                decision_timestamp=decision, information_scope=scope,
                allowed_for_inference=True, value=value)


def check_prediction(label_time, decision):
    check(instant(label_time) > instant(decision), "Forecast must follow decision")


def validate_inputs(records, boat, decision, *, mission=None, legacy=False):
    check(boat in BOATS and isinstance(records, list) and records, "Missing local inputs")
    previous = -1
    rgb = []
    for item in records:
        check(isinstance(item, dict) and set(item) == FIELDS, "Unexpected input field")
        check(item["allowed_for_inference"] is True, "Supervision is forbidden")
        sensor = item["source_sensor"]
        check(sensor in CHANNELS, "Forbidden source sensor")
        kind, scope, keys = CHANNELS[sensor]
        check((item["source_type"], item["information_scope"]) == (kind, scope),
              "Forbidden information source")
        observed = instant(item["observation_timestamp"])
        arrived = instant(item["arrival_timestamp"])
        check(item["decision_timestamp"] == decision and observed <= arrived <= instant(decision),
              "Non-causal input or future arrival")
        value = item["value"]
        check(isinstance(value, dict) and set(value) == keys, "Unexpected payload or answer leakage")
        source = item["source_usv"]
        if sensor == "p2p":
            check(source in BOATS - {boat} and value["recipient"] == boat, "Wrong peer or recipient")
        else:
            check(source == boat, "Non-local sensor")
        if sensor == "rgb":
            path = PurePosixPath(value["path"])
            frame = int(value["frame_id"])
            check(str(frame) == str(value["frame_id"]) and frame > 0 and value["role"] in ROLES,
                  "Bad RGB identity")
            check(not path.is_absolute() and path.parts[-3:] == (boat, "RGB", f"frame_{frame:06d}.png")
                  and "\\" not in str(path) and ":" not in str(path), "Only onboard RGB is permitted")
            if not legacy:
                check(mission and str(path) == f"media/{mission}/{boat}/RGB/frame_{frame:06d}.png",
                      "Image outside mission")
            else:
                check(mission and len(path.parts) >= 4 and path.parts[-4] == mission, "Wrong archive")
            check(observed > previous, "Unordered image history")
            previous = observed
            rgb.append(item)
        else:
            for key, number in value.items():
                if key == "recipient" or (key == "altitude_wgs84_m" and number is None):
                    continue
                check(type(number) in (int, float) and math.isfinite(number), "Expected numeric observation")
    check(rgb and previous == instant(decision), "Missing current onboard frame")
    return rgb


def inference_view(records, boat, decision, mission, *, history=False, messages=False, legacy=False):
    rgb = validate_inputs(records, boat, decision, mission=mission, legacy=legacy)
    # Legacy path, identity and timestamp are projections of the validated current RGB record.
    result = dict(rgb[-1]["value"], usv_id=boat, timestamp_utc=decision,
                  inputs=[x for x in records if messages or x["source_sensor"] != "p2p"])
    if history:
        result["history"] = [dict(x["value"], timestamp_utc=x["observation_timestamp"]) for x in rgb[:-1]]
    if messages:
        result["inbox"] = [dict(x["value"], direction="receive", timestamp_utc=x["arrival_timestamp"])
                           for x in records if x["source_sensor"] == "p2p"]
    return result
