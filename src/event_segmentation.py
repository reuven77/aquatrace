from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]

ALL_STATIONS_CSV = ROOT / "data" / "processed" / "all_stations_processed.csv"
INPUT_CSV = ROOT / "data" / "processed" / "anomaly_detected.csv"
OUTPUT_CSV = ROOT / "data" / "processed" / "events.csv"
OUTPUT_JSON = ROOT / "data" / "processed" / "events.json"

GAP_TOLERANCE_SAMPLES = 1

EVENT_COLUMNS = [
    "event_id",
    "station_id",
    "start_time",
    "end_time",
    "duration_minutes",
    "n_samples",
    "peak_tds",
    "peak_ec",
    "peak_turbidity",
    "peak_temperature",
    "max_abs_z",
    "dominant_parameter",
    "severity",
    "related_quality_flags_summary",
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


def _to_bool(series: pd.Series) -> pd.Series:
    return (
        series.astype(str)
        .str.strip()
        .str.lower()
        .isin({"true", "1", "ya", "y", "anomali", "anomaly"})
    )


def _severity(max_abs_z: float) -> str:
    if not math.isfinite(max_abs_z):
        return "rendah"

    if max_abs_z > 6.0:
        return "tinggi"

    if max_abs_z > 4.0:
        return "sedang"

    if max_abs_z > 3.0:
        return "rendah"

    return "rendah"


def _duration_minutes(start_time: pd.Timestamp, end_time: pd.Timestamp) -> float:
    delta = end_time - start_time
    return float(delta.total_seconds() / 60.0)


def _quality_flags_summary(series: pd.Series) -> str:
    values = series.dropna().astype(str).str.strip()
    values = values[values != ""]

    if values.empty:
        return ""

    unique_flags = sorted(set(values))
    return ";".join(unique_flags)


def _extract_station_events(
    station_id: str,
    group: pd.DataFrame,
    event_counter_start: int,
) -> tuple[list[dict[str, Any]], int]:
    group = group.sort_values("timestamp", kind="mergesort").reset_index(drop=True)

    anomaly_mask = group["anomaly_final_flag"].astype(bool)

    intervals: list[tuple[int, int]] = []

    current_start: int | None = None
    current_end: int | None = None
    gap_count = 0

    for idx, is_anomaly in enumerate(anomaly_mask.tolist()):
        if is_anomaly:
            if current_start is None:
                current_start = idx
                current_end = idx
                gap_count = 0
                continue

            if gap_count > 0:
                if gap_count <= GAP_TOLERANCE_SAMPLES:
                    current_end = idx
                    gap_count = 0
                else:
                    intervals.append((current_start, current_end))
                    current_start = idx
                    current_end = idx
                    gap_count = 0
            else:
                current_end = idx
        else:
            if current_start is not None:
                gap_count += 1

    if current_start is not None and current_end is not None:
        intervals.append((current_start, current_end))

    events: list[dict[str, Any]] = []
    event_counter = event_counter_start

    for start_idx, end_idx in intervals:
        segment = group.loc[start_idx:end_idx]
        anomaly_rows = segment[segment["anomaly_final_flag"].astype(bool)]

        if anomaly_rows.empty:
            continue

        start_time = anomaly_rows["timestamp"].min()
        end_time = anomaly_rows["timestamp"].max()

        duration_minutes = _duration_minutes(start_time, end_time)
        n_samples = int(len(anomaly_rows))

        peak_tds = _safe_float(anomaly_rows["tds"].max())
        if "ec" in anomaly_rows.columns:
            peak_ec = _safe_float(pd.to_numeric(anomaly_rows["ec"], errors="coerce").max())
        else:
            ec_derived = (pd.to_numeric(anomaly_rows["tds"], errors="coerce") / 0.5) * (
                1.0 + 0.02 * (pd.to_numeric(anomaly_rows["temperature"], errors="coerce").fillna(25.0) - 25.0)
            )
            peak_ec = _safe_float(ec_derived.max())
        peak_turbidity = _safe_float(anomaly_rows["turbidity"].max())
        peak_temperature = _safe_float(anomaly_rows["temperature"].max())

        max_abs_z_series = pd.to_numeric(anomaly_rows["max_abs_z"], errors="coerce")

        if max_abs_z_series.notna().any():
            max_abs_z = _safe_float(max_abs_z_series.max())
            dominant_idx = max_abs_z_series.idxmax()
            dominant_parameter = anomaly_rows.loc[dominant_idx, "dominant_parameter"]
        else:
            max_abs_z = float("nan")
            dominant_parameter = None

        severity = _severity(max_abs_z)

        related_quality_flags_summary = _quality_flags_summary(
            anomaly_rows.get("quality_flags", pd.Series(dtype="object"))
        )

        events.append(
            {
                "event_id": f"E{event_counter:03d}",
                "station_id": str(station_id),
                "start_time": start_time,
                "end_time": end_time,
                "duration_minutes": duration_minutes,
                "n_samples": n_samples,
                "peak_tds": peak_tds,
                "peak_ec": peak_ec,
                "peak_turbidity": peak_turbidity,
                "peak_temperature": peak_temperature,
                "max_abs_z": max_abs_z,
                "dominant_parameter": dominant_parameter,
                "severity": severity,
                "related_quality_flags_summary": related_quality_flags_summary,
            }
        )

        event_counter += 1

    return events, event_counter


def run_event_segmentation(df: pd.DataFrame) -> pd.DataFrame:
    required_cols = {
        "timestamp",
        "station_id",
        "tds",
        "turbidity",
        "temperature",
        "max_abs_z",
        "dominant_parameter",
        "anomaly_final_flag",
    }

    missing_cols = required_cols - set(df.columns)

    if missing_cols:
        raise ValueError(f"Kolom wajib tidak ada: {sorted(missing_cols)}")

    work = df.copy()
    work["timestamp"] = pd.to_datetime(work["timestamp"], errors="coerce")
    work["anomaly_final_flag"] = _to_bool(work["anomaly_final_flag"])

    all_events: list[dict[str, Any]] = []
    event_counter = 1

    for station_id, group in work.groupby("station_id", sort=False):
        station_events, event_counter = _extract_station_events(
            station_id=str(station_id),
            group=group,
            event_counter_start=event_counter,
        )
        all_events.extend(station_events)

    if not all_events:
        return pd.DataFrame(columns=EVENT_COLUMNS)

    events_df = pd.DataFrame(all_events, columns=EVENT_COLUMNS)
    events_df = events_df.sort_values(["station_id", "start_time"]).reset_index(drop=True)

    return events_df


def _sanitize_for_json(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {str(key): _sanitize_for_json(value) for key, value in obj.items()}

    if isinstance(obj, list):
        return [_sanitize_for_json(item) for item in obj]

    if isinstance(obj, tuple):
        return [_sanitize_for_json(item) for item in obj]

    if isinstance(obj, pd.Timestamp):
        return obj.isoformat()

    if isinstance(obj, float):
        return None if not math.isfinite(obj) else obj

    if obj is None:
        return None

    try:
        if pd.isna(obj):
            return None
    except (TypeError, ValueError):
        pass

    return obj


def build_event_report(events_df: pd.DataFrame) -> dict[str, Any]:
    events_records = events_df.to_dict(orient="records")

    return {
        "schema_version": "1.0",
        "phase": 5,
        "module": "event_segmentation",
        "generated_at": _now_iso(),
        "input_file": str(INPUT_CSV),
        "gap_tolerance_samples": GAP_TOLERANCE_SAMPLES,
        "severity_thresholds": {
            "rendah": ">3.0 sampai <=4.0",
            "sedang": ">4.0 sampai <=6.0",
            "tinggi": ">6.0",
        },
        "event_count": int(len(events_df)),
        "events": events_records,
        "data_label_used": False,
        "notes": [
            "Event dibuat dari anomaly_final_flag == True.",
            "Gap 1 sampel antar anomali digabung menjadi satu event.",
            "data_label tidak dipakai sebagai input segmentasi event.",
            "Peak dihitung hanya dari baris anomali final dalam event.",
        ],
    }


def save_outputs(events_df: pd.DataFrame, report: dict[str, Any]) -> None:
    OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_JSON.parent.mkdir(parents=True, exist_ok=True)

    events_df.to_csv(OUTPUT_CSV, index=False, na_rep="")

    with OUTPUT_JSON.open("w", encoding="utf-8") as file:
        json.dump(_sanitize_for_json(report), file, indent=2, ensure_ascii=False)


def main() -> None:
    source_csv = ALL_STATIONS_CSV if ALL_STATIONS_CSV.exists() else INPUT_CSV
    if not source_csv.exists():
        raise FileNotFoundError(f"File input tidak ada: {source_csv}")

    df = pd.read_csv(source_csv, parse_dates=["timestamp"])

    events_df = run_event_segmentation(df)
    report = build_event_report(events_df)

    save_outputs(events_df, report)

    print("=======================================================")
    print("  AQUATRACE v0.5.0 -- Phase 5: Event Segmentation")
    print("=======================================================")
    print(f"  Event ditemukan    : {len(events_df)}")
    print(f"  Gap tolerance      : {GAP_TOLERANCE_SAMPLES} sampel")
    print(f"  Output CSV         : {OUTPUT_CSV}")
    print(f"  Output JSON        : {OUTPUT_JSON}")
    print("=======================================================")

    if not events_df.empty:
        print(events_df[
            [
                "event_id",
                "station_id",
                "start_time",
                "end_time",
                "duration_minutes",
                "n_samples",
                "max_abs_z",
                "dominant_parameter",
                "severity",
            ]
        ].to_string(index=False))


if __name__ == "__main__":
    main()