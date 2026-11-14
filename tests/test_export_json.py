from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import export_json as ej  # noqa: E402


def make_all_df() -> pd.DataFrame:
    rows = []
    base_time = pd.Timestamp("2026-01-01 00:00:00")

    for station in ["S1", "S2", "S3", "S4", "S5"]:
        for i in range(3):
            rows.append({
                "timestamp": base_time + pd.Timedelta(minutes=i * 10),
                "station_id": station,
                "station_type": "physical" if station == "S1" else "virtual",
                "tds": 180.0 + i,
                "turbidity": 8.0 + i,
                "temperature": 27.0 + i * 0.1,
                "data_label": "SYNTHETIC_NORMAL",
                "quality_flags": "VALID",
                "max_abs_z": 1.0,
                "dominant_parameter": "tds",
                "overall_status": "NORMAL",
                "anomaly_final_flag": False,
            })

    return pd.DataFrame(rows)


def make_baseline() -> dict:
    return {
        "parameters": {
            "tds": {"median": 180.0, "mad": 10.0},
            "turbidity": {"median": 8.0, "mad": 2.0},
            "temperature": {"median": 27.0, "mad": 1.0},
        }
    }


def make_source_reach() -> dict:
    return {
        "latest_status": {
            "first_detected_station": "",
            "candidate_reach": "tidak ada anomali",
            "confidence_percent": 0,
            "propagation_velocity_m_per_s": None,
            "velocity_r_squared": None,
        }
    }


def make_uncertainty() -> dict:
    return {
        "selected_candidate_reach": "tidak ada anomali",
        "reach_confidence_percent": 0,
        "velocity_statistics": {
            "mean_m_per_s": None,
            "p5_m_per_s": None,
            "p95_m_per_s": None,
        },
    }


def make_forecast_report() -> dict:
    return {
        "generated_at": "2026-01-01T00:00:00+00:00",
        "horizons_minutes": [10, 20],
        "forecasts": [
            {
                "station_id": "S1",
                "horizon_minutes": 10,
                "predicted_tds": 181.0,
                "predicted_turbidity": 8.1,
                "predicted_temperature": 27.1,
                "impact_level": "rendah",
            }
        ],
        "latest_by_station": {
            "S1": {
                "station_id": "S1",
                "horizon_minutes": 20,
                "predicted_tds": 182.0,
                "predicted_turbidity": 8.2,
                "predicted_temperature": 27.2,
                "impact_level": "rendah",
            }
        },
        "impact_thresholds": {},
        "temperature_delta_thresholds": {},
        "notes": [],
    }


def make_events_report() -> dict:
    return {
        "generated_at": "2026-01-01T00:00:00+00:00",
        "event_count": 0,
        "events": [],
        "notes": [],
    }


class TestExportJsonStructure(unittest.TestCase):
    def test_build_latest_has_required_keys(self):
        latest = ej._build_latest(
            all_df=make_all_df(),
            baseline=make_baseline(),
            source_reach=make_source_reach(),
            uncertainty=make_uncertainty(),
            forecast_report=make_forecast_report(),
            station_coords={},
        )

        required_keys = {
            "generated_at",
            "system_status",
            "active_anomaly",
            "first_detected_station",
            "candidate_reach",
            "confidence_percent",
            "station_status",
            "baseline",
            "uncertainty",
        }

        self.assertTrue(required_keys.issubset(set(latest.keys())))

    def test_station_status_contains_all_stations(self):
        latest = ej._build_latest(
            all_df=make_all_df(),
            baseline=make_baseline(),
            source_reach=make_source_reach(),
            uncertainty=make_uncertainty(),
            forecast_report=make_forecast_report(),
            station_coords={},
        )

        stations = [s["station_id"] for s in latest["station_status"]]
        self.assertEqual(stations, ["S1", "S2", "S3", "S4", "S5"])

    def test_data_label_not_in_station_status(self):
        latest = ej._build_latest(
            all_df=make_all_df(),
            baseline=make_baseline(),
            source_reach=make_source_reach(),
            uncertainty=make_uncertainty(),
            forecast_report=make_forecast_report(),
            station_coords={},
        )

        for station in latest["station_status"]:
            self.assertNotIn("data_label", station)


class TestExportJsonSanitize(unittest.TestCase):
    def test_sanitize_removes_nan(self):
        data = {
            "value": float("nan"),
            "nested": {"value": float("inf")},
            "list": [float("nan"), 1.0],
        }

        sanitized = ej._sanitize(data)
        text = json.dumps(sanitized)

        self.assertIsNone(sanitized["value"])
        self.assertIsNone(sanitized["nested"]["value"])
        self.assertIsNone(sanitized["list"][0])
        self.assertNotIn("NaN", text)
        self.assertNotIn("Infinity", text)

    def test_timestamp_serialized_as_iso(self):
        data = {"timestamp": pd.Timestamp("2026-01-01 00:00:00")}
        sanitized = ej._sanitize(data)

        self.assertEqual(sanitized["timestamp"], "2026-01-01T00:00:00")


class TestExportJsonMeta(unittest.TestCase):
    def test_meta_contains_disclaimer(self):
        meta = ej._build_meta(files_used=["a.json"], missing_files=["b.json"])

        self.assertEqual(meta["data_source"], "synthetic")
        self.assertIn("sintetis", meta["disclaimer"].lower())
        self.assertEqual(meta["phase_completed"], 10)


class TestExportJsonGeoJsonFallback(unittest.TestCase):
    def test_missing_geojson_gives_null_coords(self):
        coords = ej._station_coords_from_geojson(None)
        self.assertEqual(coords, {})

        latest = ej._build_latest(
            all_df=make_all_df(),
            baseline=make_baseline(),
            source_reach=make_source_reach(),
            uncertainty=make_uncertainty(),
            forecast_report=make_forecast_report(),
            station_coords=coords,
        )

        for station in latest["station_status"]:
            self.assertIsNone(station["lat"])
            self.assertIsNone(station["lon"])

    def test_geojson_point_parsed(self):
        geojson = {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "Point",
                        "coordinates": [107.6, -6.9],
                    },
                    "properties": {
                        "station_id": "S1",
                        "chainage_km": 0.0,
                    },
                }
            ],
        }

        coords = ej._station_coords_from_geojson(geojson)

        self.assertIn("S1", coords)
        self.assertAlmostEqual(coords["S1"]["lon"], 107.6)
        self.assertAlmostEqual(coords["S1"]["lat"], -6.9)


class TestExportJsonSave(unittest.TestCase):
    def test_save_json_creates_valid_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "test.json"
            ej._save_json(path, {"value": float("nan")})

            text = path.read_text(encoding="utf-8")
            loaded = json.loads(text)

            self.assertIsNone(loaded["value"])
            self.assertNotIn("NaN", text)


if __name__ == "__main__":
    unittest.main()