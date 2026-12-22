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

import aq_config as cfg  # noqa: E402
import virtual_stations as vs  # noqa: E402


class TestConfig(unittest.TestCase):
    def test_default_velocity_reproduces_legacy_lags(self):
        lags = {s: c["lag"] for s, c in cfg.build_station_config().items()}
        self.assertEqual(lags, {"S1": 0, "S2": 1, "S3": 2, "S4": 3, "S5": 4})

    def test_slower_flow_gives_larger_lags(self):
        slow = cfg.build_station_config(0.5)
        fast = cfg.build_station_config(2.5)
        for st in ("S2", "S3", "S4", "S5"):
            self.assertGreater(slow[st]["lag"], fast[st]["lag"])

    def test_lag_formula(self):
        # 6 km pada 1 m/s = 6000 s = 10 sampel 10 menit
        self.assertEqual(cfg.lag_samples_from_velocity(6.0, 1.0, 10.0), 10)

    def test_invalid_velocity_raises(self):
        with self.assertRaises(ValueError):
            cfg.lag_samples_from_velocity(1.0, 0.0)
        with self.assertRaises(ValueError):
            cfg.lag_samples_from_velocity(1.0, 1.0, -5.0)

    def test_consistency_of_station_tables(self):
        self.assertEqual(set(cfg.CHAINAGE_KM), set(cfg.STATIONS_ORDER))
        self.assertEqual(set(cfg.ATTENUATION), set(cfg.STATIONS_ORDER))
        self.assertEqual(cfg.PHYSICAL_STATIONS, ["S1", "S2", "S3", "S4", "S5"])
        self.assertEqual(cfg.PARAMS, ["tds", "ec", "turbidity", "temperature"])
        self.assertIn("gid=629271145", cfg.STATION_SHEET_URLS["S1"])
        km = [cfg.CHAINAGE_KM[s] for s in cfg.STATIONS_ORDER]
        self.assertEqual(km, sorted(km))

    def test_virtual_stations_use_central_config(self):
        self.assertEqual(vs.STATION_CONFIG, cfg.build_station_config())
        self.assertEqual(vs.STATIONS_ORDER, cfg.STATIONS_ORDER)

    def test_config_report_labels_simulation(self):
        rep = vs.build_config_report()
        self.assertIn("SIMULATED", rep["data_origin"])
        self.assertEqual(rep["simulation_assumptions"]["assumed_flow_velocity_m_per_s"],
                         cfg.FLOW_VELOCITY_M_S)


if __name__ == "__main__":
    unittest.main()
