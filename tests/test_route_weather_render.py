from __future__ import annotations

import base64
import copy
import json
import re
import tempfile
import threading
import unittest
import zipfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from geocode import GeoPoint
from gfs_core import GfsProfileError, GfsRun
from icing_io import IcingCancelled
from route_weather_config import DEFAULT_ROUTE_MAP_PARAMS, RouteWeatherData, RouteWeatherFrame
from route_weather_render import (
    LAYERS, _contour_mask, _previous_wind, _validate, layer_arrays, layer_spec,
    render_route_weather_frame, render_route_weather_overview,
)
from route_weather_animation import encode_route_frames, write_route_weather_outputs
from route_weather_html import write_route_weather_html


def fixture(layer="all", count=2):
    run = GfsRun("20261210", "06")
    lon, lat = np.meshgrid(np.arange(36.5, 39, .5), np.arange(56.5, 53.5, -.5))
    corridor = np.abs(lon-37.5) <= .5
    frames = []
    for index in range(count):
        values = np.zeros_like(lat)
        values[2:4, 1+index:3+index] = 1
        fields = {"cloud_pct": values*80, "precip_rate_mmh": values*.01,
                  "icing_index": values*40, "thunder_signal": values,
                  "wind_speed_ms": values*8, "gust_ms": values*20,
                  "u10_ms": values*8, "v10_ms": values*0,
                  "icing_agl_m": np.full_like(lat, 1450), "ground_mask": np.zeros_like(lat, dtype=bool)}
        lead = 24+index*3
        metadata = {"synthetic": True, "icing_level_hpa": 850,
                    "thunder_partial": np.zeros_like(lat, dtype=bool),
                    "icing_conflict": np.zeros_like(lat, dtype=bool),
                    "source_fields": {"conv_amount": {"interval_hours": 6., "start_step": lead-6., "end_step": float(lead)}}}
        frames.append(RouteWeatherFrame(run, lead, run.run_datetime_utc+timedelta(hours=lead),
                                        lat, lon, fields, corridor, metadata))
    request = {**DEFAULT_ROUTE_MAP_PARAMS, "layer": layer, "to": 24+(count-1)*3, "wind_field": "gust"}
    return RouteWeatherData(run, request, GeoPoint(55.75, 37.6, "Москва"), GeoPoint(54.2, 37.6, "Тула"),
                            172., np.linspace(55.75, 54.2, 8), np.full(8, 37.6),
                            (36.5, 38.5, 54., 56.5), frames)


def tiny_render(data, frame, layer, path, **kwargs):
    image = Image.new("RGB", (48, 64), (20+frame.lead_hour, LAYERS.index(layer)*35, 100))
    image.save(path)
    image.close()
    return path


def tiny_overview(data, path, **kwargs):
    image = Image.new("RGB", (48, 64), "white")
    image.save(path)
    image.close()
    return path


