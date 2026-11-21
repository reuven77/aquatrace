"""
Unit test untuk kalibrasi stasiun virtual dari file eksternal (src/virtual_stations.py).
Memverifikasi:
- Pembacaan konfigurasi terkalibrasi dari virtual_calibration.json (lag S5 = 20 bukan 4).
- Fallback aman ke konfigurasi default saat file kalibrasi tidak ditemukan.
- Metadata kalibrasi (calibration_source dan inference_tags) tersimpan dalam config report.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import virtual_stations as vs  # noqa: E402


class TestVirtualCalibration(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_load_calibration_from_file(self):
        mock_calib = {
            "source_elevation": "gis/vert_cisadane_raw.geojson (terverifikasi)",
            "default_scenario": "dry_season",
            "flow_velocity_m_per_s": {
                "dry": 0.5,
                "wet": 1.5,
                "inference_tag": "INFERENCE-DARI-ELEVASI-VERTEX + FISIKA-UMUM",
            },
            "derived_lag_samples": {
                "dry_season": {
                    "S2": 5,
                    "S3": 10,
                    "S4": 15,
                    "S5": 20,
                },
                "wet_season": {
                    "S2": 1,
                    "S3": 3,
                    "S4": 5,
                    "S5": 6,
                },
            },
            "derived_attenuation": {
                "k_per_km": 0.15,
                "values_dry": {
                    "S2": 0.799,
                    "S3": 0.638,
                    "S4": 0.509,
                    "S5": 0.407,
                },
                "inference_tag": "INFERENCE-PROVISIONAL",
            },
            "dispersion_window": {
                "S2": 1,
                "S3": 2,
                "S4": 2,
                "S5": 3,
                "inference_tag": "ASUMSI-FISIKA-UMUM",
            },
        }
        calib_file = self.temp_path / "virtual_calibration.json"
        calib_file.write_text(json.dumps(mock_calib), encoding="utf-8")

        cfg, source, data = vs._load_calibration(path=calib_file)

        # Lag S5 pada musim kemarau adalah 20 sampel (bukan 4 tebakan lama)
        self.assertEqual(int(cfg["S5"]["lag"]), 20)
        self.assertNotEqual(int(cfg["S5"]["lag"]), 4)

        # Lag S2 terkalibrasi adalah 5 sampel
        self.assertEqual(int(cfg["S2"]["lag"]), 5)

        # Sumber kalibrasi terisi nama file
        self.assertEqual(source, str(calib_file))
        self.assertIn("default_scenario", data)

    def test_load_calibration_fallback_when_missing(self):
        missing_file = self.temp_path / "file_kalibrasi_pasti_tidak_ada.json"
        cfg, source, data = vs._load_calibration(path=missing_file)

        # Harus fallback aman tanpa crash
        self.assertEqual(source, "FALLBACK-HARDCODE")
        self.assertIn("S1", cfg)
        self.assertIn("S5", cfg)

    def test_build_config_report_metadata(self):
        report = vs.build_config_report()
        self.assertIn("calibration_source", report)
        self.assertIn("inference_tags", report)
        self.assertIn("station_config", report)
        self.assertIn("S5", report["station_config"])


if __name__ == "__main__":
    unittest.main()
