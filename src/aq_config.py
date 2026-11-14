"""
AQUATRACE - src/aq_config.py
Konfigurasi terpusat (satu sumber kebenaran).

Sebelumnya STATIONS_ORDER / CHAINAGE_KM diulang di 5+ file dan ambang z di 3 file.
Ubah nilai di SINI, semua modul ikut berubah.

PENTING (integritas ilmiah):
- Hanya S1 yang stasiun fisik. S2-S5 adalah SIMULASI turunan S1.
- FLOW_VELOCITY_M_S adalah ASUMSI simulasi, BUKAN hasil pengukuran.
"""

from __future__ import annotations

# ------------------------------------------------------------
# Stasiun
# ------------------------------------------------------------
STATIONS_ORDER = ["S1", "S2", "S3", "S4", "S5"]
PHYSICAL_STATIONS = ["S1"]  # selain ini = virtual/simulasi

# Jarak dari hulu (km) sepanjang sungai (sesuai gis/stations.geojson)
CHAINAGE_KM = {
    "S1": 0.0,
    "S2": 1.0,
    "S3": 2.5,
    "S4": 4.0,
    "S5": 6.0,
}

# ------------------------------------------------------------
# Deteksi anomali (Modified Z-Score)
# ------------------------------------------------------------
WARNING_ABS_Z = 2.0
ANOMALY_ABS_Z = 3.0
MIN_CONSECUTIVE = 2
EVENT_WINDOW_TOLERANCE_MINUTES = 40.0

# ------------------------------------------------------------
# ASUMSI SIMULASI STASIUN VIRTUAL (bukan pengukuran!)
# ------------------------------------------------------------
SAMPLING_INTERVAL_MIN = 10.0

# Kecepatan rambat anomali yang DIASUMSIKAN untuk simulasi S2-S5.
# 2.5 m/s dipilih agar lag = 1,2,3,4 sampel pada interval 10 menit
# (perilaku lama dipertahankan). Ini CEPAT untuk sungai nyata; ganti dengan
# kecepatan aliran terukur (mis. dari pelampung/ADV) bila data lapangan ada.
FLOW_VELOCITY_M_S = 2.5

# Atenuasi amplitudo & jendela dispersi per stasiun virtual (asumsi)
ATTENUATION = {"S1": 1.00, "S2": 0.90, "S3": 0.75, "S4": 0.60, "S5": 0.45}
DISPERSION_WINDOW = {"S1": 1, "S2": 1, "S3": 2, "S4": 2, "S5": 3}


def lag_samples_from_velocity(
    chainage_km: float,
    velocity_m_s: float = FLOW_VELOCITY_M_S,
    interval_min: float = SAMPLING_INTERVAL_MIN,
) -> int:
    """Lag (jumlah sampel) = jarak / (kecepatan x interval), dibulatkan."""
    if velocity_m_s <= 0 or interval_min <= 0:
        raise ValueError("velocity_m_s dan interval_min harus > 0")
    meters = float(chainage_km) * 1000.0
    return int(round(meters / (velocity_m_s * interval_min * 60.0)))


def build_station_config(velocity_m_s: float = FLOW_VELOCITY_M_S) -> dict:
    """Bangun konfigurasi stasiun virtual dari asumsi di atas."""
    cfg = {}
    for st in STATIONS_ORDER:
        cfg[st] = {
            "lag": lag_samples_from_velocity(CHAINAGE_KM[st], velocity_m_s),
            "attenuation": ATTENUATION[st],
            "dispersion_window": DISPERSION_WINDOW[st],
            "type": "physical" if st in PHYSICAL_STATIONS else "virtual",
        }
    return cfg


# ------------------------------------------------------------
# Ambang dampak nowcasting (PROVISIONAL - belum dibandingkan baku mutu)
# ------------------------------------------------------------
IMPACT_THRESHOLDS = {
    "tds": {"low": 300.0, "high": 500.0},
    "turbidity": {"low": 25.0, "high": 50.0},
}
TEMP_DELTA_THRESHOLDS = {"low": 1.0, "high": 2.0}
MIN_SAMPLES_PER_HOUR = 6  # minimum sampel agar median per-jam dipakai
