"""
AQUATRACE — src/preprocessing.py
=================================
Versi   : 0.2.0 — Phase 2: Data Preprocessing
Dibuat  : November 2026
Proyek  : Sistem Monitoring dan Nowcasting Kualitas Air Sungai

Deskripsi:
    Modul ini melaksanakan pipeline preprocessing data kualitas air dari
    sensor fisik stasiun S1 (atau dataset sintetis untuk pengembangan).

    Pipeline mencakup:
    1. Pemuatan data dan validasi kolom wajib
    2. Validasi dan konversi tipe data
    3. Analisis missing values
    4. Deteksi duplikat (semua baris dalam kelompok ditandai)
    5. Validasi batas fisik dan rentang operasional sensor
    6. Validasi time series per stasiun (interval 10 menit)
    7. Penugasan quality flags per baris
    8. Penyimpanan output CSV dan laporan JSON

PRINSIP KRITIS — Anomali Lingkungan:
    Nilai TDS, turbidity, atau temperature yang tinggi secara statistik
    TIDAK dihapus. Nilai-nilai ekstrem tersebut adalah anomali lingkungan
    yang menjadi target utama AQUATRACE. Hanya nilai yang melanggar batas
    fisika atau batas operasional sensor yang ditandai.

DISCLAIMER:
    - Batas sensor (SENSOR_BOUNDS) adalah PROVISIONAL.
    - Harus direvisi setelah kalibrasi sensor Arduino aktual.
    - Data sintetis hanya untuk keperluan pengembangan.

Cara menjalankan:
    .venv\\Scripts\\python.exe src\\preprocessing.py

Dependensi:
    - pandas  >= 3.0
    - numpy   >= 2.0
"""

import pandas as pd
import numpy as np
import json
import os
import sys
from datetime import datetime, timedelta


# ============================================================
# KONSTANTA QUALITY FLAGS
# ============================================================
# Quality flag adalah label yang diberikan ke setiap baris data
# untuk menandai masalah yang ditemukan selama preprocessing.
#
# Analogi: seperti memberi stiker warna pada berkas dokumen —
# kita tidak membuang dokumen bermasalah, hanya memberi tanda.

QF_VALID              = "VALID"
# Tidak ada masalah yang ditemukan pada baris ini.

QF_MISSING            = "MISSING"
# Satu atau lebih nilai pada baris ini kosong (NaN).

QF_INVALID_FORMAT     = "INVALID_FORMAT"
# Nilai tidak bisa dikonversi ke tipe data yang diharapkan
# (misal: teks "abc" di kolom angka).

QF_PHYSICALLY_INVALID = "PHYSICALLY_INVALID"
# Nilai melanggar hukum fisika atau kimia dasar.
# Contoh: TDS negatif (konsentrasi tidak bisa negatif),
#         turbidity negatif, suhu di atas titik didih air.
# BUKAN: nilai tinggi yang mungkin terjadi di alam.

QF_SENSOR_RANGE       = "SENSOR_RANGE_EXCEEDED"
# Nilai melebihi rentang operasional sensor (PROVISIONAL).
# BERBEDA dari PHYSICALLY_INVALID: nilai ini secara fisika mungkin,
# tapi di luar kemampuan baca sensor yang dikonfigurasi.
# Mungkin mengindikasikan kerusakan atau saturasi sensor.

QF_DUPLICATE          = "DUPLICATE"
# Baris ini adalah bagian dari kelompok duplikat berdasarkan
# kombinasi (timestamp, station_id).
# SEMUA baris dalam kelompok ditandai, tidak ada yang dihapus.

QF_IRREGULAR_INTERVAL = "IRREGULAR_INTERVAL"
# Baris ini mengikuti gap atau interval waktu yang tidak sesuai
# dengan ekspektasi (10 menit).
# Hanya baris SETELAH gap yang ditandai.
# Baris sebelum gap tidak ditandai.

QF_GPS_OUT_OF_RANGE = "GPS_OUT_OF_RANGE"
QF_COMMISSIONING    = "COMMISSIONING_MODE"
# Menandai data uji bangku / sensor belum berada di dalam air.
# Koordinat GPS di luar rentang wilayah studi (PROVISIONAL).
# GPS adalah data CADANGAN lokasi, bukan identitas stasiun.
# Nilai kosong (null) TIDAK ditandai: stasiun virtual & data dummy memang
# tidak punya GPS fisik. Hanya koordinat yang ada tapi di luar rentang
# yang ditandai.
# ============================================================
# KONFIGURASI PIPELINE
# ============================================================

# Kolom yang WAJIB ada di file CSV input (ec otomatis diturunkan jika belum ada di CSV lama)
REQUIRED_COLUMNS = ["timestamp", "station_id", "tds", "turbidity", "temperature"]
# Catatan: 'data_label' adalah opsional (hanya ada di dataset sintetis)

# Kolom yang harus berupa angka desimal (float) — 4 parameter kualitas air
NUMERIC_COLUMNS = ["tds", "ec", "turbidity", "temperature"]

# Interval sampling yang diharapkan antara dua pengukuran berturut-turut
EXPECTED_INTERVAL_MIN = 10  # menit

# Kolom GPS (opsional; boleh tidak ada di CSV lama).
GPS_LAT_COL = "station_gps_lat"
GPS_LON_COL = "station_gps_lon"
GPS_COLUMNS = [GPS_LAT_COL, GPS_LON_COL]

# Rentang wilayah studi (PROVISIONAL, longgar agar tidak false-positive).
# Cisadane/Jabodetabek berada di dalam rentang Pulau Jawa berikut.
GPS_BOUNDS = {
    GPS_LAT_COL: {"min": -8.5, "max": -5.5, "unit": "derajat lintang"},
    GPS_LON_COL: {"min": 105.0, "max": 114.6, "unit": "derajat bujur"},
}
# ============================================================
# BATAS FISIK ABSOLUT
# ============================================================
# Nilai-nilai berikut ditentukan berdasarkan hukum fisika dan kimia dasar,
# BUKAN berdasarkan spesifikasi sensor tertentu.
#
# Penting: Nilai tinggi yang merupakan anomali lingkungan (misal TDS tinggi
# akibat pembuangan limbah) TIDAK melanggar batas ini dan TIDAK boleh ditandai.
#
# Referensi:
#   - Hukum kekekalan massa: konsentrasi tidak bisa negatif
#   - Titik didih air (1 atm): 100°C
#   - Turbidity: ukuran hamburan cahaya, tidak bisa negatif

