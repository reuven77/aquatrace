"""
AQUATRACE — Generator Dataset Sintetis
======================================
Script ini menghasilkan data kualitas air sintetis (buatan) untuk
keperluan pengembangan dan pengujian sistem AQUATRACE.

PERINGATAN ILMIAH:
  Semua data yang dihasilkan oleh script ini adalah DATA SINTETIS.
  Data ini BUKAN pengukuran fisik nyata dari sensor Arduino.
  Data ini HANYA digunakan untuk pengembangan dan pengujian kode.

Referensi rentang nilai realistis untuk sungai di Indonesia:
  TDS        : 50–500 mg/L (normal), hingga 1200 (anomali)
  Turbidity  : 1–50 NTU (normal), hingga 300 (anomali/banjir)
  Temperature: 24–32 °C (sungai tropis normal)

Output:
  data/sample/water_quality_sample.csv
"""

import csv
import random
import math
from datetime import datetime, timedelta
import os

# ============================================================
# KONFIGURASI GENERATOR
# ============================================================

# Titik awal timestamp: 1 November 2026 pukul 06:00 WIB
START_TIME = datetime(2026, 11, 1, 6, 0, 0)

# Interval antar pengukuran: 10 menit
INTERVAL_MINUTES = 10

# Jumlah baris data yang akan dibuat: 200 baris = ~33 jam data
NUM_ROWS = 200

# Stasiun fisik (hanya S1 untuk tahap ini)
STATION_ID = "S1"
# Koordinat GPS stasiun fisik (DUMMY: None dulu).
# Nanti cukup isi angka lintang/bujur nyata S1 di dua dict ini; kolom GPS
# di CSV akan otomatis terisi. Stasiun virtual tidak punya GPS fisik (tetap None).
STATION_GPS_LAT = {"S1": -6.204036}
STATION_GPS_LON = {"S1": 106.622612}

# Nilai baseline (nilai normal) untuk setiap parameter
BASELINE_TDS = 180.0          # mg/L — nilai TDS normal sungai
BASELINE_TURBIDITY = 8.0      # NTU — nilai kekeruhan normal
BASELINE_TEMPERATURE = 27.5   # °C  — suhu normal sungai tropis

# Simpangan acak (noise) untuk setiap parameter
NOISE_TDS = 15.0              # ± variasi TDS normal
NOISE_TURBIDITY = 2.5         # ± variasi kekeruhan normal
NOISE_TEMPERATURE = 0.8       # ± variasi suhu normal

# ============================================================
# FUNGSI GENERATOR
# ============================================================

def generate_synthetic_row(row_index, timestamp):
    """
    Menghasilkan satu baris data kualitas air sintetis.

    Parameter:
        row_index (int): Nomor urut baris (0-indexed)
        timestamp (datetime): Waktu pengukuran

    Return:
        dict: Satu baris data dengan kolom timestamp, station_id,
              tds, turbidity, temperature
    """
    # Gunakan seed acak agar data bervariasi tapi konsisten
    random.seed(row_index * 7 + 42)

    # --- Simulasi pola harian (diurnal pattern) ---
    # Suhu sungai sedikit naik di siang hari dan turun di malam hari.
    # Kita pakai fungsi sinus untuk mensimulasikan pola ini.
    hour = timestamp.hour + timestamp.minute / 60.0
    # Puncak suhu sekitar jam 14:00, terendah sekitar jam 02:00
    diurnal_temp = 1.5 * math.sin(2 * math.pi * (hour - 8) / 24)

    # --- Simulasi anomali pada baris ke-80 sampai ke-95 ---
    # Ini mensimulasikan kejadian polusi singkat (misalnya: pembuangan limbah)
    is_anomaly = 80 <= row_index <= 95
    if is_anomaly:
        anomaly_tds = random.uniform(300, 500)       # TDS melonjak tinggi
        anomaly_turbidity = random.uniform(60, 120)  # Air sangat keruh
        anomaly_label = "SYNTHETIC_ANOMALY"
    else:
        anomaly_tds = 0.0
        anomaly_turbidity = 0.0
        anomaly_label = "SYNTHETIC_NORMAL"

    # --- Hitung nilai akhir setiap parameter ---
    tds = round(
        BASELINE_TDS
        + random.gauss(0, NOISE_TDS)   # Noise Gaussian (acak normal)
        + anomaly_tds,
        2
    )

    turbidity = round(
        BASELINE_TURBIDITY
        + random.gauss(0, NOISE_TURBIDITY)
        + anomaly_turbidity,
        2
    )

    temperature = round(
        BASELINE_TEMPERATURE
        + diurnal_temp
        + random.gauss(0, NOISE_TEMPERATURE),
        2
    )

    # --- Pastikan nilai tidak negatif (tidak realistis secara fisik) ---
    tds = max(0.0, tds)
    turbidity = max(0.0, turbidity)
    temperature = max(10.0, temperature)

    return {
        "station_gps_lat": STATION_GPS_LAT.get(STATION_ID),
        "station_gps_lon": STATION_GPS_LON.get(STATION_ID),
        "timestamp": timestamp.strftime("%Y-%m-%d %H:%M:%S"),
        "station_id": STATION_ID,
        "tds": tds,
        "turbidity": turbidity,
        "temperature": temperature,
        "data_label": anomaly_label,
    }


