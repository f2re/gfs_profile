import csv
from datetime import datetime, timezone
import io
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from approach_product import (classify, diagnose, export_csv, radial_geometry,
                              wind_components)
from approach_settings import HAZARDS, Settings, operator_settings, settings_text
from gfs_core import GfsProfileError


class ApproachTests(unittest.TestCase):
    calm = dict(head=0, cross=0, ceiling=1000, temp=5)
    clear = dict.fromkeys(HAZARDS, False)

    def test_operator_ranges_include_both_ends(self):
        for key, limits in (("head", (10, 15)), ("cross", (4, 7)),
                            ("ceiling", (200, 400)), ("temp", (-35, -25))):
            low, high = limits
            colors = [classify({**self.calm, key: value}, self.clear, Settings())[0]
                      for value in (low-.01, low, high-.01, high, high+.01)]
            expected = ["red", "yellow", "yellow", "yellow", "green"]
            self.assertEqual(colors, expected if key in ("head", "cross") else expected[::-1], key)

    def test_one_hazard_wins_over_yellow_and_missing_is_not_clear(self):
        for code, label in HAZARDS.items():
            signal = dict(self.clear, **{code: True})
            self.assertEqual(classify(dict(self.calm, head=11), signal, Settings())[:2],
                             ("green", (label, "встречный")))
            self.assertEqual(classify(self.calm, signal, Settings(disabled=(code,)))[0], "red")
            signal[code] = None
            self.assertEqual(classify(self.calm, signal, Settings()), ("gray", (), (label,)))
            self.assertEqual(classify(dict(self.calm, cross=8), signal, Settings()),
                             ("green", ("боковой",), (label,)))
        self.assertEqual(classify(dict(self.calm, temp=math.nan), self.clear, Settings())[0], "gray")
        self.assertEqual(classify(dict(self.calm, ceiling=math.inf), self.clear, Settings())[0], "red")

    def test_geodesic_back_bearing_and_meteorological_components(self):
        points = list(radial_geometry(55.75, 37.62, 300))
        self.assertEqual(len(points), 372)
        self.assertEqual([p["azimuth"] for p in points[::31]], list(range(0, 360, 30)))
        self.assertAlmostEqual(points[30]["lat"], 58.444, delta=.01)
        self.assertEqual(points[30]["course_deg"], 180)
        self.assertAlmostEqual(points[4*31-1]["course_deg"], 274, delta=.15)
        self.assertEqual(wind_components(3, 12, 180), (12, 3))
        self.assertEqual(wind_components(3, 12, 0), (-12, 3))
        self.assertEqual(wind_components(15, 7, 270), (15, 7))
        self.assertEqual(wind_components(None, 5, 270), (None, None))

    def test_preferences_survive_reopening_and_invalid_edit_is_atomic(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                os.environ, MESSENGER_PREFERENCES_DB=str(Path(folder) / "shared.sqlite3")):
            prefs = operator_settings("max", 7, "radius=130 head=11:18,5 mist=off temp=−31:−20")
            self.assertEqual(operator_settings("max", "7"), prefs)
            self.assertEqual(prefs.head, (11, 18.5))
            self.assertEqual(prefs.temp, (-31, -20))
            self.assertEqual(operator_settings("telegram", "7"), Settings())
            self.assertEqual(operator_settings("max", "8"), Settings())
            for invalid in ("radius=301", "head=nan:11", "cross=7:7", "temp=-30:inf",
                            "radius=200 typo=on", "icing=2", "radius=0"):
                self.assertIn("не сохранены", settings_text("max", 7, invalid))
                self.assertEqual(operator_settings("max", 7), prefs)
            self.assertEqual(operator_settings("max", 7, "mist=on").disabled, ())
            self.assertEqual(operator_settings("max", 7, "reset"), Settings())

    def test_surface_signals_stay_on_surface_even_if_fields_are_broadcast(self):
        sample = dict(u=0, v=0, temp_c=2, ceiling_m=120, hazards=dict(self.clear, fog=True))
        ground, upper = diagnose([dict(course_deg=0)], [[sample, sample]], [10, 2000], Settings())
        self.assertEqual(ground["reasons"], ("ВНГО", "туман"))
        self.assertEqual((upper["color"], upper["reasons"], upper["missing"]), ("red", (), ()))

    def test_ground_only_selection_excludes_upper_levels_from_aggregation(self):
        geometry = list(radial_geometry(55, 37, 50))
        s = dict(u=3, v=12, temp_c=-3, ceiling_m=400, hazards=self.clear)
        profiles = [[s, dict(s, ceiling_m=math.inf)] for _ in geometry]
        prefs = Settings(disabled=("head", "cross", "ceiling", "temp", "icing", "turbulence"))
        rows = diagnose(geometry, profiles, [10, 250], prefs)
        self.assertEqual([r["color"] for r in rows[:2]], ["red", "na"])

    def test_csv_preserves_local_course_missing_and_utc_rollover(self):
        geometry = list(radial_geometry(55, 37, 50))
        sample = dict(u=3, v=12, temp_c=-3, ceiling_m=400, hazards=self.clear)
        profiles = [[sample, dict(sample, temp_c=None, ceiling_m=math.inf)] for p in geometry]
        rows = diagnose(geometry, profiles, [10, 250], Settings())
        time = datetime(2026, 12, 31, 18, tzinfo=timezone.utc)
        data = export_csv(rows, time, 12, Settings(), "NOAA")
        items = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig")), delimiter=";"))
        self.assertEqual(len(items), 144)
        self.assertEqual(items[1]["missing"], "холод")
        self.assertEqual(items[1]["fog"], "NA")
        self.assertEqual(items[1]["temp_c"], "")
        self.assertEqual(items[0]["valid_utc"], "2027-01-01T06:00:00+00:00")
        self.assertEqual(items[0]["reasons"], "встречный, ВНГО")
        with self.assertRaises(GfsProfileError):
            diagnose(geometry, profiles[:-1], [10, 250], Settings())
