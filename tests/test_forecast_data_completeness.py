from __future__ import annotations

import csv
import io
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd

from diagnostic_profile import add_profile_diagnostics
from weather_diagnostics import weather_code
from route_data_quality import diagnostic_known_masks, route_point_quality, route_risk_text, surface_data_quality
from vertical_coordinates import ModelSurface
import test_diagnostic_profile as fixtures


class ForecastDataCompletenessTests(unittest.TestCase):
    def test_partial_positive_convection_remains_visible_when_other_surface_fields_are_missing(self):
        from cloudgram_mobile import mobile_cell
        from weather_diagnostics import thunder_score
        surface = SimpleNamespace(visibility_km=None, ceiling_m=None, precip_mm=None,
            precip_rate_mmh=None, precip_interval_hours=None, cape_jkg=1500.0, cin_jkg=-20.0,
            conv_precip_mm=.6, conv_precip_interval_hours=1.0, conv_precip_rate_mmh=0.0,
            convective_cloud_pct=None, phenomena="—", hazard_score=2,
            cb_score=thunder_score(1500, -20, .6, None, 0.0))
        self.assertEqual(surface.cb_score, 2)
        self.assertTrue(surface_data_quality(surface)["available"])
        self.assertFalse(surface_data_quality(surface)["complete"])
        self.assertEqual(mobile_cell("hazard", surface)[1], "2*")
        self.assertEqual(mobile_cell("cb", surface)[1], "2*")

    def test_missing_convective_field_cannot_be_complete_when_it_changes_score(self):
        from weather_diagnostics import thunder_score
        surface = SimpleNamespace(visibility_km=10.0, ceiling_m=2000.0, precip_mm=1.0,
            precip_interval_hours=1.0, precip_source="accumulation", cape_jkg=1500.0,
            cin_jkg=-20.0, conv_precip_mm=.6, conv_precip_interval_hours=1.0,
            conv_precip_rate_mmh=0.0, convective_cloud_pct=None, phenomena="RA")
        self.assertEqual(thunder_score(1500, -20, .6, None, 0.0), 2)
        self.assertFalse(surface_data_quality(surface)["complete"])
        self.assertIn("конвекция", surface_data_quality(surface)["missing"])
        surface.convective_cloud_pct = 30.0
        self.assertEqual(thunder_score(1500, -20, .6, 30, 0.0), 3)
        self.assertTrue(surface_data_quality(surface)["complete"])
        for field in ("conv_precip_rate_mmh", "conv_precip_interval_hours", "cin_jkg"):
            partial = SimpleNamespace(**dict(vars(surface), **{field: None}))
            self.assertFalse(surface_data_quality(partial)["complete"], field)
        surface.cape_layer = "surface fallback"
        self.assertFalse(surface_data_quality(surface)["complete"])

    @staticmethod
    def _native_route():
        import test_route_profile_render_png as route_fixture
        data = route_fixture.RouteProfileRenderPngTests()._data("pro")
        points = tuple(SimpleNamespace(**vars(point), terrain=SimpleNamespace(surface=ModelSurface(0, 1050)))
                       for point in data.waypoints)
        return replace(data, waypoints=points)

    def test_missing_native_coordinate_is_not_complete_coverage(self):
        data = self._native_route()
        self.assertTrue(route_point_quality(data, 0)["complete"])
        height = data.height_m.copy()
        height[4, 0] = np.nan
        data = replace(data, height_m=height)
        self.assertIn("вертикальное покрытие", route_point_quality(data, 0)["missing"])
        self.assertEqual(route_risk_text(data, 0), "0*")

    def test_all_missing_risk_is_unknown_in_csv_and_overview(self):
        from route_profile import route_csv_text
        from route_profile_mobile import render_route_overview
        data = self._native_route()
        surface = SimpleNamespace(precip_mm=None, precip_rate_mmh=None, precip_interval_hours=None,
            visibility_km=None, ceiling_m=None, cape_jkg=None, cin_jkg=None, conv_precip_mm=None,
            conv_precip_rate_mmh=None, phenomena="—", cb_score=0)
        points = tuple(SimpleNamespace(**dict(vars(point), surface=surface, risk_score=0)) for point in data.waypoints)
        fields = {name: np.full_like(getattr(data, name), np.nan, dtype=float) for name in
                  ("temperature_c", "humidity_pct", "u_wind_ms", "v_wind_ms", "wind_speed_ms", "icing_score", "turbulence_score")}
        data = replace(data, waypoints=points, point_risk=np.zeros_like(data.point_risk), **fields)
        self.assertEqual(route_risk_text(data, 0), "н/д")
        rows = list(csv.DictReader(io.StringIO(route_csv_text(data))))
        self.assertTrue(all(row["route_risk_score"] == "" and row["route_risk_label"] == "нет данных" for row in rows))
        self.assertTrue(all(row["route_risk_available"] == "False" for row in rows))
        with patch("matplotlib.figure.Figure.savefig", autospec=True) as save:
            path = render_route_overview(data, 9)
            texts = [text.get_text() for text in save.call_args.args[0].texts]
        path.unlink(missing_ok=True)
        self.assertEqual(texts.count("Балл н/д"), 5)
        self.assertNotIn("Балл 0", texts)
        self.assertTrue(any("прибытие" in text for text in texts))

    def test_rh_fallback_is_disclosed_without_erasing_positive_signal(self):
        from route_profile import route_csv_text
        data = self._native_route()
        profile = pd.DataFrame({"pressure_hpa": data.levels_hpa, "temperature_c": -5.0,
            "liquid_microphysics_complete": False, "icing_proxy_source": "T/RH fallback; max score 1"})
        points = tuple(SimpleNamespace(**dict(vars(point), profile=profile)) for point in data.waypoints)
        data = replace(data, waypoints=points, icing_score=np.ones_like(data.icing_score))
        quality = route_point_quality(data, 0)
        self.assertFalse(quality["complete"])
        self.assertTrue(any("жидкая вода" in item for item in quality["missing"]))
        rows = list(csv.DictReader(io.StringIO(route_csv_text(data))))
        self.assertTrue(any(row["icing_score"] == "1" and "T/RH fallback" in row["icing_method"] for row in rows))

    def test_interval_weather_preserves_phase_and_missing_phase(self):
        for raw, expected in (("R/S", "RASN"), ("IP", "IP"), ("—", "UP"), ("FZ", "FZRA")):
            with self.subTest(raw=raw):
                self.assertEqual(weather_code(1.0, raw, 0, 10.0), expected)
        self.assertEqual(weather_code(1.0, "S", 3, 10.0), "TSSN")
        self.assertEqual(weather_code(1.0, "—", 3, 10.0), "TS")

    def test_partial_zero_species_do_not_erase_rh_fallback(self):
        for column in ("rain_mixing_ratio_kgkg", "cloud_ice_mixing_ratio_kgkg"):
            with self.subTest(column=column):
                frame = fixtures.DiagnosticProfileTests._base_frame()
                frame[column] = 0.0
                result = add_profile_diagnostics(frame)
                self.assertTrue(result.cloud_proxy.all())
                self.assertTrue((result.icing_proxy_score == 1).all())
                self.assertFalse(result.microphysics_complete.any())

    def test_partial_positive_liquid_keeps_its_signal(self):
        frame = fixtures.DiagnosticProfileTests._base_frame()
        frame["cloud_liquid_mixing_ratio_kgkg"] = 0.00030
        result = add_profile_diagnostics(frame)
        self.assertTrue((result.icing_proxy_score >= 2).all())
        self.assertEqual(result.icing_proxy_score.max(), 3)
        self.assertTrue(result.cloud_proxy.all())
        self.assertFalse(result.liquid_microphysics_complete.any())

    def test_complete_zero_species_are_known_zero(self):
        from diagnostic_profile import MICROPHYSICS_COLUMNS
        frame = fixtures.DiagnosticProfileTests._base_frame()
        for column in MICROPHYSICS_COLUMNS.values():
            frame[column] = 0.0
        result = add_profile_diagnostics(frame)
        self.assertFalse(result.cloud_proxy.any())
        self.assertTrue((result.icing_proxy_score == 0).all())
        self.assertTrue(result.cloud_proxy_known.all())

    def test_warm_liquid_cloud_is_not_lost_with_supercooled_screen(self):
        frame = fixtures.DiagnosticProfileTests._base_frame()
        frame["temperature_c"] = 5.0
        frame["temperature_k"] = 278.15
        frame["cloud_liquid_mixing_ratio_kgkg"] = 0.00030
        result = add_profile_diagnostics(frame)
        self.assertTrue(result.cloud_proxy.all())
        self.assertTrue((result.icing_proxy_score == 0).all())

    def test_missing_shear_and_thermodynamics_remain_unknown(self):
        frame = fixtures.DiagnosticProfileTests._base_frame()
        frame[["u_wind_ms", "v_wind_ms", "temperature_c", "temperature_k", "relative_humidity_pct"]] = np.nan
        result = add_profile_diagnostics(frame)
        self.assertTrue(result.turbulence_proxy_score.isna().all())
        self.assertTrue(result.icing_proxy_score.isna().all())
        self.assertFalse(result.cloud_proxy_known.any())

    def test_route_missing_wind_is_marked_in_png_contract_and_csv(self):
        import test_route_profile_render_png as route_fixture
        from route_profile import route_csv_text
        data = route_fixture.RouteProfileRenderPngTests()._data("pro")
        points = tuple(SimpleNamespace(**vars(point), terrain=SimpleNamespace(surface=ModelSurface(0, 1050)))
                       for point in data.waypoints)
        data = replace(data, waypoints=points, u_wind_ms=np.full_like(data.u_wind_ms, np.nan),
                       v_wind_ms=np.full_like(data.v_wind_ms, np.nan))
        quality = route_point_quality(data, 0)
        self.assertFalse(quality["complete"])
        self.assertIn("болтанка", quality["missing"])
        self.assertTrue(route_risk_text(data, 0).endswith("*"))
        self.assertFalse(diagnostic_known_masks(data, 0)["turbulence"].any())
        rows = list(csv.DictReader(io.StringIO(route_csv_text(data))))
        self.assertTrue(all(row["turbulence_score"] == "" for row in rows))
        self.assertTrue(all(row["route_risk_complete"] == "False" for row in rows))
        self.assertTrue(all(row["arrival_utc"] for row in rows))


if __name__ == "__main__":
    unittest.main()
