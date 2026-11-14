"""
AQUATRACE — tests/test_preprocessing.py
=========================================
Versi   : 0.2.0 — Phase 2: Unit Tests Preprocessing
Dibuat  : November 2026

Deskripsi:
    Unit tests untuk modul src/preprocessing.py.

    Unit test adalah program kecil yang memeriksa apakah setiap
    fungsi bekerja dengan benar secara terpisah (satu per satu).
    Analoginya: seperti memeriksa setiap komponen mesin sebelum
    merakit seluruh mesin.

    Setiap test memiliki struktur:
    1. Arrange — siapkan data input
    2. Act     — jalankan fungsi yang diuji
    3. Assert  — periksa apakah hasilnya sesuai ekspektasi

    Jika sebuah assertion gagal, test tersebut dinyatakan FAIL
    dan Python menampilkan pesan error yang menjelaskan perbedaannya.

Cara menjalankan:
    .venv\\Scripts\\python.exe -m unittest tests\\test_preprocessing.py -v

Coverage tests:
    - TestTimestampConversion    (3 tests)
    - TestMissingValues          (4 tests)
    - TestDuplicateDetection     (4 tests)
    - TestSensorBounds           (6 tests)
    - TestTimeSeriesValidation   (3 tests)
    - TestAnomalyPreservation    (3 tests)
    - TestDataLabelPreservation  (3 tests)

Total: 26 tests
"""

import unittest
import os
import sys
import pandas as pd
import numpy as np

# ============================================================
# Tambahkan direktori src ke Python path
# ============================================================
# sys.path adalah daftar direktori tempat Python mencari modul.
# Kita perlu menambahkan 'src/' agar Python bisa menemukan
# preprocessing.py saat kita menulis: from preprocessing import ...
#
# os.path.dirname(__file__)  → direktori tests/
# os.path.dirname(...) lagi  → direktori root proyek
# os.path.join(..., "src")   → direktori src/

_THIS_DIR    = os.path.dirname(os.path.abspath(__file__))
_PROJECT_ROOT = os.path.dirname(_THIS_DIR)
_SRC_DIR     = os.path.join(_PROJECT_ROOT, "src")

if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

# Import fungsi dan konstanta dari modul preprocessing
from preprocessing import (
    load_raw_data,
    validate_and_convert_types,
    analyze_missing_values,
    detect_duplicates,
    validate_sensor_bounds,
    validate_time_series,
    merge_issues,
    assign_quality_flags,
    QF_VALID,
    QF_MISSING,
    QF_INVALID_FORMAT,
    QF_PHYSICALLY_INVALID,
    QF_SENSOR_RANGE,
    QF_DUPLICATE,
    QF_IRREGULAR_INTERVAL,
    REQUIRED_COLUMNS,
)


# ============================================================
# HELPER FUNCTIONS — Fungsi Pembantu untuk Membuat Data Test
# ============================================================

def make_valid_row(
    timestamp="2026-11-01 06:00:00",
    station="S1",
    tds=180.0,
    turbidity=8.0,
    temperature=27.5,
    data_label="SYNTHETIC_NORMAL",
):
    """
    Membuat satu baris data kualitas air yang valid sebagai dict.

    Semua nilai default adalah nilai normal yang tidak melanggar
    batas fisika maupun batas sensor. Gunakan fungsi ini sebagai
    titik awal, kemudian ubah nilai yang ingin diuji.

    Contoh:
        row = make_valid_row(tds=-5.0)  # Test TDS negatif
        row = make_valid_row(temperature=110.0)  # Test suhu ekstrem
    """
    return {
        "timestamp": timestamp,
        "station_id": station,
        "tds": str(tds),         # Disimpan sebagai string
        "turbidity": str(turbidity),   # karena load_raw_data() membaca
        "temperature": str(temperature), # semua kolom sebagai string
        "data_label": data_label,
    }


def make_dataframe(rows):
    """
    Membuat DataFrame Pandas dari daftar dict baris.

    Setelah DataFrame dibuat, timestamp dan angka masih berupa string
    (seperti output dari load_raw_data). Panggil validate_and_convert_types()
    setelahnya untuk mengkonversi ke tipe yang benar.
    """
    return pd.DataFrame(rows)


