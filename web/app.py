from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd
from flask import Flask, abort, jsonify, render_template, request, send_file

ROOT = Path(__file__).resolve().parents[1]

DASHBOARD_DIR = ROOT / "output" / "dashboard"
PROCESSED_DIR = ROOT / "data" / "processed"
GIS_DIR = ROOT / "gis"

LATEST_JSON = DASHBOARD_DIR / "latest.json"
FORECAST_JSON = DASHBOARD_DIR / "forecast.json"
EVENTS_JSON = DASHBOARD_DIR / "events.json"
META_JSON = DASHBOARD_DIR / "meta.json"

ALL_STATIONS_CSV = PROCESSED_DIR / "all_stations_processed.csv"
FORECAST_CSV = PROCESSED_DIR / "forecast.csv"
EVENTS_CSV = PROCESSED_DIR / "events.csv"
SOURCE_REACH_CSV = PROCESSED_DIR / "source_reach.csv"
SOURCE_POINT_JSON = PROCESSED_DIR / "source_point.json"
DOWNSTREAM_JSON = PROCESSED_DIR / "downstream_impact.json"

STATIONS_GEOJSON = GIS_DIR / "stations.geojson"
RIVER_GEOJSON = GIS_DIR / "river.geojson"
RIVER_UPSTREAM_GEOJSON = GIS_DIR / "river_upstream_s1.geojson"

DUMMY_STATIONS_GEOJSON = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [107.600, -6.900],
            },
            "properties": {
                "station_id": "S1",
                "chainage_km": 0.0,
            },
        },
        {
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [107.605, -6.903],
            },
            "properties": {
                "station_id": "S2",
                "chainage_km": 1.0,
            },
        },
        {
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [107.610, -6.906],
            },
            "properties": {
                "station_id": "S3",
                "chainage_km": 2.5,
            },
        },
        {
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [107.615, -6.909],
            },
            "properties": {
                "station_id": "S4",
                "chainage_km": 4.0,
            },
        },
        {
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": [107.620, -6.912],
            },
            "properties": {
                "station_id": "S5",
                "chainage_km": 6.0,
            },
        },
    ],
}

DUMMY_RIVER_GEOJSON = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "geometry": {
                "type": "LineString",
                "coordinates": [
                    [107.600, -6.900],
                    [107.605, -6.903],
                    [107.610, -6.906],
                    [107.615, -6.909],
                    [107.620, -6.912],
                ],
            },
            "properties": {
                "name": "Sungai Dummy AQUATRACE",
            },
        }
    ],
}

app = Flask(__name__)


def _read_json(path: Path, default):
    if not path.exists():
        return default

    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _sanitize(obj):
    if isinstance(obj, dict):
        return {str(k): _sanitize(v) for k, v in obj.items()}

    if isinstance(obj, list):
        return [_sanitize(i) for i in obj]

    if isinstance(obj, tuple):
        return [_sanitize(i) for i in obj]

    if isinstance(obj, pd.Timestamp):
        return obj.isoformat()

    if obj is None:
        return None

    if isinstance(obj, float):
        return None if not math.isfinite(obj) else obj

    try:
        if pd.isna(obj):
            return None
    except (TypeError, ValueError):
        pass

    return obj


def _csv_to_records(path: Path, limit: int | None = None) -> list[dict]:
    if not path.exists():
        return []

    df = pd.read_csv(path)

    if "timestamp" in df.columns:
        df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")

    if limit is not None:
        df = df.tail(limit)

    records = df.to_dict(orient="records")
    return _sanitize(records)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/latest")
def api_latest():
    data = _read_json(LATEST_JSON, {})

    if not data:
        data = {
            "generated_at": None,
            "system_status": "no_data",
            "active_anomaly": False,
            "first_detected_station": "",
            "candidate_reach": "tidak ada anomali",
            "confidence_percent": 0,
            "propagation_velocity_m_per_s": None,
            "velocity_r_squared": None,
            "station_status": [],
            "baseline": {},
            "uncertainty": {},
            "notes": ["latest.json belum tersedia."],
        }

    return jsonify(_sanitize(data))


@app.route("/api/forecast")
def api_forecast():
    data = _read_json(FORECAST_JSON, {})

    if not data:
        data = {
            "generated_at": None,
            "horizons_minutes": [10, 20],
            "forecasts": [],
            "latest_by_station": {},
            "notes": ["forecast.json belum tersedia."],
        }

    return jsonify(_sanitize(data))


@app.route("/api/events")
def api_events():
    data = _read_json(EVENTS_JSON, {})

    if not data:
        data = {
            "generated_at": None,
            "event_count": 0,
            "events": [],
            "notes": ["events.json belum tersedia."],
        }

    return jsonify(_sanitize(data))


@app.route("/api/meta")
def api_meta():
    data = _read_json(META_JSON, {})

    if not data:
        data = {
            "project": "AQUATRACE",
            "version": "dummy",
            "data_source": "synthetic",
            "disclaimer": "Data sintetis, bukan pengukuran sensor nyata.",
            "notes": ["meta.json belum tersedia."],
        }

    return jsonify(_sanitize(data))


