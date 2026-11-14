"""
AQUATRACE - src/ingest.py
Ingestion data Arduino (serial) ke CSV mentah yang kompatibel dengan pipeline.

PROTOKOL SERIAL (yang harus dicetak firmware Arduino, 1 baris per pembacaan):
    S1,<tds_mg_L>,<turbidity_NTU>,<temperature_C>
    contoh:  S1,182.4,8.1,27.6
Arduino TIDAK punya jam, jadi timestamp diberikan oleh komputer (jam PC).

Perilaku:
  * Pembacaan dikumpulkan per jendela waktu (default 600 dtk = 10 menit,
    sama dengan interval pipeline) lalu disimpan sebagai MEDIAN per parameter.
    Median meredam lonjakan sesaat sensor.
  * Setiap sesi menulis file BARU data/raw/water_quality_raw_<waktu>.csv
    (data mentah tidak pernah ditimpa / immutable).
  * Baris rusak (format salah, NaN) dilewati dan dihitung, tidak membuat crash.
  * Nilai TIDAK dikoreksi di sini; validasi fisik dilakukan preprocessing.py.

Pakai (PowerShell):
    # sensor sungguhan
    .\\.venv\\Scripts\\python.exe src\\ingest.py --port COM3 --baud 9600
    # uji tanpa sensor: simulator cepat (tanpa menunggu), 30 baris 10-menitan
    .\\.venv\\Scripts\\python.exe src\\ingest.py --simulate --fast --rows 30
Butuh `pip install pyserial` hanya untuk mode --port.
"""

from __future__ import annotations

import argparse
import csv
import math
import statistics
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable, Iterator

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
CSV_HEADER = ["timestamp", "station_id", "tds", "turbidity", "temperature"]
PARAM_KEYS = ["tds", "turbidity", "temperature"]


def parse_line(line: str) -> dict | None:
    """Parse 'S1,tds,turbidity,temperature'. Return None bila rusak."""
    if not line:
        return None
    parts = [p.strip() for p in line.strip().split(",")]
    if len(parts) != 4 or not parts[0]:
        return None
    try:
        values = [float(p) for p in parts[1:]]
    except ValueError:
        return None
    if not all(math.isfinite(v) for v in values):
        return None
    return {"station_id": parts[0], "tds": values[0], "turbidity": values[1], "temperature": values[2]}


