from __future__ import annotations
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PROC = ROOT / "data" / "processed"
OUT = ROOT / "output" / "plots"
OUT.mkdir(parents=True, exist_ok=True)

all_df = pd.read_csv(PROC / "all_stations_processed.csv", parse_dates=["timestamp"])
anom_df = pd.read_csv(PROC / "anomaly_detected.csv", parse_dates=["timestamp"])
fc_df = pd.read_csv(PROC / "forecast.csv", parse_dates=["generated_at"])

s1_all = all_df[all_df["station_id"] == "S1"].sort_values("timestamp")
s1_anom = anom_df[anom_df["station_id"] == "S1"].sort_values("timestamp")

# 01 time series turbidity S1 + highlight anomali
fig, ax = plt.subplots(figsize=(10, 4))
ax.plot(s1_all["timestamp"], s1_all["turbidity"], color="#0f3d56", lw=1.5, label="Turbidity S1")
mask = s1_anom["anomaly_final_flag"].astype(str).str.lower().isin(["true", "1"])
if mask.any():
    ax.scatter(s1_anom.loc[mask, "timestamp"], s1_anom.loc[mask, "turbidity"],
               color="#dc2626", s=28, zorder=5, label="Anomali terdeteksi")
ax.axhline(25, color="#ca8a04", ls="--", lw=1, label="Ambang sedang (25)")
ax.axhline(50, color="#dc2626", ls="--", lw=1, label="Ambang tinggi (50)")
ax.set_xlabel("Waktu"); ax.set_ylabel("Turbidity (NTU)")
ax.set_title("AQUATRACE - Time Series Turbidity Stasiun S1 (data sintetis)")
ax.legend(fontsize=8); fig.autofmt_xdate(); fig.tight_layout()
fig.savefig(OUT / "01_timeseries_s1_turbidity.png", dpi=150); plt.close(fig)

# 02 modified z-score S1 + ambang
fig, ax = plt.subplots(figsize=(10, 4))
ax.plot(s1_anom["timestamp"], s1_anom["max_abs_z"].abs(), color="#7c3aed", lw=1.5,
        label="|z| maksimum S1")
ax.axhline(2, color="#ca8a04", ls="--", lw=1, label="Warning (|z|=2)")
ax.axhline(3, color="#dc2626", ls="--", lw=1, label="Anomali (|z|=3)")
ax.set_xlabel("Waktu"); ax.set_ylabel("Modified z-score")
ax.set_title("AQUATRACE - Deteksi Anomali Berbasis Modified Z-Score (S1)")
ax.legend(fontsize=8); fig.autofmt_xdate(); fig.tight_layout()
fig.savefig(OUT / "02_zscore_s1.png", dpi=150); plt.close(fig)

# 03 atenuasi peak antar stasiun
peaks = all_df.groupby("station_id")["max_abs_z"].max().reindex(["S1","S2","S3","S4","S5"])
fig, ax = plt.subplots(figsize=(7, 4))
bars = ax.bar(peaks.index.astype(str), peaks.values,
              color=["#dc2626","#ea580c","#ca8a04","#16a34a","#0f766e"])
for b, v in zip(bars, peaks.values):
    ax.text(b.get_x()+b.get_width()/2, v, f"{v:.1f}", ha="center", va="bottom", fontsize=9)
ax.set_ylabel("Peak |z|"); ax.set_xlabel("Stasiun (hulu ke hilir)")
ax.set_title("AQUATRACE - Atenuasi Anomali dari Hulu (S1) ke Hilir (S5)")
ax.grid(axis="y", ls=":", alpha=0.4); fig.tight_layout()
fig.savefig(OUT / "03_station_attenuation.png", dpi=150); plt.close(fig)

# 04 nowcasting horizon 20 menit per stasiun
latest_fc = fc_df.sort_values(["generated_at","horizon_minutes"]).groupby("station_id").tail(1)
latest_fc = latest_fc[latest_fc["horizon_minutes"] == 20]
latest_fc = latest_fc.set_index("station_id").reindex(["S1","S2","S3","S4","S5"])
fig, ax = plt.subplots(figsize=(8, 4))
x = range(len(latest_fc))
ax.bar([i-0.2 for i in x], latest_fc["predicted_turbidity"].values, width=0.4,
       label="Prediksi turbidity", color="#2563eb")
ax.bar([i+0.2 for i in x], (latest_fc["predicted_tds"].values/10.0), width=0.4,
       label="Prediksi TDS dibagi 10", color="#16a34a")
ax.set_xticks(list(x)); ax.set_xticklabels(latest_fc.index.astype(str))
ax.axhline(25, color="#ca8a04", ls="--", lw=1, label="Ambang turbidity sedang")
ax.set_ylabel("Nilai prediksi"); ax.set_xlabel("Stasiun")
ax.set_title("AQUATRACE - Nowcasting Dampak Horizon 20 Menit")
ax.legend(fontsize=8); fig.tight_layout()
fig.savefig(OUT / "04_nowcasting_20min.png", dpi=150); plt.close(fig)

print("Plot selesai. Folder:", OUT)
for p in sorted(OUT.glob("*.png")):
    print(" -", p.name)