from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]

DATA_DIR = ROOT / "data" / "processed"
GIS_DIR = ROOT / "gis"
OUTPUT_DIR = ROOT / "output" / "dashboard"

BASELINE_JSON = DATA_DIR / "baseline.json"
ANOMALY_REPORT_JSON = DATA_DIR / "anomaly_report.json"
EVENTS_JSON = DATA_DIR / "events.json"
ALL_STATIONS_CSV = DATA_DIR / "all_stations_processed.csv"
FORECAST_JSON = DATA_DIR / "forecast.json"
SOURCE_REACH_JSON = DATA_DIR / "source_reach.json"
UNCERTAINTY_JSON = DATA_DIR / "uncertainty.json"

STATIONS_GEOJSON = GIS_DIR / "stations.geojson"
RIVER_GEOJSON = GIS_DIR / "river.geojson"

LATEST_JSON = OUTPUT_DIR / "latest.json"
DASH_FORECAST_JSON = OUTPUT_DIR / "forecast.json"
DASH_EVENTS_JSON = OUTPUT_DIR / "events.json"
META_JSON = OUTPUT_DIR / "meta.json"


from aq_config import STATIONS_ORDER, CHAINAGE_KM as DEFAULT_CHAINAGE_KM  # noqa: E402


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_float(value: Any) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return float("nan")
    if math.isfinite(out):
        return out
    return float("nan")


def _load_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _load_csv(path: Path) -> pd.DataFrame | None:
    if not path.exists():
        return None
    return pd.read_csv(path, parse_dates=["timestamp"])


