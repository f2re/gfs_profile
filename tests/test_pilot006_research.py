from __future__ import annotations

import csv
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from gfs_core import GfsRun, GfsProfileError
from icing_config import ICING_LEVELS_HPA
from icing_io import IcingInput
from icing_meteorology import compute_icing_fields
from icing_research import column_from_input, map_point_column, point_request, route_columns, route_rows, write_research_csv


def inputs(*, lead=24):
    p = np.asarray(ICING_LEVELS_HPA, float)
    n = len(p)
    shape = (n, 2, 2)
    def fill(v):
        return np.full(shape, v, dtype=float)
    z = np.broadcast_to((np.arange(n) * 250.0)[:, None, None], shape).copy()
    t = fill(265.15)
    e = 610.94 * np.exp(17.625 * -8.2 / (243.04 - 8.2))
    q = np.broadcast_to((.622 * e / (p * 100 - .378 * e))[:, None, None], shape).copy()
    fields = dict(pressure_hpa=p, temperature_k=t, specific_humidity=q, height_gpm=z,
                  cloud_water_kgkg=fill(.0002), cloud_fraction_pct=fill(100),
                  cloud_ice_kgkg=fill(0), rain_water_kgkg=fill(0), vertical_velocity_pas=fill(0),
                  surface_pressure_pa=np.full((2, 2), 101000.0), surface_height_m=np.full((2, 2), -10.0))
    return IcingInput(np.array([[55.75, 55.75], [55.50, 55.50]]),
                      np.array([[37.5, 37.75], [37.5, 37.75]]),
                      fields, GfsRun("20261207", "06"), lead, (Path("a"), Path("s")))


def route(case, *, repeat=False):
    point = SimpleNamespace(index=0, grid_lat=55.75, grid_lon=37.5, lead_hour=case.lead,
                            valid_time_utc=case.run.run_datetime_utc + timedelta(hours=case.lead))
    points = [point]
    if repeat:
        points.append(SimpleNamespace(**{**vars(point), "index": 1}))
    return SimpleNamespace(run=case.run, waypoints=points, levels_hpa=ICING_LEVELS_HPA,
                           icing_score=np.ones((len(ICING_LEVELS_HPA), len(points))))


