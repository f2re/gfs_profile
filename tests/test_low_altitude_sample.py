from __future__ import annotations

import unittest

import numpy as np
import pandas as pd

from low_altitude_sample import lower_profile
from low_altitude_render import profile_curve, uncovered_intervals, inward_label_alignment


class LowAltitudeSampleTests(unittest.TestCase):
    def test_strict_surface_and_pressure_mask(self):
        frame = pd.DataFrame({
            "level_source": ["GFS surface/2 m/10 m"] + ["GFS isobaric"] * 6,
            "geopotential_height_m": [800, 750, 850, 1000, 1500, 4500, 4900],
            "pressure_hpa": [920, 900, 925, 900, 850, 600, 550],
        })
        rows, zs, ps = lower_profile(frame)
        self.assertEqual((zs, ps), (800, 920))
        self.assertEqual(rows["height_above_model_surface_gpm"].tolist(), [200, 700, 3700])
        self.assertEqual(len(frame), 7)

    def test_missing_native_interval_is_not_drawn_as_covered(self):
        frame = pd.DataFrame({
            "pressure_hpa": [950, 900, 850],
            "height_above_model_surface_gpm": [100., 600., 1100.],
            "temperature_c": [0., -5., -8.],
        })
        levels = (950, 925, 900, 850)
        values, heights = profile_curve(frame, "temperature_c", levels)
        self.assertTrue(np.isnan(values[1]))
        self.assertTrue(np.isnan(heights[1]))
        self.assertIn((100., 600.), uncovered_intervals(frame, levels, 4000.))
        self.assertIn((1100., 4000.), uncovered_intervals(frame, levels, 4000.))

    def test_labels_extend_inward_at_plot_boundaries(self):
        self.assertEqual(inward_label_alignment(3935, 4000), "top")
        self.assertEqual(inward_label_alignment(96, 4000), "bottom")
        self.assertEqual(inward_label_alignment(2000, 4000), "center")

    def test_refuse_missing_terrain(self):
        frame = pd.DataFrame({"level_source": ["GFS isobaric"], "geopotential_height_m": [1500],
                              "pressure_hpa": [850]})
        with self.assertRaisesRegex(ValueError, "surface reference"):
            lower_profile(frame)


if __name__ == "__main__":
    unittest.main()
