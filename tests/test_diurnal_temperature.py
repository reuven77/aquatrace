from __future__ import annotations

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

import baseline as bl  # noqa: E402
import nowcasting as nc  # noqa: E402
import export_json as ej  # noqa: E402


class TestDiurnalBaseline(unittest.TestCase):
    def _df(self, hours_counts: dict[int, int], temp_by_hour: dict[int, float]) -> pd.DataFrame:
        rows = []
        day = 0
        for h, n in hours_counts.items():
            for k in range(n):
                rows.append({"timestamp": pd.Timestamp("2026-11-01") + pd.Timedelta(days=day, hours=h, minutes=k),
                             "temperature": temp_by_hour[h]})
            day += 0
        return pd.DataFrame(rows)

    def test_only_hours_with_enough_samples_kept(self):
        df = self._df({6: 6, 7: 5}, {6: 25.0, 7: 26.0})
        out = bl.compute_diurnal_temperature(df, min_samples=6)
        self.assertEqual(set(out), {"6"})
        self.assertAlmostEqual(out["6"], 25.0)

    def test_missing_columns_returns_empty(self):
        self.assertEqual(bl.compute_diurnal_temperature(pd.DataFrame({"x": [1]})), {})


class TestNowcastingDiurnalReference(unittest.TestCase):
    def test_reference_uses_target_hour(self):
        diurnal = {"15": 29.0}
        ref = nc._diurnal_reference(diurnal, pd.Timestamp("2026-11-01 14:50"), 20, 27.0)
        self.assertEqual(ref, 29.0)  # 14:50 + 20 menit = 15:10 -> jam 15

    def test_fallback_to_global_median(self):
        ref = nc._diurnal_reference({"3": 25.0}, pd.Timestamp("2026-11-01 14:50"), 10, 27.5)
        self.assertEqual(ref, 27.5)
        self.assertEqual(nc._diurnal_reference({}, pd.Timestamp("2026-11-01 14:50"), 10, 27.5), 27.5)
        self.assertEqual(nc._diurnal_reference({"15": 29.0}, pd.NaT, 10, 27.5), 27.5)

    def _forecast(self, baseline: dict) -> pd.DataFrame:
        n = 8
        ts = pd.date_range("2026-11-01 14:00", periods=n, freq="10min")
        df = pd.DataFrame({
            "timestamp": ts, "station_id": "S1",
            "tds": [180.0] * n, "turbidity": [8.0] * n, "temperature": [29.0] * n,
            "overall_status": "NORMAL", "anomaly_final_flag": False,
        })
        return nc.generate_forecasts(df, baseline)[0]

    def test_normal_afternoon_warmth_not_flagged_when_diurnal_known(self):
        base_global = {"parameters": {
            "tds": {"median": 180.0, "mad": 10.0},
            "turbidity": {"median": 8.0, "mad": 2.0},
            "temperature": {"median": 27.0, "mad": 1.0}}}
        without = self._forecast(base_global)
        self.assertIn("sedang", set(without["impact_level"]))  # 29 vs 27 -> delta 2.0 -> sedang/tinggi
        with_diurnal = {**base_global, "diurnal_temperature_median": {str(h): 29.0 for h in range(24)}}
        res = self._forecast(with_diurnal)
        self.assertEqual(set(res["impact_level"]), {"rendah"})

    def test_real_temperature_jump_still_flagged_with_diurnal(self):
        base = {"parameters": {
            "tds": {"median": 180.0, "mad": 10.0},
            "turbidity": {"median": 8.0, "mad": 2.0},
            "temperature": {"median": 27.0, "mad": 1.0}},
            "diurnal_temperature_median": {str(h): 27.0 for h in range(24)}}
        n = 8
        df = pd.DataFrame({
            "timestamp": pd.date_range("2026-11-01 14:00", periods=n, freq="10min"),
            "station_id": "S1", "tds": [180.0] * n, "turbidity": [8.0] * n,
            "temperature": [31.0] * n, "overall_status": "NORMAL", "anomaly_final_flag": False})
        res, *_ = nc.generate_forecasts(df, base)
        self.assertIn("tinggi", set(res["impact_level"]))


class TestConsistencyScoreExport(unittest.TestCase):
    def test_latest_has_single_consistency_score(self):
        rows = []
        for st in ["S1", "S2", "S3", "S4", "S5"]:
            rows.append({"timestamp": pd.Timestamp("2026-01-01"), "station_id": st,
                         "station_type": "virtual", "tds": 180.0, "turbidity": 8.0,
                         "temperature": 27.0, "max_abs_z": 1.0, "dominant_parameter": "tds",
                         "overall_status": "NORMAL", "anomaly_final_flag": False})
        latest = ej._build_latest(
            pd.DataFrame(rows), {"parameters": {}},
            {"latest_status": {"candidate_reach": "S1-S2", "confidence_percent": 80}},
            {"reach_confidence_percent": 88}, {"latest_by_station": {}}, {})
        self.assertEqual(latest["consistency_score_percent"], 88)
        self.assertIn("BUKAN probabilitas", latest["consistency_score_note"])
        self.assertIn("SIMULATED", latest["data_origin"])
        self.assertEqual(latest["confidence_percent"], 80)  # kompatibilitas mundur


if __name__ == "__main__":
    unittest.main()
