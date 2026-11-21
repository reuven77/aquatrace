"""
AQUATRACE - src/validate_baseline.py
======================================
Modul validasi baseline sintetis terhadap data referensi lapangan Sungai Cisadane
(Ramadhawati et al., 2021, Jurnal Sains dan Teknologi Lingkungan 13(2):76-91).

Modul ini bersifat READ-ONLY dan tidak mengubah alur pipeline.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BASELINE_JSON = ROOT / "data" / "processed" / "baseline.json"
REFERENCE_JSON = ROOT / "data" / "processed" / "reference_baseline_cisadane.json"
REPORT_JSON = ROOT / "data" / "processed" / "baseline_validation_report.json"

NOTE_TDS = (
    "TDS sintetis 180 di atas rentang St2 (0-100) namun masih di bawah baku mutu Kelas II (1000); "
    "opsi: turunkan BASELINE_TDS sintetis ke ~120-150 agar mewakili St2, ATAU pertahankan 180 sebagai "
    "skenario sedikit-tercemar dan dokumentasikan selisihnya."
)


def load_synthetics(path: Path = BASELINE_JSON) -> dict[str, dict[str, float]]:
    """Membaca baseline.json dan mengekstrak median & MAD per parameter."""
    if not path.exists():
        raise FileNotFoundError(f"File baseline sintetis tidak ditemukan: {path}")

    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)

    params = data.get("parameters", data)
    result = {}
    for param in ["tds", "turbidity", "temperature"]:
        pdata = params.get(param, {})
        result[param] = {
            "median": float(pdata.get("median", 0.0)),
            "mad": float(pdata.get("mad", 0.0)),
        }
    return result


def load_reference(path: Path = REFERENCE_JSON) -> dict[str, Any]:
    """Membaca reference_baseline_cisadane.json."""
    if not path.exists():
        raise FileNotFoundError(f"File referensi Cisadane tidak ditemukan: {path}")

    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def classify_value(val: float, ref_range: list[float] | None) -> str:
    """
    Klasifikasi kesesuaian nilai sintetis terhadap rentang referensi:
      SESUAI  : berada di dalam rentang [min, max].
      MELESET : di luar rentang, tapi <= 2x batas terjauh.
      REVISI  : > 2x batas terjauh rentang.
      N/A     : rentang referensi null / tidak tersedia.
    """
    if ref_range is None or len(ref_range) != 2:
        return "N/A"

    low, high = float(ref_range[0]), float(ref_range[1])
    if low <= val <= high:
        return "SESUAI"

    if val > high:
        if val <= 2.0 * high:
            return "MELESET"
        return "REVISI"

    if val < low:
        if low > 0:
            if val >= low / 2.0:
                return "MELESET"
            return "REVISI"
        return "MELESET"

    return "MELESET"


def compare(
    synthetics: dict[str, dict[str, float]], reference: dict[str, Any]
) -> list[dict[str, Any]]:
    """Bandingkan median sintetis terhadap rentang stasiun St2 (acuan utama)."""
    st2 = reference.get("stations", {}).get("St2_Bendung_Pasar_Baru_Tangerang", {})

    ref_ranges = {
        "temperature": st2.get("temperature_c"),
        "turbidity": st2.get("turbidity_ntu"),
        "tds": st2.get("tds_mgl"),
    }

    results = []
    param_order = ["temperature", "turbidity", "tds"]
    for param in param_order:
        s_data = synthetics.get(param, {"median": 0.0, "mad": 0.0})
        med = s_data["median"]
        mad = s_data["mad"]
        r_range = ref_ranges.get(param)
        label = classify_value(med, r_range)

        results.append({
            "parameter": param,
            "synthetic_median": med,
            "synthetic_mad": mad,
            "reference_range_st2": r_range,
            "status": label,
        })
    return results


def print_table(comparison_rows: list[dict[str, Any]]) -> None:
    """Mencetak tabel perbandingan ke konsol."""
    print("=" * 80)
    print("  AQUATRACE -- Validasi Baseline terhadap Data Referensi St2 Cisadane (2021)")
    print("=" * 80)
    header = f"| {'Parameter':<12} | {'Median Sint':<12} | {'MAD Sint':<10} | {'Rentang Paper St2':<20} | {'Status':<8} |"
    print(header)
    print("|" + "-" * 14 + "|" + "-" * 14 + "|" + "-" * 12 + "|" + "-" * 22 + "|" + "-" * 10 + "|")

    for row in comparison_rows:
        ref_str = (
            f"[{row['reference_range_st2'][0]}, {row['reference_range_st2'][1]}]"
            if row["reference_range_st2"]
            else "null (N/A)"
        )
        line = (
            f"| {row['parameter']:<12} | {row['synthetic_median']:<12.2f} | "
            f"{row['synthetic_mad']:<10.2f} | {ref_str:<20} | {row['status']:<8} |"
        )
        print(line)
    print("=" * 80)
    print(f"Catatan Ilmiah:\n  {NOTE_TDS}\n")


def write_report(
    comparison_rows: list[dict[str, Any]],
    output_path: Path = REPORT_JSON,
    reference_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Menyimpan laporan validasi ke file JSON."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "title": "Laporan Validasi Baseline Sintetis vs Paper Ramadhawati et al. (2021)",
        "reference_source": (
            reference_data.get("source") if reference_data else "Ramadhawati et al. (2021)"
        ),
        "primary_reference_station": "St2 Bendung Pasar Baru, Kota Tangerang",
        "comparison_table": comparison_rows,
        "scientific_notes": NOTE_TDS,
    }

    with output_path.open("w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)

    return report


def main() -> int:
    """Entry point CLI untuk validasi baseline."""
    if not BASELINE_JSON.exists():
        print(f"[INFO] File baseline belum ada: {BASELINE_JSON}. Jalankan baseline.py terlebih dahulu.")
        return 0
    if not REFERENCE_JSON.exists():
        print(f"[INFO] File referensi belum ada: {REFERENCE_JSON}.")
        return 0

    try:
        synth = load_synthetics(BASELINE_JSON)
        ref = load_reference(REFERENCE_JSON)
        table = compare(synth, ref)
        print_table(table)
        write_report(table, REPORT_JSON, ref)
        print(f"[SUKSES] Laporan validasi disimpan ke: {REPORT_JSON}")
    except Exception as exc:
        print(f"[ERROR] Gagal memvalidasi baseline: {exc}")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
