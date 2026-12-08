from __future__ import annotations

import unittest
from types import SimpleNamespace

import numpy as np

from route_low_domain import route_native_heights, route_domain_mask, route_domain_column
from route_profile_vertical_policy import vertical_risk_for_point
from vertical_coordinates import ModelSurface


class RouteLowDomainTests(unittest.TestCase):
    def _data(self):
        audit = SimpleNamespace(surface=ModelSurface(3000., 690.))
        point = SimpleNamespace(terrain=audit)
        return SimpleNamespace(waypoints=(point,), levels_hpa=(700,650,600,550,500,450,400,350,300),
            height_m=np.array([[2950.],[3450.],[4000.],[4650.],[5300.],[6100.],[6900.],[7700.],[8500.]]),
            icing_score=np.array([[3],[0],[0],[0],[0],[0],[0],[3],[3]]),
            turbulence_score=np.zeros((9,1)), wind_speed_ms=np.array([[50.],[5.],[8.],[9.],[10.],[12.],[14.],[65.],[65.]]))

    def test_mountain_uses_geopotential_difference_not_pressure_cap(self):
        d=self._data()
        np.testing.assert_equal(route_native_heights(d)[:,0], [np.nan,450,1000,1650,2300,3100,3900,4700,5500])
        self.assertEqual(route_domain_mask(d)[:,0].tolist(), [False,True,True,True,True,True,True,False,False])
        self.assertTrue(np.isnan(route_domain_column(d,"wind_speed_ms",0)[-1]))

    def test_upper_context_and_below_ground_not_risk(self):
        d=self._data()
        self.assertEqual(vertical_risk_for_point(d,0),0)
        d.icing_score[2:4,0]=3
        self.assertEqual(vertical_risk_for_point(d,0),3)

    def test_missing_surface_not_inferred_from_lowest_level(self):
        d=self._data()
        d.waypoints=(SimpleNamespace(terrain=None),)
        self.assertTrue(np.isnan(route_native_heights(d)).all())
        self.assertFalse(route_domain_mask(d).any())

    def test_focus_height_retains_native_coordinates(self):
        d=self._data()
        self.assertEqual(int(route_domain_mask(d,2000).sum()),3)
        self.assertEqual(int(route_domain_mask(d,4000).sum()),6)

if __name__=="__main__":
    unittest.main()
