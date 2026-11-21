from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import nowcasting as nc  # noqa: E402


def make_baseline() -> dict:
    return {
        "parameters": {
            "tds": {"median": 180.0, "mad": 10.0},
            "turbidity": {"median": 8.0, "mad": 2.0},
            "temperature": {"median": 27.0, "mad": 1.0},
        }
    }


def make_df(
    tds_values: list[float],
    turbidity_values: list[float] | None = None,
    temperature_values: list[float] | None = None,
    station_id: str = "S1",
) -> pd.DataFrame:
    n = len(tds_values)

    if turbidity_values is None:
        turbidity_values = [8.0] * n

    if temperature_values is None:
        temperature_values = [27.0] * n

    return pd.DataFrame({
        "timestamp": pd.date_range("2026-01-01 00:00:00", periods=n, freq="10min"),
        "station_id": [station_id] * n,
        "tds": tds_values,
        "turbidity": turbidity_values,
        "temperature": temperature_values,
        "data_label": ["SYNTHETIC_NORMAL"] * n,
    })


class TestLinearTrendDirection(unittest.TestCase):
    def test_upward_trend_predicted_higher(self):
        df = make_df([180.0, 190.0, 200.0, 210.0, 220.0, 230.0])
        baseline = make_baseline()

        forecast, *_ = nc.generate_forecasts(df, baseline, horizons_minutes=[10])
        last_row = forecast.iloc[-1]

        self.assertGreater(last_row["predicted_tds"], 230.0)

    def test_downward_trend_predicted_lower(self):
        df = make_df([230.0, 220.0, 210.0, 200.0, 190.0, 180.0])
        baseline = make_baseline()

        forecast, *_ = nc.generate_forecasts(df, baseline, horizons_minutes=[10])
        last_row = forecast.iloc[-1]

        self.assertLess(last_row["predicted_tds"], 180.0)

    def test_flat_trend_predicted_near_last(self):
        df = make_df([180.0, 180.0, 180.0, 180.0, 180.0, 180.0])
        baseline = make_baseline()

        forecast, *_ = nc.generate_forecasts(df, baseline, horizons_minutes=[10])
        last_row = forecast.iloc[-1]

        self.assertAlmostEqual(last_row["predicted_tds"], 180.0, places=3)


class TestClamping(unittest.TestCase):
    def test_tds_not_negative(self):
        df = make_df([100.0, 50.0, 0.0, -50.0, -100.0, -150.0])
        baseline = make_baseline()

        forecast, *_ = nc.generate_forecasts(df, baseline, horizons_minutes=[10, 20])

        self.assertTrue((forecast["predicted_tds"] >= 0.0).all())
        self.assertTrue((forecast["predicted_turbidity"] >= 0.0).all())


class TestImpactLevel(unittest.TestCase):
    def test_tds_sedang(self):
        df = make_df([350.0] * 6)
        baseline = make_baseline()

        forecast, *_ = nc.generate_forecasts(df, baseline, horizons_minutes=[10])
        self.assertEqual(forecast.iloc[-1]["impact_level"], "sedang")

    def test_tds_tinggi(self):
        df = make_df([600.0] * 6)
        baseline = make_baseline()

        forecast, *_ = nc.generate_forecasts(df, baseline, horizons_minutes=[10])
        self.assertEqual(forecast.iloc[-1]["impact_level"], "tinggi")

    def test_turbidity_tinggi(self):
        df = make_df([180.0] * 6, turbidity_values=[60.0] * 6)
        baseline = make_baseline()

        forecast, *_ = nc.generate_forecasts(df, baseline, horizons_minutes=[10])
        self.assertEqual(forecast.iloc[-1]["impact_level"], "tinggi")

    def test_temperature_delta_sedang(self):
        df = make_df([180.0] * 6, temperature_values=[28.5] * 6)
        baseline = make_baseline()

        forecast, *_ = nc.generate_forecasts(df, baseline, horizons_minutes=[10])
        self.assertEqual(forecast.iloc[-1]["impact_level"], "sedang")

    def test_all_low(self):
        df = make_df([180.0] * 6, turbidity_values=[8.0] * 6, temperature_values=[27.0] * 6)
        baseline = make_baseline()

        forecast, *_ = nc.generate_forecasts(df, baseline, horizons_minutes=[10])
        self.assertEqual(forecast.iloc[-1]["impact_level"], "rendah")
        self.assertIsNone(forecast.iloc[-1]["dominant_risk_parameter"])


