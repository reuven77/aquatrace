from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import source_reach as sr  # noqa: E402


BASE_TIME = pd.Timestamp("2026-01-01 00:00:00")


def make_all_df(
    statuses: dict[str, str],
    anomaly_flags: dict[str, bool] | None = None,
    timestamp: pd.Timestamp = BASE_TIME,
) -> pd.DataFrame:
    if anomaly_flags is None:
        anomaly_flags = {
            station: status.upper() == "ANOMALI"
            for station, status in statuses.items()
        }

    rows = []

    for station in sr.STATIONS_ORDER:
        rows.append({
            "timestamp": timestamp,
            "station_id": station,
            "tds": 180.0,
            "turbidity": 8.0,
            "temperature": 27.0,
            "data_label": "SYNTHETIC_NORMAL",
            "quality_flags": "VALID",
            "overall_status": statuses.get(station, "NORMAL"),
            "anomaly_final_flag": anomaly_flags.get(station, False),
        })

    return pd.DataFrame(rows)


def make_time_df(entries: list[tuple[str, int, bool]]) -> pd.DataFrame:
    rows = []

    for station, offset_minutes, anomaly in entries:
        rows.append({
            "timestamp": BASE_TIME + pd.Timedelta(minutes=offset_minutes),
            "station_id": station,
            "tds": 687.0 if anomaly else 180.0,
            "turbidity": 100.0 if anomaly else 8.0,
            "temperature": 27.0,
            "data_label": "SYNTHETIC_NORMAL",
            "quality_flags": "VALID",
            "overall_status": "ANOMALI" if anomaly else "NORMAL",
            "anomaly_final_flag": anomaly,
        })

    return pd.DataFrame(rows)


def empty_events_df() -> pd.DataFrame:
    return pd.DataFrame(columns=sr.EVENT_COLUMNS)


class TestLatestSourceReach(unittest.TestCase):
    def test_all_normal_returns_no_anomaly(self):
        df = make_all_df({
            "S1": "NORMAL",
            "S2": "NORMAL",
            "S3": "NORMAL",
            "S4": "NORMAL",
            "S5": "NORMAL",
        })

        report = sr.run_source_reach(df, empty_events_df())
        latest = report["latest_status"]

        self.assertEqual(latest["candidate_reach"], "tidak ada anomali")
        self.assertEqual(latest["first_detected_station"], "")
        self.assertEqual(latest["confidence_percent"], 0)

    def test_s1_anomaly_returns_hulu_s1(self):
        df = make_all_df({
            "S1": "ANOMALI",
            "S2": "NORMAL",
            "S3": "NORMAL",
            "S4": "NORMAL",
            "S5": "NORMAL",
        })

        report = sr.run_source_reach(df, empty_events_df())
        latest = report["latest_status"]

        self.assertEqual(latest["first_detected_station"], "S1")
        self.assertEqual(latest["candidate_reach"], "hulu S1")

    def test_s1_normal_s2_anomaly_returns_s1_s2(self):
        df = make_all_df({
            "S1": "NORMAL",
            "S2": "ANOMALI",
            "S3": "NORMAL",
            "S4": "NORMAL",
            "S5": "NORMAL",
        })

        report = sr.run_source_reach(df, empty_events_df())
        latest = report["latest_status"]

        self.assertEqual(latest["first_detected_station"], "S2")
        self.assertEqual(latest["candidate_reach"], "S1-S2")

    def test_s2_normal_s3_anomaly_returns_s2_s3(self):
        df = make_all_df({
            "S1": "NORMAL",
            "S2": "NORMAL",
            "S3": "ANOMALI",
            "S4": "NORMAL",
            "S5": "NORMAL",
        })

        report = sr.run_source_reach(df, empty_events_df())
        latest = report["latest_status"]

        self.assertEqual(latest["first_detected_station"], "S3")
        self.assertEqual(latest["candidate_reach"], "S2-S3")


