from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

PARAMS = ["tds", "turbidity", "temperature"]

QF_COMMISSIONING = "COMMISSIONING_MODE"

EXCLUSION_FLAGS = {
    "MISSING",
    "INVALID_FORMAT",
    "PHYSICALLY_INVALID",
    "DUPLICATE",
    QF_COMMISSIONING,
}

RETAINED_FLAGS = {
    "SENSOR_RANGE_EXCEEDED",
    "IRREGULAR_INTERVAL",
}

from aq_config import WARNING_ABS_Z, ANOMALY_ABS_Z, MIN_CONSECUTIVE  # noqa: E402  (konfigurasi terpusat)

ROOT = Path(__file__).resolve().parents[1]

INPUT_CSV = ROOT / "data" / "processed" / "water_quality_processed.csv"
BASELINE_JSON = ROOT / "data" / "processed" / "baseline.json"

OUTPUT_CSV = ROOT / "data" / "processed" / "anomaly_detected.csv"
OUTPUT_JSON = ROOT / "data" / "processed" / "anomaly_report.json"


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


def _flag_tokens(flags: Any) -> set[str]:
    if pd.isna(flags):
        return {"VALID"}

    text = str(flags).upper()
    text = text.replace(",", " ")
    text = text.replace(";", " ")
    text = text.replace("|", " ")

    tokens = {token.strip() for token in text.split() if token.strip()}
    return tokens or {"VALID"}


def _is_excluded(flags: Any) -> bool:
    return bool(_flag_tokens(flags) & EXCLUSION_FLAGS)


def _effective_mad(mad: Any, median: Any) -> float:
    mad_value = _safe_float(mad)

    if math.isfinite(mad_value) and mad_value > 0:
        return mad_value

    median_value = _safe_float(median)

    if not math.isfinite(median_value):
        median_value = 0.0

    return max(abs(median_value) * 1e-6, 1e-6)


def _dominant_parameter(row: pd.Series) -> str | None:
    abs_row = row.abs()
    abs_row = abs_row[abs_row.notna()]

    if abs_row.empty:
        return None

    best_col = str(abs_row.idxmax())

    if best_col.endswith("_z"):
        return best_col[:-2]

    return best_col


def _mark_consecutive(flags: list[bool], min_consecutive: int) -> list[bool]:
    marks = [False] * len(flags)

    if min_consecutive <= 0:
        return [bool(flag) for flag in flags]

    start = None
    count = 0

    for idx, value in enumerate(flags):
        if value:
            if count == 0:
                start = idx
            count += 1
        else:
            if count >= min_consecutive and start is not None:
                for pos in range(start, start + count):
                    marks[pos] = True

            start = None
            count = 0

    if count >= min_consecutive and start is not None:
        for pos in range(start, start + count):
            marks[pos] = True

    return marks


def _reorder_columns(df: pd.DataFrame) -> pd.DataFrame:
    front_cols = [
        "timestamp",
        "station_id",
        "tds",
        "turbidity",
        "temperature",
        "data_label",
        "quality_flags",
    ]

    ordered = [col for col in front_cols if col in df.columns]
    remaining = [col for col in df.columns if col not in ordered]

    return df[ordered + remaining]


def _get_baseline_parameters(baseline: dict[str, Any]) -> dict[str, Any]:
    params = baseline.get("parameters", baseline)

    if not isinstance(params, dict):
        raise ValueError("baseline.json tidak memiliki struktur parameters yang valid.")

    return params


