"""
AQUATRACE - src/ingest_sheet.py
=================================
Ingestion data kualitas air multi-stasiun (S1-S5) dari Google Sheets secara real-time.

Mendukung arsitektur terbaru:
  - 5 stasiun fisik mandiri (S1-S5), masing-masing dengan link Google Sheet sendiri.
    Stasiun yang link-nya belum dikirim dilewati dengan aman (status NO_URL / NO_DATA).
  - 4 parameter kualitas air: TDS (ppm/mg/L), EC (uS/cm), Turbidity (NTU), Temperature (C).
  - Kompatibel dengan format firmware terbaru (transmiter.ino & reciver.ino):
    * Paket 'R' (akuisisi mentah tiap 30 detik, 16-18 kolom)
    * Paket 'A' (rata-rata tiap 10 menit, 11-13 kolom)
    * Pembacaan berbasis nama kolom header maupun posisi kolom, tahan derau LoRa.
  - Agregasi median per jendela 10 menit (600 detik).
"""

from __future__ import annotations

import argparse
import csv
import math
import re
import statistics
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import aq_config  # noqa: E402

RAW_DIR = ROOT / "data" / "raw"
SAMPLE_DIR = ROOT / "data" / "sample"

DEFAULT_SHEET_URL = aq_config.S1_DEFAULT_SHEET_URL

CSV_HEADER = [
    "timestamp",
    "station_id",
    "tds",
    "ec",
    "turbidity",
    "temperature",
    "station_gps_lat",
    "station_gps_lon",
    "commissioning_flag",
]

DATETIME_PATTERN = re.compile(r"^(\d{4}-\d{2}-\d{2}\s+\d{1,2}:\d{2}:\d{2})")


def _detect_commissioning_mode(data: list[dict[str, Any]] | Any) -> bool:
    """
    Deteksi mode commissioning (sensor belum di air / fase uji bangku lab):
    True jika >90% pembacaan yang TERISI menunjukkan:
      - suhu ~ 0 konstan ATAU
      - turbidity negatif ATAU
      - TDS ~ 0 konstan
    """
    if data is None:
        return False
    if isinstance(data, list):
        if not data:
            return False
        temps = [float(r["temperature"]) for r in data if r.get("temperature") is not None]
        turbs = [float(r["turbidity"]) for r in data if r.get("turbidity") is not None]
        tdss = [float(r["tds"]) for r in data if r.get("tds") is not None]
        z_temp = (sum(1 for v in temps if abs(v) < 1.0) / len(temps) > 0.90) if temps else False
        n_turb = (sum(1 for v in turbs if v < 0.0) / len(turbs) > 0.90) if turbs else False
        z_tds = (sum(1 for v in tdss if abs(v) < 1.0) / len(tdss) > 0.90) if tdss else False
        return z_temp or n_turb or z_tds
    if hasattr(data, "columns"):
        n = len(data)
        if n == 0:
            return False
        z_temp = False
        if "temperature" in data.columns:
            s = data["temperature"].dropna()
            if len(s) > 0:
                z_temp = bool((s.abs() < 1.0).sum() / len(s) > 0.90)
        n_turb = False
        if "turbidity" in data.columns:
            s = data["turbidity"].dropna()
            if len(s) > 0:
                n_turb = bool((s < 0.0).sum() / len(s) > 0.90)
        z_tds = False
        if "tds" in data.columns:
            s = data["tds"].dropna()
            if len(s) > 0:
                z_tds = bool((s.abs() < 1.0).sum() / len(s) > 0.90)
        return z_temp or n_turb or z_tds
    return False