PHYSICAL_BOUNDS = {
    "tds": {
        "min": 0.0,
        "max": float("inf"),
        "unit": "mg/L",
        "note": (
            "TDS tidak bisa negatif — tidak ada konsentrasi negatif. "
            "Tidak ada batas atas secara fisika absolut untuk TDS."
        ),
    },
    "ec": {
        "min": 0.0,
        "max": float("inf"),
        "unit": "uS/cm",
        "note": (
            "Electrical Conductivity (EC) tidak bisa negatif secara fisika."
        ),
    },
    "turbidity": {
        "min": 0.0,
        "max": float("inf"),
        "unit": "NTU",
        "note": (
            "Turbidity tidak bisa negatif — hamburan cahaya tidak bisa negatif. "
            "Tidak ada batas atas secara fisika absolut untuk turbidity."
        ),
    },
    "temperature": {
        "min": -10.0,
        "max": 100.0,
        "unit": "C",
        "note": (
            "Batas fisika untuk air dalam keadaan cair: "
            "Min -10°C (memperhitungkan efek zat terlarut menurunkan titik beku), "
            "Maks 100°C (titik didih air pada tekanan 1 atm). "
            "Air sungai di atas 100°C atau di bawah -10°C secara fisika tidak mungkin."
        ),
    },
}


# ============================================================
# BATAS RENTANG OPERASIONAL SENSOR — PROVISIONAL
# ============================================================
# PERINGATAN PENTING:
#   Semua nilai di bawah ini adalah ASUMSI AWAL berdasarkan referensi
#   umum sensor kualitas air dan kondisi sungai tropis Indonesia.
#
#   Nilai-nilai ini BELUM divalidasi dengan:
#   - Spesifikasi teknis sensor Arduino yang digunakan
#   - Hasil kalibrasi lapangan aktual
#   - Data historis sungai target
#
#   WAJIB direvisi sebelum sistem digunakan untuk monitoring sesungguhnya.
#
# Perbedaan dengan PHYSICAL_BOUNDS:
#   - PHYSICAL_BOUNDS: dilanggar → nilai mustahil secara fisika
#   - SENSOR_BOUNDS: dilanggar → nilai mungkin secara fisika, tapi
#     sensor mungkin rusak, jenuh, atau butuh kalibrasi

SENSOR_BOUNDS = {
    "tds": {
        "min": 0.0,
        "max": 2000.0,
        "unit": "mg/L",
        "provisional": True,
        "note": (
            "[PROVISIONAL] Batas atas 2000 mg/L berdasarkan rentang umum sensor TDS "
            "untuk air tawar. Nilai di atas batas ini mungkin mengindikasikan sensor "
            "jenuh, probe kotor, atau kerusakan elektroda. "
            "Perlu disesuaikan dengan datasheet sensor yang digunakan."
        ),
    },
    "ec": {
        "min": 0.0,
        "max": 5000.0,
        "unit": "uS/cm",
        "provisional": True,
        "note": (
            "[PROVISIONAL] Batas atas 5000 uS/cm selaras dengan konversi EC dari sensor TDS "
            "dan koreksi suhu sungai tropis."
        ),
    },
    "turbidity": {
        "min": 0.0,
        "max": 1000.0,
        "unit": "NTU",
        "provisional": True,
        "note": (
            "[PROVISIONAL] Batas atas 1000 NTU berdasarkan rentang umum sensor "
            "turbidity optik. Nilai di atas batas ini mungkin mengindikasikan sensor "
            "tersumbat atau probe sangat kotor. "
            "Perlu disesuaikan dengan spesifikasi sensor yang digunakan."
        ),
    },
    "temperature": {
        "min": 0.0,
        "max": 45.0,
        "unit": "C",
        "provisional": True,
        "note": (
            "[PROVISIONAL] Rentang 0-45°C ditetapkan untuk konteks sungai tropis Indonesia. "
            "Sensor DS18B20 memiliki rentang operasional -55 hingga +125°C. "
            "Batas ini lebih ketat dari batas fisika karena mempertimbangkan "
            "kondisi lingkungan normal. Perlu disesuaikan berdasarkan kondisi lapangan."
        ),
    },
}


# ============================================================
# FUNGSI 1: LOAD DATA
# ============================================================

def load_raw_data(filepath):
    """
    Membaca file CSV kualitas air dan memvalidasi keberadaan kolom wajib.

    Fungsi ini adalah pintu masuk pertama pipeline preprocessing.
    Data mentah dibaca apa adanya — belum ada konversi tipe data di sini.

    Prinsip: "Jangan sentuh data mentah sampai kita siap memvalidasinya
    secara eksplisit."

    Parameter:
        filepath (str): Path lengkap ke file CSV yang akan dibaca.

    Return:
        pd.DataFrame: Data mentah dalam bentuk tabel Pandas.
                      Semua kolom masih bertipe string (object) karena
                      pd.read_csv tanpa parse_dates tidak mengkonversi apapun.

    Raises:
        FileNotFoundError: Jika file tidak ditemukan di path yang diberikan.
        ValueError       : Jika file kosong atau kolom wajib tidak lengkap.
        ValueError       : Jika file tidak bisa dibaca sebagai CSV.
    """

    # Periksa apakah file benar-benar ada sebelum mencoba membuka
    if not os.path.exists(filepath):
        raise FileNotFoundError(
            f"File tidak ditemukan: {filepath}\n"
            f"Pastikan dataset sintetis sudah dibuat dengan generate_sample.py"
        )

    # Coba baca CSV — tangkap error jika format file rusak
    try:
        # Sengaja TIDAK menggunakan parse_dates — konversi timestamp akan
        # dilakukan secara eksplisit di validate_and_convert_types()
        # agar kita bisa mendeteksi dan menandai kegagalan konversi
        df = pd.read_csv(filepath, dtype=str)
    except pd.errors.EmptyDataError:
        raise ValueError(f"File CSV kosong: {filepath}")
    except Exception as exc:
        raise ValueError(f"Gagal membaca file CSV '{filepath}': {exc}")

    # Periksa apakah ada data (selain header)
    if df.empty:
        raise ValueError(f"File CSV tidak mengandung data: {filepath}")

    # Periksa keberadaan kolom wajib
    missing_cols = [col for col in REQUIRED_COLUMNS if col not in df.columns]
    if missing_cols:
        raise ValueError(
            f"Kolom wajib tidak ditemukan di file CSV: {missing_cols}\n"
            f"Kolom yang ada: {list(df.columns)}\n"
            f"Kolom yang dibutuhkan: {REQUIRED_COLUMNS}"
        )

    return df


