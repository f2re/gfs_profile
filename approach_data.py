"""Regional GFS 0.25° approach diagnostics at one forecast time.

The radial sampling step is not the resolution of the model. All values in
one column refer to one nearest GFS node, including its model surface.
"""
from __future__ import annotations

import math
import tempfile
from pathlib import Path
from urllib.parse import urlencode

import numpy as np

from ceiling_status import native_ceiling
from diagnostic_profile import G, KAPPA, turbulence_proxy_score
from gfs_core import (GfsProfileError, NOMADS_BASE, forecast_file_exists,
                      latest_available_run_for_lead, run_dir, run_file_name,
                      snap_to_gfs_grid, validate_lead)
from icing_config import ICING_LEVELS_HPA
from icing_io import _check_times, validate_grib_file
from icing_meteorology import WATER_THRESHOLD_GM3, compute_icing_fields, sfip_index
from route_weather_io import _download_region
from weather_diagnostics import thunder_score

HEIGHTS = (10, *range(250, 5001, 250))
# CLMR is an archive alias, not a second NOMADS GRIB Filter selector.
_UPPER_VARS = ("TMP", "HGT", "UGRD", "VGRD", "SPFH", "CLWMR", "TCDC", "VVEL")
_LOW_VARS = ("PRES", "HGT", "GUST", "VIS", "PRATE", "CPRAT", "CFRZR", "CSNOW",
             "TMP", "RH", "UGRD", "VGRD", "CAPE", "CIN", "TCDC")
_LOW_LEVELS = ("surface", "10_m_above_ground", "2_m_above_ground", "cloud_ceiling",
               "convective_cloud_layer", "180-0_mb_above_ground")
_UPPER_LEVELS = tuple(f"{p}_mb" for p in ICING_LEVELS_HPA)
_PRESSURE = "isobaricInhPa"
_FIELDS = {
    (_PRESSURE, None): {
        "gh": "gpm", "t": "K", "u": "m s**-1", "v": "m s**-1", "tcc": "%",
        "q": "kg kg**-1", "w": "Pa s**-1", "clwmr": "kg kg**-1",
    },
    ("surface", None): {
        "sp": "Pa", "orog": "m", "gust": "m s**-1", "vis": "m",
        "prate": "kg m**-2 s**-1", "cpr": "kg m**-2 s**-1",
        "cfrzr": "(Code table 4.222)", "csnow": "(Code table 4.222)",
    },
    ("heightAboveGround", 2): {"t2m": "K", "r2": "%"},
    ("heightAboveGround", 10): {"u10": "m s**-1", "v10": "m s**-1"},
    ("pressureFromGroundLayer", 18000): {"cape": "J kg**-1", "cin": "J kg**-1"},
    ("cloudCeiling", None): {"ceiling": "gpm"},
    ("convectiveCloudLayer", None): {"conv": "%"},
}
_NAMES = {"ceiling": ("gh", "hgt"), "conv": ("tcc",), "cpr": ("cpr", "cprat"),
          "clwmr": ("clwmr", "clmr"), "r2": ("r2", "rh2m")}


def _urls(run, lead, nodes):
    if not nodes:
        raise GfsProfileError("Нет точек для расчёта направлений подлёта")
    lat, lon = np.array(nodes).T
    # Use the narrower longitude representation at the antimeridian.
    if np.ptp(lon) > 180:
        lon = lon % 360
    if np.ptp(lon) > 180 or np.ptp(lat) > 12:
        raise GfsProfileError("Слишком широкий район подлёта. Уменьшите радиус")
    query = dict(file=run_file_name(run.cycle, lead), dir=run_dir(run.date, run.cycle),
                 subregion="", leftlon=lon.min()-.25, rightlon=lon.max()+.25,
                 bottomlat=max(-90, lat.min()-.25), toplat=min(90, lat.max()+.25))

    def subset(levels, variables):
        selection = {f"lev_{name}": "on" for name in levels}
        selection.update({f"var_{name}": "on" for name in variables})
        return NOMADS_BASE + "/cgi-bin/filter_gfs_0p25_1hr.pl?" + urlencode({**query, **selection})

    return (subset(_LOW_LEVELS + _UPPER_LEVELS, _UPPER_VARS + _LOW_VARS),
            (subset(_UPPER_LEVELS, _UPPER_VARS), subset(_LOW_LEVELS, _LOW_VARS)))


