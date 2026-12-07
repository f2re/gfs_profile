from __future__ import annotations

import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd
import xarray as xr

from gfs_core import GfsRun, ProfileResult, cache_key, grib_filter_url, extract_terrain_screened_profile, GfsProfileError
from vertical_coordinates import ModelSurface, HEIGHT_COLUMN, native_level_row, read_model_surface, screen_native_levels
from diagnostic_profile import _surface_row
from windgram_product import _cell_from_profile
from route_profile import _row_for_level
from route_profile_vertical_policy import _nearest_row
from route_profile_smoothing import build_route_display_grid


def field(name, value, units, type_of_level="surface"):
    return xr.Dataset({name: xr.DataArray(value, attrs={"GRIB_shortName": name, "GRIB_typeOfLevel": type_of_level,
                                                         "GRIB_stepType": "instant", "units": units})})


class VerticalCoordinateTests(unittest.TestCase):
    def test_moscow_counterexample_and_no_pressure_substitution(self):
        frame = pd.DataFrame({"pressure_hpa": [1000, 975, 950], "geopotential_height_m": [119., 318.6, 524.6]})
        surface = ModelSurface(165.499374, 994.087109)
        filtered, audit = screen_native_levels(frame, surface)
        self.assertEqual(filtered.pressure_hpa.tolist(), [975, 950])
        self.assertEqual(audit.excluded_below_ground, (1000.,))
        self.assertAlmostEqual(filtered[HEIGHT_COLUMN].iloc[0], 153.100626)
        self.assertIsNone(native_level_row(filtered, 1000))
        self.assertIsNone(_row_for_level(filtered, 1000))
        self.assertIsNone(_nearest_row(filtered, 1000))
        result = ProfileResult(GfsRun("20261207", "00"), 24, 55.75, 37.62, 55.75, 37.5,
                               Path("fixture"), filtered, terrain=audit)
        cell = _cell_from_profile(result, 1000)
        self.assertEqual(cell.level_status, "below_ground")
        self.assertIsNone(cell.height_m)
        self.assertEqual(_cell_from_profile(result, 975).level_status, "present")
        self.assertEqual(len(frame), 3)

    def test_two_conditions_and_invalid_coordinates(self):
        frame = pd.DataFrame({"pressure_hpa": [950, 900, 850, 800, 750],
                              "geopotential_height_m": [900, 700, 800, 1600, np.nan]})
        kept, audit = screen_native_levels(frame, ModelSurface(800, 920))
        self.assertEqual(kept.pressure_hpa.tolist(), [850, 800])
        self.assertEqual(audit.excluded_below_ground, (950., 900.))
        self.assertEqual(audit.invalid_coordinates, 1)
        self.assertEqual(kept[HEIGHT_COLUMN].tolist(), [0, 800])

    def test_surface_units_and_aliases(self):
        surface = read_model_surface([field("sp", 92000., "Pa"), field("orog", 800., "m")])
        self.assertEqual(surface, ModelSurface(800, 920))
        with self.assertRaises(ValueError):
            read_model_surface([field("sp", 920., "hPa"), field("orog", 800., "m")])
        with self.assertRaises(ValueError):
            read_model_surface([field("sp", 92000., "Pa"), field("z", 7845., "m2 s-2")])
        with self.assertRaises(ValueError):
            read_model_surface([field("sp", 92000., "Pa"), field("gh", 800., "gpm", "isobaricInhPa")])
        with self.assertRaises(ValueError):
            read_model_surface([field("sp", 92000., "Pa")])

    def test_missing_terrain_refuses_unmasked_product(self):
        frame = pd.DataFrame({"pressure_hpa": [975], "geopotential_height_m": [300.]})
        with patch("gfs_core.extract_profile_from_grib_file", return_value=frame), \
             patch("gfs_subset.open_grib_datasets", return_value=[field("sp", 99000., "Pa")]):
            with self.assertRaisesRegex(GfsProfileError, "HGT/PRES"):
                extract_terrain_screened_profile(Path("fixture"))

    def test_no_fabricated_calm_surface_wind(self):
        # Surface-row failure must not make the separately verified terrain disappear.
        ref = ModelSurface(100, 1000)
        with patch("diagnostic_profile.scalar_from_datasets", side_effect=[273.15, 270.15, 80., None, 1.]):
            self.assertIsNone(_surface_row([], ref))
        with patch("diagnostic_profile.scalar_from_datasets", side_effect=[273.15, 270.15, 80., 0., 0.]):
            row = _surface_row([], ref)
            self.assertEqual((row["u_wind_ms"], row["v_wind_ms"]), (0., 0.))

    def test_new_subset_and_cache_namespace(self):
        url = grib_filter_url("20261207", "00", 24, 55.75, 37.5, (1000, 975))
        self.assertIn("var_PRES=on", url)
        self.assertIn("lev_surface=on", url)
        self.assertIn("terrain_v1", cache_key("20261207", "00", 24, 55.75, 37.5))

    def test_display_smoothing_preserves_removed_levels(self):
        shape = (3, 3)
        z = np.array([[np.nan, np.nan, np.nan], [200., np.nan, 200.], [800., 800., 800.]])
        valid = np.isfinite(z)
        field_values = np.where(valid, 10., np.nan)
        points = tuple(SimpleNamespace(distance_km=i * 50., lat=55+i*.25, lon=37.) for i in range(3))
        data = SimpleNamespace(mode="simple", total_distance_km=100., waypoints=points,
                               levels_hpa=(1000, 975, 925), height_m=z,
                               temperature_c=field_values, humidity_pct=field_values+70,
                               wind_speed_ms=field_values, u_wind_ms=field_values, v_wind_ms=field_values,
                               icing_score=np.where(valid, 3, 0), turbulence_score=np.where(valid, 3, 0),
                               cloud_mask=valid)
        for mode in ("simple", "pro"):
            grid = build_route_display_grid(data, mode)
            self.assertTrue(np.isnan(grid.temperature_c[0]).all())
            self.assertTrue(np.isnan(grid.icing_intensity[0]).all())
            mid = np.argmin(abs(grid.x_km - 50.))
            row = np.argmin(abs(grid.pressure_hpa - 975.))
            self.assertTrue(np.isnan(grid.wind_speed_ms[row, mid]))
            self.assertTrue(np.isfinite(grid.temperature_c[-1]).all())

if __name__ == "__main__":
    unittest.main()