@app.route("/api/timeseries")
def api_timeseries():
    station = str(request.args.get("station", "S1")).upper()
    parameter = str(request.args.get("parameter", "turbidity")).lower()
    limit = int(request.args.get("limit", 120))

    allowed_parameters = {"tds", "turbidity", "temperature"}

    if parameter not in allowed_parameters:
        parameter = "turbidity"

    if limit <= 0:
        limit = 120

    if limit > 1000:
        limit = 1000

    if not ALL_STATIONS_CSV.exists():
        return jsonify({
            "station": station,
            "parameter": parameter,
            "labels": [],
            "values": [],
            "note": "all_stations_processed.csv belum tersedia.",
        })

    df = pd.read_csv(ALL_STATIONS_CSV, parse_dates=["timestamp"])

    if "station_id" not in df.columns:
        return jsonify({
            "station": station,
            "parameter": parameter,
            "labels": [],
            "values": [],
            "note": "Kolom station_id tidak ada.",
        })

    df["station_id"] = df["station_id"].astype(str).str.upper()
    station_df = df[df["station_id"] == station].copy()

    if station_df.empty:
        return jsonify({
            "station": station,
            "parameter": parameter,
            "labels": [],
            "values": [],
            "note": f"Stasiun {station} tidak ditemukan.",
        })

    station_df = station_df.sort_values("timestamp").tail(limit)

    labels = [
        ts.strftime("%Y-%m-%d %H:%M") if pd.notna(ts) else ""
        for ts in station_df["timestamp"]
    ]

    values = [
        None if pd.isna(v) else float(v)
        for v in station_df[parameter]
    ]

    return jsonify({
        "station": station,
        "parameter": parameter,
        "labels": labels,
        "values": values,
    })


@app.route("/api/source-reach")
def api_source_reach():
    records = _csv_to_records(SOURCE_REACH_CSV, limit=50)

    return jsonify({
        "generated_at": None,
        "records": records,
        "note": "Sumber: data/processed/source_reach.csv",
    })

@app.route("/api/downstream")
def api_downstream():
    data = _read_json(DOWNSTREAM_JSON, {})

    if not data:
        data = {
            "generated_at": None,
            "predictions": [],
            "notes": ["downstream_impact.json belum tersedia. Jalankan: python src\\downstream_impact.py"],
        }

    return jsonify(_sanitize(data))


@app.route("/api/source-point")
def api_source_point():
    data = _read_json(SOURCE_POINT_JSON, {})

    if not data:
        data = {
            "generated_at": None,
            "method": "simple_midpoint_reach",
            "events": [],
            "notes": ["source_point.json belum tersedia."],
        }

    return jsonify(_sanitize(data))

@app.route("/gis/stations.geojson")
def gis_stations():
    if STATIONS_GEOJSON.exists():
        return send_file(STATIONS_GEOJSON, mimetype="application/geo+json")

    return jsonify(DUMMY_STATIONS_GEOJSON)


@app.route("/gis/river.geojson")
def gis_river():
    if RIVER_GEOJSON.exists():
        return send_file(RIVER_GEOJSON, mimetype="application/geo+json")

    return jsonify(DUMMY_RIVER_GEOJSON)


@app.route("/gis/river_upstream_s1.geojson")
def gis_river_upstream():
    if RIVER_UPSTREAM_GEOJSON.exists():
        return send_file(RIVER_UPSTREAM_GEOJSON, mimetype="application/geo+json")

    return jsonify({"type": "FeatureCollection", "features": []})


@app.route("/api/sync_sheet", methods=["GET", "POST"])
def api_sync_sheet():
    import sys
    src_dir = str(ROOT / "src")
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    try:
        import ingest_sheet
        stats = ingest_sheet.run_ingest_sheet(verbose=False)
        rc = ingest_sheet.trigger_pipeline(Path(stats["latest_file"]))
        return jsonify({
            "status": "ok" if rc == 0 else "pipeline_error",
            "stats": stats,
            "pipeline_returncode": rc,
        })
    except Exception as exc:
        return jsonify({"status": "error", "message": str(exc)}), 500


@app.route("/health")
def health():
    return jsonify({
        "status": "ok",
        "latest_json_exists": LATEST_JSON.exists(),
        "forecast_json_exists": FORECAST_JSON.exists(),
        "events_json_exists": EVENTS_JSON.exists(),
        "meta_json_exists": META_JSON.exists(),
        "all_stations_csv_exists": ALL_STATIONS_CSV.exists(),
        "stations_geojson_exists": STATIONS_GEOJSON.exists(),
        "river_geojson_exists": RIVER_GEOJSON.exists(),
        "river_upstream_geojson_exists": RIVER_UPSTREAM_GEOJSON.exists(),
    })


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)