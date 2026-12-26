"""Independent geometric and connectivity cases for the second approach method."""
import csv
from datetime import datetime, timezone
from io import BytesIO, StringIO
import unittest
from zipfile import ZipFile

import numpy as np

from approach_product import RANK, _bundle, export_csv, radial_geometry, wind_components, wind_components_array
from approach_sectors import (_link_checks, area_shares, connectivity, evaluate_sectors,
                              sector_geometry, subdivisions)
from approach_settings import HAZARDS, Settings


def profile(lat=0., lon=0., ice=False, u=0., v=0.):
    surface = dict(grid_lat=lat, grid_lon=lon, u=u, v=v, temp_c=1., ceiling_m=600.,
                   hazards=dict.fromkeys(HAZARDS, False))
    return [surface, {**surface, "ceiling_m": np.inf, "hazards": dict(surface["hazards"], icing=ice)}]


class SectorTests(unittest.TestCase):
    def test_midpoint_of_every_sector_is_original_axis(self):
        for radius in (50, 300, 500):
            n = subdivisions(radius)
            self.assertLessEqual(radius * np.pi / (6*n), 10)
            self.assertEqual(n % 2, 1)
            all_points = list(sector_geometry(55, 179, radius))
            centre = np.array(all_points, object).reshape(12, n, -1)[:, n//2].ravel()
            self.assertEqual(centre.tolist(), list(radial_geometry(55, 179, radius)))
            self.assertEqual(len(all_points), 12*n*(radius//10+1))
            self.assertEqual(len({p["azimuth"] for p in all_points}), 12*n)

    def test_selected_level_and_area_instead_of_max_or_sample_count(self):
        ranks = np.full((12, 3, 3, 2), RANK["red"])
        ranks[0, 0, 2, 1] = RANK["green"]
        ranks[:, :, 0, 0] = RANK["gray"]
        shares = area_shares(ranks, [0, 5, 15, 20])
        np.testing.assert_allclose(shares.sum(axis=-1), 1.)
        self.assertAlmostEqual(shares[0, 1, RANK["green"]], (400-225)/400/3)
        self.assertEqual(shares[0, 0, RANK["gray"]], 25/400)
        self.assertEqual(shares[0, 0, RANK["green"]], 0.)
        self.assertEqual(shares[1, 1, RANK["red"]], 1.)

    def test_gap_barrier_intermediate_and_unknown(self):
        ranks = np.full((5, 3, 7, 2), RANK["red"], dtype=np.uint8)
        ranks[:3, :, 3, 1] = RANK["green"]
        ranks[1, 0, 3, 1] = RANK["yellow"]
        ranks[2, 2, 3, 1] = RANK["gray"]
        warning = np.zeros(ranks.shape[:-1], bool)
        warning[3, :, 2] = True
        paths, traces = connectivity(ranks, ranks == RANK["gray"], warning, np.zeros_like(warning))
        self.assertEqual(paths[:, 1].tolist(), [0, 1, 3, 0, 2])
        self.assertEqual(traces[1, 1, 3], 0)
        self.assertTrue((traces[[0, 2, 3], 1] == -1).all())
        self.assertTrue((paths[:, 0] == 3).all())

    def test_no_corner_cutting_or_independent_best_cell_per_ring(self):
        ranks = np.full((1, 3, 6, 2), RANK["red"], dtype=np.uint8)
        ranks[0, :2, 2, 1] = RANK["green"]
        ranks[0, 2, 3, 1] = RANK["green"]
        empty = np.zeros(ranks.shape[:-1], bool)
        blocked, _ = connectivity(ranks, ranks == RANK["gray"], empty, empty)
        self.assertEqual(blocked[0, 1], 0)
        ranks[0, :2, 2, 1] = RANK["red"]
        # Two shared clear rings are necessary for a lateral edge.
        ranks[0, 2, 3, 1] = RANK["red"]
        ranks[0, 2, 4, 1] = RANK["green"]
        ranks[0, :2, 1, 1] = RANK["green"]
        path, trace = connectivity(ranks, ranks == RANK["gray"], empty, empty)
        self.assertEqual(path[0, 1], 2)
        self.assertGreater(np.ptp(trace[0, 1]), 0)
        self.assertLessEqual(abs(np.diff(trace[0, 1])).max(), 1)

    def test_intermediate_grid_node_can_block_clean_endpoints(self):
        # At both ends T, wind, icing pass. Longitude crosses .125 before latitude.
        x = np.array([[[.1, .18]] * 3])
        y = np.array([[[.1, .13]] * 3])
        clear = [profile(), profile(.25, .25)]
        for extra, expected in (([], 2), ([profile(0, .25, ice=True)], 3),
                                ([profile(0, .25)], 0), ([profile(0, .25, ice=None)], 2)):
            links = _link_checks(x, y, clear+extra, (10, 250), Settings())
            self.assertEqual(links[0][0, 0, 0, 1], expected)

    def test_course_specific_crosswind_and_scalar_agreement(self):
        angles = np.arange(360.)
        vector = wind_components_array(0, 12, angles)
        np.testing.assert_allclose(np.asarray(vector).T, [wind_components(0, 12, a) for a in angles],
                                   atol=1.e-9)
        x = np.array([[[0, 0], [.08, .08], [.10, .10]]])
        y = np.array([[[0, .08]] * 3])
        links = _link_checks(x, y, [profile(v=12)], (10, 250), Settings())
        self.assertEqual(links[0][0, 0, 0, 1], 1)
        self.assertEqual(links[1][0, 0, 0, 1], 3)

    def test_saved_height_and_exported_axis_and_full_cells(self):
        for arg in ("height=0", "height=100", "height=5500"):
            with self.assertRaises(ValueError):
                Settings().edit(arg)
        prefs = Settings().edit("height=250 radius=50")
        self.assertEqual(Settings().edit(prefs.parameters()), prefs)
        g = list(sector_geometry(0., 0., 50))
        p = [profile() for _ in g]
        p[2] = profile(ice=True)
        c = evaluate_sectors(g, p, [10, 250], prefs)
        self.assertEqual(c.selected, 1)
        dt = datetime(2026, 12, 25, 18, tzinfo=timezone.utc)
        raw = export_csv(c.axis, dt, 24, prefs, "GFS", cube=c)
        table = list(csv.DictReader(StringIO(raw.decode("utf-8-sig")), delimiter=";"))
        self.assertEqual(len(table), 12 * 6 * 2)
        self.assertEqual(table[5]["color"], "red")
        self.assertEqual(table[5]["ring_green_pct"], "33.3333")
        self.assertAlmostEqual(float(table[5]["sector_green_pct"]), (25**2-15**2)/50**2/3*100, places=4)
        with ZipFile(BytesIO(_bundle(c, b"viewer", dt, 24, prefs, "GFS"))) as z:
            self.assertEqual(z.read("approach.html"), b"viewer")
            self.assertEqual(len(z.read("cells.csv").splitlines()), len(g)*2+1)

    def test_ground_only_criteria_select_ground_without_rating_upper_levels(self):
        prefs = Settings(radius=50, height=250, disabled=("head", "cross", "temp", "icing", "turbulence"))
        g = list(sector_geometry(0, 0, 50))
        c = evaluate_sectors(g, [profile()] * len(g), [10, 250], prefs)
        self.assertEqual(c.selected, 0)
        self.assertTrue(np.all(c.paths == 3))
        self.assertTrue(np.all(c.shares[:, 1, RANK["na"]] == 1))
