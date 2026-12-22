# Dokumentasi Lengkap Sistem AQUATRACE

**AQUATRACE** (*River Water Quality Anomaly Monitoring and Impact Nowcasting System*) adalah prototipe sistem pemantauan kualitas air sungai, deteksi dini anomali, prakiraan jangka pendek (*nowcasting*), estimasi ruas kandidat sumber gangguan, dan visualisasi peta operasional berbasis web/GIS.

Studi kasus pengembangan saat ini berfokus pada **Sungai Cisadane** sepanjang ruas studi **6,0 km** dengan arsitektur **5 Stasiun Pemantauan Fisik (`S1` hingga `S5`)** dan penarikan data berkala setiap **10 menit** untuk **empat parameter kualitas air**:
- **TDS (*Total Dissolved Solids*)** dalam satuan `ppm` / `mg/L`
- **EC (*Electrical Conductivity*)** dalam satuan `µS/cm` (dihitung dari TDS terkalibrasi dan suhu DS18B20)
- **Turbidity (Kekeruhan)** dalam satuan `NTU`
- **Temperature (Suhu Air)** dalam satuan `°C`

> **PENTING — Alur Kerja & Prinsip Integritas Ilmiah**
> 1. **Akuisisi Stasiun Lapangan (`S1`–`S5`):** Masing-masing stasiun menyentuh air dan mengakuisisi sensor tiap **30 detik**, menghitung EC dari TDS dan suhu (total 4 parameter), menyimpan baris mentah ke SD Card (`firmware/transmiter/transmiter.ino`), lalu mengirimkannya via LoRa ke penerima ESP32 (`firmware/reciver/reciver.ino`) untuk diunggah ke Google Sheets.
> 2. **Konfigurasi 5 Google Sheets:** Saat ini link Google Sheet **`S1`** aktif pada tab `gid=629271145`. Untuk **`S2`–`S5`** yang link-nya belum dikirim, sistem tetap memperlakukan kelimanya sebagai stasiun fisik dengan status `NO_DATA` (*Menunggu Link Sheet*) tanpa mencampurkan data simulasi palsu.
> 3. **Baseline 30 Menit Pertama & Danger Line:** Web menarik data tiap **10 menit**, menghitung baseline (**Median + MAD**) dari **30 menit pertama** masing-masing stasiun, lalu menentukan **Danger Line** Modified Z-Score:
>    - **Normal:** $|Z| \le 2$
>    - **Waspada:** $2 < |Z| < 3$
>    - **Awas:** $|Z| \ge 3$
> 4. **Batas Interpretasi Sensor:** Sensor TDS, EC, dan Turbidity **tidak dapat** mengidentifikasi jenis polutan kimia tertentu secara spesifik. Keluaran lokalisasi adalah **kandidat stasiun/ruas bermasalah**, bukan titik koordinat pasti.

---