def _sample_fields(path, run, lead, nodes):
    """Read only instant fields. Never use an interval average in their place."""
    import xarray as xr

    validate_grib_file(Path(path))
    out = {}
    with tempfile.TemporaryDirectory(prefix="approach_") as folder:
        for (kind, level), names in _FIELDS.items():
            filters = {"typeOfLevel": kind, "stepType": "instant"}
            if level is not None:
                filters["level"] = level
            shape = ((len(ICING_LEVELS_HPA), len(nodes)) if kind == _PRESSURE else (len(nodes),))
            out.update({k: np.full(shape, np.nan) for k in names})
            with xr.open_dataset(str(path), engine="cfgrib", backend_kwargs={
                "indexpath": str(Path(folder) / "{short_hash}.idx"),
                "errors": "raise", "filter_by_keys": filters,
            }) as ds:
                if not ds.data_vars:
                    continue
                _check_times(ds, run, lead)
                lat, lon = ds.latitude.values, ds.longitude.values
                if (lat.ndim != 1 or lon.ndim != 1 or min(lat.size, lon.size) < 2
                        or lat.size * lon.size > 40000
                        or not np.allclose(np.abs(np.diff(lat)), .25)
                        or not np.allclose(np.diff(lon) % 360, .25)):
                    raise GfsProfileError("Требуется региональная сетка GFS 0,25°")
                lat_idx = {float(x): i for i, x in enumerate(lat)}
                lon_idx = {float(x) % 360: i for i, x in enumerate(lon)}
                try:
                    iy = [lat_idx[y] for y, x in nodes]
                    ix = [lon_idx[x % 360] for y, x in nodes]
                except KeyError as exc:
                    raise GfsProfileError("Сетка GFS не покрывает район подлёта") from exc
                dims = ("latitude", "longitude")
                if kind == _PRESSURE:
                    dims = (_PRESSURE, *dims)
                    ds = ds.reindex({_PRESSURE: list(ICING_LEVELS_HPA)})
                for key, unit in names.items():
                    name = next((n for n in _NAMES.get(key, (key,)) if n in ds), None)
                    if name is None:
                        continue
                    field = ds[name]
                    if field.attrs.get("units") != unit or set(field.dims) != set(dims):
                        raise GfsProfileError(f"Некорректная размерность поля GFS {name}")
                    out[key] = np.asarray(field.transpose(*dims).values[..., iy, ix], dtype=float)
    if any(not np.isfinite(out[k]).any() for k in ("gh", "t", "u", "v", "sp", "orog")):
        raise GfsProfileError("Недостаточно высотных или приземных полей GFS")
    return out


def _number(x):
    return float(x) if np.isfinite(x) else None


def _flag(condition, *required):
    return bool(condition) if all(math.isfinite(x) for x in required) else None


def _surface(f, *, diagnostics=None):
    """Column/surface proxies, attached once to the bottom row only."""
    vis, rh = f["vis"], f["r2"]
    pr, conv = f["prate"] * 3600., f["cpr"] * 3600.
    cape, cin, cc = f["cape"], f["cin"], f["conv"]
    gust, snow, fz = f["gust"], f["csnow"], f["cfrzr"]
    speed = math.hypot(f["u10"], f["v10"])
    score = thunder_score(cape, cin, None, cc, conv)
    if diagnostics is not None:
        diagnostics.update(thunder_score=score, conv_cloud_pct=_number(cc), freezing_rain=_number(fz))
    severe = (_flag(gust >= 25, gust), _flag(pr >= 30, pr), _flag(fz >= .5, fz))
    return {
        "cb": _flag(score >= 2 and cc > 0, cape, cin, cc, conv),
        "thunder": _flag(score >= 3 and pr >= .2, cape, cin, cc, conv, pr),
        "showers": _flag(conv >= .1, conv),
        "severe": True if any(severe) else (None if None in severe else False),
        "fog": _flag(vis < 1000 and rh >= 95 and pr < .1, vis, rh, pr),
        "mist": _flag(1000 <= vis < 5000 and rh >= 80 and pr < .1, vis, rh, pr),
        "blizzard": _flag(snow >= .5 and speed >= 10 and vis < 2000, snow, speed, vis),
        "icing": _flag(fz >= .5, fz), "turbulence": False,
    }


