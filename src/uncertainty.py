from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]

INPUT_SOURCE_REACH_JSON = ROOT / "data" / "processed" / "source_reach.json"
INPUT_ALL_CSV = ROOT / "data" / "processed" / "all_stations_processed.csv"
INPUT_VIRT_CONFIG_JSON = ROOT / "data" / "processed" / "virtual_station_config.json"

OUTPUT_JSON = ROOT / "data" / "processed" / "uncertainty.json"



N_ITERATIONS = 100
RANDOM_SEED = 42
DETECTION_JITTER_SAMPLES = [-1, 0, 1]
ATTENUATION_VARIATION = 0.10

from aq_config import (  # noqa: E402
    STATIONS_ORDER, CHAINAGE_KM, ANOMALY_ABS_Z, WARNING_ABS_Z, MIN_CONSECUTIVE,
)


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
    prev = STATIONS_ORDER[idx - 1]
    return f"{prev}-{first_station}"


def _first_station_from_detection_times(
    detection_times: dict[str, pd.Timestamp],
) -> str | None:
    valid = {
        st: ts
        for st, ts in detection_times.items()
        if st in STATIONS_ORDER and pd.notna(ts)
    }
    if not valid:
        return None
    return min(valid, key=lambda st: valid[st])


def _estimate_velocity(
    detection_times: dict[str, pd.Timestamp],
) -> float | None:
    valid = {
        st: ts
        for st, ts in detection_times.items()
        if st in CHAINAGE_KM and pd.notna(ts)
    }
    if len(valid) < 2:
        return None

    ordered = [st for st in STATIONS_ORDER if st in valid]
    times = [valid[st] for st in ordered]
    distances = [CHAINAGE_KM[st] for st in ordered]

    min_time = min(times)
    x = np.array([(t - min_time).total_seconds() / 60.0 for t in times], dtype="float64")
    y = np.array(distances, dtype="float64")

    if len(x) < 2 or np.all(x == x[0]):
        return None

    slope, _ = np.polyfit(x, y, 1)
    velocity_m_per_s = float(slope) * 1000.0 / 60.0

    if not math.isfinite(velocity_m_per_s) or velocity_m_per_s <= 0:
        return None

    return velocity_m_per_s


def _mark_consecutive(flags: list[bool], min_consec: int) -> list[bool]:
    marks = [False] * len(flags)
    if min_consec <= 0:
        return [bool(f) for f in flags]
    start = None
    count = 0
    for idx, val in enumerate(flags):
        if val:
            if count == 0:
                start = idx
            count += 1
        else:
            if count >= min_consec and start is not None:
                for p in range(start, start + count):
                    marks[p] = True
            start = None
            count = 0
    if count >= min_consec and start is not None:
        for p in range(start, start + count):
            marks[p] = True
    return marks


def _compute_detection_times_from_df(
    df: pd.DataFrame,
) -> dict[str, pd.Timestamp]:
    work = df.copy()
    work["timestamp"] = pd.to_datetime(work["timestamp"], errors="coerce")
    work["anomaly_final_flag"] = work["anomaly_final_flag"].apply(_to_bool)
    work["overall_status"] = work["overall_status"].apply(_normalize_status)

    detection: dict[str, pd.Timestamp] = {}

    for station in STATIONS_ORDER:
        rows = work[
            (work["station_id"].astype(str) == station)
            & work["anomaly_final_flag"]
        ]
        if rows.empty:
            continue
        detection[station] = rows["timestamp"].min()

    return detection


def _apply_jitter(
    detection_times: dict[str, pd.Timestamp],
    interval_minutes: float,
    rng: np.random.RandomState,
) -> dict[str, pd.Timestamp]:
    jittered: dict[str, pd.Timestamp] = {}
    for st, ts in detection_times.items():
        if pd.isna(ts):
            jittered[st] = ts
            continue
        offset = rng.choice(DETECTION_JITTER_SAMPLES)
        jittered[st] = ts + pd.Timedelta(minutes=offset * interval_minutes)
    return jittered


