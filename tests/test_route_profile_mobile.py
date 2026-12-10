from __future__ import annotations
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from PIL import Image
from route_profile_mobile import page_groups, native_gaps, select_label_indices, render_route_page, write_route_product_attachments, _flow_arrow
from product_visual_style import GROUND
from vertical_coordinates import ModelSurface
from test_route_profile_render_png import RouteProfileRenderPngTests
from dataclasses import replace


class NativeMobileRouteTests(unittest.TestCase):
    def test_surface_datum_and_literal_signal_key_remain_visible(self):
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.colors import to_hex
        from matplotlib.collections import PathCollection

        data=RouteProfileRenderPngTests()._data("pro")
        points=tuple(SimpleNamespace(**vars(p),terrain=SimpleNamespace(surface=ModelSurface(0,1050)))
                     for p in data.waypoints)
        data=replace(data,waypoints=points)
        points[0].surface.visibility_km=.999
        points[0].surface.ceiling_m=299.9
        points[0].surface.precip_interval_hours=6
        points[1].surface.precip_interval_hours=1
        points[2].surface.precip_source="instant_rate_estimate"
        points[3].surface.precip_interval_hours=None
        points[5].surface.precip_interval_hours=12  # Outside this page.
        data.cloud_mask[1,0]=True
        data.icing_score[1,0]=2
        data.turbulence_score[1,0]=2
        data.height_m[0,0]=50
        data.turbulence_score[0,0]=1
        with patch("matplotlib.figure.Figure.savefig", autospec=True) as save:
            path=render_route_page(data,tuple(range(5)),top=2000)
            fig=save.call_args.args[0]
        path.unlink(missing_ok=True)
        canvas=FigureCanvasAgg(fig)
        canvas.draw()
        labels=[t.get_text() for ax in fig.axes for t in ax.texts]
        # Rounding red cells to 1 km or 300 m would contradict the colour key.
        self.assertIn("<1",labels)
        self.assertIn("<300",labels)
        # The lead can change in mid-route. Each period belongs to one
        # column and never to an ambiguous list such as "1/6 ч".
        table=next(ax for ax in fig.axes if any(t.get_text()=="Осадки¹" for t in ax.texts))
        row=next(t.get_position()[1] for t in table.texts if t.get_text()=="Осадки¹")
        periods={t.get_position()[0]:t.get_text() for t in table.texts
                 if t.get_position()[1]==row and t.get_position()[0]>=0}
        self.assertEqual(periods,{0:"за 6 ч",1:"за 1 ч",2:"≈ за 3 ч",3:"—",4:"за 3 ч"})
        self.assertFalse(any("1/6 ч" in t.get_text() for t in fig.texts))
        panels=[ax for ax in fig.axes if any(t.get_text()=="Земля" for t in ax.texts)]
        self.assertEqual(len(panels),2)
        for ax in panels:
            self.assertEqual(ax.get_ylim(),(0,2000))
            self.assertEqual(to_hex(ax.spines["bottom"].get_edgecolor()),GROUND.lower())
        key=next(ax for ax in fig.axes if any(t.get_text()=="Облачность" for t in ax.texts))
        # Pair the actual vector outlines and face colours, not approximate
        # text glyphs which can differ from the numbered chart symbols.
        def symbols(ax):
            return {(tuple(mark.get_paths()[0].vertices.ravel()),to_hex(mark.get_facecolors()[0]))
                    for mark in ax.collections if isinstance(mark,PathCollection)}
        marks=symbols(panels[-1])
        self.assertEqual(len({shape for shape,color in marks}),3)
        self.assertTrue(marks <= symbols(key))
        self.assertTrue(any(mark.get_offsets()[0,1] == 50 for mark in panels[-1].collections
                            if isinstance(mark,PathCollection)))
        labels=[t.get_window_extent(canvas.get_renderer()) for t in key.texts]
        self.assertFalse(any(a.overlaps(b) for i,a in enumerate(labels) for b in labels[i+1:]))

    def test_all_points_preserved_and_labels_collision_aware(self):
        groups=page_groups(161)
        self.assertEqual([i for g in groups for i in g],list(range(161)))
        self.assertLessEqual(max(map(len,groups)),5)
        self.assertEqual(native_gaps([np.nan,100,400,np.nan,1200,1800,4400],4000),[(0.,100.),(1800.,4000.),(400.,1200.)])
        labels=select_label_indices([100,130,1000],range(3),top=4000,axis_inches=3,priority=[1,3,1])
        self.assertIn(1,labels)
        self.assertNotIn(0,labels)
        self.assertEqual(_flow_arrow(0),"↓")
        self.assertEqual(_flow_arrow(270),"→")

    def test_native_portraits_are_phone_sized(self):
        fixture=RouteProfileRenderPngTests()
        data=fixture._data("pro")
        points=tuple(SimpleNamespace(**vars(p),terrain=SimpleNamespace(surface=ModelSurface(0,1050))) for p in data.waypoints)
        data=replace(data,waypoints=points)
        for kind in ("core","thermal"):
            path=render_route_page(data,tuple(range(5)),kind=kind)
            try:
                with Image.open(path) as im:
                    w,h=im.size
                    self.assertGreater(h,w)
                    self.assertGreaterEqual(w,1000)
                    self.assertLessEqual(w+h,10000)
            finally:path.unlink(missing_ok=True)

    def test_archive_covers_every_long_route_page(self):
        d=SimpleNamespace(mode="pro",waypoints=tuple(range(17)),run=SimpleNamespace(date="20261207",cycle="06"))
        with tempfile.TemporaryDirectory() as tmp:
            n=[0]
            def page(*args,**kw):
                n[0]+=1;p=Path(tmp)/f"page{n[0]}.png";p.write_bytes(b"fixture");return p
            with patch("route_profile_mobile.render_route_page",side_effect=page),patch("route_profile_mobile.render_route_overview",side_effect=page):
                out=write_route_product_attachments(d)
            try:
                self.assertEqual([a.kind for a in out],["image","file"])
                with zipfile.ZipFile(out[1].path) as z:
                    m=json.loads(z.read("manifest.json"))
                    self.assertEqual(m["pages"],12)
                    self.assertEqual([i for group in m["groups"] for i in group],list(range(17)))
                    self.assertEqual(len([n for n in z.namelist() if n.endswith(".png")]),12)
                    self.assertEqual(m["views"],["core","focus","thermal"])
            finally:
                for a in out:a.path.unlink(missing_ok=True)


if __name__=="__main__":
    unittest.main()
