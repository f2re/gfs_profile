"""Small regional GFS subsets with exact time, level, unit and grid validation."""
from __future__ import annotations

import hashlib
import tempfile
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlencode

import numpy as np

from composite_map_meteorology import _field, _storm_grid, MAP_THUNDER_PRECIP_RATE_MMH
from gfs_core import CACHE_DIR, NOMADS_BASE, GfsProfileError, run_dir, run_file_name
from gfs_subset import open_grib_datasets
from icing_config import ICING_LEVELS_HPA, METHOD_VERSION as ICING_METHOD_VERSION
from icing_io import (_download, cache_lock, check_cancel, validate_grib_file, IcingCancelled,
                      icing_subset_url, read_icing_grib)
from icing_meteorology import compute_icing_fields
from route_weather_config import RouteWeatherFrame, METHOD_VERSION

SURFACE_VARIABLES = ("TCDC", "PRATE", "ACPCP", "CPRAT", "CAPE", "CIN", "UGRD", "VGRD", "GUST", "PRES", "HGT")
SURFACE_LEVELS = ("entire_atmosphere", "surface", "10_m_above_ground", "180-0_mb_above_ground", "convective_cloud_layer")


def _surface_url(run, lead, bbox):
    w, e, s, n = bbox
    query = {"file": run_file_name(run.cycle, lead), "dir": run_dir(run.date, run.cycle),
             "subregion": "", "leftlon": f"{w:.3f}", "rightlon": f"{e:.3f}",
             "bottomlat": f"{s:.3f}", "toplat": f"{n:.3f}"}
    query.update({f"var_{key}": "on" for key in SURFACE_VARIABLES})
    query.update({f"lev_{key}": "on" for key in SURFACE_LEVELS})
    return NOMADS_BASE + "/cgi-bin/filter_gfs_0p25_1hr.pl?" + urlencode(query)


def _download_region(url, run, lead, *, progress_callback=None, cancel_event=None, split_urls=()):
    key = f"route_weather_{run.date}_{run.cycle}_f{lead:03d}_" + hashlib.sha256(url.encode()).hexdigest()[:24]
    directory = CACHE_DIR / "route_weather_raw"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (key + ".grib2")
    with cache_lock(key, cancel_event=cancel_event):
        if path.exists():
            try:
                validate_grib_file(path)
                return path
            except GfsProfileError:
                path.unlink(missing_ok=True)
        _download(url, path, progress_callback=progress_callback, cancel_event=cancel_event, split_urls=split_urls)
    return path


def _check_field(item, run, lead, units, reference=None):
    if item is None:
        return None
    values, lat, lon, selected = item
    da = selected.data_array
    for key, expected in (("time", run.run_datetime_utc),
                          ("valid_time", run.run_datetime_utc + timedelta(hours=lead))):
        if key not in da.coords or da[key].size != 1:
            raise GfsProfileError("В поле карты отсутствует точное время " + key)
        if np.asarray(da[key].values).astype("datetime64[ns]").item() != np.datetime64(expected.replace(tzinfo=None), "ns").item():
            raise GfsProfileError("В поле карты обнаружен другой цикл или срок")
    if da.attrs.get("units") not in units:
        raise GfsProfileError("Неожиданные единицы поля " + str(selected.data_array.name))
    iy, ix = np.argsort(-lat[:, 0]), np.argsort(lon[0])
    values, lat, lon = [a[np.ix_(iy, ix)] for a in (values, lat, lon)]
    if reference is not None and (not np.array_equal(lat, reference[0]) or not np.array_equal(lon, reference[1])):
        raise GfsProfileError("Координаты полей карты различаются")
    values = np.where(np.isfinite(values), values, np.nan)
    return values, lat, lon, selected


