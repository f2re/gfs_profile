"""Analytical cases for approach diagnostics and the offline sounding check."""
import csv
from io import StringIO
import math
import unittest

import numpy as np

from approach_data import HEIGHTS, _column, _surface
from approach_matrix import solve_matrix
from approach_product import RANK, export_csv, wind_components, wind_components_array
from approach_sectors import evaluate_sectors, sector_geometry
from approach_settings import HAZARDS, LIMITS, Settings
from approach_time import BITS, _frame, solve, time_csv
from gfs_core import snap_to_gfs_grid
from icing_config import ICING_LEVELS_HPA
from tests.test_approach_time import START, column
from tools.verify_approach_igra import levels, match, summary


def profile():
    """Linear slab with exact 250/500 m samples, no extrapolation at either test level."""
    z = np.arange(1, 1+len(ICING_LEVELS_HPA)) * 250.
    return dict(gh=z, orog=0, sp=101000, u=0*z, v=0*z, u10=0, v10=0,
                t=0*z+261.15, t2m=261.15, tcc=0*z+100, clwmr=0*z+.0002,
                water_RH_pct=0*z+95, cloud_lwc_gm3=0*z+.2, upward_velocity_ms=0*z+.05,
                r2=50, ceiling=3000, vis=10000, prate=0, cpr=0, cfrzr=0, csnow=0,
                gust=0, cape=0, cin=0, conv=0)


def at_height(fields, i):
    return _column((60., 30.), fields)[i]


class IndependentDiagnostics(unittest.TestCase):
    def test_components_from_relative_wind_direction(self):
        # Input from a meteorological bearing. Independent reference uses only
        # the angular difference, not a dot product with Cartesian components.
        for direction in range(0, 360, 15):
            angle = math.radians(direction)
            u, v = -14*math.sin(angle), -14*math.cos(angle)
            courses = np.arange(0, 360, 10)
            relative = np.radians(direction-courses)
            expected = 14*np.cos(relative), 14*np.abs(np.sin(relative))
            np.testing.assert_allclose(wind_components_array(u, v, courses), expected, atol=1e-9, rtol=0)
            for i, course in enumerate(courses):
                head, cross = wind_components(u, v, course)
                self.assertAlmostEqual(head, expected[0][i], places=9)
                self.assertAlmostEqual(cross, expected[1][i], places=9)

    def test_turbulence_layer_with_prescribed_richardson_number(self):
        for shear, ri, score in ((9.999, .1, 1), (10, .499, 2), (10, .501, 1),
                                 (15, .249, 3), (15, .251, 2), (15, 1.1, 2), (0, 0, 0)):
            with self.subTest(shear=shear, ri=ri):
                f = profile()
                # Prescribe Ri by solving for the upper potential temperature.
                ratio = ri * (shear/1000)**2 * 250 / (2*9.80665)
                theta = f["t"][0] * (1+ratio)/(1-ratio)
                f["t"][1] = theta * (.975**.2854)
                f["v"][1] = -shear/4
                row = at_height(f, 2)
                self.assertAlmostEqual(row["shear_ms_km"], shear)
                self.assertEqual(row["turbulence_score"], score)
                self.assertEqual(row["hazards"]["turbulence"], score >= 2)
        f["t"][1] = np.nan
        self.assertIsNone(at_height(f, 2)["hazards"]["turbulence"])

    def test_icing_exact_reference_and_same_level_gates(self):
        f = profile()
        # -12 C, RH 95%, 0.2 g/kg, +0.05 m/s -> memberships (1, 1, 0.5, 1).
        self.assertAlmostEqual(at_height(f, 1)["icing_index"], 77.5)
        for field, value, flag in (("cloud_lwc_gm3", .001, True), ("cloud_lwc_gm3", .000999, False),
                                    ("tcc", 0., False), ("t", 273.15, False), ("t", 245.15, False),
                                    ("t", 245.151, True),
                                    ("tcc", np.nan, None), ("upward_velocity_ms", np.nan, None)):
            with self.subTest(field=field, value=value):
                f = profile()
                f[field][0] = value
                self.assertIs(at_height(f, 1)["hazards"]["icing"], flag)
                self.assertTrue(at_height(f, 2)["hazards"]["icing"])

    def test_convective_thresholds_and_missing_values(self):
        f = profile()
        f.update(cape=1000, cin=-99, conv=30, cpr=1.5/3600, prate=1.5/3600)
        for changes, cb, thunder, showers in (
            ({}, True, True, True), (dict(cin=-100), True, False, True),
            (dict(cin=-200), False, False, True), (dict(cape=499), False, False, True),
            (dict(conv=0), False, False, True), (dict(cpr=.1/3600), False, False, True),
            (dict(cpr=.099/3600), False, False, False), (dict(cpr=np.nan), None, None, None),
        ):
            with self.subTest(changes=changes):
                hazards = _surface(dict(f, **changes))
                self.assertEqual(tuple(hazards[k] for k in ("cb", "thunder", "showers")), (cb, thunder, showers))
        # Column restriction is a policy, not evidence of cloud at that height.
        fields = _frame([_column((60., 30.), f)], Settings())
        self.assertTrue(fields["cause"][0, 7] & BITS["thunder"])


