"""
AQUATRACE - src/auto_ingest.py
==============================
Orkestrator background ingestion otomatis Google Sheets (5 stasiun S1-S5) tiap 10 menit
dan pembaruan pipeline AQUATRACE.
"""

from __future__ import annotations

import math
import os
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
RAW_DIR = ROOT / "data" / "raw"
PROCESSED_DIR = ROOT / "data" / "processed"

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

DEFAULT_INGEST_INTERVAL_SEC: int = 600  # 10 menit sesuai diagram sistem

_LOCK = threading.Lock()
_THREAD: threading.Thread | None = None
_STOP_EVENT = threading.Event()
_IS_AUTO_RUNNING: bool = False
_INTERVAL_SEC: int = DEFAULT_INGEST_INTERVAL_SEC
_NEXT_TARGET_TS: float = 0.0

_STATE: dict[str, Any] = {
    "last_ingest_at": None,
    "last_ingest_status": "IDLE",  # "IDLE", "RUNNING", "OK", "ERROR", "COMMISSIONING"
    "last_ingest_error": None,
    "last_ingest_duration_s": None,
    "ingest_count_total": 0,
    "note": "Menunggu siklus ingest pertama.",
    "stats": None,
}


def run_pipeline_steps(input_csv: Path, verbose: bool = False) -> None:
    """
    Menjalankan seluruh tahapan analisis AQUATRACE untuk 5 stasiun secara in-process.
    """
    import preprocessing
    import baseline
    import anomaly_detection
    import virtual_stations
    import event_segmentation
    import nowcasting
    import source_reach
    import source_point
    import uncertainty
    import export_json
    import downstream_impact

    preprocessing.run_preprocessing(str(input_csv), str(PROCESSED_DIR))

    baseline.run_baseline(
        str(PROCESSED_DIR / "water_quality_processed.csv"),
        str(PROCESSED_DIR / "baseline.json"),
    )

    anomaly_detection.main()
    virtual_stations.main()
    event_segmentation.main()
    nowcasting.main()
    source_reach.main()
    source_point.main()
    uncertainty.main()
    export_json.main()
    downstream_impact.main()


def _all_active_stations_commissioning(df_raw: Any, ingest_sheet_mod: Any) -> bool:
    """True jika seluruh stasiun yang memiliki data berada dalam mode commissioning."""
    if df_raw is None or len(df_raw) == 0:
        return False
    if "station_id" not in df_raw.columns:
        return bool(ingest_sheet_mod._detect_commissioning_mode(df_raw))
    groups = list(df_raw.groupby("station_id"))
    if not groups:
        return False
    return all(bool(ingest_sheet_mod._detect_commissioning_mode(grp)) for _, grp in groups)


def run_ingest_cycle(
    url: str | None = None,
    local_csv_path: Path | None = None,
    station_urls: dict[str, str] | None = None,
    verbose: bool = True,
) -> dict[str, Any]:
    """
    Menjalankan satu siklus lengkap ingestion (5 stasiun S1-S5) dan pembaruan pipeline:
    1. Jika local_csv_path atau url tunggal diberikan -> panggil run_ingest_sheet.
       Jika tidak -> panggil run_ingest_all_stations (S1-S5, lewati yang link-nya belum ada).
    2. Jika seluruh stasiun aktif masih commissioning -> tahan perhitungan hilir.
    3. Jika minimal satu stasiun aktif normal -> jalankan pipeline 5 stasiun.
    """
    global _STATE
    import ingest_sheet
    import pandas as pd

    t0 = time.time()

    with _LOCK:
        _STATE["last_ingest_status"] = "RUNNING"
        _STATE["last_ingest_error"] = None

    try:
        if local_csv_path is not None or url is not None:
            target_url = url or ingest_sheet.DEFAULT_SHEET_URL
            stats = ingest_sheet.run_ingest_sheet(
                url=target_url,
                local_csv_path=local_csv_path,
                verbose=verbose,
            )
        else:
            stats = ingest_sheet.run_ingest_all_stations(
                station_urls=station_urls,
                verbose=verbose,
            )

        latest_csv = Path(stats["latest_file"])
        df_raw = pd.read_csv(latest_csv)
        is_comm = _all_active_stations_commissioning(df_raw, ingest_sheet)

        if is_comm:
            msg = "Commissioning mode: hilir dilewati (sensor belum di air)."
            if verbose:
                print(f"[Auto Ingest] {msg}")
            with _LOCK:
                _STATE["last_ingest_at"] = datetime.now().isoformat()
                _STATE["last_ingest_status"] = "COMMISSIONING"
                _STATE["last_ingest_error"] = None
                _STATE["ingest_count_total"] += 1
                _STATE["last_ingest_duration_s"] = round(time.time() - t0, 3)
                _STATE["note"] = msg
                _STATE["stats"] = stats
        else:
            if verbose:
                print("[Auto Ingest] Memperbarui pipeline analisis 5 stasiun...")
            run_pipeline_steps(latest_csv, verbose=verbose)
            with _LOCK:
                _STATE["last_ingest_at"] = datetime.now().isoformat()
                _STATE["last_ingest_status"] = "OK"
                _STATE["last_ingest_error"] = None
                _STATE["ingest_count_total"] += 1
                _STATE["last_ingest_duration_s"] = round(time.time() - t0, 3)
                _STATE["note"] = "Pipeline berhasil diperbarui dari sheet."
                _STATE["stats"] = stats

    except Exception as exc:  # noqa: BLE001
        err_msg = str(exc)
        print(f"[Auto Ingest ERROR] Gagal siklus ingest: {err_msg}")
        with _LOCK:
            _STATE["last_ingest_at"] = datetime.now().isoformat()
            _STATE["last_ingest_status"] = "ERROR"
            _STATE["last_ingest_error"] = err_msg
            _STATE["ingest_count_total"] += 1
            _STATE["last_ingest_duration_s"] = round(time.time() - t0, 3)
            _STATE["note"] = f"Error ingest: {err_msg}"

    return get_status()


