from __future__ import annotations

import unittest
from dataclasses import replace
from PIL import Image
from product_visual_style import signal_display_state, visibility_tint, ceiling_tint, precip_amount_text, MISSING
from cloudgram_mobile import mobile_cell, mobile_rows
from test_cloudgram_plot_modes import CloudgramPlotModeTests
from test_windgram_plot import cell
from windgram_product import WindgramData
from windgram_plot import write_windgram_png
from gfs_core import GfsRun
from route_profile_mobile import select_label_indices, wind_label_priorities
from cloudgram_render import write_cloudgram_png


class ProductVisualHierarchyTests(unittest.TestCase):
    def test_zero_unknown_and_signal_are_distinct(self):
        self.assertEqual(signal_display_state(0,True),"zero")
        self.assertEqual(signal_display_state(1,True),"active")
        self.assertEqual(signal_display_state(0,False),"unknown")
        self.assertEqual(signal_display_state(float("nan"),True),"unknown")
        self.assertEqual(visibility_tint(None),MISSING)
        self.assertNotEqual(visibility_tint(.4),visibility_tint(8))
        self.assertEqual(ceiling_tint(None,"unknown"),MISSING)
        self.assertNotEqual(ceiling_tint(None,"absent"),MISSING)

    def test_lowest_wind_label_survives_collision(self):
        heights=[60.,260.,800.,1400.,1900.]
        values=[4.,14.,12.,17.,15.]
        p=wind_label_priorities(values,range(5))
        labels=select_label_indices(heights,range(5),top=2000,axis_inches=3,font=22,priority=p)
        self.assertIn(0,labels)
        self.assertIn(3,labels)
        self.assertNotIn(1,labels)

    def test_precipitation_not_silently_rounded_to_zero(self):
        self.assertEqual(precip_amount_text(0),"0")
        self.assertEqual(precip_amount_text(.01),"<0,1")
        self.assertEqual(precip_amount_text(None),"—")

    def test_cloudgram_preserves_layer_and_interval_information(self):
        data=CloudgramPlotModeTests()._data()
        data=replace(data,cells=[replace(c,precip_interval_hours=t, high_cloud_pct=0,
                                       mid_cloud_pct=45,low_cloud_pct=None,
                                       visibility_km=.05) for c,t in zip(data.cells,(1,3,None))])
        keys=[k for k,_ in mobile_rows(data)]
        self.assertIn("interval",keys)
        simple_keys=[k for k,_ in mobile_rows(data,True)]
        self.assertIn("layers",simple_keys)
        self.assertNotIn("high",simple_keys)
        self.assertEqual(mobile_cell("high",data.cells[0])[1],"0")
        self.assertEqual(mobile_cell("mid",data.cells[0])[1],"45")
        self.assertEqual(mobile_cell("low",data.cells[0])[1],"—")
        self.assertEqual(mobile_cell("interval",data.cells[-1])[1],"—")
        self.assertEqual(mobile_cell("vis",data.cells[0])[1],"0.05")
        self.assertEqual(mobile_cell("cb",data.cells[1],True)[1],"пот.")
        self.assertEqual(mobile_cell("cb",data.cells[2],True)[1],"TSRA")
        same=replace(data,cells=[replace(c,precip_interval_hours=3) for c in data.cells])
        self.assertNotIn("interval",[k for k,_ in mobile_rows(same)])
        self.assertIn("3 ч",dict(mobile_rows(same))["precip"])

    def test_short_windgram_keeps_all_pressure_rows(self):
        data=WindgramData(run=GfsRun("20260703","00"),requested_lat=45.,requested_lon=39.,grid_lat=45.,grid_lon=39.,
                          leads=[0,6,12],levels_hpa=[850,700],cells=[cell(lead,p,1500. if p==850 else 3000.)
                          for lead in (0,6,12) for p in (850,700)],param="wind")
        for param in ("wind","temp","rh"):
            path=write_windgram_png(data,param)
            try:
                with Image.open(path) as image:
                    self.assertEqual(image.width,1160)
                    self.assertGreater(image.height,image.width)
            finally:
                path.unlink(missing_ok=True)

    def test_short_cloudgram_is_phone_first(self):
        data=CloudgramPlotModeTests()._data()
        for mode in ("pro","simple"):
            path=write_cloudgram_png(data,mode)
            try:
                with Image.open(path) as image:
                    self.assertGreater(image.height,image.width)
                    self.assertEqual(image.width,1160)
                    self.assertLessEqual(image.width+image.height,10000)
            finally:
                path.unlink(missing_ok=True)


if __name__=="__main__":
    unittest.main()
