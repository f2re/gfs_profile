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
from vertical_coordinates import ModelSurface
from test_route_profile_render_png import RouteProfileRenderPngTests
from dataclasses import replace


class NativeMobileRouteTests(unittest.TestCase):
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
