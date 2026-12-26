import csv
from dataclasses import replace
from io import StringIO
import unittest
from threading import Event
from unittest.mock import patch

import numpy as np

from approach_matrix import _height_ranges, _pass, matrix_csv, matrix_summary, solve_matrix, unavailable
from approach_sectors import sector_geometry
from approach_settings import Settings
from approach_time import BITS, Layer, _check, _frame, _verify
from gfs_core import GfsProfileError, snap_to_gfs_grid
from tests.test_approach_time import START, column


class MatrixTests(unittest.TestCase):
    def setUp(self):
        self.prefs = Settings(radius=50, sector=12, start=750)
        self.g = list(sector_geometry(55, 37, 50))
        self.p = [column(snap_to_gfs_grid(g["lat"], g["lon"])) for g in self.g]

    def solve(self, **kwargs):
        return solve_matrix(self.g, {0: self.p, 3600: self.p}, START, replace(self.prefs, **kwargs))

    def test_origins_do_not_merge_and_focus_does_not_filter(self):
        rows = self.solve()
        self.assertEqual([(r["sector"], r["height"]) for r in rows],
                         [(s, h) for s in range(1, 13) for h in range(250, 5001, 250)])
        self.assertEqual(len([r for r in rows if r["selected"]]), 12)
        self.assertEqual([r for r in rows if r["focus"]], [rows[222]])
        for r in rows:
            self.assertEqual(r["status"], "clear")
            self.assertEqual(r["sector"], r["track"]["sector"][0])
            self.assertEqual(r["height"], r["track"]["height"][0])
        table = list(csv.DictReader(StringIO(matrix_csv(rows, START, self.prefs).decode("utf-8-sig")),
                                    delimiter=";"))
        self.assertEqual(len(table), 240)
        self.assertEqual(table[222]["start_agl_m"], "750")
        self.assertEqual(table[222]["duration_s"], "500.0")
        self.assertTrue(table[222]["arrival_utc"].startswith("2027-01-01"))

    def test_hazard_reasons_missing_and_kinematics(self):
        for col in self.p:
            for h in range(1, 21):
                col[h]["hazards"]["icing"] = True if h == 8 else None if h == 10 else False
                col[h]["temp_c"] = -26 if h == 3 else 1
        rows = self.solve()
        self.assertEqual([(rows[h-1]["status"], rows[h-1]["code"]) for h in (8, 10, 3)],
                         [("blocked", "icing"), ("unknown", "missing"), ("yellow", "temp")])
        self.assertEqual(rows[7]["km"], 40)
        self.assertEqual(rows[2]["first_code"], "temp")
        rows = self.solve(finish=1000, climb=0, descent=0)
        self.assertEqual(rows[0]["code"], "vertical")
        self.assertEqual(rows[19]["code"], "finish")
        self.assertEqual(rows[3]["status"], "clear")

    def test_ground_diagnostics_cannot_change_any_of_the_240_starts(self):
        for col in self.p:
            col[0]["ceiling_m"] = 80
            col[0]["hazards"]["fog"] = True
            col[0]["hazards"]["severe"] = True
        rows = self.solve()
        self.assertEqual(len(rows), 240)
        self.assertTrue(all(r["status"] == "clear" and not r["code"] for r in rows))
        self.assertTrue(all(r["track"]["fog"][-1] == 1 for r in rows))
        self.assertTrue(all(r["track"]["ceiling_m"][-1] == 80 for r in rows))
        self.assertTrue(all(r["track"]["severe"][-1] == 1 for r in rows))
        self.assertFalse({"fog", "mist", "blizzard", "ceiling", "severe"}.intersection(BITS))
        for col in self.p:
            col[8]["hazards"]["icing"] = True
        result = self.solve(start=2000, finish=2000)
        self.assertEqual((result[7]["status"], result[7]["code"]), ("blocked", "icing"))

    def test_summary_never_bridges_a_missing_height(self):
        self.assertEqual(_height_ranges([250, 500, 1000, 1500, 1750]), "250–500, 1000, 1500–1750")

    def test_interval_is_local_and_preserves_whole_path_causes(self):
        rows = unavailable(self.prefs, "Не хватает данных GFS")
        rows[222].update(status="blocked", code="cross", reason="боковой ветер, болтанка", km=0)
        summary = matrix_summary(rows, self.prefs)
        self.assertIn("№12 · 330° · вход 750 м", summary)
        self.assertIn("10–0 км от центра · Боковой ветер > 7 м/с", summary)
        self.assertIn("Путь не найден — 1 · нет оценки — 239", summary)
        rows[0].update(status="yellow", code="head", reason="встречный ветер, боковой ветер",
                       first_code="cross", km=30)
        table = list(csv.DictReader(StringIO(matrix_csv(rows, START, self.prefs).decode("utf-8-sig")),
                                    delimiter=";"))
        self.assertEqual((table[0]["code"], table[0]["interval_code"]), ("head", "cross"))
        self.assertIn("40–30 км от центра · Боковой ветер 4…7 м/с", table[0]["detail"])
        self.assertEqual(table[1]["detail"], "Не хватает данных GFS")
        self.assertEqual(table[222]["interval_inner_km"], "0")

    def test_unknown_time_never_becomes_a_weather_barrier(self):
        rows = unavailable(self.prefs, "Нет прогноза")
        self.assertTrue(all(r["track"] is None and r["status"] == "unknown" for r in rows))
        self.assertIn("Нет прогноза", matrix_summary(rows, self.prefs))
        cancel = Event()
        cancel.set()
        with self.assertRaises(GfsProfileError):
            solve_matrix(self.g, {0: self.p, 3600: self.p}, START, self.prefs, cancel)

    def test_reason_precedence_excludes_weaker_wind_when_icing_blocks(self):
        profile = column((55., 37.))
        profile[4]["hazards"]["icing"] = True
        profile[4].update(u=5, v=1)
        frame = _frame([profile], self.prefs)
        fields = {k: np.stack([v, v]) for k, v in frame.items()}
        masks = np.zeros(1, np.uint32)
        status = _check(fields, np.array([0, 3600]), np.zeros((1, 17), int), np.zeros((1, 17)),
                        np.array([0]), np.array([100]), np.array([4]), np.array([4]), self.prefs,
                        causes=masks)
        self.assertEqual((status[0], masks[0]), (3, BITS["icing"]))

    def test_pruned_yellow_requires_an_unrestricted_search(self):
        def yellow(*args, **kwargs):
            kwargs["report"]["pruned"].add(0)
            a = np.array([1])
            return Layer(a, a, a, a, a, a, a, origin=np.array([0])), False
        prepared = (np.zeros((36, 2)), None, None, None, None, None)
        with patch("approach_matrix._advance", side_effect=yellow):
            found, retry = _pass([0], prepared, [None, None], START, self.prefs, None, [{}, {}], 1, None)
        self.assertEqual((found, retry), ({}, [0]))

    def test_refine_short_terrain_transition_between_regular_samples(self):
        # The first two coarse samples straddle a change of nearest longitude node.
        # The rising profile still touches the lower layer for a short interval.
        cells = [column((0., 0.), 0), column((0., .25), 0.4)]
        cells[1][3]["hazards"]["icing"] = True
        frame = _frame(cells, self.prefs)
        fields = {k: np.stack([v, v]) for k, v in frame.items()}
        lookup = np.full((721, 1440), -1)
        lookup[360, :2] = [0, 1]
        tr = dict(lon=np.array([.1249, .2249]), lat=np.array([0., 0.]), height=np.array([1000, 1250]),
                  elapsed=np.array([0., 110.]), angle_index=np.array([1, 1]), km=np.array([10, 0]),
                  severity=np.array([0, 0]))
        masks = np.zeros(1, np.uint32)
        self.assertEqual(_verify(tr, lookup, fields, np.array([0, 3600]), self.prefs, [{}, {}], causes=masks), 0)
        self.assertEqual(masks[0], BITS["icing"])