def _column(node, f):
    z = f["gh"] - f["orog"]
    pressure = np.asarray(ICING_LEVELS_HPA)
    above = pressure * 100 <= f["sp"]
    k = np.flatnonzero(above & np.isfinite(z) & (z > 10))
    if np.any(np.diff(z[k]) <= 0):
        raise GfsProfileError("Нарушен порядок высот в профиле GFS")
    heights = np.asarray(HEIGHTS)
    gap = np.zeros(heights.shape, dtype=bool)
    if k.size and np.any(above[:k[0]] & ~np.isfinite(z[:k[0]])):
        gap = (heights > 10) & (heights < z[k[0]])
    for j in np.flatnonzero(np.diff(k) > 1):
        gap |= (heights > z[k[j]]) & (heights < z[k[j+1]])

    def interp(a, base=np.nan):
        # No extrapolation above the last sample or through a missing layer.
        values = np.interp(heights, np.r_[10, z[k]], np.r_[base, a[k]], right=np.nan)
        values[gap] = np.nan
        return values

    u, v = interp(f["u"], f["u10"]), interp(f["v"], f["v10"])
    t = interp(f["t"], f["t2m"])
    theta = t * (1000 / interp(pressure, f["sp"] / 100)) ** KAPPA
    dz = np.diff(HEIGHTS)
    shear = np.hypot(np.diff(u), np.diff(v)) / dz
    with np.errstate(divide="ignore", invalid="ignore"):
        ri = G * np.diff(theta) / (dz * (theta[1:] + theta[:-1]) * .5 * shear**2)
    # Apply the existing SFIP gate at the target height, not an interpolation
    # of categorical flags across a cloud edge.
    cc, liquid = interp(f["tcc"]), interp(f["cloud_lwc_gm3"])
    idx = sfip_index(t - 273.15, interp(f["water_RH_pct"]), interp(f["clwmr"]),
                     interp(f["upward_velocity_ms"]))
    known = np.isfinite(cc) & np.isfinite(liquid) & np.isfinite(idx)
    # SFIP temperature membership is zero at -28 °C. Compare the original
    # Kelvin value, since 245.15 - 273.15 rounds slightly above -28.
    active = (t > 245.15) & (t < 273.15) & (cc > 0) & (liquid >= WATER_THRESHOLD_GM3)
    idx = np.where(known, np.where(active, idx, 0.), np.nan)
    ceiling = native_ceiling(f["ceiling"])
    agl = math.inf if ceiling.status == "absent" else ceiling.agl_m
    extra = {}
    surface = _surface(f, diagnostics=extra)
    result = []
    for i, height in enumerate(HEIGHTS):
        hazards = dict.fromkeys(surface, False) if i else surface
        if i:
            hazards["icing"] = _flag(idx[i] > 0, idx[i])
            score = turbulence_proxy_score(shear[i-1] * 1000, ri[i-1])
            hazards["turbulence"] = _flag(score >= 2, score, theta[i-1], theta[i])
        result.append(dict(
            **({} if i else extra), turbulence_score=_number(score) if i else None,
            grid_lat=node[0], grid_lon=node[1], height_m=height, u=_number(u[i]), v=_number(v[i]),
            cloud_pct=_number(cc[i]), lwc_gm3=_number(liquid[i]), terrain_m=_number(f["orog"]),
            temp_c=_number(t[i] - 273.15), ceiling_m=math.inf if i else agl, hazards=hazards,
            shear_ms_km=_number(shear[i-1] * 1000) if i else None, icing_index=_number(idx[i]),
            vis_m=None if i else _number(f["vis"]), gust_ms=None if i else _number(f["gust"]),
            precip_mmh=None if i else _number(f["prate"] * 3600),
            conv_mmh=None if i else _number(f["cpr"] * 3600), cape_jkg=None if i else _number(f["cape"]),
        ))
    return result


def read_approach(path, run, lead, points):
    """Decode a verified regional subset and return columns in request order."""
    requested = [snap_to_gfs_grid(*p) for p in points]
    nodes = list(dict.fromkeys(requested))
    try:
        f = _sample_fields(path, run, lead, nodes)
        for key in ("vis", "prate", "cpr", "gust", "cape", "r2", "conv", "tcc", "clwmr"):
            f[key][f[key] < 0] = np.nan
        for key in ("tcc", "r2", "conv"):
            f[key][f[key] > 100] = np.nan
        for key in ("csnow", "cfrzr"):
            f[key][~np.isin(f[key], (0, 1))] = np.nan
        ice = compute_icing_fields(
            ICING_LEVELS_HPA, f["t"][:, None], f["q"][:, None], f["gh"][:, None],
            f["clwmr"][:, None], f["sp"][None], f["orog"][None],
            cloud_fraction_pct=f["tcc"][:, None], vertical_velocity_pas=f["w"][:, None],
        )
        for key in ("cloud_lwc_gm3", "water_RH_pct", "upward_velocity_ms"):
            f[key] = ice[key][:, 0]
        columns = {node: _column(node, {k: a[..., i] for k, a in f.items()})
                   for i, node in enumerate(nodes)}
        return [columns[node] for node in requested]
    except GfsProfileError:
        raise
    except Exception as exc:
        raise GfsProfileError(f"Не удалось прочитать поля подлёта GFS: {exc}") from exc


def fetch_approach(points, lead, progress=None, *, run=None, cancel_event=None):
    """Check fXXX.idx and fetch a single regional GRIB for every radial."""
    validate_lead(lead)
    if progress:
        progress({"stage": "check", "message": f"Проверяю f{lead:03d}.idx"})
    if run is None:
        run = latest_available_run_for_lead(lead)
    elif not forecast_file_exists(run.date, run.cycle, lead):
        raise GfsProfileError("Выбранный срок GFS недоступен. Повторите расчёт для нового цикла")
    url, split_urls = _urls(run, lead, [snap_to_gfs_grid(*p) for p in points])
    if progress:
        progress({"stage": "run", "message": f"GFS {run.date} {run.cycle} UTC · +{lead} ч"})
    path = _download_region(url, run, lead, progress_callback=progress, cancel_event=cancel_event,
                            split_urls=split_urls)
    if progress:
        progress({"stage": "parse", "message": "Читаю GRIB2 и рассчитываю профили до 5 км"})
    try:
        return run.run_datetime_utc, read_approach(path, run, lead, points)
    except GfsProfileError:
        path.unlink(missing_ok=True)
        raise
