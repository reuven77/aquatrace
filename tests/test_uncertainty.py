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

import uncertainty as uc  # noqa: E402


def make_baseline() -> dict:
    return {
        "parameters": {
            "tds": {"median": 180.0, "mad": 10.0},
            "turbidity": {"median": 8.0, "mad": 2.0},
            "temperature": {"median": 27.0, "mad": 1.0},
        }
    }


def make_all_df(n: int = 30) -> pd.DataFrame:
    rows = []
    base_time = pd.Timestamp("2026-01-01 00:00:00")

    for st in ["S1", "S2", "S3", "S4", "S5"]:
        for i in range(n):
            tds = 180.0
            turb = 8.0
            temp = 27.0
            anomaly = False

            if st == "S1" and 10 <= i <= 14:
                tds = 687.0
                turb = 100.0
                anomaly = True
            elif st == "S2" and 11 <= i <= 15:
                tds = 620.0
                turb = 90.0
                anomaly = True
            elif st == "S3" and 12 <= i <= 16:
                tds = 550.0
                turb = 75.0
                anomaly = True
            elif st == "S4" and 13 <= i <= 17:
                tds = 480.0
                turb = 60.0
                anomaly = True
            elif st == "S5" and 14 <= i <= 18:
                tds = 400.0
                turb = 50.0
                anomaly = True

            rows.append({
                "timestamp": base_time + pd.Timedelta(minutes=i * 10),
                "station_id": st,
                "tds": tds,
                "turbidity": turb,
                "temperature": temp,
                "data_label": "SYNTHETIC_NORMAL",
                "quality_flags": "VALID",
                "overall_status": "ANOMALI" if anomaly else "NORMAL",
                "anomaly_final_flag": anomaly,
            })

    return pd.DataFrame(rows)


class TestMonteCarloReproducibility(unittest.TestCase):
    def test_same_seed_same_output(self):
        df = make_all_df()
        baseline = make_baseline()

        r1 = uc.run_monte_carlo(df, baseline, n_iterations=20, seed=42)
        r2 = uc.run_monte_carlo(df, baseline, n_iterations=20, seed=42)

        self.assertEqual(r1["selected_candidate_reach"], r2["selected_candidate_reach"])
        self.assertEqual(r1["reach_confidence_percent"], r2["reach_confidence_percent"])
        self.assertEqual(
            r1["velocity_statistics"]["mean_m_per_s"],
            r2["velocity_statistics"]["mean_m_per_s"],
        )


class TestConfidenceBounds(unittest.TestCase):
    def test_confidence_between_zero_and_hundred(self):
        df = make_all_df()
        baseline = make_baseline()

        result = uc.run_monte_carlo(df, baseline, n_iterations=50, seed=42)

        self.assertGreaterEqual(result["reach_confidence_percent"], 0)
        self.assertLessEqual(result["reach_confidence_percent"], 100)


class TestIterations(unittest.TestCase):
    def test_iterations_count_matches(self):
        df = make_all_df()
        baseline = make_baseline()

        result = uc.run_monte_carlo(df, baseline, n_iterations=30, seed=42)

        self.assertEqual(result["iterations"], 30)
        total_freq = sum(result["candidate_reach_frequency"].values())
        self.assertAlmostEqual(total_freq, 1.0, places=5)


class TestVelocityStats(unittest.TestCase):
    def test_velocity_stats_present_when_anomaly_exists(self):
        df = make_all_df()
        baseline = make_baseline()

        result = uc.run_monte_carlo(df, baseline, n_iterations=20, seed=42)

        stats = result["velocity_statistics"]
        self.assertIsNotNone(stats["mean_m_per_s"])
        self.assertGreater(stats["mean_m_per_s"], 0.0)
        self.assertLessEqual(stats["p5_m_per_s"], stats["p95_m_per_s"])

    def test_velocity_none_when_no_anomaly(self):
        df = make_all_df(n=5)
        df["anomaly_final_flag"] = False
        df["overall_status"] = "NORMAL"
        baseline = make_baseline()

        result = uc.run_monte_carlo(df, baseline, n_iterations=10, seed=42)

        stats = result["velocity_statistics"]
        self.assertIsNone(stats["mean_m_per_s"])
        self.assertEqual(stats["valid_iterations"], 0)


class TestDataLabelNotUsed(unittest.TestCase):
    def test_data_label_does_not_change_result(self):
        df1 = make_all_df()
        df2 = make_all_df()
        df2["data_label"] = "SYNTHETIC_ANOMALY"
        baseline = make_baseline()

        r1 = uc.run_monte_carlo(df1, baseline, n_iterations=20, seed=42)
        r2 = uc.run_monte_carlo(df2, baseline, n_iterations=20, seed=42)

        self.assertEqual(r1["selected_candidate_reach"], r2["selected_candidate_reach"])
        self.assertEqual(r1["reach_confidence_percent"], r2["reach_confidence_percent"])
        self.assertFalse(r1["data_label_used"])


class TestJsonValidity(unittest.TestCase):
    def test_output_json_valid(self):
        df = make_all_df()
        baseline = make_baseline()

        result = uc.run_monte_carlo(df, baseline, n_iterations=10, seed=42)
        sanitized = uc._sanitize(result)
        text = json.dumps(sanitized)

        self.assertNotIn("NaN", text)
        self.assertNotIn("Infinity", text)

        loaded = json.loads(text)
        self.assertIn("candidate_reach_frequency", loaded)
        self.assertIn("velocity_statistics", loaded)
        self.assertFalse(loaded["data_label_used"])


if __name__ == "__main__":
    unittest.main()