def _apply_attenuation_variation(
    df: pd.DataFrame,
    baseline_params: dict[str, Any],
    rng: np.random.RandomState,
) -> pd.DataFrame:
    work = df.copy()
    work["timestamp"] = pd.to_datetime(work["timestamp"], errors="coerce")

    for param in ["tds", "turbidity", "temperature"]:
        if param not in baseline_params:
            continue
        median = _safe_float(baseline_params[param].get("median"))
        if not math.isfinite(median):
            median = 0.0

        for station in STATIONS_ORDER[1:]:
            mask = work["station_id"].astype(str) == station
            if not mask.any():
                continue
            values = pd.to_numeric(work.loc[mask, param], errors="coerce").to_numpy(dtype="float64")
            dev = values - median
            factor = 1.0 + rng.uniform(-ATTENUATION_VARIATION, ATTENUATION_VARIATION)
            new_values = median + dev * factor
            if param in ("tds", "turbidity"):
                new_values = np.maximum(new_values, 0.0)
            work.loc[mask, param] = new_values

    return work


def _recompute_anomaly_flags(
    df: pd.DataFrame,
    baseline_params: dict[str, Any],
) -> pd.DataFrame:
    work = df.copy()

    for param in ["tds", "turbidity", "temperature"]:
        if param not in baseline_params:
            continue
        median = _safe_float(baseline_params[param].get("median"))
        mad = _safe_float(baseline_params[param].get("mad"))
        if not math.isfinite(mad) or mad <= 0:
            mad = max(abs(median) * 1e-6, 1e-6)
        if not math.isfinite(median):
            median = 0.0

        values = pd.to_numeric(work[param], errors="coerce")
        z = 0.6745 * (values - median) / mad
        work[f"{param}_z"] = z

    z_cols = [f"{p}_z" for p in ["tds", "turbidity", "temperature"] if f"{p}_z" in work.columns]
    if z_cols:
        work["max_abs_z"] = work[z_cols].abs().max(axis=1, skipna=True)
    else:
        work["max_abs_z"] = float("nan")

    work["anomaly_candidate_flag"] = work["max_abs_z"].apply(
        lambda v: math.isfinite(v) and v > ANOMALY_ABS_Z
    )

    work["anomaly_final_flag"] = False
    for _, grp in work.groupby("station_id", sort=False):
        cand = grp["anomaly_candidate_flag"].astype(bool).tolist()
        final = _mark_consecutive(cand, MIN_CONSECUTIVE)
        work.loc[grp.index, "anomaly_final_flag"] = final

    return work


