from __future__ import annotations

import unittest
from types import SimpleNamespace

from ceiling_status import native_ceiling, route_ceiling_text, surface_ceiling


class CeilingStatusTests(unittest.TestCase):
    def test_native_ceiling_and_zero(self):
        for value in (0.0, 250.0, 850.0, 19998.0):
            with self.subTest(value=value):
                self.assertEqual(native_ceiling(value), (value, "present"))

    def test_no_ceiling_packing_tolerance(self):
        for value in (19999.0, 20000.0, 20001.0):
            with self.subTest(value=value):
                self.assertEqual(native_ceiling(value), (None, "absent"))

    def test_invalid_is_not_absence(self):
        for value in (None, "bad", -1.0, float("nan"), float("inf"), 20002.0, 1e20):
            with self.subTest(value=value):
                self.assertEqual(native_ceiling(value), (None, "unknown"))

    def test_surface_does_not_subtract_elevation_or_invent_value(self):
        self.assertEqual(surface_ceiling(SimpleNamespace(ceiling_m=850, surface_elevation_gpm=1500)), (850, "present"))
        self.assertEqual(surface_ceiling(SimpleNamespace(ceiling_m=None, ceiling_msl_gpm=850)), (None, "unknown"))
        self.assertEqual(surface_ceiling(SimpleNamespace(ceiling_m=None, ceiling_msl_gpm=20000)), (None, "absent"))
        self.assertEqual(surface_ceiling(SimpleNamespace(ceiling_m=None, ceiling_msl_gpm=1e20)), (None, "unknown"))

    def test_route_group_preserves_partial_coverage(self):
        missing = SimpleNamespace(ceiling_m=None)
        absent = SimpleNamespace(ceiling_m=None, ceiling_msl_gpm=20000)
        low = SimpleNamespace(ceiling_m=250)
        high = SimpleNamespace(ceiling_m=850)
        self.assertEqual(route_ceiling_text([absent, absent]), "нет")
        self.assertEqual(route_ceiling_text([absent, missing]), "?")
        self.assertEqual(route_ceiling_text([low, high, absent]), "250 м")
        self.assertEqual(route_ceiling_text([low, high, missing]), "250 м*")
        self.assertEqual(route_ceiling_text([missing]), "?")
        self.assertEqual(route_ceiling_text([]), "?")
        self.assertEqual(route_ceiling_text([SimpleNamespace(ceiling_m=0), missing]), "0 м*")


if __name__ == "__main__":
    unittest.main()
