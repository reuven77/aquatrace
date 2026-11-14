from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import virtual_stations as vs  # noqa: E402


def make_s1_df(n: int = 20) -> pd.DataFrame:
    tds = [180.0] * n
    turb = [8.0] * n
    temp = [27.0] * n

    tds[10] = 687.0
    tds[11] = 687.0
    turb[10] = 100.0
    turb[11] = 100.0

    return pd.DataFrame({
        "timestamp": pd.date_range("2026-01-01 00:00:00", periods=n, freq="10min"),
        "station_id": ["S1"] * n,
        "tds": tds,
        "turbidity": turb,
        "temperature": temp,
        "data_label": ["SYNTHETIC_NORMAL"] * n,
        "quality_flags": ["VALID"] * n,
    })


def make_baseline() -> dict:
    return {
        "parameters": {
            "tds": {"median": 180.0, "mad": 10.0},
            "turbidity": {"median": 8.0, "mad": 2.0},
            "temperature": {"median": 27.0, "mad": 1.0},
        }
    }


class TestS1Unchanged(unittest.TestCase):
    def test_s1_values_not_modified(self):
        s1 = make_s1_df()
        baseline = make_baseline()
        all_df = vs.run_virtual_stations(s1, baseline)
        s1_out = all_df[all_df["station_id"] == "S1"].reset_index(drop=True)

        for col in ["tds", "turbidity", "temperature"]:
            np.testing.assert_array_almost_equal(
                s1[col].values, s1_out[col].values, decimal=6
            )

    def test_s1_station_type_physical(self):
        s1 = make_s1_df()
        baseline = make_baseline()
        all_df = vs.run_virtual_stations(s1, baseline)
        s1_out = all_df[all_df["station_id"] == "S1"]
        self.assertTrue((s1_out["station_type"] == "physical").all())


class TestAllStationsPresent(unittest.TestCase):
    def test_five_stations_exist(self):
        s1 = make_s1_df()
        baseline = make_baseline()
        all_df = vs.run_virtual_stations(s1, baseline)
        stations = set(all_df["station_id"].unique())
        self.assertEqual(stations, {"S1", "S2", "S3", "S4", "S5"})

    def test_row_count(self):
        s1 = make_s1_df(n=20)
        baseline = make_baseline()
        all_df = vs.run_virtual_stations(s1, baseline)
        self.assertEqual(len(all_df), 20 * 5)


class TestDelayAndAttenuation(unittest.TestCase):
    def test_s2_peak_delayed_vs_s1(self):
        s1 = make_s1_df(n=20)
        baseline = make_baseline()
        all_df = vs.run_virtual_stations(s1, baseline)

        s1_sub = all_df[all_df["station_id"] == "S1"]
        s2_sub = all_df[all_df["station_id"] == "S2"]

        s1_peak_time = s1_sub.loc[s1_sub["max_abs_z"].idxmax(), "timestamp"]
        s2_peak_time = s2_sub.loc[s2_sub["max_abs_z"].idxmax(), "timestamp"]

        self.assertGreater(s2_peak_time, s1_peak_time)

    def test_s2_amplitude_less_than_s1(self):
        s1 = make_s1_df(n=20)
        baseline = make_baseline()
        all_df = vs.run_virtual_stations(s1, baseline)

        s1_sub = all_df[all_df["station_id"] == "S1"]
        s2_sub = all_df[all_df["station_id"] == "S2"]

        s1_max_z = s1_sub["max_abs_z"].max()
        s2_max_z = s2_sub["max_abs_z"].max()

        self.assertLess(s2_max_z, s1_max_z)

    def test_attenuation_monotonic_decreasing(self):
        s1 = make_s1_df(n=20)
        baseline = make_baseline()
        all_df = vs.run_virtual_stations(s1, baseline)

        prev_z = float("inf")
        for st in ["S1", "S2", "S3", "S4", "S5"]:
            sub = all_df[all_df["station_id"] == st]
            max_z = sub["max_abs_z"].max()
            if np.isfinite(max_z):
                self.assertLessEqual(max_z, prev_z + 1.0)
                prev_z = max_z


class TestReproducibility(unittest.TestCase):
    def test_same_seed_same_output(self):
        s1 = make_s1_df(n=20)
        baseline = make_baseline()

        df1 = vs.run_virtual_stations(s1, baseline)
        df2 = vs.run_virtual_stations(s1, baseline)

        for col in ["tds", "turbidity", "temperature"]:
            np.testing.assert_array_almost_equal(
                df1[col].values, df2[col].values, decimal=10
            )


class TestDataLabelNotUsed(unittest.TestCase):
    def test_data_label_not_input(self):
        s1 = make_s1_df(n=20)
        s1["data_label"] = "SYNTHETIC_ANOMALY"
        baseline = make_baseline()
        all_df = vs.run_virtual_stations(s1, baseline)

        s1_out = all_df[all_df["station_id"] == "S1"]
        self.assertTrue((s1_out["data_label"] == "SYNTHETIC_ANOMALY").all())

        config = vs.build_config_report()
        self.assertFalse(config["data_label_used"])


class TestNoUnexpectedNaN(unittest.TestCase):
    def test_no_nan_in_params(self):
        s1 = make_s1_df(n=20)
        baseline = make_baseline()
        all_df = vs.run_virtual_stations(s1, baseline)

        for col in ["tds", "turbidity", "temperature"]:
            nan_count = all_df[col].isna().sum()
            self.assertEqual(nan_count, 0, f"NaN ditemukan di kolom {col}")


class TestConfigReport(unittest.TestCase):
    def test_config_json_valid(self):
        config = vs.build_config_report()
        self.assertIn("station_config", config)
        self.assertIn("S2", config["station_config"])
        self.assertEqual(config["station_config"]["S2"]["lag_samples"], 1)
        self.assertAlmostEqual(config["station_config"]["S2"]["attenuation"], 0.90)
        self.assertFalse(config["data_label_used"])


if __name__ == "__main__":
    unittest.main()