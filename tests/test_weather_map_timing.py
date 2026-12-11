from __future__ import annotations

import copy
import unittest
from datetime import datetime, timedelta, timezone

import numpy as np

from tests.test_route_weather_render import fixture
from weather_map_timing import first_signal_timing, region_signal_state, route_signal_timings, point_signal_timings


class WeatherMapTimingTest(unittest.TestCase):
    def test_sample_window_and_unknown_gap_have_different_meaning(self):
        start = datetime(2026, 12, 11, tzinfo=timezone.utc)
        times = [start+timedelta(hours=i*3) for i in range(4)]
        found = first_signal_timing(times, [False, False, True, True])
        self.assertEqual(found["status"], "between_frames")
        self.assertEqual(found["previous_valid_utc"], times[1].isoformat())
        self.assertEqual(found["first_valid_utc"], times[2].isoformat())
        gap = first_signal_timing(times, [None, False, True, True])
        self.assertEqual(gap["status"], "first_detected")
        self.assertIsNone(gap["previous_valid_utc"])
        self.assertIn("пропуски", gap["text"])
        self.assertEqual(first_signal_timing(times, [True, None, False, True])["status"], "present_at_start")
        self.assertEqual(first_signal_timing(times, [False]*4)["status"], "not_detected")
        self.assertEqual(first_signal_timing(times, [False, False, None, False])["status"], "unknown")
        with self.assertRaises(ValueError):
            first_signal_timing(times[::-1], [False]*4)

    def test_positive_survives_missing_neighbour_but_absence_does_not(self):
        region = [True, True, False]
        self.assertIs(region_signal_state([True, False, False], [True, False, False], region), True)
        self.assertIsNone(region_signal_state([False]*3, [True, False, False], region))
        self.assertIs(region_signal_state([False, False, True], [True]*3, region), False)
        self.assertIsNone(region_signal_state([False]*3, [True]*3, [False]*3))

    def test_route_approaching_zone_is_not_yet_a_corridor_signal(self):
        data = fixture("wind", count=3)
        for frame in data.frames:
            frame.fields["gust_ms"][:] = 5
            frame.corridor_mask[:] = False
            frame.corridor_mask[:, 2] = True
        data.frames[0].fields["gust_ms"][:, 0] = 22
        data.frames[1].fields["gust_ms"][:, 1] = 22
        data.frames[2].fields["gust_ms"][:, 2] = 22
        row = next(row for row in route_signal_timings(data) if row["id"] == "wind")
        self.assertEqual(row["states"], [False, False, True])
        self.assertEqual(row["first_index"], 2)
        data.request["context"] = 1000
        self.assertEqual(row, next(row for row in route_signal_timings(data) if row["id"] == "wind"))
        data.frames[1].fields["gust_ms"][1, 2] = np.nan
        self.assertEqual(next(row for row in route_signal_timings(data) if row["id"] == "wind")["status"], "first_detected")

    def test_ground_and_partial_icing_do_not_create_clear_assessment(self):
        data = fixture("icing", count=2)
        for frame in data.frames:
            frame.fields["icing_index"][:] = 0
            frame.fields["ground_mask"][:] = True
        row = next(row for row in route_signal_timings(data) if row["id"] == "icing")
        self.assertEqual(row["status"], "below_ground")
        self.assertIn("под землёй", row["text"])
        self.assertNotIn("пропуски", row["text"])
        for frame in data.frames:
            frame.fields["ground_mask"][:] = False
            frame.metadata["icing_partial"] = np.ones_like(frame.lat, dtype=bool)
        self.assertEqual(next(row for row in route_signal_timings(data) if row["id"] == "icing")["status"], "unknown")

    def test_point_uses_nearest_node_and_instant_rate_not_regional_accumulation(self):
        when = datetime(2026, 12, 11, tzinfo=timezone.utc)
        first = {"valid_time": when, "dist": np.array([[30., 4.], [40., 50.]]),
                 "mask": np.ones((2, 2), bool), "lat": np.full((2, 2), 55.75), "lon": np.full((2, 2), 37.5),
                 "precip_rate_mmh": np.array([[5., 0.], [0., 0.]]), "precip": np.full((2, 2), 10.),
                 "visibility": np.full((2, 2), 10.)}
        second = copy.deepcopy(first)
        second["valid_time"] += timedelta(hours=3)
        second["precip_rate_mmh"][0, 1] = .2
        result = point_signal_timings([first, second])
        rain = result["rows"][0]
        self.assertEqual(result["grid_distance_km"], 4.)
        self.assertEqual(rain["states"], [False, True])
        self.assertEqual(rain["status"], "between_frames")
        self.assertEqual(result["rows"][1]["status"], "unknown", "missing convection cannot prove absence at wet times")


if __name__ == "__main__":
    unittest.main()