def prepare_df(rows):
    """
    Shortcut: buat DataFrame dan langsung konversi tipe datanya.
    Mengembalikan (df_converted, issues_from_type_conversion).
    """
    df = make_dataframe(rows)
    df, issues = validate_and_convert_types(df)
    return df, issues


# ============================================================
# TEST CLASS 1: KONVERSI TIMESTAMP
# ============================================================

class TestTimestampConversion(unittest.TestCase):
    """
    Menguji bahwa konversi kolom timestamp bekerja dengan benar.

    Skenario yang diuji:
    - Timestamp string yang valid → berhasil dikonversi ke datetime
    - Timestamp string yang tidak valid → mendapat flag INVALID_FORMAT
    - Timestamp yang sudah bertipe datetime → tidak mendapat flag
    """

    def test_valid_timestamp_string_converts_to_datetime(self):
        """
        Timestamp string dengan format standar harus berhasil dikonversi
        ke tipe datetime64, dan baris tersebut tidak boleh mendapat flag
        INVALID_FORMAT.
        """
        rows = [make_valid_row("2026-11-01 06:00:00")]
        df = make_dataframe(rows)
        df_out, issues = validate_and_convert_types(df)

        # Periksa tipe data kolom timestamp — harus datetime
        self.assertTrue(
            pd.api.types.is_datetime64_any_dtype(df_out["timestamp"]),
            msg="Kolom timestamp harus bertipe datetime64 setelah konversi"
        )
        # Baris ini tidak boleh mendapat flag INVALID_FORMAT
        self.assertNotIn(
            QF_INVALID_FORMAT,
            issues[0],
            msg="Timestamp yang valid tidak boleh mendapat flag INVALID_FORMAT"
        )

    def test_invalid_timestamp_string_gets_invalid_format_flag(self):
        """
        Timestamp yang tidak bisa diparsing (bukan format tanggal/waktu)
        harus menghasilkan flag INVALID_FORMAT pada baris tersebut.
        Nilai yang gagal dikonversi menjadi NaT (Not a Time).
        """
        rows = [make_valid_row(timestamp="bukan-tanggal-valid")]
        df = make_dataframe(rows)
        df_out, issues = validate_and_convert_types(df)

        # Baris ini harus mendapat INVALID_FORMAT
        self.assertIn(
            QF_INVALID_FORMAT,
            issues[0],
            msg="Timestamp tidak valid harus mendapat flag INVALID_FORMAT"
        )
        # Nilai timestamp yang gagal harus menjadi NaT
        self.assertTrue(
            pd.isna(df_out.loc[0, "timestamp"]),
            msg="Timestamp yang gagal dikonversi harus menjadi NaT"
        )

    def test_already_datetime_dtype_no_flag(self):
        """
        Jika kolom timestamp sudah bertipe datetime (bukan string),
        tidak boleh ada flag INVALID_FORMAT yang diberikan.

        Skenario ini terjadi jika DataFrame dibuat dari sumber lain
        yang sudah mengkonversi timestamp.
        """
        rows = [make_valid_row("2026-11-01 06:00:00")]
        df = make_dataframe(rows)
        # Konversi manual terlebih dahulu sebelum memanggil fungsi
        df["timestamp"] = pd.to_datetime(df["timestamp"])

        df_out, issues = validate_and_convert_types(df)

        self.assertNotIn(
            QF_INVALID_FORMAT,
            issues[0],
            msg="Timestamp yang sudah datetime tidak boleh mendapat INVALID_FORMAT"
        )


# ============================================================
# TEST CLASS 2: MISSING VALUES
# ============================================================

