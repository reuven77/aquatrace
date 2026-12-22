"""
AQUATRACE - src/anomaly_detection.py
Deteksi Anomali Multi-Stasiun (S1-S5) & 4 Parameter (TDS, EC, Turbidity, Temperature)
menggunakan Baseline 30 Menit Pertama per Stasiun dan Aturan Danger Line:
  - Normal  : |Z| <= 2
  - Waspada : 2 < |Z| < 3
  - Awas    : |Z| >= 3
"""

from __future__ import annotations

import json
import math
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

import aq_config  # noqa: E402
from aq_config import (  # noqa: E402
    ANOMALY_ABS_Z,
    MIN_CONSECUTIVE,
    PARAMS,
    WARNING_ABS_Z,
)

BASE_REQUIRED_PARAMS = ["tds", "turbidity", "temperature"]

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

    if min_consecutive <= 1:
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


def _status_to_danger_level(status: str) -> str:
    s = str(status).upper()
    if s == "ANOMALI":
        return "AWAS"
    if s in ("WARNING", "ANOMALI_CANDIDATE"):
        return "WASPADA"
    if s == "NORMAL":
        return "NORMAL"
    return s


def _reorder_columns(df: pd.DataFrame) -> pd.DataFrame:
    front_cols = [
        "timestamp",
        "station_id",
        "tds",
        "ec",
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


def _get_station_baseline_parameters(
    baseline: dict[str, Any],
    station_id: str,
    fallback_params: dict[str, Any],
) -> dict[str, Any]:
    by_station = baseline.get("by_station")
    if isinstance(by_station, dict):
        st_info = by_station.get(str(station_id).upper())
        if isinstance(st_info, dict) and st_info.get("status") == "READY":
            st_params = st_info.get("parameters")
            if isinstance(st_params, dict) and st_params:
                return st_params
    return fallback_params


def _ensure_ec_column_if_baseline_has_ec(df: pd.DataFrame, active_params: list[str]) -> pd.DataFrame:
    if "ec" not in active_params or "ec" in df.columns:
        return df
    out = df.copy()
    tds_num = pd.to_numeric(out["tds"], errors="coerce")
    temp_num = pd.to_numeric(out["temperature"], errors="coerce").fillna(25.0)
    ec_vals = (tds_num / aq_config.TDS_FAKTOR) * (1.0 + aq_config.EC_KOEF_SUHU * (temp_num - 25.0))
    out["ec"] = ec_vals.where(tds_num >= 0.0, np.nan).round(3)
    return out


def run_anomaly_detection(
    df: pd.DataFrame,
    baseline: dict[str, Any],
    min_consecutive: int = MIN_CONSECUTIVE,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    required_cols = {"timestamp", "station_id", *BASE_REQUIRED_PARAMS}
    missing_cols = required_cols - set(df.columns)

    if missing_cols:
        raise ValueError(f"Kolom wajib tidak ada: {sorted(missing_cols)}")

    fallback_params = _get_baseline_parameters(baseline)

    for param in BASE_REQUIRED_PARAMS:
        if param not in fallback_params:
            raise ValueError(f"Baseline parameter tidak ada: {param}")

    # Aktifkan parameter ke-4 ('ec') bila tersedia di baseline atau di dataframe
    has_ec_in_baseline = "ec" in fallback_params or any(
        "ec" in (info.get("parameters") or {})
        for info in (baseline.get("by_station") or {}).values()
        if isinstance(info, dict)
    )
    active_params = list(PARAMS) if has_ec_in_baseline else list(BASE_REQUIRED_PARAMS)

    # Guard data commissioning (lewati keseluruhan hanya jika seluruh stasiun commissioning)
    if "quality_flags" in df.columns and len(df) > 0:
        if "station_id" in df.columns:
            all_comm = all(
                (int(grp["quality_flags"].astype(str).str.contains("COMMISSIONING_MODE").sum()) / len(grp)) > 0.5
                for _, grp in df.groupby("station_id")
                if len(grp) > 0
            )
        else:
            n_comm = int(df["quality_flags"].astype(str).str.contains("COMMISSIONING_MODE").sum())
            all_comm = (n_comm / len(df)) > 0.5
    else:
        all_comm = False

    if all_comm:
        msg = "Deteksi anomali dilewati: mayoritas data COMMISSIONING (sensor belum di air). Kalibrasi sensor dulu."
        print(f"\n[DILEWATI] {msg}\n")
        work = _ensure_ec_column_if_baseline_has_ec(df.copy(), active_params)
        for p in active_params:
            work[f"{p}_z"] = float("nan")
            work[f"{p}_status"] = "EXCLUDED"
        work["max_abs_z"] = float("nan")
        work["dominant_parameter"] = None
        work["anomaly_candidate_flag"] = False
        work["anomaly_final_flag"] = False
        work["suspected_flag"] = False
        work["overall_status"] = "EXCLUDED"
        work["danger_level"] = "EXCLUDED"
        work["excluded_flag"] = True
        work = _reorder_columns(work)

        report = {
            "schema_version": "2.0",
            "phase": 4,
            "module": "anomaly_detection",
            "generated_at": _now_iso(),
            "method": "modified_zscore_30min_baseline_danger_line",
            "status": "SKIPPED_COMMISSIONING_MODE",
            "note": msg,
            "thresholds": {
                "normal_max_abs_z": WARNING_ABS_Z,
                "warning_abs_z": WARNING_ABS_Z,
                "anomaly_abs_z": ANOMALY_ABS_Z,
                "min_consecutive_anomaly_samples": int(min_consecutive),
                "danger_line": {
                    "normal": f"|Z| <= {WARNING_ABS_Z}",
                    "waspada": f"{WARNING_ABS_Z} < |Z| < {ANOMALY_ABS_Z}",
                    "awas": f"|Z| >= {ANOMALY_ABS_Z}",
                },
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

    work = _ensure_ec_column_if_baseline_has_ec(df.copy(), active_params)
    work["_original_row"] = range(len(work))
    work["timestamp"] = pd.to_datetime(work["timestamp"], errors="coerce")

    if "quality_flags" not in work.columns:
        work["quality_flags"] = "VALID"

    work = work.sort_values(
        ["station_id", "timestamp"],
        kind="mergesort",
    ).reset_index(drop=True)

    work["_station_key"] = work["station_id"].fillna("UNKNOWN").astype(str).str.upper()

    excluded = work["quality_flags"].apply(_is_excluded)
    work["excluded_flag"] = excluded.astype(bool)

    z_cols = [f"{param}_z" for param in active_params]
    for param in active_params:
        work[f"{param}_z"] = float("nan")
        work[f"{param}_status"] = "NO_DATA"

    # Hitung Modified Z-Score per stasiun memakai baseline 30-menit stasiun tersebut
    for st_key, grp in work.groupby("_station_key", sort=False):
        st_params = _get_station_baseline_parameters(baseline, st_key, fallback_params)
        idx = grp.index

        for param in active_params:
            if param not in st_params:
                continue
            p_base = st_params[param]
            median = _safe_float(p_base.get("median"))
            mad = _effective_mad(p_base.get("mad"), median)

            values = pd.to_numeric(work.loc[idx, param], errors="coerce")
            z = pd.Series(float("nan"), index=idx, dtype="float64")

            if math.isfinite(median):
                mask = (~work.loc[idx, "excluded_flag"]) & values.notna()
                z.loc[mask] = 0.6745 * (values.loc[mask] - median) / mad

            work.loc[idx, f"{param}_z"] = z

    # Klasifikasi Danger Line per parameter:
    #   Normal  : |Z| <= 2
    #   Waspada : 2 < |Z| < 3
    #   Awas    : |Z| >= 3
    for param in active_params:
        z = work[f"{param}_z"]
        finite_z = pd.Series(np.isfinite(z.to_numpy()), index=z.index, dtype=bool)
        abs_z = z.abs()

        status = pd.Series("NORMAL", index=work.index, dtype="object")
        status[~finite_z] = "NO_DATA"

        status[
            (~work["excluded_flag"])
            & finite_z
            & (abs_z > WARNING_ABS_Z)
            & (abs_z < ANOMALY_ABS_Z)
        ] = "WARNING"

        status[
            (~work["excluded_flag"])
            & finite_z
            & (abs_z >= ANOMALY_ABS_Z)
        ] = "ANOMALI_CANDIDATE"

        status[work["excluded_flag"]] = "EXCLUDED"
        work[f"{param}_status"] = status

    work["max_abs_z"] = work[z_cols].abs().max(axis=1, skipna=True)
    work["dominant_parameter"] = work[z_cols].abs().apply(_dominant_parameter, axis=1)

    work["anomaly_candidate_flag"] = (
        (~work["excluded_flag"])
        & work["max_abs_z"].notna()
        & (work["max_abs_z"] >= ANOMALY_ABS_Z)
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
    # Danger Line langsung dari nilai |Z| per baris sesuai diagram:
    #   Normal: |Z| <= 2, Waspada: 2 < |Z| < 3, Awas: |Z| >= 3
    danger = pd.Series("NORMAL", index=work.index, dtype="object")
    danger[work["max_abs_z"].isna() & (~work["excluded_flag"])] = "NO_DATA"
    danger[(~work["excluded_flag"]) & work["max_abs_z"].notna() & (work["max_abs_z"] > WARNING_ABS_Z) & (work["max_abs_z"] < ANOMALY_ABS_Z)] = "WASPADA"
    danger[(~work["excluded_flag"]) & work["max_abs_z"].notna() & (work["max_abs_z"] >= ANOMALY_ABS_Z)] = "AWAS"
    danger[work["excluded_flag"]] = "EXCLUDED"
    work["danger_level"] = danger
    work["suspected_flag"] = work["anomaly_candidate_flag"] & (~work["anomaly_final_flag"])

    work = work.drop(columns=["_station_key"])
    work = work.sort_values("_original_row").reset_index(drop=True)
    work = work.drop(columns=["_original_row"])

    work = _reorder_columns(work)

    report = generate_anomaly_report(
        df_out=work,
        baseline=baseline,
        min_consecutive=min_consecutive,
        active_params=active_params,
    )

    return work, report


def generate_anomaly_report(
    df_out: pd.DataFrame,
    baseline: dict[str, Any],
    min_consecutive: int,
    active_params: list[str] | None = None,
) -> dict[str, Any]:
    params_used = active_params or [p for p in PARAMS if f"{p}_z" in df_out.columns]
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

    for station_id, group in df_out.groupby(df_out["station_id"].fillna("UNKNOWN")):
        peak_z = _safe_float(group["max_abs_z"].max(skipna=True))

        per_station[str(station_id)] = {
            "total_rows": int(len(group)),
            "excluded_rows": int(group["excluded_flag"].sum()),
            "candidate_rows": int(group["anomaly_candidate_flag"].sum()),
            "suspected_rows": int(group["suspected_flag"].sum()),
            "final_anomaly_rows": int(group["anomaly_final_flag"].sum()),
            "max_abs_z": None if not math.isfinite(peak_z) else round(peak_z, 4),
            "status_counts": {
                str(s): int(c)
                for s, c in group["overall_status"].value_counts().items()
            },
        }

    per_parameter = {}
    fallback_params = _get_baseline_parameters(baseline)

    for param in params_used:
        z_col = f"{param}_z"
        status_col = f"{param}_status"
        if z_col not in df_out.columns:
            continue

        abs_z = df_out[z_col].abs()
        peak = _safe_float(abs_z.max(skipna=True))
        p_base = fallback_params.get(param, {})

        per_parameter[param] = {
            "baseline_median": _safe_float(p_base.get("median")),
            "baseline_mad": _safe_float(p_base.get("mad")),
            "effective_mad_used": _effective_mad(p_base.get("mad"), p_base.get("median")),
            "max_abs_z": None if not math.isfinite(peak) else round(peak, 4),
            "status_counts": {
                str(s): int(c)
                for s, c in df_out[status_col].value_counts().items()
            },
        }

    return {
        "schema_version": "2.0",
        "phase": 4,
        "module": "anomaly_detection",
        "generated_at": _now_iso(),
        "method": "modified_zscore_30min_baseline_danger_line",
        "formula": "z = 0.6745 * (x - median_station_30m) / MAD_station_30m",
        "parameters_evaluated": params_used,
        "thresholds": {
            "warning_abs_z": WARNING_ABS_Z,
            "anomaly_abs_z": ANOMALY_ABS_Z,
            "min_consecutive_anomaly_samples": int(min_consecutive),
            "danger_line": {
                "NORMAL": f"|Z| <= {WARNING_ABS_Z}",
                "WASPADA": f"{WARNING_ABS_Z} < |Z| < {ANOMALY_ABS_Z}",
                "AWAS": f"|Z| >= {ANOMALY_ABS_Z}",
            },
        },
        "exclusion_flags": sorted(EXCLUSION_FLAGS),
        "retained_flags": sorted(RETAINED_FLAGS),
        "data_label_used": False,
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
        "per_parameter": per_parameter,
        "notes": [
            "Modified Z-Score dihitung per stasiun memakai baseline 30 menit pertama stasiun tersebut.",
            "Danger line: Normal (|Z| <= 2), Waspada (2 < |Z| < 3), Awas (|Z| >= 3).",
            "4 parameter dievaluasi: tds, ec, turbidity, temperature.",
            "data_label tidak pernah dipakai sebagai input model.",
        ],
    }


def _sanitize_for_json(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {str(k): _sanitize_for_json(v) for k, v in obj.items()}

    if isinstance(obj, list):
        return [_sanitize_for_json(item) for item in obj]

    if isinstance(obj, tuple):
        return [_sanitize_for_json(item) for item in obj]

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

    if isinstance(obj, float):
        return None if not math.isfinite(obj) else obj

    try:
        if pd.isna(obj):
            return None
    except (TypeError, ValueError):
        pass

    return obj


def save_outputs(
    df_out: pd.DataFrame,
    report: dict[str, Any],
    output_csv: Path = OUTPUT_CSV,
    output_json: Path = OUTPUT_JSON,
) -> None:
    output_csv.parent.mkdir(parents=True, exist_ok=True)
    output_json.parent.mkdir(parents=True, exist_ok=True)

    df_out.to_csv(output_csv, index=False, na_rep="")

    clean_report = _sanitize_for_json(report)

    with output_json.open("w", encoding="utf-8") as f:
        json.dump(clean_report, f, indent=2, ensure_ascii=False)


def main() -> None:
    if not INPUT_CSV.exists():
        raise FileNotFoundError(f"File input tidak ditemukan: {INPUT_CSV}")

    if not BASELINE_JSON.exists():
        raise FileNotFoundError(f"File baseline tidak ditemukan: {BASELINE_JSON}")

    df = pd.read_csv(INPUT_CSV, parse_dates=["timestamp"])

    with BASELINE_JSON.open("r", encoding="utf-8") as f:
        baseline = json.load(f)

    df_out, report = run_anomaly_detection(df=df, baseline=baseline)
    save_outputs(df_out=df_out, report=report)

    stats = report["row_statistics"]

    print("=======================================================")
    print("  AQUATRACE v0.5.0 -- Phase 4: 5-Station Danger Line")
    print("=======================================================")
    print(f"  Baris input        : {stats['input_rows']}")
    print(f"  Baris output       : {stats['output_rows']}")
    print(f"  Baris dikecualikan : {stats['excluded_rows']}")
    print(f"  Status Waspada     : {report['status_counts'].get('WARNING', 0)}")
    print(f"  Status Awas        : {stats['final_anomaly_rows']}")
    print(f"  Output CSV         : {OUTPUT_CSV}")
    print(f"  Output JSON        : {OUTPUT_JSON}")
    print("=======================================================")


if __name__ == "__main__":
    main()