def _load_geojson(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _station_coords_from_geojson(geojson: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    coords: dict[str, dict[str, Any]] = {}

    if not geojson or "features" not in geojson:
        return coords

    for feature in geojson.get("features", []):
        props = feature.get("properties", {}) or {}
        geom = feature.get("geometry", {}) or {}

        station_id = str(props.get("station_id", "")).upper()

        if not station_id:
            continue

        lat = props.get("lat")
        lon = props.get("lon")
        chainage = props.get("chainage_km")

        if geom.get("type") == "Point" and isinstance(geom.get("coordinates"), list):
            coordinates = geom["coordinates"]
            if len(coordinates) >= 2:
                lon = coordinates[0]
                lat = coordinates[1]

        coords[station_id] = {
            "lat": _safe_float(lat) if lat is not None else None,
            "lon": _safe_float(lon) if lon is not None else None,
            "chainage_km": _safe_float(chainage) if chainage is not None else None,
        }

    return coords


def _latest_rows_per_station(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df

    work = df.copy()
    work["timestamp"] = pd.to_datetime(work["timestamp"], errors="coerce")
    work = work.sort_values(["station_id", "timestamp"], kind="mergesort")

    return work.groupby("station_id", as_index=False).tail(1)


def _build_station_status(
    latest_df: pd.DataFrame,
    station_coords: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    statuses: list[dict[str, Any]] = []

    for station in STATIONS_ORDER:
        row = latest_df[latest_df["station_id"].astype(str) == station]

        if row.empty:
            statuses.append({
                "station_id": station,
                "station_type": "unknown",
                "lat": station_coords.get(station, {}).get("lat"),
                "lon": station_coords.get(station, {}).get("lon"),
                "chainage_km": station_coords.get(station, {}).get("chainage_km"),
                "status": "NO_DATA",
                "tds": None,
                "turbidity": None,
                "temperature": None,
                "max_abs_z": None,
                "dominant_parameter": None,
                "overall_status": "NO_DATA",
                "anomaly_final_flag": False,
            })
            continue

        r = row.iloc[0]

        statuses.append({
            "station_id": station,
            "station_type": str(r.get("station_type", "unknown")),
            "lat": station_coords.get(station, {}).get("lat"),
            "lon": station_coords.get(station, {}).get("lon"),
            "chainage_km": station_coords.get(station, {}).get("chainage_km"),
            "status": str(r.get("overall_status", "NORMAL")).upper(),
            "tds": _safe_float(r.get("tds")),
            "turbidity": _safe_float(r.get("turbidity")),
            "temperature": _safe_float(r.get("temperature")),
            "max_abs_z": _safe_float(r.get("max_abs_z")),
            "dominant_parameter": r.get("dominant_parameter"),
            "overall_status": str(r.get("overall_status", "NORMAL")).upper(),
            "anomaly_final_flag": bool(r.get("anomaly_final_flag", False)),
        })

    return statuses


def _system_status(station_statuses: list[dict[str, Any]]) -> str:
    statuses = [s["status"] for s in station_statuses]

    if "ANOMALI" in statuses:
        return "anomali"
    if "WARNING" in statuses:
        return "warning"
    return "normal"


def _build_latest(
    all_df: pd.DataFrame,
    baseline: dict[str, Any],
    source_reach: dict[str, Any],
    uncertainty: dict[str, Any],
    forecast_report: dict[str, Any],
    station_coords: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    latest_df = _latest_rows_per_station(all_df)
    station_statuses = _build_station_status(latest_df, station_coords)

    latest_source = source_reach.get("latest_status", {}) if source_reach else {}
    latest_forecast = forecast_report.get("latest_by_station", {}) if forecast_report else {}

    active_anomaly = latest_source.get("candidate_reach") not in {None, "", "tidak ada anomali"}

    return {
        "generated_at": _now_iso(),
        "system_status": _system_status(station_statuses),
        "active_anomaly": bool(active_anomaly),
        "first_detected_station": latest_source.get("first_detected_station", ""),
        "candidate_reach": latest_source.get("candidate_reach", "tidak ada anomali"),
        "confidence_percent": latest_source.get("confidence_percent", 0),
        "consistency_score_percent": (uncertainty or {}).get("reach_confidence_percent"),
        "consistency_score_note": (
            "Skor konsistensi = frekuensi ruas kandidat terpilih pada simulasi Monte Carlo "
            "(jitter waktu deteksi dan variasi atenuasi). Ini BUKAN probabilitas terverifikasi. "
            "Gunakan skor ini sebagai satu-satunya indikator keyakinan di UI; "
            "confidence_percent dipertahankan hanya demi kompatibilitas."
        ),
        "data_origin": "SIMULATED stations S2-S5; synthetic input",
        "propagation_velocity_m_per_s": latest_source.get("propagation_velocity_m_per_s"),
        "velocity_r_squared": latest_source.get("velocity_r_squared"),
        "uncertainty": uncertainty or {},
        "station_status": station_statuses,
        "latest_forecast_by_station": latest_forecast,
        "baseline": baseline.get("parameters", {}) if baseline else {},
        "notes": [
            "Dashboard output ini tidak memakai data_label sebagai input model.",
            "Koordinat stasiun dapat null jika GIS belum disiapkan.",
            "Status sistem adalah agregasi status stasiun terkini.",
        ],
    }


def _build_forecast(forecast_report: dict[str, Any]) -> dict[str, Any]:
    if not forecast_report:
        return {
            "generated_at": _now_iso(),
            "horizons_minutes": [],
            "forecasts": [],
            "notes": ["Forecast belum tersedia."],
        }

    return {
        "generated_at": forecast_report.get("generated_at", _now_iso()),
        "horizons_minutes": forecast_report.get("horizons_minutes", []),
        "forecasts": forecast_report.get("forecasts", []),
        "latest_by_station": forecast_report.get("latest_by_station", {}),
        "impact_thresholds": forecast_report.get("impact_thresholds", {}),
        "temperature_delta_thresholds": forecast_report.get("temperature_delta_thresholds", {}),
        "notes": forecast_report.get("notes", []),
    }


def _build_events(events_report: dict[str, Any]) -> dict[str, Any]:
    if not events_report:
        return {
            "generated_at": _now_iso(),
            "event_count": 0,
            "events": [],
            "notes": ["Events belum tersedia."],
        }

    return {
        "generated_at": events_report.get("generated_at", _now_iso()),
        "event_count": events_report.get("event_count", 0),
        "events": events_report.get("events", []),
        "gap_tolerance_samples": events_report.get("gap_tolerance_samples"),
        "severity_thresholds": events_report.get("severity_thresholds", {}),
        "notes": events_report.get("notes", []),
    }


def _build_meta(files_used: list[str], missing_files: list[str]) -> dict[str, Any]:
    return {
        "project": "AQUATRACE",
        "version": "0.10.0",
        "phase_completed": 10,
        "generated_at": _now_iso(),
        "data_source": "synthetic",
        "disclaimer": "Data sintetis, bukan pengukuran sensor nyata.",
        "files_used": files_used,
        "missing_files": missing_files,
        "gis_status": "ready" if STATIONS_GEOJSON.exists() else "waiting_for_gis",
        "notes": [
            "Output dashboard siap dikonsumsi frontend Leaflet dan Chart.js.",
            "data_label tidak disertakan pada dashboard produksi.",
            "Jika GeoJSON belum ada, koordinat stasiun bernilai null.",
        ],
    }


def _sanitize(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {str(k): _sanitize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize(i) for i in obj]
    if isinstance(obj, tuple):
        return [_sanitize(i) for i in obj]
    if isinstance(obj, np.ndarray):
        return [_sanitize(i) for i in obj.tolist()]
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        val = float(obj)
        return None if not math.isfinite(val) else val
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, pd.Timestamp):
        return obj.isoformat()
    if obj is None:
        return None
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    try:
        if pd.isna(obj):
            return None
    except (TypeError, ValueError):
        pass
    return obj


def _save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(_sanitize(data), f, indent=2, ensure_ascii=False)


def run_export() -> dict[str, Any]:
    baseline = _load_json(BASELINE_JSON, {})
    anomaly_report = _load_json(ANOMALY_REPORT_JSON, {})
    events_report = _load_json(EVENTS_JSON, {})
    forecast_report = _load_json(FORECAST_JSON, {})
    source_reach = _load_json(SOURCE_REACH_JSON, {})
    uncertainty = _load_json(UNCERTAINTY_JSON, {})

    all_df = _load_csv(ALL_STATIONS_CSV)

    if all_df is None:
        all_df = pd.DataFrame(columns=[
            "timestamp",
            "station_id",
            "station_type",
            "tds",
            "turbidity",
            "temperature",
            "max_abs_z",
            "dominant_parameter",
            "overall_status",
            "anomaly_final_flag",
        ])

    stations_geojson = _load_geojson(STATIONS_GEOJSON)
    river_geojson = _load_geojson(RIVER_GEOJSON)

    station_coords = _station_coords_from_geojson(stations_geojson)

    for station in STATIONS_ORDER:
        if station not in station_coords:
            station_coords[station] = {
                "lat": None,
                "lon": None,
                "chainage_km": DEFAULT_CHAINAGE_KM.get(station),
            }

    latest = _build_latest(
        all_df=all_df,
        baseline=baseline,
        source_reach=source_reach,
        uncertainty=uncertainty,
        forecast_report=forecast_report,
        station_coords=station_coords,
    )

    forecast = _build_forecast(forecast_report)
    events = _build_events(events_report)

    files_used = []
    missing_files = []

    for path in [
        BASELINE_JSON,
        ANOMALY_REPORT_JSON,
        EVENTS_JSON,
        ALL_STATIONS_CSV,
        FORECAST_JSON,
        SOURCE_REACH_JSON,
        UNCERTAINTY_JSON,
        STATIONS_GEOJSON,
        RIVER_GEOJSON,
    ]:
        if path.exists():
            files_used.append(str(path.relative_to(ROOT)).replace("\\", "/"))
        else:
            missing_files.append(str(path.relative_to(ROOT)).replace("\\", "/"))

    meta = _build_meta(files_used, missing_files)

    _save_json(LATEST_JSON, latest)
    _save_json(DASH_FORECAST_JSON, forecast)
    _save_json(DASH_EVENTS_JSON, events)
    _save_json(META_JSON, meta)

    return {
        "latest": latest,
        "forecast": forecast,
        "events": events,
        "meta": meta,
        "river_geojson": river_geojson,
    }


def main() -> None:
    result = run_export()

    latest = result["latest"]
    meta = result["meta"]

    print("=======================================================")
    print("  AQUATRACE v0.10.0 -- Phase 10: Export Dashboard JSON")
    print("=======================================================")
    print(f"  System status      : {latest['system_status']}")
    print(f"  Active anomaly     : {latest['active_anomaly']}")
    print(f"  Candidate reach    : {latest['candidate_reach']}")
    print(f"  Confidence percent : {latest['confidence_percent']}")
    print(f"  GIS status         : {meta['gis_status']}")
    print(f"  Missing files      : {len(meta['missing_files'])}")
    print(f"  Output latest      : {LATEST_JSON}")
    print(f"  Output forecast    : {DASH_FORECAST_JSON}")
    print(f"  Output events      : {DASH_EVENTS_JSON}")
    print(f"  Output meta        : {META_JSON}")
    print("=======================================================")

    print("  Station status:")
    for station in latest["station_status"]:
        print(
            f"    {station['station_id']}: "
            f"status={station['status']}, "
            f"tds={station['tds']}, "
            f"turbidity={station['turbidity']}, "
            f"temperature={station['temperature']}"
        )


if __name__ == "__main__":
    main()