class TestMissingValues(unittest.TestCase):
    """
    Menguji deteksi dan pelaporan nilai kosong (NaN/None/kosong).
    """

    def test_no_missing_values_in_complete_data(self):
        """
        Data yang lengkap (semua kolom terisi) tidak boleh menghasilkan
        flag MISSING untuk baris manapun, dan summary harus menunjukkan
        count=0 untuk semua kolom.
        """
        rows = [make_valid_row()]
        df, _ = prepare_df(rows)

        summary, issues = analyze_missing_values(df)

        self.assertNotIn(QF_MISSING, issues[0])
        self.assertEqual(summary["tds"]["count"], 0)
        self.assertEqual(summary["turbidity"]["count"], 0)
        self.assertEqual(summary["temperature"]["count"], 0)

    def test_missing_tds_flagged_correctly(self):
        """
        Baris dengan nilai TDS kosong harus:
        - Mendapat flag MISSING
        - Muncul di row_indices summary untuk kolom 'tds'
        """
        rows = [make_valid_row()]
        df = make_dataframe(rows)
        # Set TDS ke NaN secara eksplisit setelah konversi
        df, _ = prepare_df(rows)
        df.loc[0, "tds"] = float("nan")

        summary, issues = analyze_missing_values(df)

        self.assertIn(QF_MISSING, issues[0])
        self.assertEqual(summary["tds"]["count"], 1)
        self.assertIn(0, summary["tds"]["row_indices"])

    def test_missing_temperature_flagged_correctly(self):
        """
        Baris dengan temperature kosong harus mendapat flag MISSING.
        """
        rows = [make_valid_row()]
        df, _ = prepare_df(rows)
        df.loc[0, "temperature"] = float("nan")

        summary, issues = analyze_missing_values(df)

        self.assertIn(QF_MISSING, issues[0])
        self.assertIn(0, summary["temperature"]["row_indices"])

    def test_only_missing_rows_are_flagged(self):
        """
        Hanya baris yang memiliki nilai kosong yang mendapat flag MISSING.
        Baris dengan data lengkap tidak boleh terdampak.
        """
        rows = [
            make_valid_row("2026-11-01 06:00:00"),  # baris 0: lengkap
            make_valid_row("2026-11-01 06:10:00"),  # baris 1: akan dikosongkan
        ]
        df, _ = prepare_df(rows)
        df.loc[1, "tds"] = float("nan")  # hanya baris 1 yang dikosongkan

        summary, issues = analyze_missing_values(df)

        # Baris 0 tidak boleh mendapat MISSING
        self.assertNotIn(QF_MISSING, issues[0])
        # Baris 1 harus mendapat MISSING
        self.assertIn(QF_MISSING, issues[1])


# ============================================================
# TEST CLASS 3: DETEKSI DUPLIKAT
# ============================================================

class TestDuplicateDetection(unittest.TestCase):
    """
    Menguji deteksi duplikat berdasarkan kombinasi (timestamp, station_id).

    PRINSIP KUNCI yang diuji:
    - SEMUA baris dalam kelompok duplikat harus ditandai (bukan hanya ke-2 dst.)
    - Baris di luar kelompok duplikat tidak boleh ditandai
    - Summary harus akurat (jumlah kelompok dan baris terdampak)
    """

    def test_no_duplicates_no_flag(self):
        """
        Data dengan timestamp berbeda tidak boleh menghasilkan flag DUPLICATE.
        """
        rows = [
            make_valid_row("2026-11-01 06:00:00"),
            make_valid_row("2026-11-01 06:10:00"),
        ]
        df, _ = prepare_df(rows)
        summary, issues = detect_duplicates(df)

        self.assertNotIn(QF_DUPLICATE, issues[0])
        self.assertNotIn(QF_DUPLICATE, issues[1])
        self.assertEqual(summary["duplicate_groups"], 0)
        self.assertEqual(summary["affected_rows"], 0)

    def test_all_rows_in_duplicate_group_flagged(self):
        """
        Jika dua baris memiliki timestamp dan station_id yang sama,
        KEDUA baris tersebut harus mendapat flag DUPLICATE.

        Ini berbeda dari pendekatan 'keep=first' di mana hanya
        baris ke-2 yang ditandai. AQUATRACE menandai semua baris
        karena tidak tahu mana yang 'asli'.
        """
        rows = [
            make_valid_row("2026-11-01 06:00:00"),  # baris 0: duplikat pertama
            make_valid_row("2026-11-01 06:00:00"),  # baris 1: duplikat kedua
        ]
        df, _ = prepare_df(rows)
        summary, issues = detect_duplicates(df)

        # KEDUANYA harus ditandai
        self.assertIn(QF_DUPLICATE, issues[0],
                      msg="Baris pertama dalam kelompok duplikat harus ditandai")
        self.assertIn(QF_DUPLICATE, issues[1],
                      msg="Baris kedua dalam kelompok duplikat harus ditandai")
        self.assertEqual(summary["duplicate_groups"], 1)
        self.assertEqual(summary["affected_rows"], 2)

    def test_triple_duplicate_all_three_flagged(self):
        """
        Kelompok duplikat dengan tiga baris — ketiganya harus ditandai.
        """
        rows = [make_valid_row("2026-11-01 06:00:00")] * 3
        df, _ = prepare_df(rows)
        summary, issues = detect_duplicates(df)

        for idx in [0, 1, 2]:
            self.assertIn(QF_DUPLICATE, issues[idx],
                          msg=f"Baris {idx} dari triple duplikat harus ditandai")
        self.assertEqual(summary["duplicate_groups"], 1)
        self.assertEqual(summary["affected_rows"], 3)

    def test_non_duplicate_row_not_flagged(self):
        """
        Baris yang bukan bagian dari kelompok duplikat tidak boleh ditandai,
        meskipun ada kelompok duplikat lain di DataFrame yang sama.
        """
        rows = [
            make_valid_row("2026-11-01 06:00:00"),  # baris 0: duplikat
            make_valid_row("2026-11-01 06:00:00"),  # baris 1: duplikat
            make_valid_row("2026-11-01 06:10:00"),  # baris 2: BUKAN duplikat
        ]
        df, _ = prepare_df(rows)
        summary, issues = detect_duplicates(df)

        # Baris 2 (timestamp berbeda) tidak boleh ditandai
        self.assertNotIn(QF_DUPLICATE, issues[2],
                         msg="Baris dengan timestamp berbeda tidak boleh ditandai DUPLICATE")


