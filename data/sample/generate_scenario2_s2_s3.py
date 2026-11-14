from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path(__file__).resolve().with_name("water_quality_sample.csv")

RNG = np.random.default_rng(20261105)

TIMES = pd.date_range(
    "2026-11-01 06:00:00",
    periods=200,
    freq="10min",
)

STATIONS = ["S1", "S2", "S3", "S4", "S5"]


def anomaly_factor(pos: int, length: int, attenuation: float = 1.0) -> float:
    if length <= 1:
        return 1.0 * attenuation

    x = pos / (length - 1)
    base = 0.85 + 0.25 * np.sin(x * np.pi)
    return float(base * attenuation)


rows = []

for station_id in STATIONS:
    for idx, ts in enumerate(TIMES):
        hour = ts.hour + ts.minute / 60.0

        tds = 180.0 + RNG.normal(0, 2.5)
        turbidity = 8.0 + RNG.normal(0, 0.7)
        temperature = (
            27.0
            + 2.2 * np.sin((hour - 9.0) / 24.0 * 2.0 * np.pi)
            + RNG.normal(0, 0.22)
        )

        data_label = "SYNTHETIC_NORMAL"

        # S1 dan S2 tetap normal.
        # Ini penting agar sumber tidak dianggap di hulu S1 atau ruas S1-S2.

        if station_id == "S3" and 160 <= idx <= 199:
            f = anomaly_factor(idx - 160, length=40, attenuation=1.00)

            tds += f * 300.0 + RNG.normal(0, 4.0)
            turbidity += f * 70.0 + RNG.normal(0, 1.2)
            temperature += f * 1.2 + RNG.normal(0, 0.15)

            data_label = "SYNTHETIC_ANOMALY"

        elif station_id == "S4" and 161 <= idx <= 199:
            f = anomaly_factor(idx - 161, length=39, attenuation=0.75)

            tds += f * 300.0 + RNG.normal(0, 4.0)
            turbidity += f * 70.0 + RNG.normal(0, 1.2)
            temperature += f * 1.2 + RNG.normal(0, 0.15)

            data_label = "SYNTHETIC_ANOMALY"

        elif station_id == "S5" and 162 <= idx <= 199:
            f = anomaly_factor(idx - 162, length=38, attenuation=0.55)

            tds += f * 300.0 + RNG.normal(0, 4.0)
            turbidity += f * 70.0 + RNG.normal(0, 1.2)
            temperature += f * 1.2 + RNG.normal(0, 0.15)

            data_label = "SYNTHETIC_ANOMALY"

        rows.append(
            {
                "timestamp": ts.strftime("%Y-%m-%d %H:%M:%S"),
                "station_id": station_id,
                "tds": round(float(tds), 2),
                "turbidity": round(float(turbidity), 2),
                "temperature": round(float(temperature), 2),
                "data_label": data_label,
            }
        )

df = pd.DataFrame(rows)
df = df.sort_values(["timestamp", "station_id"]).reset_index(drop=True)

df.to_csv(OUT, index=False)

print("=======================================================")
print("  Skenario 2 dibuat: sumber limbah antara S2-S3")
print("=======================================================")
print(f"  Output            : {OUT}")
print(f"  Total baris       : {len(df)}")
print(f"  Stasiun           : {', '.join(STATIONS)}")
print("  Pola anomali      : S1 normal, S2 normal, S3 anomali, S4 menyusul, S5 menyusul")
print("  Jendela anomali   : idx 160-199 untuk S3, 161-199 untuk S4, 162-199 untuk S5")
print("=======================================================")