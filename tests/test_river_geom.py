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

import river_geom as rg  # noqa: E402


def _write_line(tmpdir: str, coords) -> Path:
    path = Path(tmpdir) / "river.geojson"
    geo = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {},
         "geometry": {"type": "LineString", "coordinates": coords}}]}
    path.write_text(json.dumps(geo), encoding="utf-8")
    return path


class TestRiverGeomExtrapolation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        # garis lurus ke utara sepanjang ~2.2 km (0.02 derajat lintang), hulu = lintang kecil
        self.path = _write_line(self.tmp, [[106.0, -6.30], [106.0, -6.29], [106.0, -6.28]])

    def test_inside_unchanged(self):
        lon, lat = rg.chainage_to_lonlat(0.0, self.path)
        self.assertAlmostEqual(lat, -6.30, places=6)
        mid = rg.chainage_to_lonlat(1.0, self.path)
        self.assertTrue(-6.30 < mid[1] < -6.28)

    def test_negative_chainage_goes_upstream_not_clamped(self):
        lon, lat = rg.chainage_to_lonlat(-1.0, self.path)
        self.assertLess(lat, -6.30)            # lebih ke hulu (selatan)
        self.assertAlmostEqual(lon, 106.0, places=6)
        # ~1 km = ~0.009 derajat lintang
        self.assertAlmostEqual(-6.30 - lat, 1.0 / 111.19, places=3)

    def test_extrapolation_capped(self):
        far = rg.chainage_to_lonlat(-100.0, self.path)
        capped = rg.chainage_to_lonlat(-rg.MAX_EXTRAPOLATION_KM, self.path)
        self.assertAlmostEqual(far[1], capped[1], places=9)

    def test_downstream_extrapolation(self):
        total = 2.0 * 0.01 * 111.19
        lon, lat = rg.chainage_to_lonlat(total + 1.0, self.path)
        self.assertGreater(lat, -6.28)

    def test_reach_polyline_hulu_has_two_distinct_points(self):
        line = rg.reach_lonlat_polyline(-2.0, 0.0, self.path)
        self.assertGreaterEqual(len(line), 2)
        self.assertNotEqual(line[0], line[-1])

    def test_real_river_hulu_s1_start_differs_from_s1(self):
        start = rg.chainage_to_latlon(-2.0)
        s1 = rg.chainage_to_latlon(0.0)
        if start is None:
            self.skipTest("gis/river.geojson tidak ada")
        self.assertNotEqual(start, s1)

    def test_missing_file_returns_none(self):
        self.assertIsNone(rg.chainage_to_lonlat(1.0, Path(self.tmp) / "tidak_ada.geojson"))


if __name__ == "__main__":
    unittest.main()
