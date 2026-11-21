"""
Unit test untuk endpoint /api/validation pada web/app.py.
Memverifikasi:
- Struktur respon /api/validation memiliki kunci layers, virtual_calibration, dan comparison_table.
- Status PARTIAL saat field referensi paper memiliki nilai null yang belum diekstrak.
- Ketahanan terhadap file hilang (fallback aman dan tidak crash / 500).
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = ROOT / "web"
SRC_DIR = ROOT / "src"

for d in [str(ROOT), str(WEB_DIR), str(SRC_DIR)]:
    if d not in sys.path:
        sys.path.insert(0, d)

from web.app import app


class TestWebValidationEndpoint(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_validation_endpoint_structure_and_partial_paper(self):
        # Jalankan GET /api/validation pada kondisi aktif
        res = self.client.get("/api/validation")
        self.assertEqual(res.status_code, 200)

        data = res.get_json()
        self.assertIn("layers", data)
        self.assertIn("virtual_calibration", data)
        self.assertIn("comparison_table", data)

        layers = data["layers"]
        self.assertIn("synthetic", layers)
        self.assertIn("paper_reference", layers)
        self.assertIn("sensor_physical", layers)

        # Status paper adalah PARTIAL karena St1 & St3 memiliki field null
        paper = layers["paper_reference"]
        self.assertEqual(paper["status"], "PARTIAL")
        self.assertIsInstance(paper["missing_fields"], list)
        self.assertTrue(len(paper["missing_fields"]) > 0)
        self.assertTrue(any("St1" in f for f in paper["missing_fields"]))

        # Virtual calibration status dan tag inference
        vcal = data["virtual_calibration"]
        self.assertIn(vcal["status"], ["CALIBRATED", "FALLBACK"])
        self.assertIsInstance(vcal.get("inference_tags"), list)

    def test_validation_endpoint_graceful_missing_files(self):
        # Patch semua path agar menunjuk ke file yang tidak ada
        non_existent = self.temp_path / "tidak_ada.json"

        with (
            patch("web.app.BASELINE_JSON", non_existent),
            patch("web.app.REFERENCE_BASELINE_JSON", non_existent),
            patch("web.app.VIRTUAL_CALIBRATION_JSON", non_existent),
            patch("web.app.BASELINE_VALIDATION_REPORT_JSON", non_existent),
            patch("web.app.WATER_QUALITY_RAW_SHEETS_LATEST", non_existent),
            patch("web.app.WATER_QUALITY_RAW_CSV", non_existent),
        ):
            res = self.client.get("/api/validation")
            self.assertEqual(res.status_code, 200)

            data = res.get_json()
            layers = data["layers"]
            self.assertEqual(layers["synthetic"]["status"], "NOT-READY")
            self.assertEqual(layers["paper_reference"]["status"], "NOT-READY")
            self.assertEqual(layers["sensor_physical"]["status"], "NOT-STARTED")
            self.assertEqual(data["virtual_calibration"]["status"], "FALLBACK")
            self.assertEqual(data["comparison_table"], [])


if __name__ == "__main__":
    unittest.main()
