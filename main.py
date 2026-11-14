"""
AQUATRACE — Program Utama (main.py)
=====================================
Versi   : 0.1.0 — Tahap 1: Pembacaan Data CSV
Dibuat  : November 2026
Proyek  : Sistem Monitoring dan Nowcasting Kualitas Air Sungai

Deskripsi:
    Program ini membaca dataset kualitas air dari file CSV,
    menampilkan 5 baris pertama, dan menghitung statistik dasar.

    Dataset yang digunakan adalah DATA SINTETIS (buatan) untuk
    keperluan pengembangan. Bukan pengukuran fisik nyata.

Cara menjalankan:
    1. Aktifkan virtual environment:
       .venv\\Scripts\\Activate.ps1

    2. Jalankan program:
       python main.py

    Atau langsung dengan interpreter .venv:
       .venv\\Scripts\\python.exe main.py

Dependensi:
    - pandas  >= 3.0
    - numpy   >= 2.0

Output yang diharapkan:
    - Informasi dataset
    - 5 baris pertama data
    - Statistik deskriptif (count, mean, std, min, max, dll.)
    - Informasi tipe data setiap kolom
"""

# ============================================================
# IMPORT LIBRARY
# ============================================================

# pandas: library utama untuk membaca dan memanipulasi data tabular
# Bayangkan seperti Excel, tapi untuk Python
import pandas as pd

# os: library bawaan Python untuk menangani path file dan direktori
import os

# sys: library bawaan Python untuk informasi sistem
import sys


# ============================================================
# FUNGSI UTILITAS
# ============================================================

def print_separator(char="=", width=60):
    """Mencetak garis pemisah untuk memperindah output."""
    print(char * width)


def print_section(title):
    """Mencetak judul section dengan format yang rapi."""
    print_separator()
    print(f"  {title}")
    print_separator()


# ============================================================
# FUNGSI UTAMA
# ============================================================

def load_dataset(filepath):
    """
    Membaca file CSV kualitas air ke dalam Pandas DataFrame.

    DataFrame adalah struktur data seperti tabel Excel di Python.
    Setiap kolom CSV menjadi satu kolom di DataFrame.
    Setiap baris CSV menjadi satu baris di DataFrame.

    Parameter:
        filepath (str): Path lengkap menuju file CSV

    Return:
        pd.DataFrame: Data dalam format tabel Pandas
        None        : Jika file tidak ditemukan atau terjadi error
    """
    if not os.path.exists(filepath):
        print(f"[ERROR] File tidak ditemukan: {filepath}")
        print(f"   Pastikan kamu sudah menjalankan generate_sample.py terlebih dahulu.")
        return None

    print(f"[>>] Membaca file: {filepath}")

    # pd.read_csv() membaca file CSV dan mengubahnya menjadi DataFrame
    # Parameter parse_dates=['timestamp'] meminta Pandas untuk mengenali
    # kolom 'timestamp' sebagai tipe datetime (waktu), bukan teks biasa.
    df = pd.read_csv(filepath, parse_dates=["timestamp"])

    print(f"[OK] Dataset berhasil dimuat!")
    return df


def display_dataset_info(df, filepath):
    """
    Menampilkan informasi umum tentang dataset.

    Parameter:
        df (pd.DataFrame): Dataset yang sudah dimuat
        filepath (str)   : Path file sumber
    """
    print_section("INFORMASI DATASET")

    print(f"  File sumber     : {os.path.basename(filepath)}")
    print(f"  Jumlah baris    : {len(df):,} baris")
    print(f"  Jumlah kolom    : {len(df.columns)} kolom")
    print(f"  Nama kolom      : {', '.join(df.columns.tolist())}")

    # Tampilkan rentang waktu data
    if "timestamp" in df.columns:
        print(f"  Waktu awal      : {df['timestamp'].min()}")
        print(f"  Waktu akhir     : {df['timestamp'].max()}")
        duration = df['timestamp'].max() - df['timestamp'].min()
        print(f"  Durasi data     : {duration}")

    # Tampilkan apakah ada data yang kosong (missing values)
    missing_total = df.isnull().sum().sum()
    if missing_total == 0:
        print(f"  Missing values  : Tidak ada [OK]")
    else:
        print(f"  Missing values  : {missing_total} nilai kosong [!]")


def display_first_rows(df, n=5):
    """
    Menampilkan N baris pertama dari dataset.

    df.head(n) mengambil n baris pertama DataFrame.
    Ini berguna untuk memeriksa apakah data terbaca dengan benar.

    Parameter:
        df (pd.DataFrame): Dataset
        n (int)          : Jumlah baris yang ditampilkan (default: 5)
    """
    print_section(f"5 BARIS PERTAMA DATA (df.head({n}))")
    print()

    # to_string(index=True) menampilkan DataFrame lengkap dengan nomor baris
    print(df.head(n).to_string(index=True))
    print()


