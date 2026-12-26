import csv
from dataclasses import replace
from datetime import datetime, timezone
from io import StringIO
from threading import Event
import unittest
from unittest.mock import patch

import numpy as np

from approach_data import HEIGHTS
from approach_sectors import sector_geometry
from approach_settings import HAZARDS, Settings
from approach_time import (_advance, _brackets, _check, _frame, Layer, forecast_window,
                           solve, timed_product, time_csv)
from gfs_core import GfsProfileError, snap_to_gfs_grid

START = datetime(2026, 12, 31, 23, 55, tzinfo=timezone.utc)


def column(node, terrain=100):
    return [dict(grid_lat=node[0], grid_lon=node[1], u=0., v=0., temp_c=2., terrain_m=terrain,
                 ceiling_m=550 if i == 0 else np.inf, cloud_pct=40, lwc_gm3=.01, icing_index=0.,
                 hazards=dict.fromkeys(HAZARDS, False)) for i in range(len(HEIGHTS))]


class TimeTests(unittest.TestCase):
    def setUp(self):
        self.prefs = Settings(radius=50, sector=1, start=1500, finish=1000)
        self.geometry = list(sector_geometry(55., 37., 50))
        self.profiles = [column(snap_to_gfs_grid(p["lat"], p["lon"])) for p in self.geometry]
        self.future = [column(snap_to_gfs_grid(p["lat"], p["lon"])) for p in self.geometry]

    def solve(self, **kwargs):
        return solve(self.geometry, {0: self.profiles, 3600: self.future}, START, replace(self.prefs, **kwargs))

    def test_settings_and_exact_time_brackets(self):
        prefs = Settings().edit("speed=220 sector=12 climb=3,5 descent=2 start=250 finish=3500 timed=off")
        self.assertEqual(Settings().edit(prefs.parameters()), prefs)
        for arg in ("speed=0", "speed=1001", "sector=13", "climb=nan", "descent=-1",
                    "finish=260", "start=5250", "timed=0"):
            with self.assertRaises(ValueError):
                prefs.edit(arg)
        self.assertEqual(forecast_window(24, 300, 360), [24, 25])
        self.assertEqual(forecast_window(119, 300, 200), [119, 120, 123])
        self.assertEqual(forecast_window(384, 300, 360), [384])
        lo, hi, w = _brackets(np.array([0, 3600, 14400]), np.array([0, 3600, 9000]))
        np.testing.assert_equal((lo, hi, w), [[0, 1, 1], [0, 1, 2], [0, 0, .5]])

    def test_ground_speed_climb_and_utc_rollover(self):
        for col in self.future:
            for row in col:
                row["cloud_pct"] = 76
        tr, _ = self.solve()
        self.assertEqual((tr["height"][0], tr["height"][-1]), (1500, 1000))
        self.assertAlmostEqual(tr["elapsed"][-1], 500)
        self.assertAlmostEqual(tr["cloud_pct"][-1, 3], 45)
        rows = list(csv.DictReader(StringIO(time_csv(tr).decode("utf-8-sig")), delimiter=";"))
        self.assertEqual(len(rows), 120)
        self.assertTrue(rows[-1]["utc"].startswith("2027-01-01T00:03:20"))
        self.assertIsNone(self.solve(descent=1)[0])
        self.assertIsNone(self.solve(start=500, finish=1000, climb=1)[0])
        self.assertIsNotNone(self.solve(start=500, finish=1000, climb=1.5, speed=180)[0])

    def test_icing_in_following_time_cannot_be_averaged_away(self):
        for col in self.future:
            col[4]["hazards"]["icing"] = True
        self.assertIsNone(self.solve()[0])
        tr, _ = self.solve(disabled=("icing",))
        self.assertEqual(tr["icing"][0, 3], 0)
        self.assertEqual(tr["icing"][-1, 3], 1)
        for col in self.future:
            col[4]["hazards"]["icing"] = None
        self.assertIsNone(self.solve()[0])

    def test_surface_conditions_are_context_even_on_last_segment_at_2000m(self):
        for ceiling, flag in ((277, None), (120, None), (None, None),
                              (550, "fog"), (550, "mist"), (550, "blizzard")):
            with self.subTest(ceiling=ceiling, flag=flag):
                for col in self.future:
                    col[0]["ceiling_m"] = ceiling
                    for key in ("fog", "mist", "blizzard"):
                        col[0]["hazards"][key] = key == flag
                tr, _ = self.solve(start=2000, finish=2000, climb=0, descent=0)
                self.assertEqual(tr["height"].tolist(), [2000]*6)
                self.assertEqual(tr["severity"].tolist(), [0]*6)
                if ceiling is None:
                    self.assertTrue(np.isnan(tr["ceiling_m"][-1]))
                else:
                    self.assertEqual(tr["ceiling_m"][-1], ceiling)
                if flag:
                    self.assertEqual(tr[flag][-1], 1)

    def test_column_hazards_still_apply_and_ground_only_has_no_track(self):
        for col in self.future:
            col[0]["hazards"]["cb"] = True
        self.assertIsNone(self.solve(disabled=("ceiling",))[0])
        disabled = ("icing", "turbulence", "head", "temp", "cross", "cb", "thunder", "severe", "showers")
        self.assertIn("приземные", self.solve(disabled=disabled)[1])

    def test_terrain_and_missing_nodes(self):
        for col in self.profiles:
            for row in col:
                row["terrain_m"] = None
        self.assertIn("пробелы", self.solve()[1])
        for col in self.profiles:
            for row in col:
                row["terrain_m"] = 2000 if row["grid_lat"] == 55 else 0
        self.assertIsNone(self.solve()[0])

    def test_wrap_from_last_to_first_sector_and_intermediate_hazard(self):
        frame = _frame([column((55, 37)), column((55, 37.25))], self.prefs)
        fields = {k: np.stack([v, v]) for k, v in frame.items()}
        fields["risk"][:, 1, :] = 3
        layer = Layer(np.array([35]), np.array([6]), np.zeros(1), np.zeros(1), np.zeros(1))
        ids = np.zeros((36, 3, 17), int)
        ids[:, :2, 4] = 1
        edges = (np.full((36, 3), 10000.), ids, np.zeros_like(ids))
        result, _ = _advance(layer, 4, edges, fields, np.array([0, 3600]), self.prefs, {})
        self.assertEqual(set(result.angle), {0})
        ids[35, 2, 9] = -1
        result, unknown = _advance(layer, 4, edges, fields, np.array([0, 3600]), self.prefs, {})
        self.assertTrue(unknown)
        self.assertFalse(result.angle.size)

    def test_dense_verification_rejects_hidden_barrier_and_retries(self):
        # Inject an unrecognised strong signal at the very first dense check.
        calls = []
        def verify(*args):
            risk = _check(*args)
            if args[2].shape[1] >= 513:
                calls.append(args[2].shape[1])
                if len(calls) == 1:
                    risk[0] = 3
            return risk
        with patch("approach_time._check", side_effect=verify):
            result, _ = self.solve()
        self.assertIsNotNone(result)
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(n >= 513 for n in calls))

    def test_final_lead_delivers_static_maps_instead_of_empty_matrix(self):
        from approach_product import build_approach
        with patch("approach_product.operator_settings", return_value=replace(self.prefs, timed=True)), \
                patch("approach_data.fetch_approach", return_value=(START, self.profiles)), \
                patch("approach_render.render_approach", return_value=(b"map", b"sections")), \
                patch("approach_viewer.viewer_html", return_value=b"html"), \
                patch("approach_matrix_render.render_matrix") as render:
            result = build_approach(55, 37, 384, "Москва", "max", "42")
        render.assert_not_called()
        self.assertIn("После +384", result.summary)
        self.assertEqual((result.map_png, result.sections_png), (b"map", b"sections"))
        self.assertTrue(result.csv_bytes and result.bundle)
        self.assertFalse(result.matrix_png or result.matrix_csv)

    def test_missing_forecast_and_cancel_do_not_create_frozen_line(self):
        with patch("approach_time.fetch_approach", side_effect=GfsProfileError("no")) as get:
            args = self.geometry, self.profiles, START
            self.assertIsNone(timed_product(*args, 384, self.prefs, None, None)[0])
            get.assert_not_called()
            self.assertIsNone(timed_product(*args, 24, self.prefs, None, None)[0])
            self.assertEqual(get.call_args.args[1], 25)
            self.assertEqual(get.call_args.kwargs["run"].cycle, "23")
        cancel = Event()
        cancel.set()
        with self.assertRaises(GfsProfileError):
            solve(self.geometry, {0: self.profiles, 3600: self.future}, START, self.prefs, cancel)
