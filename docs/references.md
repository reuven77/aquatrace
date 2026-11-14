# Referensi AQUATRACE

> **Catatan integritas:** daftar ini disusun dari pengetahuan penulis, belum dicek ulang ke sumber aslinya satu per satu. **Verifikasi tiap entri (judul, tahun, halaman, DOI) sebelum dipakai dalam laporan resmi.** Jangan menambah sitasi yang belum pernah dibuka.

## Metode yang dipakai di kode

| Komponen | Metode | Rujukan |
|---|---|---|
| Baseline (`baseline.py`) | Median + MAD (robust terhadap outlier) | Rousseeuw, P. J., & Croux, C. (1993). Alternatives to the median absolute deviation. *Journal of the American Statistical Association*, 88(424), 1273–1283. |
| Deteksi anomali (`anomaly_detection.py`) | Modified Z-Score `0.6745 (x - median) / MAD` | Iglewicz, B., & Hoaglin, D. C. (1993). *How to Detect and Handle Outliers*. ASQC Quality Press. (Rujukan aslinya memakai ambang 3,5; proyek ini memakai 3,0 sebagai kandidat dan 2,0 sebagai peringatan — ambang proyek, bukan dari rujukan.) |
| Pemilihan MAD vs SD | Alasan memakai median/MAD | Leys, C., Ley, C., Klein, O., Bernard, P., & Licata, L. (2013). Detecting outliers: Do not use standard deviation around the mean, use absolute deviation around the median. *Journal of Experimental Social Psychology*, 49(4), 764–766. |
| Praktik QC data sensor air | Inspirasi alur deteksi anomali data sensor akuatik | Jones, A. S., Jones, T. L., & Horsburgh, J. S. (2022). Toward automating post processing of aquatic sensor data. *Environmental Modelling & Software*, 151, 105364. Kode: https://github.com/AmberSJones/pyhydroqc |
| Stasiun virtual (`virtual_stations.py`) | Konsep advection–dispersion: tunda (lag), redam (atenuasi), sebar (dispersi). Di proyek ini hanya **aproksimasi sederhana**, bukan solusi persamaan ADE. | Fischer, H. B., List, E. J., Koh, R. C. Y., Imberger, J., & Brooks, N. H. (1979). *Mixing in Inland and Coastal Waters*. Academic Press. |

## Yang belum punya rujukan (TODO)

- **Ambang dampak** (TDS 300/500 mg/L, turbidity 25/50 NTU, suhu ±1/±2 °C) bersifat **provisional**, belum dibandingkan dengan baku mutu. Kandidat rujukan yang perlu diverifikasi: peraturan baku mutu air sungai Indonesia (mis. PP No. 22 Tahun 2021 beserta lampirannya). Jangan mengutip angka baku mutu sebelum membuka dokumen resminya.
- **Batas sensor** (TDS 0–2000, turbidity 0–1000, suhu 0–45 °C) = provisional; ambil dari datasheet sensor yang dipakai setelah model sensor pasti.
- **Kecepatan aliran Cisadane** (asumsi simulasi 2,5 m/s di `aq_config.py`): ganti dengan pengukuran lapangan atau data resmi yang dapat dirujuk.
