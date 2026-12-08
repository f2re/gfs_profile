from __future__ import annotations

import unittest

from route_profile_rendering import render_features


class RouteProfileRenderModesTests(unittest.TestCase):
    def test_simple_native_portrait(self) -> None:
        features = render_features("simple")
        self.assertIn("native_height_domain_0_4000",features)
        self.assertIn("portrait_pages",features)
        self.assertIn("separate_ice_cat_lanes",features)
        self.assertIn("wind_flow_arrows",features)
        self.assertNotIn("separate_thermodynamic_sheet",features)

    def test_professional_adds_separate_thermodynamic_sheet(self) -> None:
        features=render_features("pro")
        self.assertIn("native_waypoint_columns",features)
        self.assertIn("numeric_wind_from",features)
        self.assertIn("separate_thermodynamic_sheet",features)
        self.assertIn("no_horizontal_smoothing",features)
        self.assertIn("wind_flow_arrows",features)
        self.assertIn("screen_vector_arrows",features)

    def test_unknown_mode_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            render_features("unknown")


if __name__ == "__main__":
    unittest.main()