class TestVelocityEstimation(unittest.TestCase):
    def test_velocity_positive_when_detection_time_increases_downstream(self):
        df = make_time_df([
            ("S1", 0, True),
            ("S2", 10, True),
            ("S3", 20, True),
        ])

        detection = sr._first_detection_times(df)
        velocity, r_squared = sr._estimate_velocity(detection)

        self.assertIsNotNone(velocity)
        self.assertIsNotNone(r_squared)
        self.assertGreater(velocity, 0.0)
        self.assertGreaterEqual(r_squared, 0.0)
        self.assertLessEqual(r_squared, 1.0)

    def test_velocity_none_when_less_than_two_stations(self):
        df = make_time_df([
            ("S1", 0, True),
        ])

        detection = sr._first_detection_times(df)
        velocity, r_squared = sr._estimate_velocity(detection)

        self.assertIsNone(velocity)
        self.assertIsNone(r_squared)


class TestConfidence(unittest.TestCase):
    def test_confidence_between_zero_and_ninety_five(self):
        df = make_time_df([
            ("S1", 0, True),
            ("S2", 10, True),
            ("S3", 20, True),
            ("S4", 30, True),
        ])

        report = sr.run_source_reach(df, empty_events_df())

        self.assertGreaterEqual(report["latest_status"]["confidence_percent"], 0)
        self.assertLessEqual(report["latest_status"]["confidence_percent"], 95)

    def test_confidence_zero_when_no_anomaly(self):
        df = make_all_df({
            "S1": "NORMAL",
            "S2": "NORMAL",
            "S3": "NORMAL",
            "S4": "NORMAL",
            "S5": "NORMAL",
        })

        report = sr.run_source_reach(df, empty_events_df())

        self.assertEqual(report["latest_status"]["confidence_percent"], 0)


class TestEventRecords(unittest.TestCase):
    def test_event_record_uses_window_detection_times(self):
        all_df = make_time_df([
            ("S1", 0, True),
            ("S2", 10, True),
            ("S3", 20, True),
            ("S4", 30, True),
            ("S5", 40, True),
        ])

        events_df = pd.DataFrame([{
            "event_id": "E001",
            "station_id": "S1",
            "start_time": BASE_TIME,
            "end_time": BASE_TIME + pd.Timedelta(minutes=40),
        }])

        report = sr.run_source_reach(all_df, events_df)

        self.assertEqual(len(report["events"]), 1)
        event = report["events"][0]

        self.assertEqual(event["event_id"], "E001")
        self.assertEqual(event["first_detected_station"], "S1")
        self.assertEqual(event["candidate_reach"], "hulu S1")
        self.assertIsNotNone(event["propagation_velocity_m_per_s"])
        self.assertGreater(event["propagation_velocity_m_per_s"], 0.0)


class TestDataLabelNotUsed(unittest.TestCase):
    def test_data_label_does_not_change_source_reach(self):
        df1 = make_all_df({
            "S1": "NORMAL",
            "S2": "ANOMALI",
            "S3": "ANOMALI",
            "S4": "NORMAL",
            "S5": "NORMAL",
        })

        df2 = df1.copy()
        df2["data_label"] = "SYNTHETIC_ANOMALY"

        report1 = sr.run_source_reach(df1, empty_events_df())
        report2 = sr.run_source_reach(df2, empty_events_df())

        self.assertEqual(
            report1["latest_status"]["candidate_reach"],
            report2["latest_status"]["candidate_reach"],
        )

        self.assertEqual(
            report1["latest_status"]["confidence_percent"],
            report2["latest_status"]["confidence_percent"],
        )

        self.assertFalse(report1["data_label_used"])


class TestOutputFiles(unittest.TestCase):
    def test_save_outputs_creates_valid_csv_and_json(self):
        df = make_time_df([
            ("S1", 0, True),
            ("S2", 10, True),
            ("S3", 20, True),
        ])

        report = sr.run_source_reach(df, empty_events_df())

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            csv_path = tmp / "source_reach.csv"
            json_path = tmp / "source_reach.json"

            sr.save_outputs(report, csv_path, json_path)

            self.assertTrue(csv_path.exists())
            self.assertTrue(json_path.exists())

            saved_csv = pd.read_csv(csv_path)
            self.assertEqual(len(saved_csv), len(report["records"]))

            text = json_path.read_text(encoding="utf-8")
            loaded = json.loads(text)

            self.assertFalse(loaded["data_label_used"])
            self.assertIn("latest_status", loaded)
            self.assertIn("events", loaded)
            self.assertNotIn("NaN", text)
            self.assertNotIn("Infinity", text)


if __name__ == "__main__":
    unittest.main()