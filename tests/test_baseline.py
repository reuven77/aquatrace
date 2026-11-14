"""
AQUATRACE — tests/test_baseline.py
Phase 3: Unit Tests Statistical Baseline

Cara menjalankan:
    .venv\\Scripts\\python.exe -m unittest tests\\test_baseline.py -v
"""

import unittest
import os
import sys
import json
import tempfile
import pandas as pd

_THIS = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_THIS)
sys.path.insert(0, os.path.join(_ROOT, "src"))

from baseline import (
    filter_valid_rows,
    compute_median_mad,
    run_baseline,
    EXCLUDE_FLAGS,
)


# ============================================================
# HELPER
# ============================================================

def _row(tds=180.0, turb=8.0, temp=27.5, flags="VALID", label="SYNTHETIC_NORMAL", ts="2026-11-01 06:00:00"):
    return {
        "timestamp": ts,
        "station_id": "S1",
        "tds": tds,
        "turbidity": turb,
        "temperature": temp,
        "data_label": label,
        "quality_flags": flags,
    }


def _run(rows, tmpdir):
    """Helper: tulis CSV, jalankan run_baseline, kembalikan result dict."""
    csv_path  = os.path.join(tmpdir, "processed.csv")
    json_path = os.path.join(tmpdir, "baseline.json")
    pd.DataFrame(rows).to_csv(csv_path, index=False)
    result = run_baseline(csv_path, json_path)
    with open(json_path, encoding="utf-8") as f:
        saved = json.load(f)
    return result, saved, json_path


# ============================================================
# TEST 1 — Filter exclusion
# ============================================================

class TestFilterValidRows(unittest.TestCase):

    def test_valid_row_retained(self):
        df = pd.DataFrame([_row(flags="VALID")])
        v, _, _ = filter_valid_rows(df)
        self.assertEqual(len(v), 1)

    def test_missing_excluded(self):
        df = pd.DataFrame([_row(flags="MISSING")])
        v, _, _ = filter_valid_rows(df)
        self.assertEqual(len(v), 0)

    def test_invalid_format_excluded(self):
        df = pd.DataFrame([_row(flags="INVALID_FORMAT")])
        v, _, _ = filter_valid_rows(df)
        self.assertEqual(len(v), 0)

    def test_physically_invalid_excluded(self):
        df = pd.DataFrame([_row(tds=-5.0, flags="PHYSICALLY_INVALID")])
        v, _, _ = filter_valid_rows(df)
        self.assertEqual(len(v), 0)

    def test_duplicate_excluded(self):
        df = pd.DataFrame([_row(flags="DUPLICATE")])
        v, _, _ = filter_valid_rows(df)
        self.assertEqual(len(v), 0)

    def test_sensor_range_retained(self):
        """SENSOR_RANGE_EXCEEDED harus TETAP dipakai."""
        df = pd.DataFrame([_row(tds=2500.0, flags="SENSOR_RANGE_EXCEEDED")])
        v, _, n_sr = filter_valid_rows(df)
        self.assertEqual(len(v), 1)
        self.assertEqual(n_sr, 1)

    def test_data_label_not_used_in_filter(self):
        """Filter hanya berdasarkan quality_flags, bukan data_label."""
        df = pd.DataFrame([
            _row(flags="VALID", label="SYNTHETIC_NORMAL"),
            _row(flags="VALID", label="SYNTHETIC_ANOMALY"),
        ])
        v, _, _ = filter_valid_rows(df)
        self.assertEqual(len(v), 2)


# ============================================================
# TEST 2 — Median + MAD
# ============================================================