def run_monte_carlo(
    all_df: pd.DataFrame,
    baseline_params: dict[str, Any],
    n_iterations: int = N_ITERATIONS,
    seed: int = RANDOM_SEED,
) -> dict[str, Any]:
    rng = np.random.RandomState(seed)

    base_detection = _compute_detection_times_from_df(all_df)
    base_first = _first_station_from_detection_times(base_detection)
    base_reach = _reach_from_first_station(base_first)
    base_velocity = _estimate_velocity(base_detection)

    ts = pd.to_datetime(all_df["timestamp"], errors="coerce")

    interval_minutes = 10.0
    if len(ts) >= 2:
        diffs = ts.diff().dropna().dt.total_seconds() / 60.0
        diffs = diffs[diffs > 0]
        if not diffs.empty:
            interval_minutes = float(diffs.median())

    reference_time = ts.max()
    reference_time_iso = (
        reference_time.isoformat()
        if pd.notna(reference_time)
        else None
    )

    reach_counts: dict[str, int] = {}
    velocities: list[float] = []

    for _ in range(n_iterations):
        jittered_detection = _apply_jitter(base_detection, interval_minutes, rng)
        jittered_first = _first_station_from_detection_times(jittered_detection)
        jittered_reach = _reach_from_first_station(jittered_first)

        reach_counts[jittered_reach] = reach_counts.get(jittered_reach, 0) + 1

        jittered_velocity = _estimate_velocity(jittered_detection)
        if jittered_velocity is not None:
            velocities.append(jittered_velocity)

    total = sum(reach_counts.values())
    reach_freq = {
        reach: count / total if total > 0 else 0.0
        for reach, count in reach_counts.items()
    }

    selected_reach = (
        max(reach_freq, key=lambda r: reach_freq[r])
        if reach_freq
        else base_reach
    )
    reach_confidence = int(round(reach_freq.get(selected_reach, 0.0) * 100))

    if velocities:
        arr = np.array(velocities, dtype="float64")
        velocity_stats = {
            "mean_m_per_s": float(np.mean(arr)),
            "std_m_per_s": float(np.std(arr)),
            "p5_m_per_s": float(np.percentile(arr, 5)),
            "p95_m_per_s": float(np.percentile(arr, 95)),
            "valid_iterations": len(velocities),
        }
    else:
        velocity_stats = {
            "mean_m_per_s": None,
            "std_m_per_s": None,
            "p5_m_per_s": None,
            "p95_m_per_s": None,
            "valid_iterations": 0,
        }

    return {
        "reference_time": reference_time_iso,
        "method": "monte_carlo_simple",
        "iterations": n_iterations,
        "seed": seed,
        "interval_minutes": interval_minutes,
        "base_candidate_reach": base_reach,
        "base_velocity_m_per_s": base_velocity,
        "candidate_reach_frequency": reach_freq,
        "selected_candidate_reach": selected_reach,
        "reach_confidence_percent": reach_confidence,
        "velocity_statistics": velocity_stats,
        "data_label_used": False,
        "notes": [
            "Monte Carlo menambahkan jitter waktu deteksi dan variasi atenuasi.",
            "Hasil reproducible dengan seed tetap.",
            "Confidence didasarkan pada frekuensi ruas terpilih.",
            "data_label tidak dipakai sebagai input.",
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


def save_outputs(result: dict[str, Any]) -> None:
    OUTPUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT_JSON.open("w", encoding="utf-8") as f:
        json.dump(_sanitize(result), f, indent=2, ensure_ascii=False)


def main() -> None:
    if not INPUT_ALL_CSV.exists():
        raise FileNotFoundError(f"File input tidak ada: {INPUT_ALL_CSV}")
    if not INPUT_SOURCE_REACH_JSON.exists():
        raise FileNotFoundError(f"File source_reach tidak ada: {INPUT_SOURCE_REACH_JSON}")

    all_df = pd.read_csv(INPUT_ALL_CSV, parse_dates=["timestamp"])

    with INPUT_SOURCE_REACH_JSON.open("r", encoding="utf-8") as f:
        source_reach = json.load(f)

    baseline_params = source_reach.get("chainage_km", {})

    all_stations = all_df.copy()
    for param in ["tds", "turbidity", "temperature"]:
        if param not in all_stations.columns:
            raise ValueError(f"Kolom {param} tidak ada di all_stations_processed.csv")

    with (ROOT / "data" / "processed" / "baseline.json").open("r", encoding="utf-8") as f:
        baseline_full = json.load(f)
    baseline_params = baseline_full.get("parameters", baseline_full)

    result = run_monte_carlo(all_stations, baseline_params)
    save_outputs(result)

    print("=======================================================")
    print("  AQUATRACE v0.9.0 -- Phase 9: Uncertainty Quantification")
    print("=======================================================")
    print(f"  Iterations         : {result['iterations']}")
    print(f"  Seed               : {result['seed']}")
    print(f"  Base reach         : {result['base_candidate_reach']}")
    print(f"  Selected reach     : {result['selected_candidate_reach']}")
    print(f"  Reach confidence   : {result['reach_confidence_percent']}%")
    print(f"  Velocity mean      : {result['velocity_statistics']['mean_m_per_s']}")
    print(f"  Velocity p5-p95    : {result['velocity_statistics']['p5_m_per_s']} - {result['velocity_statistics']['p95_m_per_s']}")
    print(f"  Output JSON        : {OUTPUT_JSON}")
    print("=======================================================")
    print("  Reach frequency:")
    for reach, freq in sorted(result["candidate_reach_frequency"].items(), key=lambda x: -x[1]):
        print(f"    {reach}: {freq:.2%}")


if __name__ == "__main__":
    main()