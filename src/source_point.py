from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]

INPUT_ALL_CSV = ROOT / "data" / "processed" / "all_stations_processed.csv"
INPUT_EVENTS_CSV = ROOT / "data" / "processed" / "events.csv"
STATIONS_GEOJSON = ROOT / "gis" / "stations.geojson"

OUTPUT_JSON = ROOT / "data" / "processed" / "source_point.json"
OUTPUT_CSV = ROOT / "data" / "processed" / "source_point.csv"



# Kolom GPS cadangan di CSV processed (opsional).
GPS_LAT_COL = "station_gps_lat"
GPS_LON_COL = "station_gps_lon"
MAX_UPSTREAM_KM = 2.0
from aq_config import (  # noqa: E402
    STATIONS_ORDER, CHAINAGE_KM as DEFAULT_CHAINAGE_KM, EVENT_WINDOW_TOLERANCE_MINUTES,
)

SOURCE_POINT_COLUMNS = [
    "event_id",
    "candidate_reach",
    "first_detected_station",
    "estimated_source_chainage_km",
    "estimated_source_lat",
    "estimated_source_lon",
    "reach_start_chainage_km",
    "reach_end_chainage_km",
    "reach_start_lat",
    "reach_start_lon",
    "reach_end_lat",
    "reach_end_lon",
    "velocity_m_per_s",
    "velocity_r_squared",
    "n_anomalous_stations",
    "confidence_percent",
    "anomalous_stations",
    "notes",
]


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


def _to_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if pd.isna(value):
        return False
    return str(value).strip().lower() in {"true", "1", "ya", "y", "anomali", "anomaly"}


def _load_stations_geojson(path: Path) -> tuple[dict[str, float], dict[str, tuple[float, float]]]:
    chainage: dict[str, float] = {}
    coords: dict[str, tuple[float, float]] = {}

    if not path.exists():
        return chainage, coords

    with path.open("r", encoding="utf-8") as f:
        geo = json.load(f)

    for feature in geo.get("features", []):
        props = feature.get("properties", {}) or {}
        geom = feature.get("geometry", {}) or {}
        sid = str(props.get("station_id", "")).upper()
        if not sid:
            continue

        c = _safe_float(props.get("chainage_km"))
        if math.isfinite(c):
            chainage[sid] = c

        if geom.get("type") == "Point" and isinstance(geom.get("coordinates"), list):
            co = geom["coordinates"]
            if len(co) >= 2:
                lon = _safe_float(co[0])
                lat = _safe_float(co[1])
                if math.isfinite(lat) and math.isfinite(lon):
                    coords[sid] = (lat, lon)

    return chainage, coords

def _build_gps_lookup(all_df: pd.DataFrame) -> dict[str, tuple[float, float]]:
    """
    Membangun peta station_id -> (lat, lon) dari kolom GPS di CSV processed.
    Dipakai sebagai FALLBACK bila stasiun tidak ada di stations.geojson.
    Stasiun virtual & data dummy tidak punya GPS -> tidak masuk lookup.
    Prioritas tetap stations.geojson (sudah di-snap ke alur sungai).
    """
    lookup: dict[str, tuple[float, float]] = {}
    if all_df is None:
        return lookup
    if GPS_LAT_COL not in all_df.columns or GPS_LON_COL not in all_df.columns:
        return lookup

    tmp = all_df.copy()
    tmp["station_id"] = tmp["station_id"].astype(str).str.upper()
    tmp["_lat"] = pd.to_numeric(tmp[GPS_LAT_COL], errors="coerce")
    tmp["_lon"] = pd.to_numeric(tmp[GPS_LON_COL], errors="coerce")

    for sid, grp in tmp.groupby("station_id"):
        g = grp[grp["_lat"].notna() & grp["_lon"].notna()]
        if g.empty:
            continue
        lat = float(g["_lat"].median())
        lon = float(g["_lon"].median())
        if math.isfinite(lat) and math.isfinite(lon):
            lookup[str(sid)] = (lat, lon)
    return lookup

