from __future__ import annotations

import unittest
from unittest.mock import patch

import numpy as np
import xarray as xr

from cloudgram_product import (
    _cape_cin_180,
    _cb_score,
    _ceiling_agl,
    _is_no_ceiling_value,
    _hazard_score,
    cloudgram_leads,
)
from gfs_core import GfsProfileError


def _scalar_dataset(variable: str, value: float, *, short_name: str, type_of_level: str):
    array = xr.DataArray(
        np.asarray([[value]], dtype=float),
        dims=("latitude", "longitude"),
        coords={"latitude": [55.0], "longitude": [37.0]},
        attrs={
            "GRIB_shortName": short_name,
            "GRIB_typeOfLevel": type_of_level,
            "GRIB_stepType": "instant",
        },
    )
    return xr.Dataset({variable: array})


def _layer_dataset(variable: str, values, *, short_name: str):
    array = xr.DataArray(
        np.asarray(values, dtype=float).reshape(3, 1, 1),
        dims=("pressureFromGroundLayer", "latitude", "longitude"),
        coords={
            "pressureFromGroundLayer": [9000.0, 18000.0, 25500.0],
            "latitude": [55.0],
            "longitude": [37.0],
        },
        attrs={
            "GRIB_shortName": short_name,
            "GRIB_typeOfLevel": "pressureFromGroundLayer",
            "GRIB_stepType": "instant",
        },
    )
    return xr.Dataset({variable: array})


