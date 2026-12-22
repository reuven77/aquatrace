"""
AQUATRACE - src/aq_config.py
Konfigurasi terpusat (satu sumber kebenaran) untuk arsitektur 5 Stasiun (S1-S5)
dan 4 Parameter Kualitas Air (TDS, EC, Turbidity, Temperature).

Alur sistem terbaru:
1. Stasiun S1-S5 menyentuh air, mengakuisisi sensor tiap 30 detik (TDS, suhu, kekeruhan),
   menghitung EC dari TDS & suhu (total 4 parameter), menyimpan ke SD Card,
   dan mengirim via LoRa ke penerima (RX) -> Google Sheets masing-masing stasiun.
2. Web menarik data dari Google Sheets tiap 10 menit.
3. Baseline dihitung dari 30 menit pertama masing-masing stasiun (Median + MAD),
   lalu dihitung Modified Z-Score per stasiun.
4. Danger line:
   - Normal  : |Z| <= 2
   - Waspada : 2 < |Z| < 3
   - Awas    : |Z| >= 3
5. Penentuan kandidat stasiun/ruas bermasalah -> Nowcasting 10 & 20 menit -> Dashboard.
"""

from __future__ import annotations

import math
import os
import re

# ------------------------------------------------------------
# Stasiun (5 Stasiun Fisik S1-S5)
# ------------------------------------------------------------
STATIONS_ORDER = ["S1", "S2", "S3", "S4", "S5"]
PHYSICAL_STATIONS = ["S1", "S2", "S3", "S4", "S5"]

# Jarak dari hulu (km) sepanjang sungai (sesuai gis/stations.geojson)
CHAINAGE_KM = {
    "S1": 0.0,
    "S2": 1.5,
    "S3": 3.0,
    "S4": 4.5,
    "S5": 6.0,
}

# ------------------------------------------------------------
# Parameter Kualitas Air (4 Parameter) & Rumus Konversi EC
# ------------------------------------------------------------
PARAMS = ["tds", "ec", "turbidity", "temperature"]

# Sesuai firmware transmiter.ino:
#   EC25 (uS/cm) = TDS_kal / 0.5
#   EC_aktual    = EC25 * (1.0 + 0.02 * (suhu - 25.0))
TDS_FAKTOR = 0.5
EC_KOEF_SUHU = 0.02


def compute_ec_from_tds_temp(tds: float, temperature: float = 25.0) -> float:
    """Hitung EC aktual (uS/cm) dari TDS (ppm/mg/L) dan suhu (C) sesuai transmiter.ino."""
    try:
        tds_f = float(tds)
    except (TypeError, ValueError):
        return float("nan")
    if not math.isfinite(tds_f):
        return float("nan")
    try:
        temp_f = float(temperature)
        if not math.isfinite(temp_f):
            temp_f = 25.0
    except (TypeError, ValueError):
        temp_f = 25.0

    ec25 = max(0.0, tds_f) / TDS_FAKTOR
    ec = ec25 * (1.0 + EC_KOEF_SUHU * (temp_f - 25.0))
    return max(0.0, ec)


# ------------------------------------------------------------
# Konfigurasi Link Google Sheets per Stasiun (S1-S5)
# ------------------------------------------------------------
# Link S1 menggunakan gid=629271145.
# Link S2-S5 disiapkan kosong ("") sampai link dikirim; juga dapat diisi
# lewat environment variable AQUATRACE_SHEET_URL_S2 .. S5.
S1_DEFAULT_SHEET_URL = (
    "https://docs.google.com/spreadsheets/d/"
    "1biSAKieP7HVAi030iyCSKGNhSGHXtBYPx8MkN_aSWJ0/export?format=csv&gid=629271145"
)


def normalize_sheet_csv_url(url: str | None) -> str:
    """
    Ubah link Google Sheets biasa (/edit?gid=...) menjadi link export CSV
    (/export?format=csv&gid=...) secara otomatis.
    """
    if not url or not str(url).strip():
        return ""
    raw = str(url).strip()
    if "/export?" in raw and "format=csv" in raw:
        return raw
    m_doc = re.search(r"https://docs\.google\.com/spreadsheets/d/([a-zA-Z0-9_-]+)", raw)
    if not m_doc:
        return raw
    doc_id = m_doc.group(1)
    m_gid = re.search(r"[?&#]gid=(\d+)", raw)
    gid = m_gid.group(1) if m_gid else "0"
    return f"https://docs.google.com/spreadsheets/d/{doc_id}/export?format=csv&gid={gid}"


def get_station_sheet_urls() -> dict[str, str]:
    """Ambil mapping stasiun -> URL CSV Google Sheets terbaru."""
    defaults = {
        "S1": S1_DEFAULT_SHEET_URL,
        "S2": "",
        "S3": "",
        "S4": "",
        "S5": "",
    }
    out: dict[str, str] = {}
    for st in STATIONS_ORDER:
        env_val = os.environ.get(f"AQUATRACE_SHEET_URL_{st}")
        chosen = env_val if (env_val is not None and env_val.strip()) else defaults[st]
        out[st] = normalize_sheet_csv_url(chosen)
    return out


STATION_SHEET_URLS: dict[str, str] = get_station_sheet_urls()

# ------------------------------------------------------------
# Baseline 30 Menit Pertama & Danger Line (Modified Z-Score)
# ------------------------------------------------------------
RAW_ACQUISITION_INTERVAL_SEC = 30.0
SAMPLING_INTERVAL_MIN = 10.0
BASELINE_WINDOW_MINUTES = 30.0

# Danger line sesuai diagram sistem:
#   Normal  : |Z| <= 2.0
#   Waspada : 2.0 < |Z| < 3.0
#   Awas    : |Z| >= 3.0
WARNING_ABS_Z = 2.0
ANOMALY_ABS_Z = 3.0
MIN_CONSECUTIVE = 2
EVENT_WINDOW_TOLERANCE_MINUTES = 40.0

# ------------------------------------------------------------
# Parameter Propagasi / Referensi Aliran Sungai (untuk estimasi hilir & opsi simulasi uji)
# ------------------------------------------------------------
FLOW_VELOCITY_M_S = 2.5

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


def build_station_config(
    velocity_m_s: float = FLOW_VELOCITY_M_S,
    physical_stations: list[str] | None = None,
) -> dict:
    """Bangun konfigurasi stasiun untuk referensi propagasi / simulasi skenario."""
    phys = set(PHYSICAL_STATIONS if physical_stations is None else physical_stations)
    cfg = {}
    for st in STATIONS_ORDER:
        cfg[st] = {
            "lag": lag_samples_from_velocity(CHAINAGE_KM[st], velocity_m_s),
            "attenuation": ATTENUATION[st],
            "dispersion_window": DISPERSION_WINDOW[st],
            "type": "physical" if st in phys else "virtual",
        }
    return cfg


# ------------------------------------------------------------
# Ambang dampak nowcasting (PROVISIONAL - 4 Parameter)
# ------------------------------------------------------------
IMPACT_THRESHOLDS = {
    "tds": {"low": 300.0, "high": 500.0},
    "ec": {"low": 600.0, "high": 1000.0},
    "turbidity": {"low": 25.0, "high": 50.0},
}
TEMP_DELTA_THRESHOLDS = {"low": 1.0, "high": 2.0}
MIN_SAMPLES_PER_HOUR = 6
