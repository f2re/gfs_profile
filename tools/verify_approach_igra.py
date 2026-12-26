"""Offline comparison of the approach model profiles with NOAA IGRA 2.2.

Run as python -m tools.verify_approach_igra DIRECTORY. See docs/APPROACH_VERIFICATION.md.
The archive and the model are kept separate. No remote calls or forecast selection.
"""
from __future__ import annotations

import argparse
import csv
from datetime import timedelta
from math import cos, hypot, isfinite, radians, sin, sqrt
from pathlib import Path
from statistics import mean
from zipfile import ZipFile

from approach_data import read_approach
from gfs_core import GfsRun

# Fixed stations, elevations in metres from the IGRA station list.
STATIONS = {"RSM00026075": 72, "RSM00022820": 110, "RSM00026298": 186}
RUNS = ("20260115", "20260320", "20260620", "20260915")


def levels(lines, station, times):
    """Read headers and standard levels. Never interpolate missing observations."""
    found = set()
    for line in lines:
        if not line.startswith(b"#"):
            continue
        key = line[13:26].decode("ascii")
        if key not in times:
            continue
        if line[1:12].decode() != station or key in found:
            raise ValueError(f"Unexpected or duplicate IGRA sounding for {station} {key}")
        found.add(key)
        point = int(line[55:62]) / 10000, int(line[63:71]) / 10000
        for _ in range(int(line[32:36])):
            record = next(lines)
            if record[:1] != b"1":
                continue
            p, z, t, direction, speed = (int(record[a:b]) for a, b in
                                         ((9, 15), (16, 21), (22, 27), (40, 45), (46, 51)))
            if p not in (92500, 85000, 70000) or z < 0 or t <= -8888 or speed < 0 or not 0 <= direction <= 360:
                continue
            yield key, point, p//100, z, t/10, direction, speed/10
    if found != set(times):
        raise ValueError(f"Missing IGRA sounding for {station} {set(times)-found}")


def match(profile, agl):
    """Interpolate the model's complete 250 m layers to observed height above station."""
    if not 250 <= agl <= 5000:
        return None
    lo, rem = divmod(agl, 250)
    a, b = profile[lo], profile[lo+1 if rem else lo]
    result = []
    for name in ("temp_c", "u", "v"):
        x, y = a[name], b[name]
        if x is None or y is None or not (isfinite(x) and isfinite(y)):
            return None
        result.append(x + rem / 250 * (y - x))
    return result


def compare(directory, dates):
    runs = [GfsRun(date, "00") for date in dates]
    valid = [(r.run_datetime_utc + timedelta(hours=24)).strftime("%Y %m %d %H") for r in runs]
    observations = {stamp: [] for stamp in valid}
    for station in STATIONS:
        with ZipFile(directory / f"{station}-data.txt.zip") as archive:
            with archive.open(f"{station}-data.txt") as stream:
                for stamp, *record in levels(stream, station, valid):
                    observations[stamp].append((station, *record))
    for run, stamp in zip(runs, valid):
        records = observations[stamp]
        path = directory / f"{run.date}-024.grib2"
        profiles = read_approach(path, run, 24, [r[1] for r in records])
        for (station, (lat, lon), p, z, t, direction, speed), profile in zip(records, profiles):
            agl = z - STATIONS[station]
            sampled = match(profile, agl)
            if sampled is None:
                continue
            model_t, u, v = sampled
            angle = radians(direction)
            yield dict(station=station, valid_utc=stamp, lat=lat, lon=lon, grid_lat=profile[0]["grid_lat"],
                       grid_lon=profile[0]["grid_lon"], p_obs_hpa=p, agl_m=agl, t_obs_c=t, t_model_c=model_t,
                       from_obs_deg=direction, speed_obs_ms=speed, u_model_ms=u, v_model_ms=v,
                       delta_t_c=model_t-t, delta_speed_ms=hypot(u, v)-speed,
                       vector_error_ms=hypot(u + speed*sin(angle), v + speed*cos(angle)))


def summary(rows):
    if not rows:
        raise ValueError("No matched model and sounding levels")
    return dict(n=len(rows), mae_t=mean(abs(r["delta_t_c"]) for r in rows),
                mae_speed=mean(abs(r["delta_speed_ms"]) for r in rows),
                rmse_vector=sqrt(mean(r["vector_error_ms"]**2 for r in rows)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--dates", nargs="+", default=RUNS, help="00 UTC run dates (YYYYMMDD)")
    parser.add_argument("--csv", type=Path, help="Write individual pairs to a new CSV file")
    args = parser.parse_args()
    rows = list(compare(args.directory, args.dates))
    for stamp in sorted({r["valid_utc"] for r in rows}):
        print(stamp, summary([r for r in rows if r["valid_utc"] == stamp]))
    print("Total", summary(rows))
    if args.csv:
        with args.csv.open("x", encoding="utf-8", newline="") as out:
            writer = csv.DictWriter(out, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


if __name__ == "__main__":
    main()
