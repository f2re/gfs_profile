import os
from io import BytesIO
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from approach_product import RANK, radial_geometry
from approach_render import _grid, _projector, _ray, render_approach


class ApproachRenderTests(unittest.TestCase):
    def test_projection_matches_sample_locations_across_date_line(self):
        project = _projector(60, 179.95)
        for point in radial_geometry(60, 179.95, 500):
            xy = project(point["lon"], point["lat"])
            expected = _ray(point["azimuth"]) * point["distance_km"]
            np.testing.assert_allclose(xy, expected, atol=1e-8)

    @staticmethod
    def samples():
        return [{**point, "height_m": height,
                 "color": "green" if point["number"] == 7 and height == 250 else "red"}
                for point in radial_geometry(55.75, 37.61, 50) for height in (10, 250, 5000)]

    def test_axes_are_sorted_and_missing_cell_cannot_be_red(self):
        rows = self.samples()
        del rows[0]
        directions, distances, heights, ranks = _grid(rows[::-1])
        self.assertEqual(directions, list(enumerate(range(0, 360, 30), 1)))
        self.assertEqual(list(distances), list(range(0, 51, 10)))
        self.assertEqual(list(heights), [10, 250, 5000])
        self.assertEqual(ranks[0].max(), RANK["gray"])
        self.assertEqual(ranks[6].max(), RANK["green"])
        self.assertTrue(np.all(ranks[6, 1] == RANK["green"]))

    def test_both_pngs_without_cache(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, MAP_BASEMAP_DIR=directory):
            chart, sections = render_approach(self.samples(), 55.75, 37.61, "Москва", "GFS • +24 ч")
        for content in (chart, sections):
            with Image.open(BytesIO(content)) as image:
                self.assertEqual(image.format, "PNG")
                self.assertGreater(image.width, 1200)
                self.assertGreater(image.height, image.width)
                image.verify()