def _build_ordered_stations(
    chainage: dict[str, float],
    coords: dict[str, tuple[float, float]],
) -> list[tuple[str, float, float, float]]:
    ordered: list[tuple[str, float, float, float]] = []
    for sid in STATIONS_ORDER:
        c = chainage.get(sid, DEFAULT_CHAINAGE_KM.get(sid))
        if c is None:
            continue
        latlon = coords.get(sid)
        lat = latlon[0] if latlon else float("nan")
        lon = latlon[1] if latlon else float("nan")
        ordered.append((sid, float(c), lat, lon))
    ordered.sort(key=lambda x: x[1])
    return ordered


import river_geom


def chainage_to_latlon(
    x: float,
    ordered: list[tuple[str, float, float, float]],
) -> tuple[float | None, float | None]:
    if not ordered:
        return None, None

    cs = [o[1] for o in ordered]

    if x <= cs[0]:
        if len(ordered) == 1:
            return _none_if_nan(ordered[0][2]), _none_if_nan(ordered[0][3])
        c0, lat0, lon0 = ordered[0][1], ordered[0][2], ordered[0][3]
        c1, lat1, lon1 = ordered[1][1], ordered[1][2], ordered[1][3]
        denom = c1 - c0
        if denom == 0:
            return _none_if_nan(lat0), _none_if_nan(lon0)
        t = (x - c0) / denom
        return _none_if_nan(lat0 + t * (lat1 - lat0)), _none_if_nan(lon0 + t * (lon1 - lon0))

    if x >= cs[-1]:
        if len(ordered) == 1:
            return _none_if_nan(ordered[-1][2]), _none_if_nan(ordered[-1][3])
        c0, lat0, lon0 = ordered[-2][1], ordered[-2][2], ordered[-2][3]
        c1, lat1, lon1 = ordered[-1][1], ordered[-1][2], ordered[-1][3]
        denom = c1 - c0
        if denom == 0:
            return _none_if_nan(lat1), _none_if_nan(lon1)
        t = (x - c0) / denom
        return _none_if_nan(lat0 + t * (lat1 - lat0)), _none_if_nan(lon0 + t * (lon1 - lon0))

    for i in range(len(ordered) - 1):
        c0 = ordered[i][1]
        c1 = ordered[i + 1][1]
        if c0 <= x <= c1:
            denom = c1 - c0
            if denom == 0:
                return _none_if_nan(ordered[i][2]), _none_if_nan(ordered[i][3])
            t = (x - c0) / denom
            lat = ordered[i][2] + t * (ordered[i + 1][2] - ordered[i][2])
            lon = ordered[i][3] + t * (ordered[i + 1][3] - ordered[i][3])
            return _none_if_nan(lat), _none_if_nan(lon)

    return _none_if_nan(ordered[-1][2]), _none_if_nan(ordered[-1][3])


def _none_if_nan(v: float) -> float | None:
    if v is None:
        return None
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return v


def _detection_times_in_window(
    all_df: pd.DataFrame,
    start_time: pd.Timestamp,
    end_time: pd.Timestamp,
    tolerance_minutes: float,
) -> dict[str, pd.Timestamp]:
    work = all_df.copy()
    work["timestamp"] = pd.to_datetime(work["timestamp"], errors="coerce")
    work["anomaly_final_flag"] = work["anomaly_final_flag"].apply(_to_bool)

    window_start = start_time - pd.Timedelta(minutes=tolerance_minutes)
    window_end = end_time + pd.Timedelta(minutes=tolerance_minutes)

    detection: dict[str, pd.Timestamp] = {}
    for sid, grp in work[work["anomaly_final_flag"]].groupby("station_id"):
        grp = grp[(grp["timestamp"] >= window_start) & (grp["timestamp"] <= window_end)]
        if grp.empty:
            continue
        detection[str(sid).upper()] = grp["timestamp"].min()

    return detection