def _loop() -> None:
    """Loop internal thread daemon yang berjalan tiap 10 menit di latar belakang."""
    global _NEXT_TARGET_TS, _IS_AUTO_RUNNING

    while not _STOP_EVENT.is_set():
        with _LOCK:
            _NEXT_TARGET_TS = time.time() + _INTERVAL_SEC

        while time.time() < _NEXT_TARGET_TS:
            if _STOP_EVENT.wait(timeout=1.0):
                break

        if _STOP_EVENT.is_set():
            break

        try:
            run_ingest_cycle(verbose=False)
        except Exception as exc:  # noqa: BLE001
            print(f"[Auto Ingest] Eksepsi tidak tertangani di background loop: {exc}")
            with _LOCK:
                _STATE["last_ingest_status"] = "ERROR"
                _STATE["last_ingest_error"] = str(exc)

    with _LOCK:
        _IS_AUTO_RUNNING = False
        _NEXT_TARGET_TS = 0.0


def start_background(interval_sec: int | None = None) -> bool:
    """Memulai thread background daemon untuk auto-ingest periodik (default 10 menit)."""
    global _THREAD, _INTERVAL_SEC, _IS_AUTO_RUNNING, _NEXT_TARGET_TS

    if interval_sec is not None and interval_sec > 0:
        _INTERVAL_SEC = interval_sec
    else:
        _INTERVAL_SEC = int(
            os.environ.get("AQUATRACE_INGEST_INTERVAL_SEC", str(DEFAULT_INGEST_INTERVAL_SEC))
        )

    with _LOCK:
        if _THREAD is not None and _THREAD.is_alive():
            return True

        _STOP_EVENT.clear()
        _IS_AUTO_RUNNING = True
        _NEXT_TARGET_TS = time.time() + _INTERVAL_SEC

        _THREAD = threading.Thread(
            target=_loop,
            daemon=True,
            name="AquatraceAutoIngestThread",
        )
        _THREAD.start()
        print(
            f"[Auto Ingest] Background ingestion aktif (interval {_INTERVAL_SEC}s / {_INTERVAL_SEC // 60} menit)."
        )
        return True


def stop_background(timeout: float = 5.0) -> None:
    """Menghentikan thread background daemon secara aman dan bersih."""
    global _THREAD, _IS_AUTO_RUNNING
    _STOP_EVENT.set()
    if _THREAD is not None and _THREAD.is_alive():
        _THREAD.join(timeout=timeout)
        _THREAD = None
    with _LOCK:
        _IS_AUTO_RUNNING = False
        _NEXT_TARGET_TS = 0.0


def get_status() -> dict[str, Any]:
    """Mengambil salinan status operasional ingestion saat ini untuk API web."""
    with _LOCK:
        now = time.time()
        if _IS_AUTO_RUNNING and _NEXT_TARGET_TS > 0:
            next_sec = max(0, int(math.ceil(_NEXT_TARGET_TS - now)))
        else:
            next_sec = 0

        return {
            "last_ingest_at": _STATE["last_ingest_at"],
            "last_ingest_status": _STATE["last_ingest_status"],
            "last_ingest_error": _STATE["last_ingest_error"],
            "next_ingest_in_sec": next_sec,
            "ingest_count_total": _STATE["ingest_count_total"],
            "is_auto_running": _IS_AUTO_RUNNING,
            "interval_sec": _INTERVAL_SEC,
            "last_ingest_duration_s": _STATE.get("last_ingest_duration_s"),
            "note": _STATE.get("note"),
            "stats": _STATE.get("stats"),
        }


def reset_state_for_testing() -> None:
    """Helper untuk unit test agar state dapat di-reset kembali ke nilai awal."""
    global _STATE, _IS_AUTO_RUNNING, _NEXT_TARGET_TS, _INTERVAL_SEC
    stop_background(timeout=2.0)
    with _LOCK:
        _STATE = {
            "last_ingest_at": None,
            "last_ingest_status": "IDLE",
            "last_ingest_error": None,
            "last_ingest_duration_s": None,
            "ingest_count_total": 0,
            "note": "Menunggu siklus ingest pertama.",
            "stats": None,
        }
        _IS_AUTO_RUNNING = False
        _NEXT_TARGET_TS = 0.0
        _INTERVAL_SEC = DEFAULT_INGEST_INTERVAL_SEC
