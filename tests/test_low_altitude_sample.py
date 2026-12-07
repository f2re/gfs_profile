from __future__ import annotations

import unittest

import pandas as pd

from low_altitude_sample import lower_profile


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

    def test_refuse_missing_terrain(self):
        frame = pd.DataFrame({"level_source": ["GFS isobaric"], "geopotential_height_m": [1500],
                              "pressure_hpa": [850]})
        with self.assertRaisesRegex(ValueError, "surface reference"):
            lower_profile(frame)


if __name__ == "__main__":
    unittest.main()