# ============================================================
# FUNGSI 2: VALIDASI DAN KONVERSI TIPE DATA
# ============================================================

def validate_and_convert_types(df):
    """
    Memvalidasi dan mengkonversi tipe data setiap kolom.

    Karena load_raw_data() membaca semua kolom sebagai string,
    fungsi ini bertanggung jawab mengkonversi ke tipe yang benar:
    - timestamp  → datetime64 (objek waktu Pandas)
    - station_id → str (teks, sudah benar)
    - tds        → float64 (angka desimal)
    - turbidity  → float64
    - temperature → float64

    Jika konversi gagal (misal: "abc" di kolom TDS), baris tersebut
    ditandai dengan flag INVALID_FORMAT. Nilai yang gagal dikonversi
    menjadi NaN (Not a Number / kosong).

    Parameter:
        df (pd.DataFrame): DataFrame dari load_raw_data() (semua string)

    Return:
        tuple:
            df_converted (pd.DataFrame): DataFrame dengan tipe sudah dikonversi
            issues (dict): {row_index: set_of_flags} — flag per baris
    """
    # Buat salinan — jangan modifikasi DataFrame asli
    df = df.copy()

    # Inisialisasi dict issues: setiap baris mulai dengan set kosong
    # Set adalah kumpulan nilai unik tanpa urutan di Python
    issues = {i: set() for i in df.index}

    # --- Konversi kolom timestamp ---
    # pd.to_datetime() mencoba mengkonversi teks ke objek datetime
    # errors="coerce" berarti: jika gagal, hasilnya adalah NaT (Not a Time)
    # bukan error yang menghentikan program
    original_ts = df["timestamp"].copy()
    df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")

    # Identifikasi baris yang gagal dikonversi:
    # - df["timestamp"].isna() → True jika sekarang NaT (konversi gagal)
    # - original_ts.notna()   → True jika nilai aslinya bukan kosong
    # Keduanya True = nilai asli ada tapi gagal dikonversi = format invalid
    failed_ts_mask = df["timestamp"].isna() & original_ts.notna()
    for idx in df.index[failed_ts_mask]:
        issues[idx].add(QF_INVALID_FORMAT)

    # --- Pastikan station_id bertipe string ---
    # fillna("") mencegah NaN menjadi string "nan"
    df["station_id"] = df["station_id"].fillna("").astype(str)

    # --- Konversi kolom numerik ---
    for col in NUMERIC_COLUMNS:
        if col not in df.columns:
            continue  # Lewati jika kolom tidak ada (tidak seharusnya terjadi)

        original_col = df[col].copy()

        # pd.to_numeric() mencoba mengkonversi ke angka
        # errors="coerce": nilai yang tidak bisa dikonversi → NaN
        df[col] = pd.to_numeric(df[col], errors="coerce")

        # Identifikasi kegagalan konversi:
        # Nilai asli bukan kosong, tapi sekarang menjadi NaN → format invalid
        failed_mask = df[col].isna() & original_col.notna() & (original_col.str.strip() != "")
        for idx in df.index[failed_mask]:
            issues[idx].add(QF_INVALID_FORMAT)

    # --- Konversi kolom GPS (opsional) ---
    for col in GPS_COLUMNS:
        if col not in df.columns:
            continue
        original_col = df[col].copy()
        df[col] = pd.to_numeric(df[col], errors="coerce")
        failed_mask = (
            df[col].isna()
            & original_col.notna()
            & (original_col.astype(str).str.strip() != "")
        )
        for idx in df.index[failed_mask]:
            issues[idx].add(QF_INVALID_FORMAT)

    return df, issues


# ============================================================
# FUNGSI 3: ANALISIS MISSING VALUES
# ============================================================

def analyze_missing_values(df):
    """
    Menghitung dan melaporkan missing values (nilai kosong) per kolom.

    Missing values muncul ketika:
    - Sensor tidak mengirimkan data pada interval tertentu
    - Koneksi Arduino putus sebentar
    - File CSV memiliki sel kosong
    - Konversi tipe data gagal (nilai menjadi NaN)

    PENTING: Fungsi ini hanya melaporkan dan menandai.
    Data dengan missing values TIDAK dihapus.
    Keputusan penanganan (interpolasi, hapus, pertahankan) dilakukan
    secara terpisah dengan pertimbangan konteks ilmiah.

    Kapan interpolasi boleh dilakukan?
    - Hanya untuk gap pendek (1-2 baris) di data yang berkesinambungan
    - Hanya untuk parameter yang perubahannya bertahap (seperti suhu)
    - TIDAK untuk TDS atau turbidity yang bisa berubah drastis saat polusi
    - TIDAK untuk baris yang berdekatan dengan anomali lingkungan

    Parameter:
        df (pd.DataFrame): DataFrame setelah konversi tipe

    Return:
        tuple:
            summary (dict): {'kolom': {'count': n, 'row_indices': [...]}}
            issues  (dict): {row_index: set_of_flags}
    """
    issues = {i: set() for i in df.index}
    summary = {}

    cols_to_check = list(REQUIRED_COLUMNS)
    if "ec" in df.columns and "ec" not in cols_to_check:
        cols_to_check.append("ec")

    for col in cols_to_check:
        if col not in df.columns:
            # Kolom tidak ada sama sekali — catat tapi tidak ada row_indices
            summary[col] = {"count": 0, "row_indices": [], "note": "Kolom tidak ada"}
            continue

        # Boolean mask: True untuk baris yang nilai kolomnya kosong (NaN)
        missing_mask = df[col].isna()
        # Ambil index dari baris yang masking-nya True
        missing_indices = df.index[missing_mask].tolist()

        summary[col] = {
            "count": int(missing_mask.sum()),
            "row_indices": missing_indices,
        }

        # Tandai setiap baris yang memiliki nilai kosong
        for idx in missing_indices:
            issues[idx].add(QF_MISSING)

    return summary, issues


# ============================================================
# FUNGSI 4: DETEKSI DUPLIKAT
# ============================================================

