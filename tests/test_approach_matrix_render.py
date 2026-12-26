from datetime import datetime, timezone
from io import BytesIO
import unittest
from unittest.mock import patch

import numpy as np
from matplotlib.patches import Wedge
from PIL import Image

from approach_matrix_render import CODES, STATUS, _comparison, _matrix, render_matrix
from approach_settings import Settings


def _rows():
    cloud, ice, turb = np.zeros((3, 6, 20))
    cloud[0, 0] = 93
    cloud[2, 5] = np.nan
    ice[2, 7] = turb[3, 6] = 1
    track = dict(km=np.arange(50, -1, -10), height=np.arange(1500, 0, -250),
                 sector=np.array([12, 12, 1, 1, 1, 0]), severity=np.array([0, 0, 0, 0, 0, 1]),
                 start=datetime(2026, 12, 31, 23, 55, tzinfo=timezone.utc), elapsed=np.arange(6)*120,
                 cloud_pct=cloud, icing=ice, turbulence=turb, ceiling_m=[340, np.nan, 250, np.inf, 6500, 270])
    rows = []
    for s in range(1, 13):
        for h in range(250, 5001, 250):
            example = s == 12 and h == 1500
            status = "yellow" if example else "unknown" if s == 2 else "blocked"
            rows.append(dict(sector=s, height=h, selected=h == 1500, status=status,
                             code={"yellow": "cross", "unknown": "missing", "blocked": "icing"}[status],
                             reason="", km=None if s == 2 else 0, track=track if example else None))
    return rows