def fetch_sheet_csv(url: str = DEFAULT_SHEET_URL, timeout_s: float = 15.0) -> str:
    """Unduh isi CSV Google Sheets melalui HTTP GET publik."""
    normalized_url = aq_config.normalize_sheet_csv_url(url)
    req = urllib.request.Request(
        normalized_url,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AQUATRACE/2.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as response:
        content = response.read().decode("utf-8", errors="replace")
    return content


def build_header_map(header_line: str) -> dict[str, int] | None:
    """Petakan nama kolom header CSV (lowercase) ke indeks kolom jika baris tersebut adalah header."""
    if not header_line:
        return None
    cols = [c.strip().lower() for c in header_line.split(",")]
    if not any(k in cols for k in ("waktu", "timestamp")):
        return None
    return {name: idx for idx, name in enumerate(cols) if name}


def _opt_float(val: str | None) -> float | None:
    if val is None:
        return None
    s = val.strip()
    if not s:
        return None
    try:
        v = float(s)
        return v if math.isfinite(v) else None
    except ValueError:
        return None


def parse_sheet_line(
    line: str,
    station_id: str = "S1",
    header_map: dict[str, int] | None = None,
) -> dict[str, Any] | None:
    """
    Parse satu baris teks dari Google Sheet menjadi pembacaan sensor (TDS, EC, Turbidity, Suhu, GPS).
    Mendukung:
      1. Parsing berbasis header_map (jika header tersedia di baris pertama Sheet).
      2. Format baru transmiter.ino + reciver.ino:
         - Paket R (mentah 30 detik): waktu,waktu_ms,lat,lon,sat,fix,suhu_c,tds_mentah,tds_ppm,ec25_us,ec_us,tds_volt,turb_v0,turb_volt,turb_ntu,nomor[,rssi,snr]
         - Paket A (rata-rata 10 menit): waktu,lat,lon,n_row,suhu_c,tds_ppm,ec25_us,ec_us,turb_volt,turb_ntu,kiriman[,rssi,snr]
      3. Format lama (dengan atau tanpa kolom 'no' / 'alt_m'), otomatis menghitung EC dari TDS & suhu.
    Return None bila baris korup / derau radio LoRa.
    """
    if not line or not line.strip():
        return None

    parts = [p.strip() for p in line.split(",")]
    if len(parts) < 6:
        return None

    pkt_type: str | None = None
    if parts[0] in ("R", "A"):
        pkt_type = parts[0]
        parts = parts[1:]

    ts_str: str | None = None
    lat: float | None = None
    lon: float | None = None
    temp_val: float | None = None
    tds_val: float | None = None
    ec_val: float | None = None
    turb_val: float | None = None

    # Jalur 1: Gunakan header_map jika tersedia dan jumlah kolom sesuai
    used_header = False
    if header_map and pkt_type is None:
        ts_col = header_map.get("waktu", header_map.get("timestamp"))
        if ts_col is not None and ts_col < len(parts):
            m_hdr = DATETIME_PATTERN.match(parts[ts_col])
            if m_hdr:
                ts_str = m_hdr.group(1)

                def _get_col(*names: str) -> float | None:
                    for nm in names:
                        idx = header_map.get(nm)
                        if idx is not None and idx < len(parts):
                            v = _opt_float(parts[idx])
                            if v is not None:
                                return v
                    return None

                lat = _get_col("lat", "station_gps_lat", "latitude")
                lon = _get_col("lon", "station_gps_lon", "longitude")
                temp_val = _get_col("suhu_c", "temperature", "suhu")
                tds_val = _get_col("tds_ppm", "tds")
                ec_val = _get_col("ec_us", "ec", "ec25_us")
                turb_val = _get_col("turb_ntu", "turbidity", "ntu")
                if any(v is not None for v in (temp_val, tds_val, ec_val, turb_val)):
                    used_header = True

    # Jalur 2: Deteksi posisional (tahan pergeseran kolom 'no' atau tanpa header)
    if not used_header:
        ts_idx: int | None = None
        if DATETIME_PATTERN.match(parts[0]):
            ts_idx = 0
        elif len(parts) > 1 and DATETIME_PATTERN.match(parts[1]):
            ts_idx = 1

        if ts_idx is None:
            return None

        rp = parts[ts_idx:]
        m_ts = DATETIME_PATTERN.match(rp[0])
        if not m_ts:
            return None
        ts_str = m_ts.group(1)

        rp_trimmed = list(rp)
        while rp_trimmed and rp_trimmed[-1] == "":
            rp_trimmed.pop()

        try:
            # Format Baru R (mentah 30 detik: >= 16 kolom mulai dari waktu)
            if pkt_type == "R" or len(rp_trimmed) >= 16:
                lat = _opt_float(rp[2])
                lon = _opt_float(rp[3])
                temp_val = _opt_float(rp[6])
                tds_val = _opt_float(rp[8])
                ec_val = _opt_float(rp[10])
                if ec_val is None:
                    ec_val = _opt_float(rp[9])
                turb_val = _opt_float(rp[14])

            else:
                # Cek apakah Format Baru A (rata-rata 10 menit: waktu,lat,lon,n_row,suhu_c,tds_ppm,ec25_us,ec_us,turb_volt,turb_ntu,kiriman)
                p1_float = _opt_float(rp[1]) if len(rp) > 1 else None
                p2_float = _opt_float(rp[2]) if len(rp) > 2 else None
                looks_like_avg_pkt = pkt_type == "A" or (
                    len(rp_trimmed) in (11, 12, 13)
                    and (rp[1] == "" or (p1_float is not None and -15.0 <= p1_float <= 15.0))
                    and (rp[2] == "" or (p2_float is not None and 90.0 <= p2_float <= 145.0))
                )

                if looks_like_avg_pkt and len(rp) >= 10:
                    lat = p1_float
                    lon = p2_float
                    temp_val = _opt_float(rp[4])
                    tds_val = _opt_float(rp[5])
                    ec_val = _opt_float(rp[7])
                    if ec_val is None:
                        ec_val = _opt_float(rp[6])
                    turb_val = _opt_float(rp[9])

                # Format Lama B: ada kolom 'no' di parts[0] dan 'alt_m'
                elif ts_idx == 1 and len(parts) >= 13:
                    lat = _opt_float(parts[3])
                    lon = _opt_float(parts[4])
                    temp_val = _opt_float(parts[8])
                    tds_val = _opt_float(parts[9])
                    turb_val = _opt_float(parts[12])

                # Format Lama A: timestamp langsung di parts[0] tanpa 'ec'
                elif ts_idx == 0 and len(parts) >= 11:
                    lat = _opt_float(parts[2])
                    lon = _opt_float(parts[3])
                    temp_val = _opt_float(parts[6])
                    tds_val = _opt_float(parts[7])
                    turb_val = _opt_float(parts[10])
                else:
                    return None
        except (ValueError, IndexError):
            return None

    # Minimal satu dari 4 parameter sensor harus valid dan finite
    if not any(v is not None and math.isfinite(v) for v in (temp_val, tds_val, ec_val, turb_val)):
        return None

    if (ec_val is None or not math.isfinite(ec_val)) and (tds_val is not None and math.isfinite(tds_val)):
        t_ref = temp_val if (temp_val is not None and math.isfinite(temp_val)) else 25.0
        ec_val = aq_config.compute_ec_from_tds_temp(tds_val, t_ref)

    try:
        dt = datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None

    return {
        "datetime": dt,
        "station_id": str(station_id).upper(),
        "tds": float(tds_val) if (tds_val is not None and math.isfinite(tds_val)) else None,
        "ec": round(float(ec_val), 3) if (ec_val is not None and math.isfinite(ec_val)) else None,
        "turbidity": float(turb_val) if (turb_val is not None and math.isfinite(turb_val)) else None,
        "temperature": float(temp_val) if (temp_val is not None and math.isfinite(temp_val)) else None,
        "lat": float(lat) if (lat is not None and math.isfinite(lat)) else None,
        "lon": float(lon) if (lon is not None and math.isfinite(lon)) else None,
    }


def aggregate_sheet_records(
    records: list[dict[str, Any]],
    interval_s: float = 600.0,
    station_id: str | None = None,
) -> list[dict[str, Any]]:
    """
    Kumpulkan pembacaan frekuensi tinggi (misal 30 detik) menjadi titik data median
    per jendela waktu (default 600 dtk = 10 menit) per stasiun.
    """
    if not records:
        return []

    by_station: dict[str, list[dict[str, Any]]] = {}
    for rec in records:
        st = str(station_id or rec.get("station_id") or "S1").upper()
        by_station.setdefault(st, []).append(rec)

    aggregated_rows: list[dict[str, Any]] = []

    for st in sorted(by_station.keys()):
        st_records = sorted(by_station[st], key=lambda r: r["datetime"])
        is_comm = _detect_commissioning_mode(st_records)
        if is_comm:
            print(
                f"MODE COMMISSIONING DETEKSI ({st}): data tidak valid untuk deteksi anomali; "
                "pakai hanya untuk uji konektivitas parser."
            )

        buckets: dict[int, list[dict[str, Any]]] = {}
        for r in st_records:
            bucket_idx = int(r["datetime"].timestamp() // interval_s)
            buckets.setdefault(bucket_idx, []).append(r)

        for bucket_idx in sorted(buckets.keys()):
            buf = buckets[bucket_idx]
            bucket_start = datetime.fromtimestamp(bucket_idx * interval_s)

            def _med_opt(key: str) -> float | None:
                vals = [
                    float(item[key])
                    for item in buf
                    if item.get(key) is not None and math.isfinite(float(item[key]))
                ]
                return round(statistics.median(vals), 3) if vals else None

            med_tds = _med_opt("tds")
            med_turb = _med_opt("turbidity")
            med_temp = _med_opt("temperature")
            med_ec = _med_opt("ec")
            if med_ec is None and med_tds is not None:
                med_ec = round(
                    aq_config.compute_ec_from_tds_temp(med_tds, med_temp if med_temp is not None else 25.0),
                    3,
                )

            lats = [item["lat"] for item in buf if item.get("lat") is not None]
            lons = [item["lon"] for item in buf if item.get("lon") is not None]

            med_lat = round(statistics.median(lats), 6) if lats else None
            med_lon = round(statistics.median(lons), 6) if lons else None

            aggregated_rows.append(
                {
                    "timestamp": bucket_start.strftime("%Y-%m-%d %H:%M:%S"),
                    "station_id": st,
                    "tds": med_tds if med_tds is not None else "",
                    "ec": med_ec if med_ec is not None else "",
                    "turbidity": med_turb if med_turb is not None else "",
                    "temperature": med_temp if med_temp is not None else "",
                    "station_gps_lat": med_lat if med_lat is not None else "",
                    "station_gps_lon": med_lon if med_lon is not None else "",
                    "commissioning_flag": is_comm,
                }
            )

    aggregated_rows.sort(key=lambda r: (r["timestamp"], r["station_id"]))
    return aggregated_rows


def save_aggregated_csv(
    rows: list[dict[str, Any]],
    out_dir: Path = RAW_DIR,
    prefix: str = "water_quality_raw_sheets",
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
                out_row = dict(row)
                if ("ec" not in out_row or out_row["ec"] in (None, "")) and out_row.get("tds") not in (None, ""):
                    temp_v = float(out_row["temperature"]) if out_row.get("temperature") not in (None, "") else 25.0
                    out_row["ec"] = round(
                        aq_config.compute_ec_from_tds_temp(float(out_row["tds"]), temp_v),
                        3,
                    )
                writer.writerow({k: out_row.get(k, "") for k in CSV_HEADER})

    return timestamped_file, latest_file


def _parse_csv_text_for_station(
    content: str,
    station_id: str = "S1",
) -> tuple[list[dict[str, Any]], int, int]:
    """Parse seluruh isi teks CSV untuk satu stasiun. Return (valid_records, total_data_lines, bad_count)."""
    lines = [line.strip() for line in content.splitlines() if line.strip()]
    if not lines:
        raise ValueError(f"Data sheet {station_id} kosong.")

    header_map = build_header_map(lines[0])
    data_lines = lines[1:] if header_map is not None else lines

    valid_records: list[dict[str, Any]] = []
    bad_count = 0

    for line in data_lines:
        rec = parse_sheet_line(line, station_id=station_id, header_map=header_map)
        if rec is not None:
            valid_records.append(rec)
        else:
            bad_count += 1

    return valid_records, len(data_lines), bad_count


def run_ingest_sheet(
    url: str = DEFAULT_SHEET_URL,
    local_csv_path: Path | None = None,
    interval_s: float = 600.0,
    out_dir: Path = RAW_DIR,
    station_id: str = "S1",
    verbose: bool = True,
) -> dict[str, Any]:
    """
    Jalankan proses ingestion untuk satu sumber sheet/file CSV (default S1).
    Tetap dipertahankan agar kompatibel dengan pemanggilan satu stasiun & pengujian lokal.
    """
    if local_csv_path:
        if verbose:
            print(f"[Ingest Sheet] Membaca file lokal ({station_id}): {local_csv_path}")
        with open(local_csv_path, encoding="utf-8", errors="replace") as f:
            content = f.read()
    else:
        norm_url = aq_config.normalize_sheet_csv_url(url)
        if verbose:
            print(f"[Ingest Sheet] Mengunduh data Google Sheet ({station_id}) dari:\n  {norm_url}")
        content = fetch_sheet_csv(norm_url)

    valid_records, total_lines, bad_count = _parse_csv_text_for_station(content, station_id=station_id)

    if not valid_records:
        raise ValueError(
            f"Tidak ada baris valid yang berhasil diparsing untuk {station_id} (dari {total_lines} baris)."
        )

    aggregated_rows = aggregate_sheet_records(valid_records, interval_s=interval_s, station_id=station_id)
    ts_file, latest_file = save_aggregated_csv(aggregated_rows, out_dir=out_dir)

    stats = {
        "station_id": station_id,
        "total_lines": total_lines,
        "valid_readings": len(valid_records),
        "bad_lines": bad_count,
        "aggregated_rows": len(aggregated_rows),
        "output_file": str(ts_file),
        "latest_file": str(latest_file),
    }

    if verbose:
        print(f"[Ingest Sheet] Selesai ({station_id}):")
        print(f"  * Total baris mentah : {stats['total_lines']}")
        print(f"  * Pembacaan valid    : {stats['valid_readings']}")
        print(f"  * Baris korup/derau  : {stats['bad_lines']}")
        print(f"  * Baris agregasi 10m : {stats['aggregated_rows']}")
        print(f"  * Disimpan ke        : {stats['latest_file']}")

    return stats


def run_ingest_all_stations(
    station_urls: dict[str, str] | None = None,
    local_station_files: dict[str, Path] | None = None,
    interval_s: float = 600.0,
    out_dir: Path = RAW_DIR,
    verbose: bool = True,
) -> dict[str, Any]:
    """
    Tarik data Google Sheets untuk ke-5 stasiun (S1-S5).
    Stasiun yang link-nya masih kosong dilewati dengan status 'NO_URL' tanpa membuat error.
    """
    urls = station_urls if station_urls is not None else aq_config.get_station_sheet_urls()
    local_files = local_station_files or {}

    all_valid_records: list[dict[str, Any]] = []
    total_lines_all = 0
    bad_lines_all = 0
    per_station: dict[str, dict[str, Any]] = {}
    configured_stations: list[str] = []
    missing_url_stations: list[str] = []

    for st in aq_config.STATIONS_ORDER:
        local_path = local_files.get(st)
        raw_url = urls.get(st, "")
        norm_url = aq_config.normalize_sheet_csv_url(raw_url)

        if local_path is None and not norm_url:
            missing_url_stations.append(st)
            per_station[st] = {
                "status": "NO_URL",
                "note": "Link Google Sheet belum dikonfigurasi.",
                "total_lines": 0,
                "valid_readings": 0,
                "bad_lines": 0,
            }
            if verbose:
                print(f"[Ingest Sheet] {st}: dilewati (link Google Sheet belum diisi).")
            continue

        configured_stations.append(st)
        try:
            with tempfile.TemporaryDirectory() as _tmp_st_dir:
                st_stats = run_ingest_sheet(
                    url=norm_url,
                    local_csv_path=Path(local_path) if local_path is not None else None,
                    interval_s=interval_s,
                    out_dir=Path(_tmp_st_dir),
                    station_id=st,
                    verbose=verbose,
                )
                n_lines = int(st_stats.get("total_lines", 0))
                n_valid = int(st_stats.get("valid_readings", 0))
                n_bad = int(st_stats.get("bad_lines", 0))
                total_lines_all += n_lines
                bad_lines_all += n_bad

                st_latest = Path(st_stats["latest_file"])
                with st_latest.open("r", encoding="utf-8") as _f_st:
                    reader = csv.DictReader(_f_st)
                    st_rows = list(reader)

                for r in st_rows:
                    tds_r = _opt_float(r.get("tds"))
                    temp_r = _opt_float(r.get("temperature"))
                    ec_r = _opt_float(r.get("ec"))
                    turb_r = _opt_float(r.get("turbidity"))
                    if ec_r is None and tds_r is not None:
                        ec_r = aq_config.compute_ec_from_tds_temp(tds_r, temp_r if temp_r is not None else 25.0)
                    all_valid_records.append(
                        {
                            "datetime": datetime.strptime(r["timestamp"], "%Y-%m-%d %H:%M:%S"),
                            "station_id": st,
                            "tds": tds_r,
                            "ec": ec_r,
                            "turbidity": turb_r,
                            "temperature": temp_r,
                            "lat": _opt_float(r.get("station_gps_lat")),
                            "lon": _opt_float(r.get("station_gps_lon")),
                        }
                    )

                per_station[st] = {
                    "status": "OK",
                    "total_lines": n_lines,
                    "valid_readings": n_valid,
                    "bad_lines": n_bad,
                }
        except Exception as exc:  # noqa: BLE001
            per_station[st] = {
                "status": "ERROR",
                "note": str(exc),
                "total_lines": 0,
                "valid_readings": 0,
                "bad_lines": 0,
            }
            if verbose:
                print(f"[Ingest Sheet] Peringatan {st}: gagal menarik data ({exc})")

    if not all_valid_records:
        err_details = "; ".join(
            f"{st}={info.get('status')} ({info.get('note', '')})"
            for st, info in per_station.items()
            if info.get("status") != "NO_URL"
        )
        raise ValueError(f"Tidak ada data valid dari stasiun aktif mana pun. Detail: {err_details}")

    aggregated_rows = aggregate_sheet_records(all_valid_records, interval_s=interval_s)
    ts_file, latest_file = save_aggregated_csv(aggregated_rows, out_dir=out_dir)

    for st in aq_config.STATIONS_ORDER:
        if st in per_station:
            per_station[st]["aggregated_rows"] = sum(
                1 for r in aggregated_rows if r["station_id"] == st
            )

    stats = {
        "total_lines": total_lines_all,
        "valid_readings": len(all_valid_records),
        "bad_lines": bad_lines_all,
        "aggregated_rows": len(aggregated_rows),
        "configured_stations": configured_stations,
        "missing_url_stations": missing_url_stations,
        "per_station": per_station,
        "output_file": str(ts_file),
        "latest_file": str(latest_file),
    }

    if verbose:
        print("[Ingest Multi-Sheet] Selesai:")
        print(f"  * Stasiun terkonfigurasi : {', '.join(configured_stations) or '-'}")
        print(f"  * Stasiun menunggu link  : {', '.join(missing_url_stations) or '-'}")
        print(f"  * Total pembacaan valid  : {stats['valid_readings']}")
        print(f"  * Total baris agregasi   : {stats['aggregated_rows']}")
        print(f"  * Disimpan ke            : {stats['latest_file']}")

    return stats


def trigger_pipeline(csv_file: Path) -> int:
    """Jalankan pipeline analisis operasional menggunakan input CSV yang baru."""
    import subprocess

    run_pipeline_script = ROOT / "src" / "run_pipeline.py"
    cmd = [sys.executable, str(run_pipeline_script), "--input", str(csv_file)]
    print("\n[Ingest Sheet] Memuat modul analisis (5 Stasiun & 4 Parameter)...")
    print(f"  Command: {' '.join(cmd)}")
    try:
        proc = subprocess.run(cmd, cwd=str(ROOT))
        rc = proc.returncode
    except KeyboardInterrupt:
        print("\n[Dibatalkan] Proses pipeline dihentikan pengguna (Ctrl+C).")
        return 130

    if rc == 0:
        downstream_script = ROOT / "src" / "downstream_impact.py"
        if downstream_script.exists():
            subprocess.run([sys.executable, str(downstream_script)], cwd=str(ROOT))

    return rc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AQUATRACE Multi-Station Google Sheets Ingestion")
    parser.add_argument("--url", default=None, help="Override URL export CSV untuk satu stasiun")
    parser.add_argument("--station", default="S1", help="ID stasiun saat memakai --url atau --file")
    parser.add_argument("--file", type=Path, default=None, help="Gunakan file CSV lokal (offline)")
    parser.add_argument("--interval", type=float, default=600.0, help="Interval agregasi (detik)")
    parser.add_argument("--out-dir", type=Path, default=RAW_DIR, help="Folder output CSV")
    parser.add_argument(
        "--run-pipeline", action="store_true", help="Otomatis jalankan pipeline setelah ingest"
    )

    args = parser.parse_args(argv)

    try:
        if args.file is not None or args.url is not None:
            stats = run_ingest_sheet(
                url=args.url or DEFAULT_SHEET_URL,
                local_csv_path=args.file,
                interval_s=args.interval,
                out_dir=args.out_dir,
                station_id=args.station,
                verbose=True,
            )
        else:
            stats = run_ingest_all_stations(
                interval_s=args.interval,
                out_dir=args.out_dir,
                verbose=True,
            )
    except KeyboardInterrupt:
        print("\n[Dibatalkan] Pengambilan data dibatalkan pengguna (Ctrl+C).")
        return 130
    except Exception as exc:  # noqa: BLE001
        print(f"[GAGAL] Ingestion Google Sheets: {exc}")
        return 1

    if args.run_pipeline:
        rc = trigger_pipeline(Path(stats["latest_file"]))
        if rc != 0:
            if rc == 130:
                return 130
            print(f"[GAGAL] Pipeline berakhir dengan return code {rc}")
            return rc
        print("\n[SUKSES] Seluruh pipeline 5 stasiun dan dashboard berhasil diperbarui!")

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n[Dibatalkan] Dihentikan pengguna.")
        sys.exit(130)
