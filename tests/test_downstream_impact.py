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

import aq_config as cfg  # noqa: E402
import downstream_impact as di  # noqa: E402

BASE = {
    "tds": {"median": 180.0, "mad": 10.0},
    "turbidity": {"median": 8.0, "mad": 2.0},
    "temperature": {"median": 27.0, "mad": 1.0},
}
EVENT = {"event_id": "E001", "station_id": "S1",
         "start_time": "2026-11-01T19:20:00", "end_time": "2026-11-01T21:50:00",
         "peak_tds": 680.0, "peak_turbidity": 108.0, "peak_temperature": 29.0}


class TestPredictDownstream(unittest.TestCase):
    def test_travel_minutes(self):
        # 1.5 km pada 2.5 m/s = 600 s
        self.assertAlmostEqual(di.travel_minutes("S1", "S2", 2.5), 600 / 60, places=6)

    def test_arrival_and_peak_attenuation(self):
        rows = di.predict_downstream(EVENT, BASE, 2.5)
        self.assertEqual([r["station_id"] for r in rows], ["S2", "S3", "S4", "S5"])
        s2 = rows[0]
        self.assertEqual(pd.Timestamp(s2["predicted_arrival_time"]),
                         pd.Timestamp("2026-11-01 19:20") + pd.Timedelta(minutes=600 / 60))
        # puncak = median + (puncak - median) * 0.9
        self.assertAlmostEqual(s2["predicted_peak_tds"], 180 + (680 - 180) * 0.9, places=2)
        # makin jauh makin kecil
        peaks = [r["predicted_peak_turbidity"] for r in rows]
        self.assertEqual(peaks, sorted(peaks, reverse=True))

    def test_impact_level_decreases_with_distance(self):
        rows = di.predict_downstream(EVENT, BASE, 2.5)
        self.assertEqual(rows[0]["predicted_impact_level"], "tinggi")
        self.assertIn(rows[-1]["predicted_impact_level"], {"sedang", "tinggi"})

    def test_origin_last_station_has_no_downstream(self):
        ev = {**EVENT, "station_id": "S5"}
        self.assertEqual(di.predict_downstream(ev, BASE), [])

    def test_unknown_station_returns_empty(self):
        self.assertEqual(di.predict_downstream({**EVENT, "station_id": "S9"}, BASE), [])

    def test_missing_peak_gives_none_not_crash(self):
        ev = {**EVENT, "peak_temperature": None}
        rows = di.predict_downstream(ev, BASE)
        self.assertIsNone(rows[0]["predicted_peak_temperature"])

    def test_slower_velocity_arrives_later(self):
        fast = di.predict_downstream(EVENT, BASE, 2.5)[0]["predicted_travel_minutes"]
        slow = di.predict_downstream(EVENT, BASE, 0.5)[0]["predicted_travel_minutes"]
        self.assertGreater(slow, fast)


class TestCompare(unittest.TestCase):
    def _all_df(self, detect_minutes: float | None) -> pd.DataFrame:
        ts = pd.date_range("2026-11-01 18:00", periods=40, freq="10min")
        rows = []
        for st in cfg.STATIONS_ORDER:
            for t in ts:
                flag = False
                if st == "S2" and detect_minutes is not None:
                    flag = t == pd.Timestamp("2026-11-01 19:20") + pd.Timedelta(minutes=detect_minutes)
                rows.append({"timestamp": t, "station_id": st, "tds": 400.0 if flag else 180.0,
                             "turbidity": 60.0 if flag else 8.0, "anomaly_final_flag": flag})
        return pd.DataFrame(rows)

    def test_closure_label_and_error(self):
        preds = [r for r in di.predict_downstream(EVENT, BASE, 2.5) if r["station_id"] == "S2"]
        out = di.compare_with_observed(preds, self._all_df(10))
        self.assertEqual(out[0]["evaluation_type"], "closure_test_on_simulated_data")
        self.assertTrue(out[0]["observed_detected"])
        self.assertAlmostEqual(out[0]["arrival_error_minutes"], 10 - 600 / 60, places=1)

    def test_not_detected(self):
        preds = [r for r in di.predict_downstream(EVENT, BASE, 2.5) if r["station_id"] == "S2"]
        out = di.compare_with_observed(preds, self._all_df(None))
        self.assertFalse(out[0]["observed_detected"])
        self.assertIsNone(out[0]["arrival_error_minutes"])


class TestRunDownstream(unittest.TestCase):
    def test_end_to_end_with_files(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "events.json").write_text(json.dumps({"events": [EVENT]}), encoding="utf-8")
        (tmp / "baseline.json").write_text(json.dumps({"parameters": BASE}), encoding="utf-8")
        ts = pd.date_range("2026-11-01 18:00", periods=40, freq="10min")
        rows = [{"timestamp": t, "station_id": s, "tds": 180.0, "turbidity": 8.0,
                 "anomaly_final_flag": False} for s in cfg.STATIONS_ORDER for t in ts]
        pd.DataFrame(rows).to_csv(tmp / "all.csv", index=False)
        res = di.run_downstream_impact(tmp / "events.json", tmp / "baseline.json", tmp / "all.csv")
        self.assertEqual(res["summary"]["n_predictions"], 4)
        self.assertEqual(res["summary"]["n_detected"], 0)
        self.assertFalse(any("data_label" in row for row in res["predictions"]))


if __name__ == "__main__":
    unittest.main()
