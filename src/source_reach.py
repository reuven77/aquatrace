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
BASELINE_JSON = ROOT / "data" / "processed" / "baseline.json"

OUTPUT_JSON = ROOT / "data" / "processed" / "source_reach.json"
OUTPUT_CSV = ROOT / "data" / "processed" / "source_reach.csv"



from aq_config import STATIONS_ORDER, CHAINAGE_KM, EVENT_WINDOW_TOLERANCE_MINUTES  # noqa: E402

SOURCE_REACH_COLUMNS = [
    "record_type",
    "event_id",
    "first_detected_station",
    "candidate_reach",
    "propagation_velocity_m_per_s",
    "velocity_r_squared",
    "confidence_percent",
    "station_detection_times",
    "notes",
]

EVENT_COLUMNS = [
    "event_id",
    "station_id",
    "start_time",
    "end_time",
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

    text = str(value).strip().lower()

    return text in {"true", "1", "ya", "y", "anomali", "anomaly"}


def _to_bool_series(series: pd.Series) -> pd.Series:
    return series.apply(_to_bool)


def _normalize_status(value: Any) -> str:
    if pd.isna(value):
        return "NORMAL"

    return str(value).strip().upper()


def _reach_from_first_station(first_station: str | None) -> str:
    if first_station is None:
        return "tidak ada anomali"

    if first_station == "S1":
        return "hulu S1"

    if first_station not in STATIONS_ORDER:
        return "tidak diketahui"

    idx = STATIONS_ORDER.index(first_station)
    prev_station = STATIONS_ORDER[idx - 1]

    return f"{prev_station}-{first_station}"


def _first_station_from_statuses(statuses: dict[str, str]) -> str | None:
    # Prioritas 1: stasiun paling hulu yang berstatus AWAS / ANOMALI (|Z| >= 3)
    for station in STATIONS_ORDER:
        if _normalize_status(statuses.get(station)) in {"ANOMALI", "AWAS"}:
            return station

    # Prioritas 2: stasiun paling hulu yang berstatus WASPADA / WARNING (2 < |Z| < 3)
    for station in STATIONS_ORDER:
        if _normalize_status(statuses.get(station)) in {"WARNING", "WASPADA"}:
            return station

    return None


def _first_station_from_detection_times(
    detection_times: dict[str, pd.Timestamp],
) -> str | None:
    if not detection_times:
        return None

    valid = {
        station: timestamp
        for station, timestamp in detection_times.items()
        if station in STATIONS_ORDER and pd.notna(timestamp)
    }

    if not valid:
        return None

    return min(valid, key=lambda station: valid[station])


def _latest_statuses(df: pd.DataFrame) -> tuple[pd.Timestamp | None, dict[str, str]]:
    if df.empty:
        return None, {}

    work = df.copy()
    work["timestamp"] = pd.to_datetime(work["timestamp"], errors="coerce")
    max_time = work["timestamp"].max()
    # Ambil pembacaan paling mutakhir per stasiun (mendukung 5 Google Sheets dengan jam sedikit berbeda)
    latest_rows = work.sort_values(["station_id", "timestamp"], kind="mergesort").groupby("station_id", as_index=False).tail(1)

    statuses: dict[str, str] = {}

    for _, row in latest_rows.iterrows():
        station = str(row["station_id"]).upper()
        statuses[station] = _normalize_status(row.get("overall_status"))

    for st in STATIONS_ORDER:
        statuses.setdefault(st, "NO_DATA")

    return max_time, statuses


def _first_detection_times(df: pd.DataFrame) -> dict[str, pd.Timestamp]:
    if df.empty:
        return {}

    work = df.copy()
    work["timestamp"] = pd.to_datetime(work["timestamp"], errors="coerce")
    work["anomaly_final_flag"] = _to_bool_series(work["anomaly_final_flag"])

    detection: dict[str, pd.Timestamp] = {}

    for station in STATIONS_ORDER:
        station_rows = work[
            (work["station_id"].astype(str) == station)
            & work["anomaly_final_flag"]
        ]

        if station_rows.empty:
            continue

        detection[station] = station_rows["timestamp"].min()

    return detection


def _first_detection_times_in_window(
    df: pd.DataFrame,
    start_time: pd.Timestamp,
    end_time: pd.Timestamp,
    tolerance_minutes: float = EVENT_WINDOW_TOLERANCE_MINUTES,
) -> dict[str, pd.Timestamp]:
    if df.empty:
        return {}

    work = df.copy()
    work["timestamp"] = pd.to_datetime(work["timestamp"], errors="coerce")
    work["anomaly_final_flag"] = _to_bool_series(work["anomaly_final_flag"])

    window_start = start_time - pd.Timedelta(minutes=tolerance_minutes)
    window_end = end_time + pd.Timedelta(minutes=tolerance_minutes)

    detection: dict[str, pd.Timestamp] = {}

    for station in STATIONS_ORDER:
        station_rows = work[
            (work["station_id"].astype(str) == station)
            & work["anomaly_final_flag"]
            & (work["timestamp"] >= window_start)
            & (work["timestamp"] <= window_end)
        ]

        if station_rows.empty:
            continue

        detection[station] = station_rows["timestamp"].min()

    return detection


def _estimate_velocity(
    detection_times: dict[str, pd.Timestamp],
) -> tuple[float | None, float | None]:
    valid = {
        station: timestamp
        for station, timestamp in detection_times.items()
        if station in CHAINAGE_KM and pd.notna(timestamp)
    }

    if len(valid) < 2:
        return None, None

    ordered_stations = [station for station in STATIONS_ORDER if station in valid]
    times = [valid[station] for station in ordered_stations]
    distances = [CHAINAGE_KM[station] for station in ordered_stations]

    min_time = min(times)

    x = np.array(
        [(timestamp - min_time).total_seconds() / 60.0 for timestamp in times],
        dtype="float64",
    )

    y = np.array(distances, dtype="float64")

    if len(x) < 2 or np.all(x == x[0]):
        return None, None

    slope, intercept = np.polyfit(x, y, 1)

    velocity_km_per_minute = float(slope)
    velocity_m_per_s = velocity_km_per_minute * 1000.0 / 60.0

    predicted = intercept + slope * x
    residual = y - predicted

    ss_res = float(np.sum(residual ** 2))
    ss_tot = float(np.sum((y - np.mean(y)) ** 2))

    if ss_tot <= 0:
        r_squared = 1.0
    else:
        r_squared = 1.0 - ss_res / ss_tot

    if not math.isfinite(velocity_m_per_s):
        velocity_m_per_s = None

    if not math.isfinite(r_squared):
        r_squared = None

    return velocity_m_per_s, r_squared


def _estimate_confidence(
    first_station: str | None,
    detection_times: dict[str, pd.Timestamp],
    r_squared: float | None,
) -> int:
    if first_station is None:
        return 0

    score = 50

    detected_stations = {
        station
        for station, timestamp in detection_times.items()
        if station in STATIONS_ORDER and pd.notna(timestamp)
    }

    n_detected = len(detected_stations)

    if n_detected >= 2:
        score += 10

    if n_detected >= 3:
        score += 10

    if r_squared is not None and r_squared >= 0.8:
        score += 10

    penalty = 0

    if first_station in STATIONS_ORDER:
        first_idx = STATIONS_ORDER.index(first_station)

        for idx in range(first_idx + 1, len(STATIONS_ORDER)):
            station = STATIONS_ORDER[idx]

            if station in detected_stations:
                continue

            later_detected = any(
                later_station in detected_stations
                for later_station in STATIONS_ORDER[idx + 1:]
            )

            if later_detected:
                penalty += 10

    score -= min(penalty, 30)

    return max(0, min(95, int(score)))


def _detection_times_to_json(detection_times: dict[str, pd.Timestamp]) -> str:
    serialized = {
        station: timestamp.isoformat()
        for station, timestamp in detection_times.items()
        if pd.notna(timestamp)
    }

    return json.dumps(serialized, ensure_ascii=False)


def _build_latest_record(
    df: pd.DataFrame,
    global_detection_times: dict[str, pd.Timestamp],
) -> dict[str, Any]:
    latest_time, statuses = _latest_statuses(df)

    first_station = _first_station_from_statuses(statuses)
    candidate_reach = _reach_from_first_station(first_station)

    if first_station is None:
        velocity = None
        r_squared = None
        confidence = 0
        notes = "Tidak ada stasiun berstatus ANOMALI pada timestamp terakhir."
        used_detection_times: dict[str, pd.Timestamp] = {}
    else:
        velocity, r_squared = _estimate_velocity(global_detection_times)
        confidence = _estimate_confidence(first_station, global_detection_times, r_squared)
        used_detection_times = global_detection_times
        notes = "Estimasi berdasarkan status terkini dan waktu deteksi anomali global."

    return {
        "record_type": "latest",
        "event_id": "",
        "first_detected_station": first_station or "",
        "candidate_reach": candidate_reach,
        "propagation_velocity_m_per_s": velocity,
        "velocity_r_squared": r_squared,
        "confidence_percent": confidence,
        "station_detection_times": _detection_times_to_json(used_detection_times),
        "notes": notes,
        "latest_timestamp": latest_time.isoformat() if latest_time is not None and pd.notna(latest_time) else "",
        "station_statuses": statuses,
    }


def _build_event_records(
    df: pd.DataFrame,
    events_df: pd.DataFrame | None,
) -> list[dict[str, Any]]:
    if events_df is None or events_df.empty:
        return []

    records: list[dict[str, Any]] = []

    events = events_df.copy()

    if not {"event_id", "start_time", "end_time"}.issubset(events.columns):
        return []

    events["start_time"] = pd.to_datetime(events["start_time"], errors="coerce")
    events["end_time"] = pd.to_datetime(events["end_time"], errors="coerce")

    for _, event in events.iterrows():
        event_id = str(event.get("event_id", ""))
        start_time = event["start_time"]
        end_time = event["end_time"]

        if pd.isna(start_time) or pd.isna(end_time):
            continue

        detection_times = _first_detection_times_in_window(df, start_time, end_time)
        first_station = _first_station_from_detection_times(detection_times)
        candidate_reach = _reach_from_first_station(first_station)

        velocity, r_squared = _estimate_velocity(detection_times)
        confidence = _estimate_confidence(first_station, detection_times, r_squared)

        if first_station is None:
            notes = "Event tersedia, tetapi tidak ada stasiun virtual/fisik yang terdeteksi anomali pada jendela waktu event."
        else:
            notes = "Estimasi berdasarkan waktu deteksi pertama stasiun dalam jendela event."

        records.append({
            "record_type": "event",
            "event_id": event_id,
            "first_detected_station": first_station or "",
            "candidate_reach": candidate_reach,
            "propagation_velocity_m_per_s": velocity,
            "velocity_r_squared": r_squared,
            "confidence_percent": confidence,
            "station_detection_times": _detection_times_to_json(detection_times),
            "notes": notes,
            "event_start_time": start_time.isoformat(),
            "event_end_time": end_time.isoformat(),
        })

    return records


def run_source_reach(
    all_df: pd.DataFrame,
    events_df: pd.DataFrame | None = None,
) -> dict[str, Any]:
    required_cols = {"timestamp", "station_id", "overall_status", "anomaly_final_flag"}

    missing_cols = required_cols - set(all_df.columns)

    if missing_cols:
        raise ValueError(f"Kolom wajib tidak ada: {sorted(missing_cols)}")

    work = all_df.copy()
    work["timestamp"] = pd.to_datetime(work["timestamp"], errors="coerce")
    work["station_id"] = work["station_id"].astype(str)
    work["overall_status"] = work["overall_status"].apply(_normalize_status)
    work["anomaly_final_flag"] = _to_bool_series(work["anomaly_final_flag"])

    global_detection_times = _first_detection_times(work)
    latest_record = _build_latest_record(work, global_detection_times)
    event_records = _build_event_records(work, events_df)

    records = [latest_record, *event_records]

    return {
        "schema_version": "1.0",
        "phase": 8,
        "module": "source_reach",
        "generated_at": _now_iso(),
        "method": "first_anomalous_station_plus_distance_time_regression",
        "chainage_km": CHAINAGE_KM,
        "stations_order": STATIONS_ORDER,
        "event_window_tolerance_minutes": EVENT_WINDOW_TOLERANCE_MINUTES,
        "latest_status": latest_record,
        "events": event_records,
        "records": records,
        "station_detection_times_global": {
            station: timestamp.isoformat()
            for station, timestamp in global_detection_times.items()
            if pd.notna(timestamp)
        },
        "data_label_used": False,
        "notes": [
            "Output berupa ruas kandidat, bukan koordinat sumber presisi.",
            "Velocity diestimasi dari regresi jarak sepanjang sungai terhadap waktu deteksi pertama.",
            "Confidence bersifat sederhana dan perlu divalidasi dengan data lapangan.",
            "data_label tidak dipakai sebagai input estimasi.",
        ],
    }


def _sanitize(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {str(key): _sanitize(value) for key, value in obj.items()}

    if isinstance(obj, list):
        return [_sanitize(item) for item in obj]

    if isinstance(obj, tuple):
        return [_sanitize(item) for item in obj]

    if isinstance(obj, np.ndarray):
        return [_sanitize(item) for item in obj.tolist()]

    if isinstance(obj, np.integer):
        return int(obj)

    if isinstance(obj, np.floating):
        value = float(obj)
        return None if not math.isfinite(value) else value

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


def save_outputs(report: dict[str, Any], csv_path: Path, json_path: Path) -> None:
    csv_path = Path(csv_path)
    json_path = Path(json_path)

    csv_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.parent.mkdir(parents=True, exist_ok=True)

    records = report.get("records", [])

    if records:
        records_df = pd.DataFrame(records)
        columns = [col for col in SOURCE_REACH_COLUMNS if col in records_df.columns]
        records_df = records_df[columns]
    else:
        records_df = pd.DataFrame(columns=SOURCE_REACH_COLUMNS)

    records_df.to_csv(csv_path, index=False, na_rep="")

    with json_path.open("w", encoding="utf-8") as file:
        json.dump(_sanitize(report), file, indent=2, ensure_ascii=False)


def main() -> None:
    if not INPUT_ALL_CSV.exists():
        raise FileNotFoundError(f"File input tidak ada: {INPUT_ALL_CSV}")

    all_df = pd.read_csv(INPUT_ALL_CSV, parse_dates=["timestamp"])

    events_df = None

    if INPUT_EVENTS_CSV.exists():
        events_df = pd.read_csv(INPUT_EVENTS_CSV, parse_dates=["start_time", "end_time"])

    report = run_source_reach(all_df, events_df)
    save_outputs(report, OUTPUT_CSV, OUTPUT_JSON)

    latest = report["latest_status"]

    print("=======================================================")
    print("  AQUATRACE v0.8.0 -- Phase 8: Source Reach Estimation")
    print("=======================================================")
    print(f"  Latest timestamp   : {latest.get('latest_timestamp', '')}")
    print(f"  First detected     : {latest.get('first_detected_station', '') or '-'}")
    print(f"  Candidate reach    : {latest.get('candidate_reach', '')}")
    print(f"  Velocity m/s       : {latest.get('propagation_velocity_m_per_s')}")
    print(f"  Velocity R2        : {latest.get('velocity_r_squared')}")
    print(f"  Confidence percent : {latest.get('confidence_percent')}")
    print(f"  Event records      : {len(report.get('events', []))}")
    print(f"  Output CSV         : {OUTPUT_CSV}")
    print(f"  Output JSON        : {OUTPUT_JSON}")
    print("=======================================================")

    print("  Station statuses latest:")

    for station in STATIONS_ORDER:
        status = latest.get("station_statuses", {}).get(station, "NO_DATA")
        print(f"    {station}: {status}")


if __name__ == "__main__":
    main()