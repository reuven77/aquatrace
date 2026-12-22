"""
AQUATRACE - src/nowcasting.py
Nowcasting 10 & 20 Menit ke Depan untuk 5 Stasiun (S1-S5)
dan 4 Parameter Kualitas Air (TDS, EC, Turbidity, Temperature).
"""

from __future__ import annotations

import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

INPUT_CSV = ROOT / "data" / "processed" / "all_stations_processed.csv"
BASELINE_JSON = ROOT / "data" / "processed" / "baseline.json"
OUTPUT_CSV = ROOT / "data" / "processed" / "forecast.csv"
OUTPUT_JSON = ROOT / "data" / "processed" / "forecast.json"

PARAMS = ["tds", "ec", "turbidity", "temperature"]
BASE_REQUIRED_PARAMS = ["tds", "turbidity", "temperature"]
HORIZONS_MINUTES = [10, 20]
WINDOW_SIZE = 6

from aq_config import (  # noqa: E402
    EC_KOEF_SUHU,
    IMPACT_THRESHOLDS,
    MIN_SAMPLES_PER_HOUR,
    TDS_FAKTOR,
    TEMP_DELTA_THRESHOLDS,
    compute_ec_from_tds_temp,
)

FORECAST_COLUMNS = [
    "generated_at",
    "station_id",
    "horizon_minutes",
    "predicted_tds",
    "predicted_ec",
    "predicted_turbidity",
    "predicted_temperature",
    "impact_level",
    "dominant_risk_parameter",
    "confidence_note",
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


def _infer_interval_minutes(df: pd.DataFrame) -> float:
    if len(df) < 2:
        return 10.0

    diffs = df["timestamp"].diff().dropna().dt.total_seconds() / 60.0
    diffs = diffs[diffs > 0]

    if diffs.empty:
        return 10.0

    median_diff = float(diffs.median())

    if not math.isfinite(median_diff) or median_diff <= 0:
        return 10.0

    return median_diff


def _forecast_linear(values: np.ndarray, horizon_steps: float) -> float:
    clean = values[np.isfinite(values)]

    if len(clean) == 0:
        return float("nan")

    if len(clean) < 3:
        return float(clean[-1])

    x = np.arange(len(clean), dtype="float64")
    y = clean.astype("float64")

    slope, intercept = np.polyfit(x, y, 1)
    future_x = float(len(clean) - 1 + horizon_steps)

    return float(intercept + slope * future_x)


def _clamp_parameter(param: str, value: float) -> float:
    if not math.isfinite(value):
        return float("nan")

    if param in ("tds", "ec", "turbidity"):
        return max(0.0, value)

    if param == "temperature":
        if value < -50.0:
            return -50.0
        if value > 80.0:
            return 80.0

    return value


def _parameter_impact_level(param: str, value: float, baseline_median: float) -> str:
    if not math.isfinite(value):
        return "rendah"

    if param in IMPACT_THRESHOLDS:
        low = IMPACT_THRESHOLDS[param]["low"]
        high = IMPACT_THRESHOLDS[param]["high"]

        if value > high:
            return "tinggi"
        if value > low:
            return "sedang"
        return "rendah"

    if param == "temperature":
        delta = abs(value - baseline_median)
        low = TEMP_DELTA_THRESHOLDS["low"]
        high = TEMP_DELTA_THRESHOLDS["high"]

        if delta > high:
            return "tinggi"
        if delta > low:
            return "sedang"
        return "rendah"

    return "rendah"


def _combine_impact(levels: list[str]) -> str:
    if "tinggi" in levels:
        return "tinggi"
    if "sedang" in levels:
        return "sedang"
    return "rendah"


def _risk_score(param: str, value: float, baseline_median: float) -> float:
    if not math.isfinite(value):
        return 0.0

    if param in IMPACT_THRESHOLDS:
        low = IMPACT_THRESHOLDS[param]["low"]
        high = IMPACT_THRESHOLDS[param]["high"]

        if value <= low:
            return 0.0

        if value >= high:
            return 2.0 + (value - high) / max(high - low, 1e-6)

        return 1.0 + (value - low) / max(high - low, 1e-6)

    if param == "temperature":
        delta = abs(value - baseline_median)
        low = TEMP_DELTA_THRESHOLDS["low"]
        high = TEMP_DELTA_THRESHOLDS["high"]

        if delta <= low:
            return 0.0

        if delta >= high:
            return 2.0 + (delta - high) / max(high - low, 1e-6)

        return 1.0 + (delta - low) / max(high - low, 1e-6)

    return 0.0


def _dominant_risk_parameter(
    predicted: dict[str, float],
    baseline_medians: dict[str, float],
    eval_params: list[str] | None = None,
) -> str | None:
    params_to_score = eval_params if eval_params is not None else PARAMS
    scores = {
        param: _risk_score(param, predicted[param], baseline_medians[param])
        for param in params_to_score
        if param in predicted and param in baseline_medians
    }

    if not scores:
        return None

    best_param = max(scores, key=lambda p: scores[p])

    if scores[best_param] <= 0.0:
        return None

    return best_param


def _confidence_note(history_len: int, horizon_steps: float) -> str:
    if history_len < 3:
        return "LOW_HISTORY"

    if history_len < WINDOW_SIZE:
        return "SHORT_HISTORY"

    if horizon_steps > 2:
        return "EXTENDED_HORIZON"

    return "OK"


def _diurnal_reference(
    diurnal: dict[str, float],
    generated_at: Any,
    horizon_minutes: float,
    fallback: float,
) -> float:
    """Acuan suhu pada jam target (generated_at + horizon); fallback = median global."""
    try:
        target = pd.Timestamp(generated_at) + pd.Timedelta(minutes=float(horizon_minutes))
        hour_key = str(int(target.hour))
    except (ValueError, TypeError):
        return fallback
    value = diurnal.get(hour_key) if diurnal else None
    if value is None or not math.isfinite(float(value)):
        return fallback
    return float(value)


def _extract_medians_from_params(params_dict: dict[str, Any]) -> dict[str, float]:
    medians: dict[str, float] = {}
    for param in BASE_REQUIRED_PARAMS:
        m = _safe_float((params_dict.get(param) or {}).get("median"))
        medians[param] = m if math.isfinite(m) else 0.0
    if "ec" in params_dict:
        m_ec = _safe_float((params_dict.get("ec") or {}).get("median"))
        medians["ec"] = m_ec if math.isfinite(m_ec) else compute_ec_from_tds_temp(medians["tds"], medians["temperature"])
    else:
        medians["ec"] = compute_ec_from_tds_temp(medians["tds"], medians["temperature"])
    return medians


def generate_forecasts(
    df: pd.DataFrame,
    baseline: dict[str, Any],
    horizons_minutes: list[int] | None = None,
    window_size: int = WINDOW_SIZE,
    exclude_commissioning: bool = True,
    min_valid_ratio: float = 0.5,
) -> tuple[pd.DataFrame, str, float]:
    if horizons_minutes is None:
        horizons_minutes = HORIZONS_MINUTES

    required_cols = {"timestamp", "station_id", *BASE_REQUIRED_PARAMS}
    missing_cols = required_cols - set(df.columns)

    if missing_cols:
        raise ValueError(f"Kolom wajib tidak ada: {sorted(missing_cols)}")

    baseline_params = baseline.get("parameters", baseline)
    if not isinstance(baseline_params, dict):
        raise ValueError("baseline.json tidak memiliki struktur parameters yang valid.")

    for param in BASE_REQUIRED_PARAMS:
        if param not in baseline_params:
            raise ValueError(f"Baseline parameter tidak ada: {param}")

    ec_explicit = ("ec" in df.columns) or ("ec" in baseline_params)
    eval_params = list(PARAMS) if ec_explicit else list(BASE_REQUIRED_PARAMS)

    fallback_medians = _extract_medians_from_params(baseline_params)
    by_station_base = baseline.get("by_station") if isinstance(baseline.get("by_station"), dict) else {}

    work = df.copy()
    work["timestamp"] = pd.to_datetime(work["timestamp"], errors="coerce")

    if "ec" not in work.columns:
        tds_num = pd.to_numeric(work["tds"], errors="coerce")
        temp_num = pd.to_numeric(work["temperature"], errors="coerce").fillna(25.0)
        ec_vals = (tds_num / TDS_FAKTOR) * (1.0 + EC_KOEF_SUHU * (temp_num - 25.0))
        work["ec"] = ec_vals.where(tds_num >= 0.0, np.nan)

    # a. Filter excluded_flag jika ada
    if "excluded_flag" in work.columns and len(work) > 0:
        work = work[~work["excluded_flag"].fillna(False).astype(bool)]

    # b. Filter quality_flags jika ada
    if "quality_flags" in work.columns and len(work) > 0:
        corrupt_tokens = {"MISSING", "INVALID_FORMAT", "PHYSICALLY_INVALID", "DUPLICATE"}
        if exclude_commissioning:
            corrupt_tokens.add("COMMISSIONING_MODE")

        def _is_clean_flags(val: Any) -> bool:
            if pd.isna(val) or not val:
                return True
            tokens = {t.strip() for t in re.split(r"[|;,]", str(val).upper()) if t.strip()}
            return not bool(tokens & corrupt_tokens)

        mask_clean = work["quality_flags"].apply(_is_clean_flags)
        work = work[mask_clean]

    if exclude_commissioning and "commissioning_flag" in work.columns and len(work) > 0:
        work = work[~work["commissioning_flag"].fillna(False).astype(bool)]

    total_input = len(df)
    ratio_baris_valid = float(len(work) / total_input) if total_input > 0 else 0.0

    if len(work) == 0:
        return (pd.DataFrame(columns=FORECAST_COLUMNS), "COMMISSIONING_NO_VALID_DATA", 0.0)

    if ratio_baris_valid < min_valid_ratio:
        return (
            pd.DataFrame(columns=FORECAST_COLUMNS),
            "COMMISSIONING_MAJORITY_INVALID",
            ratio_baris_valid,
        )

    work = work.sort_values(["station_id", "timestamp"], kind="mergesort").reset_index(drop=True)

    global_diurnal = baseline.get("diurnal_temperature_median") or {}

    rows: list[dict[str, Any]] = []

    for station_id, group in work.groupby("station_id", sort=False):
        if len(group) == 0:
            continue
        st_key = str(station_id).upper()
        st_info = by_station_base.get(st_key)
        if isinstance(st_info, dict) and st_info.get("status") == "READY" and isinstance(st_info.get("parameters"), dict):
            st_medians = _extract_medians_from_params(st_info["parameters"])
            st_diurnal = st_info.get("diurnal_temperature_median") or global_diurnal
        else:
            st_medians = fallback_medians
            st_diurnal = global_diurnal

        group = group.sort_values("timestamp", kind="mergesort").reset_index(drop=True)
        interval_minutes = _infer_interval_minutes(group)

        for idx in range(len(group)):
            generated_at = group.loc[idx, "timestamp"]
            window = group.iloc[max(0, idx - window_size + 1) : idx + 1]

            for horizon in horizons_minutes:
                horizon_steps = float(horizon) / interval_minutes

                predicted: dict[str, float] = {}
                for param in PARAMS:
                    values = pd.to_numeric(window[param], errors="coerce").to_numpy(dtype="float64")
                    raw = _forecast_linear(values, horizon_steps)
                    predicted[param] = _clamp_parameter(param, raw)

                row_medians = {
                    **st_medians,
                    "temperature": _diurnal_reference(
                        st_diurnal, generated_at, horizon, st_medians["temperature"]
                    ),
                }

                levels = [
                    _parameter_impact_level(param, predicted[param], row_medians[param])
                    for param in eval_params
                ]

                impact_level = _combine_impact(levels)
                dominant = _dominant_risk_parameter(predicted, row_medians, eval_params=eval_params)
                note = _confidence_note(len(window), horizon_steps)

                rows.append({
                    "generated_at": generated_at,
                    "station_id": str(station_id),
                    "horizon_minutes": int(horizon),
                    "predicted_tds": predicted["tds"],
                    "predicted_ec": predicted["ec"],
                    "predicted_turbidity": predicted["turbidity"],
                    "predicted_temperature": predicted["temperature"],
                    "impact_level": impact_level,
                    "dominant_risk_parameter": dominant,
                    "confidence_note": note,
                })

    if not rows:
        return (pd.DataFrame(columns=FORECAST_COLUMNS), "ACTIVE", ratio_baris_valid)

    forecast_df = pd.DataFrame(rows, columns=FORECAST_COLUMNS)
    forecast_df = forecast_df.sort_values(
        ["station_id", "generated_at", "horizon_minutes"],
        kind="mergesort",
    ).reset_index(drop=True)

    return (forecast_df, "ACTIVE", ratio_baris_valid)


def build_forecast_report(
    forecast_df: pd.DataFrame,
    baseline: dict[str, Any],
    nowcasting_status: str = "ACTIVE",
    valid_input_ratio: float = 1.0,
) -> dict[str, Any]:
    records = forecast_df.to_dict(orient="records")

    latest_by_station: dict[str, dict[str, Any]] = {}
    latest_horizons_by_station: dict[str, list[dict[str, Any]]] = {}

    for station_id, group in forecast_df.groupby("station_id", sort=False):
        if group.empty:
            continue
        sorted_grp = group.sort_values(["generated_at", "horizon_minutes"])
        max_gen = sorted_grp["generated_at"].max()
        latest_set = sorted_grp[sorted_grp["generated_at"] == max_gen]
        latest_horizons_by_station[str(station_id)] = latest_set.to_dict(orient="records")
        latest_by_station[str(station_id)] = sorted_grp.iloc[-1].to_dict()

    notes = [
        "Nowcasting 10 & 20 menit untuk 5 stasiun (S1-S5) dan 4 parameter (TDS, EC, Turbidity, Suhu).",
        "Memakai hanya data saat ini dan masa lalu (tanpa data leakage).",
        "TDS, EC, dan turbidity di-clamp agar tidak negatif.",
        "data_label tidak dipakai sebagai input.",
        "Level dampak bersifat provisional dan perlu disesuaikan kalibrasi sensor nyata.",
    ]
    if nowcasting_status != "ACTIVE":
        notes.append(
            f"Nowcasting dilewati: status={nowcasting_status}, sensor kemungkinan belum di air / commissioning."
        )

    return {
        "schema_version": "2.0",
        "phase": 7,
        "module": "nowcasting",
        "generated_at": _now_iso(),
        "input_file": str(INPUT_CSV),
        "nowcasting_status": str(nowcasting_status),
        "valid_input_ratio": float(valid_input_ratio),
        "method": "local_linear_trend_nowcasting",
        "parameters": PARAMS,
        "window_size": WINDOW_SIZE,
        "horizons_minutes": HORIZONS_MINUTES,
        "impact_thresholds": IMPACT_THRESHOLDS,
        "temperature_delta_thresholds": TEMP_DELTA_THRESHOLDS,
        "forecast_count": int(len(forecast_df)),
        "latest_by_station": latest_by_station,
        "latest_horizons_by_station": latest_horizons_by_station,
        "forecasts": records,
        "data_label_used": False,
        "notes": notes,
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


def save_outputs(forecast_df: pd.DataFrame, report: dict[str, Any]) -> None:
    OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_JSON.parent.mkdir(parents=True, exist_ok=True)

    forecast_df.to_csv(OUTPUT_CSV, index=False, na_rep="")

    with OUTPUT_JSON.open("w", encoding="utf-8") as f:
        json.dump(_sanitize(report), f, indent=2, ensure_ascii=False)


def main() -> None:
    if not INPUT_CSV.exists():
        raise FileNotFoundError(f"File input tidak ada: {INPUT_CSV}")
    if not BASELINE_JSON.exists():
        raise FileNotFoundError(f"File baseline tidak ada: {BASELINE_JSON}")

    df = pd.read_csv(INPUT_CSV, parse_dates=["timestamp"])
    with BASELINE_JSON.open("r", encoding="utf-8") as f:
        baseline = json.load(f)

    forecast_df, status, valid_ratio = generate_forecasts(df, baseline)
    report = build_forecast_report(
        forecast_df,
        baseline,
        nowcasting_status=status,
        valid_input_ratio=valid_ratio,
    )
    save_outputs(forecast_df, report)

    print("=======================================================")
    print("  AQUATRACE v0.8.0 -- Phase 7: 5-Station Nowcasting")
    print("=======================================================")

    if status != "ACTIVE":
        print(
            f"  NOWCASTING DILEWATI: status={status}, baris_valid={valid_ratio:.1%}.\n"
            f"  Sensor kemungkinan belum di air / data commissioning.\n"
            f"  Level dampak TIDAK dihitung dari artefak."
        )
        return

    print(f"  Nowcasting status  : ACTIVE (valid_ratio={valid_ratio:.1%})")
    print(f"  Total forecast     : {len(forecast_df)} baris")
    print(f"  Horizon            : {HORIZONS_MINUTES} menit")
    print(f"  Output CSV         : {OUTPUT_CSV}")
    print(f"  Output JSON        : {OUTPUT_JSON}")
    print("=======================================================")

    if not forecast_df.empty:
        latest = (
            forecast_df
            .sort_values(["generated_at", "horizon_minutes"])
            .groupby(["station_id", "horizon_minutes"])
            .tail(1)
            .sort_values(["station_id", "horizon_minutes"])
        )
        print("  Latest forecast (10 & 20 menit) per stasiun:")
        print(latest[
            [
                "station_id",
                "horizon_minutes",
                "predicted_tds",
                "predicted_ec",
                "predicted_turbidity",
                "predicted_temperature",
                "impact_level",
            ]
        ].to_string(index=False))


if __name__ == "__main__":
    main()