class CloudgramProductTests(unittest.TestCase):
    def test_instant_cloud_precedes_average_and_fallback_keeps_actual_duration(self):
        from cloudgram_product import _cloud_field
        instant = _scalar_dataset("lcc", 25, short_name="lcc", type_of_level="lowCloudLayer")
        avg = _scalar_dataset("lcc", 70, short_name="lcc", type_of_level="lowCloudLayer")
        avg.lcc.attrs.update(GRIB_stepType="avg", GRIB_startStep=18, GRIB_endStep=24)
        def read(datasets):
            averages = []
            value = _cloud_field(datasets, ("lcc",), ("lowCloudLayer",), 3, "low", averages)
            return value, averages
        self.assertEqual(read([avg, instant]), (25, []))
        self.assertEqual(read([avg]), (70, [("low", 6)]))
        del avg.lcc.attrs["GRIB_startStep"], avg.lcc.attrs["GRIB_endStep"]
        self.assertEqual(read([avg]), (70, [("low", None)]))
        self.assertEqual(read([]), (None, []))

    def test_missing_accumulation_is_explicitly_estimated_from_rate(self) -> None:
        from cloudgram_product import _read_cloudgram_cell
        from gfs_core import GfsRun
        from cloudgram_mobile import mobile_cell, mobile_rows
        from route_data_quality import surface_data_quality
        from types import SimpleNamespace
        # Only real field semantics are provided: instantaneous 2 mm/h, no APCP.
        datasets = [_scalar_dataset("prate", 2 / 3600, short_name="prate", type_of_level="surface")]
        with patch("cloudgram_product.download_gfs_subset_to_disk", return_value=("subset.grib", 55, 37)), \
             patch("cloudgram_product.open_grib_datasets", return_value=datasets):
            cell, _, _, _ = _read_cloudgram_cell(GfsRun("20261207", "12"), 24, 55, 37, duration_hours=3)
        self.assertEqual(cell.precip_mm, 6)
        self.assertEqual(cell.precip_rate_mmh, 2)
        self.assertEqual(cell.precip_source, "instant_rate_estimate")
        self.assertEqual(mobile_cell("precip", cell)[1], "≈6.0")
        self.assertEqual(mobile_cell("interval", cell)[1], "≈3")
        self.assertIn("interval", dict(mobile_rows(SimpleNamespace(cells=[cell]))))
        self.assertFalse(surface_data_quality(cell)["complete"])

    def test_default_leads_are_three_hourly_to_72(self) -> None:
        self.assertEqual(cloudgram_leads(0, 12, 3), [0, 3, 6, 9, 12])

    def test_unknown_convective_interval_is_not_replaced_in_source_metadata(self) -> None:
        from cloudgram_product import _read_cloudgram_cell
        from gfs_core import GfsRun
        from route_data_quality import convection_data_quality
        with patch("cloudgram_product.download_gfs_subset_to_disk", return_value=("subset.grib", 55, 37)), \
             patch("cloudgram_product.open_grib_datasets", return_value=[]), \
             patch("cloudgram_product._selected_scalar", side_effect=lambda _, selector: {
                 "tp": (1.0, 3.0), "acpcp": (.6, None),
             }.get(selector.names[0], (None, None))):
            cell, _, _, _ = _read_cloudgram_cell(GfsRun("20261207", "12"), 24, 55, 37, duration_hours=3)
        self.assertEqual(cell.conv_precip_mm, .6)
        self.assertIsNone(cell.conv_precip_interval_hours)
        self.assertFalse(convection_data_quality(cell)["complete"])

    def test_missing_grib_visibility_does_not_create_low_visibility_signal(self) -> None:
        from cloudgram_product import _read_cloudgram_cell
        from gfs_core import GfsRun
        from route_data_quality import surface_data_quality
        datasets = [_scalar_dataset("vis", np.nan, short_name="vis", type_of_level="surface")]
        with patch("cloudgram_product.download_gfs_subset_to_disk", return_value=("subset.grib", 55, 37)), \
             patch("cloudgram_product.open_grib_datasets", return_value=datasets):
            cell, _, _, missing = _read_cloudgram_cell(GfsRun("20261207", "12"), 24, 55, 37)
        self.assertIsNone(cell.visibility_km)
        self.assertEqual(cell.phenomena, "—")
        self.assertIn("visibility", missing)
        self.assertFalse(surface_data_quality(cell)["available"])

    def test_cloudgram_is_limited_to_120_hours(self) -> None:
        with self.assertRaises(GfsProfileError):
            cloudgram_leads(0, 123, 3)

    def test_cb_score_is_capped_to_three(self) -> None:
        self.assertEqual(_cb_score(1500.0, -20.0, 2.0, 80.0, 10.0), 3)

    def test_cb_score_without_signals_is_zero(self) -> None:
        self.assertEqual(_cb_score(None, None, None, None, None), 0)

    def test_cb_score_normalizes_convective_accumulation_interval(self) -> None:
        one_hour = _cb_score(700.0, -80.0, 0.3, 40.0, 0.0, 1.0)
        three_hour = _cb_score(700.0, -80.0, 0.9, 40.0, 0.0, 3.0)
        self.assertEqual(one_hour, three_hour)
        self.assertEqual(one_hour, 2)

    def test_ceiling_field_is_already_agl(self) -> None:
        datasets = [
            _scalar_dataset("gh_ceiling", 850.0, short_name="gh", type_of_level="cloudCeiling"),
            _scalar_dataset("gh_surface", 250.0, short_name="gh", type_of_level="surface"),
        ]
        agl, source, surface = _ceiling_agl(datasets)
        self.assertEqual(agl, 850.0)
        self.assertEqual(source, 850.0)
        self.assertEqual(surface, 250.0)

    def test_ceiling_does_not_require_surface_elevation(self) -> None:
        datasets = [_scalar_dataset("gh_ceiling", 850.0, short_name="gh", type_of_level="cloudCeiling")]
        agl, source, surface = _ceiling_agl(datasets)
        self.assertEqual(agl, 850.0)
        self.assertEqual(source, 850.0)
        self.assertIsNone(surface)

    def test_no_ceiling_sentinel_is_valid_absence(self) -> None:
        datasets = [_scalar_dataset("gh_ceiling", 20000.0, short_name="gh", type_of_level="cloudCeiling")]
        agl, source, _surface = _ceiling_agl(datasets)
        self.assertIsNone(agl)
        self.assertEqual(source, 20000.0)
        self.assertTrue(_is_no_ceiling_value(source))

    def test_zero_ceiling_is_not_replaced_or_dropped(self) -> None:
        datasets = [_scalar_dataset("gh_ceiling", 0.0, short_name="gh", type_of_level="cloudCeiling")]
        agl, source, _surface = _ceiling_agl(datasets)
        self.assertEqual(agl, 0.0)
        self.assertEqual(source, 0.0)
        self.assertFalse(_is_no_ceiling_value(source))

    def test_invalid_ceiling_is_unknown_not_no_ceiling(self) -> None:
        for raw in (20002.0, 1e20, -1.0):
            with self.subTest(raw=raw):
                datasets = [_scalar_dataset("gh_ceiling", raw, short_name="gh", type_of_level="cloudCeiling")]
                agl, source, _surface = _ceiling_agl(datasets)
                self.assertIsNone(agl)
                self.assertFalse(_is_no_ceiling_value(source))

    def test_cape_cin_use_180_0_hpa_layer(self) -> None:
        datasets = [
            _scalar_dataset("cape_surface", 300.0, short_name="cape", type_of_level="surface"),
            _scalar_dataset("cin_surface", -20.0, short_name="cin", type_of_level="surface"),
            _layer_dataset("cape_layer", [400.0, 1200.0, 1500.0], short_name="cape"),
            _layer_dataset("cin_layer", [-200.0, -60.0, -30.0], short_name="cin"),
        ]
        cape, cin, layer = _cape_cin_180(datasets)
        self.assertEqual(cape, 1200.0)
        self.assertEqual(cin, -60.0)
        self.assertEqual(layer, "180–0 hPa AGL")

    def test_convective_potential_is_not_labelled_as_high_thunder_risk(self) -> None:
        score, text = _hazard_score(2, 0.5, 1500.0, 10.0, "RA", 1.0)
        self.assertEqual(score, 2)
        self.assertIn("конвективный потенциал", text)
        self.assertNotIn("гроза", text)

    def test_precipitation_hazard_is_interval_independent(self) -> None:
        one_hour, _ = _hazard_score(0, 3.5, 1500.0, 10.0, "RA", 1.0)
        three_hour, _ = _hazard_score(0, 10.5, 1500.0, 10.0, "RA", 3.0)
        self.assertEqual(one_hour, 2)
        self.assertEqual(three_hour, 2)

    def test_tsra_has_highest_local_cloudgram_score(self) -> None:
        score, text = _hazard_score(3, 2.0, 1500.0, 10.0, "TSRA", 1.0)
        self.assertEqual(score, 4)
        self.assertIn("модельная гроза", text)


if __name__ == "__main__":
    unittest.main()
