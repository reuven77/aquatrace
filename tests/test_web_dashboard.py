from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = ROOT / "web"
if str(WEB_DIR) not in sys.path:
    sys.path.insert(0, str(WEB_DIR))

from app import app  # noqa: E402


class TestWebDashboardEndpoints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.config["TESTING"] = True
        cls.client = app.test_client()

    def test_root_dashboard_html_and_panel_ids(self):
        """Endpoint / mengembalikan status 200 dan memuat id panel kunci."""
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        html = resp.data.decode("utf-8")

        key_elements = [
            'id="map"',
            'id="statusRibbon"',
            'id="layerPanel"',
            'id="operationPanel"',
            'id="tabSummary"',
            'id="tabStations"',
            'id="tabForecast"',
            'id="tabEvents"',
            'id="tabDownstream"',
            'id="chartDock"',
            'id="btnSyncSheet"',
            "/static/css/app.css",
            "/static/js/app.js",
        ]
        for elem in key_elements:
            self.assertIn(elem, html, f"Elemen kunci {elem} tidak ditemukan di HTML dashboard")

    def test_api_endpoints_return_200(self):
        """Semua endpoint API mengembalikan status 200 dan data JSON valid."""
        api_endpoints = [
            "/api/latest",
            "/api/forecast",
            "/api/events",
            "/api/source-reach",
            "/api/source-point",
            "/api/downstream",
            "/api/meta",
            "/api/timeseries?station=S1&parameter=turbidity&limit=60",
        ]
        for ep in api_endpoints:
            with self.subTest(endpoint=ep):
                resp = self.client.get(ep)
                self.assertEqual(resp.status_code, 200)
                data = json.loads(resp.data.decode("utf-8"))
                self.assertIsInstance(data, dict)

    def test_gis_endpoints_return_200(self):
        """Semua endpoint GIS mengembalikan status 200 dan GeoJSON valid."""
        gis_endpoints = [
            "/gis/stations.geojson",
            "/gis/river.geojson",
            "/gis/river_upstream_s1.geojson",
        ]
        for ep in gis_endpoints:
            with self.subTest(endpoint=ep):
                resp = self.client.get(ep)
                self.assertEqual(resp.status_code, 200)
                data = json.loads(resp.data.decode("utf-8"))
                self.assertIn("type", data)
                self.assertIn(data["type"], ["FeatureCollection", "Feature"])

    def test_health_check_endpoint(self):
        """Endpoint /health mengembalikan status 200 dan status: ok."""
        resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 200)
        data = json.loads(resp.data.decode("utf-8"))
        self.assertEqual(data.get("status"), "ok")


if __name__ == "__main__":
    unittest.main()
