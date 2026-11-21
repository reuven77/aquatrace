"""
Unit test untuk src/validate_baseline.py
Memverifikasi klasifikasi SESUAI, MELESET, REVISI, N/A dan pembuatan laporan validasi baseline.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.validate_baseline import (
    classify_value,
    compare,
    load_reference,
    load_synthetics,
    write_report,
)


class TestValidateBaseline(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_classify_value(self):
        # Suhu 27.5 di dalam [26.78, 29.43] -> SESUAI
        self.assertEqual(classify_value(27.5, [26.78, 29.43]), "SESUAI")

        # Turbidity 8.0 di dalam [4.63, 34.125] -> SESUAI
        self.assertEqual(classify_value(8.0, [4.63, 34.125]), "SESUAI")

        # TDS 180 terhadap [0, 100] -> MELESET (180 <= 200)
        self.assertEqual(classify_value(180.0, [0.0, 100.0]), "MELESET")

        # Turbidity 3000 terhadap [4.63, 34.125] -> REVISI (> 2 * 34.125)
        self.assertEqual(classify_value(3000.0, [4.63, 34.125]), "REVISI")

        # Field null / None -> N/A
        self.assertEqual(classify_value(180.0, None), "N/A")
        self.assertEqual(classify_value(25.0, []), "N/A")

    def test_load_and_compare(self):
        # Mock baseline.json dengan nilai sintetis:
        # Suhu=27.5, Turbidity=8.0, TDS=180.0
        mock_baseline = {
            "parameters": {
                "temperature": {"median": 27.5, "mad": 0.5},
                "turbidity": {"median": 8.0, "mad": 1.2},
                "tds": {"median": 180.0, "mad": 10.0},
            }
        }
        baseline_file = self.temp_path / "baseline.json"
        baseline_file.write_text(json.dumps(mock_baseline), encoding="utf-8")

        mock_reference = {
            "citation": "Ramadhawati et al. (2021)",
            "stations": {
                "St2_Bendung_Pasar_Baru_Tangerang": {
                    "temperature_c": [26.78, 29.43],
                    "turbidity_ntu": [4.63, 34.125],
                    "tds_mgl": [0.0, 100.0],
                }
            },
        }
        ref_file = self.temp_path / "reference.json"
        ref_file.write_text(json.dumps(mock_reference), encoding="utf-8")

        synthetics = load_synthetics(baseline_file)
        reference = load_reference(ref_file)

        rows = compare(synthetics, reference)
        row_map = {r["parameter"]: r for r in rows}

        self.assertEqual(row_map["temperature"]["status"], "SESUAI")
        self.assertEqual(row_map["turbidity"]["status"], "SESUAI")
        self.assertEqual(row_map["tds"]["status"], "MELESET")

    def test_write_report(self):
        mock_reference = {
            "source": "Ramadhawati et al. (2021)",
            "stations": {
                "St2_Bendung_Pasar_Baru_Tangerang": {
                    "temperature_c": [26.78, 29.43],
                    "turbidity_ntu": [4.63, 34.125],
                    "tds_mgl": [0.0, 100.0],
                }
            },
        }
        comparison_rows = [
            {"parameter": "temperature", "synthetic_median": 27.5, "synthetic_mad": 0.5, "reference_range_st2": [26.78, 29.43], "status": "SESUAI"},
            {"parameter": "turbidity", "synthetic_median": 8.0, "synthetic_mad": 1.2, "reference_range_st2": [4.63, 34.125], "status": "SESUAI"},
            {"parameter": "tds", "synthetic_median": 180.0, "synthetic_mad": 10.0, "reference_range_st2": [0.0, 100.0], "status": "MELESET"},
            {"parameter": "extra_param", "synthetic_median": 5.0, "synthetic_mad": 0.1, "reference_range_st2": None, "status": "N/A"},
        ]
        out_report = self.temp_path / "report.json"
        write_report(comparison_rows, output_path=out_report, reference_data=mock_reference)

        self.assertTrue(out_report.exists())
        saved = json.loads(out_report.read_text(encoding="utf-8"))
        self.assertIn("comparison_table", saved)
        self.assertEqual(len(saved["comparison_table"]), 4)
        self.assertEqual(saved["comparison_table"][3]["status"], "N/A")


if __name__ == "__main__":
    unittest.main()