class IntervalAggregator:
    """Kumpulkan pembacaan per jendela waktu; keluarkan median saat jendela berganti."""

    def __init__(self, interval_s: float = 600.0) -> None:
        if interval_s <= 0:
            raise ValueError("interval_s harus > 0")
        self.interval_s = float(interval_s)
        self._bucket: int | None = None
        self._buf: list[dict] = []

    def _bucket_of(self, ts: datetime) -> int:
        return int(ts.timestamp() // self.interval_s)

    def _flush(self) -> dict | None:
        if not self._buf:
            return None
        bucket_start = datetime.fromtimestamp(self._bucket * self.interval_s)
        row = {
            "timestamp": bucket_start.strftime("%Y-%m-%d %H:%M:%S"),
            "station_id": self._buf[0]["station_id"],
        }
        for key in PARAM_KEYS:
            row[key] = round(statistics.median(r[key] for r in self._buf), 3)
        self._buf = []
        return row

    def add(self, ts: datetime, reading: dict) -> dict | None:
        """Tambah pembacaan; return baris selesai bila jendela sebelumnya penuh."""
        bucket = self._bucket_of(ts)
        out = None
        if self._bucket is not None and bucket != self._bucket:
            out = self._flush()
        self._bucket = bucket
        self._buf.append(reading)
        return out

    def finish(self) -> dict | None:
        """Keluarkan sisa pembacaan (dipanggil saat berhenti)."""
        return self._flush()


def simulate_lines(n_rows: int, per_row: int = 6, seed: int = 42,
                   anomaly: bool = True) -> Iterator[str]:
    """Simulator Arduino: per_row pembacaan per jendela 10 menit, dengan anomali opsional."""
    import random

    rnd = random.Random(seed)
    for i in range(n_rows):
        in_anomaly = anomaly and int(n_rows * 0.55) <= i < int(n_rows * 0.55) + 6
        for _ in range(per_row):
            tds = 180 + rnd.gauss(0, 5) + (350 if in_anomaly else 0)
            turb = 8 + rnd.gauss(0, 1) + (80 if in_anomaly else 0)
            temp = 27 + rnd.gauss(0, 0.2)
            if rnd.random() < 0.02:
                yield "###RUSAK###"  # baris sampah untuk menguji ketahanan
            else:
                yield f"S1,{tds:.1f},{turb:.1f},{temp:.1f}"


def serial_lines(port: str, baud: int) -> Iterator[str]:
    try:
        import serial  # type: ignore
    except ImportError as exc:
        raise SystemExit("pyserial belum terpasang. Jalankan: pip install pyserial") from exc
    with serial.Serial(port, baud, timeout=2) as ser:
        while True:
            raw = ser.readline()
            if raw:
                yield raw.decode("utf-8", errors="replace").strip()


def run_ingest(
    lines: Iterable[str],
    out_path: Path,
    interval_s: float = 600.0,
    max_rows: int | None = None,
    clock=datetime.now,
    verbose: bool = True,
) -> dict:
    """Baca baris -> agregasi per interval -> tulis CSV. Return statistik sesi."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    agg = IntervalAggregator(interval_s)
    stats = {"lines_total": 0, "lines_bad": 0, "rows_written": 0, "output": str(out_path)}

    with out_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_HEADER)
        writer.writeheader()

        def write(row: dict | None) -> bool:
            if row is None:
                return False
            writer.writerow(row)
            f.flush()
            stats["rows_written"] += 1
            if verbose:
                print(f"  [{stats['rows_written']:>4}] {row['timestamp']} "
                      f"tds={row['tds']} turb={row['turbidity']} temp={row['temperature']}")
            return max_rows is not None and stats["rows_written"] >= max_rows

        try:
            for line in lines:
                stats["lines_total"] += 1
                reading = parse_line(line)
                if reading is None:
                    stats["lines_bad"] += 1
                    continue
                if write(agg.add(clock(), reading)):
                    stats["stopped_at_max_rows"] = True
                    break
        except KeyboardInterrupt:
            print("\n  Dihentikan pengguna (Ctrl+C).")
        finally:
            if not stats.get("stopped_at_max_rows"):
                write(agg.finish())  # sisa buffer hanya bila tidak berhenti karena --rows
    return stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Ingestion Arduino AQUATRACE")
    ap.add_argument("--port", help="port serial, mis. COM3")
    ap.add_argument("--baud", type=int, default=9600)
    ap.add_argument("--simulate", action="store_true", help="pakai simulator, bukan serial")
    ap.add_argument("--fast", action="store_true",
                    help="simulator: lompat waktu (tidak menunggu), 1 dtk virtual per baris")
    ap.add_argument("--rows", type=int, default=None, help="berhenti setelah N baris CSV")
    ap.add_argument("--interval", type=float, default=600.0, help="jendela agregasi (dtk)")
    ap.add_argument("--out-dir", type=Path, default=RAW_DIR)
    args = ap.parse_args(argv)

    if not args.simulate and not args.port:
        ap.error("Isi --port COMx atau pakai --simulate")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = args.out_dir / f"water_quality_raw_{stamp}.csv"

    clock = datetime.now
    if args.simulate:
        n = (args.rows or 30) + 2
        per_row = max(1, int(args.interval // 100)) if args.fast else 6
        lines = simulate_lines(n, per_row=per_row)
        if args.fast:
            t = {"now": datetime(2026, 11, 1, 6, 0, 0)}

            def clock() -> datetime:  # noqa: E306
                t["now"] += timedelta(seconds=args.interval / per_row)
                return t["now"]
        else:
            lines = _paced(lines, delay_s=args.interval / per_row)
    else:
        lines = serial_lines(args.port, args.baud)

    print(f"AQUATRACE ingest -> {out_path}")
    stats = run_ingest(lines, out_path, args.interval, args.rows, clock=clock)
    print(f"Selesai: {stats['rows_written']} baris CSV, "
          f"{stats['lines_bad']} baris rusak dari {stats['lines_total']}.")
    return 0


def _paced(lines: Iterable[str], delay_s: float) -> Iterator[str]:
    for line in lines:
        time.sleep(delay_s)
        yield line


if __name__ == "__main__":
    sys.exit(main())
