import base64
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from approach_viewer import viewer_html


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

        self.cube.weather["cloud_pct"] = cloud[..., 0]
        with self.assertRaisesRegex(ValueError, "cloud_pct"):
            viewer_html(self.cube, 55, 37, "Тест", "GFS")