def thunder_signal(cape, cin, conv_precip, conv_cloud, conv_rate, precip_rate, interval):
    """Bound the existing monotone diagnostic without treating missing inputs as observations.

    Both bounds use thunder_score via _storm_grid. A signal is certain only if
    its lower bound passes. Zero is known only if its upper bound fails.
    The numeric bounds are used for logical availability, never stored as data.
    """
    arrays = [np.asarray(v, dtype=float) for v in (cape, cin, conv_precip, conv_cloud, conv_rate)]
    for i in (0, 2, 3, 4):
        arrays[i] = np.where(arrays[i] >= 0, arrays[i], np.nan)
    arrays[3] = np.where(arrays[3] <= 100, arrays[3], np.nan)
    if interval is None or not np.isfinite(interval) or interval <= 0:
        arrays[2] = np.full_like(arrays[2], np.nan)
        interval = 1.0
    lower, upper = [], []
    for arr, lo, hi in zip(arrays, (0, -1e9, 0, 0, 0), (1e6, 0, 1e6*interval, 100, 1e6)):
        lower.append(np.where(np.isfinite(arr), arr, lo))
        upper.append(np.where(np.isfinite(arr), arr, hi))
    lo_score = _storm_grid(*lower, interval)
    hi_score = _storm_grid(*upper, interval)
    rate = np.asarray(precip_rate, dtype=float)
    rate_known = np.isfinite(rate) & (rate >= 0)
    present = (lo_score >= 3) & rate_known & (rate >= MAP_THUNDER_PRECIP_RATE_MMH)
    absent = (hi_score < 3) | (rate_known & (rate < MAP_THUNDER_PRECIP_RATE_MMH))
    values = np.where(present, 1.0, np.where(absent, 0.0, np.nan))
    partial = ~rate_known | np.any([~np.isfinite(arr) for arr in arrays], axis=0)
    return values, partial & np.isfinite(values)


def pressure_level_ground_status(level_hpa, surface_pressure_pa, relative_height):
    """1 below ground, 0 proven above ground, NaN if surface evidence is incomplete."""
    pressure, height = np.asarray(surface_pressure_pa), np.asarray(relative_height)
    known_p = np.isfinite(pressure) & (pressure > 0)
    known_z = np.isfinite(height)
    below = (known_p & (level_hpa*100 > pressure)) | (known_z & (height < 0))
    above = known_p & known_z & ~below
    return np.where(below, 1., np.where(above, 0., np.nan))


