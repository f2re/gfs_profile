"""Wind glyph direction, units, states and screen-space invariance."""
from __future__ import annotations
import math
import unittest

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from wind_visual import (wind_state, wind_flow_unit, wind_speed_label, wind_from_label,
                         wind_speed_color, WIND_COLORS, WIND_INK, contrast_ratio,
                         direction_polygon, add_wind_glyph, add_direction_symbol)


class WindVisualTests(unittest.TestCase):
    def test_cardinals_and_continuous_direction(self):
        for dd,expected in ((0,(0,-1)),(90,(-1,0)),(180,(0,1)),(270,(1,0)),(360,(0,-1))):
            np.testing.assert_allclose(wind_flow_unit(dd),expected,atol=1e-12)
        a=np.array(wind_flow_unit(225))
        np.testing.assert_allclose(a,[math.sqrt(.5),math.sqrt(.5)],atol=1e-12)
        self.assertNotEqual(wind_flow_unit(211),wind_flow_unit(239))
        # Fourth polygon vertex is tip; geographic N is positive screen-y.
        np.testing.assert_allclose(direction_polygon(270,20)[3],[10,0],atol=1e-12)

    def test_calm_unknown_and_small_speed(self):
        self.assertEqual(wind_state(0,float("nan")),"calm")
        self.assertEqual(wind_state(.02,0),"vector")
        self.assertEqual(wind_state(9,None),"unknown_direction")
        self.assertEqual(wind_state(None,90),"unknown_speed")
        self.assertEqual(wind_speed_label(.02),"<0.1")
        self.assertEqual(wind_speed_label(0),"0")
        self.assertEqual(wind_from_label(9,0),"360°")
        self.assertEqual(wind_from_label(0,0),"штиль")
        self.assertEqual(wind_from_label(9,None),"—")

    def test_color_classes_and_contrast(self):
        for speed,color in zip((0,5,10,15,20,30),WIND_COLORS):
            self.assertEqual(wind_speed_color(speed),color)
            self.assertGreaterEqual(contrast_ratio(WIND_INK,color),4.5)
        self.assertEqual(wind_speed_color(100),WIND_COLORS[-1])

    def test_fixed_screen_size_for_different_axes(self):
        fig,(a,b)=plt.subplots(1,2,figsize=(6,4),dpi=100)
        try:
            a.set_xlim(0,5);a.set_ylim(0,4000)
            b.set_xlim(0,500);b.set_ylim(1000,100)
            art1=add_wind_glyph(a,2,1000,12,225,pro=True)
            art2=add_wind_glyph(b,200,500,12,225,pro=True)
            sym=add_direction_symbol(b,200,250,0,0)
            fig.canvas.draw()
            renderer=fig.canvas.get_renderer()
            self.assertAlmostEqual(art1.get_window_extent(renderer).width,art2.get_window_extent(renderer).width,places=5)
            self.assertAlmostEqual(art1.get_window_extent(renderer).height,art2.get_window_extent(renderer).height,places=5)
            self.assertGreater(sym.get_window_extent(renderer).width,15)
        finally:
            plt.close(fig)


if __name__=="__main__":
    unittest.main()
