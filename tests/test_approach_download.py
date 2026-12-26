"""NOMADS subset failures, atomic cache publication and recovery."""
from contextlib import ExitStack
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests

import approach_data
from gfs_core import GfsProfileError, GfsRun
from icing_io import IcingCancelled
from tests.test_icing_io import framed_bytes


def response(status, body=b""):
    r = requests.Response()
    r.status_code = status
    r.url = "https://example.invalid/cgi-bin/filter?var_TMP=on"
    r._content = body
    r._content_consumed = True
    return r


class ApproachDownloadTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch("icing_io._split_hint", (None, 0.0)))
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        for module in ("icing_io", "route_weather_io"):
            stack.enter_context(patch(module + ".CACHE_DIR", self.root))
        stack.enter_context(patch("approach_data.NOMADS_BASE", "https://example.invalid"))
        stack.enter_context(patch("approach_data.forecast_file_exists", return_value=True))
        self.get = stack.enter_context(patch("icing_io.requests.get"))
        self.read = stack.enter_context(patch("approach_data.read_approach",
                                               side_effect=lambda path, *_: path.read_bytes()))
        self.cycle = GfsRun("20261226", "00")
        self.cancel = threading.Event()

    def fetch(self, progress=None):
        return approach_data.fetch_approach([(57.25, 25.), (62.75, 35.75)], 24, progress,
                                            run=self.cycle, cancel_event=self.cancel)

    def test_http_500_splits_same_region_run_and_lead_and_reuses_cache(self):
        upper, low = framed_bytes(b"upper"), framed_bytes(b"low")
        self.get.side_effect = [response(500), response(200, upper), response(200, low)]
        for _ in range(2):
            self.assertEqual(self.fetch(), (self.cycle.run_datetime_utc, upper + low))
        full, pressure, surface = [parse_qs(urlsplit(c.args[0]).query, keep_blank_values=True)
                                   for c in self.get.call_args_list]
        for q in (full, pressure, surface):
            self.assertEqual(q["file"], ["gfs.t00z.pgrb2.0p25.f024"])
            self.assertEqual(q["dir"], ["/gfs.20261226/00/atmos"])
            self.assertIn("subregion", q)
            self.assertEqual([float(q[k][0]) for k in ("leftlon", "rightlon", "bottomlat", "toplat")],
                             [24.75, 36, 57, 63])
        self.assertEqual(pressure | surface, full)
        self.assertNotIn("lev_surface", pressure)
        self.assertNotIn("lev_850_mb", surface)
        for q in (full, pressure):
            self.assertNotIn("var_CLMR", q)
            self.assertTrue({"var_CLWMR", "var_VVEL", "lev_850_mb"} <= q.keys())
        self.assertTrue({"lev_cloud_ceiling", "lev_surface", "var_RH", "var_CPRAT"} <= surface.keys())
        self.assertEqual(len(list(self.root.rglob("*.grib2"))), 1)

    def test_skip_failed_filter_only_for_same_area_cycle_and_short_window(self):
        self.get.side_effect = [response(500)] + [response(200, framed_bytes()) for _ in range(7)]
        points = [(57.25, 25.), (62.75, 35.75)]
        with patch("icing_io.time.monotonic", return_value=100):
            self.fetch()
            approach_data.fetch_approach(points, 25, run=self.cycle)
            approach_data.fetch_approach([(60., 30.)], 26, run=self.cycle)
            approach_data.fetch_approach(points, 26, run=GfsRun("20261226", "06"))
        with patch("icing_io.time.monotonic", return_value=401):
            approach_data.fetch_approach(points, 27, run=self.cycle)
        queries = [parse_qs(urlsplit(c.args[0]).query) for c in self.get.call_args_list]
        self.assertEqual([("lev_surface" in q, "lev_850_mb" in q) for q in queries],
                         [(True, True), (False, True), (True, False), (False, True), (True, False),
                          (True, True), (True, True), (True, True)])
        for q in queries[3:5]:
            self.assertEqual(q["file"], ["gfs.t00z.pgrb2.0p25.f025"])

    def test_bad_second_part_does_not_publish_first(self):
        self.get.side_effect = [response(500), response(200, framed_bytes()), response(200, b"<html>")]
        with self.assertRaises(GfsProfileError):
            self.fetch()
        self.read.assert_not_called()
        self.assertFalse(list(self.root.rglob("*.grib2")))
        self.assertFalse(list(self.root.rglob("*.part")))

    def test_cancel_before_second_part(self):
        self.get.side_effect = [response(500), response(200, framed_bytes())]

        def progress(info):
            if "2/2" in info["message"]:
                self.cancel.set()
        with self.assertRaises(IcingCancelled):
            self.fetch(progress)
        self.assertEqual(self.get.call_count, 2)
        self.assertFalse(list(self.root.rglob("*.grib2")))

    def test_permanent_http_error_does_not_split_or_leak_url(self):
        self.get.return_value = response(403)
        with self.assertRaises(GfsProfileError) as error:
            self.fetch()
        self.get.assert_called_once()
        self.assertNotIn("http", str(error.exception))
        self.assertNotIn("var_TMP", str(error.exception))
        self.assertEqual(error.exception.__cause__.response.status_code, 403)

    def test_wait_between_actual_filter_requests_is_cancellable(self):
        def stop(info):
            if "Жду" in info["message"]:
                self.cancel.set()
        with patch("approach_data.NOMADS_BASE", "https://nomads.ncep.noaa.gov"), \
                patch("icing_io._next_filter_at", 10), patch("icing_io.time.monotonic", return_value=0), self.assertRaises(IcingCancelled):
            self.fetch(stop)
        self.get.assert_not_called()