class TestNoDataLeakage(unittest.TestCase):
    def test_forecast_at_time_t_does_not_use_future(self):
        tds = [180.0, 181.0, 182.0, 183.0, 184.0, 185.0, 999.0, 999.0]
        df = make_df(tds)
        baseline = make_baseline()

        full_forecast, *_ = nc.generate_forecasts(df, baseline, horizons_minutes=[10])

        cut_idx = 5
        truncated = df.iloc[: cut_idx + 1].reset_index(drop=True)
        trunc_forecast, *_ = nc.generate_forecasts(truncated, baseline, horizons_minutes=[10])

        target_time = df.loc[cut_idx, "timestamp"]

        full_row = full_forecast[
            (full_forecast["generated_at"] == target_time)
            & (full_forecast["horizon_minutes"] == 10)
        ].iloc[0]

        trunc_row = trunc_forecast[
            (trunc_forecast["generated_at"] == target_time)
            & (trunc_forecast["horizon_minutes"] == 10)
        ].iloc[0]

        self.assertAlmostEqual(full_row["predicted_tds"], trunc_row["predicted_tds"], places=6)
        self.assertAlmostEqual(full_row["predicted_turbidity"], trunc_row["predicted_turbidity"], places=6)
        self.assertAlmostEqual(full_row["predicted_temperature"], trunc_row["predicted_temperature"], places=6)


class TestDataLabelNotUsed(unittest.TestCase):
    def test_data_label_does_not_change_forecast(self):
        df_normal = make_df([180.0, 190.0, 200.0, 210.0, 220.0, 230.0])
        df_anomaly_label = df_normal.copy()
        df_anomaly_label["data_label"] = "SYNTHETIC_ANOMALY"

        baseline = make_baseline()

        f1, *_ = nc.generate_forecasts(df_normal, baseline, horizons_minutes=[10])
        f2, *_ = nc.generate_forecasts(df_anomaly_label, baseline, horizons_minutes=[10])

        pd.testing.assert_frame_equal(f1, f2)

        report = nc.build_forecast_report(f1, baseline)
        self.assertFalse(report["data_label_used"])


class TestMultipleStations(unittest.TestCase):
    def test_all_stations_present(self):
        frames = []
        for st in ["S1", "S2", "S3", "S4", "S5"]:
            frames.append(make_df([180.0] * 10, station_id=st))

        df = pd.concat(frames, ignore_index=True)
        baseline = make_baseline()

        forecast, *_ = nc.generate_forecasts(df, baseline, horizons_minutes=[10, 20])
        stations = set(forecast["station_id"].unique())

        self.assertEqual(stations, {"S1", "S2", "S3", "S4", "S5"})
        self.assertEqual(len(forecast), 10 * 5 * 2)


class TestShortHistory(unittest.TestCase):
    def test_short_history_still_works(self):
        df = make_df([180.0, 190.0])
        baseline = make_baseline()

        forecast, *_ = nc.generate_forecasts(df, baseline, horizons_minutes=[10])

        self.assertFalse(forecast.empty)
        self.assertEqual(forecast.iloc[-1]["confidence_note"], "LOW_HISTORY")


class TestOutputReport(unittest.TestCase):
    def test_report_structure(self):
        df = make_df([180.0] * 6)
        baseline = make_baseline()

        forecast, *_ = nc.generate_forecasts(df, baseline, horizons_minutes=[10, 20])
        report = nc.build_forecast_report(forecast, baseline)

        self.assertIn("forecasts", report)
        self.assertIn("latest_by_station", report)
        self.assertEqual(report["forecast_count"], len(forecast))
        self.assertFalse(report["data_label_used"])
        self.assertIn("S1", report["latest_by_station"])

    def test_sanitize_removes_nan(self):
        df = make_df([180.0] * 6)
        baseline = make_baseline()

        forecast, *_ = nc.generate_forecasts(df, baseline, horizons_minutes=[10])
        report = nc.build_forecast_report(forecast, baseline)
        sanitized = nc._sanitize(report)

        text = json.dumps(sanitized)
        self.assertNotIn("NaN", text)
        self.assertNotIn("Infinity", text)


if __name__ == "__main__":
    unittest.main()