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

import event_segmentation as es  # noqa: E402


def make_df(
    anomaly_flags: list[bool],
    station_id: str = "S1",
    tds_values: list[float] | None = None,
    turbidity_values: list[float] | None = None,
    temperature_values: list[float] | None = None,
    max_abs_z_values: list[float] | None = None,
    dominant_values: list[str] | None = None,
    data_label_values: list[str] | None = None,
    quality_flags_values: list[str] | None = None,
) -> pd.DataFrame:
    n = len(anomaly_flags)

    if tds_values is None:
        tds_values = [180.0] * n

    if turbidity_values is None:
        turbidity_values = [8.0] * n

    if temperature_values is None:
        temperature_values = [27.0] * n

    if max_abs_z_values is None:
        max_abs_z_values = [5.0 if flag else 1.0 for flag in anomaly_flags]

    if dominant_values is None:
        dominant_values = ["turbidity" if flag else "tds" for flag in anomaly_flags]

    if data_label_values is None:
        data_label_values = ["SYNTHETIC_NORMAL"] * n

    if quality_flags_values is None:
        quality_flags_values = ["VALID"] * n

    return pd.DataFrame(
        {
            "timestamp": pd.date_range(
                "2026-01-01 00:00:00",
                periods=n,
                freq="10min",
            ),
            "station_id": [station_id] * n,
            "tds": tds_values,
            "turbidity": turbidity_values,
            "temperature": temperature_values,
            "data_label": data_label_values,
            "quality_flags": quality_flags_values,
            "max_abs_z": max_abs_z_values,
            "dominant_parameter": dominant_values,
            "anomaly_final_flag": anomaly_flags,
        }
    )


class TestEventSegmentationBasic(unittest.TestCase):
    def test_no_event_when_all_normal(self):
        df = make_df([False, False, False, False])
        events = es.run_event_segmentation(df)

        self.assertTrue(events.empty)
        self.assertEqual(list(events.columns), es.EVENT_COLUMNS)

    def test_one_continuous_block_becomes_one_event(self):
        df = make_df([False, True, True, True, False])
        events = es.run_event_segmentation(df)

        self.assertEqual(len(events), 1)
        self.assertEqual(events.iloc[0]["station_id"], "S1")
        self.assertEqual(events.iloc[0]["n_samples"], 3)
        self.assertGreater(events.iloc[0]["duration_minutes"], 0)

    def test_two_far_blocks_become_two_events(self):
        df = make_df(
            [
                True,
                True,
                False,
                False,
                False,
                True,
                True,
            ]
        )
        events = es.run_event_segmentation(df)

        self.assertEqual(len(events), 2)
        self.assertEqual(events.iloc[0]["n_samples"], 2)
        self.assertEqual(events.iloc[1]["n_samples"], 2)

    def test_gap_one_sample_is_merged_into_one_event(self):
        df = make_df(
            [
                True,
                False,
                True,
            ]
        )
        events = es.run_event_segmentation(df)

        self.assertEqual(len(events), 1)
        self.assertEqual(events.iloc[0]["n_samples"], 2)

    def test_duration_is_positive_for_multi_sample_event(self):
        df = make_df([True, True, True])
        events = es.run_event_segmentation(df)

        self.assertEqual(len(events), 1)
        self.assertGreater(events.iloc[0]["duration_minutes"], 0)

    def test_peak_values_come_from_anomaly_rows_only(self):
        df = make_df(
            anomaly_flags=[True, False, True],
            tds_values=[500.0, 999.0, 700.0],
            turbidity_values=[80.0, 999.0, 90.0],
            temperature_values=[27.0, 99.0, 28.0],
            max_abs_z_values=[5.0, 99.0, 6.0],
            dominant_values=["turbidity", "tds", "turbidity"],
        )
        events = es.run_event_segmentation(df)

        self.assertEqual(len(events), 1)
        self.assertEqual(events.iloc[0]["peak_tds"], 700.0)
        self.assertEqual(events.iloc[0]["peak_turbidity"], 90.0)
        self.assertEqual(events.iloc[0]["peak_temperature"], 28.0)
        self.assertEqual(events.iloc[0]["max_abs_z"], 6.0)
        self.assertEqual(events.iloc[0]["dominant_parameter"], "turbidity")


class TestEventSeverity(unittest.TestCase):
    def test_severity_rendah(self):
        df = make_df([True], max_abs_z_values=[3.5])
        events = es.run_event_segmentation(df)

        self.assertEqual(events.iloc[0]["severity"], "rendah")

    def test_severity_sedang(self):
        df = make_df([True], max_abs_z_values=[5.0])
        events = es.run_event_segmentation(df)

        self.assertEqual(events.iloc[0]["severity"], "sedang")

    def test_severity_tinggi(self):
        df = make_df([True], max_abs_z_values=[7.0])
        events = es.run_event_segmentation(df)

        self.assertEqual(events.iloc[0]["severity"], "tinggi")


class TestDataLabelNotUsed(unittest.TestCase):
    def test_data_label_does_not_affect_events(self):
        df_normal_label = make_df(
            [True, True],
            data_label_values=["SYNTHETIC_NORMAL", "SYNTHETIC_NORMAL"],
        )
        df_anomaly_label = make_df(
            [True, True],
            data_label_values=["SYNTHETIC_ANOMALY", "SYNTHETIC_ANOMALY"],
        )

        events_normal = es.run_event_segmentation(df_normal_label)
        events_anomaly = es.run_event_segmentation(df_anomaly_label)

        pd.testing.assert_frame_equal(events_normal, events_anomaly)


class TestEventOutputFiles(unittest.TestCase):
    def test_save_outputs_creates_valid_csv_and_json(self):
        df = make_df([True, True, False, True, True])
        events = es.run_event_segmentation(df)
        report = es.build_event_report(events)

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            csv_path = tmp / "events.csv"
            json_path = tmp / "events.json"

            original_csv = es.OUTPUT_CSV
            original_json = es.OUTPUT_JSON

            try:
                es.OUTPUT_CSV = csv_path
                es.OUTPUT_JSON = json_path

                es.save_outputs(events, report)

                self.assertTrue(csv_path.exists())
                self.assertTrue(json_path.exists())

                saved_events = pd.read_csv(csv_path)
                self.assertEqual(len(saved_events), len(events))

                loaded_report = json.loads(json_path.read_text(encoding="utf-8"))
                self.assertFalse(loaded_report["data_label_used"])
                self.assertEqual(loaded_report["event_count"], len(events))
                self.assertNotIn("NaN", json_path.read_text(encoding="utf-8"))
            finally:
                es.OUTPUT_CSV = original_csv
                es.OUTPUT_JSON = original_json


if __name__ == "__main__":
    unittest.main()