import math
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import numpy as np

import approach_data as data
from gfs_core import GfsProfileError, GfsRun

RUN = GfsRun("20261225", "18")
NODES = [(55.75, 37.5)]


def _fields():
    """Cold column above a 500 m plateau. The 1000 hPa sample is underground."""
    n = len(data.ICING_LEVELS_HPA)
    gh = np.arange(n, dtype=float) * 500 + 250
    fields = dict(sp=98000, orog=500, r2=93, ceiling=20000, vis=8000, conv=0, cape=0, cin=0,
                  cpr=0, prate=0, csnow=0, cfrzr=0, gust=8, u10=3, v10=-4, t2m=269)
    f = {key: np.array([value], dtype=float) for key, value in fields.items()}
    f["gh"] = gh[:, None]
    f["u"] = (gh[:, None] - 500) / 100
    f["u"][0] = -99
    for key, value in dict(v=1, t=268, q=.002, clwmr=.0002, tcc=70, w=-.5).items():
        f[key] = np.full((n, 1), float(value))
    return f


def read(fields):
    with patch.object(data, "_sample_fields", return_value=fields):
        return data.read_approach("subset", RUN, 24, NODES)[0]


class ApproachDataTest(unittest.TestCase):
    def test_single_regional_request_pinned_cycle(self):
        with patch.object(data, "forecast_file_exists", return_value=True) as check, \
                patch.object(data, "_download_region") as fetch, \
                patch.object(data, "read_approach", return_value=["ok"]):
            stamp, columns = data.fetch_approach(NODES * 4, 384, run=RUN)
        check.assert_called_once_with("20261225", "18", 384)
        fetch.assert_called_once()
        self.assertEqual((stamp, columns), (RUN.run_datetime_utc, ["ok"]))
        q = parse_qs(urlsplit(fetch.call_args.args[0]).query, keep_blank_values=True)
        self.assertEqual(q["file"], ["gfs.t18z.pgrb2.0p25.f384"])
        for key in ("subregion", "lev_cloud_ceiling", "var_CLWMR", "var_UGRD", "lev_500_mb"):
            self.assertIn(key, q)
        self.assertLess(float(q["rightlon"][0]) - float(q["leftlon"][0]), 1)

    def test_unpublished_exact_lead(self):
        with patch.object(data, "forecast_file_exists", return_value=False), \
                patch.object(data, "_download_region") as fetch:
            with self.assertRaises(GfsProfileError):
                data.fetch_approach(NODES, 24, run=RUN)
            fetch.assert_not_called()

    def test_wrong_run_invalidates_subset(self):
        with patch.object(data, "latest_available_run_for_lead", return_value=RUN) as select, \
                patch.object(data, "_download_region", return_value=Path("bad.grib2")), \
                patch.object(data, "read_approach", side_effect=GfsProfileError("time")), \
                patch.object(Path, "unlink") as unlink:
            with self.assertRaises(GfsProfileError):
                data.fetch_approach(NODES, 24)
            select.assert_called_once_with(24)
            unlink.assert_called_once()

    def test_agl_ceiling_nearest_and_vertical_components(self):
        f = _fields()
        f["ceiling"][:] = 173
        rows = read(f)
        self.assertEqual([r["height_m"] for r in rows], list(data.HEIGHTS))
        self.assertEqual((rows[0]["u"], rows[0]["v"], rows[0]["ceiling_m"]), (3, -4, 173))
        self.assertEqual((rows[1]["u"], rows[2]["u"], rows[-1]["u"]), (2.5, 5., 50.))
        self.assertTrue(math.isinf(rows[1]["ceiling_m"]))
        self.assertTrue(math.isinf(read(_fields())[0]["ceiling_m"]))
        f["ceiling"][:] = np.nan
        self.assertIsNone(read(f)[0]["ceiling_m"])

    def test_temperature_and_liquid_in_same_cloud(self):
        f = _fields()
        self.assertTrue(read(f)[1]["hazards"]["icing"])
        for key, value in (("tcc", 0), ("t", 280), ("clwmr", 0)):
            with self.subTest(key=key):
                f = _fields()
                f[key][1] = value
                self.assertFalse(read(f)[1]["hazards"]["icing"])
        f["clwmr"][1] = np.nan
        self.assertIsNone(read(f)[1]["hazards"]["icing"])

    def test_missing_layer_and_top_not_bridged(self):
        f = _fields()
        f["gh"][2] = np.nan
        f["v"][10:] = np.nan
        rows = read(f)
        for j in (2, 3, 4):
            self.assertIsNone(rows[j]["u"])
        self.assertIsNone(rows[-1]["v"])
        self.assertIsNone(rows[-1]["hazards"]["turbulence"])

    def test_phenomena_are_local_to_surface(self):
        f = _fields()
        for key, value in dict(vis=400, r2=97, gust=28, u10=12, csnow=1, cfrzr=1,
                               cape=1500, cin=-50, conv=60, prate=.001, cpr=.001).items():
            f[key][:] = value
        rows = read(f)
        for key in ("cb", "thunder", "showers", "severe", "blizzard"):
            self.assertTrue(rows[0]["hazards"][key])
            self.assertFalse(rows[1]["hazards"][key])
        self.assertTrue(rows[0]["hazards"]["icing"])
        self.assertFalse(rows[0]["hazards"]["fog"])
        f["prate"][:] = 0
        self.assertTrue(read(f)[0]["hazards"]["fog"])
        f["vis"][:] = 1500
        self.assertTrue(read(f)[0]["hazards"]["mist"])
        f["vis"][:] = np.nan
        self.assertIsNone(read(f)[0]["hazards"]["mist"])


if __name__ == "__main__":
    unittest.main()