def run_anomaly_detection(
    df: pd.DataFrame,
    baseline: dict[str, Any],
    min_consecutive: int = MIN_CONSECUTIVE,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    required_cols = {"timestamp", "station_id", *PARAMS}
    missing_cols = required_cols - set(df.columns)

    if missing_cols:
        raise ValueError(f"Kolom wajib tidak ada: {sorted(missing_cols)}")

    baseline_params = _get_baseline_parameters(baseline)

    for param in PARAMS:
        if param not in baseline_params:
            raise ValueError(f"Baseline parameter tidak ada: {param}")

    # Guard data commissioning (sensor belum di air)
    n_comm = (
        int(df["quality_flags"].astype(str).str.contains("COMMISSIONING_MODE").sum())
        if "quality_flags" in df.columns
        else 0
    )
    if len(df) > 0 and (n_comm / len(df)) > 0.5:
        msg = "Deteksi anomali dilewati: mayoritas data COMMISSIONING (sensor belum di air). Kalibrasi sensor dulu."
        print(f"\n[DILEWATI] {msg}\n")
        work = df.copy()
        for p in PARAMS:
            work[f"{p}_z"] = float("nan")
            work[f"{p}_status"] = "EXCLUDED"
        work["max_abs_z"] = float("nan")
        work["dominant_parameter"] = None
        work["anomaly_candidate_flag"] = False
        work["anomaly_final_flag"] = False
        work["suspected_flag"] = False
        work["overall_status"] = "EXCLUDED"
        work["excluded_flag"] = True
        work = _reorder_columns(work)

        report = {
            "schema_version": "1.0",
            "phase": 4,
            "module": "anomaly_detection",
            "generated_at": _now_iso(),
            "method": "modified_zscore_median_mad_with_consecutive_rule",
            "status": "SKIPPED_COMMISSIONING_MODE",
            "note": msg,
            "thresholds": {
                "warning_abs_z": WARNING_ABS_Z,
                "anomaly_abs_z": ANOMALY_ABS_Z,
                "min_consecutive_anomaly_samples": int(min_consecutive),
            },
            "row_statistics": {
                "input_rows": len(df),
                "output_rows": len(df),
                "excluded_rows": len(df),
                "candidate_rows": 0,
                "suspected_rows": 0,
                "final_anomaly_rows": 0,
            },
            "status_counts": {"EXCLUDED": len(df)},
            "per_station": {},
            "data_label_used": False,
            "notes": [msg],
        }
        return work, report

    work = df.copy()
    work["_original_row"] = range(len(work))
    work["timestamp"] = pd.to_datetime(work["timestamp"], errors="coerce")

    if "quality_flags" not in work.columns:
        work["quality_flags"] = "VALID"

    work = work.sort_values(
        ["station_id", "timestamp"],
        kind="mergesort",
    ).reset_index(drop=True)

    work["_station_key"] = work["station_id"].fillna("UNKNOWN").astype(str)

    excluded = work["quality_flags"].apply(_is_excluded)
    work["excluded_flag"] = excluded.astype(bool)

    z_cols = []

    for param in PARAMS:
        param_baseline = baseline_params[param]

        median = _safe_float(param_baseline.get("median"))
        mad = _effective_mad(param_baseline.get("mad"), median)

        values = pd.to_numeric(work[param], errors="coerce")

        z = pd.Series(float("nan"), index=work.index, dtype="float64")

        if math.isfinite(median):
            mask = (~work["excluded_flag"]) & values.notna()
            z.loc[mask] = 0.6745 * (values.loc[mask] - median) / mad

        z_col = f"{param}_z"
        status_col = f"{param}_status"

        work[z_col] = z
        z_cols.append(z_col)

        finite_z = pd.Series(
            np.isfinite(z.to_numpy()),
            index=z.index,
            dtype=bool,
        )

        abs_z = z.abs()

        status = pd.Series("NORMAL", index=work.index, dtype="object")
        status[~finite_z] = "NO_DATA"

        status[
            (~work["excluded_flag"])
            & finite_z
            & (abs_z > ANOMALY_ABS_Z)
        ] = "ANOMALI_CANDIDATE"

        status[
            (~work["excluded_flag"])
            & finite_z
            & (abs_z > WARNING_ABS_Z)
            & (abs_z <= ANOMALY_ABS_Z)
        ] = "WARNING"

        status[work["excluded_flag"]] = "EXCLUDED"

        work[status_col] = status

    work["max_abs_z"] = work[z_cols].abs().max(axis=1, skipna=True)
    work["dominant_parameter"] = work[z_cols].abs().apply(_dominant_parameter, axis=1)

    work["anomaly_candidate_flag"] = (
        (~work["excluded_flag"])
        & work["max_abs_z"].notna()
        & (work["max_abs_z"] > ANOMALY_ABS_Z)
    )

    work["anomaly_final_flag"] = False

    for _, group in work.groupby("_station_key", sort=False):
        candidate_list = group["anomaly_candidate_flag"].astype(bool).tolist()
        final_marks = _mark_consecutive(candidate_list, min_consecutive)
        work.loc[group.index, "anomaly_final_flag"] = final_marks

    overall = pd.Series("NORMAL", index=work.index, dtype="object")

    overall[
        work["max_abs_z"].isna()
        & (~work["excluded_flag"])
    ] = "NO_DATA"

    overall[
        (~work["excluded_flag"])
        & work["max_abs_z"].notna()
        & (work["max_abs_z"] > WARNING_ABS_Z)
    ] = "WARNING"

    overall[work["anomaly_candidate_flag"]] = "WARNING"
    overall[work["anomaly_final_flag"]] = "ANOMALI"
    overall[work["excluded_flag"]] = "EXCLUDED"

    work["overall_status"] = overall
    work["suspected_flag"] = work["anomaly_candidate_flag"] & (~work["anomaly_final_flag"])

    work = work.drop(columns=["_station_key"])
    work = work.sort_values("_original_row").reset_index(drop=True)
    work = work.drop(columns=["_original_row"])

    work = _reorder_columns(work)

    report = generate_anomaly_report(
        df_out=work,
        baseline=baseline,
        min_consecutive=min_consecutive,
    )

    return work, report


def generate_anomaly_report(
    df_out: pd.DataFrame,
    baseline: dict[str, Any],
    min_consecutive: int,
) -> dict[str, Any]:
    total_rows = int(len(df_out))

    excluded_rows = int(df_out["excluded_flag"].sum())
    candidate_rows = int(df_out["anomaly_candidate_flag"].sum())
    final_anomaly_rows = int(df_out["anomaly_final_flag"].sum())
    suspected_rows = int(df_out["suspected_flag"].sum())

    status_counts = {
        str(status): int(count)
        for status, count in df_out["overall_status"].value_counts().items()
    }

    per_station = {}

    for station, group in df_out.groupby(df_out["station_id"].fillna("UNKNOWN").astype(str)):
        max_z = group["max_abs_z"]

        if max_z.notna().any():
            station_max_z = float(max_z.max())
            station_dominant = group.loc[max_z.idxmax(), "dominant_parameter"]
        else:
            station_max_z = None
            station_dominant = None

        per_station[str(station)] = {
            "rows": int(len(group)),
            "excluded_rows": int(group["excluded_flag"].sum()),
            "candidate_rows": int(group["anomaly_candidate_flag"].sum()),
            "final_anomaly_rows": int(group["anomaly_final_flag"].sum()),
            "suspected_rows": int(group["suspected_flag"].sum()),
            "max_abs_z": station_max_z,
            "dominant_parameter": station_dominant,
        }

    return {
        "schema_version": "1.0",
        "phase": 4,
        "module": "anomaly_detection",
        "generated_at": _now_iso(),
        "method": "modified_zscore_median_mad_with_consecutive_rule",
        "formula": "z = 0.6745 * (x - median) / MAD",
        "thresholds": {
            "warning_abs_z": WARNING_ABS_Z,
            "anomaly_abs_z": ANOMALY_ABS_Z,
            "min_consecutive_anomaly_samples": int(min_consecutive),
        },
        "exclusion_policy": {
            "excluded_flags": sorted(EXCLUSION_FLAGS),
            "retained_flags": sorted(RETAINED_FLAGS),
            "note": "SENSOR_RANGE_EXCEEDED dan IRREGULAR_INTERVAL tetap dipakai tetapi dicatat.",
        },
        "row_statistics": {
            "input_rows": total_rows,
            "output_rows": total_rows,
            "excluded_rows": excluded_rows,
            "candidate_rows": candidate_rows,
            "suspected_rows": suspected_rows,
            "final_anomaly_rows": final_anomaly_rows,
        },
        "status_counts": status_counts,
        "per_station": per_station,
        "data_label_used": False,
        "notes": [
            "data_label tidak dipakai sebagai input deteksi anomali.",
            "Nilai sensor asli tidak diubah.",
            "Anomali final membutuhkan minimal beberapa sampel berturut-turut.",
            "Spike tunggal ditandai sebagai candidate/suspected, bukan anomali final.",
        ],
    }


def _sanitize_for_json(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {str(key): _sanitize_for_json(value) for key, value in obj.items()}

    if isinstance(obj, list):
        return [_sanitize_for_json(item) for item in obj]

    if isinstance(obj, tuple):
        return [_sanitize_for_json(item) for item in obj]

    if isinstance(obj, np.ndarray):
        return [_sanitize_for_json(item) for item in obj.tolist()]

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


def save_outputs(
    df_out: pd.DataFrame,
    report: dict[str, Any],
    csv_path: Path,
    json_path: Path,
) -> None:
    csv_path = Path(csv_path)
    json_path = Path(json_path)

    csv_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.parent.mkdir(parents=True, exist_ok=True)

    df_out = _reorder_columns(df_out)
    df_out.to_csv(csv_path, index=False, na_rep="")

    with json_path.open("w", encoding="utf-8") as file:
        json.dump(_sanitize_for_json(report), file, indent=2, ensure_ascii=False)


def main() -> None:
    if not INPUT_CSV.exists():
        raise FileNotFoundError(f"File input tidak ada: {INPUT_CSV}")

    if not BASELINE_JSON.exists():
        raise FileNotFoundError(f"File baseline tidak ada: {BASELINE_JSON}")

    df = pd.read_csv(INPUT_CSV, parse_dates=["timestamp"])

    with BASELINE_JSON.open("r", encoding="utf-8") as file:
        baseline = json.load(file)

    df_out, report = run_anomaly_detection(df, baseline)
    save_outputs(df_out, report, OUTPUT_CSV, OUTPUT_JSON)

    stats = report["row_statistics"]
    status_counts = report["status_counts"]

    print("=======================================================")
    print("  AQUATRACE v0.4.0 -- Phase 4: Anomaly Detection")
    print("=======================================================")
    print(f"  Baris total        : {stats['output_rows']}")
    print(f"  Baris excluded     : {stats['excluded_rows']}")
    print(f"  Candidate          : {stats['candidate_rows']}")
    print(f"  Suspected          : {stats['suspected_rows']}")
    print(f"  Anomali final      : {stats['final_anomaly_rows']}")
    print(f"  Status counts      : {status_counts}")
    print(f"  Output CSV         : {OUTPUT_CSV}")
    print(f"  Output JSON        : {OUTPUT_JSON}")
    print("=======================================================")


if __name__ == "__main__":
    main()