def _load_route_weather_frame(run, lead, bbox, params, sources, *, progress_callback=None, cancel_event=None):
    check_cancel(cancel_event)
    layer = params["layer"]
    surface_path = _download_region(_surface_url(run, lead, bbox), run, lead,
                                   progress_callback=progress_callback, cancel_event=cancel_event)
    sources.append(surface_path)
    with tempfile.TemporaryDirectory(prefix="route_weather_") as temp:
        datasets = open_grib_datasets(surface_path, Path(temp))
        ref_item = _field(datasets, ("sp", "pres"), type_of_level=("surface",), step_types=("instant",))
        reference = _check_field(ref_item, run, lead, ("Pa",))
        if reference is None:
            raise GfsProfileError("В карте нет опорной сетки давления поверхности")
        _, lat, lon, _ = reference
        w, e, s, n = bbox
        if (len(lat) < 2 or len(lon[0]) < 2 or np.min(lon) < w-.251 or np.max(lon) > e+.251
                or np.min(lat) < s-.251 or np.max(lat) > n+.251 or np.min(lon) > w+.251
                or np.max(lon) < e-.251 or np.min(lat) > s+.251 or np.max(lat) < n-.251
                or not np.allclose(np.diff(lat[:, 0]), -.25) or not np.allclose(np.diff(lon[0]), .25)):
            raise GfsProfileError("Сетка карты не соответствует запрошенному району GFS 0,25°")
        missing = np.full_like(lat, np.nan)
        metadata = {"model": "GFS 0.25", "source": "NOAA/NCEP NOMADS", "method_version": METHOD_VERSION,
                    "time_semantics": "instant_target_with_interval_predictors",
                    "source_fields": {}, "missing_fields": []}
        def read(key, names, levels, units, *, level=None, step_types=("instant",)):
            item = _field(datasets, names, type_of_level=levels, level=level, step_types=step_types,
                          prefer_shortest_interval=True)
            checked = _check_field(item, run, lead, units, (lat, lon))
            if checked is None:
                metadata["missing_fields"].append(key)
                return missing.copy(), None
            a, _, _, selected = checked
            metadata["source_fields"][key] = {"name": str(selected.data_array.name), "step_type": selected.step_type,
                "interval_hours": selected.interval_hours, "start_step": selected.start_step, "end_step": selected.end_step,
                "units": selected.data_array.attrs.get("units")}
            return a, selected.interval_hours
        fields = {}
        fields["cloud_pct"], _ = read("cloud_pct", ("tcc", "tcdc"), ("atmosphere", "entireAtmosphere"), ("%",))
        fields["cloud_pct"] = np.where((fields["cloud_pct"] >= 0) & (fields["cloud_pct"] <= 100), fields["cloud_pct"], np.nan)
        rate, _ = read("precip_rate_mmh", ("prate",), ("surface",), ("kg m**-2 s**-1",))
        fields["precip_rate_mmh"] = np.where(rate >= 0, rate * 3600, np.nan)
        fields["u10_ms"], _ = read("u10_ms", ("u10", "10u", "u", "ugrd"), ("heightAboveGround",), ("m s**-1",), level=10)
        fields["v10_ms"], _ = read("v10_ms", ("v10", "10v", "v", "vgrd"), ("heightAboveGround",), ("m s**-1",), level=10)
        fields["wind_speed_ms"] = np.hypot(fields["u10_ms"], fields["v10_ms"])
        gust, _ = read("gust_ms", ("gust",), ("surface",), ("m s**-1",))
        fields["gust_ms"] = np.where(gust >= 0, gust, np.nan)
        if layer in ("thunder", "all", "hazards"):
            cape, _ = read("cape", ("cape",), ("pressureFromGroundLayer",), ("J kg**-1",), level=18000)
            cin, _ = read("cin", ("cin",), ("pressureFromGroundLayer",), ("J kg**-1",), level=18000)
            cloud, _ = read("conv_cloud", ("tcc", "tcdc"), ("convectiveCloudLayer",), ("%",))
            amount, interval = read("conv_amount", ("acpcp",), ("surface",), ("kg m**-2",), step_types=("accum",))
            conv_rate, _ = read("conv_rate", ("cprat",), ("surface",), ("kg m**-2 s**-1",))
            signal, partial = thunder_signal(cape, cin, amount, cloud, conv_rate*3600, fields["precip_rate_mmh"], interval)
            fields["thunder_signal"] = signal
            metadata["thunder_partial"] = partial
        else:
            fields["thunder_signal"] = missing.copy()
    fields["icing_index"], fields["icing_agl_m"] = missing.copy(), missing.copy()
    fields["ground_mask"] = np.zeros_like(lat, dtype=bool)
    fields["ground_status"] = missing.copy()
    if layer in ("icing", "all", "hazards"):
        paths = tuple(_download_region(icing_subset_url(run, lead, bbox, surface=surface), run, lead,
                      progress_callback=progress_callback, cancel_event=cancel_event) for surface in (False, True))
        sources.extend(paths)
        inputs = read_icing_grib(*paths, run, lead, bbox, cancel_event=cancel_event)
        if not np.array_equal(inputs.lat, lat) or not np.array_equal(inputs.lon, lon):
            raise GfsProfileError("Сетка обледенения отличается от сетки приземных полей")
        icing = compute_icing_fields(**inputs.fields)
        k = list(ICING_LEVELS_HPA).index(params["level"])
        height = inputs.fields["height_gpm"][k] - inputs.fields["surface_height_m"]
        fields["ground_status"] = pressure_level_ground_status(params["level"], inputs.fields["surface_pressure_pa"], height)
        fields["ground_mask"] = fields["ground_status"] == 1
        above_ground = fields["ground_status"] == 0
        fields["icing_index"] = np.where(above_ground, icing["composite_index_level"][k], np.nan)
        fields["icing_agl_m"] = np.where(above_ground, height, np.nan)
        metadata["icing_conflict"] = icing["cloud_input_conflict_level"][k] & above_ground
        metadata["icing_method"] = ICING_METHOD_VERSION
        metadata["icing_level_hpa"] = params["level"]
    metadata["source_files"] = [{"name": p.name, "bytes": p.stat().st_size,
                                 "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for p in sources]
    check_cancel(cancel_event)
    return RouteWeatherFrame(run, lead, run.run_datetime_utc+timedelta(hours=lead), lat, lon, fields,
                             np.ones_like(lat, dtype=bool), metadata)


def load_route_weather_frame(run, lead, bbox, params, *, progress_callback=None, cancel_event=None):
    sources = []
    try:
        return _load_route_weather_frame(run, lead, bbox, params, sources,
            progress_callback=progress_callback, cancel_event=cancel_event)
    except IcingCancelled:
        raise
    except (GfsProfileError, ValueError):
        # A GRIB with another time/grid/unit is not a reusable cache entry.
        for path in sources:
            path.unlink(missing_ok=True)
        raise
