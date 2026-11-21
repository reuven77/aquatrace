"""
AQUATRACE - src/evaluation.py
Evaluasi KUANTITATIF lokalisasi ruas kandidat dengan skenario sintetis
yang posisi sumbernya DIKETAHUI (ground truth dari simulator).

Ide: buat banyak skenario acak (sumber di ruas acak, kecepatan acak, amplitudo
acak, noise acak) -> jalankan deteksi anomali -> event -> source_reach ->
bandingkan ruas kandidat dengan ruas sebenarnya.

Yang diukur:
  * exact_accuracy     : ruas kandidat == ruas sebenarnya
  * adjacent_accuracy  : selisih <= 1 ruas
  * detection_rate     : skenario yang terdeteksi sama sekali
  * velocity error     : estimasi vs kecepatan sebenarnya (kecepatan sebenarnya
                         diacak 1.5-3.5 m/s, TIDAK sama dengan asumsi aq_config,
                         supaya tidak sirkular)
  * confusion          : ruas sebenarnya -> ruas ditebak

BATASAN: ini evaluasi pada DATA SINTETIS. Hasilnya menunjukkan apakah ALGORITMA
konsisten pada kondisi ideal berinterval 10 menit; BUKAN akurasi di sungai nyata.
`data_label` tidak dipakai.

Pakai:  python src\\evaluation.py [--n 200] [--seed 42]
Output: data/processed/evaluation_report.json
"""

from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

import aq_config
from anomaly_detection import run_anomaly_detection
from baseline import compute_baseline
from event_segmentation import run_event_segmentation
from source_reach import _first_station_from_detection_times, _reach_from_first_station, run_source_reach

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_JSON = ROOT / "data" / "processed" / "evaluation_report.json"

N_SAMPLES = 200
INTERVAL_MIN = aq_config.SAMPLING_INTERVAL_MIN
TRUE_REACHES = ["hulu S1", "S1-S2", "S2-S3", "S3-S4", "S4-S5"]
# batas ruas (km): hulu S1 = [-2, 0], S1-S2 = [0, 1], ...
_REACH_BOUNDS = {
    "hulu S1": (-2.0, 0.0),
    "S1-S2": (0.0, 1.5),
    "S2-S3": (1.5, 3.0),
    "S3-S4": (3.0, 4.5),
    "S4-S5": (4.5, 6.0),
}


def simulate_scenario(
    true_reach: str,
    rng: np.random.Generator,
) -> tuple[pd.DataFrame, dict[str, float]]:
    """Satu skenario: pulsa pencemar dilepas di titik acak dalam ruas `true_reach`."""
    lo, hi = _REACH_BOUNDS[true_reach]
    x_km = float(rng.uniform(lo, hi))
    velocity = float(rng.uniform(1.5, 3.5))
    amp_tds = float(rng.uniform(250.0, 500.0))
    amp_turb = float(rng.uniform(50.0, 120.0))
    decay_per_km = float(rng.uniform(0.10, 0.30))
    width = int(rng.integers(8, 17))
    t0 = int(rng.integers(60, 110))

    ts = pd.date_range("2026-11-01 06:00", periods=N_SAMPLES, freq=f"{int(INTERVAL_MIN)}min")
    hours = np.arange(N_SAMPLES) * INTERVAL_MIN / 60.0
    rows = []
    for st in aq_config.STATIONS_ORDER:
        tds = 180.0 + rng.normal(0, 5.0, N_SAMPLES)
        turb = 8.0 + rng.normal(0, 1.0, N_SAMPLES)
        temp = 27.0 + 2.0 * np.sin(2 * np.pi * (hours - 9.0) / 24.0) + rng.normal(0, 0.2, N_SAMPLES)

        d_km = aq_config.CHAINAGE_KM[st] - x_km
        if d_km >= 0:  # stasiun di hilir titik pelepasan
            lag = d_km * 1000.0 / velocity / 60.0 / INTERVAL_MIN  # sampel (kontinu)
            start = t0 + int(round(lag)) + int(rng.integers(-1, 2))  # jitter +-1 sampel
            factor = math.exp(-decay_per_km * d_km)
            for k in range(width):
                i = start + k
                if 0 <= i < N_SAMPLES:
                    shape = math.sin(math.pi * (k + 0.5) / width)  # pulsa halus
                    tds[i] += amp_tds * factor * shape
                    turb[i] += amp_turb * factor * shape
        rows.append(pd.DataFrame({
            "timestamp": ts, "station_id": st,
            "tds": tds.clip(min=0), "turbidity": turb.clip(min=0), "temperature": temp,
        }))
    df = pd.concat(rows, ignore_index=True)
    truth = {"x_km": x_km, "velocity_m_s": velocity}
    return df, truth


