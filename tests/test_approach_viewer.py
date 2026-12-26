import base64
from datetime import datetime, timezone
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from approach_settings import Settings
from approach_viewer import mobile_data, viewer_html
from approach_matrix import rank_directions


class ApproachViewerTests(unittest.TestCase):
    def setUp(self):
        shape = (12, 3, 6, 21)
        ranks = np.ones(shape, dtype=np.uint8)
        ranks[0, 2, 5, 4] = 4
        data = np.full(shape, 5.12)
        data[0, 1, 2, 4] = np.nan
        missing = np.zeros(shape, bool)
        missing[1, 2, 5, 4] = True
        self.cube = SimpleNamespace(
            heights=np.array([10, *range(250, 5001, 250)]), selected=4,
            radii=np.arange(0, 51, 10), edges=np.array([0, 5, 15, 25, 35, 45, 50]),
            ranks=ranks, incomplete=missing, labels=("боковой",), reason_bits=ranks == 4,
            column_warn=missing[..., 4], column_missing=missing[..., 3],
            u=data, v=data, temp_c=data, courses=np.full(shape[:3], 345.82),
            paths=np.zeros((12, 21), dtype=int), traces=np.full((12, 21, 6), -1),
            shares=np.zeros((12, 21, 5)),
        )

    @patch("approach_viewer._background", return_value=("AAAA", False))
    def test_safe_offline_payload_preserves_angular_bins_and_missing_data(self, background):
        title = "</script><script>alert('x')</script>"
        page = viewer_html(self.cube, 55, 37, title, "GFS").decode()
        background.assert_called_once_with(55, 37, 50)
        self.assertNotIn(title, page)
        self.assertNotIn("<script src=", page)
        self.assertEqual(page.count("</script>"), 1)
        payload = json.loads(page.split("const data=", 1)[1].split(";\n", 1)[0])
        self.assertEqual(payload["title"], title)
        self.assertEqual(payload["weather"], {})
        self.assertEqual(payload["n"], 3)
        self.assertEqual(payload["edges"], self.cube.edges.tolist())

        def decode(key, kind="u1"):
            return np.frombuffer(base64.b64decode(payload[key]), dtype=kind)

        ranks = decode("ranks").reshape(self.cube.ranks.shape)
        self.assertEqual(ranks[0, 2, 5, 4], 4)
        self.assertEqual(ranks[1, 2, 5, 4], 1 | 8)
        self.assertEqual(decode("course", "<u2")[0], 34582)
        self.assertEqual(decode("u", "<i2")[0], 512)
        self.assertEqual(decode("u", "<i2").reshape(ranks.shape)[0, 1, 2, 4], -32768)
        self.assertEqual(decode("reasons", "<u2").reshape(ranks.shape)[0, 2, 5, 4], 1)

    @patch("approach_viewer._background", return_value=("AAAA", False))
    def test_weather_keeps_vertical_values_and_missing_column_states(self, _background):
        shape = self.cube.ranks.shape
        cloud = np.full(shape, np.nan)
        cloud[0, 1, 2, 4] = 72.125
        score = np.zeros(shape)
        score[0, 1, 2, 4] = 36.5
        icing = (score > 0).astype(float)
        icing[0, 1, 2, 0] = np.nan
        ceiling = np.full(shape, np.nan)
        ceiling[0, 1, 2] = np.inf
        ceiling[0, 1, 3] = 0
        self.cube.weather = dict(cloud_pct=cloud, icing_index=score, icing=icing,
                                 ceiling_m=ceiling, cb=np.full(shape, np.nan))
        page = viewer_html(self.cube, 55, 37, "Тест", "GFS").decode()
        fields = json.loads(page.split("const data=", 1)[1].split(";\n", 1)[0])["weather"]

        def decode(key, dtype="<f4", dims=shape):
            return np.frombuffer(base64.b64decode(fields[key]), dtype=dtype).reshape(dims)

        np.testing.assert_array_equal(decode("cloud_pct"), cloud)
        np.testing.assert_array_equal(decode("icing_index"), score)
        np.testing.assert_array_equal(decode("ceiling_m", dims=shape[:-1]), ceiling[..., 0])
        np.testing.assert_array_equal(decode("icing", "u1")[0, 1, 2, :5], [255, 0, 0, 0, 1])
        self.assertTrue((decode("cb", "u1", shape[:-1]) == 255).all())

        mobile = mobile_data(self.cube, [], 55, 37, "Тест")
        self.assertEqual(mobile["n"], 3)
        self.assertEqual(mobile["grid"], (55, 37))
        fields = mobile
        np.testing.assert_array_equal(decode("ceiling", dims=shape[:-1]), ceiling[..., 0])
        np.testing.assert_array_equal(decode("icing", "u1")[0, 1, 2, :5], [255, 0, 0, 0, 1])
        np.testing.assert_array_equal(decode("cloud", "u1")[0, 1, 2, :5], [255, 255, 255, 255, 72])

        self.cube.weather["cloud_pct"] = cloud[..., 0]
        with self.assertRaisesRegex(ValueError, "cloud_pct"):
            viewer_html(self.cube, 55, 37, "Тест", "GFS")

    @patch("approach_viewer._background", return_value=("AAAA", False))
    def test_ceiling_thresholds_shared_by_both_views_before_rounding(self, _background):
        shape = self.cube.ranks.shape
        cloud = np.zeros(shape)
        ceiling = np.zeros(shape)
        # Adjacent values round to the same float32. Their colours must still differ.
        ceiling[0, 0] = np.array([100.249999, 100.25, 450, 450.000001, np.inf, np.nan])[:, None]
        ceiling[0, 1, 0] = -1
        self.cube.weather = dict(ceiling_m=ceiling, cloud_pct=cloud, icing=cloud)
        prefs = Settings(ceiling=(100.25, 450))
        page = viewer_html(self.cube, 55, 37, "Тест", "GFS", prefs=prefs).decode()
        scale = json.loads(page.split("const data=", 1)[1].split(";\n", 1)[0])["ceilingScale"]
        mobile = mobile_data(self.cube, [], 55, 37, "Тест", prefs=prefs)
        self.assertEqual(scale, mobile["ceilingScale"])
        self.assertEqual(list(base64.b64decode(scale["bins"])[:7]), [0, 1, 1, 2, 3, 4, 4])
        self.assertEqual(scale["labels"], [
            "< 100,25 м", "100,25–450 м", "> 450 м", "Нет потолка", "Нет данных",
        ])
        self.assertIn("только у земли", scale["note"])
        disabled = mobile_data(self.cube, [], 55, 37, "Тест", prefs=prefs.edit("ceiling=off"))
        self.assertIn("отключён", disabled["ceilingScale"]["note"])
        self.assertEqual(disabled["ceilingScale"]["bins"], scale["bins"])

    def test_directions_rank_clear_then_total_keep_unknowns_and_selected_height(self):
        rows = [dict(sector=s, height=h, status="blocked", selected=h == 750)
                for s in range(12, 0, -1) for h in range(250, 5001, 250)]
        for r in rows:
            if r["sector"] in (1, 2, 4) and r["selected"]:
                r["status"] = "clear"
            elif r["sector"] == 4 and r["height"] == 500:
                r["status"] = "yellow"
            elif r["sector"] == 3:
                r["status"] = "yellow"
            elif r["sector"] == 5:
                r["status"] = "unknown"
        ranking = rank_directions(rows)
        self.assertEqual(len(ranking), 12)
        self.assertEqual([item["sector"] for item in ranking[:5]], [4, 1, 2, 3, 5])
        self.assertEqual(ranking[0], dict(sector=4, height=750, clear=1, total=2, unknown=0))
        self.assertEqual(ranking[4], dict(sector=5, height=750, clear=0, total=0, unknown=20))
        self.assertFalse(rank_directions([]))

    @patch("approach_viewer._background", return_value=("AAAA", False))
    def test_time_matrix_retains_unknowns_and_replaces_static_time_png(self, _background):
        profile = np.zeros((6, 20))
        profile[0, :3] = [np.nan, 1, 0]
        track = dict(start=datetime(2026, 12, 26, 23, 50, tzinfo=timezone.utc),
                     speed=150, climb=1.5, descent=2, height=[500]*6, km=np.arange(50, -1, -10),
                     azimuth=[2]*6, sector=[1]*6, severity=[0, 0, 1, 1, 0, 0],
                     elapsed=np.arange(6)*240, cloud_pct=profile*76.12,
                     icing=profile, turbulence=profile, ceiling_m=[np.nan, np.inf, 0, 200, 500, 650])
        rows = [dict(sector=s, height=z, status="blocked", km=0, reason="обледенение",
                     track=None, selected=z == 500, focus=False, code="icing")
                for s in range(1, 13) for z in range(250, 5001, 250)]
        rows[1].update(track=track, status="yellow", focus=True, reason="", km=None)
        rows[-1].update(reason="</script><script>alert(1)</script>", status="unknown", km=None)
        png = b"do not duplicate"
        page = viewer_html(self.cube, 55, 37, "Тест", "GFS", rows=rows, time_png=png).decode()
        self.assertEqual(page.count("</script>"), 1)
        self.assertEqual(page.count("url(data:image/png;base64,AAAA)"), 1)
        self.assertNotIn(base64.b64encode(png).decode(), page)
        self.assertLess(page.index('id="time-grid"'), page.index('id="layers"'))
        data = json.loads(page.split("const data=", 1)[1].split(";\n", 1)[0])["rows"]
        self.assertEqual(len(data), 240)
        self.assertEqual(data[0]["km"], 0)
        self.assertEqual(data[0]["label"], "Путь не найден")
        self.assertIn("10–0 км от центра · Обледенение", data[0]["detail"])
        self.assertNotIn("Разрыв", page)
        self.assertNotIn("не подтверждает возможность", page)
        self.assertIsNone(data[-1]["km"])
        self.assertEqual(data[-1]["reason"], rows[-1]["reason"])
        packed = data[1]["track"]
        self.assertEqual(packed["start"], int(track["start"].timestamp())*1000)
        self.assertEqual(base64.b64decode(packed["cloud"])[:3], bytes([255, 76, 0]))
        self.assertEqual(base64.b64decode(packed["flags"])[:3], bytes([10, 5, 0]))
        np.testing.assert_array_equal(np.frombuffer(base64.b64decode(packed["base"]), "<f4"),
                                      track["ceiling_m"])

        old_page = viewer_html(self.cube, 55, 37, "Тест", "GFS", time_png=png).decode()
        self.assertIn(base64.b64encode(png).decode(), old_page)
        self.assertNotIn('id="time-grid"', old_page)
