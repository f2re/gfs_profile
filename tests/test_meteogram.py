from __future__ import annotations

import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import matplotlib.pyplot as plt
import numpy as np

from meteogram_core import (
    MeteogramError,
    _validate_payload_units,
    fetch_meteogram,
    parse_deterministic_payload,
    parse_ensemble_payload,
    source_for_id,
    validate_days,
)
from meteogram_plot import (
    PRECIPITATION_RATE_CAP_MM_H,
    TRACE_RATE_LIMIT_MM_H,
    _resolve_overlaps,
    audit_meteogram_layout,
    build_meteogram_figure,
    write_meteogram_png,
)
from meteogram_parse import _precip_intensity
from meteogram_diagnostics import critical_episode_indices, daily_temperature_extrema, rolling_time_mean
from meteogram_plot_common import PRECIPITATION_CLASSES, _interval_hours
from meteogram_plot_thermo import _draw_clouds
from meteogram_plot_weather import _precipitation_class
from meteogram_request import parse_meteogram_request


def _times(hours: int = 96) -> list[str]:
    start = datetime(2026, 8, 6, tzinfo=timezone.utc)
    return [(start + timedelta(hours=index * 3)).strftime("%Y-%m-%dT%H:%M") for index in range(hours // 3 + 1)]


def _deterministic_payload(hours: int = 120) -> dict:
    times = _times(hours)
    count = len(times)
    phase = np.linspace(0, 4 * np.pi, count)
    return {
        "latitude": 55.75,
        "longitude": 37.625,
        "timezone": "Europe/Moscow",
        "hourly_units": {
            "temperature_2m": "°C",
            "dew_point_2m": "°C",
            "relative_humidity_2m": "%",
            "precipitation": "mm",
            "pressure_msl": "hPa",
            "wind_speed_10m": "m/s",
            "wind_gusts_10m": "m/s",
            "wind_direction_10m": "°",
        },
        "hourly": {
            "time": times,
            "temperature_2m": (18 + 7 * np.sin(phase)).tolist(),
            "dew_point_2m": (11 + 4 * np.sin(phase - 0.4)).tolist(),
            "relative_humidity_2m": np.clip(70 - 20 * np.sin(phase), 20, 100).tolist(),
            "precipitation": np.where(np.sin(phase * 1.7) > 0.75, 3.2, 0.0).tolist(),
            "pressure_msl": (1012 + 7 * np.cos(phase / 2)).tolist(),
            "cloud_cover": np.clip(50 + 45 * np.sin(phase * 1.2), 0, 100).tolist(),
            "cloud_cover_low": np.clip(30 + 35 * np.sin(phase), 0, 100).tolist(),
            "cloud_cover_mid": np.clip(40 + 30 * np.cos(phase), 0, 100).tolist(),
            "cloud_cover_high": np.clip(35 + 30 * np.sin(phase / 2), 0, 100).tolist(),
            "wind_speed_10m": (5 + 3 * np.sin(phase / 2) ** 2).tolist(),
            "wind_gusts_10m": (8 + 5 * np.sin(phase / 2) ** 2).tolist(),
            "wind_direction_10m": ((210 + np.arange(count) * 9) % 360).tolist(),
            "weather_code": [3] * count,
            "is_day": [1 if 7 <= (index * 3) % 24 < 19 else 0 for index in range(count)],
        },
    }


def _ensemble_payload(hours: int = 240, members: int = 5) -> dict:
    base = _deterministic_payload(hours)
    hourly = {"time": base["hourly"]["time"]}
    for member in range(members):
        offset = member - (members - 1) / 2
        for name in (
            "temperature_2m", "dew_point_2m", "relative_humidity_2m",
            "precipitation", "pressure_msl", "cloud_cover",
            "cloud_cover_low", "cloud_cover_mid", "cloud_cover_high",
            "wind_speed_10m", "wind_gusts_10m", "wind_direction_10m", "weather_code",
        ):
            values = np.asarray(base["hourly"][name], dtype=float)
            if name == "wind_direction_10m":
                values = (values + offset * 4) % 360
            elif name == "precipitation":
                values = np.maximum(0, values + max(0, offset) * 0.4)
            elif name != "weather_code":
                values = values + offset * 0.35
            hourly[f"{name}_member{member:02d}"] = values.tolist()
    return {
        "latitude": 55.75,
        "longitude": 37.625,
        "timezone": "Europe/Moscow",
        "hourly_units": dict(base["hourly_units"]),
        "hourly": hourly,
    }


class MeteogramRequestTests(unittest.TestCase):
    def test_parse_deterministic(self):
        request = parse_meteogram_request("Москва source=ecmwf_ifs days=5")
        self.assertEqual(request.location_query, "Москва")
        self.assertEqual(request.source_id, "ecmwf_ifs")
        self.assertEqual(request.days, 5)

    def test_parse_ensemble_alias(self):
        request = parse_meteogram_request("Москва ensemble=ecmwf days=10")
        self.assertEqual(request.source_id, "ecmwf_ens")

    def test_horizon_rejected(self):
        with self.assertRaises(MeteogramError):
            validate_days(source_for_id("icon_global"), 15)


class MeteogramDataTests(unittest.TestCase):
    def test_deterministic_parse(self):
        series = parse_deterministic_payload(
            _deterministic_payload(), source=source_for_id("gfs"), point_label="Москва",
            requested_lat=55.75, requested_lon=37.62,
        )
        self.assertGreater(len(series.times), 24)
        self.assertTrue(np.isfinite(series.values("temperature_2m")).all())
        self.assertTrue(np.nanmax(series.values("precipitation_intensity")) > 0)

    def test_ensemble_statistics_and_direction(self):
        series = parse_ensemble_payload(
            _ensemble_payload(), source=source_for_id("gefs"), point_label="Москва",
            requested_lat=55.75, requested_lon=37.62,
        )
        self.assertEqual(series.member_count, 5)
        self.assertEqual(series.expected_member_count, 31)
        self.assertTrue(np.isfinite(series.statistic("temperature_2m", "q10")).all())
        self.assertTrue(np.isfinite(series.values("wind_direction_10m")).all())
        self.assertTrue(np.isfinite(series.values("cloud_cover_low")).all())
        self.assertEqual(series.statistic("precipitation", "members").shape[0], 5)
        self.assertIn("Неполный ансамбль", " ".join(series.warnings))

    def test_unit_mismatch_rejected(self):
        payload = _deterministic_payload()
        payload["hourly_units"]["wind_speed_10m"] = "km/h"
        with self.assertRaises(MeteogramError):
            _validate_payload_units(payload, source_for_id("gfs"))

    def test_non_increasing_times_rejected(self):
        payload = _deterministic_payload()
        payload["hourly"]["time"][2] = payload["hourly"]["time"][1]
        with self.assertRaises(MeteogramError):
            parse_deterministic_payload(
                payload, source=source_for_id("gfs"), point_label="Москва",
                requested_lat=55.75, requested_lon=37.62,
            )

    def test_elapsed_interval_across_dst(self):
        tz = ZoneInfo("Europe/London")
        times = [
            datetime(2026, 3, 29, 0, 0, tzinfo=tz),
            datetime(2026, 3, 29, 2, 0, tzinfo=tz),
        ]
        self.assertAlmostEqual(_interval_hours(times, 1), 1.0)
        np.testing.assert_allclose(_precip_intensity(np.array([1.0, 1.0]), times), [1.0, 1.0])

        spring_payload = _deterministic_payload(6)
        spring_payload["timezone"] = "Europe/London"
        spring_payload["hourly"]["time"] = [
            "2026-03-29T00:00",
            "2026-03-29T01:00",
            "2026-03-29T02:00",
        ]
        with self.assertRaises(MeteogramError):
            parse_deterministic_payload(
                spring_payload, source=source_for_id("gfs"), point_label="Лондон",
                requested_lat=51.507, requested_lon=-0.128,
            )

        payload = _deterministic_payload(9)
        payload["timezone"] = "Europe/London"
        payload["hourly"]["time"] = [
            "2026-10-25T00:00",
            "2026-10-25T01:00",
            "2026-10-25T01:00",
            "2026-10-25T02:00",
        ]
        series = parse_deterministic_payload(
            payload, source=source_for_id("gfs"), point_label="Лондон",
            requested_lat=51.507, requested_lon=-0.128,
        )
        elapsed = [
            (right.timestamp() - left.timestamp()) / 3600.0
            for left, right in zip(series.times, series.times[1:])
        ]
        self.assertEqual(elapsed, [1.0, 1.0, 1.0])

    def test_invalid_response_is_not_cached(self):
        payload = _deterministic_payload(24)
        payload["hourly_units"]["wind_speed_10m"] = "km/h"
        with (
            patch("meteogram_fetch._read_cache", return_value=None),
            patch("meteogram_fetch._request_json", return_value=payload),
            patch("meteogram_fetch._write_cache") as write_cache,
        ):
            with self.assertRaises(MeteogramError):
                fetch_meteogram("gfs", "Москва", 55.75, 37.62, 1)
        write_cache.assert_not_called()

    def test_invalid_cache_is_reloaded(self):
        cached = _deterministic_payload(24)
        cached["hourly_units"]["wind_speed_10m"] = "km/h"
        fresh = _deterministic_payload(24)
        with tempfile.TemporaryDirectory() as directory:
            cache_path = Path(directory) / "meteogram.json"
            cache_path.write_text("{}", encoding="utf-8")
            with (
                patch("meteogram_fetch._cache_path", return_value=cache_path),
                patch("meteogram_fetch._read_cache", return_value=cached),
                patch("meteogram_fetch._request_json", return_value=fresh) as request_json,
                patch("meteogram_fetch._write_cache") as write_cache,
            ):
                series = fetch_meteogram("gfs", "Москва", 55.75, 37.62, 1)
        self.assertTrue(np.isfinite(series.values("temperature_2m")).all())
        request_json.assert_called_once()
        write_cache.assert_called_once()

    def test_ensemble_probabilities_and_per_time_coverage(self):
        payload = _ensemble_payload(members=7)
        payload["hourly"]["temperature_2m_member06"][4] = None
        series = parse_ensemble_payload(
            payload, source=source_for_id("gefs"), point_label="Москва",
            requested_lat=55.75, requested_lon=37.62,
        )
        self.assertEqual(series.member_count, 7)
        self.assertEqual(series.values("ensemble_member_count")[4], 6)
        self.assertTrue(np.isfinite(series.values("precipitation_probability_0p1")).all())
        self.assertTrue(np.isfinite(series.values("precipitation_probability_1")).all())
        self.assertTrue(np.isfinite(series.values("precipitation_probability_5")).all())


class MeteogramRenderTests(unittest.TestCase):
    def test_cloud_layers_separate_zero_from_missing(self):
        payload = _deterministic_payload(72)
        del payload["hourly"]["cloud_cover_mid"]
        payload["hourly"]["cloud_cover_low"] = [0] * len(payload["hourly"]["time"])
        series = parse_deterministic_payload(
            payload, source=source_for_id("gfs"), point_label="Москва",
            requested_lat=55.75, requested_lon=37.62,
        )
        figure, axis = plt.subplots()
        try:
            _draw_clouds(axis, np.arange(len(series.times)), series)
            self.assertEqual(
                [item.get_text() for item in axis.get_yticklabels()],
                ["Нижний · до 3 км", "Средний · 3–8 км", "Верхний · от 8 км"],
            )
            text = " ".join(item.get_text() for item in axis.texts)
            self.assertIn("Облачность по ярусам", text)
            self.assertIn("от 0 до 100 %", text)
            self.assertIn("штриховка — нет данных", text)
            gaps = [item for item in axis.collections if item.get_hatch()]
            self.assertEqual(len(gaps), 1)
            self.assertTrue(all(path.get_extents().ymin == 1 for path in gaps[0].get_paths()))
        finally:
            plt.close(figure)

    def test_ensemble_total_cover_has_no_fictitious_layers(self):
        payload = _ensemble_payload(72)
        hourly = payload["hourly"]
        for name in list(hourly):
            if name.startswith(("cloud_cover_low", "cloud_cover_mid", "cloud_cover_high")):
                del hourly[name]
        series = parse_ensemble_payload(
            payload, source=source_for_id("ecmwf_ens"), point_label="Москва",
            requested_lat=55.75, requested_lon=37.62,
        )
        figure, axis = plt.subplots()
        try:
            _draw_clouds(axis, np.arange(len(series.times)), series)
            self.assertEqual([item.get_text() for item in axis.get_yticklabels()], ["Общая"])
            text = " ".join(item.get_text() for item in axis.texts)
            self.assertIn("Общая облачность · медиана", text)
            self.assertNotIn("ярус", text)
            self.assertNotIn("нет данных", text)
        finally:
            plt.close(figure)

    def _render(self, series) -> dict[str, int]:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "meteogram.png"
            write_meteogram_png(series, path)
            self.assertTrue(path.exists())
            result = audit_meteogram_layout(path)
            self.assertLessEqual(result["dimension_sum"], 10000)
            return result

    def test_deterministic_png(self):
        series = parse_deterministic_payload(
            _deterministic_payload(120), source=source_for_id("ecmwf_ifs"), point_label="Санкт-Петербург",
            requested_lat=59.939, requested_lon=30.316,
        )
        self._render(series)

    def test_ensemble_png_long_period(self):
        series = parse_ensemble_payload(
            _ensemble_payload(360), source=source_for_id("ecmwf_ens"), point_label="Очень длинное название пункта для проверки компоновки",
            requested_lat=55.75, requested_lon=37.62,
        )
        result = self._render(series)
        self.assertGreater(result["width"], result["height"])

    def test_semantic_axes_and_legends(self):
        payload = _deterministic_payload(120)
        payload["hourly"]["precipitation"][1] = 0.15
        payload["hourly"]["precipitation"][2] = 0.05
        payload["hourly"]["weather_code"][5] = 95
        payload["hourly"]["precipitation"][5] = 6.0
        series = parse_deterministic_payload(
            payload, source=source_for_id("gfs"), point_label="Москва",
            requested_lat=55.75, requested_lon=37.62,
        )
        figure, axes, _tracked = build_meteogram_figure(series)
        try:
            figure.canvas.draw()
            precipitation_axis = axes[3]
            wind_axis = axes[4]
            self.assertLessEqual(precipitation_axis.get_ylim()[1], PRECIPITATION_RATE_CAP_MM_H)
            self.assertGreaterEqual(precipitation_axis.get_ylim()[1], 1.0)
            self.assertNotIn(0.0, precipitation_axis.get_yticks())
            self.assertIsNotNone(precipitation_axis._meteogram_trace_markers)
            traces = precipitation_axis._meteogram_trace_markers.get_offsets()
            np.testing.assert_array_equal(traces[:, 1], np.zeros(len(traces)))
            self.assertLess(float(np.nanmin(series.values("precipitation_intensity"))), TRACE_RATE_LIMIT_MM_H)
            bars = list(precipitation_axis._meteogram_precipitation_bars)
            self.assertGreater(bars[2].get_height(), 0.0)
            self.assertLess(bars[2].get_facecolor()[-1], 1.0)
            self.assertEqual(bars[0].get_edgecolor()[-1], 0.0)
            self.assertGreater(bars[5].get_edgecolor()[-1], 0.0)
            self.assertEqual(_precipitation_class(2.0, 95), PRECIPITATION_CLASSES[3])
            self.assertGreaterEqual(wind_axis.get_ylim()[1], 25.0)

            temperature_legend = axes[1].get_legend()
            self.assertIsNotNone(temperature_legend)
            renderer = figure.canvas.get_renderer()
            self.assertGreaterEqual(
                temperature_legend.get_window_extent(renderer).y0,
                axes[1].get_window_extent(renderer).y1 - 1.0,
            )
            precipitation_legend = precipitation_axis.get_legend()
            keys = [item.get_text() for item in precipitation_legend.get_texts()]
            self.assertIn("гроза", keys)
            self.assertIn("от 10 мм/ч", keys)
            self.assertIn("черта у нуля", " ".join(keys))
            self.assertNotIn("морось", keys)
            self.assertNotIn("ливень", keys)
            self.assertNotIn("Красный ромб", " ".join(item.get_text() for item in figure.texts))
            arrows_key = next(item for item in wind_axis.texts if item.get_text() == "Куда дует ветер")
            self.assertLess(
                arrows_key.get_window_extent(renderer).y1,
                min(item.get_window_extent(renderer).y0 for item in wind_axis.get_xticklabels()),
            )
            labels = precipitation_axis._meteogram_daily_labels
            if precipitation_legend is not None and labels:
                legend_box = precipitation_legend.get_window_extent(renderer)
                self.assertTrue(all(not legend_box.overlaps(label.get_window_extent(renderer)) for label in labels if label.get_visible()))
        finally:
            plt.close(figure)

    def test_daily_precipitation_text_and_wind_terms(self):
        payload = _deterministic_payload(48)
        count = len(payload["hourly"]["time"])
        payload["hourly"]["precipitation"] = [0.0] * count
        payload["hourly"]["weather_code"] = [3] * count
        for index in (1, 2, 3):
            payload["hourly"]["precipitation"][index] = 1.0
            payload["hourly"]["weather_code"][index] = 71
        payload["hourly"]["wind_speed_10m"] = [12.0] * count
        payload["hourly"]["wind_gusts_10m"] = [13.0] * count
        series = parse_deterministic_payload(
            payload, source=source_for_id("gfs"), point_label="Москва",
            requested_lat=55.75, requested_lon=37.62,
        )
        figure, axes, tracked = build_meteogram_figure(series)
        try:
            daily = [artist.get_text() for artist in axes[3]._meteogram_daily_labels]
            self.assertTrue(any("мм/сут" in text and "снег" in text for text in daily))
            tracked_text = [
                artist.get_text()
                for artist, _priority in tracked
                if hasattr(artist, "get_text")
            ]
            self.assertIn("сильный ветер", tracked_text)
            self.assertNotIn("сильные порывы", tracked_text)
        finally:
            plt.close(figure)

    def test_ensemble_probability_lines_and_safe_png(self):
        series = parse_ensemble_payload(
            _ensemble_payload(240, members=9),
            source=source_for_id("ecmwf_ens"),
            point_label="Пункт проверки ансамблевой метеограммы",
            requested_lat=55.75,
            requested_lon=37.62,
        )
        figure, axes, _tracked = build_meteogram_figure(series)
        try:
            probability_axis = axes[3]._meteogram_probability_axis
            self.assertIsNotNone(probability_axis)
            self.assertEqual(len(probability_axis.lines), 3)
            self.assertTrue(all(line.get_alpha() == 0.72 for line in probability_axis.lines))
            self.assertTrue(all(line.get_linestyle() == "--" for line in probability_axis.lines))
        finally:
            plt.close(figure)
        result = self._render(series)
        self.assertEqual(result["photo_safe"], 1)

    def test_ensemble_dewpoint_and_probability_labels(self):
        series = parse_ensemble_payload(
            _ensemble_payload(120, members=7),
            source=source_for_id("gefs"),
            point_label="Москва",
            requested_lat=55.75,
            requested_lon=37.62,
        )
        figure, axes, _tracked = build_meteogram_figure(series)
        try:
            temperature_labels = [text.get_text() for text in axes[1].get_legend().get_texts()]
            self.assertIn("точка росы, среднее", temperature_labels)
            probability_axis = axes[3]._meteogram_probability_axis
            probability_labels = [line.get_label() for line in probability_axis.lines]
            self.assertTrue(all("/интервал" in label for label in probability_labels))
        finally:
            plt.close(figure)

    def test_partial_day_is_not_labelled_as_daily_total(self):
        payload = _deterministic_payload(12)
        payload["hourly"]["precipitation"] = [0.0] * len(payload["hourly"]["time"])
        payload["hourly"]["precipitation"][1] = 1.0
        series = parse_deterministic_payload(
            payload, source=source_for_id("gfs"), point_label="Москва",
            requested_lat=55.75, requested_lon=37.62,
        )
        figure, axes, _tracked = build_meteogram_figure(series)
        try:
            labels = [artist.get_text() for artist in axes[3]._meteogram_daily_labels]
            self.assertTrue(any("мм за 12 ч" in text for text in labels))
            self.assertFalse(any("мм/сут" in text for text in labels))
            self.assertIn("только по показанным часам", " ".join(item.get_text() for item in figure.texts))
        finally:
            plt.close(figure)

    def test_ensemble_daily_total_is_median_of_member_totals(self):
        payload = _ensemble_payload(48, members=3)
        count = len(payload["hourly"]["time"])
        for member in range(3):
            payload["hourly"][f"precipitation_member{member:02d}"] = [0.0] * count
            payload["hourly"][f"weather_code_member{member:02d}"] = [95.0] * count
        payload["hourly"]["precipitation_member00"][1] = 10.0
        payload["hourly"]["precipitation_member01"][2] = 10.0
        payload["hourly"]["precipitation_member02"][1] = 10.0
        payload["hourly"]["precipitation_member02"][2] = 10.0
        series = parse_ensemble_payload(
            payload, source=source_for_id("gefs"), point_label="Москва",
            requested_lat=55.75, requested_lon=37.62,
        )
        figure, axes, _tracked = build_meteogram_figure(series)
        try:
            labels = [artist.get_text() for artist in axes[3]._meteogram_daily_labels]
            self.assertTrue(any(text.startswith("10,0 мм/сут") for text in labels))
            self.assertFalse(any(text.startswith("20,0 мм/сут") for text in labels))
            self.assertFalse(any("гроза" in text for text in labels))
        finally:
            plt.close(figure)

    def test_overlap_resolver_hides_lower_priority(self):
        figure = plt.figure(figsize=(4, 2), dpi=100)
        high = figure.text(0.2, 0.5, "важная подпись", fontsize=12)
        low = figure.text(0.2, 0.5, "вторичная подпись", fontsize=12)
        _resolve_overlaps(figure, [(high, 100), (low, 10)])
        self.assertTrue(high.get_visible())
        self.assertFalse(low.get_visible())
        plt.close(figure)


    def test_overlap_resolver_treats_legend_as_obstacle(self):
        figure, axis = plt.subplots(figsize=(4, 2), dpi=100)
        axis.plot([0, 1], [0, 1], label="легенда")
        legend = axis.legend(loc="upper left")
        figure.canvas.draw()
        box = legend.get_window_extent(figure.canvas.get_renderer())
        x_fig, y_fig = figure.transFigure.inverted().transform((box.x0 + 2, box.y0 + 2))
        annotation = figure.text(x_fig, y_fig, "вторичная подпись", fontsize=12)
        _resolve_overlaps(figure, [(annotation, 10)])
        self.assertFalse(annotation.get_visible())
        plt.close(figure)




class MeteogramDiagnosticsTests(unittest.TestCase):
    def test_time_weighted_24h_mean_and_daily_extrema(self) -> None:
        start = datetime(2026, 8, 10, tzinfo=timezone.utc)
        times = [start + timedelta(hours=3 * index) for index in range(17)]
        values = np.arange(17, dtype=float)
        trend = rolling_time_mean(times, values)
        self.assertEqual(trend.shape, values.shape)
        self.assertTrue(np.isfinite(trend[4:-4]).all())
        extrema = daily_temperature_extrema(times, values)
        self.assertGreaterEqual(len(extrema), 2)
        self.assertEqual(extrema[0][1], 0)
        self.assertEqual(extrema[0][2], 7)

    def test_one_marker_is_selected_per_critical_episode(self) -> None:
        values = np.asarray([0.0, 6.0, 7.0, 1.0, 8.0, 9.0])
        mask = values >= 5.0
        self.assertEqual(critical_episode_indices(values, mask, mode="max"), [2, 5])

    def test_russian_daily_extrema_trends_and_critical_markers(self) -> None:
        payload = _deterministic_payload(72)
        count = len(payload["hourly"]["time"])
        payload["hourly"]["temperature_2m"] = [10.0] * count
        payload["hourly"]["temperature_2m"][2] = 36.0
        payload["hourly"]["temperature_2m"][10] = -22.0
        payload["hourly"]["relative_humidity_2m"][4] = 97.0
        payload["hourly"]["precipitation"][6] = 18.0
        payload["hourly"]["wind_speed_10m"][8] = 11.0
        payload["hourly"]["wind_gusts_10m"][8] = 16.0
        series = parse_deterministic_payload(
            payload, source=source_for_id("gfs"), point_label="Москва",
            requested_lat=55.75, requested_lon=37.62,
        )
        figure, axes, _tracked = build_meteogram_figure(series)
        try:
            temperature_axis = axes[1]
            labels = [artist.get_text() for artist in temperature_axis._meteogram_daily_temperature_labels]
            self.assertTrue(any(text.startswith("мин.") for text in labels))
            self.assertTrue(any(text.startswith("макс.") for text in labels))
            self.assertFalse(any(text.startswith(("min", "max")) for text in labels))
            self.assertGreaterEqual(np.isfinite(temperature_axis._meteogram_temperature_trend).sum(), 2)
            self.assertTrue(all(marker is not None for marker in temperature_axis._meteogram_temperature_critical_markers))
            self.assertIsNotNone(axes[2]._meteogram_humidity_critical_markers)
            self.assertIsNotNone(axes[3]._meteogram_precipitation_critical_markers)
            self.assertIsNotNone(axes[4]._meteogram_wind_critical_markers)
            self.assertIsNotNone(axes[4]._meteogram_gust_critical_markers)
            expected = (
                {"мин. за сутки", "макс. за сутки", "мороз ≤ −20 °C", "жара ≥ 35 °C"},
                {"влажность ≥ 95 %"},
                {"осадки ≥ 5 мм/ч"},
                {"ветер ≥ 10 м/с", "порывы ≥ 14 м/с"},
            )
            renderer = figure.canvas.get_renderer()
            for previous, axis, keys in zip(axes, axes[1:], expected):
                legend = axis.get_legend()
                self.assertTrue(keys.issubset({item.get_text() for item in legend.get_texts()}))
                box = legend.get_window_extent(renderer)
                self.assertLessEqual(box.x1, figure.bbox.x1)
                self.assertLessEqual(box.y1, previous.get_window_extent(renderer).y0)
                self.assertGreaterEqual(box.y0, axis.get_window_extent(renderer).y1)
            self.assertGreaterEqual(np.isfinite(axes[4]._meteogram_pressure_axis._meteogram_pressure_trend).sum(), 2)
            footer = " ".join(item.get_text() for item in figure.texts)
            self.assertIn("среднее за 24 ч", footer)
            self.assertIn("Красный ромб", footer)
        finally:
            plt.close(figure)

if __name__ == "__main__":
    unittest.main()
