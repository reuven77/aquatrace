from __future__ import annotations

import json
import math
import os
import sys
from pathlib import Path

import pandas as pd
from flask import Flask, jsonify, render_template, request

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import aq_config  # noqa: E402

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

BASELINE_JSON = PROCESSED_DIR / "baseline.json"
BASELINE_VALIDATION_REPORT_JSON = PROCESSED_DIR / "baseline_validation_report.json"
VIRTUAL_CALIBRATION_JSON = PROCESSED_DIR / "virtual_calibration.json"
REFERENCE_BASELINE_JSON = PROCESSED_DIR / "reference_baseline_cisadane.json"
RAW_DIR = ROOT / "data" / "raw"
WATER_QUALITY_RAW_SHEETS_LATEST = RAW_DIR / "water_quality_raw_sheets_latest.csv"
WATER_QUALITY_RAW_CSV = RAW_DIR / "water_quality_raw.csv"


DUMMY_STATIONS_GEOJSON = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [107.600, -6.900]},
            "properties": {"station_id": "S1", "chainage_km": 0.0},
        },
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [107.605, -6.903]},
            "properties": {"station_id": "S2", "chainage_km": 1.5},
        },
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [107.610, -6.906]},
            "properties": {"station_id": "S3", "chainage_km": 3.0},
        },
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [107.615, -6.909]},
            "properties": {"station_id": "S4", "chainage_km": 4.5},
        },
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [107.620, -6.912]},
            "properties": {"station_id": "S5", "chainage_km": 6.0},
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
            "properties": {"name": "Sungai Dummy AQUATRACE"},
        }
    ],
}

app = Flask(__name__)
app.config["TEMPLATES_AUTO_RELOAD"] = True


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


def _compute_danger_lines(station: str, parameter: str) -> dict:
    """
    Hitung garis acuan Danger Line dalam satuan asli parameter untuk grafik Chart.js:
      Z = 0.6745 * (x - median) / MAD
      -> x(Z) = median + (Z / 0.6745) * MAD
      Normal  : |Z| <= 2
      Waspada : 2 < |Z| < 3
      Awas    : |Z| >= 3
    """
    base = _read_json(BASELINE_JSON, {})
    if not isinstance(base, dict):
        return {}

    by_st = base.get("by_station") if isinstance(base.get("by_station"), dict) else {}
    st_info = by_st.get(station)
    if isinstance(st_info, dict) and st_info.get("status") == "READY":
        p_dict = (st_info.get("parameters") or {}).get(parameter)
    else:
        p_dict = (base.get("parameters") or {}).get(parameter)

    if not isinstance(p_dict, dict):
        return {}

    med = p_dict.get("median")
    mad = p_dict.get("mad")
    if med is None or mad is None:
        return {}

    try:
        med_f = float(med)
        mad_f = float(mad)
    except (TypeError, ValueError):
        return {}

    if not (math.isfinite(med_f) and math.isfinite(mad_f) and mad_f > 0):
        return {}

    step_per_z = mad_f / 0.6745
    waspada_upper = round(med_f + aq_config.WARNING_ABS_Z * step_per_z, 3)
    awas_upper = round(med_f + aq_config.ANOMALY_ABS_Z * step_per_z, 3)
    waspada_lower = round(med_f - aq_config.WARNING_ABS_Z * step_per_z, 3)
    awas_lower = round(med_f - aq_config.ANOMALY_ABS_Z * step_per_z, 3)
    if parameter in ("tds", "ec", "turbidity"):
        waspada_lower = max(0.0, waspada_lower)
        awas_lower = max(0.0, awas_lower)

    return {
        "baseline_median": round(med_f, 3),
        "baseline_mad": round(mad_f, 3),
        "waspada_upper": waspada_upper,
        "awas_upper": awas_upper,
        "waspada_lower": waspada_lower,
        "awas_lower": awas_lower,
    }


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
            "latest_horizons_by_station": {},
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

    allowed_parameters = {"tds", "ec", "turbidity", "temperature"}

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
            "danger_lines": {},
            "note": "all_stations_processed.csv belum tersedia.",
        })

    df = pd.read_csv(ALL_STATIONS_CSV, parse_dates=["timestamp"])

    if "station_id" not in df.columns:
        return jsonify({
            "station": station,
            "parameter": parameter,
            "labels": [],
            "values": [],
            "danger_lines": {},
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
            "danger_lines": {},
            "note": f"Stasiun {station} belum memiliki data (menunggu link Google Sheet).",
        })

    if parameter == "ec" and "ec" not in station_df.columns:
        tds_num = pd.to_numeric(station_df["tds"], errors="coerce")
        temp_num = pd.to_numeric(station_df.get("temperature", 25.0), errors="coerce").fillna(25.0)
        station_df["ec"] = (tds_num / aq_config.TDS_FAKTOR) * (
            1.0 + aq_config.EC_KOEF_SUHU * (temp_num - 25.0)
        )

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
        "danger_lines": _compute_danger_lines(station, parameter),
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
        return app.response_class(
            STATIONS_GEOJSON.read_text(encoding="utf-8"),
            mimetype="application/geo+json",
        )
    return jsonify(DUMMY_STATIONS_GEOJSON)