class Pilot006ResearchTests(unittest.TestCase):
    def test_map_and_route_same_node_and_reuse(self):
        case = inputs()
        calls = []
        def loader(req):
            calls.append(req)
            return case
        r = route(case, repeat=True)
        cols = route_columns(r, loader=loader)
        self.assertEqual(cols[0], map_point_column(case, (55.75, 37.5)))
        self.assertEqual(cols[0], cols[1])
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(cols[0].rows), len(ICING_LEVELS_HPA))
        self.assertEqual(calls[0].run, case.run)
        self.assertEqual(calls[0].lead, case.lead)
        self.assertTrue(all(row["godske_cloud_overlap_node"] == 1 for row in cols[0].rows))
        self.assertEqual(r.icing_score[0, 0], 1)

    def test_rain_not_cloud_water(self):
        case = inputs()
        case.fields["cloud_water_kgkg"][:] = 0
        case.fields["rain_water_kgkg"][:] = .0003
        rows = column_from_input(case, 55.75, 37.5).rows
        self.assertEqual(rows[0]["cloud_liquid_screened_gm3"], 0)
        self.assertEqual(rows[0]["sfip_index_0_100"], 0)
        self.assertEqual(rows[0]["cold_rain"], 1)
        self.assertGreater(rows[0]["rain_water_gm3"], .2)

    def test_missing_velocity_independent_of_cloud_geometry(self):
        case = inputs()
        case.fields["vertical_velocity_pas"][4, 0, 0] = np.nan
        row = column_from_input(case, 55.75, 37.5).rows[4]
        self.assertEqual(row["sfip_index_0_100"], "")
        self.assertGreater(row["cloud_liquid_screened_gm3"], 0)
        self.assertEqual(row["godske_cloud_overlap_node"], 1)
        self.assertEqual(row["column_sfip_partial"], 1)

    def test_conflict_is_unknown_not_clear(self):
        case = inputs()
        case.fields["cloud_fraction_pct"][0, 0, 0] = 0
        row = column_from_input(case, 55.75, 37.5).rows[0]
        self.assertEqual(row["cloud_water_conflict"], 1)
        self.assertEqual(row["cloud_liquid_screened_gm3"], "")
        self.assertEqual(row["sfip_index_0_100"], "")
        self.assertEqual(row["column_cloud_partial"], 1)

    def test_strict_terrain_only_opt_in(self):
        case = inputs()
        case.fields["surface_height_m"][:] = .5
        legacy = compute_icing_fields(**case.fields)
        strict = compute_icing_fields(**case.fields, strict_terrain=True)
        self.assertTrue(legacy["cloud_liquid_valid_above_ground"][0, 0, 0])
        self.assertFalse(strict["cloud_liquid_valid_above_ground"][0, 0, 0])
        row = column_from_input(case, 55.75, 37.5).rows[0]
        self.assertEqual(row["terrain_status"], "below_ground")
        self.assertEqual(row["sfip_index_0_100"], "")

    def test_unknown_terrain_and_missing_species(self):
        case = inputs()
        case.fields["surface_height_m"][0, 0] = np.nan
        row = column_from_input(case, 55.75, 37.5).rows[0]
        self.assertEqual(row["terrain_status"], "unknown")
        self.assertEqual(row["in_route_domain"], "")
        self.assertEqual(row["cloud_liquid_screened_gm3"], "")
        for kind in ("cloud", "godske", "sfip"):
            self.assertEqual(row[f"column_{kind}_status"], "unavailable")
            self.assertEqual(row[f"column_{kind}_partial"], 1)
        case = inputs()
        del case.fields["cloud_water_kgkg"]
        row = column_from_input(case, 55.75, 37.5).rows[0]
        self.assertEqual(row["godske_m8d20"], 1)
        self.assertEqual(row["cloud_liquid_screened_gm3"], "")

    def test_below_ground_is_not_a_missing_above_ground_sample(self):
        case = inputs()
        case.fields["surface_height_m"][:] = .5
        row = column_from_input(case, 55.75, 37.5).rows[1]
        self.assertEqual(row["column_cloud_status"], "complete_sampled")
        self.assertEqual(row["column_godske_status"], "complete_sampled")
        self.assertEqual(row["column_sfip_status"], "complete_sampled")
        self.assertEqual(row["column_cloud_partial"], 0)

    def test_dateline_tile_never_crosses_normalization_seam(self):
        case = inputs()
        for width in (.25, .5):
            req = point_request(case.run, case.lead, 55.75, 179.75, width=width)
            self.assertEqual(req.bbox[1], 179.75)
            self.assertEqual(req.bbox[1] - req.bbox[0], width)
            self.assertEqual(req.point, (55.75, 179.75))

    def test_no_nearest_or_stale_substitution(self):
        case = inputs()
        with self.assertRaises(GfsProfileError):
            column_from_input(case, 55.8, 37.5)
        with self.assertRaises(GfsProfileError):
            route_columns(route(case), loader=lambda req: inputs(lead=27))

    def test_bad_thermo_is_not_a_known_density(self):
        case = inputs()
        case.fields["specific_humidity"][0, 0, 0] = -0.01
        row = column_from_input(case, 55.75, 37.5).rows[0]
        self.assertEqual(row["terrain_status"], "present")
        self.assertEqual(row["density_kgm3"], "")
        self.assertEqual(row["rh_water_pct"], "")
        self.assertEqual(row["upward_velocity_ms"], "")
        self.assertEqual(row["cloud_liquid_gm3"], "")

    def test_csv_preserves_missing_and_legacy_score(self):
        case = inputs()
        case.fields["vertical_velocity_pas"][0, 0, 0] = np.nan
        rows = route_rows(route(case), loader=lambda req: case)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "research.csv"
            write_research_csv(path, rows)
            with path.open(encoding="utf-8-sig") as f:
                first = next(csv.DictReader(f))
        self.assertEqual(first["sfip_index_0_100"], "")
        self.assertEqual(float(first["legacy_icing_score_0_3"]), 1)
        self.assertEqual(first["grid_lat"], "55.75")
        self.assertEqual(first["run_date"], case.run.date)


class Pilot006PackingTests(unittest.TestCase):
    def test_packing_intervals_are_not_arbitrary_epsilon(self):
        from pilot006_live_smoke import packing_intervals_overlap
        self.assertTrue(packing_intervals_overlap(1., 1., None, None))
        self.assertTrue(packing_intervals_overlap(1., 1.125, .0625, .0625))
        self.assertFalse(packing_intervals_overlap(1., 1.25, .0625, .0625))
        self.assertFalse(packing_intervals_overlap(1., 1.125, None, .125))
        self.assertFalse(packing_intervals_overlap(1., 1.125, -.1, .2))
        self.assertFalse(packing_intervals_overlap(np.nan, np.nan, 1., 1.))

    def test_cfgrib_cast_not_generic_tolerance(self):
        from pilot006_live_smoke import _decoded_matches
        value = 24.699374
        self.assertTrue(_decoded_matches(float(np.float32(value)), value))
        self.assertTrue(_decoded_matches(value, value))
        self.assertFalse(_decoded_matches(value + .001, value))
        self.assertTrue(_decoded_matches("", None))
        self.assertFalse(_decoded_matches("", value))


