"""
AQUATRACE — src/baseline.py
Phase 3: Statistical Baseline (Median + MAD)
"""

import pandas as pd
import numpy as np
import json
import os
from datetime import datetime

# ============================================================
# KONFIGURASI
# ============================================================

# Baris dengan flag berikut dikecualikan dari perhitungan baseline.
# SENSOR_RANGE_EXCEEDED TIDAK dikecualikan — lihat catatan di output JSON.
QF_COMMISSIONING = "COMMISSIONING_MODE"
EXCLUDE_FLAGS = {"MISSING", "INVALID_FORMAT", "PHYSICALLY_INVALID", "DUPLICATE", QF_COMMISSIONING}

NUMERIC_COLUMNS = ["tds", "turbidity", "temperature"]

# Faktor konsistensi MAD: membuat MAD ekuivalen dengan std untuk distribusi normal.
# Referensi: Leys et al. (2013), J. Exp. Social Psych., doi:10.1016/j.jesp.2013.03.013
MAD_CONSISTENCY_FACTOR = 1.4826

# Fallback terakhir jika MAD = 0 DAN std = 0 (semua nilai identik)
MAD_EPSILON = 1e-6


# ============================================================
# FUNGSI
# ============================================================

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
    return df


def filter_valid_rows(df):
    """
    Memfilter baris berdasarkan quality_flags.
    Hanya menggunakan kolom quality_flags — data_label tidak disentuh.

    Return:
        df_valid    : baris yang dipakai untuk baseline
        df_excluded : baris yang dikecualikan
        n_sensor_range : jumlah baris SENSOR_RANGE_EXCEEDED yang tetap dipakai
    """
    def _is_excluded(flags_str):
        flags = set(str(flags_str).split("|"))
        return bool(flags & EXCLUDE_FLAGS)

    mask_excl  = df["quality_flags"].apply(_is_excluded)
    df_valid   = df[~mask_excl].copy()
    df_excluded = df[mask_excl].copy()

    n_sensor_range = int(
        df_valid["quality_flags"].str.contains("SENSOR_RANGE_EXCEEDED").sum()
    )
    return df_valid, df_excluded, n_sensor_range


def compute_median_mad(series):
    """
    Hitung median dan MAD dari sebuah Series numerik.

    Fallback jika MAD = 0:
      1. std * MAD_CONSISTENCY_FACTOR  (ekuivalen MAD untuk distribusi normal)
      2. MAD_EPSILON                   (jika std juga 0)

    Return: (median, mad, fallback_used, fallback_description)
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
    """Hitung median dan MAD untuk setiap kolom numerik."""
    parameters = {}
    for col in NUMERIC_COLUMNS:
        if col not in df_valid.columns:
            continue
        med, mad, fallback_used, fallback_desc = compute_median_mad(df_valid[col])
        entry = {
            "n_rows_used": int(df_valid[col].dropna().count()),
            "median": round(med, 6) if med is not None else None,
            "mad": round(mad, 6) if mad is not None else None,
            "mad_non_negative": bool(mad >= 0) if mad is not None else None,
            "mad_fallback_used": fallback_used,
        }
        if fallback_used and fallback_desc:
            entry["mad_fallback_description"] = fallback_desc
        parameters[col] = entry
    return parameters


def compute_diurnal_temperature(df_valid, min_samples=6):
    """
    Median suhu per jam (0-23) untuk meredam variasi harian normal.
    Hanya jam dengan >= min_samples sampel yang disimpan; sisanya memakai
    median global saat dipakai (fallback). Return dict {"0": median, ...}.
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


def run_baseline(input_path, output_path):
    """Fungsi utama: load → filter → hitung → simpan."""
    print("=" * 55)
    print("  AQUATRACE v0.3.0 -- Phase 3: Statistical Baseline")
    print("=" * 55)

    df = load_processed_data(input_path)

    # Guard data commissioning (sensor belum di air)
    n_comm = int(df["quality_flags"].astype(str).str.contains("COMMISSIONING_MODE").sum())
    if len(df) > 0 and (n_comm / len(df)) > 0.5:
        msg = "Baseline tidak dapat dihitung: mayoritas data COMMISSIONING (sensor belum di air). Kalibrasi sensor dulu."
        print(f"\n[DITOLAK] {msg}\n")
        raise ValueError(msg)

    df_valid, df_excluded, n_sensor_range = filter_valid_rows(df)
    parameters = compute_baseline(df_valid)

    result = {
        "schema_version": "1.0",
        "phase": "Phase 3 -- Statistical Baseline",
        "method": "Median + Median Absolute Deviation (MAD)",
        "computed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "data_source": input_path,
        "exclusion_policy": {
            "excluded_flags": sorted(EXCLUDE_FLAGS),
            "sensor_range_note": (
                "Baris dengan SENSOR_RANGE_EXCEEDED TETAP dipakai karena nilai tersebut "
                "secara fisika mungkin terjadi. Namun hasilnya bersifat PROVISIONAL "
                "selama batas sensor belum dikalibrasi."
            ),
            "data_label_used": False,
            "data_label_note": (
                "Kolom data_label tidak digunakan sebagai input. "
                "Baseline dihitung murni dari nilai sensor dan quality_flags."
            ),
        },
        "row_statistics": {
            "n_rows_total": int(len(df)),
            "n_rows_used": int(len(df_valid)),
            "n_rows_excluded": int(len(df_excluded)),
            "n_rows_sensor_range_included": n_sensor_range,
        },
        "parameters": parameters,
        "diurnal_temperature_median": compute_diurnal_temperature(df_valid),
        "diurnal_note": (
            "Median suhu per jam (hanya jam dengan >=6 sampel). Dipakai nowcasting "
            "sebagai acuan suhu agar siklus harian normal tidak dianggap dampak."
        ),
    }

    save_baseline(result, output_path)

    print(f"  Baris total      : {result['row_statistics']['n_rows_total']}")
    print(f"  Baris dipakai    : {result['row_statistics']['n_rows_used']}")
    print(f"  Baris dikecualikan: {result['row_statistics']['n_rows_excluded']}")
    print()
    for col, stats in parameters.items():
        note = " [FALLBACK]" if stats["mad_fallback_used"] else ""
        print(f"  {col:<12}: median={stats['median']:.4f}  MAD={stats['mad']:.4f}{note}")
    print()
    print(f"  Output -> {output_path}")
    print("=" * 55)
    return result


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":
    _src    = os.path.dirname(os.path.abspath(__file__))
    _root   = os.path.dirname(_src)
    _input  = os.path.join(_root, "data", "processed", "water_quality_processed.csv")
    _output = os.path.join(_root, "data", "processed", "baseline.json")
    run_baseline(_input, _output)
