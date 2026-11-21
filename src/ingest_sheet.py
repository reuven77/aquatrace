"""
AQUATRACE - src/ingest_sheet.py
=================================
Ingestion data kualitas air stasiun fisik S1 dari Google Sheets secara real-time.

Latar Belakang:
  Modul IoT lapangan (Arduino / ESP32 + LoRa/WiFi) mengirimkan data pembacaan sensor
  kualitas air ke Google Sheets secara berkala (~5 detik).
  Modul ini mengunduh data mentah dari Google Sheets via endpoint CSV publik,
  membersihkan derau transmisi (corrupted packet / pergeseran kolom),
  melakukan agregasi median per interval 10 menit (600 detik),
  dan menyimpannya ke data/raw/water_quality_raw_sheets_<timestamp>.csv
  serta memperbarui data/raw/water_quality_raw_sheets_latest.csv.

DISCLAIMER ILMIAH:
  - Data dari Google Sheets merepresentasikan stasiun fisik S1.
  - Stasiun S2 s/d S5 tetap merupakan stasiun simulasi virtual hilir
    yang dihitung oleh virtual_stations.py.

Penggunaan (PowerShell):
  # Tarik langsung dari Google Sheets publik:
  .\\.venv\\Scripts\\python.exe src\\ingest_sheet.py

  # Tarik lalu langsung jalankan seluruh pipeline AQUATRACE:
  .\\.venv\\Scripts\\python.exe src\\ingest_sheet.py --run-pipeline

  # Uji dengan file CSV lokal (tanpa koneksi internet):
  .\\.venv\\Scripts\\python.exe src\\ingest_sheet.py --file data\\sample\\test_sheet.csv
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import re
import shutil
import statistics
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
SAMPLE_DIR = ROOT / "data" / "sample"

DEFAULT_SHEET_URL = (
    "https://docs.google.com/spreadsheets/d/1biSAKieP7HVAi030iyCSKGNhSGHXtBYPx8MkN_aSWJ0/export?format=csv&gid=0"
)

CSV_HEADER = [
    "timestamp",
    "station_id",
    "tds",
    "turbidity",
    "temperature",
    "station_gps_lat",
    "station_gps_lon",
    "commissioning_flag",
]


def _detect_commissioning_mode(data: list[dict[str, Any]] | Any) -> bool:
    """
    Deteksi mode commissioning (sensor belum di air / fase uji bangku lab):
    True jika:
      - suhu ~ 0 konstan (> 90% baris valid) ATAU
      - turbidity negatif (> 90% baris valid) ATAU
      - TDS ~ 0 konstan (> 90% baris valid)
    """
    if data is None:
        return False
    if isinstance(data, list):
        if not data:
            return False
        n = len(data)
        zero_temp = sum(1 for r in data if abs(float(r.get("temperature", 0.0))) < 1.0)
        neg_turb = sum(1 for r in data if float(r.get("turbidity", 0.0)) < 0.0)
        zero_tds = sum(1 for r in data if abs(float(r.get("tds", 0.0))) < 1.0)
        return (zero_temp / n > 0.90) or (neg_turb / n > 0.90) or (zero_tds / n > 0.90)
    if hasattr(data, "columns"):
        n = len(data)
        if n == 0:
            return False
        zero_temp = (data["temperature"].abs() < 1.0).sum() if "temperature" in data.columns else 0
        neg_turb = (data["turbidity"] < 0.0).sum() if "turbidity" in data.columns else 0
        zero_tds = (data["tds"].abs() < 1.0).sum() if "tds" in data.columns else 0
        return bool((zero_temp / n > 0.90) or (neg_turb / n > 0.90) or (zero_tds / n > 0.90))
    return False

DATETIME_PATTERN = re.compile(r"^(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})")


def fetch_sheet_csv(url: str = DEFAULT_SHEET_URL, timeout_s: float = 15.0) -> str:
    """Unduh isi CSV Google Sheets melalui HTTP GET publik."""
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AQUATRACE/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as response:
        content = response.read().decode("utf-8", errors="replace")
    return content


def parse_sheet_line(line: str) -> dict[str, Any] | None:
    """
    Parse satu baris teks dari Google Sheet menjadi pembacaan sensor S1 yang valid.
    Mengatasi derau radio LoRa dan pergeseran kolom (dengan atau tanpa kolom 'no').
    Return None bila baris korup / tidak valid.
    """
    if not line or not line.strip():
        return None

    parts = [p.strip() for p in line.split(",")]
    if len(parts) < 10:
        return None

    ts_str: str | None = None
    lat: float | None = None
    lon: float | None = None
    temp_val: float | None = None
    tds_val: float | None = None
    turb_val: float | None = None

    # Kasus A: timestamp ada di parts[0] (baris data umum tanpa kolom 'no')
    m0 = DATETIME_PATTERN.match(parts[0])
    if m0 and len(parts) >= 11:
        try:
            ts_str = m0.group(1)
            lat = float(parts[2]) if parts[2] else None
            lon = float(parts[3]) if parts[3] else None
            temp_val = float(parts[6])
            tds_val = float(parts[7])
            turb_val = float(parts[10])
        except (ValueError, IndexError):
            return None

    # Kasus B: timestamp ada di parts[1] (baris dengan kolom 'no' di parts[0])
    elif len(parts) >= 13 and DATETIME_PATTERN.match(parts[1]):
        try:
            ts_str = parts[1]
            lat = float(parts[3]) if parts[3] else None
            lon = float(parts[4]) if parts[4] else None
            temp_val = float(parts[8])
            tds_val = float(parts[9])
            turb_val = float(parts[12])
        except (ValueError, IndexError):
            return None
    else:
        return None

    # Validasi kelayakan nilai numerik dasar
    if (
        temp_val is None
        or tds_val is None
        or turb_val is None
        or not math.isfinite(temp_val)
        or not math.isfinite(tds_val)
        or not math.isfinite(turb_val)
    ):
        return None

    try:
        dt = datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None

    return {
        "datetime": dt,
        "station_id": "S1",
        "tds": float(tds_val),
        "turbidity": float(turb_val),
        "temperature": float(temp_val),
        "lat": float(lat) if (lat is not None and math.isfinite(lat)) else None,
        "lon": float(lon) if (lon is not None and math.isfinite(lon)) else None,
    }


def aggregate_sheet_records(
    records: list[dict[str, Any]], interval_s: float = 600.0
) -> list[dict[str, Any]]:
    """
    Kumpulkan pembacaan frekuensi tinggi (misal ~5 detik) menjadi titik data median
    per jendela waktu (default 600 dtk = 10 menit), konsisten dengan protokol AQUATRACE.
    """
    if not records:
        return []

    is_comm = _detect_commissioning_mode(records)
    if is_comm:
        print("MODE COMMISSIONING DETEKSI: data tidak valid untuk deteksi anomali; pakai hanya untuk uji konektivitas parser.")

    # Urutkan berdasarkan waktu pembacaan sensor
    sorted_records = sorted(records, key=lambda r: r["datetime"])

    buckets: dict[int, list[dict[str, Any]]] = {}
    for r in sorted_records:
        bucket_idx = int(r["datetime"].timestamp() // interval_s)
        buckets.setdefault(bucket_idx, []).append(r)

    aggregated_rows: list[dict[str, Any]] = []
    for bucket_idx in sorted(buckets.keys()):
        buf = buckets[bucket_idx]
        bucket_start = datetime.fromtimestamp(bucket_idx * interval_s)

        med_tds = round(statistics.median(item["tds"] for item in buf), 3)
        med_turb = round(statistics.median(item["turbidity"] for item in buf), 3)
        med_temp = round(statistics.median(item["temperature"] for item in buf), 3)

        lats = [item["lat"] for item in buf if item["lat"] is not None]
        lons = [item["lon"] for item in buf if item["lon"] is not None]

        med_lat = round(statistics.median(lats), 6) if lats else None
        med_lon = round(statistics.median(lons), 6) if lons else None

        row = {
            "timestamp": bucket_start.strftime("%Y-%m-%d %H:%M:%S"),
            "station_id": "S1",
            "tds": med_tds,
            "turbidity": med_turb,
            "temperature": med_temp,
            "station_gps_lat": med_lat if med_lat is not None else "",
            "station_gps_lon": med_lon if med_lon is not None else "",
            "commissioning_flag": is_comm,
        }
        aggregated_rows.append(row)

    return aggregated_rows


def save_aggregated_csv(
    rows: list[dict[str, Any]], out_dir: Path = RAW_DIR, prefix: str = "water_quality_raw_sheets"
) -> tuple[Path, Path]:
    """
    Simpan baris agregasi ke file berstempel waktu (immutable raw)
    dan salin ke *_latest.csv untuk mempermudah akses pipeline.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    timestamped_file = out_dir / f"{prefix}_{stamp}.csv"
    latest_file = out_dir / f"{prefix}_latest.csv"

    for target_path in [timestamped_file, latest_file]:
        with target_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=CSV_HEADER)
            writer.writeheader()
            for row in rows:
                writer.writerow(row)

    return timestamped_file, latest_file