def detect_duplicates(df):
    """
    Mendeteksi baris duplikat berdasarkan kombinasi (timestamp, station_id).

    Duplikat dapat terjadi karena:
    - Sensor mengirimkan data dua kali dalam satu interval
    - Bug di kode ingestion yang menyimpan data lebih dari sekali
    - Penggabungan dua file data yang tumpang tindih

    KRITIS — Semua baris dalam kelompok duplikat ditandai:
    Berbeda dari pendekatan "tandai duplikat saja, pertahankan satu",
    kita menandai SEMUA baris karena kita tidak tahu secara pasti
    mana yang "asli" dan mana yang salinan. Keputusan ini diserahkan
    kepada analis.

    TIDAK ADA baris yang dihapus. Semua baris dipertahankan di output.

    Parameter:
        df (pd.DataFrame): DataFrame setelah konversi tipe

    Return:
        tuple:
            summary (dict): informasi kelompok duplikat
            issues  (dict): {row_index: set_of_flags}
    """
    issues = {i: set() for i in df.index}

    # duplicated(subset=..., keep=False):
    # - subset: kolom yang digunakan untuk perbandingan
    # - keep=False: tandai SEMUA occurrences (bukan hanya yang ke-2, ke-3, dst.)
    # Hasilnya: boolean Series — True untuk baris yang memiliki duplikat
    dup_mask = df.duplicated(subset=["timestamp", "station_id"], keep=False)
    dup_row_indices = df.index[dup_mask].tolist()

    # Kelompokkan baris duplikat berdasarkan (timestamp, station_id)
    # untuk mengetahui berapa kelompok dan berapa baris per kelompok
    if dup_mask.any():
        dup_df = df[dup_mask]
        dup_groups = dup_df.groupby(["timestamp", "station_id"])
        n_groups = len(dup_groups)

        group_details = []
        for (ts, sid), group in dup_groups:
            group_details.append({
                "timestamp": str(ts),
                "station_id": str(sid),
                "row_count": int(len(group)),
                "row_indices": group.index.tolist(),
            })
    else:
        n_groups = 0
        group_details = []

    # Tandai semua baris yang terlibat dalam duplikat
    for idx in dup_row_indices:
        issues[idx].add(QF_DUPLICATE)

    summary = {
        "duplicate_groups": n_groups,
        "affected_rows": len(dup_row_indices),
        "group_details": group_details,
    }

    return summary, issues


# ============================================================
# FUNGSI 5: VALIDASI BATAS SENSOR
# ============================================================

def validate_sensor_bounds(df):
    """
    Memeriksa setiap nilai numerik terhadap dua jenis batas yang berbeda.

    JENIS 1 — Batas Fisika (PHYSICAL_BOUNDS):
        Nilai yang melanggar → flag PHYSICALLY_INVALID
        Contoh: TDS -5 mg/L → tidak mungkin secara fisika
        Ini adalah error sensor yang serius atau kerusakan hardware.

    JENIS 2 — Batas Operasional Sensor (SENSOR_BOUNDS) [PROVISIONAL]:
        Nilai yang melanggar → flag SENSOR_RANGE_EXCEEDED
        Contoh: TDS 2500 mg/L → secara fisika mungkin,
                tapi di luar kemampuan baca sensor → mungkin saturasi
        Ini adalah peringatan, bukan error pasti.

    KRITIS — Anomali Lingkungan TIDAK ditandai:
        Nilai TDS 687 mg/L (dari data sintetis) TIDAK melanggar kedua batas
        karena masih jauh di bawah batas fisika maupun batas sensor.
        Ini adalah anomali lingkungan yang valid dan harus dipertahankan.

    Parameter:
        df (pd.DataFrame): DataFrame setelah konversi tipe

    Return:
        tuple:
            summary (dict): statistik per kolom
            issues  (dict): {row_index: set_of_flags}
    """
    issues = {i: set() for i in df.index}
    summary = {
        "physically_invalid": {},
        "sensor_range_exceeded": {},
        "sensor_bounds_status": "PROVISIONAL — belum divalidasi dengan kalibrasi sensor aktual",
    }

    for col in NUMERIC_COLUMNS:
        if col not in df.columns:
            continue

        phys    = PHYSICAL_BOUNDS.get(col, {})
        sens    = SENSOR_BOUNDS.get(col, {})
        phys_min = phys.get("min", float("-inf"))
        phys_max = phys.get("max",  float("inf"))
        sens_min = sens.get("min", float("-inf"))
        sens_max = sens.get("max",  float("inf"))

        phys_invalid_indices   = []
        sensor_exceeded_indices = []

        for idx, val in df[col].items():
            # Lewati baris yang nilainya sudah NaN (ditangani oleh missing value check)
            if pd.isna(val):
                continue

            # Periksa batas fisika terlebih dahulu
            if val < phys_min or val > phys_max:
                issues[idx].add(QF_PHYSICALLY_INVALID)
                phys_invalid_indices.append(idx)
                # Jika sudah melanggar batas fisika, tidak perlu cek batas sensor
                # (batas fisika lebih fundamental dari batas sensor)
                continue

            # Periksa batas operasional sensor (hanya jika batas fisika tidak dilanggar)
            if val < sens_min or val > sens_max:
                issues[idx].add(QF_SENSOR_RANGE)
                sensor_exceeded_indices.append(idx)

        summary["physically_invalid"][col] = {
            "count": len(phys_invalid_indices),
            "row_indices": phys_invalid_indices,
            "physical_bound": {
                "min": phys_min if phys_min != float("-inf") else None,
                "max": phys_max if phys_max != float("inf") else None,
                "unit": phys.get("unit", ""),
            },
        }
        summary["sensor_range_exceeded"][col] = {
            "count": len(sensor_exceeded_indices),
            "row_indices": sensor_exceeded_indices,
            "sensor_bound": {
                "min": sens_min,
                "max": sens_max,
                "unit": sens.get("unit", ""),
                "provisional": sens.get("provisional", True),
            },
        }

    return summary, issues

# ============================================================
# FUNGSI 5b: VALIDASI KOORDINAT GPS (DATA CADANGAN LOKASI)
# ============================================================

def ensure_ec_column(df):
    """
    Menjamin kolom parameter ke-4 ('ec' dalam uS/cm) selalu tersedia.
    Jika CSV input belum memiliki kolom 'ec' (misal dataset sampel lama),
    nilai EC dihitung dari TDS dan suhu menggunakan rumus yang sama dengan transmiter.ino:
      ec25 = tds / 0.5
      ec   = ec25 * (1.0 + 0.02 * (temperature - 25.0))
    """
    df = df.copy()
    if "ec" not in df.columns:
        tds_num = pd.to_numeric(df["tds"], errors="coerce") if "tds" in df.columns else pd.Series(np.nan, index=df.index)
        temp_num = (
            pd.to_numeric(df["temperature"], errors="coerce").fillna(25.0)
            if "temperature" in df.columns
            else pd.Series(25.0, index=df.index)
        )
        ec_vals = (tds_num / 0.5) * (1.0 + 0.02 * (temp_num - 25.0))
        ec_vals = ec_vals.where(tds_num >= 0.0, np.nan)
        df["ec"] = ec_vals.round(3)
    return df


