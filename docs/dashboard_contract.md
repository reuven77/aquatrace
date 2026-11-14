# AQUATRACE - Kontrak Data Dashboard (Data Science -> Web/GIS)

Versi: 0.1 (data sintetis)
Tanggal: 5 November 2026
Pemilik: Divisi Data Science
Pemakai: Divisi Web/GIS

## Prinsip
Web TIDAK menghitung ulang model. Web hanya menampilkan file yang sudah
dihasilkan pipeline data science. Jika angka berubah, sumbernya di pipeline,
bukan di frontend.

## Sumber data (folder tetap, jangan dipindah)
output/dashboard/latest.json     -> status terkini + status per stasiun + koordinat
output/dashboard/forecast.json   -> nowcasting 10 dan 20 menit per stasiun
output/dashboard/events.json     -> daftar event anomali (id, waktu, durasi, severity)
output/dashboard/meta.json       -> versi, disclaimer data sintetis, daftar file
data/processed/all_stations_processed.csv -> time series S1-S5 untuk grafik
data/processed/forecast.csv               -> tabel nowcasting mentah
data/processed/events.csv                 -> tabel event mentah
data/processed/source_reach.csv           -> tabel estimasi ruas masuk
gis/stations.geojson                      -> titik S1-S5 (placeholder, ganti dari QGIS)
gis/river.geojson                         -> garis sungai (placeholder, ganti dari QGIS)

## Endpoint yang sudah disediakan Flask (web/app.py)
GET /                    -> halaman dashboard
GET /api/latest          -> isi latest.json
GET /api/forecast        -> isi forecast.json
GET /api/events          -> isi events.json
GET /api/meta            -> isi meta.json
GET /api/timeseries?station=S1&parameter=turbidity&limit=120 -> data grafik
GET /api/source-reach    -> isi source_reach.csv sebagai JSON
GET /gis/stations.geojson
GET /gis/river.geojson
GET /health              -> cek semua file ada (boolean)

## Konvensi nilai
- Status stasiun: NORMAL / WARNING / ANOMALI / NO_DATA / EXCLUDED
- Level dampak nowcasting: rendah / sedang / tinggi
- Velocity: meter per detik (bisa null jika data kurang)
- Confidence: 0-100 (persen, integer)
- Nilai tak-terdefinisi dikirim sebagai null (JSON valid), BUKAN NaN
- data_label TIDAK boleh ditampilkan sebagai input model; hanya ada di
  field catatan/evaluasi terpisah

## Aturan warna marker (sudah dipakai di dummy)
NORMAL -> hijau, WARNING -> kuning, ANOMALI -> merah, NO_DATA -> abu

## Yang masih pending (tugas Web/GIS nanti)
1. Ganti gis/stations.geojson dan gis/river.geojson dengan hasil QGIS final.
2. (Opsional, nilai tambah) time slider untuk melihat warna marker per waktu.
3. (Opsional, untuk final offline) unduh Leaflet + Chart.js ke web/static/vendor
   agar demo tidak bergantung internet.

## Disclaimer wajib tampil di UI
"Data sintetis/prototipe. Bukan pengukuran sensor nyata pada tahap ini."


---

## Pembaruan 2026-11-14

### Field baru di `output/dashboard/latest.json`
- `consistency_score_percent` : skor konsistensi Monte Carlo (0-100) = frekuensi ruas kandidat terpilih. **Gunakan ini sebagai satu-satunya indikator keyakinan di UI.** Bukan probabilitas terverifikasi.
- `consistency_score_note` : teks penjelasan yang boleh ditampilkan sebagai tooltip.
- `data_origin` : asal data (`SIMULATED stations S2-S5; synthetic input`).
- `confidence_percent` tetap ada hanya untuk kompatibilitas mundur.

### Endpoint baru
- `GET /api/downstream` -> isi `data/processed/downstream_impact.json`: prediksi waktu tiba, puncak, dan level dampak di stasiun hilir dari anomali stasiun fisik. Kolom `evaluation_type` = `closure_test_on_simulated_data` selama stasiun hilir adalah simulasi (uji konsistensi, bukan validasi lapangan).

### File proses baru
- `data/processed/downstream_impact.csv|json`, `data/processed/evaluation_report.json`, `data/raw/water_quality_raw_*.csv` (dari `src/ingest.py`).