class MatrixRenderTests(unittest.TestCase):
    args = ("Москва", "GFS 0.25°  •  31.12 18 UTC", Settings(radius=50))

    def test_ascending_heights_draw_top_down_and_balance_uses_all_levels(self):
        rows = _rows()
        rows[19].update(status="clear", code="", km=None)
        with patch("approach_matrix_render._png", side_effect=lambda fig: fig):
            fig = _matrix(rows, *self.args)
        texts = [a.get_text() for a in fig.texts]
        self.assertIn("Без срабатываний  1", texts)
        self.assertIn("С жёлтыми участками  1", texts)
        self.assertIn("Путь не найден  218", texts)
        self.assertIn("Нет оценки  20", texts)
        self.assertIn("Боковой ветер", texts)
        self.assertIn("ССЗ", texts)
        self.assertIn("До центра   2 из 240", texts)
        y = {a.get_text(): a.get_position()[1] for a in fig.texts}
        self.assertEqual(y["✓"], y["5000"])
        self.assertGreater(max(a.get_position()[1] for a in fig.texts if a.get_text() == "Бок"), y["1500"])
        self.assertEqual(texts.count("10–0"), 219)
        self.assertNotIn("Разрыв", " ".join(texts))
        self.assertGreater(y["5000"], y["250"])

    def test_comparison_preserves_time_rollover_sector_change_and_weather_gaps(self):
        rows = _rows()
        example = next(row for row in rows if row["status"] == "yellow")
        example.update(code="head", first_code="cross",
                       sample={"value": 6.34, "height": 250, "speed": 10.2, "direction": 273})
        with patch("approach_matrix_render._png", side_effect=lambda fig: fig):
            fig = _comparison(rows, *self.args)
        texts = [a.get_text() for a in fig.texts]
        self.assertIn("23:55–00:05 (+1)", texts)
        self.assertIn("→ Москва", texts)
        self.assertIn("ССЗ · 330°", texts)
        self.assertIn("Вход 1500 м", texts)
        self.assertIn("В центре 250 м", texts)
        self.assertIn("До центра   1 / 20 высот", texts)
        self.assertIn("До центра   1 из 240", texts)
        self.assertIn("Нет оценки", texts)
        self.assertIn("Без оценки   20 / 20 высот", texts)
        self.assertIn("Впервые на 10–0 км", texts)
        self.assertEqual(texts.count("Путь не найден"), 10)
        angles = [(a.theta1 + a.theta2) / 2 for a in fig.artists if isinstance(a, Wedge)]
        self.assertEqual(angles, list(range(90, -270, -30)))
        self.assertIn("Не хватает данных", texts)
        self.assertTrue(any("Боковой ветер 6,34 м/с · диапазон 4…7" in text for text in texts))
        self.assertIn("В диапазоне · 250 м · ветер от 273° · 10,2 м/с", texts)
        self.assertTrue(any("максимум" in text and "минимум" in text for text in texts))
        self.assertEqual(texts.count("Участок 10–0 км"), 10)
        self.assertIn("Обледенение", texts)
        self.assertEqual(texts.count("12"), 2)
        self.assertEqual(texts.count("01"), 2)
        cross, bar = fig.axes
        self.assertEqual(cross.get_xlim(), (50, 0))
        # A figure-level opaque row background must sit below the weather axes.
        center = (cross.bbox.x0 + cross.bbox.width/2, cross.bbox.y0 + cross.bbox.height/2)
        backgrounds = [patch for patch in fig.artists if patch.contains_point(center)]
        self.assertTrue(backgrounds)
        self.assertTrue(all(patch.get_zorder() < cross.get_zorder() for patch in backgrounds))
        values = cross.collections[0].get_array()
        self.assertEqual(values[0, 0], 93)
        self.assertTrue(values.mask[5, 2])
        self.assertEqual(sum(bool(a.get_hatch()) for a in cross.collections), 3)
        np.testing.assert_equal(cross.lines[0].get_ydata(), np.arange(1500, 0, -250))

    def test_all_blocked_does_not_draw_fictitious_weather(self):
        rows = _rows()
        for i, row in enumerate(rows):
            row.update(track=None, status="blocked", code=list(CODES)[i % len(CODES)])
        with patch("approach_matrix_render._png", side_effect=lambda fig: fig):
            fig = _comparison(rows, *self.args)
        self.assertFalse(fig.axes)
        self.assertTrue(any("разрезов нет" in t.get_text() for t in fig.texts))

    def test_twelve_profiles_long_labels_fit_without_overlap(self):
        rows = _rows()
        example = next(row for row in rows if row["status"] == "yellow")
        for row in rows:
            if row["selected"]:
                row.update(status="yellow", code="cross", km=0, track=example["track"],
                           sample={"value": 6.34, "height": 4250, "speed": 13.53, "direction": 270})
        with patch("approach_matrix_render._png", side_effect=lambda fig: fig):
            fig = _comparison(rows, "Длинное название населённого пункта" * 2, *self.args[1:])
        self.assertEqual(len(fig.axes), 13)
        self.assertLess(sum(fig.canvas.get_width_height()), 10000)
        renderer = fig.canvas.get_renderer()
        labels = [(text.get_text(), text.get_window_extent(renderer)) for text in fig.texts if text.get_text()]
        for i, (label, box) in enumerate(labels):
            self.assertTrue(fig.bbox.contains(*box.min) and fig.bbox.contains(*box.max), label)
            for other, bounds in labels[:i]:
                self.assertFalse(box.overlaps(bounds), (label, other))

    def test_png_pair_all_four_status_colors_and_wide_location(self):
        rows = _rows()
        rows[0].update(status="clear", code="", km=None)
        matrix, comparison = render_matrix(rows, "Длинное название населённого пункта" * 2, *self.args[1:])
        for png in (matrix, comparison):
            with Image.open(BytesIO(png)) as im:
                self.assertEqual(im.format, "PNG")
                self.assertGreater(im.width, 1600)
                self.assertGreater(im.height, im.width)
                if png is matrix:
                    colors = im.convert("RGB").getcolors(maxcolors=100000)
                    present = {bytes(rgb).hex() for count, rgb in colors if count > 100}
                    for color, _ in STATUS.values():
                        self.assertIn(color[1:].lower(), present)
