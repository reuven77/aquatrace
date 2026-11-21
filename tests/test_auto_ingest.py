"""
AQUATRACE - tests/test_auto_ingest.py
====================================
Unit test komprehensif untuk sistem background ingestion otomatis:
1. Verifikasi run_ingest_cycle() memanggil ingest_sheet dan pipeline secara berurutan.
2. Verifikasi mode commissioning melewatkan analisis hilir (guard tetap aktif).
3. Verifikasi penanganan eksepsi jaringan/data tanpa membuat web crash (status = ERROR).
4. Verifikasi thread background berstatus daemon dan siklus start/stop bersih.
5. Verifikasi endpoint web /api/ingest_status, /api/status, /api/validation, dan /api/sync_sheet.
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
WEB = ROOT / "web"

for p in [str(ROOT), str(SRC), str(WEB)]:
    if p not in sys.path:
        sys.path.insert(0, p)

import auto_ingest
from web.app import app


class TestAutoIngest(unittest.TestCase):
    def setUp(self):
        auto_ingest.reset_state_for_testing()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        self.client = app.test_client()

    def tearDown(self):
        auto_ingest.reset_state_for_testing()
        self.temp_dir.cleanup()

    def _create_sample_csv(self, commissioning: bool = False) -> Path:
        """Membuat file CSV sintetis untuk keperluan pengujian offline."""
        csv_path = self.temp_path / "sample_water_quality.csv"
        n = 10
        if commissioning:
            df = pd.DataFrame({
                "timestamp": pd.date_range("2026-11-21 00:00:00", periods=n, freq="10min"),
                "station_id": ["S1"] * n,
                "tds": [0.0] * n,
                "turbidity": [-118.0] * n,
                "temperature": [0.0] * n,
                "station_gps_lat": [-6.17077] * n,
                "station_gps_lon": [106.64607] * n,
                "commissioning_flag": [True] * n,
            })
        else:
            df = pd.DataFrame({
                "timestamp": pd.date_range("2026-11-21 00:00:00", periods=n, freq="10min"),
                "station_id": ["S1"] * n,
                "tds": [180.0] * n,
                "turbidity": [12.5] * n,
                "temperature": [28.2] * n,
                "station_gps_lat": [-6.17077] * n,
                "station_gps_lon": [106.64607] * n,
                "commissioning_flag": [False] * n,
            })
        df.to_csv(csv_path, index=False)
        return csv_path

    @patch("auto_ingest.run_pipeline_steps")
    @patch("ingest_sheet.run_ingest_sheet")
    def test_run_ingest_cycle_normal(self, mock_ingest, mock_pipeline):
        """Memverifikasi ingest normal memanggil pipeline secara berurutan dan status OK."""
        csv_file = self._create_sample_csv(commissioning=False)
        mock_ingest.return_value = {
            "total_lines": 50,
            "valid_readings": 48,
            "bad_lines": 2,
            "aggregated_rows": 10,
            "output_file": str(csv_file),
            "latest_file": str(csv_file),
        }

        status = auto_ingest.run_ingest_cycle(local_csv_path=csv_file, verbose=False)

        mock_ingest.assert_called_once()
        mock_pipeline.assert_called_once_with(csv_file, verbose=False)
        self.assertEqual(status["last_ingest_status"], "OK")
        self.assertIsNone(status["last_ingest_error"])
        self.assertGreaterEqual(status["ingest_count_total"], 1)
        self.assertIsNotNone(status["last_ingest_at"])

    @patch("auto_ingest.run_pipeline_steps")
    @patch("ingest_sheet.run_ingest_sheet")
    def test_run_ingest_cycle_commissioning_skips_downstream(self, mock_ingest, mock_pipeline):
        """Memverifikasi mode commissioning melewatkan eksekusi hilir pipeline."""
        csv_file = self._create_sample_csv(commissioning=True)
        mock_ingest.return_value = {
            "total_lines": 50,
            "valid_readings": 50,
            "bad_lines": 0,
            "aggregated_rows": 10,
            "output_file": str(csv_file),
            "latest_file": str(csv_file),
        }

        status = auto_ingest.run_ingest_cycle(local_csv_path=csv_file, verbose=False)

        mock_ingest.assert_called_once()
        # Pipeline hilir TIDAK boleh dipanggil saat sensor belum di air
        mock_pipeline.assert_not_called()
        self.assertEqual(status["last_ingest_status"], "COMMISSIONING")
        self.assertIn("Commissioning mode", status["note"])

    @patch("ingest_sheet.run_ingest_sheet")
    def test_run_ingest_cycle_handles_exception_without_crash(self, mock_ingest):
        """Memverifikasi kegagalan jaringan tidak menyebabkan crash dan tercatat sebagai ERROR."""
        mock_ingest.side_effect = RuntimeError("Koneksi Google Sheets timeout (HTTP 504)")

        status = auto_ingest.run_ingest_cycle(verbose=False)

        self.assertEqual(status["last_ingest_status"], "ERROR")
        self.assertIn("504", status["last_ingest_error"])
        self.assertGreaterEqual(status["ingest_count_total"], 1)

    def test_start_and_stop_background_daemon_thread(self):
        """Memverifikasi start_background membuat thread daemon dan stop_background menghentikan bersih."""
        started = auto_ingest.start_background(interval_sec=2)
        self.assertTrue(started)

        thread = auto_ingest._THREAD
        self.assertIsNotNone(thread)
        self.assertTrue(thread.is_alive())
        self.assertTrue(thread.daemon)

        status = auto_ingest.get_status()
        self.assertTrue(status["is_auto_running"])
        self.assertEqual(status["interval_sec"], 2)
        self.assertGreaterEqual(status["next_ingest_in_sec"], 0)
        self.assertLessEqual(status["next_ingest_in_sec"], 2)

        # Hentikan background thread
        auto_ingest.stop_background(timeout=2.0)
        self.assertFalse(auto_ingest.get_status()["is_auto_running"])
        if thread is not None:
            self.assertFalse(thread.is_alive())

    def test_api_ingest_status_and_status_endpoints(self):
        """Memverifikasi endpoint /api/ingest_status dan /api/status mengembalikan field standar."""
        for ep in ["/api/ingest_status", "/api/status"]:
            resp = self.client.get(ep)
            self.assertEqual(resp.status_code, 200)
            data = resp.get_json()
            self.assertIn("last_ingest_at", data)
            self.assertIn("last_ingest_status", data)
            self.assertIn("next_ingest_in_sec", data)
            self.assertIn("ingest_count_total", data)
            self.assertIn("is_auto_running", data)
            self.assertIn("interval_sec", data)

    def test_api_validation_includes_auto_ingest(self):
        """Memverifikasi endpoint /api/validation menyertakan data auto_ingest."""
        resp = self.client.get("/api/validation")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertIn("auto_ingest", data)
        self.assertIn("last_ingest_status", data["auto_ingest"])

    @patch("auto_ingest.run_ingest_cycle")
    def test_api_sync_sheet_force_refresh(self, mock_cycle):
        """Memverifikasi tombol 'Tarik Sheets' memanggil run_ingest_cycle secara sinkron."""
        mock_cycle.return_value = {
            "last_ingest_status": "OK",
            "last_ingest_error": None,
            "note": "Sinkronisasi berhasil",
            "stats": {"valid_readings": 120, "aggregated_rows": 12},
        }

        resp = self.client.post("/api/sync_sheet")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["stats"]["valid_readings"], 120)
        self.assertEqual(data["stats"]["aggregated_rows"], 12)
        mock_cycle.assert_called_once_with(verbose=False)


if __name__ == "__main__":
    unittest.main()