def ensure_gps_columns(df):
    """
    Menjamin kolom GPS ada di DataFrame. Bila CSV input tidak memuatnya
    (misal data lama), kolom kosong dibuat agar pipeline hilir konsisten.
    Kolom kosong = tidak ada GPS = valid (bukan error).
    """
    df = df.copy()
    for col in GPS_COLUMNS:
        if col not in df.columns:
            df[col] = None
    return df


def validate_gps(df):
    """
    Memvalidasi koordinat GPS terhadap rentang wilayah studi.

    PRINSIP: GPS adalah data CADANGAN lokasi, bukan identitas stasiun.
    - Nilai kosong (null) TIDAK ditandai (stasiun virtual & dummy memang
      tidak punya GPS fisik).
    - Nilai yang ada tapi di luar rentang wilayah ditandai GPS_OUT_OF_RANGE.
    - Tidak ada baris yang dihapus.
    """
    issues = {i: set() for i in df.index}
    summary = {
        "bounds_status": "PROVISIONAL — rentang wilayah studi, bukan batas sensor",
        "columns": {},
    }

    for col in GPS_COLUMNS:
        bound = GPS_BOUNDS.get(col, {})
        bmin = bound.get("min", float("-inf"))
        bmax = bound.get("max", float("inf"))

        null_count = 0
        valid_count = 0
        out_count = 0
        out_indices = []

        if col not in df.columns:
            summary["columns"][col] = {
                "present": False,
                "note": "Kolom tidak ada di input (dibuat kosong oleh ensure_gps_columns).",
            }
            continue

        for idx, val in df[col].items():
            if pd.isna(val):
                null_count += 1
                continue
            if val < bmin or val > bmax:
                issues[idx].add(QF_GPS_OUT_OF_RANGE)
                out_count += 1
                out_indices.append(idx)
            else:
                valid_count += 1

        summary["columns"][col] = {
            "present": True,
            "null": null_count,
            "valid": valid_count,
            "out_of_range": out_count,
            "out_of_range_indices": out_indices,
            "bound": {"min": bmin, "max": bmax, "unit": bound.get("unit", "")},
        }

    return summary, issues

def validate_commissioning(df):
    """
    Menandai baris yang memiliki commissioning_flag=True dengan flag COMMISSIONING_MODE.
    """
    issues = {}
    if "commissioning_flag" in df.columns:
        for idx, val in df["commissioning_flag"].items():
            if str(val).strip().lower() in ("true", "1", "yes"):
                issues[idx] = {QF_COMMISSIONING}
    return issues


# ============================================================
# FUNGSI 6: VALIDASI TIME SERIES
# ============================================================

