# AQUATRACE - Monitoring Anomali dan Nowcasting Kualitas Air Sungai

Prototipe sistem peringatan dini kualitas air sungai (studi kasus: Sungai Cisadane, ruas studi 6,0 km).
Parameter: TDS (mg/L), turbidity (NTU), suhu (C), interval 10 menit.

> **Status data:** semua data saat ini **sintetis**. Hanya **S1** yang direncanakan fisik (Arduino Mega 2560 + sensor TDS, turbidity, DS18B20).
> **S2-S5 adalah stasiun SIMULASI** turunan S1 (asumsi di `src/aq_config.py`). Hasil pipeline = uji konsistensi algoritma, **bukan validasi lapangan**.

## Cara cepat (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# seluruh pipeline Phase 2-10 sekaligus
python src\run_pipeline.py
python src\run_pipeline.py --with-extras          # + dampak hilir + evaluasi

# dashboard
python web\app.py                                 # http://127.0.0.1:5000

# tes
python -m unittest discover tests
```

## Alur pipeline

```
data/sample/*.csv (atau data/raw/*.csv dari ingest.py)
 -> preprocessing -> baseline -> anomaly_detection -> virtual_stations
 -> event_segmentation -> nowcasting -> source_reach -> source_point
 -> uncertainty -> export_json -> web/app.py
 (+ downstream_impact, evaluation)
```

| Modul | Fungsi |
|---|---|
| `src/aq_config.py` | **Konfigurasi terpusat** (stasiun, jarak, ambang, asumsi simulasi) |
| `src/run_pipeline.py` | Jalankan semua tahap dengan satu perintah |
| `src/preprocessing.py` | Validasi + quality flags (data asli tidak diubah) |
| `src/baseline.py` | Median + MAD, plus median suhu per jam |
| `src/anomaly_detection.py` | Modified Z-Score, anomali = >=2 kandidat berturut-turut |
| `src/virtual_stations.py` | Simulasi S2-S5 (lag dari kecepatan asumsi, atenuasi, dispersi, noise) |
| `src/event_segmentation.py` | Gabung anomali menjadi event |
| `src/nowcasting.py` | Prediksi 10 & 20 menit per stasiun (tren linier) |
| `src/source_reach.py`, `source_point.py` | Ruas kandidat sumber + titik estimasi |
| `src/uncertainty.py` | Monte Carlo -> skor konsistensi |
| `src/downstream_impact.py` | **Peringatan dini hilir**: waktu tiba + puncak + level dampak |
| `src/evaluation.py` | Evaluasi kuantitatif pada skenario sintetis dengan kebenaran diketahui |
| `src/ingest.py` | Baca Arduino via serial (atau simulator), tulis CSV mentah baru per sesi |
| `src/river_geom.py` | Chainage -> koordinat sepanjang sungai (ekstrapolasi di luar ujung) |

## Prinsip ilmiah

- Bedakan: pengukuran nyata / data sintetis / stasiun simulasi / asumsi / hasil tervalidasi.
- Keluaran lokalisasi = **ruas kandidat**, bukan lokasi pasti. Anomali bukan otomatis pencemaran.
- Skor keyakinan = **skor konsistensi Monte Carlo**, bukan probabilitas terverifikasi.
- `data_label` tidak pernah menjadi input model (hanya evaluasi).
- Semua ambang bersifat provisional sampai dikalibrasi dengan sensor nyata. Lihat `docs/references.md`.

## Dokumen

`AGENTS.md` (aturan kerja), `docs/dashboard_contract.md` (kontrak data ke web/GIS), `docs/progress_*.md` (catatan progres), `docs/references.md` (referensi).