@app.route("/gis/river.geojson")
def gis_river():
    if RIVER_GEOJSON.exists():
        return app.response_class(
            RIVER_GEOJSON.read_text(encoding="utf-8"),
            mimetype="application/geo+json",
        )
    return jsonify(DUMMY_RIVER_GEOJSON)


@app.route("/gis/river_upstream_s1.geojson")
def gis_river_upstream():
    if RIVER_UPSTREAM_GEOJSON.exists():
        return app.response_class(
            RIVER_UPSTREAM_GEOJSON.read_text(encoding="utf-8"),
            mimetype="application/geo+json",
        )
    return jsonify({"type": "FeatureCollection", "features": []})


@app.route("/api/sync_sheet", methods=["GET", "POST"])
def api_sync_sheet():
    """Sinkronisasi manual (force refresh) dari Google Sheets 5 Stasiun."""
    try:
        from auto_ingest import run_ingest_cycle
        status = run_ingest_cycle(verbose=False)
        is_ok = status.get("last_ingest_status") in ("OK", "COMMISSIONING")
        stats = status.get("stats") or {
            "total_lines": 0,
            "valid_readings": 0,
            "aggregated_rows": 0,
        }
        return jsonify({
            "status": "ok" if is_ok else "error",
            "stats": stats,
            "ingest_status": status,
            "message": status.get("note") or status.get("last_ingest_error") or "Selesai",
        })
    except Exception as exc:  # noqa: BLE001
        return jsonify({"status": "error", "message": str(exc)}), 500


@app.route("/api/ingest_status")
@app.route("/api/status")
def api_ingest_status():
    """Menyajikan status real-time siklus auto-ingest untuk UI dan monitoring."""
    try:
        from auto_ingest import get_status
        return jsonify(get_status())
    except Exception as exc:  # noqa: BLE001
        return jsonify({"status": "error", "message": str(exc)}), 500


