from __future__ import annotations

import unittest
from dataclasses import replace
from PIL import Image
from product_visual_style import signal_display_state, visibility_tint, ceiling_tint, precip_amount_text, MISSING
from cloudgram_mobile import mobile_cell, mobile_rows
from test_cloudgram_plot_modes import CloudgramPlotModeTests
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
