from __future__ import annotations

import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from threading import Event
from types import SimpleNamespace

from geocode import GeoPoint
from gfs_core import GfsProfileError, GfsRun
from messenger.contracts import ProgressEvent
from messenger.profile_service import cleanup_product_result
from messenger.route_map_service import (
    build_route_map_product_result, cleanup_route_map_result, parse_route_map_input, route_map_repeat_command,
)
from route_weather_config import normalize_route_map_params


class RouteMapServiceTests(unittest.TestCase):
    def setUp(self):
        self.origin = GeoPoint(55.75, 37.62, "Москва", "test")
        self.destination = GeoPoint(54.19, 37.62, "Тула", "test")

    def test_direct_request_and_repeat_preserve_all_parameters_and_actual_run(self):
        parsed = parse_route_map_input(
            "Москва -> Тула from=120 to=144 step=3 layer=icing level=700 "
            "corridor=75 context=750 wind=17.5 wind_field=gust run=20261210/06")
        self.assertEqual(parsed.origin_query, "Москва")
        self.assertEqual(parsed.destination_query, "Тула")
        self.assertEqual(parsed.run, GfsRun("20261210", "06"))
        self.assertEqual((parsed.params["context"], parsed.params["corridor"]), (750, 75))
        command = route_map_repeat_command(self.origin, self.destination, parsed.params, parsed.run)
        repeated = parse_route_map_input(command.split(" ", 1)[1])
        self.assertEqual(repeated.params, parsed.params)
        self.assertEqual(repeated.run, parsed.run)
        self.assertEqual(repeated.origin_query, "55.7500 37.6200")

    def test_one_lead_defaults_to_single_map(self):
        parsed = parse_route_map_input("55.75 37.62 → 54.19 37.62 +384 layer=wind")
        self.assertEqual((parsed.params["from"], parsed.params["to"], parsed.params["mode"]),
                         (384, 384, "single"))
        self.assertEqual(parsed.params["context"], 500)

    def test_invalid_parameters_are_rejected_before_geocoding(self):
        inputs = (
            "Москва Тула", "Москва -> Тула +24 from=24", "Москва -> Тула +24 +48",
            "Москва -> Тула from=24 from=48", "Москва -> Тула speed=300",
            "Москва -> Тула run=20261310/06", "Москва -> Тула run=20261210/03",
            "Москва -> Тула wind=nan", "Москва -> Тула from=120 to=124 step=1",
            "Москва -> Тула context=0", "Москва -> Тула context=350",
            "Москва -> Тула context=1001", "Москва -> Тула context=500 context=750",
        )
        for value in inputs:
            with self.subTest(value=value), self.assertRaises((ValueError, GfsProfileError)):
                parse_route_map_input(value)

    def test_common_product_adapts_progress_and_keeps_actual_run_and_outputs(self):
        requested_run = GfsRun("20261210", "06")
        actual_run = GfsRun("20261210", "00")
        params = normalize_route_map_params({"layer": "all", "from": 24, "to": 27, "wind_field": "gust", "context": 1000})
        seen, progress = [], []
        cancel = Event()
        with tempfile.TemporaryDirectory() as directory:
            paths = [Path(directory) / name for name in ("overview.png", "wind.mp4", "player.html", "layers.zip")]
            for path in paths:
                path.write_bytes(b"test")

            def builder(origin, destination, value, **kwargs):
                seen.append((origin, destination, value, kwargs["run"], kwargs["cancel_event"]))
                kwargs["progress_callback"]({"stage": "download", "message": "Загружаю данные", "index": 1, "total": 2})
                return SimpleNamespace(run=actual_run, request=value, bbox=(37, 38, 54, 56), distance_km=175,
                    frames=[SimpleNamespace(valid_time_utc=actual_run.run_datetime_utc + timedelta(hours=lead),
                            lat=[[55., 55.], [54., 54.]], fields={}, corridor_mask=[[True, True], [True, True]])
                            for lead in (24, 27)])

            def render(data, **kwargs):
                kwargs["progress_callback"]({"stage": "render", "message": "Формирую анимацию", "current": 2, "total": 2})
                return list(zip(("image", "animation", "file", "file"), paths,
                                ("image/png", "video/mp4", "text/html", "application/zip")))

            result = build_route_map_product_result(self.origin, self.destination, params, requested_run,
                data_builder=builder, renderer=render, progress_callback=progress.append, cancel_event=cancel)
            self.assertEqual(seen[0][3:], (requested_run, cancel))
            self.assertIsInstance(progress[0], ProgressEvent)
            self.assertEqual((progress[0].current, progress[0].total), (1, 2))
            self.assertEqual(progress[1].current, 2)
            self.assertEqual(result.metadata["run_cycle"], "00")
            self.assertIn("11.12.2026 00:00", result.summary)
            self.assertIn("Порывы у земли от 15 м/с", result.summary)
            self.assertIn("шаг до 3 ч", result.summary)
            self.assertIn("Охват карты — 1000 км вокруг маршрута", result.summary)
            self.assertIn("Коридор оценки — по 50 км с каждой стороны", result.summary)
            self.assertIn("GFS 0,25° • модель, не наблюдение", result.summary)
            self.assertIn("run=20261210/00", result.repeat_command)
            self.assertIn("context=1000", result.repeat_command)
            self.assertEqual([a.kind for a in result.attachments], ["image", "animation", "file", "file"])
            cleanup_product_result(result)
            self.assertTrue(all(not path.exists() for path in paths))

    def test_cancel_after_render_removes_all_outputs(self):
        cancel = Event()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "map.png"
            path.write_bytes(b"test")

            def render(data, **kwargs):
                cancel.set()
                return [("image", path, "image/png")]

            with self.assertRaisesRegex(ValueError, "остановлен"):
                build_route_map_product_result(self.origin, self.destination,
                    data_builder=lambda *_args, **_kwargs: object(), renderer=render, cancel_event=cancel)
            self.assertFalse(path.exists())

    def test_cleanup_removes_private_empty_directory_and_preserves_callers_files(self):
        with tempfile.TemporaryDirectory() as directory:
            parent=Path(directory)
            private=parent/'route_test_owned'
            private.mkdir()
            artifact=private/'map.png'
            artifact.write_bytes(b'test')
            unrelated=parent/'keep.txt'
            unrelated.write_text('keep')
            result=SimpleNamespace(attachments=[SimpleNamespace(path=artifact)])
            cleanup_route_map_result(result)
            self.assertFalse(private.exists())
            self.assertEqual(unrelated.read_text(),'keep')


if __name__ == "__main__":
    unittest.main()
