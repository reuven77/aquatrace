from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import evaluation as ev  # noqa: E402


class TestSimulator(unittest.TestCase):
    def test_scenario_shape_and_no_label(self):
        rng = np.random.default_rng(1)
        df, truth = ev.simulate_scenario("S2-S3", rng)
        self.assertEqual(len(df), 5 * ev.N_SAMPLES)
        self.assertNotIn("data_label", df.columns)
        self.assertTrue(1.5 <= truth["x_km"] <= 3.0)
        self.assertTrue(1.5 <= truth["velocity_m_s"] <= 3.5)
        self.assertTrue((df[["tds", "turbidity"]] >= 0).all().all())

    def test_source_position_inside_each_reach(self):
        rng = np.random.default_rng(2)
        for reach, (lo, hi) in ev._REACH_BOUNDS.items():
            for _ in range(5):
                _, truth = ev.simulate_scenario(reach, rng)
                self.assertTrue(lo <= truth["x_km"] <= hi)

    def test_stations_upstream_of_source_stay_normal_levels(self):
        rng = np.random.default_rng(3)
        df, truth = ev.simulate_scenario("S4-S5", rng)
        s1 = df[df.station_id == "S1"]
        self.assertLess(s1["tds"].max(), 250.0)

    def test_reproducible(self):
        a, _ = ev.simulate_scenario("S1-S2", np.random.default_rng(7))
        b, _ = ev.simulate_scenario("S1-S2", np.random.default_rng(7))
        pd.testing.assert_frame_equal(a, b)


class TestRunEvaluation(unittest.TestCase):
    def test_small_run_report_structure(self):
        res = ev.run_evaluation(n_scenarios=10, seed=5)
        self.assertEqual(res["n_scenarios"], 10)
        for key in ("detection_rate", "exact_accuracy", "adjacent_accuracy", "confusion",
                    "per_reach_exact_accuracy", "velocity_error_m_per_s"):
            self.assertIn(key, res)
        self.assertTrue(0.0 <= res["exact_accuracy"] <= res["adjacent_accuracy"] <= 1.0)
        self.assertIn("BUKAN validasi", res["evaluation_type"])
        self.assertEqual(set(res["confusion"]), set(ev.TRUE_REACHES))

    def test_seed_reproducible(self):
        a = ev.run_evaluation(10, seed=11)
        b = ev.run_evaluation(10, seed=11)
        a.pop("generated_at"); b.pop("generated_at")
        self.assertEqual(a, b)

    def test_sanity_accuracy_well_above_chance(self):
        # peluang acak = 20% (5 ruas). Algoritma harus jauh di atasnya pada data ideal.
        res = ev.run_evaluation(n_scenarios=30, seed=21)
        self.assertGreater(res["exact_accuracy"], 0.5)
        self.assertGreater(res["detection_rate"], 0.9)


if __name__ == "__main__":
    unittest.main()
