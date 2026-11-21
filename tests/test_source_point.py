from __future__ import annotations

import sys
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import source_point as sp  # noqa: E402

BASE = pd.Timestamp("2026-01-01 00:00:00")

CHAINAGE = {"S1": 0.0, "S2": 1.5, "S3": 3.0, "S4": 4.5, "S5": 6.0}
COORDS = {
    "S1": (-6.900, 107.600),
    "S2": (-6.903, 107.605),
    "S3": (-6.906, 107.610),
    "S4": (-6.909, 107.615),
    "S5": (-6.912, 107.620),
}


def make_all_df(anomalous: dict[str, list[int]]) -> pd.DataFrame:
    rows = []
    for sid in ["S1", "S2", "S3", "S4", "S5"]:
        for i in range(20):
            flag = i in anomalous.get(sid, [])
            rows.append({
                "timestamp": BASE + pd.Timedelta(minutes=i * 10),
                "station_id": sid,
                "anomaly_final_flag": flag,
                "overall_status": "ANOMALI" if flag else "NORMAL",
            })
    return pd.DataFrame(rows)


def ordered_stations():
    return sorted(
        [(sid, CHAINAGE[sid], COORDS[sid][0], COORDS[sid][1]) for sid in CHAINAGE],
        key=lambda x: x[1],
    )


class TestChainageInterpolation(unittest.TestCase):
    def test_midpoint_between_s1_s2(self):
        lat, lon = sp.chainage_to_latlon(0.75, ordered_stations())
        self.assertAlmostEqual(lat, -6.9015, places=4)
        self.assertAlmostEqual(lon, 107.6025, places=4)

    def test_extrapolate_upstream_of_s1(self):
        lat, lon = sp.chainage_to_latlon(-1.0, ordered_stations())
        self.assertIsNotNone(lat)
        self.assertIsNotNone(lon)
        self.assertGreater(lat, -6.900)
        self.assertLess(lon, 107.600)

    def test_exact_station_chainage(self):
        lat, lon = sp.chainage_to_latlon(3.0, ordered_stations())
        self.assertAlmostEqual(lat, -6.906, places=4)
        self.assertAlmostEqual(lon, 107.610, places=4)


class TestVelocity(unittest.TestCase):
    def test_positive_velocity_downstream(self):
        detection = {
            "S1": BASE,
            "S2": BASE + pd.Timedelta(minutes=10),
            "S3": BASE + pd.Timedelta(minutes=20),
        }
        v, r2 = sp.estimate_velocity(detection, CHAINAGE)
        self.assertIsNotNone(v)
        self.assertGreater(v, 0.0)
        self.assertIsNotNone(r2)

    def test_none_when_single_station(self):
        v, r2 = sp.estimate_velocity({"S1": BASE}, CHAINAGE)
        self.assertIsNone(v)
        self.assertIsNone(r2)


class TestConfidence(unittest.TestCase):
    def test_bounds(self):
        self.assertEqual(sp.compute_confidence(0, None, False), 0)
        self.assertEqual(sp.compute_confidence(1, None, False), 40)
        self.assertEqual(sp.compute_confidence(2, None, False), 60)
        self.assertEqual(sp.compute_confidence(3, None, False), 75)
        self.assertEqual(sp.compute_confidence(3, 0.9, False), 85)
        self.assertEqual(sp.compute_confidence(3, 0.9, True), 50)
        self.assertEqual(sp.compute_confidence(2, 0.9, True), 50)
        self.assertLessEqual(sp.compute_confidence(9, 1.0, False), 95)


class TestEventSource(unittest.TestCase):
    def test_no_anomaly_returns_zero(self):
        df = make_all_df({})
        res = sp.estimate_event_source(
            "E001", BASE, BASE + pd.Timedelta(minutes=190), df, CHAINAGE, ordered_stations()
        )
        self.assertEqual(res["candidate_reach"], "tidak ada anomali")
        self.assertEqual(res["confidence_percent"], 0)
        self.assertIsNone(res["estimated_source_chainage_km"])

    def test_s1_only_upstream_reach(self):
        df = make_all_df({"S1": [5, 6]})
        res = sp.estimate_event_source(
            "E001", BASE, BASE + pd.Timedelta(minutes=190), df, CHAINAGE, ordered_stations()
        )
        self.assertEqual(res["candidate_reach"], "hulu S1")
        self.assertEqual(res["first_detected_station"], "S1")
        self.assertAlmostEqual(res["estimated_source_chainage_km"], -1.0, places=3)
        self.assertEqual(res["confidence_percent"], 40)

    def test_s2_first_reach_s1_s2(self):
        df = make_all_df({"S2": [5, 6], "S3": [6, 7]})
        res = sp.estimate_event_source(
            "E001", BASE, BASE + pd.Timedelta(minutes=190), df, CHAINAGE, ordered_stations()
        )
        self.assertEqual(res["candidate_reach"], "S1-S2")
        self.assertEqual(res["first_detected_station"], "S2")
        self.assertAlmostEqual(res["estimated_source_chainage_km"], 0.75, places=3)

    def test_intermediate_penalty_applies(self):
        df = make_all_df({"S1": [5, 6], "S3": [7, 8]})
        res = sp.estimate_event_source(
            "E001", BASE, BASE + pd.Timedelta(minutes=190), df, CHAINAGE, ordered_stations()
        )
        self.assertIn("penalty", res["notes"].lower())
        self.assertEqual(res["confidence_percent"], 50)

    def test_velocity_and_coords_present(self):
        df = make_all_df({"S1": [5, 6], "S2": [6, 7], "S3": [7, 8]})
        res = sp.estimate_event_source(
            "E001", BASE, BASE + pd.Timedelta(minutes=190), df, CHAINAGE, ordered_stations()
        )
        self.assertIsNotNone(res["velocity_m_per_s"])
        self.assertIsNotNone(res["estimated_source_lat"])
        self.assertEqual(res["n_anomalous_stations"], 3)


class TestDataLabelNotUsed(unittest.TestCase):
    def test_core_ignores_data_label(self):
        df = make_all_df({"S1": [5, 6]})
        df["data_label"] = "SYNTHETIC_ANOMALY"
        res = sp.estimate_event_source(
            "E001", BASE, BASE + pd.Timedelta(minutes=190), df, CHAINAGE, ordered_stations()
        )
        self.assertEqual(res["candidate_reach"], "hulu S1")


class TestRunAndSave(unittest.TestCase):
    def test_run_source_point_structure(self):
        df = make_all_df({"S1": [5, 6], "S2": [6, 7]})
        events = pd.DataFrame([{
            "event_id": "E001",
            "start_time": BASE,
            "end_time": BASE + pd.Timedelta(minutes=190),
        }])
        report = sp.run_source_point(df, events, CHAINAGE, COORDS)
        self.assertIn("events", report)
        self.assertEqual(len(report["events"]), 1)
        self.assertFalse(report["data_label_used"])
        sanitized = sp._sanitize(report)
        import json
        text = json.dumps(sanitized)
        self.assertNotIn("NaN", text)


if __name__ == "__main__":
    unittest.main()