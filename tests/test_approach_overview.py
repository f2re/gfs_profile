from io import BytesIO
import os
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from matplotlib.figure import Figure
from PIL import Image

from approach_overview import _markers, render_overview
from approach_product import GEOD
from approach_render import _projector
from approach_settings import Settings


def _selection():
    az = np.array([0, 6, 12, 18, 20, 20])
    lon, lat, _ = GEOD.fwd(np.full(6, 37.62), np.full(6, 55.75), az, np.arange(50, -1, -10)*1000)
    track = dict(lon=lon, lat=lat, azimuth=az, severity=[0, 0, 1, 1, 0, 0])
    rows = [dict(sector=1, height=1500, status="yellow", code="head", track=track, selected=True)]
    rows.extend(dict(sector=s, height=5000, status="blocked", code="icing", track=None, selected=True)
                for s in range(2, 12))
    rows.append(dict(sector=12, height=3000, status="unknown", code="missing", track=None, selected=True))
    return rows


class OverviewTests(unittest.TestCase):
    def test_no_invented_chains_and_markers_at_entry(self):
        ax = Figure().subplots()
        rows = _selection()
        _markers(ax, rows, 50, _projector(55.75, 37.62))
        lines = [line for line in ax.lines if len(line.get_xdata()) > 1]
        self.assertEqual(len(lines), 1)
        self.assertAlmostEqual(lines[0].get_ydata()[0], 50)
        self.assertAlmostEqual(lines[0].get_ydata()[-1], 0)
        self.assertGreater(lines[0].get_xdata()[2], 0)
        self.assertEqual(len(ax.collections[0].get_segments()), 2)
        labels = [t.get_text() for t in ax.texts]
        self.assertIn("01 · 000°\nС · 1500 м", labels)
        self.assertIn("12 · 330°\nССЗ · 3000 м", labels)
        self.assertEqual(labels.count("Лёд"), 10)
        self.assertEqual(labels.count("?"), 1)

    def test_png_uses_selected_rows_only_without_external_tiles(self):
        sizes = (12, 3, 6, 21)
        cube = SimpleNamespace(radii=np.arange(0, 51, 10), edges=np.r_[0, 5:50:10, 50],
                               ranks=np.ones(sizes, dtype=np.uint8), selected=4,
                               heights=np.r_[10, 250:5001:250], column_warn=np.zeros(sizes[:-1], bool),
                               incomplete=np.zeros(sizes, bool), column_missing=np.zeros(sizes[:-1], bool))
        rows = _selection() + [dict(selected=False)]
        with TemporaryDirectory() as folder, patch.dict(os.environ, MAP_BASEMAP_DIR=folder):
            image = render_overview(cube, 55.75, 37.62, "Москва", "GFS 0.25°", Settings(radius=50), rows)
        with Image.open(BytesIO(image)) as im:
            self.assertEqual(im.format, "PNG")
            self.assertGreater(im.height, im.width)
            self.assertGreater(im.width, 1600)
            im.verify()
