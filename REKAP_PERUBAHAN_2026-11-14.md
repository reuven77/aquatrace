# REKAP DOKUMENTASI LENGKAP PERUBAHAN SISTEM AQUATRACE
**Tanggal:** 14 November 2026  
**Proyek:** AQUATRACE — Sistem Deteksi Anomali & Nowcasting Dampak Kualitas Air Sungai Cisadane  
**Subkomponen:** GIS Engine, Estimasi Sumber Limbah, & Dashboard Operasional Web  

---

## DAFTAR ISI
1. [Ringkasan Eksekutif](#1-ringkasan-eksekutif)
2. [Penerapan Bundel Pembaruan Awal](#2-penerapan-bundel-pembaruan-awal)
3. [Fase 1: Revisi Geometri GIS Hulu S1](#3-fase-1-revisi-geometri-gis-hulu-s1)
4. [Fase 2: Redesain Dashboard Operasional Gaya BMKG (INA-SIAM)](#4-fase-2-redesain-dashboard-operasional-gaya-bmkg-ina-siam)
5. [Penyempurnaan Lanjutan: Peta Satelit & Perbaikan Grafik](#5-penyempurnaan-lanjutan-peta-satelit--perbaikan-grafik)
6. [Hasil Pengujian Unit (Unit Tests)](#6-hasil-pengujian-unit-unit-tests)
7. [Daftar Berkas yang Dibuat, Diubah, dan Dicadangkan](#7-daftar-berkas-yang-dibuat-diubah-dan-dicadangkan)
8. [Riwayat Commit Git](#8-riwayat-commit-git)
9. [Panduan Operasional Menjalankan Sistem](#9-panduan-operasional-menjalankan-sistem)

---

## 1. Ringkasan Eksekutif

Pada sesi kerja ini, dilakukan perbaikan menyeluruh terhadap subsistem GIS, model penentuan koordinat ruas hulu, dan tata muka (UI/UX) dashboard pemantauan kualitas air AQUATRACE. 

| Parameter | Kondisi Awal | Kondisi Akhir | Status / Keterangan |
| :--- | :--- | :--- | :--- |
| **Total Unit Tests** | 130 lulus | **189 lulus (OK)** | +59 tes baru, 0 error, 0 fail |
| **Jarak Estimasi Sumber ke Sungai** | ~0.5 – 1.0 km (melenceng) | **0.00 meter** | Memenuhi syarat (&le; 30 m) |
| **Bentuk Ruas Hulu S1 di Peta** | Runtuh 1 titik / garis lurus | **11 titik kelokan nyata** | Mengikuti sungai asli 100% |
| **Tampilan Peta Dasar** | OpenStreetMap standar | **Citra Satelit Resolusi Tinggi** | Google Hybrid + label jalan/tempat |
| **Arsitektur Web** | Monolitik (1 file HTML raksasa) | **Modular MVC terpisah** | `index.html`, `app.css`, `app.js` |
| **Grafik Runtun Waktu** | Tidak interaktif / terputus | **Dock bawah responsif** | Chart.js 120 titik dengan filter |
| **Status Peringatan Sistem** | Banner teks sederhana | **Pita Peringatan BMKG** | Normal, Waspada, Siaga, Awas |

---

## 2. Penerapan Bundel Pembaruan Awal

Sebelum revisi GIS dan dashboard, bundel pembaruan `aquatrace_update` diterapkan ke dalam repositori dengan aman menggunakan mode `--archive`:

* **27 Berkas Diterapkan:**
  * Modul baru: `src/aq_config.py` (pusat konfigurasi), `src/downstream_impact.py` (prediksi hilir S2–S5), `src/evaluation.py` (uji 200 skenario sintetis), `src/ingest.py` (simulator/serial ingestion Arduino), `src/run_pipeline.py` (orkestrasi 1 perintah).
  * Pembaruan modul: `anomaly_detection.py`, `baseline.py`, `export_json.py`, `nowcasting.py`, `river_geom.py`, `source_point.py`, `source_reach.py`, `uncertainty.py`, `virtual_stations.py`, `web/app.py`.
  * Dokumentasi baru: `docs/dashboard_contract.md`, `docs/progress_2026-11-14.md`, `docs/references.md`.
* **7 Berkas Legacy Diarsipkan:** File patch lama dan backup sementara dipindahkan ke `archive/legacy_20261114_150222/`.
* **Cadangan Berkas Lama:** Dicadangkan otomatis di `archive/backup_before_update_20261114_150222/`.
* **Hasil Pipeline:** Evaluasi sintetis menghasilkan akurasi ruas tepat **89.5%** dan MAE prediksi waktu tiba hilir **5.0 menit**.

---

## 3. Fase 1: Revisi Geometri GIS Hulu S1

### A. Gejala & Akar Penyebab
* **Gejala:** Garis oranye (ruas kandidat masuknya limbah) dan penanda diamond merah (titik estimasi sumber) berada di daratan kering di luar alur sungai di sebelah hulu (selatan) stasiun S1.
* **Akar Penyebab:**
  1. `src/river_geom.py` hanya membaca `gis/river.geojson` (panjang 6 km, hanya mencakup S1 ke S5). Untuk chainage negatif (hulu S1), fungsi `chainage_to_lonlat()` mengekstrapolasi garis lurus imajiner menjauhi kelokan sungai.
  2. Fungsi frontend `sliceReachPolyline()` memproyeksikan koordinat ke polyline pendek S1–S5. Segmen hulu runtuh menjadi 1 titik dan jatuh ke garis lurus fallback.
  3. Berkas `gis/river_full_stitched.geojson` (1.547 koordinat, 123.8 km) sebenarnya sudah ada di proyek dan memuat Sungai Cisadane hulu S1 (S1 berada di indeks vertex 1048), tetapi belum dihubungkan ke `river_geom.py`.

### B. Perubahan Kode
1. **`src/river_geom.py`:**
   * Ditambahkan fungsi `_load_stitched_extended()`:
     * Hulu S1 (chainage &lt; 0): diekstrak mundur dari indeks vertex 1048 pada `river_full_stitched.geojson` hingga batas ~10 km hulu.
     * Hilir S1 (chainage &ge; 0): tetap menggunakan `river.geojson` (S1–S5) agar stasiun simulasi memiliki perilaku identik 100%.
   * Ditambahkan penanganan batas: jika chainage &lt; -10 km, sistem melakukan *clamping* disertai `UserWarning`.
   * Fallback garis lurus tetap dipertahankan jika file stitched absen atau jika menggunakan file custom pada tes unit.
   * Ditambahkan fungsi `reach_latlon_polyline(c_start, c_end)` untuk menghasilkan list `[[lat, lon], ...]`.
2. **`src/source_point.py`:**
   * Di dalam fungsi `estimate_event_source()`, ditambahkan pemanggilan `river_geom.reach_latlon_polyline()` dan dimasukkan ke atribut baru `reach_polyline` pada kamus event.
3. **`src/generate_upstream_geojson.py` (Baru):**
   * Skrip otomatis untuk menghasilkan layer turunan `gis/river_upstream_s1.geojson` sepanjang ~5 km ke arah hulu (29 titik) tanpa merusak atau mengubah data mentah GIS yang bersifat *immutable*.
4. **`web/app.py`:**
   * Ditambahkan endpoint baru `@app.route("/gis/river_upstream_s1.geojson")`.
5. **`tests/test_river_geom_stitched.py` (Baru):**
   * Dibuat 4 modul tes unit untuk memverifikasi chainage -1 dan -2 km berada &le; 30 m dari sungai, stasiun S1–S5 tidak bergeser, dan fallback bekerja.

### C. Bukti Verifikasi Kriteria Selesai Fase 1
Dijalankan skrip inspeksi geometris titik ke alur sungai nyata:
```text
=== VERIFIKASI JARAK TITIK KE SUNGAI CISADANE NYATA ===
Event E001 (hulu S1):
  Titik Estimasi Sumber : (-6.255264, 106.646090) -> Jarak ke sungai: 0.00 m
  Jumlah titik reach_polyline: 11 koordinat
  Jarak maksimum titik reach_polyline ke sungai: 0.00 m
=======================================================
JARAK MAKSIMUM KESELURUHAN KE SUNGAI: 0.00 m
Status Kriteria (harus <= 30 m): LOLOS (MEMENUHI SYARAT)
=======================================================
```

---

## 4. Fase 2: Redesain Dashboard Operasional Gaya BMKG (INA-SIAM)

### A. Konsep & Arsitektur Baru
Mengubah dashboard yang sebelumnya berbentuk tabel statis biasa menjadi **Portal Monitoring Operasional Berbasis Peta Interaktif** mengacu pada platform meteorologi/hidrologi BMKG (seperti INA-SIAM).

* Berkas asli dicadangkan ke `web/templates/index.html.pre_redesign`.
* Berkas dipecah menjadi 3 lapis arsitektur bersih:
  1. **Struktur:** `web/templates/index.html` (bersih dari script/style inline ribuan baris).
  2. **Gaya:** `web/static/css/app.css` (tema navy operasional, variabel alert, kartu floating).
  3. **Logika:** `web/static/js/app.js` (manajemen peta Leaflet, jam real-time, tab, API polling, Chart.js).

### B. Komponen Tampilan yang Dibangun
1. **Header Navigasi Navy:**
   * Gradasi biru gelap operasional (`#0a2a5e` &rarr; `#0d3b7a`).
   * Logo vektor SVG kustom: tetes air & riak gelombang sungai Cisadane (tanpa mencatut merek BMKG).
   * Jam digital WIB (UTC+7) real-time dengan detik berjalan.
   * Indikator data terakhir dan lencana tetap: `DATA SINTETIS / PROTOTIPE`.
   * Tombol "Perbarui" dengan countdown otomatis tiap 60 detik.
2. **Pita Peringatan Sistem (BMKG Alert Warning Ribbon):**
   * **Normal (Hijau `#10b981`):** Tidak ada anomali.
   * **Waspada (Kuning `#eab308`):** Modified Z-score &ge; 2.0.
   * **Siaga (Oranye `#f97316`):** Anomali severity rendah/sedang.
   * **Awas (Merah `#dc2626`):** Anomali aktif severity tinggi.
   * Menampilkan stasiun deteksi pertama, kandidat ruas masuk, dan **Skor Konsistensi (simulasi)** dengan tooltip catatan ilmiah.
3. **Peta Layar Penuh dengan Floating Panels:**
   * **Panel Kiri (Lapisan Peta):** Checkbox switch untuk Sungai S1–S5, Sungai Hulu S1, Stasiun, Ruas Kandidat, Titik Estimasi Sumber, Rute Aliran Hilir, pemilih peta dasar, dan legenda status.
   * **Panel Kanan (Panel Bertab Operasional):**
     * *Tab Ringkasan:* Ringkasan kartu metrik (Stasiun aktif, Anomali, Max Z, Kecepatan rambat, disclaimer ilmiah).
     * *Tab Stasiun:* Tabel live TDS, turbidity, suhu, Max Z, dan label fisik vs simulasi.
     * *Tab Nowcasting:* Prediksi 10 dan 20 menit per stasiun beserta tingkat risiko dampak.
     * *Tab Event & Sumber:* Rekap event anomali, durasi, koordinat sumber, dan chainage.
     * *Tab Dampak Hilir:* Prediksi waktu tiba di stasiun hilir dan estimasi puncak polutan.
   * **Dock Bawah (Grafik Runtun Waktu):**
     * Panel melayang collapsible yang dapat dilipat/buka (`Buka ▲` / `Tutup ▼`).
     * Dilengkapi dropdown stasiun (S1–S5), parameter (Turbidity, TDS, Suhu), dan jumlah titik (60, 120, 200).
4. **Marker Stasiun & Rute Aliran:**
   * Stasiun berstatus `ANOMALI` memiliki animasi CSS lingkaran berdenyut (`@keyframes pulse-ring`).
   * Kartu popup stasiun memuat data lengkap sensor + hasil prediksi nowcasting +20 menit.
   * Garis putus-putus rute hilir menggambarkan perambatan dampak dari S1 ke S2–S5.

---

## 5. Penyempurnaan Lanjutan: Peta Satelit & Perbaikan Grafik

Setelah pengujian langsung di browser, dilakukan dua penyempurnaan penting:

1. **Pengaktifan Citra Satelit Resolusi Tinggi Default:**
   * Peta default diubah dari OSM menjadi **Google Hybrid Satellite** (`https://mt1.google.com/vt/lyrs=y&x={x}&y={y}&z={z}`) yang menyajikan citra satelit tajam lengkap dengan label jalan, batas wilayah, dan kelurahan di Tangerang.
   * Warna garis sungai diatur menjadi cyan cerah (`#00b4d8` dan `#90e0ef`) agar tampak kontras dan jelas di atas permukaan tanah/vegetasi satelit.
2. **Perbaikan Integrasi Data Grafik Runtun Waktu:**
   * **Masalah:** Grafik sempat tampil kosong (sumbu y `0.0` s/d `1.0` tanpa garis) saat pertama dibuka.
   * **Penyebab:** Pada fungsi `loadTimeseriesChart()` di `app.js`, skrip mencoba mengakses properti `data.points` padahal endpoint Flask `/api/timeseries` mengembalikan format `{ "labels": [...], "values": [...] }`.
   * **Solusi:** `web/static/js/app.js` diperbaiki untuk langsung memetakan `data.labels` dan `data.values`, serta memformat waktu ke format `HH:MM`. Grafik kini langsung menampilkan kurva gelombang kualitas air secara sempurna.

---

## 6. Hasil Pengujian Unit (Unit Tests)

Seluruh suite pengujian Python dijalankan secara komprehensif menggunakan modul `unittest`:

```powershell
.\.venv\Scripts\python.exe -m unittest discover tests
```

### Hasil Akhir:
```text
Ran 189 tests in 7.327s
OK
```

### Rincian Modul Tes:
* **181 Tes Awal Proyek:** Seluruh logika *baseline*, *anomaly detection*, *event segmentation*, *virtual stations*, *nowcasting*, *source reach*, *uncertainty*, *export json*, *downstream impact*, *evaluation*, dan *ingest* tetap **LULUS 100%**.
* **4 Tes Baru Fase 1 (`tests/test_river_geom_stitched.py`):**
  1. `test_chainage_minus_1_and_minus_2_within_30m`: Lulus (jarak 0.00 m).
  2. `test_stations_s1_to_s5_coordinates_unchanged`: Lulus (stabilitas koordinat).
  3. `test_reach_polyline_hulu_s1_points_on_river`: Lulus (> 2 titik, semua &le; 30 m).
  4. `test_fallback_without_stitched_file`: Lulus (fallback garis lurus tetap aktif).
* **4 Tes Baru Fase 2 (`tests/test_web_dashboard.py`):**
  1. `test_root_dashboard_html_and_panel_ids`: Lulus (elemen `#map`, `#statusRibbon`, `#layerPanel`, `#chartDock`, dll. lengkap).
  2. `test_api_endpoints_return_200`: Lulus (seluruh API `/api/*` mengembalikan status HTTP 200).
  3. `test_gis_endpoints_return_200`: Lulus (seluruh endpoint GeoJSON mengembalikan status HTTP 200).
  4. `test_health_check_endpoint`: Lulus (`/health` mengembalikan status `"ok"`).

---

## 7. Daftar Berkas yang Dibuat, Diubah, dan Dicadangkan

### Berkas Baru:
* [`src/generate_upstream_geojson.py`](file:///d:/foto2/greenovation/aquatrace-nowcasting/src/generate_upstream_geojson.py) — Pembuat GeoJSON sungai hulu S1 (~5 km).
* [`gis/river_upstream_s1.geojson`](file:///d:/foto2/greenovation/aquatrace-nowcasting/gis/river_upstream_s1.geojson) — File GeoJSON turunan alur sungai hulu S1.
* [`web/static/css/app.css`](file:///d:/foto2/greenovation/aquatrace-nowcasting/web/static/css/app.css) — Lembar gaya dashboard operasional gaya BMKG.
* [`web/static/js/app.js`](file:///d:/foto2/greenovation/aquatrace-nowcasting/web/static/js/app.js) — Logika frontend Leaflet, Chart.js, dan auto-refresh.
* [`tests/test_river_geom_stitched.py`](file:///d:/foto2/greenovation/aquatrace-nowcasting/tests/test_river_geom_stitched.py) — Pengujian unit geometri sungai hulu S1.
* [`tests/test_web_dashboard.py`](file:///d:/foto2/greenovation/aquatrace-nowcasting/tests/test_web_dashboard.py) — Pengujian unit endpoint web dan kelengkapan layout.

### Berkas yang Dimodifikasi:
* [`src/river_geom.py`](file:///d:/foto2/greenovation/aquatrace-nowcasting/src/river_geom.py) — Integrasi polyline gabungan hulu dari stitched file dan clamping warning.
* [`src/source_point.py`](file:///d:/foto2/greenovation/aquatrace-nowcasting/src/source_point.py) — Penambahan atribut `reach_polyline`.
* [`web/app.py`](file:///d:/foto2/greenovation/aquatrace-nowcasting/web/app.py) — Penambahan route `/gis/river_upstream_s1.geojson`.
* [`web/templates/index.html`](file:///d:/foto2/greenovation/aquatrace-nowcasting/web/templates/index.html) — Kerangka baru dashboard operasional.
* [`.gitignore`](file:///d:/foto2/greenovation/aquatrace-nowcasting/.gitignore) — Penambahan pengecualian folder `scratch/` dan `archive/`.

### Berkas Cadangan (Backup):
* [`web/templates/index.html.pre_fase1`](file:///d:/foto2/greenovation/aquatrace-nowcasting/web/templates/index.html.pre_fase1) — Cadangan sebelum pengerjaan Fase 1.
* [`web/templates/index.html.pre_redesign`](file:///d:/foto2/greenovation/aquatrace-nowcasting/web/templates/index.html.pre_redesign) — Cadangan sebelum redesain Fase 2.

---

## 8. Riwayat Commit Git

Tiga checkpoint commit Git terstruktur telah dibuat pada cabang `master`:

1. **Commit `34238c5`:**  
   `feat(gis): perbaikan alignment hulu S1 dan penambahan reach_polyline`  
   *Menerapkan polyline gabungan sungai nyata pada `river_geom.py`, atribut `reach_polyline` pada `source_point.py`, endpoint layer hulu S1, dan 4 unit test geometri.*

2. **Commit `6772131`:**  
   `feat(dashboard): redesain dashboard operasional peta ala INA-SIAM BMKG`  
   *Merombak dashboard menjadi portal operasional berbasis peta penuh, floating layer control, panel bertab, dock chart, dan 4 unit test dashboard Flask.*

3. **Commit `bde2cf3`:**  
   `fix(dashboard): perbaiki mapping data timeseries chart dan set default peta satelit`  
   *Memperbaiki mapping properti respons timeseries agar kurva grafik terisi kembali dan menyetel citra satelit Google Hybrid sebagai basemap default.*

---

## 9. Panduan Operasional Menjalankan Sistem

### A. Menjalankan Seluruh Pipeline Data Science
Untuk memperbarui data prediksi dan nowcasting:
```powershell
.\.venv\Scripts\python.exe src\run_pipeline.py --with-extras
```

### B. Menjalankan Seluruh Tes Unit
Untuk memastikan seluruh 189 tes valid dan lulus:
```powershell
.\.venv\Scripts\python.exe -m unittest discover tests
```

### C. Menjalankan Dashboard Web Operasional
Untuk menjalankan server dashboard di komputer lokal:
```powershell
.\.venv\Scripts\python.exe web\app.py
```
Akses melalui peramban: `http://127.0.0.1:5000` (Gunakan `Ctrl + F5` jika browser Anda menyimpan cache lama).
