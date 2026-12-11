from __future__ import annotations

import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import numpy as np

from composite_map import (
    _area_subset_url,
    _xy_km,
    area_box_from_radius,
    weather_code_icon,
    write_composite_map_png,
)
from composite_map_render import (_hazard_grid, _phenomenon_indices, _ring_distances,
                                  _draw_city_labels, _draw_phenomena_cells)
from composite_map_io import validate_composite_map_frames, MAP_MAX_GRID_POINTS
from geocode import GeoPoint
from gfs_core import GfsRun, GfsProfileError
from weather_diagnostics import DASH


class CompositeMapTests(unittest.TestCase):
    def test_legend_matches_map_symbols_and_model_fields(self):
        from composite_map_render import _draw_legend, POINT_COLOR
        from matplotlib.figure import Figure
        fig = Figure(figsize=(8, 9.6))
        _draw_legend(fig, {"cloud": np.array([[70]]), "precip": None})
        labels = {t.get_text(): t.get_color() for t in fig.texts}
        self.assertEqual(labels["+"], POINT_COLOR)
        for text in ("◆", "◇", "ледяная крупа", "вид осадков не уточнён", "нет данных",
                     "выбранная точка", "Облачность, %", "80+"):
            self.assertIn(text, labels)
        self.assertNotIn("15+", labels)

    def test_area_box_from_radius(self) -> None:
        south, north, west, east = area_box_from_radius(45.0, 39.0, 100.0)
        self.assertLess(south, 45.0)
        self.assertGreater(north, 45.0)
        self.assertLess(west, 39.0)
        self.assertGreater(east, 39.0)

    def test_area_box_keeps_negative_longitudes_around_greenwich(self) -> None:
        box = area_box_from_radius(51.5, -0.1, 100.0)
        self.assertLess(box[2], 0.0)
        self.assertGreater(box[3], 0.0)
        url = _area_subset_url("20260702", "00", 24, box)
        self.assertIn("leftlon=-", url)
        self.assertIn("rightlon=", url)

    def test_xy_uses_shortest_longitude_delta_across_antimeridian(self) -> None:
        lat = np.array([[0.0, 0.0]])
        lon = np.array([[179.5, -179.5]])
        x, _, _ = _xy_km(lat, lon, 0.0, 179.8)
        self.assertLess(abs(float(x[0, 1])), 100.0)

    def test_composite_map_has_no_runtime_overpass_or_legacy_grib_reader(self) -> None:
        source = "\n".join(Path(name).read_text(encoding="utf-8") for name in ("composite_map.py", "composite_map_io.py", "composite_map_render.py"))
        forbidden = (
            "OVERPASS_ENDPOINTS",
            "_overpass_query",
            "overpass-api.de",
            "overpass.kumi.systems",
            "openstreetmap.ru",
            "requests.post",
            "cfgrib.open_datasets",
            "def _field(",
            "def _storm_grid(",
            "def _bool_field(",
        )
        for token in forbidden:
            self.assertNotIn(token, source)

    def test_weather_codes_are_rendered_as_unambiguous_icons(self) -> None:
        expected = {
            "RA": "☔",
            "SN": "❄",
            "FZRA": "❄☔",
            "IP": "◆",
            "RASN": "☔❄",
            "UP": "◇",
            "FG": "≋",
            "TS": "⚡",
            "TSRA": "⚡",
            "TSSN": "⚡",
        }
        for code, icon in expected.items():
            self.assertEqual(weather_code_icon(code), icon)
            self.assertNotEqual(icon, code)

    def test_regional_subset_accepts_1000_km_but_bounds_grid_and_polar_extent(self):
        south, north, west, east = area_box_from_radius(55.75, 37.62, 1000)
        self.assertGreater(north-south, 18)
        self.assertGreater(east-west, 30)
        self.assertLess((np.ceil((north-south)*4)+2)*(np.ceil((east-west)*4)+2), MAP_MAX_GRID_POINTS)
        for lat, lon, radius in ((75, 20, 1000), (80, 20, 1000), (0, 0, 1001),
                                 (0, 0, float("nan")), (float("inf"), 0, 100), (0, 181, 100)):
            with self.subTest(lat=lat, lon=lon, radius=radius), self.assertRaises(GfsProfileError):
                area_box_from_radius(lat, lon, radius)

    def test_regional_subset_crossing_dateline_stays_small(self):
        box = area_box_from_radius(20, 179, 1000)
        self.assertGreater(box[3], 180)
        self.assertLess(box[3]-box[2], 20)
        from urllib.parse import urlparse, parse_qs
        query = parse_qs(urlparse(_area_subset_url("20261211", "00", 24, box)).query)
        self.assertLess(float(query["rightlon"][0])-float(query["leftlon"][0]), 20)

    def test_regional_symbols_preserve_rare_hazard_and_full_hazard_grid(self):
        x, y = np.meshgrid(np.linspace(-500, 500, 81), np.linspace(-500, 500, 81))
        mask = np.hypot(x, y) <= 500
        codes = np.full(x.shape, "RA", dtype=object)
        codes[41, 41] = "TSRA"
        codes[41, 42] = "FZRA"
        codes[42, 42] = "FG"
        data = dict(radius_km=500, x=x, y=y, mask=mask, phenomenon_code=codes,
                    precip_rate_mmh=np.ones(x.shape))
        labels = _phenomenon_indices(data, pixel_size=1280)
        self.assertIn((41, 41), labels)
        self.assertLessEqual(len(labels), 13*13)
        hazards = _hazard_grid(data)
        self.assertEqual(hazards.count(), 3)
        self.assertEqual(hazards[41, 41], 1)
        self.assertEqual(hazards[41, 42], 2)
        self.assertEqual(hazards[42, 42], 4)
        # A zoomed local map still labels every classified model cell.
        local = dict(data, radius_km=100)
        self.assertEqual(len(_phenomenon_indices(local, pixel_size=1280)), int(mask.sum()))

    def test_distance_rings_are_bounded_on_each_overview(self):
        for radius in (50, 100, 250, 500, 750, 1000):
            rings = _ring_distances(radius)
            self.assertLessEqual(len(rings), 6)
            self.assertEqual(rings[-1], radius)

    def test_symbols_leave_selected_point_and_city_labels_clear(self):
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(figsize=(8, 8), dpi=128)
        try:
            ax.set_xlim(-540, 540)
            ax.set_ylim(-540, 540)
            x, y = np.meshgrid(np.linspace(-500, 500, 81), np.linspace(-500, 500, 81))
            mask = np.hypot(x, y) <= 500
            data = dict(radius_km=500, x=x, y=y, mask=mask,
                        phenomenon_code=np.full(x.shape, "TSRA", dtype=object),
                        precip_rate_mmh=np.full(x.shape, 2.))
            reserved = _draw_city_labels(ax, [("Смоленск", -300, 20), ("Рязань", 180, -100)], 500)
            before = len(ax.texts)
            _draw_phenomena_cells(ax, data, pixel_size=1280, reserved_boxes=reserved)
            labels = list(ax.texts)[before:]
            self.assertGreater(len(labels), 10)
            self.assertEqual({t.get_text() for t in list(ax.texts)[:before]}, {"Смоленск", "Рязань"})
            renderer = fig.canvas.get_renderer()
            for artist in labels:
                self.assertFalse(any(artist.get_window_extent(renderer).overlaps(box) for box in reserved))
            self.assertEqual(_hazard_grid(data).count(), int(mask.sum()))
        finally:
            plt.close(fig)

    def test_local_map_keeps_only_hazard_cell_when_its_symbol_is_reserved(self):
        import matplotlib.pyplot as plt
        run = GfsRun("20261211", "00")
        for radius in (50, 100):
            for placement, index in (("selected_point", (4, 4)), ("city", (4, 6))):
                with self.subTest(radius=radius, placement=placement), tempfile.TemporaryDirectory() as tmp:
                    x, y = np.meshgrid(np.linspace(-radius, radius, 9), np.linspace(-radius, radius, 9))
                    mask = np.hypot(x, y) <= radius
                    codes = np.full(x.shape, DASH, dtype=object)
                    codes[index] = "TSRA"
                    rate = np.zeros(x.shape)
                    rate[index] = 2.
                    data = dict(run=run, lead_hour=24, valid_time=run.run_datetime_utc+timedelta(hours=24),
                                point=GeoPoint(55.75, 37.62, "Москва", "test"), radius_km=radius,
                                basemap="basic", x=x, y=y, mask=mask, phenomenon_code=codes,
                                precip_rate_mmh=rate, missing=set())
                    cities = [] if placement == "selected_point" else [("Тестовый город", x[index], y[index])]
                    figures = []
                    try:
                        with patch("composite_map_render.plt.close", side_effect=figures.append):
                            path = write_composite_map_png(data, Path(tmp)/"map.png", pixel_size=640,
                                basemap_overlay=dict(city_points=cities, stats={"status": "disabled"}))
                        self.assertTrue(path.is_file())
                        fig = figures[-1]
                        ax = fig.axes[0]
                        zones = [artist for artist in ax.collections if artist.get_gid() == "composite_map_hazard_zones"]
                        self.assertEqual(len(zones), 1)
                        self.assertEqual(zones[0].get_array().count(), 1)
                        self.assertEqual(zones[0].get_array()[index], 1)
                        self.assertGreater(zones[0].get_facecolors()[index[0]*9+index[1], 3], 0)
                        # The icon is intentionally suppressed by the reserved
                        # text area; its exact native cell is still painted.
                        self.assertFalse(any("⚡" in artist.get_text() for artist in ax.texts))
                        self.assertTrue(any("Цветная заливка" in artist.get_text() for artist in fig.texts))
                    finally:
                        for figure in figures:
                            if hasattr(figure, "axes"):
                                plt.close(figure)

    def test_point_animation_rejects_changed_run_grid_extent_and_valid_time(self):
        run = GfsRun("20261211", "00")
        x, y = np.meshgrid([0, 25], [0, 25])
        first = dict(run=run, lead_hour=0, valid_time=run.run_datetime_utc,
                     point=GeoPoint(55.75, 37.62, "Москва", "test"), radius_km=500,
                     box=(50, 60, 30, 45), x=x, y=y, lat=y+55., lon=x+37., mask=x>=0)
        second = dict(first, lead_hour=3, valid_time=run.run_datetime_utc+timedelta(hours=3))
        validate_composite_map_frames([first, second])
        for changed in (dict(second, run=GfsRun("20261211", "06")),
                        dict(second, valid_time=first["valid_time"]),
                        dict(second, lat=second["lat"]+.25), dict(second, radius_km=100),
                        dict(second, mask=np.zeros(x.shape, dtype=bool))):
            with self.subTest(changed=list(changed)), self.assertRaises(GfsProfileError):
                validate_composite_map_frames([first, changed])

    def test_renderer_smoke_with_synthetic_grid(self) -> None:
        run = GfsRun("20260702", "00")
        point = GeoPoint(45.0, 39.0, "Краснодар", "test")
        axis = np.linspace(-100.0, 100.0, 17)
        x, y = np.meshgrid(axis, axis)
        mask = np.sqrt(x * x + y * y) <= 100.0
        lat = 45.0 + y / 110.574
        lon = 39.0 + x / (111.320 * np.cos(np.radians(45.0)))
        precip = np.maximum(0.0, 8.0 - np.sqrt(x * x + y * y) / 20.0)
        precip_rate = np.maximum(0.0, 2.0 - np.sqrt(x * x + y * y) / 70.0)
        phenomena = np.full(x.shape, DASH, dtype=object)
        phenomena[(precip_rate >= 0.1) & mask] = "RA"
        phenomena[(x > 20) & (y > 20) & (precip_rate >= 0.2) & mask] = "TSRA"
        phenomena[(x < -60) & mask] = "FG"
        data = {
            "run": run,
            "lead_hour": 24,
            "valid_time": run.run_datetime_utc,
            "point": point,
            "radius_km": 100.0,
            "box": (44.0, 46.0, 38.0, 40.0),
            "basemap": "places",
            "x": x,
            "y": y,
            "dist": np.sqrt(x * x + y * y),
            "mask": mask,
            "lat": lat,
            "lon": lon,
            "precip": precip,
            "precip_interval_hours": 1.0,
            "precip_source": "APCP accumulation",
            "precip_rate_mmh": precip_rate,
            "phenomenon_rate_threshold_mmh": 0.1,
            "phenomenon_code": phenomena,
            "cloud": np.clip(80.0 - y / 3.0, 0.0, 100.0),
            "storm": np.where((x > 0) & (y > 0), 3.0, 0.0),
            "visibility": np.where(x < -40.0, 3.0, 12.0),
            "u500": np.full_like(x, 12.0),
            "v500": np.full_like(y, -4.0),
            "rain": np.ones_like(mask, dtype=bool),
            "snow": np.zeros_like(mask, dtype=bool),
            "cold": np.zeros_like(mask, dtype=bool),
            "ice": np.zeros_like(mask, dtype=bool),
            "missing": set(),
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "map.png"
            basemap_overlay = {
                "water_polygons": [[(-20.0, -15.0), (-5.0, -15.0), (-5.0, 0.0), (-20.0, -15.0)]],
                "river_lines": [[(-40.0, -20.0), (0.0, 0.0), (35.0, 20.0)]],
                "road_lines": [[(-30.0, 30.0), (35.0, 35.0)]],
                "admin_lines": [[(-45.0, -45.0), (45.0, -45.0)]],
                "coastline_lines": [[(-50.0, 10.0), (-20.0, 20.0), (10.0, 12.0)]],
                "city_points": [("Тестовый город", 12.0, 15.0)],
                "stats": {
                    "status": "ok",
                    "source": "Natural Earth",
                    "resolution": "10m",
                    "city_count": 1,
                    "water_count": 1,
                    "river_count": 1,
                    "road_count": 1,
                    "admin_count": 1,
                    "coastline_count": 1,
                    "warnings": [],
                },
            }
            out = write_composite_map_png(data, path, pixel_size=480, basemap_overlay=basemap_overlay)
            self.assertTrue(out.exists())
            self.assertGreater(out.stat().st_size, 10_000)
            self.assertIn("Подложка: Natural Earth 10m", data.get("overlay_footer", ""))
            self.assertEqual(data["overlay_summary"]["city_count"], 1)


if __name__ == "__main__":
    unittest.main()