def evaluate_one(df: pd.DataFrame) -> dict[str, Any]:
    """Jalankan deteksi -> event -> source_reach pada satu skenario."""
    baseline = {"parameters": compute_baseline(df)}
    detected, _ = run_anomaly_detection(df, baseline)
    events_df = run_event_segmentation(detected)
    report = run_source_reach(detected, events_df)

    det_times = {
        st: pd.Timestamp(ts)
        for st, ts in report.get("station_detection_times_global", {}).items()
    }
    if not det_times:
        return {"detected": False, "predicted_reach": None, "velocity_est": None}

    first = _first_station_from_detection_times(det_times)
    predicted = _reach_from_first_station(first)

    vel = None
    for ev in report.get("events", []):
        v = ev.get("propagation_velocity_m_per_s")
        if v is not None and math.isfinite(float(v)):
            vel = float(v)
            break
    return {"detected": True, "predicted_reach": predicted, "velocity_est": vel}


def run_evaluation(n_scenarios: int = 200, seed: int = 42) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    per_reach = max(1, n_scenarios // len(TRUE_REACHES))

    records = []
    for true_reach in TRUE_REACHES:
        for _ in range(per_reach):
            df, truth = simulate_scenario(true_reach, rng)
            res = evaluate_one(df)
            records.append({"true_reach": true_reach, **truth, **res})

    order = {r: i for i, r in enumerate(TRUE_REACHES)}
    exact = adjacent = detected = 0
    confusion: dict[str, dict[str, int]] = {r: {} for r in TRUE_REACHES}
    vel_err = []
    for r in records:
        if not r["detected"]:
            confusion[r["true_reach"]]["tidak terdeteksi"] = confusion[r["true_reach"]].get("tidak terdeteksi", 0) + 1
            continue
        detected += 1
        pred = r["predicted_reach"]
        confusion[r["true_reach"]][str(pred)] = confusion[r["true_reach"]].get(str(pred), 0) + 1
        if pred == r["true_reach"]:
            exact += 1
        if pred in order and abs(order[pred] - order[r["true_reach"]]) <= 1:
            adjacent += 1
        if r["velocity_est"] is not None:
            vel_err.append(r["velocity_est"] - r["velocity_m_s"])

    n = len(records)
    per_reach_acc = {
        t: round(confusion[t].get(t, 0) / per_reach, 3) for t in TRUE_REACHES
    }
    return {
        "schema_version": "1.0",
        "module": "evaluation",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "evaluation_type": "synthetic_scenarios_known_truth (BUKAN validasi sungai nyata)",
        "n_scenarios": n,
        "seed": seed,
        "detection_rate": round(detected / n, 3),
        "exact_accuracy": round(exact / n, 3),
        "adjacent_accuracy": round(adjacent / n, 3),
        "per_reach_exact_accuracy": per_reach_acc,
        "confusion": confusion,
        "velocity_error_m_per_s": {
            "n": len(vel_err),
            "mean": round(float(np.mean(vel_err)), 3) if vel_err else None,
            "mean_abs": round(float(np.mean(np.abs(vel_err))), 3) if vel_err else None,
            "note": "kecepatan sebenarnya diacak 1.5-3.5 m/s, tidak sama dengan asumsi aq_config.",
        },
        "notes": [
            "Interval sampling 10 menit membatasi resolusi: sumber yang dekat satu stasiun bisa jatuh ke ruas tetangga.",
            "Akurasi pada data sintetis ideal adalah BATAS ATAS; sungai nyata biasanya lebih buruk.",
            "data_label tidak dipakai.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluasi lokalisasi ruas AQUATRACE")
    parser.add_argument("--n", type=int, default=200, help="jumlah skenario total")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    result = run_evaluation(args.n, args.seed)
    OUTPUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_JSON.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")

    print("=======================================================")
    print("  AQUATRACE -- Evaluasi Lokalisasi Ruas (data sintetis)")
    print("=======================================================")
    print(f"  Skenario           : {result['n_scenarios']} (seed {args.seed})")
    print(f"  Detection rate     : {result['detection_rate']:.1%}")
    print(f"  Exact accuracy     : {result['exact_accuracy']:.1%}")
    print(f"  Adjacent (+-1 ruas): {result['adjacent_accuracy']:.1%}")
    for reach, acc in result["per_reach_exact_accuracy"].items():
        print(f"    {reach:<8}: {acc:.1%}   -> {result['confusion'][reach]}")
    ve = result["velocity_error_m_per_s"]
    print(f"  Error kecepatan    : mean {ve['mean']}  mean|.| {ve['mean_abs']} m/s")
    print(f"  Output -> {OUTPUT_JSON}")
    print("=======================================================")


if __name__ == "__main__":
    main()