def estimate_velocity(
    detection: dict[str, pd.Timestamp],
    chainage: dict[str, float],
) -> tuple[float | None, float | None]:
    items = [(chainage[s], t) for s, t in detection.items() if s in chainage]
    if len(items) < 2:
        return None, None

    items.sort(key=lambda x: x[0])
    ts = [t for _, t in items]
    cs = [c for c, _ in items]
    min_t = min(ts)

    x = np.array([(t - min_t).total_seconds() / 60.0 for t in ts], dtype="float64")
    y = np.array(cs, dtype="float64")

    if np.all(x == x[0]):
        return None, None

    slope, intercept = np.polyfit(x, y, 1)
    v = float(slope) * 1000.0 / 60.0

    pred = intercept + slope * x
    resid = y - pred
    ss_res = float(np.sum(resid ** 2))
    ss_tot = float(np.sum((y - np.mean(y)) ** 2))
    r2 = 1.0 if ss_tot <= 0 else 1.0 - ss_res / ss_tot

    if not math.isfinite(v) or v <= 0:
        v = None
    if not math.isfinite(r2):
        r2 = None

    return v, r2


def compute_confidence(
    n_anom: int,
    r2: float | None,
    intermediate_penalty: bool,
) -> int:
    if n_anom <= 0:
        return 0

    if n_anom == 1:
        base = 40
    elif n_anom == 2:
        base = 60
    else:
        base = 75

    if intermediate_penalty:
        base = min(base, 50)
    elif r2 is not None and r2 >= 0.8:
        base += 10

    return max(0, min(95, int(base)))

def estimate_event_source(
    event_id: str,
    start_time: pd.Timestamp,
    end_time: pd.Timestamp,
    all_df: pd.DataFrame,
    chainage: dict[str, float],
    ordered: list[tuple[str, float, float, float]],
    max_upstream_km: float = MAX_UPSTREAM_KM,
    tolerance_minutes: float = EVENT_WINDOW_TOLERANCE_MINUTES,
) -> dict[str, Any]:
    detection = _detection_times_in_window(all_df, start_time, end_time, tolerance_minutes)

    if not detection:
        return {
            "event_id": event_id,
            "candidate_reach": "tidak ada anomali",
            "first_detected_station": "",
            "estimated_source_chainage_km": None,
            "estimated_source_lat": None,
            "estimated_source_lon": None,
            "reach_start_chainage_km": None,
            "reach_end_chainage_km": None,
            "reach_start_lat": None,
            "reach_start_lon": None,
            "reach_end_lat": None,
            "reach_end_lon": None,
            "reach_polyline": None,
            "velocity_m_per_s": None,
            "velocity_r_squared": None,
            "n_anomalous_stations": 0,
            "confidence_percent": 0,
            "anomalous_stations": [],
            "notes": "Tidak ada stasiun anomali dalam jendela event.",
        }

    chainage_map = {o[0]: o[1] for o in ordered}
    for sid in detection:
        if sid not in chainage_map:
            chainage_map[sid] = chainage.get(sid, DEFAULT_CHAINAGE_KM.get(sid, 0.0))

    f_station = min(detection.items(), key=lambda kv: (kv[1], chainage_map.get(kv[0], 0.0)))[0]
    f_chainage = chainage_map.get(f_station, 0.0)

    ordered_ids = [o[0] for o in ordered]
    if f_station in ordered_ids:
        idx = ordered_ids.index(f_station)
    else:
        idx = 0

    if idx == 0:
        reach_start_c = f_chainage - max_upstream_km
        reach_end_c = f_chainage
        candidate_reach = f"hulu {f_station}"
    else:
        prev_sid = ordered_ids[idx - 1]
        reach_start_c = chainage_map.get(prev_sid, f_chainage - max_upstream_km)
        reach_end_c = f_chainage
        candidate_reach = f"{prev_sid}-{f_station}"

    source_c = (reach_start_c + reach_end_c) / 2.0

    v, r2 = estimate_velocity(detection, chainage_map)

    anom_chainages = [chainage_map[s] for s in detection if s in chainage_map]
    max_anom_c = max(anom_chainages) if anom_chainages else f_chainage
    intermediate_penalty = any(
        f_chainage < o[1] < max_anom_c and o[0] not in detection
        for o in ordered
    )

    confidence = compute_confidence(len(detection), r2, intermediate_penalty)

    src_lat, src_lon = river_geom.chainage_to_latlon(source_c)
    rs_lat, rs_lon = river_geom.chainage_to_latlon(reach_start_c)
    re_lat, re_lon = river_geom.chainage_to_latlon(reach_end_c)
    reach_poly = river_geom.reach_latlon_polyline(reach_start_c, reach_end_c)

    notes = "Estimasi titik tengah ruas kandidat. Bukan koordinat sumber presisi."
    if intermediate_penalty:
        notes += " Terdapat stasiun tengah normal padahal hilir anomali (penalty)."

    return {
        "event_id": event_id,
        "candidate_reach": candidate_reach,
        "first_detected_station": f_station,
        "estimated_source_chainage_km": round(source_c, 4),
        "estimated_source_lat": src_lat,
        "estimated_source_lon": src_lon,
        "reach_start_chainage_km": round(reach_start_c, 4),
        "reach_end_chainage_km": round(reach_end_c, 4),
        "reach_start_lat": rs_lat,
        "reach_start_lon": rs_lon,
        "reach_end_lat": re_lat,
        "reach_end_lon": re_lon,
        "reach_polyline": reach_poly,
        "velocity_m_per_s": None if v is None else round(v, 4),
        "velocity_r_squared": None if r2 is None else round(r2, 4),
        "n_anomalous_stations": len(detection),
        "confidence_percent": confidence,
        "anomalous_stations": sorted(detection.keys()),
        "notes": notes,
    }

