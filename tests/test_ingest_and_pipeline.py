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

import ingest  # noqa: E402
import run_pipeline  # noqa: E402


class TestParseLine(unittest.TestCase):
    def test_valid(self):
        r = ingest.parse_line("S1,182.4,8.1,27.6")
        self.assertEqual(r, {"station_id": "S1", "tds": 182.4, "turbidity": 8.1, "temperature": 27.6})

    def test_whitespace_and_newline(self):
        self.assertIsNotNone(ingest.parse_line("  S1 , 1 , 2 , 3 \r\n"))

    def test_invalid_variants(self):
        for bad in ["", None, "S1,1,2", "S1,a,b,c", "S1,1,2,3,4", ",1,2,3", "S1,nan,2,3", "S1,inf,2,3", "###"]:
            self.assertIsNone(ingest.parse_line(bad), bad)


class TestAggregator(unittest.TestCase):
    def test_median_per_window_and_flush_on_boundary(self):
        agg = ingest.IntervalAggregator(600)
        t0 = datetime(2026, 11, 1, 6, 0, 0)
        out = []
        for i, v in enumerate([100, 110, 5000]):  # 5000 = lonjakan sesaat
            out.append(agg.add(t0 + timedelta(seconds=60 * i),
                               {"station_id": "S1", "tds": v, "turbidity": 8.0, "temperature": 27.0}))
        self.assertEqual(out, [None, None, None])
        row = agg.add(t0 + timedelta(seconds=600),
                      {"station_id": "S1", "tds": 1, "turbidity": 1, "temperature": 1})
        self.assertEqual(row["tds"], 110.0)  # median menolak lonjakan 5000
        self.assertEqual(row["timestamp"], "2026-11-01 06:00:00")

    def test_finish_flushes_remaining(self):
        agg = ingest.IntervalAggregator(600)
        agg.add(datetime(2026, 11, 1, 6, 0, 5), {"station_id": "S1", "tds": 1, "turbidity": 2, "temperature": 3})
        self.assertIsNotNone(agg.finish())
        self.assertIsNone(agg.finish())

    def test_invalid_interval(self):
        with self.assertRaises(ValueError):
            ingest.IntervalAggregator(0)


class TestRunIngest(unittest.TestCase):
    def _clock(self, step_s):
        state = {"t": datetime(2026, 11, 1, 6, 0, 0)}

        def clock():
            state["t"] += timedelta(seconds=step_s)
            return state["t"]
        return clock

    def test_writes_csv_compatible_with_pipeline_and_skips_bad_lines(self):
        tmp = Path(tempfile.mkdtemp()) / "raw.csv"
        lines = list(ingest.simulate_lines(12, per_row=6, seed=1))
        stats = ingest.run_ingest(lines, tmp, 600, clock=self._clock(100), verbose=False)
        df = pd.read_csv(tmp)
        self.assertEqual(list(df.columns), ["timestamp", "station_id", "tds", "turbidity", "temperature"])
        self.assertEqual(stats["rows_written"], len(df))
        self.assertGreaterEqual(len(df), 11)
        self.assertEqual(stats["lines_total"], len(lines))
        self.assertTrue(df["timestamp"].is_monotonic_increasing)

    def test_max_rows_exact(self):
        tmp = Path(tempfile.mkdtemp()) / "raw.csv"
        lines = ingest.simulate_lines(30, per_row=6, seed=2)
        stats = ingest.run_ingest(lines, tmp, 600, max_rows=5, clock=self._clock(100), verbose=False)
        self.assertEqual(stats["rows_written"], 5)
        self.assertEqual(len(pd.read_csv(tmp)), 5)

    def test_simulator_contains_anomaly(self):
        tmp = Path(tempfile.mkdtemp()) / "raw.csv"
        lines = ingest.simulate_lines(40, per_row=6, seed=3)
        ingest.run_ingest(lines, tmp, 600, clock=self._clock(100), verbose=False)
        self.assertGreater(pd.read_csv(tmp)["tds"].max(), 400)

    def test_never_overwrites_via_main_names_are_unique_per_session(self):
        out_dir = Path(tempfile.mkdtemp())
        ingest.main(["--simulate", "--fast", "--rows", "3", "--out-dir", str(out_dir)])
        files = list(out_dir.glob("water_quality_raw_*.csv"))
        self.assertEqual(len(files), 1)

    def test_main_requires_port_or_simulate(self):
        with self.assertRaises(SystemExit):
            ingest.main([])


class TestRunPipelineCli(unittest.TestCase):
    def test_missing_input_returns_error_code(self):
        self.assertEqual(run_pipeline.main(["--input", "tidak_ada_file.csv"]), 2)

    def test_step_order_respects_dependencies(self):
        names = [n for n, _ in run_pipeline.STEPS]
        self.assertLess(names.index("baseline"), names.index("anomaly_detection"))
        self.assertLess(names.index("anomaly_detection"), names.index("virtual_stations"))
        self.assertLess(names.index("virtual_stations"), names.index("source_reach"))
        self.assertLess(names.index("source_reach"), names.index("uncertainty"))
        self.assertEqual(names[-1], "export_json")


if __name__ == "__main__":
    unittest.main()