def display_descriptive_statistics(df):
    """
    Menampilkan statistik deskriptif untuk kolom numerik.

    df.describe() menghitung secara otomatis:
    - count : jumlah data yang valid (bukan kosong)
    - mean  : rata-rata (average)
    - std   : standar deviasi (seberapa jauh data menyebar dari rata-rata)
    - min   : nilai minimum
    - 25%   : kuartil pertama (25% data di bawah nilai ini)
    - 50%   : median (nilai tengah)
    - 75%   : kuartil ketiga (75% data di bawah nilai ini)
    - max   : nilai maksimum

    Parameter:
        df (pd.DataFrame): Dataset
    """
    print_section("STATISTIK DESKRIPTIF (df.describe())")
    print()

    # Pilih hanya kolom numerik untuk statistik
    numeric_cols = ["tds", "turbidity", "temperature"]
    df_numeric = df[numeric_cols]

    # Hitung statistik, bulatkan ke 2 desimal agar mudah dibaca
    stats = df_numeric.describe().round(2)

    print(stats.to_string())
    print()

    # Tambahkan interpretasi sederhana
    print_separator("-")
    print("  [CATATAN INTERPRETASI]")
    print(f"  TDS       : Rata-rata {stats.loc['mean','tds']:.1f} mg/L "
          f"(min {stats.loc['min','tds']:.1f} -- maks {stats.loc['max','tds']:.1f} mg/L)")
    print(f"  Turbidity : Rata-rata {stats.loc['mean','turbidity']:.1f} NTU "
          f"(min {stats.loc['min','turbidity']:.1f} -- maks {stats.loc['max','turbidity']:.1f} NTU)")
    print(f"  Suhu      : Rata-rata {stats.loc['mean','temperature']:.1f} C "
          f"(min {stats.loc['min','temperature']:.1f} -- maks {stats.loc['max','temperature']:.1f} C)")
    print_separator("-")


def display_dtypes(df):
    """
    Menampilkan tipe data setiap kolom.

    Penting untuk memastikan Pandas mengenali setiap kolom dengan
    tipe yang tepat:
    - timestamp harus bertipe 'datetime64' (bukan 'object'/teks)
    - tds, turbidity, temperature harus bertipe 'float64' (angka desimal)
    - station_id harus bertipe 'object' (teks)

    Parameter:
        df (pd.DataFrame): Dataset
    """
    print_section("TIPE DATA SETIAP KOLOM (df.dtypes)")
    print()

    for col, dtype in df.dtypes.items():
        # Beri tanda centang atau peringatan berdasarkan tipe yang diharapkan
        if col == "timestamp" and "datetime" in str(dtype):
            status = "[OK] Datetime -- siap untuk analisis waktu"
        elif col in ["tds", "turbidity", "temperature"] and "float" in str(dtype):
            status = "[OK] Float    -- siap untuk analisis numerik"
        elif col in ["station_id", "data_label"] and str(dtype) in ("object", "str"):
            status = "[OK] String   -- teks normal"
        else:
            status = f"[?]  {dtype}"

        print(f"  {col:<18} : {str(dtype):<15}  {status}")

    print()


def display_anomaly_summary(df):
    """
    Menampilkan ringkasan label data sintetis.

    Karena ini data sintetis, kita tahu persis mana yang 'normal'
    dan mana yang 'anomali'. Di data nyata, kita harus mendeteksi
    anomali menggunakan algoritma (tahap selanjutnya).

    Parameter:
        df (pd.DataFrame): Dataset
    """
    if "data_label" not in df.columns:
        return

    print_section("RINGKASAN LABEL DATA SINTETIS")
    print()
    print("  [!] PERINGATAN: Kolom 'data_label' hanya ada di dataset sintetis.")
    print("      Di data sensor nyata, label ini tidak tersedia.")
    print("      Anomali harus dideteksi dengan algoritma (tahap berikutnya).")
    print()

    label_counts = df["data_label"].value_counts()
    for label, count in label_counts.items():
        pct = count / len(df) * 100
        bar = "#" * int(pct / 2)
        print(f"  {label:<30} : {count:>4} baris ({pct:.1f}%)  {bar}")

    print()


# ============================================================
# TITIK MASUK PROGRAM (ENTRY POINT)
# ============================================================

def main():
    """
    Fungsi utama yang menjalankan seluruh program.

    Fungsi ini dipanggil saat kamu menjalankan: python main.py
    """

    print_separator("=", 60)
    print("  AQUATRACE v0.1.0 — Water Quality Data Analysis")
    print("  Tahap 1: Pembacaan dan Eksplorasi Dataset")
    print_separator("=", 60)
    print(f"  Python version  : {sys.version.split()[0]}")
    print(f"  Pandas version  : {pd.__version__}")
    print_separator("=", 60)
    print()

    # --- Tentukan path file CSV ---
    # os.path.dirname(__file__) mengambil folder tempat main.py berada
    # os.path.join menggabungkan path dengan aman (antar OS)
    script_dir = os.path.dirname(os.path.abspath(__file__))
    csv_path = os.path.join(script_dir, "data", "sample", "water_quality_sample.csv")

    # --- Muat dataset ---
    df = load_dataset(csv_path)
    if df is None:
        sys.exit(1)  # Keluar dari program jika dataset tidak ditemukan

    print()

    # --- Tampilkan informasi dataset ---
    display_dataset_info(df, csv_path)
    print()

    # --- Tampilkan 5 baris pertama ---
    display_first_rows(df, n=5)

    # --- Tampilkan statistik deskriptif ---
    display_descriptive_statistics(df)
    print()

    # --- Tampilkan tipe data ---
    display_dtypes(df)

    # --- Tampilkan ringkasan label sintetis ---
    display_anomaly_summary(df)

    print_separator("=", 60)
    print("  [OK] Tahap 1 selesai. Program berjalan tanpa error.")
    print("  [>>] Dataset siap untuk tahap preprocessing berikutnya.")
    print_separator("=", 60)


# ============================================================
# PYTHON IDIOM: if __name__ == "__main__"
# ============================================================
# Blok ini memastikan fungsi main() hanya dipanggil jika file ini
# dijalankan langsung (python main.py), bukan saat di-import
# oleh modul lain. Ini adalah praktik standar di Python.

if __name__ == "__main__":
    main()