def run_ingest_sheet(
    url: str = DEFAULT_SHEET_URL,
    local_csv_path: Path | None = None,
    interval_s: float = 600.0,
    out_dir: Path = RAW_DIR,
    verbose: bool = True,
) -> dict[str, Any]:
    """
    Jalankan proses ingestion lengkap:
    1. Ambil data mentah (HTTP atau file lokal)
    2. Parsing & pembersihan derau
    3. Agregasi median 10 menit
    4. Simpan ke CSV mentah
    """
    if local_csv_path:
        if verbose:
            print(f"[Ingest Sheet] Membaca file lokal: {local_csv_path}")
        with open(local_csv_path, encoding="utf-8", errors="replace") as f:
            content = f.read()
    else:
        if verbose:
            print(f"[Ingest Sheet] Mengunduh data Google Sheet dari:\n  {url}")
        content = fetch_sheet_csv(url)

    lines = [line.strip() for line in content.splitlines() if line.strip()]
    if not lines:
        raise ValueError("Data sheet kosong.")

    # Lewati baris pertama jika itu header
    data_lines = lines[1:] if "waktu" in lines[0].lower() else lines

    valid_records: list[dict[str, Any]] = []
    bad_count = 0

    for line in data_lines:
        rec = parse_sheet_line(line)
        if rec is not None:
            valid_records.append(rec)
        else:
            bad_count += 1

    if not valid_records:
        raise ValueError(
            f"Tidak ada baris valid yang berhasil diparsing (dari {len(data_lines)} baris)."
        )

    aggregated_rows = aggregate_sheet_records(valid_records, interval_s=interval_s)
    ts_file, latest_file = save_aggregated_csv(aggregated_rows, out_dir=out_dir)

    stats = {
        "total_lines": len(data_lines),
        "valid_readings": len(valid_records),
        "bad_lines": bad_count,
        "aggregated_rows": len(aggregated_rows),
        "output_file": str(ts_file),
        "latest_file": str(latest_file),
    }

    if verbose:
        print(f"[Ingest Sheet] Selesai:")
        print(f"  * Total baris mentah : {stats['total_lines']}")
        print(f"  * Pembacaan valid    : {stats['valid_readings']}")
        print(f"  * Baris korup/derau  : {stats['bad_lines']}")
        print(f"  * Baris agregasi 10m : {stats['aggregated_rows']}")
        print(f"  * Disimpan ke        : {stats['latest_file']}")

    return stats


