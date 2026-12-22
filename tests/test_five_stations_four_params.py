"""
AQUATRACE - tests/test_five_stations_four_params.py
===================================================
Pengujian terpadu untuk pembaruan arsitektur 5 Stasiun (S1-S5) & 4 Parameter (TDS, EC, Turbidity, Suhu):
1. Normalisasi link Google Sheet baru (gid=629271145) & slot kosong S2-S5.
2. Parsing paket RX/TX firmware terbaru (transmiter.ino & reciver.ino: paket R 30s & paket A 10m).
3. Multi-sheet ingestion saat S2-S5 belum ada link (NO_URL) maupun saat ke-5 stasiun aktif.
4. Perhitungan Baseline dari 30 menit pertama secara independen per stasiun (S1-S5).
5. Klasifikasi Danger Line (Normal |Z|<=2, Waspada 2<|Z|<3, Awas |Z|>=3), lokalisasi ruas bermasalah,
   dan Nowcasting 10 & 20 menit untuk 4 parameter.
6. Endpoint dashboard /api/timeseries?parameter=ec beserta garis Danger Line.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
WEB = ROOT / "web"

for p in (str(ROOT), str(SRC), str(WEB)):
    if p not in sys.path:
        sys.path.insert(0, p)

import anomaly_detection as ad  # noqa: E402
import aq_config as cfg  # noqa: E402
import baseline as bl  # noqa: E402
import export_json as ej  # noqa: E402
import ingest_sheet as ish  # noqa: E402
import nowcasting as nc  # noqa: E402
import preprocessing as prep  # noqa: E402
import source_reach as sr  # noqa: E402
import virtual_stations as vs  # noqa: E402
from web.app import app  # noqa: E402


class TestFiveStationsArchitecture(unittest.TestCase):
    def test_sheet_url_normalization_and_gid_629271145(self):
        edit_url = (
            "https://docs.google.com/spreadsheets/d/"
            "1biSAKieP7HVAi030iyCSKGNhSGHXtBYPx8MkN_aSWJ0/edit?gid=629271145#gid=629271145"
        )
        norm = cfg.normalize_sheet_csv_url(edit_url)
        self.assertEqual(
            norm,
            "https://docs.google.com/spreadsheets/d/"
            "1biSAKieP7HVAi030iyCSKGNhSGHXtBYPx8MkN_aSWJ0/export?format=csv&gid=629271145",
        )
        urls = cfg.get_station_sheet_urls()
        self.assertIn("gid=629271145", urls["S1"])
        for st in ("S2", "S3", "S4", "S5"):
            self.assertIn(st, urls)

    def test_ec_conversion_matches_transmitter_firmware(self):
        # Pada suhu 25 C: EC25 = tds / 0.5, EC_aktual = EC25 * 1.0
        self.assertAlmostEqual(cfg.compute_ec_from_tds_temp(150.0, 25.0), 300.0, places=4)
        # Pada suhu 30 C: EC_aktual = 300 * (1 + 0.02 * 5) = 330.0
        self.assertAlmostEqual(cfg.compute_ec_from_tds_temp(150.0, 30.0), 330.0, places=4)

    def test_parse_transmitter_raw_R_and_avg_A_packets(self):
        # Paket R mentah 30 detik dari transmiter.ino + rssi,snr dari reciver.ino
        raw_r = (
            "R,2026-12-22 10:00:30,30000,-6.175244,106.630100,12,3,"
            "27.50,250.0,172.2,344.4,361.6,1.230,4.500,4.100,11.4,1,-75,8.5"
        )
        rec_r = ish.parse_sheet_line(raw_r, station_id="S2")
        self.assertIsNotNone(rec_r)
        self.assertEqual(rec_r["station_id"], "S2")
        self.assertAlmostEqual(rec_r["temperature"], 27.50)
        self.assertAlmostEqual(rec_r["tds"], 172.2)
        self.assertAlmostEqual(rec_r["ec"], 361.6)
        self.assertAlmostEqual(rec_r["turbidity"], 11.4)

        # Paket A rata-rata 10 menit dari transmiter.ino + rssi,snr dari reciver.ino
        avg_a = "A,2026-12-22 10:10:00,-6.175244,106.630100,20,27.50,172.2,344.4,361.6,4.100,11.4,1,-74,9.0"
        rec_a = ish.parse_sheet_line(avg_a, station_id="S3")
        self.assertIsNotNone(rec_a)
        self.assertEqual(rec_a["station_id"], "S3")
        self.assertAlmostEqual(rec_a["tds"], 172.2)
        self.assertAlmostEqual(rec_a["ec"], 361.6)
        self.assertAlmostEqual(rec_a["turbidity"], 11.4)

        # Baris dengan header Google Sheets
        hdr_line = "waktu,waktu_ms,lat,lon,sat,fix,suhu_c,tds_mentah,tds_ppm,ec25_us,ec_us,tds_volt,turb_v0,turb_volt,turb_ntu,nomor,rssi,snr"
        hmap = ish.build_header_map(hdr_line)
        self.assertIsNotNone(hmap)
        data_line = "2026-12-22 10:01:00,60000,-6.175244,106.630100,12,3,28.00,260.0,178.5,357.0,378.4,1.250,4.500,4.050,12.8,2,-76,8.2"
        rec_h = ish.parse_sheet_line(data_line, station_id="S1", header_map=hmap)
        self.assertIsNotNone(rec_h)
        self.assertAlmostEqual(rec_h["ec"], 378.4)
        self.assertAlmostEqual(rec_h["turbidity"], 12.8)

    def test_multi_station_ingest_skips_unconfigured_s2_to_s5(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            s1_csv = tmp_path / "s1_sheet.csv"
            s1_csv.write_text(
                "waktu,lat,lon,n_row,suhu_c,tds_ppm,ec25_us,ec_us,turb_volt,turb_ntu,kiriman,rssi,snr\n"
                "2026-12-22 08:00:00,-6.175,106.630,20,27.0,150.0,300.0,312.0,4.2,10.0,1,-70,9.0\n"
                "2026-12-22 08:10:00,-6.175,106.630,20,27.2,152.0,304.0,317.4,4.2,10.5,2,-71,8.8\n",
                encoding="utf-8",
            )
            stats = ish.run_ingest_all_stations(
                station_urls={"S1": "", "S2": "", "S3": "", "S4": "", "S5": ""},
                local_station_files={"S1": s1_csv},
                out_dir=tmp_path / "raw",
                verbose=False,
            )
            self.assertEqual(stats["configured_stations"], ["S1"])
            self.assertEqual(stats["missing_url_stations"], ["S2", "S3", "S4", "S5"])
            df_out = pd.read_csv(stats["latest_file"])
            self.assertIn("ec", df_out.columns)
            self.assertEqual(set(df_out["station_id"]), {"S1"})

    def test_first_30_minutes_baseline_and_5_station_danger_line_pipeline(self):
        """
        Verifikasi end-to-end 5 stasiun:
        - Baseline diambil dari 30 menit pertama per stasiun (tidak tercemar lonjakan menit ke-50+).
        - Danger Line membedakan NORMAL (|Z|<=2), WASPADA (2<|Z|<3), dan AWAS (|Z|>=3).
        - Jika S3 mengalami Awas sementara S1 & S2 Normal, ruas kandidat adalah 'S2-S3'.
        - Nowcasting menghasilkan prediksi 10 & 20 menit untuk 4 parameter (termasuk predicted_ec).
        """
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            rows = []
            ts_list = pd.date_range("2026-12-22 08:00:00", periods=8, freq="10min")
            # Tiap stasiun punya profil awal 30 menit pertama (indeks 0..3: 08:00..08:30)
            base_tds = {"S1": 140.0, "S2": 150.0, "S3": 160.0, "S4": 170.0, "S5": 180.0}
            jitters = [-2.0, 2.0, -1.5, 1.5, 0.5, 0.0, -0.5, 1.0]

            for st in cfg.STATIONS_ORDER:
                for i, ts in enumerate(ts_list):
                    tds = base_tds[st] + jitters[i]
                    turb = 10.0 + (0.4 if i % 2 == 0 else -0.4)
                    temp = 27.0
                    # Pada menit ke-60 & ke-70 (i=6,7), buat lonjakan besar HANYA di S3
                    if st == "S3" and i in (6, 7):
                        tds = 420.0
                        turb = 65.0
                    ec = cfg.compute_ec_from_tds_temp(tds, temp)
                    rows.append({
                        "timestamp": ts.strftime("%Y-%m-%d %H:%M:%S"),
                        "station_id": st,
                        "tds": tds,
                        "ec": round(ec, 2),
                        "turbidity": turb,
                        "temperature": temp,
                    })

            raw_csv = tmp_path / "five_stations_raw.csv"
            pd.DataFrame(rows).to_csv(raw_csv, index=False)

            _, df_proc = prep.run_preprocessing(str(raw_csv), str(tmp_path))
            self.assertIn("ec", df_proc.columns)

            base_json = tmp_path / "baseline.json"
            proc_csv = tmp_path / "water_quality_processed.csv"
            baseline = bl.run_baseline(str(proc_csv), str(base_json), window_minutes=30.0)

            # Pastikan ke-5 stasiun READY dan baseline S3 tetap ~160 (tidak tertarik lonjakan 420 di menit 60-70)
            self.assertEqual(set(baseline["stations_ready"]), {"S1", "S2", "S3", "S4", "S5"})
            s3_med_tds = baseline["by_station"]["S3"]["parameters"]["tds"]["median"]
            self.assertAlmostEqual(s3_med_tds, 160.0, delta=2.5)
            self.assertIn("ec", baseline["by_station"]["S3"]["parameters"])

            # Deteksi anomali 5 stasiun
            det_df, _ = ad.run_anomaly_detection(df_proc, baseline)
            self.assertIn("ec_z", det_df.columns)
            self.assertIn("danger_level", det_df.columns)

            # S3 pada timestamp terakhir berstatus AWAS / ANOMALI, sedangkan S1 & S2 NORMAL
            s3_last = det_df[det_df["station_id"] == "S3"].iloc[-1]
            s1_last = det_df[det_df["station_id"] == "S1"].iloc[-1]
            self.assertEqual(s3_last["danger_level"], "AWAS")
            self.assertEqual(s3_last["overall_status"], "ANOMALI")
            self.assertEqual(s1_last["danger_level"], "NORMAL")

            # Pass-through physical stations (tanpa simulasi palsu)
            all_df = vs.run_virtual_stations_from_any(det_df, baseline, simulate_missing=False)
            self.assertTrue((all_df["station_type"] == "physical").all())

            # Kandidat stasiun & ruas bermasalah harus menunjuk S3 dan ruas S2-S3
            sr_report = sr.run_source_reach(all_df, None)
            self.assertEqual(sr_report["latest_status"]["first_detected_station"], "S3")
            self.assertEqual(sr_report["latest_status"]["candidate_reach"], "S2-S3")

            # Nowcasting 10 & 20 menit menghasilkan 4 parameter termasuk predicted_ec
            fc_df, fc_status, _ = nc.generate_forecasts(all_df, baseline, horizons_minutes=[10, 20])
            self.assertEqual(fc_status, "ACTIVE")
            self.assertIn("predicted_ec", fc_df.columns)
            self.assertEqual(set(fc_df["station_id"].unique()), {"S1", "S2", "S3", "S4", "S5"})

            # Export JSON menyertakan ec dan danger_level
            fc_report = nc.build_forecast_report(fc_df, baseline)
            latest_json = ej._build_latest(all_df, baseline, sr_report, {}, fc_report, {})
            s3_export = [s for s in latest_json["station_status"] if s["station_id"] == "S3"][0]
            self.assertEqual(s3_export["danger_level"], "AWAS")
            self.assertIsNotNone(s3_export["ec"])

    def test_web_timeseries_ec_endpoint_returns_danger_lines(self):
        client = app.test_client()
        resp = client.get("/api/timeseries?station=S1&parameter=ec&limit=30")
        self.assertEqual(resp.status_code, 200)
        payload = json.loads(resp.data.decode("utf-8"))
        self.assertEqual(payload["parameter"], "ec")
        self.assertIn("danger_lines", payload)


if __name__ == "__main__":
    unittest.main()
