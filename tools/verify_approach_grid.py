"""Offline sensitivity of all 240 starts to angular sampling, with identical GFS fields.

Run with python -m tools.verify_approach_grid DIRECTORY YYYYMMDD [YYYYMMDD ...].
Input files are regional selections YYYYMMDD-024.grib2 and YYYYMMDD-025.grib2
for 00 UTC covering Saint Petersburg plus 300 km. This is not an accuracy score.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import timedelta
from pathlib import Path

from approach_data import read_approach
from approach_matrix import solve_matrix
from approach_sectors import sector_geometry, subdivisions
from approach_settings import Settings
from gfs_core import GfsRun


def compare(directory, date):
    run = GfsRun(date, "00")
    prefs = Settings(radius=300, speed=360)
    n = subdivisions(prefs.radius)
    geometries = [list(sector_geometry(59.94, 30.31, prefs.radius, count=k)) for k in (n, 2*n-1)]
    points = [(p["lat"], p["lon"]) for group in geometries for p in group]
    snapshots = {i*3600: read_approach(directory / f"{date}-{24+i:03d}.grib2", run, 24+i, points)
                 for i in range(2)}
    offset = 0
    results = []
    for group in geometries:
        view = {stamp: data[offset:offset+len(group)] for stamp, data in snapshots.items()}
        rows = solve_matrix(group, view, run.run_datetime_utc + timedelta(hours=24), prefs)
        results.append({(r["sector"], r["height"]): r["status"] for r in rows})
        offset += len(group)
    a, b = results
    if len(a) != 240 or a.keys() != b.keys():
        raise ValueError("Expected the same 12 sectors and 20 starting heights")
    return dict(run=date, rays=[n, 2*n-1], standard=dict(Counter(a.values())),
                denser=dict(Counter(b.values())), changed=sum(a[k] != b[k] for k in a),
                transitions=dict(Counter(f"{a[k]} -> {b[k]}" for k in a if a[k] != b[k])))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("dates", nargs="+")
    args = parser.parse_args()
    for date in args.dates:
        print(compare(args.directory, date), flush=True)
