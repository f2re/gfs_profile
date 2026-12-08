from __future__ import annotations

import html
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np

from forecast_presentation import (
    FORECAST_READING_HELP, forecast_run_label, forecast_valid_label,
    forecast_valid_range_label, lead_range_label, phenomenon_label,
    route_eta, surface_phenomenon_label,
)
from gfs_core import GfsRun


class ForecastPresentationTests(unittest.TestCase):
    def test_phase_labels_and_missing_are_not_english_or_false_clear_weather(self):
        expected = {
            "RA": "дождь", "SN": "снег", "RASN": "дождь со снегом",
            "R/S": "дождь со снегом", "FZRA": "переохлаждённый дождь",
            "IP": "ледяная крупа", "UP": "осадки неуточнённого вида",
            "TSRA": "гроза с дождём", "TSSN": "гроза со снегом",
            "FG": "видимость <1 км", None: "нет данных", "—": "нет сигнала",
            "UNSUPPORTED": "не распознано",
        }
        for code, label in expected.items():
            with self.subTest(code=code):
                self.assertEqual(phenomenon_label(code), label)
                self.assertNotRegex(phenomenon_label(code, compact=True), r"[A-Za-z]")
        self.assertNotIn("туман", phenomenon_label("FG"))
        self.assertEqual(phenomenon_label("R/IP"), "дождь, ледяная крупа")

    def test_no_inputs_remains_distinct_from_known_zero(self):
        cell = SimpleNamespace(phenomena="—", precip_mm=None, precip_rate_mmh=float("nan"), visibility_km=None)
        self.assertEqual(surface_phenomenon_label(cell), "нет данных")
        cell.precip_mm = 0.0
        self.assertEqual(surface_phenomenon_label(cell), "нет сигнала")
        cell.phenomena = "SN"
        self.assertEqual(surface_phenomenon_label(cell, compact=True), "снег")

    def test_run_and_forecast_distinguish_year_rollover_and_timezone(self):
        run = GfsRun("20261231", "18")
        valid = run.run_datetime_utc + timedelta(hours=24)
        self.assertEqual(forecast_run_label(run), "Расчёт GFS: 31.12.2026 18:00 UTC")
        self.assertEqual(forecast_valid_label(valid), "Прогноз на 01.01.2027 18:00 UTC")
        local = datetime(2027, 1, 1, 21, tzinfo=timezone(timedelta(hours=3)))
        self.assertEqual(forecast_valid_label(local), forecast_valid_label(valid))
        self.assertEqual(forecast_valid_range_label(valid, valid), forecast_valid_label(valid))
        self.assertEqual(lead_range_label(24, 36, step=3), "+24…+36 ч от расчёта GFS · шаг 3 ч")

    def test_route_eta_preserves_fraction_and_does_not_use_rounded_lead(self):
        data = SimpleNamespace(run=GfsRun("20261231", "18"), departure_lead=24,
                               duration_hours=0.6, arrival_lead=25)
        self.assertEqual(route_eta(data), datetime(2027, 1, 1, 18, 36, tzinfo=timezone.utc))
        waypoint = SimpleNamespace(elapsed_hours=0.25, lead_hour=24)
        self.assertEqual(route_eta(data, waypoint), datetime(2027, 1, 1, 18, 15, tzinfo=timezone.utc))

    def test_route_summary_keeps_planned_arrival_separate_from_model_time(self):
        from route_profile import route_summary
        run = GfsRun("20261231", "18")
        point = SimpleNamespace(risk_score=0, risk_reasons=(), distance_km=180,
                                valid_time_utc=run.run_datetime_utc + timedelta(hours=25))
        data = SimpleNamespace(run=run, departure_lead=24, duration_hours=0.6, arrival_lead=25,
                               point_risk=np.array([0]), max_risk=0, waypoints=[point], mode="simple",
                               origin=SimpleNamespace(label="А"), destination=SimpleNamespace(label="Б"),
                               total_distance_km=180, speed_kmh=300)
        summary = route_summary(data)
        self.assertIn("Расчётное прибытие: 01.01.2027 18:36 UTC", summary)
        self.assertIn("Прогноз на 01.01.2027 19:00 UTC", summary)
        self.assertIn("ВНГО: нет данных", summary)
        self.assertNotIn("спокойно", summary)

    def test_cloud_summary_reports_missing_diagnostics_without_zero_risk_claim(self):
        from messenger.cloudgram_service import format_cloudgram_summary
        run = GfsRun("20261231", "18")
        cell = SimpleNamespace(lead_hour=24, valid_time_utc=run.run_datetime_utc + timedelta(hours=24),
                               hazard_score=0, phenomena="—")
        data = SimpleNamespace(run=run, leads=[24], cells=[cell], requested_lat=55.75,
                               requested_lon=37.62, grid_lat=55.75, grid_lon=37.5, missing_fields=())
        text = format_cloudgram_summary(data, SimpleNamespace(label="Москва"), "pro")
        self.assertIn("диагностический балл: нет данных", text)
        self.assertIn("Оценка неполная на 1 из 1 сроков", text)
        self.assertIn("Прогноз на 01.01.2027 18:00 UTC", text)
        self.assertIn("Узел GFS: 55.750, 37.500", text)
        self.assertNotIn("0/4", text)
        self.assertNotRegex(text, r"\b(?:Run|valid|grid)\b")

    def test_one_reading_guide_reaches_common_and_legacy_telegram_help(self):
        from messenger.router import HELP_TEXT
        from telegram_concise_ux import help_text
        self.assertIn(FORECAST_READING_HELP, HELP_TEXT)
        self.assertIn(FORECAST_READING_HELP, html.unescape(help_text()))


if __name__ == "__main__":
    unittest.main()