@app.route("/api/validation")
def api_validation():
    """Menyajikan status validasi data 3 layer & konfigurasi stasiun untuk UI web (read-only)."""
    try:
        synthetic_status = "ACTIVE" if BASELINE_JSON.exists() else "NOT-READY"
        synthetic_info = {
            "status": synthetic_status,
            "source": "generate_sample.py + baseline.py (30 menit pertama per stasiun)",
        }

        ref_data = _read_json(REFERENCE_BASELINE_JSON, None)
        if ref_data is None:
            paper_info = {
                "status": "NOT-READY",
                "source": "Ramadhawati et al. 2021",
                "missing_fields": [],
            }
        else:
            missing_fields = []
            stations = ref_data.get("stations", {})
            for st_id, st_data in stations.items():
                short_name = st_id.split("_")[0]
                param_checks = [
                    ("suhu_c", st_data.get("suhu_c") or st_data.get("temperature_c")),
                    ("turbidity_ntu", st_data.get("turbidity_ntu")),
                    ("tds_mgl", st_data.get("tds_mgl")),
                ]
                for param, val in param_checks:
                    if val is None or val == "null":
                        missing_fields.append(f"{short_name}: {param} (perlu ekstrak)")

            paper_status = "PARTIAL" if missing_fields else "COMPLETE"
            paper_info = {
                "status": paper_status,
                "source": "Ramadhawati et al. 2021",
                "missing_fields": missing_fields,
            }

        sensor_status = "NOT-STARTED"
        sensor_note = "Data sensor fisik belum terdeteksi."
        raw_target = None
        if WATER_QUALITY_RAW_SHEETS_LATEST.exists():
            raw_target = WATER_QUALITY_RAW_SHEETS_LATEST
        elif WATER_QUALITY_RAW_CSV.exists():
            raw_target = WATER_QUALITY_RAW_CSV

        if raw_target is not None:
            try:
                df_raw = pd.read_csv(raw_target, nrows=100)
                is_commissioning = False
                n_rows = len(df_raw)
                if n_rows > 0:
                    if "temperature" in df_raw.columns and (df_raw["temperature"] == 0).sum() / n_rows > 0.5:
                        is_commissioning = True
                    if "turbidity" in df_raw.columns and (df_raw["turbidity"] < 0).sum() / n_rows > 0.5:
                        is_commissioning = True
                    if "tds" in df_raw.columns and (df_raw["tds"] == 0).sum() / n_rows > 0.5:
                        is_commissioning = True

                if is_commissioning:
                    sensor_status = "COMMISSIONING"
                    sensor_note = "Sensor belum di air (suhu=0, turbidity negatif, TDS=0). Kalibrasi dan celupkan sensor terlebih dahulu."
                else:
                    active_sts = (
                        sorted(df_raw["station_id"].astype(str).unique().tolist())
                        if "station_id" in df_raw.columns
                        else ["S1"]
                    )
                    sensor_status = "ACTIVE"
                    sensor_note = f"Stasiun fisik aktif mengirim data valid: {', '.join(active_sts)}."
            except Exception:  # noqa: BLE001
                sensor_status = "COMMISSIONING"
                sensor_note = "Sensor belum di air (suhu=0, turbidity negatif, TDS=0). Kalibrasi dan celupkan sensor terlebih dahulu."

        sensor_info = {
            "status": sensor_status,
            "note": sensor_note,
        }

        calib_data = _read_json(VIRTUAL_CALIBRATION_JSON, None)
        if calib_data is None:
            virtual_calib_info = {
                "status": "FALLBACK",
                "inference_tags": [],
                "flow_velocity_assumption": {},
                "default_scenario": "dry_season",
            }
        else:
            flow_vel = calib_data.get("flow_velocity_m_per_s", {})
            inf_tags = []
            if "inference_tag" in flow_vel:
                inf_tags.append(f"INFERENCE Kecepatan: {flow_vel['inference_tag']}")
            derived_att = calib_data.get("derived_attenuation", {})
            if "inference_tag" in derived_att:
                inf_tags.append(f"INFERENCE Atenuasi: {derived_att['inference_tag']}")
            disp_win = calib_data.get("dispersion_window", {})
            if "inference_tag" in disp_win:
                inf_tags.append(f"INFERENCE Dispersi: {disp_win['inference_tag']}")
            if not inf_tags:
                inf_tags = [
                    "INFERENCE: Kecepatan aliran dry=0.5 m/s, wet=1.5 m/s dari elevasi vertex GIS + fisika umum",
                    "INFERENCE: Atenuasi k=0.15/km adalah asumsi fisika umum peluruhan pulsa",
                    "INFERENCE: Jendela dispersi (1-3 sampel) adalah asumsi dispersi adveksi",
                ]

            virtual_calib_info = {
                "status": "CALIBRATED",
                "inference_tags": inf_tags,
                "flow_velocity_assumption": {
                    "dry": flow_vel.get("dry", 0.5),
                    "wet": flow_vel.get("wet", 1.5),
                    "unit": "m/s",
                },
                "default_scenario": calib_data.get("default_scenario", "dry_season"),
            }

        rep_data = _read_json(BASELINE_VALIDATION_REPORT_JSON, None)
        comparison_table = []
        if rep_data and "comparison_table" in rep_data:
            comparison_table = rep_data["comparison_table"]
        elif ref_data and "comparison_baseline" in ref_data:
            comparison_table = ref_data.get("comparison_baseline", {}).get("table", [])

        try:
            from auto_ingest import get_status as get_ingest_status
            ingest_info = get_ingest_status()
        except Exception:  # noqa: BLE001
            ingest_info = {}

        return jsonify({
            "layers": {
                "synthetic": synthetic_info,
                "paper_reference": paper_info,
                "sensor_physical": sensor_info,
            },
            "virtual_calibration": virtual_calib_info,
            "comparison_table": comparison_table,
            "auto_ingest": ingest_info,
            "station_sheets": {
                st: bool(url) for st, url in aq_config.get_station_sheet_urls().items()
            },
        })
    except Exception as exc:  # noqa: BLE001
        return jsonify({
            "layers": {
                "synthetic": {"status": "NOT-READY", "source": "generate_sample.py + baseline.py"},
                "paper_reference": {"status": "NOT-READY", "source": "Ramadhawati et al. 2021", "missing_fields": []},
                "sensor_physical": {"status": "NOT-STARTED", "note": str(exc)},
            },
            "virtual_calibration": {
                "status": "FALLBACK",
                "inference_tags": [],
                "flow_velocity_assumption": {},
                "default_scenario": "dry_season",
            },
            "comparison_table": [],
            "auto_ingest": {},
        })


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
    if os.environ.get("AQUATRACE_AUTO_INGEST", "1") != "0":
        try:
            from auto_ingest import start_background
            interval_sec = int(os.environ.get("AQUATRACE_INGEST_INTERVAL_SEC", "600"))
            start_background(interval_sec=interval_sec)
        except Exception as _e:  # noqa: BLE001
            print(f"[Auto Ingest] Peringatan: gagal memulai thread background: {_e}")

    app.run(host="127.0.0.1", port=5000, debug=False)
