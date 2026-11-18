"""
AQUATRACE - tests/test_ingest_sheet.py
Unit tests untuk modul ingestion Google Sheets (src/ingest_sheet.py).
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ingest_sheet import (  # noqa: E402
    CSV_HEADER,
    aggregate_sheet_records,
    parse_sheet_line,
    run_ingest_sheet,
)


class TestIngestSheet(unittest.TestCase):
    def test_parse_sheet_line_with_no_col(self):
        """Format 1: Ada kolom 'no' di indeks 0."""
        line = "1,2026-11-14 10:00:00,5000,-6.17,106.64,76.4,30,3,25.7,100,0.5,3.2,2531,-60,9.5"
        res = parse_sheet_line(line)
        self.assertIsNotNone(res)
        self.assertEqual(res["station_id"], "S1")
        self.assertEqual(res["datetime"], datetime(2026, 11, 14, 10, 0, 0))
        self.assertAlmostEqual(res["temperature"], 25.7)
        self.assertAlmostEqual(res["tds"], 100.0)
        self.assertAlmostEqual(res["turbidity"], 2531.0)
        self.assertAlmostEqual(res["lat"], -6.17)
        self.assertAlmostEqual(res["lon"], 106.64)

    def test_parse_sheet_line_without_no_col(self):
        """Format 2: Kolom 'no' tidak ada, timestamp langsung di indeks 0."""
        line = "2026-11-16 19:42:17,112227,-6.170774,106.646072,14,3,25,0,0,3.145,2625.3,-118,4.2,,"
        res = parse_sheet_line(line)
        self.assertIsNotNone(res)
        self.assertEqual(res["station_id"], "S1")
        self.assertEqual(res["datetime"], datetime(2026, 11, 16, 19, 42, 17))
        self.assertAlmostEqual(res["temperature"], 25.0)
        self.assertAlmostEqual(res["tds"], 0.0)
        self.assertAlmostEqual(res["turbidity"], 2625.3)
        self.assertAlmostEqual(res["lat"], -6.170774)
        self.assertAlmostEqual(res["lon"], 106.646072)

    def test_parse_sheet_line_corrupt_packet(self):
        """Paket transmisi radio rusak / noise tidak boleh membuat program crash."""
        corrupt_line = ":waQ???9b?Y?m,,??Uk 9U)X?` 4?R???? ?.?, -124, -11.8,,,,,,,,,,"
        self.assertIsNone(parse_sheet_line(corrupt_line))
        self.assertIsNone(parse_sheet_line(""))
        self.assertIsNone(parse_sheet_line("   \n"))
        self.assertIsNone(parse_sheet_line("header,tanpa,angka,sah"))

    def test_aggregate_sheet_records(self):
        """Uji agregasi median per interval 10 menit (600 detik)."""
        recs = [
            {
                "datetime": datetime(2026, 11, 16, 10, 0, 5),
                "station_id": "S1",
                "tds": 100.0,
                "turbidity": 10.0,
                "temperature": 25.0,
                "lat": -6.170,
                "lon": 106.640,
            },
            {
                "datetime": datetime(2026, 11, 16, 10, 5, 0),
                "station_id": "S1",
                "tds": 200.0,
                "turbidity": 20.0,
                "temperature": 26.0,
                "lat": -6.172,
                "lon": 106.642,
            },
            {
                "datetime": datetime(2026, 11, 16, 10, 9, 30),
                "station_id": "S1",
                "tds": 150.0,
                "turbidity": 15.0,
                "temperature": 25.5,
                "lat": -6.171,
                "lon": 106.641,
            },
            # Jendela 10 menit berikutnya
            {
                "datetime": datetime(2026, 11, 16, 10, 11, 0),
                "station_id": "S1",
                "tds": 300.0,
                "turbidity": 30.0,
                "temperature": 27.0,
                "lat": -6.175,
                "lon": 106.645,
            },
        ]
        agg = aggregate_sheet_records(recs, interval_s=600.0)
        self.assertEqual(len(agg), 2)

        # Bucket 1: 10:00:00 (median dari [100, 200, 150] = 150)
        self.assertEqual(agg[0]["timestamp"], "2026-11-16 10:00:00")
        self.assertEqual(agg[0]["tds"], 150.0)
        self.assertEqual(agg[0]["turbidity"], 15.0)
        self.assertEqual(agg[0]["temperature"], 25.5)
        self.assertEqual(agg[0]["station_id"], "S1")

        # Bucket 2: 10:10:00
        self.assertEqual(agg[1]["timestamp"], "2026-11-16 10:10:00")
        self.assertEqual(agg[1]["tds"], 300.0)

    def test_run_ingest_sheet_with_local_sample(self):
        """Uji alur lengkap ingest dari file CSV lokal ke folder sementara."""
        sample_file = ROOT / "data" / "sample" / "test_sheet.csv"
        if not sample_file.exists():
            self.skipTest("File sample test_sheet.csv belum ada.")

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            stats = run_ingest_sheet(
                local_csv_path=sample_file,
                interval_s=600.0,
                out_dir=tmp_path,
                verbose=False,
            )
            self.assertGreater(stats["valid_readings"], 200)
            self.assertGreater(stats["aggregated_rows"], 5)
            self.assertTrue(Path(stats["output_file"]).exists())
            self.assertTrue(Path(stats["latest_file"]).exists())


if __name__ == "__main__":
    unittest.main()
