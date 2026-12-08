from __future__ import annotations

import csv
import io
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np

from cloudgram_plot import CloudgramRow, _pro_cell
from route_profile import route_csv_text


class RouteCeilingOutputTests(unittest.TestCase):
    def test_cloudgram_render_distinguishes_absence_and_unknown(self):
        row = CloudgramRow("ceiling", "ВНГО AGL", "м")
        def render(value, raw):
            return _pro_cell(row, SimpleNamespace(ceiling_m=value, ceiling_msl_gpm=raw))
        self.assertEqual(render(None, 20000)[1], "нет")
        self.assertEqual(render(None, None)[1], "—")
        self.assertEqual(render(None, 1e20)[1], "—")
        self.assertEqual(render(0, 0)[1], "0")
        self.assertEqual(render(850, 850)[1], "850")
        self.assertNotEqual(render(None, 20000)[0], render(None, None)[0])

    def test_csv_preserves_legacy_numeric_field_and_explicit_status(self):
        surfaces = [
            SimpleNamespace(ceiling_m=0, ceiling_msl_gpm=0, phenomena="—", visibility_km=20, cape_jkg=0, cb_score=0),
            SimpleNamespace(ceiling_m=None, ceiling_msl_gpm=20000, phenomena="—", visibility_km=20, cape_jkg=0, cb_score=0),
            SimpleNamespace(ceiling_m=None, ceiling_msl_gpm=None, phenomena="—", visibility_km=20, cape_jkg=0, cb_score=0),
        ]
        points = tuple(
            SimpleNamespace(
                index=i, distance_km=50*i, elapsed_hours=i/6, lead_hour=24,
                valid_time_utc=datetime(2026, 12, 8, tzinfo=timezone.utc),
                lat=55+i/4, lon=37, grid_lat=55+i/4, grid_lon=37,
                surface=surface, risk_score=0, risk_reasons=(),
            )
            for i, surface in enumerate(surfaces)
        )
        arrays = np.zeros((1, len(points)))
        data = SimpleNamespace(
            run=SimpleNamespace(run_datetime_utc=datetime(2026, 12, 7, tzinfo=timezone.utc)),
            departure_lead=24,
            levels_hpa=(1000,), waypoints=points, height_m=arrays, temperature_c=arrays,
            humidity_pct=arrays, wind_speed_ms=arrays, wind_dir_deg=arrays,
            icing_score=arrays, turbulence_score=arrays,
        )
        reader = csv.DictReader(io.StringIO(route_csv_text(data)))
        rows = list(reader)
        self.assertIn("ceiling_status", reader.fieldnames)
        self.assertEqual(reader.fieldnames[-13:-8], ["level_status", "height_above_model_surface_gpm", "surface_zg_gpm", "surface_pressure_hpa", "route_domain_status"])
        self.assertEqual(reader.fieldnames[-8:], ["icing_known", "turbulence_known", "route_risk_complete", "route_missing_fields", "arrival_utc", "route_risk_available", "icing_method", "surface_precip_source"])
        self.assertEqual([row["ceiling_m"] for row in rows], ["0", "", ""])
        self.assertEqual([row["ceiling_status"] for row in rows], ["present", "absent", "unknown"])
        self.assertTrue(all(None not in row for row in rows))


if __name__ == "__main__":
    unittest.main()
