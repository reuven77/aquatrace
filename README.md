# AQUATRACE - Monitoring Anomali dan Nowcasting Kualitas Air Sungai (5 Stasiun & 4 Parameter)

Sistem pemantauan kualitas air sungai real-time, penentuan *Danger Line* Modified Z-Score, lokalisasi ruas kandidat bermasalah, dan *nowcasting* 10 & 20 menit ke depan (studi kasus: Sungai Cisadane, ruas 6,0 km).

- **Stasiun Pemantauan (5 Stasiun Fisik):** `S1` (0,0 km), `S2` (1,5 km), `S3` (3,0 km), `S4` (4,5 km), `S5` (6,0 km).
  - Link Google Sheet `S1` aktif pada tab `gid=629271145`.
  - Slot link Google Sheet `S2`–`S5` sudah disiapkan di `src/aq_config.py` (stasiun yang belum diberi link ditampilkan sebagai `NO_DATA` / *Menunggu Link Sheet*).
- **4 Parameter Kualitas Air:**
  1. **TDS** (`ppm` / `mg/L`)
  2. **EC (*Electrical Conductivity*)** (`µS/cm`, dihitung dari TDS terkalibrasi & suhu)
  3. **Turbidity / Kekeruhan** (`NTU`)
  4. **Temperature / Suhu** (`°C`)

## Alur Kerja Sistem

```text
1. Stasiun S1-S5 menyentuh air -> akuisisi sensor tiap 30 detik (TDS, suhu, kekeruhan)
2. Hitung EC dari TDS dan suhu (total 4 parameter) -> simpan ke SD Card (transmiter.ino)
3. Kirim 4 parameter via LoRa ke penerima ESP32 (reciver.ino) -> unggah ke Google Sheets
4. Web menarik data dari Google Sheets tiap 10 menit (ingest_sheet.py / auto_ingest.py)
5. Hitung Baseline (Median + MAD) dari 30 menit pertama masing-masing stasiun (baseline.py)
6. Hitung Modified Z-Score & Danger Line per stasiun (anomaly_detection.py):
     - Normal  : |Z| <= 2
     - Waspada : 2 < |Z| < 3
     - Awas    : |Z| >= 3
7. Tentukan kandidat stasiun/ruas bermasalah (source_reach.py, source_point.py)
8. Nowcasting 10 dan 20 menit ke depan untuk 4 parameter di 5 stasiun (nowcasting.py)
9. Tampil di dashboard operasional: peta, grafik Danger Line, & tabel status (web/app.py)
```

## Cara Cepat (Windows PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Tarik data Google Sheets terbaru (S1-S5) dan jalankan seluruh pipeline
.\.venv\Scripts\python.exe src\ingest_sheet.py --run-pipeline

# Atau jalankan pipeline pada dataset CSV lokal
.\.venv\Scripts\python.exe src\run_pipeline.py

# Jalankan dashboard web (auto-ingest tiap 10 menit aktif otomatis)
.\.venv\Scripts\python.exe web\app.py             # http://127.0.0.1:5000

# Jalankan seluruh unit test
.\.venv\Scripts\python.exe -m unittest discover tests
```

## Cara Menambahkan Link Google Sheets Stasiun `S2`–`S5`

Saat link Google Sheets untuk `S2`–`S5` sudah tersedia, tempelkan langsung link-nya (baik format `/edit?gid=...` maupun `/export?format=csv&gid=...`) di `src/aq_config.py` pada bagian `get_station_sheet_urls()`, atau melalui environment variable `AQUATRACE_SHEET_URL_S2` s/d `AQUATRACE_SHEET_URL_S5`.

## Modul Utama & Firmware

| File / Folder | Fungsi |
|---|---|
| `firmware/transmiter/transmiter.ino` | Firmware pemancar Arduino + sensor TDS, Turbidity, DS18B20, GPS, SD Card, & LoRa |
| `firmware/reciver/reciver.ino` | Firmware penerima LoRa ESP32 + antrean WiFi upload ke Google Sheets |
| `src/aq_config.py` | Konfigurasi terpusat (5 stasiun, link Sheets, rumus EC, *Danger Line*, ambang) |
| `src/ingest_sheet.py`, `src/auto_ingest.py` | Penarikan multi-sheet `S1`–`S5` tiap 10 menit & parser paket `R`/`A` tahan derau LoRa |
| `src/preprocessing.py` | Validasi 4 parameter & *quality flags* per stasiun |
| `src/baseline.py` | Baseline Median + MAD dari **30 menit pertama** per stasiun (`S1`–`S5`) |
| `src/anomaly_detection.py` | Modified Z-Score & klasifikasi *Danger Line* (`NORMAL`, `WASPADA`, `AWAS`) |
| `src/source_reach.py`, `src/source_point.py` | Identifikasi kandidat stasiun & ruas sungai bermasalah |
| `src/nowcasting.py` | Prediksi 10 & 20 menit ke depan untuk 4 parameter pada 5 stasiun |
| `src/export_json.py`, `web/app.py` | Ekspor JSON & server web dashboard interaktif (Leaflet + Chart.js) |
| `docs/DOKUMENTASI_LENGKAP_AQUATRACE.md` | Dokumentasi teknis lengkap seluruh sistem |

## Jalankan Server dan Tunnel ngrok

Gunakan dua shortcut desktop:

1. `AQUATRACE - Run Server` menjalankan dashboard pada `http://127.0.0.1:5000`.
2. `AQUATRACE - Run ngrok Tunnel` membuka alamat publik sementara untuk akses dari luar jaringan.

Urutan menjalankan:

1. Jalankan shortcut server.
2. Tunggu server menampilkan `Running on http://127.0.0.1:5000`.
3. Jalankan shortcut ngrok.
4. Salin alamat `https://...ngrok-free.app` yang ditampilkan oleh ngrok.

Tanpa shortcut, jalankan dari folder proyek:

```powershell
.\run_server.bat
.\run_ngrok_tunnel.bat
```
