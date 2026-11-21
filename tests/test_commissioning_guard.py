"""
Unit test untuk Guard Data Commissioning (Sensor Uji Bangku / Belum di Air).
Memverifikasi:
- Deteksi mode commissioning via _detect_commissioning_mode()
- Penandaan COMMISSIONING_MODE pada preprocessing
- Penolakan perhitungan baseline saat data commissioning dominan
- Pengecualian / bypass deteksi anomali pada data commissioning
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from ingest_sheet import _detect_commissioning_mode  # noqa: E402
import preprocessing as prep  # noqa: E402
import baseline as bl  # noqa: E402
import anomaly_detection as ad  # noqa: E402


class TestCommissioningGuard(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)

        # DataFrame dummy data commissioning: suhu=0, turb=-118, tds=0
        n = 20
        self.dummy_df = pd.DataFrame({
            "timestamp": pd.date_range("2026-11-21 00:00:00", periods=n, freq="10min"),
            "station_id": ["S1"] * n,
            "station_type": ["physical"] * n,
            "station_gps_lat": [-6.17077] * n,
            "station_gps_lon": [106.64607] * n,
            "temperature": [0.0] * n,
            "turbidity": [-118.0] * n,
            "tds": [0.0] * n,
            "commissioning_flag": [True] * n,
        })

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_detect_commissioning_mode(self):
        # Harus mendeteksi mode commissioning = True untuk data uji bangku
        self.assertTrue(_detect_commissioning_mode(self.dummy_df))

        # Data valid air sungai normal: suhu=28.0, turb=15.0, tds=150.0
        normal_df = pd.DataFrame({
            "temperature": [28.0] * 10,
            "turbidity": [15.0] * 10,
            "tds": [150.0] * 10,
        })
        self.assertFalse(_detect_commissioning_mode(normal_df))

    def test_preprocessing_assigns_commissioning_mode(self):
        # Uji validasi commissioning
        issues = prep.validate_commissioning(self.dummy_df)
        self.assertEqual(len(issues), len(self.dummy_df))
        for idx in range(len(self.dummy_df)):
            self.assertIn("COMMISSIONING_MODE", issues[idx])

    def test_baseline_rejects_commissioning_data(self):
        # Buat dataframe processed dengan flag COMMISSIONING_MODE
        proc_df = self.dummy_df.copy()
        proc_df["quality_flags"] = "COMMISSIONING_MODE"
        proc_file = self.temp_path / "water_quality_processed.csv"
        proc_df.to_csv(proc_file, index=False)

        # Baseline wajib menolak dengan ValueError
        out_file = self.temp_path / "baseline.json"
        with self.assertRaises(ValueError) as ctx:
            bl.run_baseline(proc_file, out_file)
        self.assertIn("COMMISSIONING", str(ctx.exception))

    def test_anomaly_detection_skips_commissioning_data(self):
        proc_df = self.dummy_df.copy()
        proc_df["quality_flags"] = "COMMISSIONING_MODE"
        proc_df["data_label"] = "SYNTHETIC"

        baseline_dict = {
            "parameters": {
                "temperature": {"median": 27.5, "mad": 0.5},
                "turbidity": {"median": 8.0, "mad": 1.2},
                "tds": {"median": 180.0, "mad": 10.0},
            }
        }

        # Anomaly detection harus melewati deteksi dan mengembalikan status SKIPPED
        df_out, report = ad.run_anomaly_detection(proc_df, baseline_dict)
        self.assertEqual(report["status"], "SKIPPED_COMMISSIONING_MODE")
        self.assertEqual(df_out["anomaly_final_flag"].sum(), 0)


if __name__ == "__main__":
    unittest.main()
