"""
AQUATRACE — src/baseline.py
Phase 3: Statistical Baseline (30 Menit Pertama per Stasiun, Median + MAD, 4 Parameter)

Alur sistem terbaru:
- Menghitung baseline secara independen untuk setiap stasiun (S1 s/d S5).
- Menggunakan data valid pada jendela 30 menit pertama (t_awal s/d t_awal + 30 menit)
  sejak masing-masing stasiun mulai mengakuisisi air.
- Mendukung 4 parameter kualitas air: tds, ec, turbidity, temperature.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

_SRC = Path(__file__).resolve().parent
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

import aq_config  # noqa: E402

# ============================================================
# KONFIGURASI
# ============================================================

QF_COMMISSIONING = "COMMISSIONING_MODE"
EXCLUDE_FLAGS = {"MISSING", "INVALID_FORMAT", "PHYSICALLY_INVALID", "DUPLICATE", QF_COMMISSIONING}

NUMERIC_COLUMNS = ["tds", "ec", "turbidity", "temperature"]

# Faktor konsistensi MAD (Leys et al., 2013)
MAD_CONSISTENCY_FACTOR = 1.4826
MAD_EPSILON = 1e-6

DEFAULT_BASELINE_WINDOW_MINUTES = aq_config.BASELINE_WINDOW_MINUTES


# ============================================================
# FUNGSI
# ============================================================

def _ensure_ec(df: pd.DataFrame) -> pd.DataFrame:
    """Pastikan kolom 'ec' tersedia (turunkan dari tds & temperature bila belum ada)."""
    if "ec" in df.columns:
        return df
    out = df.copy()
    if "tds" in out.columns:
        tds_num = pd.to_numeric(out["tds"], errors="coerce")
        temp_num = (
            pd.to_numeric(out["temperature"], errors="coerce").fillna(25.0)
            if "temperature" in out.columns
            else pd.Series(25.0, index=out.index)
        )
        ec_vals = (tds_num / aq_config.TDS_FAKTOR) * (1.0 + aq_config.EC_KOEF_SUHU * (temp_num - 25.0))
        out["ec"] = ec_vals.where(tds_num >= 0.0, np.nan).round(3)
    return out


def load_processed_data(filepath):
    """Membaca CSV hasil preprocessing. Memerlukan kolom quality_flags."""
    if not os.path.exists(filepath):
        raise FileNotFoundError(f"File tidak ditemukan: {filepath}")
    df = pd.read_csv(filepath, parse_dates=["timestamp"])
    if df.empty:
        raise ValueError(f"File kosong: {filepath}")
    if "quality_flags" not in df.columns:
        raise ValueError(
            "Kolom quality_flags tidak ditemukan. "
            "Jalankan src/preprocessing.py terlebih dahulu."
        )
    return _ensure_ec(df)


def filter_valid_rows(df):
    """
    Memfilter baris berdasarkan quality_flags.
    Hanya menggunakan kolom quality_flags — data_label tidak disentuh.
    """
    def _is_excluded(flags_str):
        flags = set(str(flags_str).split("|"))
        return bool(flags & EXCLUDE_FLAGS)

    mask_excl = df["quality_flags"].apply(_is_excluded)
    df_valid = df[~mask_excl].copy()
    df_excluded = df[mask_excl].copy()

    n_sensor_range = int(
        df_valid["quality_flags"].astype(str).str.contains("SENSOR_RANGE_EXCEEDED").sum()
    )
    return df_valid, df_excluded, n_sensor_range


def select_first_window(
    df_valid: pd.DataFrame,
    window_minutes: float | None = DEFAULT_BASELINE_WINDOW_MINUTES,
) -> tuple[pd.DataFrame, str | None, str | None]:
    """
    Ambil baris data valid pada jendela 30 menit pertama [t_min, t_min + window_minutes].
    Return: (df_window, window_start_iso, window_end_iso).
    """
    if df_valid.empty or "timestamp" not in df_valid.columns:
        return df_valid.copy(), None, None

    ts = pd.to_datetime(df_valid["timestamp"], errors="coerce")
    if not ts.notna().any():
        return df_valid.copy(), None, None

    t_start = ts.min()
    if window_minutes is None or window_minutes <= 0:
        t_max = ts.max()
        return df_valid.copy(), str(t_start), str(t_max)

    t_end = t_start + pd.Timedelta(minutes=float(window_minutes))
    mask = ts <= t_end
    sub = df_valid.loc[mask].copy()
    if len(sub) < 3 and len(df_valid) > len(sub):
        sub = df_valid.assign(_ts=ts).sort_values("_ts").drop(columns=["_ts"]).head(min(3, len(df_valid))).copy()
    elif sub.empty:
        sub = df_valid.head(1).copy()
    return sub, str(t_start), str(t_end)


def compute_median_mad(series):
    """
    Hitung median dan MAD dari sebuah Series numerik.

    Fallback jika MAD = 0:
      1. std * MAD_CONSISTENCY_FACTOR
      2. MAD_EPSILON (jika std juga 0)
    """
    values = pd.to_numeric(series, errors="coerce").dropna().values

    if len(values) == 0:
        return None, None, False, "no data"

    med = float(np.median(values))
    mad = float(np.median(np.abs(values - med)))

    fallback_used = False
    fallback_desc = None

    if mad == 0.0:
        fallback_used = True
        std_val = float(np.std(values, ddof=1)) if len(values) > 1 else 0.0
        if std_val > 0.0:
            mad = std_val * MAD_CONSISTENCY_FACTOR
            fallback_desc = (
                f"MAD=0; fallback = std({std_val:.6f}) * {MAD_CONSISTENCY_FACTOR} = {mad:.6f}"
            )
        else:
            mad = MAD_EPSILON
            fallback_desc = f"MAD=0 dan std=0; fallback = epsilon = {MAD_EPSILON}"

    return med, mad, fallback_used, fallback_desc


def compute_baseline(df_valid):
    """Hitung median dan MAD untuk setiap kolom numerik (tds, ec, turbidity, temperature)."""
    df_work = _ensure_ec(df_valid)
    parameters = {}
    for col in NUMERIC_COLUMNS:
        if col not in df_work.columns:
            continue
        med, mad, fallback_used, fallback_desc = compute_median_mad(df_work[col])
        entry = {
            "n_rows_used": int(pd.to_numeric(df_work[col], errors="coerce").dropna().count()),
            "median": round(med, 6) if med is not None else None,
            "mad": round(mad, 6) if mad is not None else None,
            "mad_non_negative": bool(mad >= 0) if mad is not None else None,
            "mad_fallback_used": fallback_used,
        }
        if fallback_used and fallback_desc:
            entry["mad_fallback_description"] = fallback_desc
        parameters[col] = entry
    return parameters


def compute_baseline_by_station(
    df_valid: pd.DataFrame,
    window_minutes: float | None = DEFAULT_BASELINE_WINDOW_MINUTES,
) -> dict[str, dict]:
    """
    Hitung baseline (Median + MAD) dari 30 menit pertama secara terpisah
    untuk masing-masing dari 5 stasiun (S1-S5).
    """
    df_work = _ensure_ec(df_valid)
    by_station: dict[str, dict] = {}

    present_stations = []
    if "station_id" in df_work.columns and not df_work.empty:
        present_stations = [
            str(s).upper() for s in df_work["station_id"].dropna().unique().tolist()
        ]

    all_station_ids = list(aq_config.STATIONS_ORDER)
    for s in present_stations:
        if s not in all_station_ids:
            all_station_ids.append(s)

    for st in all_station_ids:
        if "station_id" in df_work.columns:
            st_df = df_work[df_work["station_id"].astype(str).str.upper() == st].copy()
        else:
            st_df = df_work.copy() if st == "S1" else df_work.iloc[0:0].copy()

        if st_df.empty:
            by_station[st] = {
                "station_id": st,
                "status": "NO_DATA",
                "baseline_window_minutes": window_minutes,
                "n_rows_valid_total": 0,
                "n_rows_window_used": 0,
                "window_start": None,
                "window_end": None,
                "parameters": {},
                "diurnal_temperature_median": {},
            }
            continue

        st_window, w_start, w_end = select_first_window(st_df, window_minutes=window_minutes)
        st_params = compute_baseline(st_window)
        by_station[st] = {
            "station_id": st,
            "status": "READY",
            "baseline_window_minutes": window_minutes,
            "n_rows_valid_total": int(len(st_df)),
            "n_rows_window_used": int(len(st_window)),
            "window_start": w_start,
            "window_end": w_end,
            "parameters": st_params,
            "diurnal_temperature_median": compute_diurnal_temperature(st_df),
        }

    return by_station


def compute_diurnal_temperature(df_valid, min_samples=6):
    """
    Median suhu per jam (0-23) untuk meredam variasi harian normal.
    """
    if "timestamp" not in df_valid.columns or "temperature" not in df_valid.columns:
        return {}
    ts = pd.to_datetime(df_valid["timestamp"], errors="coerce")
    temp = pd.to_numeric(df_valid["temperature"], errors="coerce")
    tmp = pd.DataFrame({"hour": ts.dt.hour, "temperature": temp}).dropna()
    out = {}
    for hour, grp in tmp.groupby("hour"):
        if len(grp) >= min_samples:
            out[str(int(hour))] = round(float(np.median(grp["temperature"].values)), 6)
    return out


def save_baseline(result, output_path):
    """Tulis dict hasil ke file JSON."""
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)


def run_baseline(
    input_path,
    output_path,
    window_minutes: float | None = DEFAULT_BASELINE_WINDOW_MINUTES,
):
    """Fungsi utama: load -> filter -> baseline 30 menit pertama per stasiun -> simpan."""
    print("=" * 60)
    print("  AQUATRACE v0.4.0 -- Phase 3: Multi-Station 30-Min Baseline")
    print("=" * 60)

    df = load_processed_data(input_path)

    # Guard data commissioning: tolak hanya jika seluruh stasiun yang memiliki data didominasi commissioning
    if "station_id" in df.columns and len(df) > 0:
        st_comm_all = True
        for _, grp in df.groupby("station_id"):
            n_c = int(grp["quality_flags"].astype(str).str.contains("COMMISSIONING_MODE").sum())
            if len(grp) > 0 and (n_c / len(grp)) <= 0.5:
                st_comm_all = False
                break
    else:
        n_comm = int(df["quality_flags"].astype(str).str.contains("COMMISSIONING_MODE").sum())
        st_comm_all = len(df) > 0 and (n_comm / len(df)) > 0.5

    if st_comm_all:
        msg = "Baseline tidak dapat dihitung: mayoritas data COMMISSIONING (sensor belum di air). Kalibrasi sensor dulu."
        print(f"\n[DITOLAK] {msg}\n")
        raise ValueError(msg)

    df_valid, df_excluded, n_sensor_range = filter_valid_rows(df)
    by_station = compute_baseline_by_station(df_valid, window_minutes=window_minutes)

    # Pilih parameter referensi utama (S1 jika READY, atau gabungan jendela 30m stasiun READY)
    ready_stations = [st for st, info in by_station.items() if info.get("status") == "READY"]
    if "S1" in by_station and by_station["S1"].get("status") == "READY":
        primary_parameters = by_station["S1"]["parameters"]
    elif ready_stations:
        primary_parameters = by_station[ready_stations[0]]["parameters"]
    else:
        primary_parameters = compute_baseline(df_valid)

    total_window_rows = sum(info.get("n_rows_window_used", 0) for info in by_station.values())

    result = {
        "schema_version": "2.0",
        "phase": "Phase 3 -- Multi-Station 30-Minute Statistical Baseline",
        "method": "First 30 Minutes per Station: Median + Median Absolute Deviation (MAD)",
        "baseline_window_minutes": window_minutes,
        "computed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "data_source": str(input_path),
        "stations_ready": ready_stations,
        "stations_no_data": [st for st, info in by_station.items() if info.get("status") != "READY"],
        "exclusion_policy": {
            "excluded_flags": sorted(EXCLUDE_FLAGS),
            "sensor_range_note": (
                "Baris dengan SENSOR_RANGE_EXCEEDED TETAP dipakai karena nilai tersebut "
                "secara fisika mungkin terjadi."
            ),
            "data_label_used": False,
            "data_label_note": (
                "Kolom data_label tidak digunakan sebagai input. "
                "Baseline dihitung murni dari 30 menit pertama nilai sensor valid per stasiun."
            ),
        },
        "row_statistics": {
            "n_rows_total": int(len(df)),
            "n_rows_used": int(len(df_valid)),
            "n_rows_baseline_window_used": int(total_window_rows),
            "n_rows_excluded": int(len(df_excluded)),
            "n_rows_sensor_range_included": n_sensor_range,
        },
        "parameters": primary_parameters,
        "by_station": by_station,
        "diurnal_temperature_median": compute_diurnal_temperature(df_valid),
        "diurnal_note": (
            "Median suhu per jam (hanya jam dengan >=6 sampel). Dipakai nowcasting "
            "sebagai acuan suhu agar siklus harian normal tidak dianggap dampak."
        ),
    }

    save_baseline(result, str(output_path))

    print(f"  Baris total          : {result['row_statistics']['n_rows_total']}")
    print(f"  Baris valid dipakai  : {result['row_statistics']['n_rows_used']}")
    print(f"  Baris jendela 30m    : {result['row_statistics']['n_rows_baseline_window_used']}")
    print(f"  Stasiun READY        : {', '.join(ready_stations) or '-'}")
    print()
    for st in ready_stations:
        info = by_station[st]
        print(f"  [{st}] jendela 30m: {info['n_rows_window_used']} baris ({info['window_start']} -> {info['window_end']})")
        for col, stats in info["parameters"].items():
            note = " [FALLBACK]" if stats["mad_fallback_used"] else ""
            med_s = f"{stats['median']:.4f}" if stats["median"] is not None else "None"
            mad_s = f"{stats['mad']:.4f}" if stats["mad"] is not None else "None"
            print(f"    {col:<12}: median={med_s}  MAD={mad_s}{note}")
    print()
    print(f"  Output -> {output_path}")
    print("=" * 60)
    return result


if __name__ == "__main__":
    _src = os.path.dirname(os.path.abspath(__file__))
    _root = os.path.dirname(_src)
    _input = os.path.join(_root, "data", "processed", "water_quality_processed.csv")
    _output = os.path.join(_root, "data", "processed", "baseline.json")
    run_baseline(_input, _output)