# ============================================================
# TEST CLASS 4: VALIDASI BATAS SENSOR
# ============================================================

class TestSensorBounds(unittest.TestCase):
    """
    Menguji pemisahan dua jenis pelanggaran batas:
    1. PHYSICALLY_INVALID: nilai mustahil secara fisika
    2. SENSOR_RANGE_EXCEEDED: nilai di luar rentang sensor (provisional)

    KRITIS: Nilai tinggi yang merupakan anomali lingkungan (misal TDS 687)
    tidak boleh mendapat flag apapun dari validasi batas sensor.
    """

    def test_negative_tds_is_physically_invalid(self):
        """
        TDS negatif mustahil secara fisika (konsentrasi tidak bisa negatif).
        Harus mendapat PHYSICALLY_INVALID, bukan SENSOR_RANGE_EXCEEDED.
        """
        rows = [make_valid_row(tds=-5.0)]
        df, _ = prepare_df(rows)
        _, issues = validate_sensor_bounds(df)

        self.assertIn(QF_PHYSICALLY_INVALID, issues[0])
        # Tidak boleh juga mendapat SENSOR_RANGE karena sudah PHYSICALLY_INVALID
        self.assertNotIn(QF_SENSOR_RANGE, issues[0])

    def test_negative_turbidity_is_physically_invalid(self):
        """
        Turbidity negatif mustahil secara fisika (hamburan cahaya tidak bisa negatif).
        """
        rows = [make_valid_row(turbidity=-1.0)]
        df, _ = prepare_df(rows)
        _, issues = validate_sensor_bounds(df)

        self.assertIn(QF_PHYSICALLY_INVALID, issues[0])
        self.assertNotIn(QF_SENSOR_RANGE, issues[0])

    def test_temperature_above_boiling_point_physically_invalid(self):
        """
        Suhu di atas 100°C (titik didih air) tidak mungkin untuk air sungai cair.
        """
        rows = [make_valid_row(temperature=110.0)]
        df, _ = prepare_df(rows)
        _, issues = validate_sensor_bounds(df)

        self.assertIn(QF_PHYSICALLY_INVALID, issues[0])
        self.assertNotIn(QF_SENSOR_RANGE, issues[0])

    def test_tds_above_sensor_range_gets_sensor_range_flag(self):
        """
        TDS 2500 mg/L melebihi batas sensor (2000 mg/L) tapi masih mungkin
        secara fisika (ada perairan dengan TDS sangat tinggi di alam).
        Harus mendapat SENSOR_RANGE_EXCEEDED, bukan PHYSICALLY_INVALID.
        """
        rows = [make_valid_row(tds=2500.0)]
        df, _ = prepare_df(rows)
        _, issues = validate_sensor_bounds(df)

        self.assertIn(QF_SENSOR_RANGE, issues[0])
        self.assertNotIn(QF_PHYSICALLY_INVALID, issues[0])

    def test_temperature_above_sensor_range_not_physically_invalid(self):
        """
        Suhu 50°C melebihi batas sensor operasional (45°C) tapi tidak
        melanggar batas fisika (jauh di bawah 100°C).
        Harus SENSOR_RANGE_EXCEEDED saja.
        """
        rows = [make_valid_row(temperature=50.0)]
        df, _ = prepare_df(rows)
        _, issues = validate_sensor_bounds(df)

        self.assertIn(QF_SENSOR_RANGE, issues[0])
        self.assertNotIn(QF_PHYSICALLY_INVALID, issues[0])

    def test_normal_values_produce_no_bound_flags(self):
        """
        Nilai normal (TDS=180, turbidity=8, temp=27.5) tidak boleh
        mendapat flag PHYSICALLY_INVALID atau SENSOR_RANGE_EXCEEDED.
        """
        rows = [make_valid_row(tds=180.0, turbidity=8.0, temperature=27.5)]
        df, _ = prepare_df(rows)
        _, issues = validate_sensor_bounds(df)

        self.assertNotIn(QF_PHYSICALLY_INVALID, issues[0])
        self.assertNotIn(QF_SENSOR_RANGE, issues[0])


