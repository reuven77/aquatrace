from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import river_geom as rg  # noqa: E402

STITCHED_PATH = ROOT / "gis" / "river_full_stitched.geojson"
STATIONS_PATH = ROOT / "gis" / "stations.geojson"


def _point_to_polyline_dist_m(lon: float, lat: float, poly: list[list[float]]) -> float:
    """Jarak terpendek titik (lon, lat) ke polyline koordinat [lon, lat] dalam meter."""
    m_per_lat = 111320.0
    m_per_lon = 111320.0 * math.cos(math.radians(-6.25))
    min_d = float("inf")
    for i in range(len(poly) - 1):
        ax, ay = poly[i][0], poly[i][1]
        bx, by = poly[i + 1][0], poly[i + 1][1]
        vx = (bx - ax) * m_per_lon
        vy = (by - ay) * m_per_lat
        wx = (lon - ax) * m_per_lon
        wy = (lat - ay) * m_per_lat
        vv = vx * vx + vy * vy
        t = 0.0 if vv <= 0 else max(0.0, min(1.0, (wx * vx + wy * vy) / vv))
        dx = wx - t * vx
        dy = wy - t * vy
        d = math.hypot(dx, dy)
        if d < min_d:
            min_d = d
    return min_d


class TestRiverGeomStitched(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not STITCHED_PATH.exists():
            raise unittest.SkipTest("gis/river_full_stitched.geojson tidak ditemukan")
        with STITCHED_PATH.open("r", encoding="utf-8") as f:
            geo = json.load(f)
        cls.stitched_coords = geo["features"][0]["geometry"]["coordinates"]

        with STATIONS_PATH.open("r", encoding="utf-8") as f:
            st_geo = json.load(f)
        cls.stations = {}
        for feat in st_geo["features"]:
            sid = feat["properties"]["station_id"]
            co = feat["geometry"]["coordinates"]
            cls.stations[sid] = {
                "lon": co[0],
                "lat": co[1],
                "chainage": feat["properties"]["chainage_km"],
            }

    def setUp(self):
        rg.clear_cache()

    def test_chainage_minus_1_and_minus_2_within_30m(self):
        """(a) Chainage -1 dan -2 berada <= 30 m dari polyline stitched."""
        ref_minus_1 = (-6.25526, 106.64609)
        ref_minus_2 = (-6.26314, 106.64842)

        lat_1, lon_1 = rg.chainage_to_latlon(-1.0)
        lat_2, lon_2 = rg.chainage_to_latlon(-2.0)

        # Cek jarak ke polyline stitched
        d1 = _point_to_polyline_dist_m(lon_1, lat_1, self.stitched_coords)
        d2 = _point_to_polyline_dist_m(lon_2, lat_2, self.stitched_coords)
        self.assertLessEqual(d1, 30.0, f"Chainage -1 km berjarak {d1:.2f} m dari sungai (> 30 m)")
        self.assertLessEqual(d2, 30.0, f"Chainage -2 km berjarak {d2:.2f} m dari sungai (> 30 m)")

        # Cek kedekatan dengan nilai acuan terverifikasi (toleransi 30 m)
        dist_ref_1 = rg._haversine_km(lon_1, lat_1, ref_minus_1[1], ref_minus_1[0]) * 1000.0
        dist_ref_2 = rg._haversine_km(lon_2, lat_2, ref_minus_2[1], ref_minus_2[0]) * 1000.0
        self.assertLessEqual(dist_ref_1, 30.0, f"-1 km selisih {dist_ref_1:.2f} m dari acuan")
        self.assertLessEqual(dist_ref_2, 30.0, f"-2 km selisih {dist_ref_2:.2f} m dari acuan")

    def test_stations_s1_to_s5_coordinates_unchanged(self):
        """(b) Koordinat S1-S5 tidak berubah (identik dengan stations.geojson)."""
        for sid, info in self.stations.items():
            lat, lon = rg.chainage_to_latlon(info["chainage"])
            self.assertAlmostEqual(lat, info["lat"], places=5, msg=f"{sid} lat mismatch")
            self.assertAlmostEqual(lon, info["lon"], places=5, msg=f"{sid} lon mismatch")

    def test_reach_polyline_hulu_s1_points_on_river(self):
        """(c) reach_polyline 'hulu S1' punya > 2 titik dan semuanya <= 30 m dari sungai."""
        reach = rg.reach_latlon_polyline(-2.0, 0.0)
        self.assertIsNotNone(reach)
        self.assertGreater(len(reach), 2, "reach_polyline harus memiliki > 2 titik")

        for i, pt in enumerate(reach):
            lat, lon = pt[0], pt[1]
            d = _point_to_polyline_dist_m(lon, lat, self.stitched_coords)
            self.assertLessEqual(
                d, 30.0, f"Titik index {i} ({lat}, {lon}) berjarak {d:.2f} m dari sungai (> 30 m)"
            )

    def test_fallback_without_stitched_file(self):
        """(d) Fallback tetap bekerja bila file stitched tidak ada / path kustom."""
        # Tes dengan river_path kustom (garis lurus buatan)
        dummy_path = ROOT / "gis" / "river.geojson"
        # Panggil dengan river_path eksplisit memicu fallback
        lon, lat = rg.chainage_to_lonlat(0.0, river_path=dummy_path)
        self.assertIsNotNone(lon)
        self.assertIsNotNone(lat)

        # chainage negatif pada mode fallback mengekstrapolasi garis lurus
        lon_neg, lat_neg = rg.chainage_to_lonlat(-1.0, river_path=dummy_path)
        self.assertIsNotNone(lon_neg)
        self.assertIsNotNone(lat_neg)


if __name__ == "__main__":
    unittest.main()