class SevereSurfaceTests(unittest.TestCase):
    def setUp(self):
        self.geometry = list(sector_geometry(55, 37, 50))
        self.profiles = [column(snap_to_gfs_grid(g["lat"], g["lon"])) for g in self.geometry]

    def test_severe_is_visible_at_surface_and_preserved_in_track_context(self):
        prefs = Settings(radius=50, height=2000, sector=1, start=2000, finish=2000)
        self.assertNotIn("severe", BITS)
        for changes, expected in ((dict(gust=25), True), (dict(cfrzr=1), True),
                                  (dict(prate=30/3600), True), (dict(gust=np.nan), None)):
            with self.subTest(changes=changes):
                flag = _surface(dict(profile(), **changes))["severe"]
                self.assertIs(flag, expected)
                for col in self.profiles:
                    col[0]["hazards"]["severe"] = flag
                cube = evaluate_sectors(self.geometry, self.profiles, HEIGHTS, prefs)
                color = "green" if flag else "gray"
                self.assertTrue(np.all(cube.ranks[..., 0] == RANK[color]))
                self.assertFalse(cube.column_warn.any() or cube.column_missing.any())
                self.assertTrue(np.all(cube.ranks[..., 1:] == RANK["red"]))
                self.assertTrue(np.all(cube.paths[:, 1:] == 2))
                csv_data = export_csv(cube.axis[:2], START, 24, prefs, "GFS", cube=cube)
                records = list(csv.DictReader(StringIO(csv_data.decode("utf-8-sig")), delimiter=";"))
                self.assertEqual([r["severe"] for r in records], ["1" if flag else "", "NA"])
                snapshots = {0: self.profiles, 3600: self.profiles}
                track, _ = solve(self.geometry, snapshots, START, prefs)
                self.assertEqual(track["severity"].tolist(), [0]*6)
                self.assertTrue(np.all(track["severe"] == 1) if flag else np.isnan(track["severe"]).all())
                trace = csv.DictReader(StringIO(time_csv(track).decode("utf-8-sig")), delimiter=";")
                self.assertEqual(next(trace)["severe"], "1.0" if flag else "")

    def test_only_severe_selected_does_not_create_an_aloft_assessment(self):
        disabled = tuple((set(HAZARDS) | set(LIMITS)) - {"severe"})
        prefs = Settings(radius=50, height=2000, disabled=disabled)
        cube = evaluate_sectors(self.geometry, self.profiles, HEIGHTS, prefs)
        self.assertEqual(cube.selected, 0)
        self.assertTrue(np.all(cube.ranks[..., 1:] == RANK["na"]))
        self.assertTrue(np.all(cube.paths[:, 1:] == 3))
        snapshots = {0: self.profiles, 3600: self.profiles}
        self.assertIn("приземные", solve(self.geometry, snapshots, START, prefs)[1])
        results = solve_matrix(self.geometry, snapshots, START, prefs)
        self.assertEqual(len(results), 240)
        self.assertTrue(all(r["status"] == "unknown" for r in results))


class SoundingVerification(unittest.TestCase):
    def test_decode_igra_fixed_width_units_and_qc(self):
        header = b"#RSM00026075 2026 01 16 00 2330    2 ncdc-gts           599500   307000"
        record = b"10 -9999  92500   829B  -45B-9999   110   225   120 "
        stream = iter([header, record, record.replace(b"  -45", b"-8888")])
        self.assertEqual(list(levels(stream, "RSM00026075", ["2026 01 16 00"])),
                         [("2026 01 16 00", (59.95, 30.7), 925, 829, -4.5, 225, 12.)])

    def test_agl_matching_is_local_and_does_not_fill_unknowns(self):
        col = _column((60., 30.), profile())
        col[1].update(u=4., v=-8.)
        self.assertEqual(match(col, 375)[1:], [2., -4.])
        col[2]["u"] = None
        self.assertIsNone(match(col, 375))
        self.assertEqual(match(col, 250)[1:], [4., -8.])
        self.assertIsNone(match(col, 249))
        self.assertIsNone(match(col, 5001))
        rows = [dict(delta_t_c=-2., delta_speed_ms=-3., vector_error_ms=4.),
                dict(delta_t_c=2., delta_speed_ms=1., vector_error_ms=2.)]
        self.assertEqual(summary(rows), dict(n=2, mae_t=2., mae_speed=2., rmse_vector=math.sqrt(10)))