## Daftar Isi
1. [Konsep Dasar untuk Pemula](#1-konsep-dasar-untuk-pemula)
2. [Arsitektur Sistem & Alur Data](#2-arsitektur-sistem--alur-data)
3. [Struktur Direktori & File Proyek](#3-struktur-direktori--file-proyek)
4. [Konfigurasi Terpusat (`src/aq_config.py`)](#4-konfigurasi-terpusat-srcaq_configpy)
5. [Penjelasan Detail Setiap Modul & Metode Ilmiah](#5-penjelasan-detail-setiap-modul--metode-ilmiah)
   - [Tahap 1: Pengenalan & Pembacaan CSV (`main.py`)](#tahap-1-pengenalan--pembacaan-csv-mainpy)
   - [Akuisisi Data Real-Time (`ingest.py`, `ingest_sheet.py`, `auto_ingest.py`)](#akuisisi-data-real-time-ingestpy-ingest_sheetpy-auto_ingestpy)
   - [Tahap 2: Preprocessing & Quality Flags (`src/preprocessing.py`)](#tahap-2-preprocessing--quality-flags-srcpreprocessingpy)
   - [Tahap 3: Statistical Baseline & Validasi Referensi (`src/baseline.py`, `src/validate_baseline.py`)](#tahap-3-statistical-baseline--validasi-referensi-srcbaselinepy-srcvalidate_baselinepy)
   - [Tahap 4: Deteksi Anomali Modified Z-Score (`src/anomaly_detection.py`)](#tahap-4-deteksi-anomali-modified-z-score-srcanomaly_detectionpy)
   - [Tahap 5: Simulasi Stasiun Virtual (`src/virtual_stations.py`)](#tahap-5-simulasi-stasiun-virtual-srcvirtual_stationspy)
   - [Tahap 6: Segmentasi Event Anomali (`src/event_segmentation.py`)](#tahap-6-segmentasi-event-anomali-srcevent_segmentationpy)
   - [Tahap 7: Nowcasting 10 & 20 Menit (`src/nowcasting.py`)](#tahap-7-nowcasting-10--20-menit-srcnowcastingpy)
   - [Tahap 8: Estimasi Ruas & Titik Kandidat Sumber (`src/source_reach.py`, `src/source_point.py`)](#tahap-8-estimasi-ruas--titik-kandidat-sumber-srcsource_reachpy-srcsource_pointpy)
   - [Tahap 9: Kuantifikasi Ketidakpastian Monte Carlo (`src/uncertainty.py`)](#tahap-9-kuantifikasi-ketidakpastian-monte-carlo-srcuncertaintypy)
   - [Tahap 10: Dampak Hilir, Evaluasi, Visualisasi, & Ekspor Dashboard](#tahap-10-dampak-hilir-evaluasi-visualisasi--ekspor-dashboard)
6. [Subsistem GIS & Geometri Sungai](#6-subsistem-gis--geometri-sungai)
7. [Dashboard Web & API Flask (`web/`)](#7-dashboard-web--api-flask-web)
8. [Panduan Instalasi, Menjalankan Program, & Pengujian (PowerShell)](#8-panduan-instalasi-menjalankan-program--pengujian-powershell)
9. [Referensi Ilmiah & Catatan Pengembangan Lanjutan](#9-referensi-ilmiah--catatan-pengembangan-lanjutan)

---

## 1. Konsep Dasar untuk Pemula

Sebelum masuk ke detail kode, berikut penjelasan istilah-istilah inti yang digunakan di AQUATRACE:

- **Time Series (Deret Waktu):** Data yang dicatat secara berurutan berdasarkan waktu (misalnya setiap 10 menit: `06:00`, `06:10`, `06:20`, dst.).
- **Chainage (`km`):** Jarak menyusuri alur sungai yang diukur dari titik acuan hulu (`S1 = 0,0 km`) menuju ke arah hilir (`S5 = 6,0 km`). Nilai chainage negatif (misalnya `-1,2 km`) berarti lokasi berada di **hulu** (sebelum) stasiun `S1`.
- **Preprocessing:** Tahap pemeriksaan kebersihan data sebelum dianalisis. Di AQUATRACE, data kotor atau ekstrem **tidak langsung dihapus**, melainkan diberi label penanda (*quality flag*).
- **Baseline (Kondisi Normal):** Nilai rujukan kondisi air saat normal. AQUATRACE menggunakan **Median** (nilai tengah) dan **MAD** (*Median Absolute Deviation*), bukan rata-rata (*mean*) dan standar deviasi, karena median jauh lebih tahan terhadap lonjakan data ekstrem (*outlier*).
- **Nowcasting:** Prakiraan kondisi dalam jangka sangat pendek (dalam sistem ini: **10 menit** dan **20 menit** ke depan), serta perkiraan waktu tiba gangguan ke stasiun di hilir.
- **Pipeline:** Rangkaian program yang dijalankan berurutan, di mana keluaran (*output*) satu modul menjadi masukan (*input*) bagi modul berikutnya.

---

## 2. Arsitektur Sistem & Alur Data

Alur kerja AQUATRACE memisahkan **lapisan komputasi data science** (`src/`) dan **lapisan antarmuka web/GIS** (`web/`). Halaman web **tidak pernah** menghitung ulang model statistik; web hanya membaca file JSON/CSV hasil ekspor pipeline.

```mermaid
flowchart TD
    A["Sumber Data: CSV Sampel / Serial Arduino / Google Sheets"] --> B["Ingestion (ingest.py / ingest_sheet.py)"]
    B --> C["Preprocessing & Quality Flags (preprocessing.py)"]
    C --> D["Statistical Baseline: Median + MAD (baseline.py)"]
    D --> E["Deteksi Anomali: Modified Z-Score (anomaly_detection.py)"]
    E --> F["Simulasi Stasiun Virtual S2-S5 (virtual_stations.py)"]
    F --> G["Segmentasi Event (event_segmentation.py)"]
    G --> H["Nowcasting 10 & 20 Menit (nowcasting.py)"]
    G --> I["Estimasi Ruas & Titik Sumber (source_reach.py, source_point.py)"]
    I --> J["Kuantifikasi Ketidakpastian Monte Carlo (uncertainty.py)"]
    G --> K["Prediksi Dampak Hilir (downstream_impact.py)"]
    H --> L["Ekspor Dashboard JSON (export_json.py)"]
    J --> L
    L --> M["Dashboard Operasional Flask + Leaflet + Chart.js (web/app.py)"]
```

---

## 3. Struktur Direktori & File Proyek

```text
aquatrace-nowcasting/
├── AGENTS.md                        # Aturan kerja & standar mentor/integritas ilmiah
├── README.md                        # Ringkasan cepat penggunaan proyek
├── requirements.txt                 # Daftar pustaka Python yang dibutuhkan
├── main.py                          # Program pengenalan Tahap 1 (eksplorasi CSV)
├── DOKUMENTASI_PROGRESS_2026-11-18.md
├── REKAP_PERUBAHAN_2026-11-14.md
│
├── data/
│   ├── raw/                         # Data mentah hasil ingestion (immutable / tidak diubah)
│   ├── sample/                      # Generator & dataset sintetis untuk pengembangan/uji
│   │   ├── generate_sample.py
│   │   ├── generate_scenario2_s2_s3.py
│   │   ├── water_quality_sample.csv
│   │   ├── water_quality_sample_scn1_hulu_s1.csv
│   │   └── test_sheet.csv
│   └── processed/                   # Hasil olahan tiap tahap pipeline (CSV & JSON)
│
├── docs/
│   ├── DOKUMENTASI_LENGKAP_AQUATRACE.md  # Dokumen ini
│   ├── dashboard_contract.md        # Kontrak format data antara Data Science & Web/GIS
│   ├── references.md                # Daftar rujukan ilmiah & ambang provisional
│   └── progress_*.md                # Catatan perkembangan harian
│
├── gis/                             # Data spasial GeoJSON sungai Cisadane & stasiun
│   ├── river.geojson                # Garis sungai ruas studi S1-S5
│   ├── river_upstream_s1.geojson    # Garis sungai hulu S1 (±5 km ke arah hulu)
│   ├── river_full_stitched.geojson  # Alur sungai lengkap hasil penggabungan (stitched)
│   ├── river_real.geojson / river_elevation.geojson
│   └── stations.geojson             # Koordinat titik stasiun S1-S5
│
├── output/
│   ├── dashboard/                   # File JSON siap saji untuk frontend web/app.py
│   │   ├── latest.json
│   │   ├── forecast.json
│   │   ├── events.json
│   │   └── meta.json
│   └── plots/                       # Grafik statis PNG hasil src/make_plots.py
│
├── src/                             # Seluruh modul pemrosesan, analisis, & GIS
│   ├── aq_config.py                 # Konfigurasi terpusat (satu sumber kebenaran)
│   ├── run_pipeline.py              # Orkestrator untuk menjalankan seluruh pipeline
│   ├── ingest.py / ingest_sheet.py / auto_ingest.py
│   ├── preprocessing.py
│   ├── baseline.py / validate_baseline.py
│   ├── anomaly_detection.py
│   ├── virtual_stations.py
│   ├── event_segmentation.py
│   ├── nowcasting.py
│   ├── source_reach.py / source_point.py
│   ├── uncertainty.py
│   ├── downstream_impact.py
│   ├── evaluation.py
│   ├── export_json.py
│   ├── make_plots.py
│   └── river_geom.py / generate_upstream_geojson.py / ...
│
├── tests/                           # 26 file unit test (total 222 kasus uji otomatis)
└── web/                             # Aplikasi web Flask & antarmuka dashboard
    ├── app.py
    ├── templates/index.html
    └── static/ (css/app.css, js/app.js)
```

---

## 4. Konfigurasi Terpusat (`src/aq_config.py`)

Agar tidak terjadi perbedaan angka antar modul, semua parameter utama disimpan di satu file: `src/aq_config.py`.

| Konstanta | Nilai Saat Ini | Penjelasan |
|---|---|---|
| `STATIONS_ORDER` | `["S1", "S2", "S3", "S4", "S5"]` | Urutan stasiun dari hulu ke hilir. |
| `PHYSICAL_STATIONS` | `["S1"]` | Hanya `S1` yang merupakan sensor fisik; lainnya virtual. |
| `CHAINAGE_KM` | `S1: 0.0, S2: 1.5, S3: 3.0, S4: 4.5, S5: 6.0` | Jarak tiap stasiun dari hulu (`km`). |
| `SAMPLING_INTERVAL_MIN` | `10.0` | Interval waktu antar sampel (`menit`). |
| `FLOW_VELOCITY_M_S` | `2.5` | **Asumsi simulasi** kecepatan rambat anomali (`m/s`). |
| `ATTENUATION` | `S1: 1.00, S2: 0.90, S3: 0.75, S4: 0.60, S5: 0.45` | Faktor peredaman amplitudo anomali ke arah hilir (asumsi). |
| `DISPERSION_WINDOW` | `S1: 1, S2: 1, S3: 2, S4: 2, S5: 3` | Lebar jendela penyebaran/pelebaran pulsa ke hilir (asumsi). |
| `WARNING_ABS_Z` | `2.0` | Ambang batas $|Z|$ untuk status `WARNING` (provisional). |
| `ANOMALY_ABS_Z` | `3.0` | Ambang batas $|Z|$ untuk kandidat `ANOMALI` (provisional). |
| `MIN_CONSECUTIVE` | `2` | Jumlah sampel berturut-turut minimum agar sah menjadi `ANOMALI`. |
| `EVENT_WINDOW_TOLERANCE_MINUTES` | `40.0` | Toleransi jendela waktu untuk mengaitkan anomali antar stasiun dalam satu event. |
| `IMPACT_THRESHOLDS` | `tds: {low: 300, high: 500}`, `turbidity: {low: 25, high: 50}` | Ambang dampak nowcasting (provisional, belum mengacu baku mutu resmi). |
| `TEMP_DELTA_THRESHOLDS` | `{low: 1.0, high: 2.0}` | Perubahan suhu terhadap baseline (`°C`) untuk kategori dampak. |
| `MIN_SAMPLES_PER_HOUR` | `6` | Jumlah sampel minimum agar median suhu per-jam (diurnal) dipakai. |

Fungsi `lag_samples_from_velocity(chainage_km, velocity_m_s, interval_min)` menghitung berapa sampel waktu tunda (*lag*) dari `S1` ke stasiun virtual:
$$\text{lag} = \text{round}\left(\frac{\text{chainage\_km} \times 1000}{\text{velocity\_m\_s} \times \text{interval\_min} \times 60}\right)$$
Dengan kecepatan asumsi `2.5 m/s` dan interval `10 menit`, tiap `1,5 km` menghasilkan lag `1` sampel (`S2 = 1`, `S3 = 2`, `S4 = 3`, `S5 = 4`).

---

## 5. Penjelasan Detail Setiap Modul & Metode Ilmiah

### Tahap 1: Pengenalan & Pembacaan CSV (`main.py`)
Dirancang untuk pemula guna memahami struktur dataset awal (`timestamp, station_id, tds, turbidity, temperature`).
- Membaca `data/sample/water_quality_sample.csv` menggunakan `pandas.read_csv(..., parse_dates=["timestamp"])`.
- Menampilkan informasi dataset, 5 baris pertama (`df.head(5)`), statistik deskriptif (`df.describe()`), tipe data kolom (`df.dtypes`), serta ringkasan label sintetis (`data_label`).

### Akuisisi Data Real-Time (`ingest.py`, `ingest_sheet.py`, `auto_ingest.py`)
AQUATRACE mendukung tiga jalur masuk data mentah yang semuanya menyimpan hasil ke `data/raw/` tanpa mengubah data lama:
1. **`src/ingest.py` (Serial Arduino):**
   - Membaca baris data dari mikrokontroler melalui port serial (`pyserial`) atau mode simulasi (`--simulate`).
   - Kelas `IntervalAggregator` mengumpulkan pembacaan berfrekuensi tinggi menjadi ringkasan interval 10 menit standar pipeline.
2. **`src/ingest_sheet.py` (Google Sheets Real-Time):**
   - Mengunduh CSV publik dari Google Sheets sensor lapangan `S1` (tanpa API key).
   - Mendeteksi variasi kolom mikrokontroler, membuang baris yang rusak akibat derau transmisi radio/LoRa, mendeteksi kondisi `COMMISSIONING_MODE` (saat sensor belum dicelupkan ke air atau uji bangku), serta mengagregasi data ~5 detik menjadi jendela 10 menit menggunakan **nilai median** agar lonjakan sesaat (*spike*) teredam.
   - Mendukung flag `--run-pipeline` untuk langsung memicu seluruh analisis setelah menarik data.
3. **`src/auto_ingest.py` (Background Ingestion):**
   - Orkestrator latar belakang (`start_background`, `stop_background`, `get_status`) untuk menarik data Google Sheets secara periodik dan menjalankan ulang pipeline otomatis.

### Tahap 2: Preprocessing & Quality Flags (`src/preprocessing.py`)
**Tujuan:** Memeriksa integritas data mentah dan menandai masalah tanpa menghapus anomali lingkungan yang sah.
- **Input:** CSV mentah (`data/sample/*.csv` atau `data/raw/*.csv`).
- **Output:** `data/processed/water_quality_processed.csv` dan `data/processed/preprocessing_report.json`.
- **Mekanisme Quality Flags:** Setiap baris diberi kolom `quality_flags`:
  - `VALID`: Data lolos seluruh pemeriksaan.
  - `MISSING`: Terdapat nilai kosong (`NaN`).
  - `INVALID_FORMAT`: Nilai tidak dapat dikonversi ke angka/waktu yang valid.
  - `PHYSICALLY_INVALID`: Melanggar hukum fisika dasar (misal TDS atau turbidity negatif, suhu di luar batas wajar air).
  - `SENSOR_RANGE_EXCEEDED`: Melampaui rentang kerja sensor (provisional). **Catatan:** Baris ini tetap dipertahankan pada baseline/deteksi agar kejadian ekstrem tetap terpantau.
  - `DUPLICATE`: Duplikat kombinasi `(timestamp, station_id)` — seluruh baris dalam kelompok duplikat ditandai.
  - `IRREGULAR_INTERVAL`: Baris tepat setelah celah (*gap*) waktu yang menyimpang dari 10 menit.
  - `GPS_OUT_OF_RANGE`: Koordinat GPS cadangan berada di luar kotak batas wilayah studi (jika kolom GPS tersedia).
  - `COMMISSIONING_MODE`: Data uji bangku / sensor belum di dalam air.

### Tahap 3: Statistical Baseline & Validasi Referensi (`src/baseline.py`, `src/validate_baseline.py`)
**Tujuan:** Menetapkan nilai acuan kondisi normal per parameter.
- **Mengapa Median + MAD?** Pada data lingkungan, saat terjadi lonjakan polusi atau kekeruhan, nilai *mean* (rata-rata) dan *standard deviation* akan ikut tertarik naik sehingga menyembunyikan anomali berikutnya. **Median** dan **MAD** (*Median Absolute Deviation*) bersifat *robust* (kebal terhadap outlier).
- **Rumus MAD:**
  $$\text{MAD} = \text{median}\left(|x_i - \text{median}(x)|\right)$$
  Dengan faktor konsistensi normal `MAD_CONSISTENCY_FACTOR = 1.4826` saat dibutuhkan fallback (`std * 1.4826`), dan `MAD_EPSILON = 1e-6` jika seluruh data bernilai identik.
- **Pengecualian:** Baris dengan flag `MISSING`, `INVALID_FORMAT`, `PHYSICALLY_INVALID`, `DUPLICATE`, atau `COMMISSIONING_MODE` dikecualikan. Jika mayoritas data berstatus commissioning, perhitungan baseline ditolak untuk mencegah baseline palsu.
- **Suhu Diurnal:** Menghitung median suhu per jam (00–23) bila sampel per jam $\ge$ `MIN_SAMPLES_PER_HOUR` (`6`), karena suhu air sungai secara alami naik di siang hari dan turun di malam hari.
- **Output:** `data/processed/baseline.json`.
- **Validasi Referensi (`src/validate_baseline.py`):** Modul *read-only* yang membandingkan `baseline.json` terhadap `data/processed/reference_baseline_cisadane.json` (data literatur Cisadane: Ramadhawati et al., 2021) dan menghasilkan `data/processed/baseline_validation_report.json`.

### Tahap 4: Deteksi Anomali Modified Z-Score (`src/anomaly_detection.py`)
**Tujuan:** Mengukur seberapa jauh penyimpangan setiap pengukuran dari kondisi baseline.
- **Rumus Modified Z-Score (Iglewicz & Hoaglin, 1993):**
  $$Z_i = \frac{0.6745 \times (x_i - \text{median})}{\text{MAD}}$$
  *(Catatan: Rujukan asli memakai ambang $3{,}5$; AQUATRACE memakai ambang proyek `WARNING_ABS_Z = 2.0` dan `ANOMALY_ABS_Z = 3.0`.)*
- **Aturan Status Baris:**
  - `EXCLUDED`: Baris memiliki flag pengecualian (rusak/duplikat/commissioning).
  - `WARNING`: Nilai $|Z|$ maksimum antar parameter $\ge 2.0$.
  - `ANOMALI`: Nilai $|Z| \ge 3.0$ muncul minimal **`MIN_CONSECUTIVE = 2` sampel berturut-turut** (untuk menyaring gangguan sesaat 1 titik).
  - `NORMAL`: Selain kondisi di atas.
- **Output:** `data/processed/anomaly_detected.csv` dan `data/processed/anomaly_report.json`.

### Tahap 5: Simulasi Stasiun Virtual (`src/virtual_stations.py`)
**Tujuan:** Membentuk deret waktu stasiun hilir simulasi (`S2`–`S5`) dari data stasiun fisik `S1`.
- **Metode:** Aproksimasi sederhana konsep *advection–dispersion* (bukan solusi persamaan diferensial ADE penuh):
  1. **Lag (Tunda Waktu):** Menggeser sinyal `S1` sesuai waktu tempuh ke `S2`–`S5`.
  2. **Atenuasi (Peredaman):** Mengalikan selisih terhadap baseline dengan faktor `ATTENUATION` (makin ke hilir makin melemah akibat pengenceran).
  3. **Dispersi (Penyebaran):** Merata-ratakan bergerak (*moving window*) selebar `DISPERSION_WINDOW` sehingga puncak menyebar lebih landai.
  4. **Noise:** Menambahkan derau acak kecil (`NOISE_SIGMA = 0.5`, seed tetap `42` agar reprodusibel).
- Mendukung kalibrasi eksternal dari `data/processed/virtual_calibration.json` jika tersedia, atau jatuh kembali ke `aq_config.py`.
- Setelah nilai `S2`–`S5` terbentuk, skor Modified Z-Score dan status masing-masing stasiun dihitung ulang.
- **Output:** `data/processed/all_stations_processed.csv` dan `data/processed/virtual_station_config.json`.

### Tahap 6: Segmentasi Event Anomali (`src/event_segmentation.py`)
**Tujuan:** Mengelompokkan baris-baris `ANOMALI` yang berurutan pada setiap stasiun menjadi satu kejadian (*event*) terstruktur dengan `event_id`.
- Menghitung waktu mulai (`start_time`), waktu selesai (`end_time`), durasi (`duration_minutes`), parameter dominan, nilai puncak Z-Score, dan tingkat keparahan (*severity*).
- **Output:** `data/processed/events.csv` dan `data/processed/events.json`.

### Tahap 7: Nowcasting 10 & 20 Menit (`src/nowcasting.py`)
**Tujuan:** Memperkirakan nilai TDS, Turbidity, dan Suhu pada `t + 10 menit` dan `t + 20 menit` di setiap stasiun.
- **Metode:** Menggunakan regresi linier sederhana (`_forecast_linear`) pada jendela `WINDOW_SIZE = 6` sampel terakhir (sekitar 1 jam terakhir) per stasiun dan per parameter. Jika data bersih $< 3$ titik, digunakan nilai terakhir (*persistence*).
- **Klasifikasi Dampak (`impact_level`):** Menilai hasil prediksi terhadap `IMPACT_THRESHOLDS` dan `TEMP_DELTA_THRESHOLDS` menjadi kategori `rendah`, `sedang`, atau `tinggi` (provisional).
- **Output:** `data/processed/forecast.csv` dan `data/processed/forecast.json`.

### Tahap 8: Estimasi Ruas & Titik Kandidat Sumber (`src/source_reach.py`, `src/source_point.py`)
**Tujuan:** Memperkirakan di ruas sungai mana gangguan pertama kali muncul.
- **`src/source_reach.py`:**
  - Mencari stasiun paling hulu yang pertama kali mendeteksi anomali dalam toleransi jendela `EVENT_WINDOW_TOLERANCE_MINUTES = 40.0`.
  - Memetakan stasiun pertama ke ruas kandidat:
    - Pertama terdeteksi di `S1` $\rightarrow$ kandidat ruas **`hulu S1`**
    - Pertama terdeteksi di `S2` $\rightarrow$ kandidat ruas **`S1-S2`**
    - Demikian seterusnya hingga `S4-S5`.
  - Menghitung estimasi kecepatan rambat (`propagation_velocity_m_per_s`) beserta nilai $R^2$ dari regresi jarak vs. waktu deteksi antar stasiun.
  - **Output:** `data/processed/source_reach.csv` dan `data/processed/source_reach.json`.
- **`src/source_point.py`:**
  - Mengonversi estimasi chainage (`km`) dan batas ruas menjadi koordinat geografis `(lat, lon)` serta `reach_polyline` yang menempel persis pada alur sungai menggunakan `src/river_geom.py`.
  - **Output:** `data/processed/source_point.csv` dan `data/processed/source_point.json`.

### Tahap 9: Kuantifikasi Ketidakpastian Monte Carlo (`src/uncertainty.py`)
**Tujuan:** Mengukur seberapa stabil/konsisten penentuan ruas kandidat terhadap ketidakpastian waktu deteksi dan faktor peredaman.
- Menjalankan simulasi Monte Carlo sebanyak **`N_ITERATIONS = 100`** kali (`RANDOM_SEED = 42`):
  - Memberi gangguan waktu deteksi (*jitter*) sebesar `[-1, 0, +1]` sampel.
  - Memvariasikan faktor atenuasi sebesar $\pm 10\%$ (`ATTENUATION_VARIATION = 0.10`).
- Menghitung frekuensi terpilihnya ruas kandidat yang sama, menghasilkan **`consistency_score_percent`** (`0–100%`).
- **Output:** `data/processed/uncertainty.json`.

### Tahap 10: Dampak Hilir, Evaluasi, Visualisasi, & Ekspor Dashboard
1. **`src/downstream_impact.py`:**
   - Fitur peringatan dini ke hilir: dari event anomali di stasiun fisik (`S1`), memprediksi **waktu tiba** dan **nilai puncak** serta level dampak di stasiun hilir (`S2`–`S5`).
   - Menandai kolom `evaluation_type = "closure_test_on_simulated_data"` selama stasiun hilir masih berupa simulasi.
   - **Output:** `data/processed/downstream_impact.csv` dan `data/processed/downstream_impact.json`.
2. **`src/evaluation.py`:**
   - Menguji akurasi algoritma secara kuantitatif pada `N_SAMPLES = 200` skenario sintetis acak (kecepatan diacak `1,5–3,5 m/s` agar tidak sirkular dengan asumsi `2,5 m/s`), mengukur *exact accuracy*, *adjacent accuracy*, *detection rate*, dan *velocity error*.
   - **Output:** `data/processed/evaluation_report.json`.
3. **`src/make_plots.py`:**
   - Membuat 4 grafik PNG statis di `output/plots/` (`01_timeseries_s1_turbidity.png`, `02_zscore_s1.png`, `03_station_attenuation.png`, `04_nowcasting_20min.png`).
4. **`src/export_json.py`:**
   - Mengemas hasil pipeline ke format JSON ringkas dan valid (tanpa `NaN`) di `output/dashboard/` (`latest.json`, `forecast.json`, `events.json`, `meta.json`) sesuai kontrak di `docs/dashboard_contract.md`.

---

## 6. Subsistem GIS & Geometri Sungai

Agar titik stasiun, titik estimasi sumber, dan garis ruas kandidat menempel pada alur nyata Sungai Cisadane (bukan garis lurus di daratan), digunakan modul-modul GIS berikut:
- **`src/river_geom.py`:** Mengonversi `chainage_km` menjadi koordinat `(lon, lat)` menggunakan alur sungai gabungan (`gis/river_full_stitched.geojson`), mendukung chainage negatif (hulu `S1`), dan menghasilkan `reach_polyline` mengikuti kelokan sungai.
- **`src/generate_upstream_geojson.py`:** Menghasilkan lapisan `gis/river_upstream_s1.geojson` (±5 km ke hulu dari `S1`).
- **`src/prepare_gis_cisadane_v2.py`, `src/regenerate_gis_origin.py`, `src/snap_all_to_river.py`, `src/snap_stations_to_river.py`:** Utilitas untuk menempelkan (*snapping*) koordinat stasiun ke alur sungai nyata, menghitung jarak kumulatif, serta menyiapkan profil elevasi.

---

## 7. Dashboard Web & API Flask (`web/`)

Aplikasi web dijalankan oleh `web/app.py` (Flask) dan antarmuka `web/templates/index.html`, `web/static/css/app.css`, serta `web/static/js/app.js`.

### Fitur Antarmuka Operasional
- **Navbar Operasional:** Jam WIB langsung, waktu pembaruan data terakhir, *countdown* auto-refresh 60 detik, lencana status data (*DATA SINTETIS / PROTOTIPE*), serta tombol **"Tarik Sheets"** untuk sinkronisasi instan dari Google Sheets.
- **Pita Status Peringatan (*Alert Ribbon*):** Menampilkan tingkat bahaya sistem secara sekilas (Normal, Waspada, Siaga, Awas).
- **Peta Interaktif Leaflet:** Menampilkan peta dasar (Google Hybrid Satellite default, OpenStreetMap, CartoDB), layer sungai `S1`–`S5`, layer hulu `S1`, marker stasiun berwarna sesuai status (`NORMAL` hijau, `WARNING` kuning, `ANOMALI` merah, `NO_DATA` abu-abu), serta garis ruas kandidat & titik estimasi sumber.
- **Panel Tab Operasional & Dock Grafik (Chart.js):** Ringkasan situasi, tabel status stasiun, tabel nowcasting 10–20 menit, riwayat event, prediksi dampak hilir, dan grafik deret waktu interaktif.

### Daftar Endpoint API Flask (`web/app.py`)
| Endpoint | Metode | Fungsi |
|---|---|---|
| `/` | `GET` | Halaman utama dashboard (`index.html`). |
| `/api/latest` | `GET` | Isi `output/dashboard/latest.json` (status terkini, ruas kandidat, skor konsistensi). |
| `/api/forecast` | `GET` | Isi `output/dashboard/forecast.json` (nowcasting 10 & 20 menit). |
| `/api/events` | `GET` | Isi `output/dashboard/events.json` (daftar event anomali). |
| `/api/meta` | `GET` | Isi `output/dashboard/meta.json` (metadata, versi, disclaimer). |
| `/api/timeseries` | `GET` | Data grafik deret waktu (`?station=S1&parameter=turbidity&limit=120`). |
| `/api/source-reach` | `GET` | Tabel `data/processed/source_reach.csv` dalam JSON. |
| `/api/source-point` | `GET` | Isi `data/processed/source_point.json` (koordinat & `reach_polyline`). |
| `/api/downstream` | `GET` | Isi `data/processed/downstream_impact.json` (prediksi waktu tiba & puncak hilir). |
| `/api/sync_sheet` | `GET`, `POST` | Menarik data Google Sheets terbaru dan menjalankan pipeline otomatis. |
| `/api/ingest_status` & `/api/status` | `GET` | Status siklus *auto-ingest* latar belakang. |
| `/api/validation` | `GET` | Ringkasan validasi baseline terhadap referensi Cisadane. |
| `/gis/stations.geojson` | `GET` | GeoJSON titik stasiun `S1`–`S5`. |
| `/gis/river.geojson` | `GET` | GeoJSON garis sungai ruas studi. |
| `/gis/river_upstream_s1.geojson` | `GET` | GeoJSON garis sungai hulu `S1`. |
| `/health` | `GET` | Pemeriksaan ketersediaan file-file penting sistem. |

---

## 8. Panduan Instalasi, Menjalankan Program, & Pengujian (PowerShell)

Semua perintah di bawah dijalankan dari folder proyek `d:\foto2\greenovation\aquatrace-nowcasting` menggunakan **Windows PowerShell**.

### A. Persiapan Lingkungan Virtual (`.venv`)
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### B. Menjalankan Program Tahap 1 (Pengenalan CSV)
```powershell
.\.venv\Scripts\python.exe main.py
```

### C. Menjalankan Seluruh Pipeline Data Science (Tahap 2–10)
```powershell
# Pipeline standar (preprocessing hingga export_json)
.\.venv\Scripts\python.exe src\run_pipeline.py

# Menggunakan file input skenario tertentu
.\.venv\Scripts\python.exe src\run_pipeline.py --input data\sample\water_quality_sample_scn1_hulu_s1.csv

# Menjalankan pipeline + dampak hilir + evaluasi kuantitatif sintetis
.\.venv\Scripts\python.exe src\run_pipeline.py --with-extras
```

### D. Menjalankan Ingestion Data (Arduino / Google Sheets)
```powershell
# Simulasi pembacaan serial Arduino (tanpa perangkat keras terpasang)
.\.venv\Scripts\python.exe src\ingest.py --simulate --fast

# Tarik data real-time Google Sheets stasiun S1 dan langsung jalankan pipeline
.\.venv\Scripts\python.exe src\ingest_sheet.py --run-pipeline
```

### E. Menjalankan Dashboard Web
```powershell
.\.venv\Scripts\python.exe web\app.py
```
Setelah berjalan, buka browser dan akses `http://127.0.0.1:5000`.

### F. Menjalankan Pengujian Otomatis (Unit Tests)
```powershell
.\.venv\Scripts\python.exe -m unittest discover tests
```
Pada pemeriksaan terakhir (`2026-12-22`), seluruh **228 unit test** di folder `tests/` berjalan dan **lulus 100% (`OK`)**, termasuk pengujian arsitektur 5 stasiun, 4 parameter (`tds`, `ec`, `turbidity`, `temperature`), parser paket RX/TX baru (`gid=629271145`), baseline 30 menit pertama, dan *Danger Line*.

---

## 9. Referensi Ilmiah & Catatan Pengembangan Lanjutan

### Rujukan yang Digunakan
- **Baseline Median + MAD:** Rousseeuw & Croux (1993), *Alternatives to the median absolute deviation*, JASA; serta Leys et al. (2013), *Detecting outliers: Do not use standard deviation around the mean, use absolute deviation around the median*, J. Exp. Social Psych.
- **Modified Z-Score:** Iglewicz & Hoaglin (1993), *How to Detect and Handle Outliers*, ASQC Quality Press.
- **QC Data Sensor Akuatik:** Jones et al. (2022), *Toward automating post processing of aquatic sensor data*, Environmental Modelling & Software (`pyhydroqc`).
- **Konsep Advection–Dispersion:** Fischer et al. (1979), *Mixing in Inland and Coastal Waters*, Academic Press.
- **Referensi Lapangan Cisadane:** Ramadhawati et al. (2021), *Jurnal Sains dan Teknologi Lingkungan* 13(2):76–91 (digunakan di `src/validate_baseline.py`).

### Hal yang Masih Bersifat Provisional / TODO Sebelum Deployment Lapangan
1. **Baku Mutu Resmi:** Ambang dampak (`IMPACT_THRESHOLDS` di `src/aq_config.py`) masih bersifat provisional dan perlu diverifikasi terhadap peraturan baku mutu air sungai Indonesia (mis. PP No. 22 Tahun 2021).
2. **Datasheet & Kalibrasi Sensor:** Batas operasional sensor (`SENSOR_BOUNDS` di `src/preprocessing.py`) perlu disesuaikan dengan *datasheet* sensor fisik final dan hasil kalibrasi lapangan.
3. **Kecepatan Aliran Nyata:** `FLOW_VELOCITY_M_S = 2.5 m/s` adalah asumsi simulasi; untuk operasi nyata di Sungai Cisadane, nilai ini harus diganti dengan pengukuran kecepatan aliran lapangan (misalnya dengan pelampung atau ADV).
4. **Validasi Stasiun Hilir:** Selama `S2`–`S5` masih berupa stasiun virtual, prediksi dampak hilir hanya merupakan *closure test* pada data simulasi, bukan validasi lapangan.
