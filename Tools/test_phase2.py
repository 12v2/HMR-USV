"""Run with python -B -m unittest discover -s Tools -p test_phase2.py -v."""
import json
import tempfile
import unittest
from types import SimpleNamespace
from pathlib import Path
from PIL import Image
from benchmark_split import assign, verify_groups
from benchmark_qa import check_visibility, image_digest, check_sequence, inspect_handoffs, validator
from benchmark_archive import synchronize
from unittest.mock import patch
from stage2_qa import read
from input_policy import field, validate_inputs, check_prediction

NOW = "2026-12-12T00:00:00.0000000Z"
LATER = "2026-12-12T00:00:00.0000001Z"
BOAT = "USV_01"


def camera():
    return field("rgb", BOAT, NOW, NOW,
                 dict(path="media/Mission_test/USV_01/RGB/frame_000001.png",
                      role="environment_search", frame_id=1))


class Causality(unittest.TestCase):
    def check_input(self, values):
        return validate_inputs(values, BOAT, NOW, mission="Mission_test")

    def test_current_target_center_rejected(self):
        record = camera()
        record["value"].update(image_u=0.3, image_v=0.2)
        self.assertRaises(ValueError, self.check_input, [record])

    def test_current_recognition_rejected(self):
        record = camera()
        record["value"]["recognition_result"] = {"class_id": "wamv"}
        self.assertRaises(ValueError, self.check_input, [record])

    def test_future_trajectory_rejected(self):
        rec = field("gps", BOAT, LATER, NOW, {"trajectory": [1, 2, 3]})
        self.assertRaises(ValueError, self.check_input, [camera(), rec])
        rec.update(observation_timestamp=NOW, arrival_timestamp=NOW)
        self.assertRaises(ValueError, self.check_input, [camera(), rec])

    def test_future_peer_message_rejected(self):
        rec = field("p2p", "USV_02", NOW, NOW, dict(recipient=BOAT, speed_m_s=1, heading_deg=0))
        self.check_input([camera(), rec])
        rec["arrival_timestamp"] = LATER
        self.assertRaises(ValueError, self.check_input, [camera(), rec])

    def test_global_and_oracle_rejected(self):
        for change in [dict(source_usv="OVERVIEW"), dict(source_type="ground_truth"),
                       dict(allowed_for_inference=False), dict(information_scope="global")]:
            self.assertRaises(ValueError, self.check_input, [dict(camera(), **change)])
        record = camera()
        record["value"]["path"] = "media/Mission_test/Overview/RGB/frame_000001.png"
        self.assertRaises(ValueError, self.check_input, [record])

    def test_forecast_direction(self):
        check_prediction(LATER, NOW)
        self.assertRaises(ValueError, check_prediction, NOW, NOW)
        self.assertRaises(ValueError, check_prediction, NOW, LATER)


POLICY = read(Path(__file__).resolve().parents[1] / "Configs/benchmark.json")


def example(name, seed, instance, ood=False):
    env = POLICY["ood"] if ood else dict(sunIntensity=1.15, waveWeight=.35)
    return SimpleNamespace(name=name, seed=seed, instances={"Target_01": instance},
                           environment=dict(sun_intensity=env["sunIntensity"], crest_fft_weight=env["waveWeight"]),
                           research=dict(env, domain="OOD" if ood else "ID"))


class Splitting(unittest.TestCase):
    def test_replay_and_transitive_instance(self):
        missions = [example("a", 812, "a"), example("b", 812, "b"), example("c", 813, "b")]
        a = assign(missions, POLICY)
        self.assertEqual(a, assign(missions[::-1], POLICY))
        self.assertEqual(len(a), 1)
        self.assertEqual(verify_groups(a)["test"], 0)

    def test_train_test_instance_overlap_rejected(self):
        self.assertRaises(ValueError, assign, [example("a", 812, "x"), example("t", 42022, "x")], POLICY)

    def test_ood_declaration_and_observed_environment(self):
        self.assertRaises(ValueError, assign, [example("test", 42023, "x")], POLICY)
        self.assertRaises(ValueError, assign, [example("train", 812, "x", True)], POLICY)
        x = example("ood", 42023, "x", True)
        self.assertEqual(assign([x], POLICY)[0]["split"], "ood_test")
        x.environment["sun_intensity"] = 1
        self.assertRaises(ValueError, assign, [x], POLICY)


class Quality(unittest.TestCase):
    def test_wrong_cross_boat_identity(self):
        events = [
            dict(event="reported", observer_usv_id="USV_01", frame_id="1", target_id="a",
                 timestamp_utc=NOW, token="r"),
            dict(event="associated", observer_usv_id="USV_02", frame_id="1", target_id="b",
                 timestamp_utc=NOW, token="r", identity_correct="1")]
        data = SimpleNamespace(name="mission", research={"scenarioId":"s"}, events=events,
                               by_target={(e["observer_usv_id"], "1", e["target_id"]):
                                          dict(target_visible="1", timestamp_utc=NOW) for e in events})
        with tempfile.TemporaryDirectory() as folder:
            data.path = Path(folder)
            for boat, direction in (("USV_01", "send"), ("USV_02", "receive")):
                path = data.path / boat / "Communication/messages.jsonl"
                path.parent.mkdir(parents=True)
                msg = dict(mission_id="mission", scenario_id="s", usv_id=boat, sender="USV_01",
                           recipient="USV_02", direction=direction, timestamp_utc=NOW,
                           payload="r|0|0", message_type="visual_notice", message_id="m1")
                path.write_text(json.dumps(msg))
            with self.assertRaisesRegex(ValueError, "Inconsistent cross-USV identity"):
                inspect_handoffs(data)
            events[-1]["identity_correct"] = "0"
            self.assertEqual(inspect_handoffs(data), {"incorrect": 1})

    def test_clock_gap_is_invalid(self):
        src = dict(mission_id="m", target_id="a", scenario_id="s", timestamp_utc=NOW,
                   simulation_tick=0)
        label = dict(src, observer_usv_id=BOAT, frame_id="1")
        m = SimpleNamespace(path=None, name="m", research={"scenarioId":"s"}, instances={"a":"instance"},
                            report={"epochUtc": NOW}, config={"simulationHz":50}, policy=POLICY,
                            visibility=[label])
        with patch("benchmark_archive.pose_stream", return_value=([src], "simulation_tick")):
            synchronize(m)
            self.assertFalse(m.invalid)
            label.update(timestamp_utc="2026-12-12T00:00:00.0200000Z", simulation_tick=1)
            synchronize(m)
            self.assertEqual(m.sync[0]["synchronization_status"], "invalid")
            self.assertEqual(m.poses, {})

    def test_black_or_overexposed_image(self):
        for level in (0, 255):
            image = Image.new("RGB", (16, 16), (level,) * 3)
            self.assertRaises(ValueError, image_digest, image, POLICY["exposure"])

    def test_invisible_box_rejected(self):
        label = dict(visible_pixels="0", reference_pixels="0", target_visible="0", bbox="1 2 3 4")
        self.assertRaises(ValueError, check_visibility, None, label, (8, 8))

    def test_discontinuous_track_rejected(self):
        self.assertRaises(ValueError, check_sequence, dict(frame_ids=[1, 3], target_id="x"), None, BOAT)

    def test_schemas_reject_missing_fields(self):
        for ds in ("Dataset_S", "Dataset_R", "Dataset_T"):
            self.assertFalse(validator(ds).is_valid({"dataset": ds}))
