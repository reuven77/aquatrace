"""
AQUATRACE - src/downstream_impact.py
Nowcasting DAMPAK HILIR: dari anomali yang terdeteksi di stasiun fisik (S1),
perkirakan KAPAN gangguan tiba di stasiun hilir dan SEBERAPA BESAR puncaknya.

Ini fitur inti AQUATRACE ("peringatan dini ke hilir"), berbeda dengan
nowcasting.py yang hanya mengekstrapolasi tren per stasiun.

Model (sederhana & interpretable, semua asumsi ada di aq_config.py):
    waktu_tiba(k)  = waktu_mulai_event + jarak(S_asal -> k) / kecepatan
    puncak(k, p)   = median_p + (puncak_asal_p - median_p) * atenuasi_k / atenuasi_asal
    level dampak   = ambang nowcasting.py pada nilai puncak prediksi

PERINGATAN INTEGRITAS ILMIAH:
Selama S2-S5 adalah stasiun SIMULASI yang dibuat dari asumsi yang sama
(kecepatan & atenuasi), perbandingan prediksi vs 'observasi' hanya
UJI KONSISTENSI (closure test), BUKAN validasi lapangan. Kolom
`evaluation_type` menandai hal ini. Setelah ada stasiun fisik di hilir,
perbandingan yang sama menjadi validasi sungguhan.

Output: data/processed/downstream_impact.csv & .json
"""

from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

import aq_config
from nowcasting import _combine_impact, _parameter_impact_level

ROOT = Path(__file__).resolve().parents[1]
PROCESSED = ROOT / "data" / "processed"
EVENTS_JSON = PROCESSED / "events.json"
BASELINE_JSON = PROCESSED / "baseline.json"
ALL_STATIONS_CSV = PROCESSED / "all_stations_processed.csv"
OUTPUT_CSV = PROCESSED / "downstream_impact.csv"
OUTPUT_JSON = PROCESSED / "downstream_impact.json"

PARAMS = ["tds", "ec", "turbidity", "temperature"]


def _finite_or_none(x: Any) -> Any:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def travel_minutes(from_station: str, to_station: str, velocity_m_s: float) -> float:
    """Waktu tempuh (menit) antar stasiun pada kecepatan asumsi."""
    d_km = aq_config.CHAINAGE_KM[to_station] - aq_config.CHAINAGE_KM[from_station]
    return d_km * 1000.0 / velocity_m_s / 60.0


def predict_downstream(
    event: dict[str, Any],
    baseline_params: dict[str, Any],
    velocity_m_s: float = aq_config.FLOW_VELOCITY_M_S,
) -> list[dict[str, Any]]:
    """Prediksi kedatangan & puncak di semua stasiun di hilir stasiun asal event."""
    origin = str(event["station_id"])
    if origin not in aq_config.CHAINAGE_KM:
        return []
    start = pd.Timestamp(event["start_time"])
    end = pd.Timestamp(event["end_time"])
    att_origin = aq_config.ATTENUATION[origin]

    rows = []
    for st in aq_config.STATIONS_ORDER:
        if aq_config.CHAINAGE_KM[st] <= aq_config.CHAINAGE_KM[origin]:
            continue
        lag_min = travel_minutes(origin, st, velocity_m_s)
        ratio = aq_config.ATTENUATION[st] / att_origin
        row: dict[str, Any] = {
            "event_id": event["event_id"],
            "origin_station": origin,
            "station_id": st,
            "distance_km": aq_config.CHAINAGE_KM[st] - aq_config.CHAINAGE_KM[origin],
            "assumed_velocity_m_per_s": velocity_m_s,
            "predicted_travel_minutes": round(lag_min, 2),
            "predicted_arrival_time": (start + pd.Timedelta(minutes=lag_min)).isoformat(),
            "predicted_end_time": (end + pd.Timedelta(minutes=lag_min)).isoformat(),
        }
        levels = []
        for p in PARAMS:
            if p not in baseline_params:
                if p == "ec" and "tds" in baseline_params:
                    t_med = float(baseline_params.get("temperature", {}).get("median", 25.0))
                    med = aq_config.compute_ec_from_tds_temp(float(baseline_params["tds"]["median"]), t_med)
                else:
                    row[f"predicted_peak_{p}"] = None
                    continue
            else:
                med = float(baseline_params[p]["median"])
            peak_origin = _finite_or_none(event.get(f"peak_{p}"))
            if peak_origin is None:
                row[f"predicted_peak_{p}"] = None
                continue
            predicted = med + (peak_origin - med) * ratio
            if p in ("tds", "ec", "turbidity"):
                predicted = max(predicted, 0.0)
            row[f"predicted_peak_{p}"] = round(predicted, 3)
            levels.append(_parameter_impact_level(p, predicted, med))
        row["predicted_impact_level"] = _combine_impact(levels) if levels else "rendah"
        rows.append(row)
    return rows


