from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]

INPUT_CSV = ROOT / "data" / "processed" / "anomaly_detected.csv"
BASELINE_JSON = ROOT / "data" / "processed" / "baseline.json"
OUTPUT_CSV = ROOT / "data" / "processed" / "all_stations_processed.csv"
OUTPUT_CONFIG_JSON = ROOT / "data" / "processed" / "virtual_station_config.json"

PARAMS = ["tds", "turbidity", "temperature"]
GPS_LAT_COL = "station_gps_lat"
GPS_LON_COL = "station_gps_lon"

import aq_config  # noqa: E402
STATION_CONFIG = aq_config.build_station_config()  # lag diturunkan dari FLOW_VELOCITY_M_S (ASUMSI)

from aq_config import STATIONS_ORDER  # noqa: E402

NOISE_SIGMA = 0.5
RANDOM_SEED_BASE = 42

from aq_config import WARNING_ABS_Z, ANOMALY_ABS_Z, MIN_CONSECUTIVE  # noqa: E402

EXCLUSION_FLAGS = {
    "MISSING",
    "INVALID_FORMAT",
    "PHYSICALLY_INVALID",
    "DUPLICATE",
}

FRONT_COLS = [
    "station_gps_lat",
    "station_gps_lon",
    "timestamp",
    "station_id",
    "station_type",
    "tds",
    "turbidity",
    "temperature",
    "data_label",
    "quality_flags",
    "tds_z",
    "turbidity_z",
    "temperature_z",
    "tds_status",
    "turbidity_status",
    "temperature_status",
    "max_abs_z",
    "dominant_parameter",
    "anomaly_candidate_flag",
    "anomaly_final_flag",
    "suspected_flag",
    "overall_status",
    "excluded_flag",
    "virtual_origin_station",
    "lag_samples",
    "attenuation_factor",
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stable_seed(station_id: str) -> int:
    value = 0
    for ch in station_id:
        value = (value * 131 + ord(ch)) % 1000003
    return RANDOM_SEED_BASE + (value % 10000)


def _safe_float(value: Any) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return float("nan")
    if math.isfinite(out):
        return out
    return float("nan")


def _effective_mad(mad: Any, median: Any) -> float:
    mad_value = _safe_float(mad)
    if math.isfinite(mad_value) and mad_value > 0:
        return mad_value
    median_value = _safe_float(median)
    if not math.isfinite(median_value):
        median_value = 0.0
    return max(abs(median_value) * 1e-6, 1e-6)


def _flag_tokens(flags: Any) -> set[str]:
    if pd.isna(flags):
        return {"VALID"}
    text = str(flags).upper().replace(",", " ").replace(";", " ").replace("|", " ")
    tokens = {t.strip() for t in text.split() if t.strip()}
    return tokens or {"VALID"}


def _is_excluded(flags: Any) -> bool:
    return bool(_flag_tokens(flags) & EXCLUSION_FLAGS)


def _classify_status(z: float) -> str:
    if not math.isfinite(z):
        return "NO_DATA"
    az = abs(z)
    if az > ANOMALY_ABS_Z:
        return "ANOMALI_CANDIDATE"
    if az > WARNING_ABS_Z:
        return "WARNING"
    return "NORMAL"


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


def _dominant(row: pd.Series) -> str | None:
    abs_row = row.abs()
    abs_row = abs_row[abs_row.notna()]
    if abs_row.empty:
        return None
    best = str(abs_row.idxmax())
    return best[:-2] if best.endswith("_z") else best


def _reorder(df: pd.DataFrame) -> pd.DataFrame:
    ordered = [c for c in FRONT_COLS if c in df.columns]
    remaining = [c for c in df.columns if c not in ordered]
    return df[ordered + remaining]


def _recalculate_z_and_status(
    df: pd.DataFrame,
    baseline_params: dict[str, Any],
) -> pd.DataFrame:
    df = df.copy()

    if "quality_flags" not in df.columns:
        df["quality_flags"] = "VALID"

    df["excluded_flag"] = df["quality_flags"].apply(_is_excluded)

    z_cols = []
    for param in PARAMS:
        bp = baseline_params[param]
        median = _safe_float(bp.get("median"))
        mad = _effective_mad(bp.get("mad"), median)
        values = pd.to_numeric(df[param], errors="coerce")

        z = pd.Series(float("nan"), index=df.index, dtype="float64")
        if math.isfinite(median):
            mask = (~df["excluded_flag"]) & values.notna()
            z.loc[mask] = 0.6745 * (values.loc[mask] - median) / mad

        z_col = f"{param}_z"
        status_col = f"{param}_status"
        df[z_col] = z
        z_cols.append(z_col)

        df[status_col] = z.apply(_classify_status)
        df.loc[df["excluded_flag"], status_col] = "EXCLUDED"

    df["max_abs_z"] = df[z_cols].abs().max(axis=1, skipna=True)
    df["dominant_parameter"] = df[z_cols].abs().apply(_dominant, axis=1)

    df["anomaly_candidate_flag"] = (
        (~df["excluded_flag"])
        & df["max_abs_z"].notna()
        & (df["max_abs_z"] > ANOMALY_ABS_Z)
    )

    df["anomaly_final_flag"] = False
    for _, grp in df.groupby("station_id", sort=False):
        cand = grp["anomaly_candidate_flag"].astype(bool).tolist()
        final = _mark_consecutive(cand, MIN_CONSECUTIVE)
        df.loc[grp.index, "anomaly_final_flag"] = final

    overall = pd.Series("NORMAL", index=df.index, dtype="object")
    overall[df["max_abs_z"].isna() & (~df["excluded_flag"])] = "NO_DATA"
    overall[(~df["excluded_flag"]) & df["max_abs_z"].notna() & (df["max_abs_z"] > WARNING_ABS_Z)] = "WARNING"
    overall[df["anomaly_candidate_flag"]] = "WARNING"
    overall[df["anomaly_final_flag"]] = "ANOMALI"
    overall[df["excluded_flag"]] = "EXCLUDED"
    df["overall_status"] = overall

    df["suspected_flag"] = df["anomaly_candidate_flag"] & (~df["anomaly_final_flag"])

    return df


def create_virtual_station(
    s1_df: pd.DataFrame,
    station_id: str,
    config: dict[str, Any],
    baseline_params: dict[str, Any],
    seed: int,
) -> pd.DataFrame:
    lag = int(config["lag"])
    att = float(config["attenuation"])
    disp_win = int(config["dispersion_window"])
    stype = str(config["type"])

    v = s1_df.copy()
    v["station_id"] = station_id
    v["station_type"] = stype
    v["virtual_origin_station"] = "S1"
    v["lag_samples"] = lag
    v["attenuation_factor"] = att

    # Stasiun virtual tidak memiliki GPS fisik -> kosongkan kolom GPS.
    for col in (GPS_LAT_COL, GPS_LON_COL):
        v[col] = None
    rng = np.random.RandomState(seed)

    for param in PARAMS:
        median = _safe_float(baseline_params[param].get("median"))
        if not math.isfinite(median):
            median = 0.0

        original = pd.to_numeric(v[param], errors="coerce").values.copy()

        shifted = np.full_like(original, median, dtype="float64")
        if lag > 0:
            shifted[lag:] = original[:-lag]
        else:
            shifted[:] = original[:]

        dev = shifted - median
        attenuated = median + dev * att

        if disp_win > 1:
            attenuated = pd.Series(attenuated).rolling(
                window=disp_win, min_periods=1, center=True
            ).mean().values

        noise = rng.normal(0, NOISE_SIGMA, size=len(attenuated))
        attenuated = attenuated + noise

        if param in ("tds", "turbidity"):
            attenuated = np.maximum(attenuated, 0.0)

        v[param] = attenuated

    if lag > 0:
        pad_mask = np.zeros(len(v), dtype=bool)
        pad_mask[:lag] = True
        existing_flags = v["quality_flags"].astype(str).tolist()
        new_flags = []
        for i, fl in enumerate(existing_flags):
            if pad_mask[i]:
                fl = fl + ";VIRTUAL_PADDED" if fl and fl != "VALID" else "VIRTUAL_PADDED"
            new_flags.append(fl)
        v["quality_flags"] = new_flags

    v = _recalculate_z_and_status(v, baseline_params)

    return v


def run_virtual_stations(
    s1_df: pd.DataFrame,
    baseline: dict[str, Any],
) -> pd.DataFrame:
    baseline_params = baseline.get("parameters", baseline)
    if not isinstance(baseline_params, dict):
        raise ValueError("baseline.json tidak memiliki struktur parameters yang valid.")

    for param in PARAMS:
        if param not in baseline_params:
            raise ValueError(f"Baseline parameter tidak ada: {param}")

    s1 = s1_df.copy()
    s1["station_type"] = "physical"
    s1["virtual_origin_station"] = "S1"
    s1["lag_samples"] = 0
    s1["attenuation_factor"] = 1.00

    s1 = _recalculate_z_and_status(s1, baseline_params)

    frames = [s1]

    for st in STATIONS_ORDER[1:]:
        cfg = STATION_CONFIG[st]
        seed = _stable_seed(st)
        vdf = create_virtual_station(s1, st, cfg, baseline_params, seed)
        frames.append(vdf)

    all_df = pd.concat(frames, ignore_index=True)
    all_df["timestamp"] = pd.to_datetime(all_df["timestamp"], errors="coerce")
    all_df = all_df.sort_values(["timestamp", "station_id"], kind="mergesort").reset_index(drop=True)
    all_df = _reorder(all_df)

    return all_df


def build_config_report() -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "phase": 6,
        "module": "virtual_stations",
        "generated_at": _now_iso(),
        "stations_order": STATIONS_ORDER,
        "station_config": {
            st: {
                "lag_samples": cfg["lag"],
                "attenuation": cfg["attenuation"],
                "dispersion_window": cfg["dispersion_window"],
                "type": cfg["type"],
            }
            for st, cfg in STATION_CONFIG.items()
        },
        "noise_sigma": NOISE_SIGMA,
        "random_seed_base": RANDOM_SEED_BASE,
        "data_origin": "SIMULATED (S2-S5 diturunkan dari S1; bukan pengukuran)",
        "simulation_assumptions": {
            "assumed_flow_velocity_m_per_s": aq_config.FLOW_VELOCITY_M_S,
            "sampling_interval_min": aq_config.SAMPLING_INTERVAL_MIN,
            "chainage_km": aq_config.CHAINAGE_KM,
            "lag_rule": "lag_samples = round(chainage_m / (velocity * interval_s))",
            "caution": (
                "Kecepatan rambat yang nanti diestimasi pipeline dari stasiun virtual "
                "hanya mengembalikan asumsi ini (uji konsistensi), BUKAN validasi lapangan."
            ),
        },
        "data_label_used": False,
        "notes": [
            "S1 adalah stasiun fisik, tidak diubah.",
            "S2-S5 adalah stasiun virtual dari S1.",
            "Virtual station menerapkan delay, atenuasi, dispersi, dan noise kecil.",
            "Hasil reproducible dengan seed tetap.",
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


def save_outputs(all_df: pd.DataFrame, config_report: dict[str, Any]) -> None:
    OUTPUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_CONFIG_JSON.parent.mkdir(parents=True, exist_ok=True)

    all_df.to_csv(OUTPUT_CSV, index=False, na_rep="")

    with OUTPUT_CONFIG_JSON.open("w", encoding="utf-8") as f:
        json.dump(_sanitize(config_report), f, indent=2, ensure_ascii=False)

def run_virtual_stations_from_any(
    input_df: pd.DataFrame,
    baseline: dict[str, Any],
) -> pd.DataFrame:
    baseline_params = baseline.get("parameters", baseline)
    if not isinstance(baseline_params, dict):
        raise ValueError("baseline.json tidak memiliki struktur parameters yang valid.")

    for param in PARAMS:
        if param not in baseline_params:
            raise ValueError(f"Baseline parameter tidak ada: {param}")

    work = input_df.copy()
    work["station_id"] = work["station_id"].astype(str).str.upper()

    existing_stations = set(work["station_id"].unique())

    if "S1" not in existing_stations:
        raise ValueError("Stasiun S1 tidak ditemukan pada input anomaly_detected.csv.")

    s1_df = work[work["station_id"] == "S1"].copy()

    s1 = s1_df.copy()
    s1["station_type"] = "physical"
    s1["virtual_origin_station"] = "S1"
    s1["lag_samples"] = 0
    s1["attenuation_factor"] = 1.00

    s1 = _recalculate_z_and_status(s1, baseline_params)

    frames = [s1]

    for st in STATIONS_ORDER[1:]:
        if st in existing_stations:
            provided = work[work["station_id"] == st].copy()

            provided["station_id"] = st
            provided["station_type"] = "virtual"
            provided["virtual_origin_station"] = "SCENARIO"
            provided["lag_samples"] = int(STATION_CONFIG[st]["lag"])
            provided["attenuation_factor"] = float(STATION_CONFIG[st]["attenuation"])

            provided = _recalculate_z_and_status(provided, baseline_params)

            frames.append(provided)
        else:
            cfg = STATION_CONFIG[st]
            seed = _stable_seed(st)
            virtual_df = create_virtual_station(s1, st, cfg, baseline_params, seed)
            frames.append(virtual_df)

    all_df = pd.concat(frames, ignore_index=True)
    all_df["timestamp"] = pd.to_datetime(all_df["timestamp"], errors="coerce")
    all_df = all_df.sort_values(
        ["timestamp", "station_id"],
        kind="mergesort",
    ).reset_index(drop=True)
    all_df = _reorder(all_df)

    return all_df

def main() -> None:
    if not INPUT_CSV.exists():
        raise FileNotFoundError(f"File input tidak ada: {INPUT_CSV}")
    if not BASELINE_JSON.exists():
        raise FileNotFoundError(f"File baseline tidak ada: {BASELINE_JSON}")

    df = pd.read_csv(INPUT_CSV, parse_dates=["timestamp"])

    with BASELINE_JSON.open("r", encoding="utf-8") as f:
        baseline = json.load(f)

    all_df = run_virtual_stations_from_any(df, baseline)
    config_report = build_config_report()
    save_outputs(all_df, config_report)

    counts = all_df.groupby("station_id").size().to_dict()
    total = len(all_df)

    print("=======================================================")
    print("  AQUATRACE v0.6.1 -- Phase 6: Virtual / Scenario Stations")
    print("=======================================================")
    print(f"  Total baris        : {total}")
    for st in STATIONS_ORDER:
        print(f"  {st}               : {counts.get(st, 0)} baris")
    print(f"  Output CSV         : {OUTPUT_CSV}")
    print(f"  Output Config      : {OUTPUT_CONFIG_JSON}")
    print("=======================================================")

    for st in STATIONS_ORDER:
        sub = all_df[all_df["station_id"] == st]
        if sub["max_abs_z"].notna().any():
            peak_idx = sub["max_abs_z"].idxmax()
            peak_time = sub.loc[peak_idx, "timestamp"]
            peak_z = sub.loc[peak_idx, "max_abs_z"]
            peak_dom = sub.loc[peak_idx, "dominant_parameter"]
            anomaly_count = int(sub["anomaly_final_flag"].sum())
            print(
                f"  {st} peak: z={peak_z:.2f}  time={peak_time}  "
                f"dom={peak_dom}  anomaly_rows={anomaly_count}"
            )
        else:
            print(f"  {st} peak: tidak ada data z")

if __name__ == "__main__":
    main()