# ============================================================
# TEST CLASS 5: VALIDASI TIME SERIES
# ============================================================

class TestTimeSeriesValidation(unittest.TestCase):
    """
    Menguji validasi interval waktu per stasiun.

    PRINSIP KUNCI yang diuji:
    - Interval yang tepat (10 menit) tidak menghasilkan flag
    - Hanya baris SETELAH gap yang ditandai (bukan baris sebelumnya)
    - Stasiun berbeda diperiksa secara terpisah (tidak saling mencampur)
    """

    def _make_ts_df(self, timestamps, station="S1"):
        """Helper: buat DataFrame dengan timestamps untuk satu stasiun."""
        rows = [make_valid_row(ts, station) for ts in timestamps]
        df, _ = prepare_df(rows)
        return df

    def test_correct_10min_interval_produces_no_flag(self):
        """
        Tiga baris dengan interval tepat 10 menit tidak boleh menghasilkan
        flag IRREGULAR_INTERVAL untuk baris manapun.
        """
        df = self._make_ts_df([
            "2026-11-01 06:00:00",
            "2026-11-01 06:10:00",
            "2026-11-01 06:20:00",
        ])
        _, issues = validate_time_series(df)

        for idx in df.index:
            self.assertNotIn(
                QF_IRREGULAR_INTERVAL,
                issues[idx],
                msg=f"Baris {idx} dengan interval 10 menit tidak boleh ditandai"
            )

    def test_gap_flags_the_row_after_gap_not_before(self):
        """
        Jika ada gap antara baris ke-2 dan ke-3 (20 menit bukan 10 menit),
        HANYA baris ke-3 (yang mengikuti gap) yang harus mendapat flag.
        Baris ke-1 dan ke-2 tidak boleh ditandai.

        Logika: Pengukuran di baris ke-2 itu sendiri valid — hanya interval
        menuju baris ke-3 yang bermasalah.
        """
        df = self._make_ts_df([
            "2026-11-01 06:00:00",  # baris 0: OK
            "2026-11-01 06:10:00",  # baris 1: OK
            "2026-11-01 06:30:00",  # baris 2: gap 20 menit dari baris 1 → DITANDAI
        ])
        _, issues = validate_time_series(df)

        # Baris 0 dan 1 tidak boleh ditandai
        self.assertNotIn(QF_IRREGULAR_INTERVAL, issues[0],
                         msg="Baris 0 (sebelum gap) tidak boleh ditandai")
        self.assertNotIn(QF_IRREGULAR_INTERVAL, issues[1],
                         msg="Baris 1 (sebelum gap) tidak boleh ditandai")
        # Baris 2 (setelah gap) harus ditandai
        self.assertIn(QF_IRREGULAR_INTERVAL, issues[2],
                      msg="Baris 2 (setelah gap) harus ditandai IRREGULAR_INTERVAL")

    def test_per_station_isolation_different_stations(self):
        """
        Timestamp dari stasiun S1 dan S2 tidak boleh saling mempengaruhi.

        Skenario:
        - Baris 0: S1 jam 06:00
        - Baris 1: S2 jam 07:00  (stasiun berbeda)
        - Baris 2: S1 jam 06:10

        Jika timestamp dicampur, interval S1 (06:00 → 07:00 → 06:10)
        akan terlihat salah. Tapi jika dipisah per stasiun:
        - S1: 06:00 → 06:10 = 10 menit → OK
        - S2: hanya 1 baris → tidak ada perbandingan

        Tidak ada satupun baris yang boleh mendapat IRREGULAR_INTERVAL.
        """
        rows = [
            make_valid_row("2026-11-01 06:00:00", station="S1"),  # baris 0
            make_valid_row("2026-11-01 07:00:00", station="S2"),  # baris 1
            make_valid_row("2026-11-01 06:10:00", station="S1"),  # baris 2
        ]
        df, _ = prepare_df(rows)
        _, issues = validate_time_series(df)

        self.assertNotIn(QF_IRREGULAR_INTERVAL, issues[0])
        self.assertNotIn(QF_IRREGULAR_INTERVAL, issues[1])
        self.assertNotIn(QF_IRREGULAR_INTERVAL, issues[2])


