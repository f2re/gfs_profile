import os
from io import BytesIO
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from matplotlib.figure import Figure
from PIL import Image

from approach_product import RANK, radial_geometry
from approach_render import _field, _polar_mesh, _projector, _ray, _section_cells, _share, render_approach
from approach_sectors import area_shares


class ApproachRenderTests(unittest.TestCase):
    def test_projection_matches_sample_locations_across_date_line(self):
        project = _projector(60, 179.95)
        for point in radial_geometry(60, 179.95, 500):
            xy = project(point["lon"], point["lat"])
            expected = _ray(point["azimuth"]) * point["distance_km"]
            np.testing.assert_allclose(xy, expected, atol=1e-8)

    @staticmethod
    def samples():
        radii = np.arange(0, 51, 10)
        edges = np.r_[0, 5:50:10, 50]
        heights = np.r_[10, 250:5001:250]
        ranks = np.full((12, 3, len(radii), len(heights)), RANK["red"], dtype=np.uint8)
        # Signal strictly off the centre line, only at 1 km and only on one ring.
        ranks[0, 0, 4, 4] = RANK["green"]
        ranks[1, :, 3, 5] = RANK["gray"]
        warn = np.zeros(ranks.shape[:3], dtype=bool)
        warn[6, 2, 2] = True
        return SimpleNamespace(heights=heights, radii=radii, edges=edges, ranks=ranks, selected=4,
                               incomplete=ranks == RANK["gray"], column_warn=warn,
                               column_missing=np.any(ranks == RANK["gray"], axis=-1),
                               shares=area_shares(ranks, edges),
                               paths=np.zeros((12, len(heights)), dtype=np.uint8))

    def test_polar_cells_cover_full_circle_and_use_selected_height(self):
        cube = self.samples()
        x, y, repeat = _polar_mesh(cube)
        np.testing.assert_allclose(np.hypot(x, y), np.broadcast_to(cube.edges, x.shape))
        for sector in range(13):
            j = sector * 3 * repeat
            np.testing.assert_allclose([x[j, -1], y[j, -1]], 50 * _ray(30 * sector - 15))
        ax = Figure().subplots()
        _field(ax, cube)
        colors = ax.collections[0].get_array().reshape(-1, len(cube.radii))
        expected = np.full_like(colors, RANK["red"])
        expected[:repeat, 4] = RANK["green"]
        np.testing.assert_array_equal(colors, expected)
        self.assertEqual([a.get_hatch() for a in ax.collections[1:]], ["////", "..."])

    def test_cross_section_preserves_off_axis_signal_and_fractions(self):
        cube = self.samples()
        main, share, secondary = _section_cells(cube.ranks[0])
        self.assertEqual(main.shape, (21, 6))
        self.assertTrue(np.all(main == RANK["red"]))
        self.assertAlmostEqual(share[4, 4], 2/3)
        self.assertTrue(secondary[4, 4])
        self.assertEqual(secondary.sum(), 1)
        cube.ranks[0, 1, 4, 4] = RANK["yellow"]
        main, share, secondary = _section_cells(cube.ranks[0])
        self.assertEqual(main[4, 4], RANK["green"])
        self.assertAlmostEqual(share[4, 4], 1/3)
        self.assertFalse(secondary.any())

    def test_percentage_distinguishes_trace_signal_and_floating_error(self):
        self.assertEqual(_share(.0002), "<1%")
        self.assertEqual(_share(.999), ">99%")
        self.assertEqual(_share(1 - 1e-15), "100%")
        self.assertEqual(_share(1 + 1e-15), "100%")
        self.assertEqual(_share(np.nan), "—")

    def test_both_pngs_without_cache(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, MAP_BASEMAP_DIR=directory):
            chart, sections = render_approach(self.samples(), 55.75, 37.61, "Москва", "GFS • +24 ч")
        for content in (chart, sections):
            with Image.open(BytesIO(content)) as image:
                self.assertEqual(image.format, "PNG")
                self.assertGreater(image.width, 1200)
                self.assertGreater(image.height, image.width)
                image.verify()
