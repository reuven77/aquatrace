# RANGKUMAN PROGRESS PENGEMBANGAN AQUATRACE
**Tanggal:** 18 November 2026  
**Proyek:** AQUATRACE — Sistem Monitoring & Nowcasting Kualitas Air Sungai Cisadane  
**Status Pengujian:** 194 dari 194 Unit Tests LULUS (100% OK)

---

## 1. Ringkasan Eksekutif

Hari ini telah diselesaikan 3 fase pencapaian besar dalam pengembangan sistem AQUATRACE:
1. **Perbaikan Geometri GIS (Fase 1):** Mengatasi alinyemen ruas kandidat "hulu S1" dan titik estimasi sumber limbah (diamond merah) agar menempel persis pada alur sungai Cisadane nyata.
2. **Redesain Dashboard Operasional (Fase 2):** Mengubah tampilan dashboard menjadi portal operasional meteorologi/lingkungan berbasis peta interaktif modern bergaya BMKG (INA-SIAM), lengkap dengan pita status peringatan dini dan peta satelit.
3. **Integrasi Data Real-Time Google Sheets (Fase 3):** Membangun subsistem ingestion untuk mengambil data sensor lapangan fisik (stasiun S1) dari Google Sheets, membersihkan derau transmisi radio, melakukan agregasi median 10 menit, serta memicu pipeline analisis secara otomatis dari terminal maupun tombol dashboard web.

---

## 2. Rincian Pekerjaan & Modul yang Dikembangkan

### A. Fase 1 — Perbaikan Alinyemen Geometri Sungai (GIS)
* **Masalah:** Garis ruas kandidat dan titik diamond merah di hulu stasiun S1 melenceng hingga ~1 km ke daratan akibat ekstrapolasi garis lurus.
* **Solusi Teknis:**
  * Menulis ulang [`src/river_geom.py`](src/river_geom.py) dengan memanfaatkan data alur sungai Cisadane nyata dari `gis/river_full_stitched.geojson` (1.547 koordinat) untuk chainage negatif (< 0 km).
  * Menambahkan field `reach_polyline` pada modul estimasi titik sumber ([`src/source_point.py`](src/source_point.py)) sehingga frontend menggambar ruas langsung mengikuti kelokan sungai.
  * Membuat generator geometri turunan [`src/generate_upstream_geojson.py`](src/generate_upstream_geojson.py) yang menghasilkan lapisan sungai hulu 5 km (`gis/river_upstream_s1.geojson`).
  * Menambahkan endpoint GIS baru di Flask backend: `/gis/river_upstream_s1.geojson`.
* **Verifikasi:** 4 unit test baru di [`tests/test_river_geom_stitched.py`](tests/test_river_geom_stitched.py) membuktikan jarak titik estimasi ke alur sungai adalah **0,00 meter** (jauh melampaui standar toleransi ≤ 30 meter).

---

### B. Fase 2 — Redesain Dashboard Operasional ala BMKG / INA-SIAM
* **Konsep:** Mengubah tata letak berbasis tabel biasa menjadi antarmuka situasional berbasis peta sentral interaktif.
* **Komponen Baru:**
  * **Navbar Operasional:** Header biru navy gradasi dengan jam WIB live, stempel data terakhir, countdown auto-refresh 60 detik, dan lencana kepatuhan integritas ilmiah (*DATA SINTETIS / PROTOTIPE*).
  * **Pita Status Peringatan BMKG (Alert Ribbon):** Indikator warna tingkat bahaya (Normal hijau, Waspada kuning, Siaga oranye, Awas merah).
  * **Panel Kontrol Peta Mengambang:** Toggle layer sungai S1–S5, sungai hulu, stasiun fisik/virtual, serta selektor peta dasar (OpenStreetMap, Abu-abu CartoDB, dan Google Hybrid Satellite).
  * **Panel Tab Operasional:** Berisi Ringkasan Situasi, Tabel Status Stasiun (S1 fisik, S2–S5 virtual), Prediksi Nowcasting 10–20 menit, Riwayat Event Anomali, dan Prediksi Waktu Tiba Dampak Hilir.
  * **Dock Grafik Waktu (Chart.js):** Panel grafik collapsible di bagian bawah untuk memantau tren TDS, Turbidity, dan Suhu dengan selektor titik histori.
  * **Peta Satelit Default:** Diatur ke Google Hybrid Satellite untuk visualisasi bentang alam nyata di sepanjang sungai Cisadane.

---