# ============================================================
# TEST CLASS 6: PRESERVASI ANOMALI LINGKUNGAN
# ============================================================

class TestAnomalyPreservation(unittest.TestCase):
    """
    TESTS PALING KRITIS untuk AQUATRACE.

    Memverifikasi bahwa anomali lingkungan (nilai TDS/turbidity tinggi
    akibat kejadian polusi atau kondisi lingkungan ekstrem) TIDAK
    ditandai sebagai error dan nilai aslinya tidak berubah.

    Ini adalah prinsip inti: nilai tinggi ≠ error sensor.
    Nilai tinggi = sinyal yang harus dideteksi dan diprediksi.
    """

    def test_synthetic_anomaly_tds_not_flagged_as_invalid(self):
        """
        TDS 687.32 mg/L (nilai puncak anomali sintetis dari generate_sample.py)
        tidak boleh mendapat flag PHYSICALLY_INVALID atau SENSOR_RANGE_EXCEEDED.

        Verifikasi:
        - 687.32 > 0           → tidak melanggar batas fisika (min=0)
        - 687.32 < inf         → tidak melanggar batas fisika (max=inf)
        - 687.32 < 2000        → tidak melanggar batas sensor (max=2000 mg/L)
        """
        rows = [make_valid_row(tds=687.32)]
        df, _ = prepare_df(rows)
        _, issues = validate_sensor_bounds(df)

        self.assertNotIn(
            QF_PHYSICALLY_INVALID,
            issues[0],
            msg="TDS 687 mg/L adalah anomali lingkungan valid, bukan error fisika"
        )
        self.assertNotIn(
            QF_SENSOR_RANGE,
            issues[0],
            msg="TDS 687 mg/L masih dalam batas sensor (< 2000 mg/L)"
        )

    def test_synthetic_anomaly_turbidity_not_flagged_as_invalid(self):
        """
        Turbidity 109.53 NTU (nilai puncak anomali sintetis) tidak boleh
        mendapat flag apapun dari validasi batas sensor.

        Verifikasi:
        - 109.53 > 0     → tidak melanggar batas fisika
        - 109.53 < 1000  → tidak melanggar batas sensor (max=1000 NTU)
        """
        rows = [make_valid_row(turbidity=109.53)]
        df, _ = prepare_df(rows)
        _, issues = validate_sensor_bounds(df)

        self.assertNotIn(QF_PHYSICALLY_INVALID, issues[0])
        self.assertNotIn(QF_SENSOR_RANGE, issues[0])

    def test_original_sensor_values_unchanged_after_full_pipeline(self):
        """
        Nilai asli sensor (tds, turbidity, temperature) tidak boleh berubah
        setelah seluruh pipeline preprocessing dijalankan.

        Test ini menjalankan semua langkah preprocessing dan memeriksa
        bahwa nilai di output sama persis dengan nilai di input.
        """
        original_tds         = 687.32
        original_turbidity   = 109.53
        original_temperature = 28.90

        rows = [make_valid_row(
            tds=original_tds,
            turbidity=original_turbidity,
            temperature=original_temperature,
        )]
        df, issues_t = prepare_df(rows)

        # Jalankan semua langkah pipeline
        summary_m, issues_m  = analyze_missing_values(df)
        summary_d, issues_d  = detect_duplicates(df)
        summary_s, issues_s  = validate_sensor_bounds(df)
        summary_ts, issues_ts = validate_time_series(df)

        all_issues   = merge_issues(issues_t, issues_m, issues_d, issues_s, issues_ts)
        df_processed = assign_quality_flags(df, all_issues)

        # Periksa nilai asli tetap tidak berubah
        self.assertAlmostEqual(
            df_processed.loc[0, "tds"],
            original_tds,
            places=5,
            msg="Nilai TDS tidak boleh berubah setelah preprocessing"
        )
        self.assertAlmostEqual(
            df_processed.loc[0, "turbidity"],
            original_turbidity,
            places=5,
            msg="Nilai turbidity tidak boleh berubah setelah preprocessing"
        )
        self.assertAlmostEqual(
            df_processed.loc[0, "temperature"],
            original_temperature,
            places=5,
            msg="Nilai temperature tidak boleh berubah setelah preprocessing"
        )


