from __future__ import annotations

import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from matplotlib.colors import to_rgba

from gfs_core import GfsRun
from product_visual_style import GROUND, GROUND_TINT, MISSING, MUTED
from windgram_plot import _height_labels_by_level, _lead_guide_items, write_windgram_png
from windgram_product import WindgramCell, WindgramData

BASE_TIME = datetime(2026, 7, 3, tzinfo=timezone.utc)


def cell(lead: int, level: int, height_m: float | None) -> WindgramCell:
    return WindgramCell(
        lead_hour=lead,
        valid_time_utc=BASE_TIME + timedelta(hours=lead),
        pressure_hpa=level,
        height_m=height_m,
        temperature_c=0.0,
        relative_humidity_pct=50.0,
        u_wind_ms=1.0,
        v_wind_ms=1.0,
        wind_speed_ms=1.4,
        wind_dir_deg=225.0,
    )


class WindgramPlotTest(unittest.TestCase):
    def test_only_explicit_below_ground_has_ground_colour_and_key(self):
        for count in (3, 7):
            for has_ground in (False, True):
                with self.subTest(count=count, has_ground=has_ground):
                    leads = list(range(0, count * 3, 3))
                    cells = [cell(lead, 1000, None) for lead in leads]
                    cells[0] = replace(cells[0], wind_speed_ms=None)
                    if has_ground:
                        cells[1] = replace(cells[1], wind_speed_ms=None, level_status="below_ground")
                    data = WindgramData(
                        run=GfsRun("20260703", "00"), requested_lat=45., requested_lon=39.,
                        grid_lat=45., grid_lon=39., leads=leads, levels_hpa=[1000], cells=cells,
                    )
                    with patch("matplotlib.figure.Figure.savefig", autospec=True) as save:
                        write_windgram_png(data).unlink()
                    figure = save.call_args.args[0]
                    labels = {item.get_text(): item for item in figure.texts}
                    glyphs = {t.get_text(): t for ax in figure.axes for t in ax.texts}
                    colours = [p.get_facecolor() for ax in figure.axes for p in ax.patches]
                    self.assertEqual(glyphs["—"].get_color(), MUTED)
                    self.assertIn(to_rgba(MISSING), colours)
                    self.assertEqual("×" in glyphs, has_ground)
                    self.assertEqual(to_rgba(GROUND_TINT) in colours, has_ground)
                    self.assertEqual(any("Земля" in key for key in labels), has_ground)
                    if has_ground:
                        self.assertEqual(glyphs["×"].get_color(), GROUND)
                        key = next(item for text, item in labels.items() if "Земля" in text)
                        self.assertEqual(key.get_bbox_patch().get_facecolor(), to_rgba(GROUND_TINT))

    def test_height_labels_use_mean_height_over_all_leads(self) -> None:
        data = WindgramData(
            run=GfsRun("20260703", "00"),
            requested_lat=45.0,
            requested_lon=39.0,
            grid_lat=45.0,
            grid_lon=39.0,
            leads=[0, 6, 12],
            levels_hpa=[850, 700],
            cells=[
                cell(0, 850, 1400.0),
                cell(6, 850, 1600.0),
                cell(12, 850, 1900.0),
                cell(0, 700, 3000.0),
                cell(6, 700, None),
                cell(12, 700, 3300.0),
            ],
            param="wind",
        )

        labels = _height_labels_by_level(data)

        self.assertEqual(labels[850], "850\nZgср 1.6 км")
        self.assertEqual(labels[700], "700\nZgср 3.1 км")

    def test_day_guides_use_one_item_per_lead_not_per_level_cell(self) -> None:
        data = WindgramData(
            run=GfsRun("20260703", "00"),
            requested_lat=45.0,
            requested_lon=39.0,
            grid_lat=45.0,
            grid_lon=39.0,
            leads=[0, 6, 12],
            levels_hpa=[850, 700],
            cells=[
                cell(0, 850, 1400.0),
                cell(0, 700, 3000.0),
                cell(6, 850, 1600.0),
                cell(6, 700, 3100.0),
                cell(12, 850, 1900.0),
                cell(12, 700, 3300.0),
            ],
            param="wind",
        )

        guide_items = _lead_guide_items(data)

        self.assertEqual(len(guide_items), len(data.leads))
        self.assertEqual([item.valid_time_utc for item in guide_items], [BASE_TIME, BASE_TIME + timedelta(hours=6), BASE_TIME + timedelta(hours=12)])


if __name__ == "__main__":
    unittest.main()