def _deduplicate_source_results(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not results:
        return results

    merged: dict[tuple[Any, ...], dict[str, Any]] = {}

    for r in results:
        key = (
            r.get("candidate_reach"),
            r.get("first_detected_station"),
            tuple(sorted(r.get("anomalous_stations") or [])),
        )

        event_id = str(r.get("event_id", ""))

        if key not in merged:
            m = dict(r)
            m["_source_event_ids"] = [event_id] if event_id else []
            merged[key] = m
            continue

        m = merged[key]
        ids = m.get("_source_event_ids", [])

        if event_id and event_id not in ids:
            ids.append(event_id)
            m["_source_event_ids"] = ids

        try:
            r_conf = int(r.get("confidence_percent", 0))
            m_conf = int(m.get("confidence_percent", 0))
        except Exception:
            r_conf = 0
            m_conf = 0

        if r_conf > m_conf:
            new_m = dict(r)
            new_m["_source_event_ids"] = ids
            merged[key] = new_m

    out = []

    for m in merged.values():
        ids = [x for x in m.pop("_source_event_ids", []) if x]
        m["event_id"] = "+".join(ids) if ids else m.get("event_id", "")

        if len(ids) > 1:
            notes = str(m.get("notes", ""))
            if "Direkap" not in notes:
                m["notes"] = (notes + " " if notes else "") + "Direkap dari beberapa event stasiun."

        out.append(m)

    out.sort(key=lambda x: str(x.get("event_id", "")))
    return out

def run_source_point(
    all_df: pd.DataFrame,
    events_df: pd.DataFrame,
    chainage: dict[str, float],
    coords: dict[str, tuple[float, float]],
) -> dict[str, Any]:
    ordered = _build_ordered_stations(chainage, coords)

    events_df = events_df.copy()
    events_df["start_time"] = pd.to_datetime(events_df["start_time"], errors="coerce")
    events_df["end_time"] = pd.to_datetime(events_df["end_time"], errors="coerce")

    results: list[dict[str, Any]] = []
    for _, ev in events_df.iterrows():
        if pd.isna(ev["start_time"]) or pd.isna(ev["end_time"]):
            continue
        results.append(
            estimate_event_source(
                event_id=str(ev.get("event_id", "")),
                start_time=ev["start_time"],
                end_time=ev["end_time"],
                all_df=all_df,
                chainage=chainage,
                ordered=ordered,
            )
        )
    results = _deduplicate_source_results(results)

    return {
        "schema_version": "1.0",
        "phase": "source_point_simple",
        "module": "source_point",
        "generated_at": _now_iso(),
        "method": "simple_midpoint_reach_with_velocity_and_confidence",
        "max_upstream_search_km": MAX_UPSTREAM_KM,
        "event_window_tolerance_minutes": EVENT_WINDOW_TOLERANCE_MINUTES,
        "chainage_km": chainage,
        "events": results,
        "data_label_used": False,
        "notes": [
            "Titik sumber adalah estimasi probabilistik berupa titik tengah ruas kandidat.",
            "Velocity diestimasi dari regresi chainage terhadap waktu deteksi pertama.",
            "Confidence sederhana, belum memakai Monte Carlo pada versi ini.",
            "data_label tidak dipakai sebagai input estimasi.",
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


def save_outputs(report: dict[str, Any]) -> None:
    OUTPUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)

    with OUTPUT_JSON.open("w", encoding="utf-8") as f:
        json.dump(_sanitize(report), f, indent=2, ensure_ascii=False)

    rows = report.get("events", [])
    if rows:
        df = pd.DataFrame(rows)
        cols = [c for c in SOURCE_POINT_COLUMNS if c in df.columns]
        df = df[cols]
    else:
        df = pd.DataFrame(columns=SOURCE_POINT_COLUMNS)
    df.to_csv(OUTPUT_CSV, index=False, na_rep="")


def main() -> None:
    if not INPUT_ALL_CSV.exists():
        raise FileNotFoundError(f"File input tidak ada: {INPUT_ALL_CSV}")
    if not INPUT_EVENTS_CSV.exists():
        raise FileNotFoundError(f"File events tidak ada: {INPUT_EVENTS_CSV}")

    all_df = pd.read_csv(INPUT_ALL_CSV, parse_dates=["timestamp"])
    events_df = pd.read_csv(INPUT_EVENTS_CSV, parse_dates=["start_time", "end_time"])

    chainage_geo, coords_geo = _load_stations_geojson(STATIONS_GEOJSON)
    chainage = {**DEFAULT_CHAINAGE_KM, **chainage_geo}

    # Fallback GPS dari CSV bila stasiun tidak ada di stations.geojson.
    gps_lookup = _build_gps_lookup(all_df)
    coords_geo = {**gps_lookup, **coords_geo}  # stations.geojson tetap prioritas
    if gps_lookup:
        print(f"  Fallback GPS CSV : {len(gps_lookup)} stasiun")

    report = run_source_point(all_df, events_df, chainage, coords_geo)
    save_outputs(report)

    print("=======================================================")
    print("  AQUATRACE -- Source Point Estimation (versi sederhana)")
    print("=======================================================")
    print(f"  Event diproses     : {len(report['events'])}")
    for ev in report["events"]:
        print(
            f"    {ev['event_id']}: reach={ev['candidate_reach']}, "
            f"sumber~{ev['estimated_source_chainage_km']} km, "
            f"conf={ev['confidence_percent']}%"
        )
    print(f"  Output JSON        : {OUTPUT_JSON}")
    print(f"  Output CSV         : {OUTPUT_CSV}")
    print("=======================================================")


if __name__ == "__main__":
    main()