# ============================================================
# TEST CLASS 7: PRESERVASI KOLOM DATA_LABEL
# ============================================================

class TestDataLabelPreservation(unittest.TestCase):
    """
    Memverifikasi bahwa kolom data_label (sintetis) tetap ada dan
    nilainya tidak berubah setelah preprocessing.

    Kolom data_label adalah metadata sintetis yang hanya tersedia
    selama fase pengembangan. Kolom ini TIDAK boleh dihapus atau
    dimodifikasi oleh preprocessing.

    Kolom ini juga TIDAK boleh digunakan sebagai input untuk
    algoritma deteksi anomali (itu adalah data leakage).
    """

    def test_data_label_column_present_in_output(self):
        """
        Kolom data_label harus tetap ada di DataFrame setelah
        seluruh pipeline preprocessing dijalankan.
        """
        rows = [
            make_valid_row("2026-11-01 06:00:00", data_label="SYNTHETIC_NORMAL"),
            make_valid_row("2026-11-01 06:10:00", data_label="SYNTHETIC_ANOMALY"),
        ]
        df, issues_t = prepare_df(rows)
        all_issues   = merge_issues(issues_t)
        df_out       = assign_quality_flags(df, all_issues)

        self.assertIn(
            "data_label",
            df_out.columns,
            msg="Kolom data_label harus tetap ada setelah preprocessing"
        )

    def test_data_label_values_unchanged(self):
        """
        Nilai SYNTHETIC_NORMAL dan SYNTHETIC_ANOMALY tidak boleh
        berubah setelah preprocessing. Preprocessing tidak boleh
        memodifikasi metadata sintetis ini.
        """
        rows = [
            make_valid_row("2026-11-01 06:00:00", data_label="SYNTHETIC_NORMAL"),
            make_valid_row("2026-11-01 06:10:00", data_label="SYNTHETIC_ANOMALY"),
        ]
        df, issues_t = prepare_df(rows)
        all_issues   = merge_issues(issues_t)
        df_out       = assign_quality_flags(df, all_issues)

        self.assertEqual(
            df_out.loc[0, "data_label"],
            "SYNTHETIC_NORMAL",
            msg="Nilai SYNTHETIC_NORMAL tidak boleh berubah"
        )
        self.assertEqual(
            df_out.loc[1, "data_label"],
            "SYNTHETIC_ANOMALY",
            msg="Nilai SYNTHETIC_ANOMALY tidak boleh berubah"
        )

    def test_row_count_input_equals_output(self):
        """
        Jumlah baris di output HARUS sama dengan jumlah baris di input.
        Tidak ada baris yang boleh dihapus selama preprocessing,
        bahkan baris dengan anomali, missing values, atau duplikat.
        """
        n_rows = 10
        rows = [
            make_valid_row(f"2026-11-01 0{i}:00:00")
            for i in range(n_rows)
        ]
        df, issues_t = prepare_df(rows)
        all_issues   = merge_issues(issues_t)
        df_out       = assign_quality_flags(df, all_issues)

        self.assertEqual(
            len(df),
            len(df_out),
            msg=f"Jumlah baris harus tetap {n_rows}, bukan {len(df_out)}"
        )


# ============================================================
# ENTRY POINT
# ============================================================
# unittest.main() menjalankan semua test secara otomatis
# ketika file ini dieksekusi langsung dengan python.
# Flag -v (verbose) menampilkan nama setiap test yang dijalankan.

if __name__ == "__main__":
    unittest.main(verbosity=2)