def validate_time_series(df):
    """
    Memvalidasi urutan dan interval waktu pengukuran per stasiun.

    DESAIN KRITIS — Per Stasiun:
        Interval diperiksa TERPISAH untuk setiap station_id.
        Timestamp dari stasiun S2 tidak boleh mempengaruhi urutan S1.
        Ini penting karena setiap stasiun memiliki siklus sampling sendiri.

    DESAIN KRITIS — Penandaan Interval:
        Hanya baris yang MENGIKUTI gap yang ditandai IRREGULAR_INTERVAL.
        Baris sebelum gap TIDAK ditandai karena pengukuran itu sendiri valid —
        hanya interval menuju pengukuran berikutnya yang bermasalah.
        Baris pertama setiap stasiun tidak bisa dibandingkan → tidak ditandai.

    DESAIN KRITIS — Tidak Ada Data Pengganti:
        Jika ada gap 30 menit (3 interval yang hilang), kita TIDAK membuat
        3 baris baru untuk mengisi gap. Pembuatan data sintetis untuk mengisi
        gap harus dilakukan dengan pertimbangan ilmiah yang sangat hati-hati
        dan bukan bagian dari preprocessing standar.

    Parameter:
        df (pd.DataFrame): DataFrame setelah konversi tipe

    Return:
        tuple:
            summary (dict): statistik interval per stasiun
            issues  (dict): {row_index: set_of_flags}
    """
    issues = {i: set() for i in df.index}
    expected_delta = timedelta(minutes=EXPECTED_INTERVAL_MIN)

    station_summaries = {}
    total_irregular   = 0
    all_intervals_min = []  # semua interval dalam menit, untuk statistik global

    # Ambil daftar unik station_id
    stations = df["station_id"].unique()

    for station in stations:
        # Filter baris untuk stasiun ini saja
        station_mask = df["station_id"] == station
        station_df   = df[station_mask].copy()

        # Urutkan baris berdasarkan timestamp (hanya dalam stasiun ini)
        # Penting: sort_values mempertahankan index asli, hanya mengubah urutan
        station_df = station_df.sort_values("timestamp")
        sorted_indices = station_df.index.tolist()

        irregular_details = []

        # Iterasi pasangan baris berturut-turut dalam stasiun ini
        # range(1, n) berarti mulai dari baris ke-2 (index 1)
        for i in range(1, len(sorted_indices)):
            prev_idx = sorted_indices[i - 1]  # indeks baris sebelumnya
            curr_idx = sorted_indices[i]       # indeks baris saat ini

            prev_ts = station_df.loc[prev_idx, "timestamp"]
            curr_ts = station_df.loc[curr_idx, "timestamp"]

            # Lewati jika salah satu timestamp kosong (NaT)
            if pd.isna(prev_ts) or pd.isna(curr_ts):
                continue

            # Hitung selisih waktu antara dua pengukuran berturut-turut
            delta = curr_ts - prev_ts
            interval_min = delta.total_seconds() / 60.0
            all_intervals_min.append(interval_min)

            if delta != expected_delta:
                # Tandai BARIS SAAT INI (curr_idx) — baris yang mengikuti gap
                # Jangan tandai prev_idx — pengukuran sebelumnya tidak bersalah
                issues[curr_idx].add(QF_IRREGULAR_INTERVAL)
                irregular_details.append({
                    "row_index_flagged": curr_idx,
                    "prev_timestamp": str(prev_ts),
                    "curr_timestamp": str(curr_ts),
                    "actual_interval_min": round(interval_min, 2),
                    "expected_interval_min": EXPECTED_INTERVAL_MIN,
                    "gap_min": round(interval_min - EXPECTED_INTERVAL_MIN, 2),
                })

        n_irregular = len(irregular_details)
        total_irregular += n_irregular

        station_summaries[str(station)] = {
            "total_rows": int(station_mask.sum()),
            "pairs_checked": len(sorted_indices) - 1,
            "irregular_intervals": n_irregular,
            "irregular_details": irregular_details,
        }

    # Statistik interval sampling global (dari semua stasiun)
    if all_intervals_min:
        interval_stats = {
            "min_minutes":    round(min(all_intervals_min), 2),
            "max_minutes":    round(max(all_intervals_min), 2),
            "mean_minutes":   round(sum(all_intervals_min) / len(all_intervals_min), 2),
            "median_minutes": round(sorted(all_intervals_min)[len(all_intervals_min) // 2], 2),
            "expected_minutes": EXPECTED_INTERVAL_MIN,
            "total_intervals_checked": len(all_intervals_min),
        }
    else:
        interval_stats = {
            "note": "Tidak cukup data untuk menghitung statistik interval.",
            "expected_minutes": EXPECTED_INTERVAL_MIN,
        }

    summary = {
        "total_irregular_rows": total_irregular,
        "interval_stats": interval_stats,
        "per_station": station_summaries,
    }

    return summary, issues


# ============================================================
# FUNGSI 7: MERGE DAN ASSIGN QUALITY FLAGS
# ============================================================

def merge_issues(*issue_dicts):
    """
    Menggabungkan beberapa dict issues menjadi satu dict terpadu.

    Setiap fungsi validasi menghasilkan dict issues tersendiri.
    Fungsi ini menggabungkan semua dict tersebut dengan mengambil
    union (gabungan) dari semua set flags untuk setiap baris.

    Contoh:
        issues_types   = {0: {'INVALID_FORMAT'}, 1: set()}
        issues_missing = {0: set(),              1: {'MISSING'}}
        merge_issues(issues_types, issues_missing)
        → {0: {'INVALID_FORMAT'}, 1: {'MISSING'}}

    Parameter:
        *issue_dicts: satu atau lebih dict {row_index: set_of_flags}

    Return:
        dict: {row_index: set_of_flags} — semua flags tergabung
    """
    merged = {}
    for d in issue_dicts:
        for idx, flags in d.items():
            if idx not in merged:
                merged[idx] = set()
            # union: gabungkan semua flag dari dict ini ke merged
            merged[idx].update(flags)
    return merged


def assign_quality_flags(df, merged_issues):
    """
    Menambahkan kolom 'quality_flags' ke DataFrame berdasarkan merged_issues.

    Kolom quality_flags berisi:
    - "VALID" jika tidak ada masalah
    - Nama flag jika ada satu masalah
    - "FLAG1|FLAG2|FLAG3" jika ada beberapa masalah (dipisahkan '|')

    NILAI ASLI SENSOR TIDAK DIUBAH — hanya kolom baru yang ditambahkan.

    Parameter:
        df (pd.DataFrame): DataFrame yang akan diberi flags
        merged_issues (dict): {row_index: set_of_flags}

    Return:
        pd.DataFrame: DataFrame asli + kolom 'quality_flags'
    """
    df = df.copy()

    flags_list = []
    for idx in df.index:
        flags = merged_issues.get(idx, set())
        if not flags:
            # Tidak ada masalah → VALID
            flags_list.append(QF_VALID)
        else:
            # Urutkan flags secara alfabetis untuk konsistensi output
            sorted_flags = sorted(flags)
            flags_list.append("|".join(sorted_flags))

    df["quality_flags"] = flags_list
    return df


# ============================================================
# FUNGSI 8: GENERATE REPORT JSON
# ============================================================

def generate_report(df_processed, raw_count, missing_summary, dup_summary,
                    sensor_summary, gps_summary, ts_summary, output_path):
    """
    Menghasilkan laporan preprocessing lengkap dalam format JSON.

    Format JSON (JavaScript Object Notation) dipilih karena:
    - Mudah dibaca oleh manusia (berbeda dari binary format)
    - Mudah dibaca oleh mesin/kode lain
    - Format standar untuk pertukaran data

    Parameter:
        df_processed  (pd.DataFrame): DataFrame hasil preprocessing
        raw_count     (int)         : Jumlah baris input awal
        missing_summary (dict)      : Hasil analyze_missing_values()
        dup_summary   (dict)        : Hasil detect_duplicates()
        sensor_summary (dict)       : Hasil validate_sensor_bounds()
        ts_summary    (dict)        : Hasil validate_time_series()
        output_path   (str)         : Path file JSON output

    Return:
        dict: Isi laporan yang sudah ditulis ke file
    """

    # Hitung distribusi quality flags dari output
    flag_counts = {}
    for flags_str in df_processed["quality_flags"]:
        for flag in flags_str.split("|"):
            flag_counts[flag] = flag_counts.get(flag, 0) + 1

    # Hitung baris unik yang mendapat PHYSICALLY_INVALID atau SENSOR_RANGE_EXCEEDED
    phys_invalid_rows = set()
    sensor_range_rows = set()
    for col_data in sensor_summary["physically_invalid"].values():
        phys_invalid_rows.update(col_data["row_indices"])
    for col_data in sensor_summary["sensor_range_exceeded"].values():
        sensor_range_rows.update(col_data["row_indices"])

    # Susun missing value summary per kolom (hanya count, bukan list indeks panjang)
    missing_per_col = {
        col: int(data["count"]) for col, data in missing_summary.items()
    }

    report = {
        # === METADATA ===
        "schema_version": "1.0",
        "aquatrace_preprocessing_report": True,
        "data_source_note": (
            "DATA SINTETIS — Bukan pengukuran fisik nyata dari sensor Arduino. "
            "Kolom data_label (SYNTHETIC_NORMAL / SYNTHETIC_ANOMALY) hanya untuk "
            "evaluasi pengembangan, bukan fitur preprocessing."
        ),
        "processing_timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),

        # === STATISTIK BARIS ===
        "row_statistics": {
            "input_rows": int(raw_count),
            "output_rows": int(len(df_processed)),
            "rows_preserved": bool(int(raw_count) == int(len(df_processed))),
            "assertion": "Jumlah baris output HARUS sama dengan input (tidak ada yang dihapus)",
        },

        # === QUALITY FLAGS ===
        "quality_flag_summary": flag_counts,

        # === MISSING VALUES ===
        "missing_values": {
            "per_column": missing_per_col,
            "total_rows_affected": int(flag_counts.get(QF_MISSING, 0)),
            "note": (
                "Missing values dilaporkan tapi tidak dihapus atau diinterpolasi secara otomatis. "
                "Keputusan penanganan memerlukan pertimbangan konteks ilmiah."
            ),
        },

        # === DUPLIKAT ===
        "duplicates": {
            "duplicate_groups": int(dup_summary["duplicate_groups"]),
            "rows_affected": int(dup_summary["affected_rows"]),
            "note": (
                "SEMUA baris dalam kelompok duplikat ditandai. "
                "Tidak ada baris yang dihapus."
            ),
        },

        # === VALIDASI SENSOR ===
        "sensor_validation": {
            "physically_invalid_rows": int(len(phys_invalid_rows)),
            "sensor_range_exceeded_rows": int(len(sensor_range_rows)),
            "sensor_bounds_status": sensor_summary["sensor_bounds_status"],
            "distinction": {
                "PHYSICALLY_INVALID": (
                    "Nilai mustahil secara fisika (misal: TDS negatif, suhu > 100°C). "
                    "Kemungkinan kerusakan sensor serius."
                ),
                "SENSOR_RANGE_EXCEEDED": (
                    "Nilai melebihi rentang operasional sensor yang dikonfigurasi (PROVISIONAL). "
                    "Secara fisika mungkin terjadi, tapi sensor mungkin saturasi atau butuh kalibrasi."
                ),
            },
        },
        # === VALIDASI GPS (CADANGAN LOKASI) ===
        "gps_validation": {
            "bounds_status": gps_summary["bounds_status"],
            "per_column": {
                col: {
                    "present": data.get("present", False),
                    "null": data.get("null", 0),
                    "valid": data.get("valid", 0),
                    "out_of_range": data.get("out_of_range", 0),
                }
                for col, data in gps_summary["columns"].items()
            },
            "policy_note": (
                "GPS adalah data cadangan lokasi, bukan identitas stasiun. "
                "Nilai kosong (null) tidak ditandai; stasiun virtual dan data "
                "dummy memang tidak memiliki GPS fisik. Hanya koordinat yang "
                "ada namun di luar rentang wilayah studi yang ditandai "
                "GPS_OUT_OF_RANGE. Tidak ada baris yang dihapus."
            ),
        },
        # === TIME SERIES ===
        "time_series": {
            "irregular_interval_rows": int(ts_summary["total_irregular_rows"]),
            "interval_stats": ts_summary["interval_stats"],
            "per_station_summary": {
                station: {
                    "total_rows": data["total_rows"],
                    "pairs_checked": data["pairs_checked"],
                    "irregular_intervals": data["irregular_intervals"],
                }
                for station, data in ts_summary["per_station"].items()
            },
            "methodology_note": (
                "Interval diperiksa terpisah per station_id. "
                "IRREGULAR_INTERVAL ditandai pada baris yang MENGIKUTI gap, "
                "bukan pada baris sebelum gap. "
                "Tidak ada data pengganti yang dibuat untuk gap yang ditemukan."
            ),
        },

        # === ANOMALI LINGKUNGAN ===
        "anomaly_preservation": {
            "policy": (
                "Nilai TDS, turbidity, dan temperature yang tinggi secara statistik "
                "TIDAK dihapus dan TIDAK ditandai sebagai error. "
                "Anomali lingkungan adalah target utama AQUATRACE."
            ),
            "data_label_preserved": bool("data_label" in df_processed.columns),
            "data_label_usage_restriction": (
                "Kolom data_label (sintetis) TIDAK boleh digunakan sebagai input "
                "algoritma deteksi anomali. Hanya untuk evaluasi perbandingan."
            ),
        },
    }

    # Pastikan direktori output ada sebelum menulis
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    # Tulis JSON dengan indentasi 2 spasi untuk keterbacaan
    # ensure_ascii=False: izinkan karakter non-ASCII (misal huruf beraksara)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)

    return report


# ============================================================
# FUNGSI 9: SAVE PROCESSED DATA
# ============================================================

def save_processed_data(df, output_path):
    """
    Menyimpan DataFrame hasil preprocessing ke file CSV.

    File output mengandung semua kolom asli PLUS kolom 'quality_flags'.
    Nilai asli sensor tidak diubah — hanya informasi tambahan yang ditambahkan.

    Parameter:
        df          (pd.DataFrame): DataFrame hasil preprocessing
        output_path (str)         : Path file CSV output
    """
    # Pastikan direktori output ada
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    # index=False: tidak menyimpan nomor baris (0, 1, 2, ...) ke CSV
    # encoding="utf-8": mendukung karakter internasional
    df.to_csv(output_path, index=False, encoding="utf-8")


# ============================================================
# FUNGSI 10: ORCHESTRATOR — RUN PREPROCESSING
# ============================================================

def run_preprocessing(input_path, output_dir):
    """
    Fungsi utama yang mengorkestrasi seluruh pipeline preprocessing.

    Pipeline dijalankan berurutan:
    1. Load data
    2. Validasi tipe data
    3. Analisis missing values
    4. Deteksi duplikat
    5. Validasi batas sensor (fisika + operasional)
    6. Validasi time series per stasiun
    7. Gabungkan semua issues
    8. Assign quality flags ke setiap baris
    9. Simpan CSV output
    10. Buat laporan JSON

    Parameter:
        input_path (str): Path ke file CSV input (data mentah)
        output_dir (str): Direktori untuk menyimpan output

    Return:
        tuple:
            report       (dict)        : Isi laporan preprocessing
            df_processed (pd.DataFrame): DataFrame hasil preprocessing
    """

    _sep = "=" * 60

    print(_sep)
    print("  AQUATRACE v0.2.0 -- Phase 2: Data Preprocessing")
    print(_sep)
    print(f"  Input  : {input_path}")
    print(f"  Output : {output_dir}")
    print(_sep)
    print()

    # ----------------------------------------------------------
    # LANGKAH 1: Muat data mentah
    # ----------------------------------------------------------
    print("[1/6] Memuat data mentah...")
    df = load_raw_data(input_path)
    raw_count = len(df)
    df = ensure_gps_columns(df)
    print(f"      Baris dimuat : {raw_count}")
    print(f"      Kolom        : {list(df.columns)}")
    print()

    # ----------------------------------------------------------
    # LANGKAH 2: Validasi dan konversi tipe data
    # ----------------------------------------------------------
    print("[2/6] Validasi dan konversi tipe data...")
    df, issues_types = validate_and_convert_types(df)
    n_format_errors = sum(1 for flags in issues_types.values()
                          if QF_INVALID_FORMAT in flags)
    print(f"      timestamp  -> datetime64  [OK]")
    print(f"      station_id -> str         [OK]")
    print(f"      tds, turbidity, temperature -> float64  [OK]")
    print(f"      Baris format error : {n_format_errors}")
    print()

    # ----------------------------------------------------------
    # LANGKAH 3: Analisis missing values & pastikan kolom EC ada
    # ----------------------------------------------------------
    print("[3/6] Analisis missing values...")
    missing_summary, issues_missing = analyze_missing_values(df)
    df = ensure_ec_column(df)
    for col, data in missing_summary.items():
        status = "[OK]" if data["count"] == 0 else "[!]"
        print(f"      {col:<18}: {data['count']} kosong  {status}")
    print()

    # ----------------------------------------------------------
    # LANGKAH 4: Deteksi duplikat
    # ----------------------------------------------------------
    print("[4/6] Deteksi duplikat (timestamp + station_id)...")
    dup_summary, issues_dup = detect_duplicates(df)
    print(f"      Kelompok duplikat : {dup_summary['duplicate_groups']}")
    print(f"      Baris terdampak   : {dup_summary['affected_rows']}")
    print()

    # ----------------------------------------------------------
    # LANGKAH 5: Validasi batas sensor
    # ----------------------------------------------------------
    print("[5/6] Validasi batas sensor...")
    sensor_summary, issues_sensor = validate_sensor_bounds(df)
    for col in NUMERIC_COLUMNS:
        phys_n = sensor_summary["physically_invalid"].get(col, {}).get("count", 0)
        sens_n = sensor_summary["sensor_range_exceeded"].get(col, {}).get("count", 0)
        print(f"      {col:<18}: PHYSICALLY_INVALID={phys_n}, "
              f"SENSOR_RANGE_EXCEEDED={sens_n}")
    print(f"      [!] Batas sensor berstatus: PROVISIONAL")
    print()
    # ----------------------------------------------------------
    # LANGKAH 5b: Validasi koordinat GPS (cadangan lokasi)
    # ----------------------------------------------------------
    print("[5b] Validasi koordinat GPS (data cadangan lokasi)...")
    gps_summary, issues_gps = validate_gps(df)
    for col in GPS_COLUMNS:
        info = gps_summary["columns"].get(col, {})
        if not info.get("present", False):
            print(f"      {col:<18}: kolom tidak ada (dikosongkan)  [OK]")
        else:
            print(f"      {col:<18}: null={info['null']}, valid={info['valid']}, "
                  f"out_of_range={info['out_of_range']}")
    print(f"      [!] Rentang GPS berstatus: PROVISIONAL")
    print()
    # ----------------------------------------------------------
    # LANGKAH 6: Validasi time series per stasiun
    # ----------------------------------------------------------
    print("[6/6] Validasi time series per stasiun...")
    ts_summary, issues_ts = validate_time_series(df)
    for station, data in ts_summary["per_station"].items():
        print(f"      Stasiun {station}: {data['total_rows']} baris, "
              f"{data['pairs_checked']} interval diperiksa, "
              f"{data['irregular_intervals']} tidak sesuai")
    print(f"      Total baris IRREGULAR_INTERVAL: {ts_summary['total_irregular_rows']}")
    print()

    # ----------------------------------------------------------
    # Validasi mode commissioning
    # ----------------------------------------------------------
    issues_comm = validate_commissioning(df)
    n_comm = len(issues_comm)
    if n_comm > 0:
        print(f"      [!] Ditemukan {n_comm} baris dengan penanda COMMISSIONING_MODE.")

    # ----------------------------------------------------------
    # Gabungkan semua issues dan assign quality flags
    # ----------------------------------------------------------
    all_issues = merge_issues(
        issues_types,
        issues_missing,
        issues_dup,
        issues_sensor,
        issues_gps,
        issues_ts,
        issues_comm,
    )
    df_processed = assign_quality_flags(df, all_issues)

    # ----------------------------------------------------------
    # Verifikasi integritas: jumlah baris HARUS sama
    # ----------------------------------------------------------
    assert len(df_processed) == raw_count, (
        f"CRITICAL ERROR: Jumlah baris berubah! "
        f"Input={raw_count}, Output={len(df_processed)}"
    )

    # ----------------------------------------------------------
    # Simpan output
    # ----------------------------------------------------------
    csv_out  = os.path.join(output_dir, "water_quality_processed.csv")
    json_out = os.path.join(output_dir, "preprocessing_report.json")

    save_processed_data(df_processed, csv_out)
    report = generate_report(
        df_processed, raw_count,
        missing_summary, dup_summary, sensor_summary, gps_summary, ts_summary,
        json_out
    )

    # ----------------------------------------------------------
    # Ringkasan akhir
    # ----------------------------------------------------------
    print(_sep)
    print("  RINGKASAN HASIL PREPROCESSING")
    print(_sep)
    print(f"  Baris input     : {raw_count}")
    print(f"  Baris output    : {len(df_processed)}")
    print(f"  Baris sama      : {raw_count == len(df_processed)} [OK]")
    print(f"  data_label ada  : {'data_label' in df_processed.columns} [OK]")
    print()
    print("  Distribusi Quality Flags:")
    for flag, count in sorted(report["quality_flag_summary"].items()):
        bar = "#" * min(count, 40)
        print(f"    {flag:<30}: {count:>4}  {bar}")
    print()
    print(f"  CSV  -> {csv_out}")
    print(f"  JSON -> {json_out}")
    print(_sep)

    return report, df_processed


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":
    # Tentukan path berdasarkan lokasi script ini
    # src/preprocessing.py → project root = satu level di atas src/
    _script_dir  = os.path.dirname(os.path.abspath(__file__))
    _project_root = os.path.dirname(_script_dir)

    _input_path = os.path.join(_project_root, "data", "sample", "water_quality_sample.csv")
    _output_dir = os.path.join(_project_root, "data", "processed")

    run_preprocessing(_input_path, _output_dir)