def generate_dataset(output_path):
    """
    Menghasilkan dataset sintetis lengkap dan menyimpannya ke CSV.

    Parameter:
        output_path (str): Path lengkap file CSV output
    """
    print("=" * 60)
    print("AQUATRACE - Generator Dataset Sintetis")
    print("=" * 60)
    print(f"PERINGATAN: Data ini adalah DATA SINTETIS (buatan).")
    print(f"            Bukan pengukuran sensor fisik nyata.")
    print("-" * 60)
    print(f"Jumlah baris     : {NUM_ROWS}")
    print(f"Interval          : {INTERVAL_MINUTES} menit")
    print(f"Periode data      : {START_TIME.strftime('%Y-%m-%d %H:%M')} s.d. "
          f"{(START_TIME + timedelta(minutes=INTERVAL_MINUTES * NUM_ROWS)).strftime('%Y-%m-%d %H:%M')}")
    print(f"Anomali sintetis  : Baris 80-95 (simulasi kejadian polusi)")
    print(f"Output            : {output_path}")
    print("-" * 60)

    rows = []
    current_time = START_TIME

    for i in range(NUM_ROWS):
        row = generate_synthetic_row(i, current_time)
        rows.append(row)
        current_time += timedelta(minutes=INTERVAL_MINUTES)

    # Tulis ke CSV
    fieldnames = ["station_gps_lat", "station_gps_lon", "timestamp", "station_id", "tds", "turbidity", "temperature", "data_label"]

    with open(output_path, "w", newline="", encoding="utf-8") as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    print(f"[OK] Dataset berhasil dibuat: {output_path}")
    print(f"     Total baris data  : {NUM_ROWS}")
    print(f"     Kolom             : {', '.join(fieldnames)}")
    return output_path


# ============================================================
# EKSEKUSI UTAMA
# ============================================================

if __name__ == "__main__":
    # Script ini berada di data/sample/, jadi naik 2 level untuk ke root proyek
    # os.path.abspath(__file__)  -> D:\...\aquatrace-nowcasting\data\sample\generate_sample.py
    # os.path.dirname(...)       -> D:\...\aquatrace-nowcasting\data\sample
    # os.path.dirname(...) lagi  -> D:\...\aquatrace-nowcasting  (ROOT PROYEK)
    script_dir = os.path.dirname(os.path.abspath(__file__))
    project_root = os.path.dirname(os.path.dirname(script_dir))  # naik 2 level

    # Alternatif lebih sederhana: langsung dari script_dir yang sudah di data/sample/
    output_dir = script_dir  # script sudah ada di data/sample/
    output_file = os.path.join(output_dir, "water_quality_sample.csv")

    # Pastikan direktori output ada
    os.makedirs(output_dir, exist_ok=True)

    # Generate dataset
    generate_dataset(output_file)