def trigger_pipeline(csv_file: Path) -> int:
    """Jalankan pipeline analisis operasional menggunakan input CSV yang baru."""
    import subprocess

    run_pipeline_script = ROOT / "src" / "run_pipeline.py"
    # Jalankan pipeline utama (tanpa evaluasi benchmark 200 skenario sintetis yang berat)
    cmd = [sys.executable, str(run_pipeline_script), "--input", str(csv_file)]
    print(f"\n[Ingest Sheet] Memuat modul analisis (Pandas & Pipeline)... Harap tunggu sebentar...")
    print(f"  Command: {' '.join(cmd)}")
    try:
        proc = subprocess.run(cmd, cwd=str(ROOT))
        rc = proc.returncode
    except KeyboardInterrupt:
        print("\n[Dibatalkan] Proses pipeline dihentikan pengguna (Ctrl+C).")
        return 130

    if rc == 0:
        # Jalankan downstream_impact untuk mengisi prediksi hilir jika diperlukan
        downstream_script = ROOT / "src" / "downstream_impact.py"
        if downstream_script.exists():
            subprocess.run([sys.executable, str(downstream_script)], cwd=str(ROOT))

    return rc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AQUATRACE Google Sheets Ingestion")
    parser.add_argument("--url", default=DEFAULT_SHEET_URL, help="URL export CSV Google Sheets")
    parser.add_argument("--file", type=Path, default=None, help="Gunakan file CSV lokal (offline)")
    parser.add_argument("--interval", type=float, default=600.0, help="Interval agregasi (detik)")
    parser.add_argument("--out-dir", type=Path, default=RAW_DIR, help="Folder output CSV")
    parser.add_argument(
        "--run-pipeline", action="store_true", help="Otomatis jalankan pipeline setelah ingest"
    )

    args = parser.parse_args(argv)

    try:
        stats = run_ingest_sheet(
            url=args.url,
            local_csv_path=args.file,
            interval_s=args.interval,
            out_dir=args.out_dir,
            verbose=True,
        )
    except KeyboardInterrupt:
        print("\n[Dibatalkan] Pengambilan data dibatalkan pengguna (Ctrl+C).")
        return 130
    except Exception as exc:
        print(f"[GAGAL] Ingestion Google Sheets: {exc}")
        return 1

    if args.run_pipeline:
        rc = trigger_pipeline(Path(stats["latest_file"]))
        if rc != 0:
            if rc == 130:
                return 130
            print(f"[GAGAL] Pipeline berakhir dengan return code {rc}")
            return rc
        print("\n[SUKSES] Seluruh pipeline dan dashboard berhasil diperbarui dari data Google Sheets!")

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n[Dibatalkan] Dihentikan pengguna.")
        sys.exit(130)
