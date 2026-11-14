from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import anomaly_detection as ad  # noqa: E402


ORIGINAL_COLS = [
    "timestamp",
    "station_id",
    "tds",
    "turbidity",
    "temperature",
    "data_label",
    "quality_flags",
]


def make_baseline(
    tds_median: float = 180.0,
    tds_mad: float = 10.0,
    turbidity_median: float = 8.0,
    turbidity_mad: float = 2.0,
    temperature_median: float = 27.0,
    temperature_mad: float = 1.0,
) -> dict:
    return {
        "parameters": {
            "tds": {
                "median": tds_median,
                "mad": tds_mad,
            },
            "turbidity": {
                "median": turbidity_median,
                "mad": turbidity_mad,
            },
            "temperature": {
                "median": temperature_median,
                "mad": temperature_mad,
            },
        }
    }


def make_df(
    tds_values: list[float],
    quality_flags: list[str] | None = None,
    data_label: str = "SYNTHETIC_NORMAL",
) -> pd.DataFrame:
    n = len(tds_values)

    if quality_flags is None:
        quality_flags = ["VALID"] * n

    return pd.DataFrame(
        {
            "timestamp": pd.date_range(
                "2026-01-01 00:00:00",
                periods=n,
                freq="10min",
            ),
            "station_id": ["S1"] * n,
            "tds": tds_values,
            "turbidity": [8.0] * n,
            "temperature": [27.0] * n,
            "data_label": [data_label] * n,
            "quality_flags": quality_flags,
        }
    )


class TestAnomalyConsecutiveRule(unittest.TestCase):
    def test_single_spike_is_not_final_anomaly(self):
        df = make_df([180.0, 180.0, 687.0, 180.0, 180.0])
        baseline = make_baseline()

        out, report = ad.run_anomaly_detection(df, baseline)

        self.assertTrue(bool(out.loc[2, "anomaly_candidate_flag"]))
        self.assertFalse(bool(out.loc[2, "anomaly_final_flag"]))
        self.assertEqual(out.loc[2, "overall_status"], "WARNING")
        self.assertEqual(report["row_statistics"]["final_anomaly_rows"], 0)

    def test_two_consecutive_spikes_become_final_anomaly(self):
        df = make_df([180.0, 687.0, 687.0, 180.0])
        baseline = make_baseline()

        out, report = ad.run_anomaly_detection(df, baseline)

        self.assertTrue(bool(out.loc[1, "anomaly_final_flag"]))
        self.assertTrue(bool(out.loc[2, "anomaly_final_flag"]))
        self.assertEqual(out.loc[1, "overall_status"], "ANOMALI")
        self.assertEqual(out.loc[2, "overall_status"], "ANOMALI")
        self.assertGreaterEqual(report["row_statistics"]["final_anomaly_rows"], 2)


class TestAnomalyPreservation(unittest.TestCase):
    def test_row_count_is_preserved(self):
        df = make_df([180.0, 687.0, 687.0, 180.0])
        baseline = make_baseline()

        out, _ = ad.run_anomaly_detection(df, baseline)

        self.assertEqual(len(out), len(df))

    def test_original_sensor_values_are_not_changed(self):
        df = make_df([180.0, 687.0, 687.0, 180.0])
        baseline = make_baseline()

        out, _ = ad.run_anomaly_detection(df, baseline)

        pd.testing.assert_frame_equal(
            out[ORIGINAL_COLS],
            df[ORIGINAL_COLS],
        )


class TestDataLabelNotUsed(unittest.TestCase):
    def test_normal_values_with_anomaly_label_are_not_detected(self):
        df = make_df(
            [180.0, 180.0, 180.0, 180.0],
            data_label="SYNTHETIC_ANOMALY",
        )
        baseline = make_baseline()

        out, report = ad.run_anomaly_detection(df, baseline)

        self.assertFalse(bool(out["anomaly_final_flag"].any()))
        self.assertEqual(report["row_statistics"]["final_anomaly_rows"], 0)
        self.assertFalse(report["data_label_used"])

    def test_anomalous_values_with_normal_label_are_detected(self):
        df = make_df(
            [180.0, 687.0, 687.0, 180.0],
            data_label="SYNTHETIC_NORMAL",
        )
        baseline = make_baseline()

        out, report = ad.run_anomaly_detection(df, baseline)

        self.assertTrue(bool(out["anomaly_final_flag"].any()))
        self.assertGreaterEqual(report["row_statistics"]["final_anomaly_rows"], 2)
        self.assertFalse(report["data_label_used"])


class TestQualityFlagHandling(unittest.TestCase):
    def test_excluded_row_with_high_value_is_not_final_anomaly(self):
        df = make_df(
            [180.0, 687.0, 687.0, 180.0, 180.0],
            quality_flags=["VALID", "VALID", "MISSING", "VALID", "VALID"],
        )
        baseline = make_baseline()

        out, report = ad.run_anomaly_detection(df, baseline)

        self.assertTrue(bool(out.loc[2, "excluded_flag"]))
        self.assertEqual(out.loc[2, "overall_status"], "EXCLUDED")
        self.assertFalse(bool(out.loc[2, "anomaly_candidate_flag"]))
        self.assertFalse(bool(out["anomaly_final_flag"].any()))
        self.assertEqual(report["row_statistics"]["final_anomaly_rows"], 0)

    def test_sensor_range_exceeded_is_retained(self):
        df = make_df(
            [180.0, 687.0, 687.0, 180.0],
            quality_flags=["VALID", "SENSOR_RANGE_EXCEEDED", "SENSOR_RANGE_EXCEEDED", "VALID"],
        )
        baseline = make_baseline()

        out, _ = ad.run_anomaly_detection(df, baseline)

        self.assertFalse(bool(out.loc[1, "excluded_flag"]))
        self.assertFalse(bool(out.loc[2, "excluded_flag"]))
        self.assertTrue(bool(out.loc[1, "anomaly_final_flag"]))
        self.assertTrue(bool(out.loc[2, "anomaly_final_flag"]))


class TestAnomalyOutputFiles(unittest.TestCase):
    def test_save_outputs_creates_valid_csv_and_json(self):
        df = make_df([180.0, 687.0, 687.0, 180.0])
        baseline = make_baseline()

        out, report = ad.run_anomaly_detection(df, baseline)

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            csv_path = tmp / "anomaly_detected.csv"
            json_path = tmp / "anomaly_report.json"

            ad.save_outputs(out, report, csv_path, json_path)

            self.assertTrue(csv_path.exists())
            self.assertTrue(json_path.exists())

            saved_df = pd.read_csv(csv_path)
            self.assertEqual(len(saved_df), len(df))

            text = json_path.read_text(encoding="utf-8")
            loaded = json.loads(text)

            self.assertFalse(loaded["data_label_used"])
            self.assertNotIn("NaN", text)
            self.assertIn("row_statistics", loaded)
            self.assertIn("status_counts", loaded)


if __name__ == "__main__":
    unittest.main()