### C. Fase 3 — Integrasi Real-Time Google Sheets (Sensor S1)
* **Sumber Data:** Google Sheets real-time (`https://docs.google.com/spreadsheets/d/1biSAKieP7HVAi030iyCSKGNhSGHXtBYPx8MkN_aSWJ0`).
* **Karakteristik Data:** Masuk setiap ~5 detik dari mikrokontroler lapangan dengan modul GPS, LoRa, sensor DS18B20, TDS, dan Turbidity.
* **Implementasi:**
  1. **Modul Ingest Pintar ([`src/ingest_sheet.py`](src/ingest_sheet.py)):**
     * Mengunduh data CSV via HTTP publik tanpa membutuhkan API key berbayar.
     * Mampu mendeteksi variasi format kolom mikrokontroler (dengan atau tanpa kolom `no`).
     * Menolak dan membuang derau transmisi radio/LoRa yang korup (seperti teks acak `:waQ...`).
     * Mengelompokkan data 5 detik ke dalam jendela 10 menit standar pipeline menggunakan **nilai median** untuk meredam lonjakan fluktuasi sesaat.
     * Menyimpan data mentah berstempel waktu di `data/raw/` dan memperbarui `data/raw/water_quality_raw_sheets_latest.csv`.
     * Terintegrasi dengan pemicu pipeline otomatis (`--run-pipeline`) yang efisien (~8–10 detik) dan menangani `KeyboardInterrupt` secara bersih.
  2. **Integrasi Backend ([`web/app.py`](web/app.py)):**
     * Menambahkan endpoint `/api/sync_sheet` (GET/POST) untuk memicu proses ingestion dan pembaruan pipeline langsung dari antarmuka web.
  3. **Tombol "Tarik Sheets" di Frontend:**
     * Menambahkan tombol hijau interaktif pada navbar dashboard untuk sinkronisasi instan satu kali klik.

---

## 3. Matriks Pengujian & Verifikasi

Semua kode baru dilengkapi pengujian otomatis dan diverifikasi langsung:

| Kategori Tes | File Tes | Jumlah Tes | Status |
| :--- | :--- | :---: | :---: |
| **Baseline Lama (Fase 1–10)** | Seluruh file di `tests/test_*.py` | 181 tes | **PASS** |
| **Geometri Sungai Stitched** | `tests/test_river_geom_stitched.py` | 4 tes | **PASS** |
| **Endpoint Web & Dashboard** | `tests/test_web_dashboard.py` | 4 tes | **PASS** |
| **Ingestion Google Sheets** | `tests/test_ingest_sheet.py` | 5 tes | **PASS** |
| **TOTAL** | `python -m unittest discover tests` | **194 tes** | **100% LULUS** |

---

## 4. Struktur File yang Dibuat / Diperbarui

```
aquatrace-nowcasting/
├── src/
│   ├── river_geom.py               # Diperbarui: integrasi stitched GIS
│   ├── source_point.py             # Diperbarui: penambahan reach_polyline
│   ├── generate_upstream_geojson.py# Baru: generator GeoJSON hulu S1
│   ├── ingest_sheet.py             # Baru: parser & agregator Google Sheets
│   └── run_pipeline.py             # Pipeline terpadu 12 modul
├── gis/
│   └── river_upstream_s1.geojson   # Baru: alur sungai hulu S1 (~5 km)
├── web/
│   ├── app.py                      # Diperbarui: endpoint GIS & /api/sync_sheet
│   ├── templates/index.html        # Diperbarui: redesain dashboard BMKG & tombol sync
│   └── static/
│       ├── css/app.css             # Diperbarui: styling BMKG & layout floating
│       └── js/app.js               # Diperbarui: logic map, chart, clock, sync sheet
├── tests/
│   ├── test_river_geom_stitched.py # Baru: uji akurasi GIS
│   ├── test_web_dashboard.py       # Baru: uji endpoint & elemen HTML
│   └── test_ingest_sheet.py        # Baru: uji parser, filter derau, agregasi
├── data/
│   ├── raw/                        # Penyimpanan data mentah berstempel waktu
│   └── sample/test_sheet.csv       # Sampel data Google Sheets untuk uji offline
└── DOKUMENTASI_PROGRESS_2026-11-18.md # File dokumentasi ini
```

---

## 5. Panduan Pengoperasian untuk Pengguna

### Menjalankan Sinkronisasi Google Sheets via Terminal:
```powershell
.\.venv\Scripts\python.exe src\ingest_sheet.py --run-pipeline
```

### Menjalankan Dashboard Web:
```powershell
.\.venv\Scripts\python.exe web\app.py
```
*Buka browser di `http://127.0.0.1:5000` dan klik tombol hijau **"Tarik Sheets"** kapan pun Anda ingin memperbarui data langsung dari lapangan.*
