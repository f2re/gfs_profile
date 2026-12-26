from datetime import datetime, timezone
from io import BytesIO
import os
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from matplotlib.figure import Figure
from PIL import Image

from approach_product import GEOD
from approach_time_render import _clock, _cross_section, _edges, _trace, render_time


def _track():
    distance = np.arange(50, -1, -10)
    az = np.array([342., 344., 346., 348., 350., 0.])
    lon, lat, _ = GEOD.fwd(np.full(6, 37.62), np.full(6, 55.75), az, distance*1000)
    cloud, ice, turb = np.zeros((3, 6, 20))
    cloud[0, 0], cloud[2, 8], cloud[-1, -1] = 10, np.nan, 100
    ice[1, 4] = turb[2, 6] = 1
    return dict(start=datetime(2026, 12, 31, 23, 55, tzinfo=timezone.utc),
                speed=100, climb=2, descent=1, km=distance, lat=lat, lon=lon,
                elapsed=np.arange(6)*360, azimuth=az, sector=np.array([12, 12, 1, 1, 1, 0]),
                height=np.array([5000., 4500., 4000., 2500., 1000., 250.]),
                severity=np.array([0, 0, 1, 0, 0, 0]), cloud_pct=cloud, icing=ice, turbulence=turb,
                ceiling_m=np.array([450., np.nan, 300., np.inf, 6700., 100.]))


class TimeRenderTests(unittest.TestCase):
    def test_incoming_leg_and_change_of_utc_date(self):
        track = _track()
        times = _clock(track)
        self.assertEqual(times[-1], datetime(2027, 1, 1, 0, 25, tzinfo=timezone.utc))
        ax = Figure().subplots()
        _trace(ax, track["km"], track["height"], track["severity"], [0, 2, 5])
        np.testing.assert_equal(ax.collections[0].get_segments()[0], [[40, 4500], [30, 4000]])
        self.assertEqual([t.get_position() for t in ax.texts], [(50, 5000), (30, 4000), (0, 250)])

    def test_cloud_orientation_icing_gaps_and_sector_transition(self):
        track = _track()
        np.testing.assert_equal(_edges(track["km"]), [50, 45, 35, 25, 15, 5, 0])
        fig = Figure(figsize=(12.8, 16.78))
        _cross_section(fig, track, [0, 2, 5], _clock(track))
        cross, strip = fig.axes
        self.assertEqual(cross.get_xlim(), (50, 0))
        values = cross.collections[0].get_array()
        self.assertEqual((values[0, 0], values[-1, -1]), (10, 100))
        self.assertTrue(values.mask[8, 2])
        self.assertEqual(len([a for a in cross.collections if a.get_hatch()]), 3)
        self.assertEqual([label.get_text() for label in strip.texts], ["12", "01"])
        self.assertIn("2 · 00:07", [label.get_text() for label in cross.texts])

    def test_map_and_profile_without_external_tiles(self):
        sizes = (12, 3, 6, 21)
        cube = SimpleNamespace(radii=np.arange(0, 51, 10), edges=np.r_[0, 5:50:10, 50],
                               ranks=np.ones(sizes, dtype=np.uint8), selected=4,
                               heights=np.r_[10, 250:5001:250], column_warn=np.zeros(sizes[:-1], bool),
                               incomplete=np.zeros(sizes, bool), column_missing=np.zeros(sizes[:-1], bool))
        with TemporaryDirectory() as folder, patch.dict(os.environ, MAP_BASEMAP_DIR=folder):
            image = render_time(cube, 55.75, 37.62, "Москва", "GFS 0.25°", _track())
        with Image.open(BytesIO(image)) as im:
            self.assertEqual(im.format, "PNG")
            self.assertGreater(im.height, im.width)
            self.assertGreater(im.width, 1600)
            im.verify()