class TestComputeMedianMAD(unittest.TestCase):

    def test_median_not_affected_by_extreme_outlier(self):
        """Median [1,2,3,4,1000] harus 3, bukan ditarik ke 1000."""
        s = pd.Series([1.0, 2.0, 3.0, 4.0, 1000.0])
        med, _, _, _ = compute_median_mad(s)
        self.assertAlmostEqual(med, 3.0, places=5)

    def test_mad_non_negative(self):
        """MAD tidak boleh negatif untuk input apapun."""
        for vals in [[1, 2, 3], [5, 5, 5], [0.1, 100, 500]]:
            s = pd.Series(vals, dtype=float)
            _, mad, _, _ = compute_median_mad(s)
            self.assertGreaterEqual(mad, 0.0)

    def test_mad_zero_triggers_fallback(self):
        """Semua nilai identik → MAD=0 → fallback aktif, hasil > 0."""
        s = pd.Series([5.0, 5.0, 5.0])
        _, mad, fallback, desc = compute_median_mad(s)
        self.assertTrue(fallback)
        self.assertGreater(mad, 0.0)
        self.assertIsNotNone(desc)

    def test_mad_fallback_non_negative(self):
        """Hasil fallback juga tidak boleh negatif."""
        s = pd.Series([42.0] * 10)
        _, mad, fallback, _ = compute_median_mad(s)
        self.assertTrue(fallback)
        self.assertGreaterEqual(mad, 0.0)

    def test_empty_series_returns_none(self):
        s = pd.Series([], dtype=float)
        med, mad, _, _ = compute_median_mad(s)
        self.assertIsNone(med)
        self.assertIsNone(mad)


# ============================================================
# TEST 3 — baseline.json output
# ============================================================

class TestBaselineJsonOutput(unittest.TestCase):

    def _normal_rows(self, n=30):
        return [_row(tds=180.0 + i * 0.1, turb=8.0, temp=27.5,
                     ts=f"2026-11-01 {i:02d}:00:00") for i in range(n)]

    def test_baseline_json_is_created(self):
        """File baseline.json harus terbentuk setelah run_baseline."""
        with tempfile.TemporaryDirectory() as d:
            _, _, json_path = _run(self._normal_rows(), d)
            self.assertTrue(os.path.exists(json_path))

    def test_json_contains_all_parameters(self):
        """JSON harus memiliki entri untuk tds, turbidity, temperature."""
        with tempfile.TemporaryDirectory() as d:
            _, saved, _ = _run(self._normal_rows(), d)
            for col in ["tds", "turbidity", "temperature"]:
                self.assertIn(col, saved["parameters"])

    def test_median_stable_despite_anomaly(self):
        """
        Dengan 29 baris TDS ~180 dan 1 baris TDS=687 (anomali sintetis),
        median harus jauh di bawah 300 (tidak ditarik oleh outlier).
        """
        rows = self._normal_rows(29)
        rows.append(_row(tds=687.0, flags="VALID", label="SYNTHETIC_ANOMALY"))
        with tempfile.TemporaryDirectory() as d:
            _, saved, _ = _run(rows, d)
            med = saved["parameters"]["tds"]["median"]
            self.assertLess(med, 300.0,
                            msg="Median harus stabil terhadap satu nilai anomali")

    def test_data_label_not_used(self):
        """JSON harus menyatakan data_label_used = false."""
        with tempfile.TemporaryDirectory() as d:
            _, saved, _ = _run(self._normal_rows(), d)
            self.assertFalse(saved["exclusion_policy"]["data_label_used"])

    def test_all_mad_non_negative(self):
        """Semua nilai MAD di JSON harus >= 0."""
        with tempfile.TemporaryDirectory() as d:
            _, saved, _ = _run(self._normal_rows(), d)
            for col, stats in saved["parameters"].items():
                self.assertGreaterEqual(stats["mad"], 0.0,
                                        msg=f"MAD untuk {col} negatif")

    def test_excluded_rows_not_counted_in_n_rows_used(self):
        """Baris MISSING tidak boleh masuk ke n_rows_used."""
        rows = self._normal_rows(10)
        rows.append(_row(flags="MISSING"))   # 1 baris dikecualikan
        with tempfile.TemporaryDirectory() as d:
            _, saved, _ = _run(rows, d)
            self.assertEqual(saved["row_statistics"]["n_rows_used"], 10)
            self.assertEqual(saved["row_statistics"]["n_rows_excluded"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
