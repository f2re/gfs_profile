"""The value on a diagnostic must come from the transition that caused it."""
import csv
from io import StringIO
import unittest

import numpy as np

from approach_matrix import detail, matrix_csv, solve_matrix, _sample_for
from approach_sectors import sector_geometry
from approach_settings import Settings
from approach_time import BITS, _check, _frame
from gfs_core import snap_to_gfs_grid
from tests.test_approach_time import START, column


class EvidenceTests(unittest.TestCase):
    prefs = Settings(radius=50)

    def segment(self, before, after, end=8):
        a, b = [_frame([col], self.prefs) for col in (before, after)]
        fields = {k: np.stack([a[k], b[k]]) for k in a}
        masks = np.zeros(1, np.uint32)
        evidence = [{}]
        status = _check(fields, np.array([0, 3600]), np.zeros((1, 17), int),
                        np.array([0.]), np.array([0.]), np.array([100.]),
                        np.array([8]), np.array([end]), self.prefs, causes=masks, evidence=evidence)
        return status[0], masks[0], evidence[0]

    def test_projected_wind_at_threshold_and_above(self):
        for speed, status in [(7., 1), (9., 3)]:
            col = column((55., 37.))
            col[8].update(u=speed, v=-2.)
            actual, mask, evidence = self.segment(col, col)
            self.assertEqual((actual, mask), (status, BITS["cross"]))
            sample = evidence["cross"]
            self.assertEqual((sample["height"], sample["value"]), (2000, speed))
            self.assertAlmostEqual(sample["direction"], 360-np.degrees(np.arctan2(speed, 2)))
            self.assertAlmostEqual(sample["speed"], np.hypot(speed, 2))
            row = dict(status="yellow" if status == 1 else "blocked", code="cross", km=40, sample=sample)
            self.assertIn("4…7 м/с" if status == 1 else "9 м/с · порог 7 м/с", detail(row, self.prefs))

    def test_categorical_corner_and_minimum_temperature(self):
        a, b = column((55., 37.)), column((55., 37.))
        b[8]["hazards"]["icing"] = True
        b[8].update(icing_index=32, temp_c=-10)
        a[8]["icing_index"] = 80  # no gate at the first time
        status, mask, record = self.segment(a, b)
        self.assertEqual((status, mask), (3, BITS["icing"]))
        self.assertEqual(record["icing"]["value"], 32.)
        self.assertEqual(record["icing"]["temp_c"], -10.)
        b[8]["hazards"]["icing"] = False
        b[8]["temp_c"] = -42
        status, mask, record = self.segment(a, b)
        self.assertEqual((status, mask), (3, BITS["temp"]))
        self.assertEqual(_sample_for("temp", [record, {"temp": {"value": -35}}])["value"], -42.)

    def test_missing_and_kinematic_limits_do_not_inherit_weather(self):
        col = column((55., 37.))
        col[8]["hazards"]["icing"] = None
        self.assertEqual(self.segment(col, col), (2, BITS["missing"], {}))
        status, mask, record = self.segment(col, col, end=5)
        self.assertEqual((status, mask), (3, BITS["vertical"]))
        self.assertEqual(record, {"vertical": dict(value=-7.5, height=2000)})

    def test_all_240_rows_have_the_correct_interval_and_units(self):
        geometry = list(sector_geometry(55, 37, 50))
        profiles = [column(snap_to_gfs_grid(g["lat"], g["lon"])) for g in geometry]
        for col in profiles:
            for i, level in enumerate(col[1:], 1):
                level["temp_c"] = -26
                if i == 8:
                    level["hazards"]["turbulence"] = True
                    level.update(turbulence_score=3, shear_ms_km=22.5)
        rows = solve_matrix(geometry, {0: profiles, 3600: profiles}, START, self.prefs)
        data = matrix_csv(rows, START, self.prefs).decode("utf-8-sig")
        table = list(csv.DictReader(StringIO(data), delimiter=";"))
        self.assertEqual(len(table), 240)
        for row in table:
            self.assertEqual((row["interval_outer_km"], row["interval_inner_km"]), ("50", "40"))
            if row["start_agl_m"] == "2000":
                self.assertEqual(row["interval_code"], "turbulence")
                self.assertIn("1750–2000 м", row["detail"])
                self.assertIn("22,5 м/с", row["detail"])
                self.assertGreater(int(row["affected_transitions"]), 0)
            else:
                self.assertEqual(float(row["interval_value"]), -26.)
                self.assertIn("Первый жёлтый", row["detail"])
                self.assertIn("°C", row["detail"])
