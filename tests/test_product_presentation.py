"""Presentation-only regressions: scales, labels and contrast; no forecast skill claim."""
from __future__ import annotations

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np
import pandas as pd

from cloudgram_plot import CloudgramRow, _pro_cell, _simple_visibility, _visibility_colors
from meteogram_plot_thermo import temperature_axis_limits
from profile_plot_ru import visible_profile, _diagnostic_text
from route_profile_card_policy import CardAssessment, HazardCoverage, _summary_text


class ProductPresentationTests(unittest.TestCase):
    def test_profile_uses_only_visible_levels_and_identifies_full_max(self):
        frame = pd.DataFrame({"pressure_hpa": [1000, 300, 100, 1, np.nan],
                              "wind_speed_ms": [3.4, 24.6, 11.0, 63.4, np.nan]})
        data = visible_profile(frame)
        self.assertEqual(data["pressure_hpa"].tolist(), [1000, 300, 100])
        result = SimpleNamespace(dataframe=frame, valid_time_utc=datetime(2026, 12, 8, tzinfo=timezone.utc))
        text = _diagnostic_text(result, data)
        self.assertIn("на рисунке 24.6 м/с / 300 гПа", text)
        self.assertIn("Вне рисунка: макс. ветер 63.4 м/с / 1 гПа", text)
        self.assertEqual(len(frame), 5)

    def test_profile_handles_missing_wind(self):
        frame = pd.DataFrame({"pressure_hpa": [1000, 500], "wind_speed_ms": [np.nan, np.nan]})
        result = SimpleNamespace(dataframe=frame, valid_time_utc=datetime(2026, 12, 8, tzinfo=timezone.utc))
        self.assertIn("нет данных", _diagnostic_text(result, visible_profile(frame)))

    def test_temperature_scales_adapt_without_clipping(self):
        for values in ([-4.2, -0.7, -7.8], [28, 33, 42], [-45, -20, 4], [2, 2], [-80, 70], [np.nan, 1]):
            with self.subTest(values=values):
                finite = np.asarray(values)[np.isfinite(values)]
                lo, hi, step = temperature_axis_limits(values)
                self.assertLess(lo, finite.min())
                self.assertGreater(hi, finite.max())
                self.assertGreaterEqual(hi-lo, 10)
                self.assertGreater(step, 0)
        lo, hi, _ = temperature_axis_limits([-4.2, -0.7, -7.8])
        self.assertLess(hi-lo, 25)
        self.assertEqual(temperature_axis_limits([np.nan]), (-20, 40, 10))

    def test_visibility_contrast_and_modes_share_colors(self):
        from matplotlib.colors import to_rgb

        def lum(color):
            linear = [v / 12.92 if v <= .04045 else ((v+.055)/1.055)**2.4 for v in to_rgb(color)]
            return sum(a*b for a,b in zip(linear, (.2126,.7152,.0722)))

        for vis in (0.1, 0.4, 1, 2, 3, 5, 10, 20):
            cell = SimpleNamespace(visibility_km=vis)
            pro = _pro_cell(CloudgramRow("vis", "VIS", "км"), cell)
            simple = _simple_visibility(cell)
            self.assertEqual(pro, simple)
            bg, fg = _visibility_colors(vis)
            a, b = sorted([lum(bg), lum(fg)])
            self.assertGreaterEqual((b+.05)/(a+.05), 4.5)
        self.assertEqual(_visibility_colors(.4)[1], "#FFFFFF")

    def test_ceiling_stays_in_metres(self):
        cell = SimpleNamespace(ceiling_m=2400, ceiling_msl_gpm=2400)
        self.assertEqual(_pro_cell(CloudgramRow("ceiling", "ВНГО AGL", "м"), cell)[1], "2400")

    def test_route_labels_count_points_not_probability(self):
        assessment = CardAssessment(1, 1, 0, (HazardCoverage("turbulence", "болтанка", "#fff", 1),))
        self.assertEqual(_summary_text(assessment, 5), "болтанка 5/5 тчк.")
        self.assertNotIn("%", _summary_text(assessment, 5))


if __name__ == "__main__":
    unittest.main()