class RouteWeatherRenderTest(unittest.TestCase):
    def test_html_does_not_offer_a_signal_layer_missing_from_export(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory)/"tiny.png"
            Image.new("RGB", (12, 16), "white").save(image)
            for layers, expected in ((["clouds"], None), (["hazards"], 0), (["clouds", "wind"], 1)):
                data = fixture("clouds", count=2)
                page = write_route_weather_html(data, {layer: [image, image] for layer in layers}, Path(directory)/"map.html").read_text()
                record = json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', page, re.S).group(1))
                row = next(row for row in record["signalTiming"] if row["id"] == "wind")
                self.assertEqual(row["first_index"], 0)
                self.assertEqual(row["view_layer_index"], expected)

    def test_combined_ground_is_identified_without_marking_weather_unknown(self):
        from route_weather_render import composite_quality
        from route_weather_html import _frame_legend
        from matplotlib.figure import Figure
        data = fixture("hazards", count=1)
        frame = data.frames[0]
        frame.fields["ground_mask"][:] = True
        frame.fields["icing_index"][:] = np.nan
        missing, labels = composite_quality(frame, data.request)
        self.assertFalse(missing.any())
        self.assertEqual(labels, [])
        self.assertIn("pressure-ground", [key["kind"] for key in _frame_legend(data, "hazards", 0)["keys"]])
        save_original = Figure.savefig
        def save(fig, *args, **kwargs):
            ax = next(ax for ax in fig.axes if ax.get_gid() == "route_weather_map")
            self.assertTrue(any(item.get_gid() == "route_weather_composite_ground" for item in ax.collections))
            self.assertTrue(any("850 гПа под землёй" in item.get_text() for item in fig.texts))
            return save_original(fig, *args, **kwargs)
        with tempfile.TemporaryDirectory() as directory, patch.object(Figure, "savefig", save):
            render_route_weather_frame(data, frame, "hazards", Path(directory)/"ground.png", pixel_size=390)

    def test_combined_map_keeps_overlapping_signals_and_approaches(self):
        from matplotlib.figure import Figure
        data = fixture("hazards", count=1)
        frame = data.frames[0]
        frame.fields["icing_index"][2, 0] = 15
        frame.fields["thunder_signal"][2, 0] = 1
        frame.fields["gust_ms"][2, 0] = 15
        frame.fields["precip_rate_mmh"][2, 0] = 2
        frame.fields["precip_rate_mmh"][0, 0] = np.nan
        self.assertFalse(frame.corridor_mask[2, 0])
        original_save = Figure.savefig
        def save(fig, *args, **kwargs):
            fig.canvas.draw()
            ax = next(ax for ax in fig.axes if ax.get_gid() == "route_weather_map")
            for layer in ("icing", "thunder", "wind"):
                overlay = next(item for item in ax.collections if item.get_gid() == "route_weather_composite_"+layer)
                spec = layer_spec(data.request, layer)
                values = frame.fields[spec["field"]]
                positive = values >= 15 if layer == "wind" else values > 0
                self.assertEqual(len(overlay.get_paths()), int(positive.sum()))
            rain = next(item for item in ax.collections if item.get_gid() == "route_weather_composite_precip")
            self.assertEqual(float(rain.get_array()[2, 0]), 2)
            self.assertTrue(any(item.get_gid() == "route_weather_composite_missing" for item in ax.collections))
            text = " ".join(t.get_text() for t in fig.texts)
            for expected in ("ОСАДКИ И АЯ", "Обледенение", "Условия грозы", "Порывы ≥15", "неполные данные"):
                self.assertIn(expected, text)
            return original_save(fig, *args, **kwargs)
        with tempfile.TemporaryDirectory() as directory, patch.object(Figure, "savefig", save):
            render_route_weather_frame(data, frame, "hazards", Path(directory)/"hazards.png", pixel_size=390)

    def test_combined_animation_exports_html_timing_and_fixed_frames(self):
        data = fixture("hazards", count=2)
        def small_render(*args, **kwargs):
            kwargs["pixel_size"] = 390
            return render_route_weather_frame(*args, **kwargs)
        with tempfile.TemporaryDirectory() as directory, \
                patch("route_weather_animation.render_route_weather_frame", small_render), \
                patch("route_weather_animation.shutil.which", return_value=None):
            outputs = write_route_weather_outputs(data, directory)
            animation = next(path for kind, path, _ in outputs if kind == "animation")
            with Image.open(animation) as image:
                self.assertEqual(image.n_frames, 2)
                shape = image.size
                image.seek(1)
                self.assertEqual(image.size, shape)
            page = next(path for _, path, mime in outputs if mime == "text/html").read_text()
            record = json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', page, re.S).group(1))
            self.assertEqual(record["layers"][0]["id"], "hazards")
            self.assertEqual(len(record["signalTiming"]), 4)
            self.assertEqual(record["signalTiming"][1]["status"], "present_at_start")
            keys = record["layers"][0]["frameLegend"][0]["keys"]
            self.assertIn("thunder-zone", [key["kind"] for key in keys])

    def test_one_grid_cycle_and_exact_forecast_times_required(self):
        data = fixture()
        self.assertEqual(len(_validate(data)), 2)
        for mutation in ("grid", "cycle", "valid", "order", "regular"):
            with self.subTest(mutation=mutation):
                changed = copy.deepcopy(data)
                frame = changed.frames[1]
                if mutation == "grid":
                    frame.lon = frame.lon+.25
                elif mutation == "cycle":
                    frame.run = GfsRun("20261210", "00")
                elif mutation == "valid":
                    frame.valid_time_utc += timedelta(hours=1)
                elif mutation == "order":
                    changed.frames.reverse()
                else:
                    frame.lat = frame.lat.copy()
                    frame.lat[0, 0] += .1
                with self.assertRaises(GfsProfileError):
                    _validate(changed)

    def test_missing_ground_conflict_and_finite_zero_stay_distinct(self):
        data = fixture("icing")
        frame = data.frames[0]
        frame.fields["icing_index"][1, 1] = np.nan
        frame.fields["ground_mask"][2, 1] = True
        frame.metadata["icing_conflict"][3, 1] = True
        frame.fields["icing_index"][4, 1] = -1
        values, visible, corridor, ground, unknown, partial, conflict = layer_arrays(frame, data.request, "icing")
        self.assertTrue(unknown[1, 1])
        self.assertTrue(ground[2, 1])
        self.assertFalse(unknown[2, 1])
        self.assertTrue(conflict[3, 1])
        self.assertFalse(unknown[3, 1])
        self.assertTrue(unknown[4, 1])
        self.assertTrue(visible.mask[3, 1])
        self.assertEqual(values[0, 1], 0)
        self.assertFalse(visible.mask[0, 1])
        self.assertEqual(frame.fields["icing_index"][4, 1], -1, "renderer must not mutate inputs")

    def test_thunder_partial_hatch_never_replaces_unknown(self):
        data = fixture("thunder")
        frame = data.frames[0]
        frame.metadata["thunder_partial"][1:3, 1] = True
        frame.fields["thunder_signal"][1, 1] = np.nan
        *_, unknown, partial, conflict = layer_arrays(frame, data.request, "thunder")
        self.assertTrue(unknown[1, 1])
        self.assertFalse(partial[1, 1])
        self.assertTrue(partial[2, 1])

    def test_wind_contour_is_previous_actual_field_with_inclusive_threshold(self):
        data = fixture("wind")
        before, current = data.frames
        spec = layer_spec(data.request, "wind")
        before.fields["gust_ms"][0, 1] = 15
        mask = _previous_wind(current, before, spec, 15, current.corridor_mask)
        self.assertTrue(mask[0, 1])
        self.assertTrue(mask[2, 1])
        self.assertFalse(mask[2, 3])
        self.assertFalse(np.ma.is_masked(mask[2, 0]), "known regional weather remains visible outside the corridor")
        self.assertIsNone(_previous_wind(before, current, spec, 15, current.corridor_mask))
        different = copy.deepcopy(before)
        different.lon += .25
        self.assertIsNone(_previous_wind(current, different, spec, 15, current.corridor_mask))
        before.fields["gust_ms"][:] = np.nan
        self.assertIsNone(_previous_wind(current, before, spec, 15, current.corridor_mask))

    def test_missing_nodes_cannot_create_a_false_wind_zone_edge(self):
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure
        data = fixture("wind")
        before, current = data.frames
        before.fields["gust_ms"][:] = 20
        before.fields["gust_ms"][2, 2] = np.nan
        mask = _previous_wind(current, before, layer_spec(data.request, "wind"), 15, current.corridor_mask)
        self.assertTrue(np.ma.is_masked(mask[2, 2]))
        self.assertTrue(np.all(mask.compressed() == 1))
        fig = Figure()
        FigureCanvasAgg(fig)
        ax = fig.add_subplot()
        self.assertFalse(_contour_mask(ax, current.lon, current.lat, mask, color="purple", style="--"))
        self.assertEqual(len(ax.collections), 0, "a data hole or corridor edge is not a weather-zone boundary")
        # Opposite known values separated by missing nodes still have no resolved
        # edge. Contour must not interpolate diagonally across missing corners.
        values = np.ma.masked_array(np.tile([0., 0., 1., 1.], (4, 1)), mask=False)
        values.mask[:, 1:3] = True
        x, y = np.meshgrid(np.arange(4), np.arange(4))
        with patch.object(ax, "contour", wraps=ax.contour) as contour:
            self.assertFalse(_contour_mask(ax, x, y, values, color="purple", style="--"))
            self.assertFalse(contour.call_args.kwargs["corner_mask"])
        fig.clear()

    def test_previous_wind_zone_boundary_is_visible_outside_corridor(self):
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure
        data = fixture("wind")
        before, current = data.frames
        current.corridor_mask[:] = False
        current.corridor_mask[:, 3] = True
        before.fields["gust_ms"][:] = 5
        before.fields["gust_ms"][:, :2] = 20
        mask = _previous_wind(current, before, layer_spec(data.request, "wind"), 15, current.corridor_mask)
        fig = Figure()
        FigureCanvasAgg(fig)
        ax = fig.add_subplot()
        self.assertTrue(_contour_mask(ax, current.lon, current.lat, mask, color="purple", style="--"))
        for segment in ax.collections[0].allsegs[0]:
            self.assertTrue(np.all(segment[:, 0] < current.lon[0, 3]))
        fig.clear()

    def test_weather_and_quality_masks_cover_region_outside_corridor(self):
        data = fixture()
        frame = data.frames[0]
        for layer in LAYERS:
            with self.subTest(layer=layer):
                spec = layer_spec(data.request, layer)
                frame.fields[spec["field"]][2, 0] = 1 if layer == "thunder" else 30
                _, visible, corridor, *_ = layer_arrays(frame, data.request, layer)
                self.assertFalse(corridor[2, 0])
                self.assertFalse(np.ma.is_masked(visible[2, 0]))
                self.assertGreater(visible[2, 0], 0)
        frame.fields["icing_index"][0, 0] = np.nan
        frame.fields["ground_mask"][1, 0] = True
        frame.metadata["icing_conflict"][2, 0] = True
        frame.metadata["icing_partial"] = np.zeros_like(frame.lat, dtype=bool)
        frame.metadata["icing_partial"][3, 0] = True
        _, _, corridor, ground, unknown, partial, conflict = layer_arrays(frame, data.request, "icing")
        self.assertTrue(unknown[0, 0])
        self.assertTrue(ground[1, 0])
        self.assertTrue(conflict[2, 0])
        self.assertTrue(partial[3, 0])
        self.assertFalse(corridor[:, 0].any())

    def test_wind_scale_keeps_threshold_boundary_and_selected_field(self):
        data = fixture("wind")
        gust = layer_spec(data.request, "wind")
        wind = layer_spec({**data.request, "wind_field": "wind"}, "wind")
        self.assertEqual(gust["field"], "gust_ms")
        self.assertEqual(wind["field"], "wind_speed_ms")
        self.assertEqual(gust["bounds"][2], 15)
        self.assertEqual(gust["bounds"], wind["bounds"])

    def test_mobile_png_labels_fit_and_synthetic_input_is_labelled(self):
        from matplotlib.figure import Figure
        data = fixture("icing")
        data.origin = GeoPoint(55.75, 37.6, "Очень длинное наименование первого пункта")
        data.destination = GeoPoint(54.2, 37.6, "Очень длинное наименование второго пункта")
        frame = data.frames[0]
        frame.metadata["icing_conflict"][2, 1] = True
        frame.fields["icing_agl_m"][:, 0] = 9999
        original_save = Figure.savefig
        all_text = []
        def save(fig, *args, **kwargs):
            for artist in fig.texts:
                extent = artist.get_window_extent(fig.canvas.get_renderer())
                self.assertGreaterEqual(extent.x0, -.5)
                self.assertLessEqual(extent.x1, fig.bbox.width+.5, artist.get_text())
                all_text.append(artist.get_text())
            return original_save(fig, *args, **kwargs)
        with tempfile.TemporaryDirectory() as directory, patch.object(Figure, "savefig", save):
            path = render_route_weather_frame(data, frame, "icing", Path(directory)/"card.png", pixel_size=390)
            with Image.open(path) as image:
                self.assertEqual(image.width, 390)
                self.assertGreater(image.height, 480)
        self.assertTrue(any("ТЕСТОВЫЕ ДАННЫЕ" in text for text in all_text))
        self.assertTrue(any("холодная вода при 0%" in text for text in all_text))
        self.assertTrue(any("≈ 1450–1450 м" in text for text in all_text))
        self.assertFalse(any("9999" in text for text in all_text), "regional heights must not enter the corridor height range")

    def test_regional_map_gets_primary_area_and_signal_is_rendered(self):
        from matplotlib.figure import Figure
        data = fixture("wind", count=1)
        frame = data.frames[0]
        frame.lon, frame.lat = np.meshgrid(np.linspace(27.75, 47.5, 8), np.linspace(60.75, 49.25, 7))
        frame.corridor_mask = np.zeros_like(frame.lat, dtype=bool)
        frame.corridor_mask[2:4, 4] = True
        frame.fields["gust_ms"] = np.full_like(frame.lat, 5.)
        frame.fields["gust_ms"][2:4, 1] = 25.
        data.bbox = (27.75, 47.5, 49.25, 60.75)
        original_save = Figure.savefig
        def save(fig, *args, **kwargs):
            fig.canvas.draw()
            ax = next(ax for ax in fig.axes if ax.get_gid() == "route_weather_map")
            position = ax.get_position()
            self.assertGreater(position.width * position.height, .60)
            mesh = next(item for item in ax.collections if item.get_gid() == "route_weather_field")
            self.assertEqual(float(mesh.get_array()[2, 1]), 25.)
            self.assertFalse(np.ma.is_masked(mesh.get_array()[2, 1]))
            return original_save(fig, *args, **kwargs)
        with tempfile.TemporaryDirectory() as directory, patch.object(Figure, "savefig", save):
            path = render_route_weather_frame(data, frame, "wind", Path(directory)/"wide.png", pixel_size=390)
            with Image.open(path) as image:
                self.assertEqual(image.width, 390)

    def test_map_only_export_reuses_same_figure_and_axes_extent(self):
        from matplotlib.figure import Figure
        data = fixture("wind", count=1)
        original_save = Figure.savefig
        saved = []
        def save(fig, *args, **kwargs):
            fig.canvas.draw()
            ax = next(ax for ax in fig.axes if ax.get_gid() == "route_weather_map")
            saved.append((id(fig), kwargs.get("bbox_inches"), ax.get_window_extent().size.copy()))
            return original_save(fig, *args, **kwargs)
        with tempfile.TemporaryDirectory() as directory, patch.object(Figure, "savefig", save):
            card, map_image = Path(directory)/"card.png", Path(directory)/"map.png"
            render_route_weather_frame(data, data.frames[0], "wind", card, pixel_size=390, map_path=map_image)
            with Image.open(card) as full, Image.open(map_image) as geographic:
                self.assertEqual(full.width, 390)
                self.assertLess(geographic.height, full.height)
                self.assertAlmostEqual(geographic.width, saved[0][2][0], delta=2)
                self.assertAlmostEqual(geographic.height, saved[0][2][1], delta=2)
                self.assertEqual(geographic.info["View"], "geographic_axes")
        self.assertEqual(len(saved), 2)
        self.assertEqual(saved[0][0], saved[1][0], "HTML and print views must export the same figure")
        self.assertIsNone(saved[0][1])
        self.assertIsNotNone(saved[1][1])

    def test_overview_preserves_small_positive_precipitation(self):
        from matplotlib.figure import Figure
        data = fixture()
        all_text = []
        original_save = Figure.savefig
        def save(fig, *args, **kwargs):
            all_text.extend(artist.get_text() for artist in fig.texts)
            return original_save(fig, *args, **kwargs)
        with tempfile.TemporaryDirectory() as directory, patch.object(Figure, "savefig", save):
            render_route_weather_overview(data, Path(directory)/"overview.png", pixel_size=390)
        self.assertIn("<0,1 мм/ч", all_text)
        self.assertTrue(any("11.12.2026 06:00" in text for text in all_text))

    def test_overview_statistics_and_quality_are_only_from_corridor(self):
        from matplotlib.figure import Figure
        data = fixture()
        frame = data.frames[0]
        for name in ("cloud_pct", "precip_rate_mmh", "icing_index", "thunder_signal", "gust_ms"):
            frame.fields[name][frame.corridor_mask] = 0
            frame.fields[name][~frame.corridor_mask] = 1 if name == "thunder_signal" else 99
        frame.fields["icing_index"][0, 0] = np.nan
        frame.fields["ground_mask"][1, 0] = True
        frame.metadata["icing_conflict"][2, 0] = True
        frame.metadata["thunder_partial"][3, 0] = True
        all_text = []
        original_save = Figure.savefig
        def save(fig, *args, **kwargs):
            all_text.extend(artist.get_text() for artist in fig.texts)
            return original_save(fig, *args, **kwargs)
        with tempfile.TemporaryDirectory() as directory, patch.object(Figure, "savefig", save):
            render_route_weather_overview(data, Path(directory)/"overview.png", pixel_size=390)
        self.assertIn("до 0 %", all_text)
        self.assertIn("до 0 мм/ч", all_text)
        self.assertIn("до 0 м/с", all_text)
        self.assertIn("индекс до 0", all_text)
        self.assertIn("нет сигнала", all_text)
        for status in ("Есть конфликт облачности и жидкой воды", "Есть пропуски данных",
                       "Неполные данные для диагностики", "Уровень местами ниже поверхности земли"):
            self.assertNotIn(status, all_text)

    def test_html_is_offline_and_user_title_cannot_inject_script_or_placeholders(self):
        data = fixture("clouds")
        data.origin = GeoPoint(55.75, 37.6, 'Москва </script><script>alert(1)</script> __DATA__')
        with tempfile.TemporaryDirectory() as directory:
            paths = [Path(directory)/f"frame{i}.png" for i in range(2)]
            for index, path in enumerate(paths):
                tiny_render(data, data.frames[index], "clouds", path)
            html = write_route_weather_html(data, {"clouds": paths}, Path(directory)/"viewer.html").read_text()
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt; __DATA__", html)
        self.assertNotRegex(html, r'(?:src|href)=["\']https?://')
        self.assertNotIn("fetch(", html)
        record = json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S).group(1))
        self.assertEqual(record["leads"], [24, 27])
        self.assertEqual(len(record["layers"][0]["images"]), 2)
        self.assertIn("накопление за 6 ч", record["convectiveIntervals"][0])
        self.assertIn("ТЕСТОВЫЕ ДАННЫЕ", html)
        self.assertNotIn("max-width:670px", html)
        self.assertIn('id="expand" aria-expanded="false"', html)
        self.assertIn('event.key==="Escape"', html)
        self.assertIn(".expanded .viewer-tools", html)
        self.assertIn(".expanded .stage.native #frame", html)
        self.assertIn("Обзор 500 км вокруг пути", html)
        self.assertIn("Серый пунктир", html)
        self.assertNotIn("Светло-серая область находится вне коридора", html)

    def test_html_prefers_geographic_images_and_keeps_legacy_writer_fallback(self):
        data = fixture("clouds", count=1)
        with tempfile.TemporaryDirectory() as directory:
            card, geographic = Path(directory)/"card.png", Path(directory)/"map.png"
            tiny_render(data, data.frames[0], "clouds", card)
            with Image.new("RGB", (60, 50), "blue") as image:
                image.save(geographic)
            def record(**kwargs):
                text = write_route_weather_html(data, {"clouds": [card]}, Path(directory)/"viewer.html", **kwargs).read_text()
                return json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', text, re.S).group(1))
            preferred = record(map_images_by_layer={"clouds": [geographic]})["layers"][0]
            legacy = record()["layers"][0]
            missing = record(map_images_by_layer={"clouds": [Path(directory)/"absent.png"]})["layers"][0]
            self.assertTrue(preferred["mapOnly"])
            self.assertEqual(preferred["images"][0].split(",", 1)[1], base64.b64encode(geographic.read_bytes()).decode())
            self.assertFalse(legacy["mapOnly"])
            self.assertEqual(legacy["images"], missing["images"])
            self.assertNotEqual(preferred["images"], legacy["images"])

    def test_html_legends_match_all_layer_scales_masks_and_corridor_height(self):
        data = fixture()
        frame = data.frames[0]
        frame.fields["icing_agl_m"][:, 0] = 9999
        frame.metadata["icing_conflict"][2, 0] = True
        frame.metadata["thunder_partial"][2, 0] = True
        with tempfile.TemporaryDirectory() as directory:
            images = {}
            for layer in LAYERS:
                images[layer] = []
                for i, frame in enumerate(data.frames):
                    path = Path(directory)/f"{layer}{i}.png"
                    tiny_render(data, frame, layer, path)
                    images[layer].append(path)
            page = write_route_weather_html(data, images, Path(directory)/"viewer.html").read_text()
        record = json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', page, re.S).group(1))
        for layer in record["layers"]:
            self.assertEqual(layer["legend"], layer_spec(data.request, layer["id"]))
            self.assertIn({"kind": "unknown", "text": "Нет данных"}, layer["frameLegend"][0]["keys"])
        icing = next(layer for layer in record["layers"] if layer["id"] == "icing")
        self.assertEqual({key["kind"] for key in icing["frameLegend"][0]["keys"]}, {"unknown", "ground", "conflict"})
        self.assertIn("1450–1450", icing["frameLegend"][0]["notes"][0])
        self.assertNotIn("9999", icing["frameLegend"][0]["notes"][0])
        thunder = next(layer for layer in record["layers"] if layer["id"] == "thunder")
        self.assertIn("partial", {key["kind"] for key in thunder["frameLegend"][0]["keys"]})
        wind = next(layer for layer in record["layers"] if layer["id"] == "wind")
        self.assertNotIn("previous-zone", {key["kind"] for key in wind["frameLegend"][0]["keys"]})
        self.assertIn("previous-zone", {key["kind"] for key in wind["frameLegend"][1]["keys"]})
        self.assertIn('class="expanded-heading"', page)
        self.assertIn('class="run-source"', page)
        self.assertIn('10.12.2026 06:00 UTC', page)


