from __future__ import annotations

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
        self.assertFalse(mask[2, 3], "only the chosen corridor counts")
        self.assertTrue(np.ma.is_masked(mask[2, 0]), "outside the corridor is unknown for zone contours")
        self.assertIsNone(_previous_wind(before, current, spec, 15, current.corridor_mask))
        different = copy.deepcopy(before)
        different.lon += .25
        self.assertIsNone(_previous_wind(current, different, spec, 15, current.corridor_mask))
        before.fields["gust_ms"][:] = np.nan
        self.assertIsNone(_previous_wind(current, before, spec, 15, current.corridor_mask))

    def test_missing_or_outside_nodes_cannot_create_a_false_wind_zone_edge(self):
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


class RouteWeatherExportTest(unittest.TestCase):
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
