"""
AQUATRACE - tests/test_nowcasting_commissioning_guard.py
========================================================
Unit test untuk Guard Commissioning pada Nowcasting (Phase 7):
1. Kasus A: 100% data commissioning / excluded -> forecast KOSONG, status COMMISSIONING_NO_VALID_DATA, rasio 0.0, TANPA impact tinggi.
2. Kasus B: 80% data commissioning (20% valid) -> status COMMISSIONING_MAJORITY_INVALID (< 0.5), forecast kosong.
3. Kasus C: 100% data valid -> status ACTIVE, forecast terisi normal, impact absolut (nilai tinggi -> "tinggi", nilai normal -> "sedang/rendah").
4. Verifikasi build_forecast_report menyertakan nowcasting_status dan valid_input_ratio.
5. Verifikasi main() tidak crash saat status bukan ACTIVE dan mencetak pesan DILEWATI secara jujur.
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import nowcasting as nc  # noqa: E402


def make_test_baseline() -> dict:
    return {
        "parameters": {
            "tds": {"median": 180.0, "mad": 10.0},
            "turbidity": {"median": 8.0, "mad": 2.0},
            "temperature": {"median": 27.0, "mad": 1.0},
        },
        "diurnal_temperature_median": {str(h): 27.0 for h in range(24)},
    }


class TestNowcastingCommissioningGuard(unittest.TestCase):
    def setUp(self):
        self.baseline = make_test_baseline()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_case_a_all_commissioning_returns_empty_forecast(self):
        """Kasus A: Semua baris commissioning -> forecast KOSONG, status COMMISSIONING_NO_VALID_DATA."""
        n = 10
        # Data artefak commissioning: ADC turbidity ~3000, temp 0, tds 0
        df = pd.DataFrame({
            "timestamp": pd.date_range("2026-11-21 00:00:00", periods=n, freq="10min"),
            "station_id": ["S1"] * n,
            "tds": [0.0] * n,
            "turbidity": [3000.0] * n,
            "temperature": [0.0] * n,
            "excluded_flag": [False] * n,
            "quality_flags": ["COMMISSIONING_MODE"] * n,
        })

        forecast_df, status, ratio = nc.generate_forecasts(df, self.baseline)

        self.assertTrue(forecast_df.empty)
        self.assertEqual(status, "COMMISSIONING_NO_VALID_DATA")
        self.assertEqual(ratio, 0.0)

        # Verifikasi TIDAK ADA level dampak "tinggi" yang terbit dari data artefak
        if not forecast_df.empty:
            self.assertNotIn("tinggi", forecast_df["impact_level"].values)

    def test_case_a_all_excluded_flag_returns_empty_forecast(self):
        """Kasus A variasi: Semua baris excluded_flag=True -> forecast KOSONG."""
        n = 8
        df = pd.DataFrame({
            "timestamp": pd.date_range("2026-11-21 00:00:00", periods=n, freq="10min"),
            "station_id": ["S1"] * n,
            "tds": [180.0] * n,
            "turbidity": [2500.0] * n,
            "temperature": [28.0] * n,
            "excluded_flag": [True] * n,
            "quality_flags": ["NORMAL"] * n,
        })

        forecast_df, status, ratio = nc.generate_forecasts(df, self.baseline)
        self.assertTrue(forecast_df.empty)
        self.assertEqual(status, "COMMISSIONING_NO_VALID_DATA")
        self.assertEqual(ratio, 0.0)

    def test_case_b_majority_commissioning_skipped(self):
        """Kasus B: 80% commissioning, 20% valid -> status COMMISSIONING_MAJORITY_INVALID."""
        n = 10  # 8 commissioning, 2 valid (ratio valid = 2/10 = 0.2 < 0.5)
        flags = ["COMMISSIONING_MODE"] * 8 + ["NORMAL"] * 2
        df = pd.DataFrame({
            "timestamp": pd.date_range("2026-11-21 00:00:00", periods=n, freq="10min"),
            "station_id": ["S1"] * n,
            "tds": [0.0] * 8 + [180.0] * 2,
            "turbidity": [3000.0] * 8 + [8.5] * 2,
            "temperature": [0.0] * 8 + [27.5] * 2,
            "excluded_flag": [False] * n,
            "quality_flags": flags,
        })

        forecast_df, status, ratio = nc.generate_forecasts(df, self.baseline, min_valid_ratio=0.5)

        self.assertTrue(forecast_df.empty)
        self.assertEqual(status, "COMMISSIONING_MAJORITY_INVALID")
        self.assertAlmostEqual(ratio, 0.2)

    def test_case_c_all_valid_computed_normally_with_absolute_thresholds(self):
        """Kasus C: 100% valid -> status ACTIVE, forecast normal, dampak absolut tetap berlaku."""
        n = 8
        # Skenario 1: Nilai turbidity tinggi valid (100 NTU > high 25 NTU)
        df_high = pd.DataFrame({
            "timestamp": pd.date_range("2026-11-21 00:00:00", periods=n, freq="10min"),
            "station_id": ["S1"] * n,
            "tds": [180.0] * n,
            "turbidity": [100.0] * n,
            "temperature": [27.0] * n,
            "excluded_flag": [False] * n,
            "quality_flags": ["NORMAL"] * n,
        })

        forecast_df, status, ratio = nc.generate_forecasts(df_high, self.baseline)

        self.assertFalse(forecast_df.empty)
        self.assertEqual(status, "ACTIVE")
        self.assertEqual(ratio, 1.0)
        self.assertIn("tinggi", forecast_df["impact_level"].values)

        # Skenario 2: Nilai normal (turbidity 8 NTU, tds 180 ppm, temp 27 C)
        df_normal = pd.DataFrame({
            "timestamp": pd.date_range("2026-11-21 00:00:00", periods=n, freq="10min"),
            "station_id": ["S1"] * n,
            "tds": [180.0] * n,
            "turbidity": [8.0] * n,
            "temperature": [27.0] * n,
            "excluded_flag": [False] * n,
            "quality_flags": ["NORMAL"] * n,
        })
        forecast_normal, status_norm, _ = nc.generate_forecasts(df_normal, self.baseline)
        self.assertEqual(status_norm, "ACTIVE")
        self.assertEqual(set(forecast_normal["impact_level"].values), {"rendah"})

    def test_build_forecast_report_includes_status_and_ratio(self):
        """Memverifikasi build_forecast_report menyertakan nowcasting_status & valid_input_ratio."""
        forecast_df = pd.DataFrame(columns=nc.FORECAST_COLUMNS)
        report = nc.build_forecast_report(
            forecast_df,
            self.baseline,
            nowcasting_status="COMMISSIONING_NO_VALID_DATA",
            valid_input_ratio=0.0,
        )

        self.assertIn("nowcasting_status", report)
        self.assertEqual(report["nowcasting_status"], "COMMISSIONING_NO_VALID_DATA")
        self.assertIn("valid_input_ratio", report)
        self.assertEqual(report["valid_input_ratio"], 0.0)
        self.assertEqual(report["forecast_count"], 0)

    def test_main_does_not_crash_on_commissioning_and_prints_skipped(self):
        """Memverifikasi main() menangani status non-ACTIVE dengan anggun dan mencetak DILEWATI."""
        n = 10
        dummy_input = pd.DataFrame({
            "timestamp": pd.date_range("2026-11-21 00:00:00", periods=n, freq="10min"),
            "station_id": ["S1"] * n,
            "tds": [0.0] * n,
            "turbidity": [2900.0] * n,
            "temperature": [0.0] * n,
            "excluded_flag": [False] * n,
            "quality_flags": ["COMMISSIONING_MODE"] * n,
        })

        in_csv = self.temp_path / "all_stations_dummy.csv"
        dummy_input.to_csv(in_csv, index=False)

        base_file = self.temp_path / "baseline_dummy.json"
        base_file.write_text(json.dumps(self.baseline), encoding="utf-8")

        out_csv = self.temp_path / "forecast.csv"
        out_json = self.temp_path / "forecast.json"

        with patch("nowcasting.INPUT_CSV", in_csv), \
             patch("nowcasting.BASELINE_JSON", base_file), \
             patch("nowcasting.OUTPUT_CSV", out_csv), \
             patch("nowcasting.OUTPUT_JSON", out_json), \
             patch("sys.stdout", new_callable=io.StringIO) as mock_stdout:

            nc.main()
            stdout_str = mock_stdout.getvalue()

            self.assertIn("NOWCASTING DILEWATI", stdout_str)
            self.assertIn("COMMISSIONING_NO_VALID_DATA", stdout_str)
            self.assertIn("Level dampak TIDAK dihitung dari artefak", stdout_str)

            # Verifikasi file JSON ditulis dengan status non-ACTIVE
            self.assertTrue(out_json.exists())
            with open(out_json, "r", encoding="utf-8") as f:
                saved_report = json.load(f)
            self.assertEqual(saved_report["nowcasting_status"], "COMMISSIONING_NO_VALID_DATA")
            self.assertEqual(saved_report["forecast_count"], 0)


if __name__ == "__main__":
    unittest.main()