class RouteWeatherExportTest(unittest.TestCase):
    def test_html_geographic_views_do_not_change_video_frames_or_leak_files(self):
        data = fixture("wind")
        def render(data, frame, layer, path, **kwargs):
            tiny_render(data, frame, layer, path)
            with Image.new("RGB", (60, 50), "blue") as image:
                image.save(kwargs["map_path"])
            return path
        with tempfile.TemporaryDirectory() as directory, patch("route_weather_animation.render_route_weather_frame", render), \
                patch("route_weather_animation.shutil.which", return_value=None):
            outputs = write_route_weather_outputs(data, directory)
            with Image.open(outputs[1][1]) as animation:
                self.assertEqual(animation.size, (48, 64), "video/GIF must continue using full cards")
            html = Path(outputs[-1][1]).read_text()
            record = json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S).group(1))
            self.assertTrue(record["layers"][0]["mapOnly"])
            self.assertEqual(set(Path(outputs[0][1]).parent.iterdir()), {Path(path) for _, path, _ in outputs})

    def test_all_layers_archive_contains_exact_frames_gifs_csv_and_manifest(self):
        data = fixture()
        with tempfile.TemporaryDirectory() as directory, patch("route_weather_animation.render_route_weather_frame", tiny_render), \
                patch("route_weather_animation.render_route_weather_overview", tiny_overview), \
                patch("route_weather_animation.shutil.which", return_value=None):
            outputs = write_route_weather_outputs(data, directory)
            self.assertEqual([kind for kind, _, _ in outputs], ["image", "file", "file", "file"])
            self.assertEqual([mime for _, _, mime in outputs], ["image/png", "text/csv", "text/html", "application/zip"])
            output_paths = {Path(path) for _, path, _ in outputs}
            self.assertEqual(set(Path(outputs[0][1]).parent.iterdir()), output_paths,
                             "embedded frames, manifest and per-layer video files must not leak")
            with zipfile.ZipFile(outputs[-1][1]) as archive:
                self.assertEqual(sum(name.endswith(".gif") for name in archive.namelist()), 5)
                self.assertEqual(sum(name.endswith(".png") for name in archive.namelist()), 11)
                self.assertIn("route_weather.csv", archive.namelist())
                manifest = json.loads(archive.read("manifest.json"))
                self.assertEqual(manifest["leads"], [24, 27])
                self.assertEqual(manifest["layers"], list(LAYERS))
                self.assertEqual(manifest["provenance"][0]["source_fields"]["conv_amount"]["interval_hours"], 6)

    def test_success_cleanup_only_owns_its_private_subdirectory(self):
        data = fixture("clouds", count=1)
        data.request["mode"] = "single"
        with tempfile.TemporaryDirectory() as directory, patch("route_weather_animation.render_route_weather_frame", tiny_render):
            sentinel = Path(directory)/"unrelated.txt"
            sentinel.write_text("keep")
            outputs = write_route_weather_outputs(data, directory)
            owned = Path(outputs[0][1]).parent
            self.assertNotEqual(owned, Path(directory))
            self.assertEqual(sentinel.read_text(), "keep")
            self.assertEqual(set(owned.iterdir()), {Path(p) for _, p, _ in outputs})
            for _, path, _ in outputs:
                path.unlink()
            owned.rmdir()
            self.assertEqual(list(Path(directory).iterdir()), [sentinel])

    def test_selected_animation_returns_preview_video_csv_and_offline_player(self):
        data = fixture("wind")
        with tempfile.TemporaryDirectory() as directory, patch("route_weather_animation.render_route_weather_frame", tiny_render), \
                patch("route_weather_animation.shutil.which", return_value=None):
            outputs = write_route_weather_outputs(data, directory)
            self.assertEqual([kind for kind, _, _ in outputs], ["image", "animation", "file", "file"])
            with Image.open(outputs[1][1]) as animation:
                self.assertEqual(animation.n_frames, 2)
                self.assertEqual(animation.info["duration"], 850)

    def test_single_frame_has_no_fake_animation(self):
        data = fixture("clouds", count=1)
        data.request["mode"] = "single"
        with tempfile.TemporaryDirectory() as directory, patch("route_weather_animation.render_route_weather_frame", tiny_render):
            outputs = write_route_weather_outputs(data, directory)
            self.assertEqual([kind for kind, _, _ in outputs], ["image", "file", "file"])

    def test_cancel_removes_partial_export_directory(self):
        data = fixture()
        cancel = threading.Event()
        def progress(payload):
            self.assertEqual(payload["stage"], "render")
            cancel.set()
        with tempfile.TemporaryDirectory() as directory, patch("route_weather_animation.render_route_weather_frame", tiny_render):
            with self.assertRaises(IcingCancelled):
                write_route_weather_outputs(data, directory, progress, cancel)
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_cancelled_encoder_does_not_create_media(self):
        event = threading.Event()
        event.set()
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(IcingCancelled):
                encode_route_frames([], Path(directory)/"a.mp4", cancel_event=event)
            self.assertEqual(list(Path(directory).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