class Pilot006ServiceIntegrationTests(unittest.TestCase):
    def test_map_opt_in_sidecar_and_default_unchanged(self):
        from icing_config import IcingRequest
        from messenger.icing_service import build_icing_product_result
        from messenger.profile_service import cleanup_product_result

        case = inputs()
        request = IcingRequest(run=case.run, lead=case.lead, bbox=(37.5, 37.75, 55.5, 55.75),
                               point=(55.75, 37.5))
        def render(*args, **kwargs):
            kwargs["output_path"].write_bytes(b"fixture")
        with tempfile.TemporaryDirectory() as d, patch("messenger.icing_service.CACHE_DIR", Path(d)):
            default = build_icing_product_result(request, input_loader=lambda *a, **k: case, renderer=render)
            candidate = build_icing_product_result(request, input_loader=lambda *a, **k: case, renderer=render,
                                                   include_icing_research=True)
            try:
                self.assertEqual([a.kind for a in default.attachments], ["image"])
                self.assertEqual([a.kind for a in candidate.attachments], ["image", "file"])
                self.assertEqual(default.summary, candidate.summary)
                self.assertNotIn("icing_research", default.metadata)
                self.assertFalse(candidate.metadata["icing_research"]["operational"])
                with candidate.attachments[1].path.open(encoding="utf-8-sig") as f:
                    rows = list(csv.DictReader(f))
                self.assertEqual(len(rows), len(ICING_LEVELS_HPA))
                self.assertEqual(rows[0]["run_date"], case.run.date)
            finally:
                cleanup_product_result(default)
                cleanup_product_result(candidate)

    def test_map_research_rejects_mismatched_input_time(self):
        from icing_config import IcingRequest
        from messenger.icing_service import build_icing_product_result
        case = inputs(lead=27)
        request = IcingRequest(run=case.run, lead=24, bbox=(37.5, 37.75, 55.5, 55.75),
                               point=(55.75, 37.5))
        with self.assertRaises(ValueError):
            build_icing_product_result(request, input_loader=lambda *a, **k: case, include_icing_research=True)

    def test_route_opt_in_sidecar_and_failure_cleanup(self):
        from geocode import GeoPoint
        from messenger.contracts import ProductAttachment
        from messenger.route_service import build_route_product_result
        from messenger.profile_service import cleanup_product_result

        case = inputs()
        origin = GeoPoint(55.75, 37.5, "A", "test")
        destination = GeoPoint(55.75, 37.75, "B", "test")
        fake = route(case)
        with tempfile.TemporaryDirectory() as d:
            png, legacy_csv = Path(d) / "route.png", Path(d) / "route.csv"
            def write_png(data):
                png.write_bytes(b"fixture")
                return [ProductAttachment("image", png, png.name, "page", "image/png")]
            def write_csv(data):
                legacy_csv.write_text("legacy", encoding="utf-8")
                return legacy_csv
            with (
                patch("messenger.route_service.build_route_profile_data", return_value=fake),
                patch("messenger.route_service.write_route_outputs", side_effect=write_png),
                patch("messenger.route_service.write_route_csv", side_effect=write_csv),
                patch("messenger.route_service.route_summary", return_value="legacy"),
                patch("messenger.route_service.route_terrain_metadata", return_value=None),
                patch("icing_research.load_icing_input", return_value=case) as load,
            ):
                default = build_route_product_result(origin, destination, run=case.run)
                self.assertEqual([a.kind for a in default.attachments], ["image", "file"])
                load.assert_not_called()
                cleanup_product_result(default)
                candidate = build_route_product_result(origin, destination, run=case.run, include_icing_research=True)
                try:
                    self.assertEqual([a.kind for a in candidate.attachments], ["image", "file", "file"])
                    self.assertEqual(candidate.summary, "legacy")
                    self.assertEqual(legacy_csv.read_text(encoding="utf-8"), "legacy")
                    self.assertEqual(candidate.metadata["icing_research"]["rows"], len(ICING_LEVELS_HPA))
                    load.assert_called_once()
                finally:
                    cleanup_product_result(candidate)
                load.side_effect = GfsProfileError("fixture failure")
                with self.assertRaises(GfsProfileError):
                    build_route_product_result(origin, destination, run=case.run, include_icing_research=True)
                self.assertEqual(list(Path(d).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
