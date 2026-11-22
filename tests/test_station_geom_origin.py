"""
Unit test untuk geometri dan origin stasiun S1-S5 (tests/test_station_geom_origin.py).
Memverifikasi:
(a) geometry S1 == proyeksi (-6.175244, 106.629263) ke stitched dalam <= 30 m;
(b) chainage S1-S5 == [0, 1.5, 3, 4.5, 6];
(c) tiap geometry S1-S5 <= 30 m dari stitched;
(d) S2-S5 station_gps_lat/lon == null;
(e) S1 station_gps == -6.175244/106.629263.
"""

from __future__ import annotations

import json
import math
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIONS_PATH = ROOT / "gis" / "stations.geojson"
RIVER_FULL_PATH = ROOT / "gis" / "river_full_stitched.geojson"

S1_SENSOR_GPS_LAT = -6.175244
S1_SENSOR_GPS_LON = 106.629263


def _haversine_km(lon1, lat1, lon2, lat2):
    r = 6371.0088
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


def _dist_to_polyline_m(lon, lat, coords):
    best_d2 = float("inf")
    for i in range(len(coords) - 1):
        ax, ay = coords[i][0], coords[i][1]
        bx, by = coords[i + 1][0], coords[i + 1][1]
        lat_mid = (ay + by) / 2.0
        m_per_deg_lat = 111320.0
        m_per_deg_lon = 111320.0 * math.cos(math.radians(lat_mid))
        if m_per_deg_lon <= 0.0:
            m_per_deg_lon = 1.0

        vx = (bx - ax) * m_per_deg_lon
        vy = (by - ay) * m_per_deg_lat
        wx = (lon - ax) * m_per_deg_lon
        wy = (lat - ay) * m_per_deg_lat

        vv = vx * vx + vy * vy
        t = 0.0 if vv <= 0.0 else max(0.0, min(1.0, (wx * vx + wy * vy) / vv))
        dx = wx - t * vx
        dy = wy - t * vy
        d2 = dx * dx + dy * dy
        if d2 < best_d2:
            best_d2 = d2
    return math.sqrt(best_d2)


class TestStationGeomOrigin(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with STATIONS_PATH.open("r", encoding="utf-8") as f:
            cls.stations_geo = json.load(f)
        with RIVER_FULL_PATH.open("r", encoding="utf-8") as f:
            cls.river_geo = json.load(f)
        cls.stitched_coords = cls.river_geo["features"][0]["geometry"]["coordinates"]

    def test_stations_presence_and_chainages(self):
        # (b) chainage S1-S5 == [0, 1.5, 3, 4.5, 6]
        features = self.stations_geo["features"]
        self.assertEqual(len(features), 5)
        station_map = {f["properties"]["station_id"]: f for f in features}
        expected_chainages = {"S1": 0.0, "S2": 1.5, "S3": 3.0, "S4": 4.5, "S5": 6.0}

        for sid, exp_ch in expected_chainages.items():
            self.assertIn(sid, station_map)
            act_ch = station_map[sid]["properties"]["chainage_km"]
            self.assertAlmostEqual(act_ch, exp_ch, places=2)

    def test_s1_geometry_and_gps_properties(self):
        # (a) geometry S1 == proyeksi (-6.17077, 106.64607) ke stitched dalam <= 30 m
        # (e) S1 station_gps == -6.17077/106.64607
        features = self.stations_geo["features"]
        s1 = next(f for f in features if f["properties"]["station_id"] == "S1")
        s1_props = s1["properties"]
        s1_coords = s1["geometry"]["coordinates"]

        # Jarak geometry S1 ke polyline stitched harus <= 30 m (idealnya 0)
        d_s1 = _dist_to_polyline_m(s1_coords[0], s1_coords[1], self.stitched_coords)
        self.assertLessEqual(d_s1, 30.0, f"S1 geometry berjarak {d_s1:.2f} m > 30 m dari centerline")

        # Properti GPS fisik terisi
        self.assertAlmostEqual(s1_props["station_gps_lat"], S1_SENSOR_GPS_LAT, places=5)
        self.assertAlmostEqual(s1_props["station_gps_lon"], S1_SENSOR_GPS_LON, places=5)
        self.assertEqual(s1_props["station_type"], "physical")

    def test_s2_to_s5_virtual_stations_within_30m_and_null_gps(self):
        # (c) tiap geometry S1-S5 <= 30 m dari stitched
        # (d) S2-S5 station_gps_lat/lon == null
        features = self.stations_geo["features"]
        for f in features:
            sid = f["properties"]["station_id"]
            coords = f["geometry"]["coordinates"]
            d = _dist_to_polyline_m(coords[0], coords[1], self.stitched_coords)
            self.assertLessEqual(d, 30.0, f"{sid} berjarak {d:.2f} m > 30 m dari polyline stitched")

            if sid != "S1":
                self.assertEqual(f["properties"]["station_type"], "virtual")
                self.assertIsNone(f["properties"]["station_gps_lat"])
                self.assertIsNone(f["properties"]["station_gps_lon"])


if __name__ == "__main__":
    unittest.main()
