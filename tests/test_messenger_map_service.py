from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import numpy as np

from geocode import GeoPoint
from gfs_core import GfsRun, GfsProfileError
from messenger.map_service import (
    auto_map_step,
    build_map_product_result,
    normalize_map_params,
    parse_map_input,
    map_repeat_command,
)
from messenger.profile_service import cleanup_product_result


class MapServiceTests(unittest.TestCase):
    def test_default_is_48_hour_animation(self) -> None:
        parsed = parse_map_input("Москва")
        self.assertEqual(parsed.location_query, "Москва")
        self.assertEqual((parsed.lead_from, parsed.lead_to, parsed.step, parsed.mode), (0, 48, 3, "gif"))
        self.assertEqual(parsed.basemap, "places")
        self.assertEqual(parsed.radius_km, 500)

    def test_regional_radius_is_preserved_in_parser_and_repeat(self):
        point = GeoPoint(55.75, 37.62, "Москва", "test")
        run = GfsRun("20261211", "00")
        for radius in (50, 100, 250, 500, 750, 1000, 125.5):
            with self.subTest(radius=radius):
                parsed = parse_map_input(f"Москва +24 radius={radius}")
                self.assertEqual(parsed.radius_km, radius)
                self.assertEqual(parsed.location_query, "Москва")
                command = map_repeat_command(point, run, {"radius": radius, "mode": "single", "from": 24})
                repeated = parse_map_input(command.split(" ", 1)[1])
                self.assertEqual(repeated.radius_km, radius)

    def test_malformed_radius_is_an_error_instead_of_part_of_city(self):
        for value in ("10000", "1001", "-1", "nan", "inf", "True", "500km", "0", ""):
            with self.subTest(value=value), self.assertRaises(GfsProfileError):
                parse_map_input(f"Москва radius={value}")
        with self.assertRaises(GfsProfileError):
            parse_map_input("Москва radius=500 radius=1000")
        with self.assertRaises(GfsProfileError):
            normalize_map_params({"radius": True})

    def test_too_large_geographic_subset_fails_before_network_work(self):
        selector_calls = []
        with self.assertRaisesRegex(GfsProfileError, "велика"):
            build_map_product_result(GeoPoint(75, 20, "Точка", "test"), radius_km=1000,
                                     run_selector=lambda lead: selector_calls.append(lead))
        self.assertEqual(selector_calls, [])

    def test_explicit_lead_is_single_map(self) -> None:
        parsed = parse_map_input("Москва +24")
        self.assertEqual((parsed.lead_from, parsed.lead_to, parsed.mode), (24, 24, "single"))

    def test_long_animation_step_is_adjusted_to_frame_limit(self) -> None:
        self.assertEqual(auto_map_step(0, 96, 3, "gif"), 6)
        params = normalize_map_params({"from": 0, "to": 96, "step": 3, "mode": "gif"})
        self.assertEqual(params["step"], 6)

    def test_builder_selects_run_for_max_lead_and_returns_animation(self) -> None:
        point = GeoPoint(55.75, 37.62, "Москва", "test")
        run = GfsRun("20260905", "00")
        selected = []
        frame = {
            "run": run,
            "lead_hour": 0,
            "point": point,
            "radius_km": 100,
            "missing": set(),
            "lat": np.array([[55.75, 55.75], [55.5, 55.5]]),
            "lon": np.array([[37.5, 37.75], [37.5, 37.75]]),
            "dist": np.array([[8., 10.], [30., 32.]]),
            "mask": np.ones((2, 2), dtype=bool),
            "precip_rate_mmh": np.zeros((2, 2)),
        }
        with tempfile.TemporaryDirectory() as tmp:
            mp4 = Path(tmp) / "map.mp4"
            def selector(lead):
                selected.append(lead); return run
            def frames(*args, **kwargs):
                return [dict(frame, lead_hour=lead, valid_time=run.run_datetime_utc+timedelta(hours=lead))
                        for lead in range(0, 49, 3)]
            def video(*args, **kwargs):
                mp4.write_bytes(b"mp4"); return mp4
            with (
                patch("messenger.map_service.build_composite_map_frames", side_effect=frames),
                patch("messenger.map_service.write_composite_map_mp4", side_effect=video),
            ):
                result = build_map_product_result(point, 0, 48, 3, "gif", 100, "places", None, run_selector=selector)
            self.assertEqual(selected, [48])
            self.assertEqual(result.product, "map")
            self.assertEqual(result.metadata["frame_count"], 17)
            self.assertEqual(result.attachments[0].kind, "animation")
            self.assertEqual(result.attachments[0].mime_type, "video/mp4")
            self.assertIn("GFS data", result.summary)
            self.assertIn("Первый сигнал у точки", result.summary)
            self.assertIn("55.7500, 37.5000", result.summary)
            self.assertEqual(result.metadata["signal_timing_at_point"]["rows"][0]["status"], "not_detected")
            self.assertIn("run=20260905/00", result.repeat_command)
            cleanup_product_result(result)
            self.assertFalse(mp4.exists())


if __name__ == "__main__":
    unittest.main()
