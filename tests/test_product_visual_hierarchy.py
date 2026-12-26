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
    def test_rounding_does_not_disagree_with_colour_at_a_threshold(self):
        from product_visual_style import (visibility_text, ceiling_height_text, VIS_CRITICAL,
                                          VIS_REDUCED)
        for v, text, tint in ((.998, "<1", VIS_CRITICAL), (1, "1", VIS_REDUCED),
                              (4.98, "<5", VIS_REDUCED), (5, "5", "#FFFFFF")):
            self.assertEqual((visibility_text(v), visibility_tint(v)), (text, tint))
        for v, text, tint in ((299.8, "<300", VIS_CRITICAL), (300, "300", VIS_REDUCED),
                              (999.9, "<1000", VIS_REDUCED), (1000, "1000", "#FFFFFF")):
            self.assertEqual((ceiling_height_text(v), ceiling_tint(v, "present")), (text, tint))

    def test_cloud_key_and_ground_follow_the_fields_in_each_block(self):
        from unittest.mock import patch
        from matplotlib.figure import Figure
        from cloudgram_render import _blocks
        data = CloudgramPlotModeTests()._data()
        for count in (1, 6, 7, 25, 121):
            self.assertEqual(sum(_blocks(list(range(count))), []), list(range(count)))
        for mode in ("simple", "pro"):
            cells = [replace(c, cloud_averages=(("low", 6), ("mid", None))) for c in data.cells]
            with patch.object(Figure, "savefig", autospec=True) as save:
                out = write_cloudgram_png(replace(data, cells=cells), mode)
            out.unlink(missing_ok=True)
            ax = save.call_args.args[0].axes[0]
            labels = [artist.get_text() for artist in ax.texts]
            for label in ("Облачность, %", "Земля", "Верхний", "Средний", "Нижний",
                          "выше 8,1 км", "менее 1 км", "ниже 300 м"):
                self.assertIn(label, labels)
            self.assertTrue(any("ср. 6 ч" in s for s in labels))
            self.assertTrue(any("ср. н/д" in s for s in labels))
            self.assertNotIn("до 3,7 км", labels)
            self.assertNotIn("3,7–8,1 км", labels)
            self.assertEqual("<350 гПа" in labels, mode == "pro")

    def test_pressure_ground_requires_a_known_surface_in_view(self):
        from types import SimpleNamespace as NS
        from matplotlib.figure import Figure
        from profile_plot_ru import _mark_ground
        ax = Figure().subplots()
        for missing in (NS(), NS(terrain=NS(surface=NS(pressure_hpa=1070)))):
            self.assertEqual(_mark_ground([ax], missing), "")
        self.assertFalse(ax.lines)
        self.assertIn("Земля", _mark_ground([ax], NS(terrain=NS(surface=NS(pressure_hpa=983)))))
        self.assertEqual(list(ax.lines[0].get_ydata()), [983, 983])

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
        self.assertEqual(mobile_cell("cb",data.cells[1],True)[1],"2*")
        self.assertEqual(mobile_cell("cb",data.cells[2],True)[1],"2*")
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
