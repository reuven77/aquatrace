"""
AQUATRACE - src/run_pipeline.py
Menjalankan seluruh pipeline Phase 2-10 dengan SATU perintah.

Cara pakai (PowerShell, dari folder proyek):
    .\\.venv\\Scripts\\python.exe src\\run_pipeline.py
    .\\.venv\\Scripts\\python.exe src\\run_pipeline.py --input data\\sample\\water_quality_sample_scn1_hulu_s1.csv
    .\\.venv\\Scripts\\python.exe src\\run_pipeline.py --with-extras      # + downstream_impact + evaluation

Urutan (mengikuti ketergantungan file input/output tiap modul):
    preprocessing -> baseline -> anomaly_detection -> virtual_stations ->
    event_segmentation -> nowcasting -> source_reach -> source_point ->
    uncertainty -> export_json
Data mentah tidak diubah. Hasil ditulis ke data/processed dan output/dashboard.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
DEFAULT_INPUT = ROOT / "data" / "sample" / "water_quality_sample.csv"

STEPS = [
    ("baseline", "baseline.py"),
    ("anomaly_detection", "anomaly_detection.py"),
    ("virtual_stations", "virtual_stations.py"),
    ("event_segmentation", "event_segmentation.py"),
    ("nowcasting", "nowcasting.py"),
    ("source_reach", "source_reach.py"),
    ("source_point", "source_point.py"),
    ("uncertainty", "uncertainty.py"),
    ("export_json", "export_json.py"),
]
EXTRA_STEPS = [
    ("downstream_impact", "downstream_impact.py"),
    ("evaluation", "evaluation.py"),
]


def run_preprocessing_step(input_csv: Path) -> None:
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))
    import preprocessing  # noqa: WPS433 (impor sengaja di sini)

    output_dir = ROOT / "data" / "processed"
    preprocessing.run_preprocessing(str(input_csv), str(output_dir))


def run_script(filename: str) -> int:
    proc = subprocess.run([sys.executable, str(SRC / filename)], cwd=str(ROOT))
    return proc.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Jalankan pipeline AQUATRACE")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT, help="CSV mentah/sampel")
    parser.add_argument("--with-extras", action="store_true", help="jalankan downstream_impact & evaluation")
    args = parser.parse_args(argv)

    input_csv = args.input if args.input.is_absolute() else (ROOT / args.input)
    if not input_csv.exists():
        print(f"[GAGAL] File input tidak ditemukan: {input_csv}")
        return 2

    print(f"AQUATRACE pipeline | input = {input_csv}")
    timings: list[tuple[str, float]] = []

    t0 = time.time()
    try:
        run_preprocessing_step(input_csv)
    except Exception as exc:  # noqa: BLE001
        print(f"[GAGAL] preprocessing: {exc}")
        return 1
    timings.append(("preprocessing", time.time() - t0))

    steps = STEPS + (EXTRA_STEPS if args.with_extras else [])
    for name, filename in steps:
        t0 = time.time()
        code = run_script(filename)
        timings.append((name, time.time() - t0))
        if code != 0:
            print(f"[GAGAL] {name} (exit code {code}). Pipeline dihentikan.")
            return code

    print("\n" + "=" * 52)
    print("  RINGKASAN PIPELINE")
    print("=" * 52)
    for name, sec in timings:
        print(f"  {name:<20} OK  ({sec:5.1f} dtk)")
    print("=" * 52)
    return 0


if __name__ == "__main__":
    sys.exit(main())