def compare_with_observed(
    predictions: list[dict[str, Any]],
    all_df: pd.DataFrame,
    tolerance_min: float = aq_config.EVENT_WINDOW_TOLERANCE_MINUTES,
) -> list[dict[str, Any]]:
    """Bandingkan prediksi dengan data stasiun hilir (observasi atau simulasi)."""
    out = []
    for row in predictions:
        st = row["station_id"]
        t_pred = pd.Timestamp(row["predicted_arrival_time"])
        t_end = pd.Timestamp(row["predicted_end_time"])
        sub = all_df[all_df["station_id"] == st]
        win = sub[
            (sub["timestamp"] >= t_pred - pd.Timedelta(minutes=tolerance_min))
            & (sub["timestamp"] <= t_end + pd.Timedelta(minutes=tolerance_min))
        ]
        hits = win[win["anomaly_final_flag"].astype(bool)]
        merged = dict(row)
        is_phys_obs = (
            "station_type" in sub.columns
            and not sub.empty
            and (sub["station_type"].astype(str).str.lower() == "physical").any()
        )
        merged["evaluation_type"] = (
            "validation_physical_station"
            if is_phys_obs
            else "closure_test_on_simulated_data"
        )
        if hits.empty:
            merged.update({"observed_arrival_time": None, "arrival_error_minutes": None,
                           "observed_detected": False})
        else:
            t_obs = hits["timestamp"].min()
            merged["observed_arrival_time"] = t_obs.isoformat()
            merged["arrival_error_minutes"] = round((t_obs - t_pred).total_seconds() / 60.0, 2)
            merged["observed_detected"] = True
            for p in ("tds", "turbidity"):
                obs_peak = float(hits[p].max())
                merged[f"observed_peak_{p}"] = round(obs_peak, 3)
                pred = row.get(f"predicted_peak_{p}")
                if pred:
                    merged[f"peak_error_pct_{p}"] = round(100.0 * (pred - obs_peak) / obs_peak, 1) if obs_peak else None
        out.append(merged)
    return out


def run_downstream_impact(
    events_json: Path = EVENTS_JSON,
    baseline_json: Path = BASELINE_JSON,
    all_csv: Path = ALL_STATIONS_CSV,
    velocity_m_s: float = aq_config.FLOW_VELOCITY_M_S,
) -> dict[str, Any]:
    events = json.loads(Path(events_json).read_text(encoding="utf-8")).get("events", [])
    baseline = json.loads(Path(baseline_json).read_text(encoding="utf-8"))
    base_params = baseline.get("parameters", baseline)
    all_df = pd.read_csv(all_csv, parse_dates=["timestamp"])

    rows: list[dict[str, Any]] = []
    for ev in events:
        if ev["station_id"] not in aq_config.PHYSICAL_STATIONS:
            continue  # prediksi hilir hanya dari stasiun fisik
        preds = predict_downstream(ev, base_params, velocity_m_s)
        rows.extend(compare_with_observed(preds, all_df))

    errs = [r["arrival_error_minutes"] for r in rows if r.get("arrival_error_minutes") is not None]
    summary = {
        "n_predictions": len(rows),
        "n_detected": int(sum(1 for r in rows if r.get("observed_detected"))),
        "mean_abs_arrival_error_minutes": round(sum(abs(e) for e in errs) / len(errs), 2) if errs else None,
    }
    return {
        "schema_version": "1.0",
        "module": "downstream_impact",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "assumed_flow_velocity_m_per_s": velocity_m_s,
        "summary": summary,
        "predictions": rows,
        "notes": [
            "Prediksi memakai asumsi kecepatan & atenuasi di aq_config.py (bukan pengukuran).",
            "evaluation_type=closure_test_on_simulated_data berarti S2-S5 simulasi: uji konsistensi, bukan validasi lapangan.",
            "data_label tidak dipakai.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Nowcasting dampak hilir AQUATRACE")
    parser.add_argument("--velocity", type=float, default=aq_config.FLOW_VELOCITY_M_S,
                        help="kecepatan aliran asumsi (m/s)")
    args = parser.parse_args()

    result = run_downstream_impact(velocity_m_s=args.velocity)
    OUTPUT_JSON.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    pd.DataFrame(result["predictions"]).to_csv(OUTPUT_CSV, index=False)

    print("=======================================================")
    print("  AQUATRACE -- Downstream Impact Nowcasting")
    print("=======================================================")
    s = result["summary"]
    print(f"  Kecepatan asumsi : {args.velocity} m/s")
    print(f"  Prediksi         : {s['n_predictions']}  (terdeteksi: {s['n_detected']})")
    print(f"  MAE waktu tiba   : {s['mean_abs_arrival_error_minutes']} menit (closure test)")
    for r in result["predictions"]:
        print(f"  {r['event_id']} {r['origin_station']}->{r['station_id']}: "
              f"tiba {r['predicted_arrival_time'][11:16]}, dampak {r['predicted_impact_level']}, "
              f"selisih obs {r.get('arrival_error_minutes')} mnt")
    print(f"  Output -> {OUTPUT_JSON}")
    print("=======================================================")


if __name__ == "__main__":
    main()
