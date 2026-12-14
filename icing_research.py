"""PILOT-006 opt-in shared column diagnostics; not an operational icing forecast.

The regional engine is the sole implementation of Godske, water/phase masks,
SFIP and vertical geometry. Do not use the research index as a route risk grade.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import numpy as np

from gfs_core import GfsProfileError, snap_to_gfs_grid
from icing_config import ICING_LEVELS_HPA, IcingRequest, METHOD_VERSION
from icing_io import IcingInput, load_icing_input
from icing_meteorology import WATER_THRESHOLD_GM3, compute_icing_fields

RESEARCH_METHOD = "pilot006_shared_column_v1"
ROUTE_TOP_GPM = 4000.0
MAX_RESEARCH_POINTS = 25
LEVEL_FIELDS = (
    "temperature_k", "specific_humidity", "height_gpm", "cloud_water_kgkg",
    "cloud_fraction_pct", "cloud_ice_kgkg", "rain_water_kgkg", "vertical_velocity_pas",
)
SURFACE_FIELDS = ("surface_pressure_pa", "surface_height_m")


@dataclass(frozen=True)
class ColumnKey:
    run_date: str
    run_cycle: str
    lead_h: int
    grid_lat: float
    grid_lon: float


@dataclass(frozen=True)
class ResearchColumn:
    key: ColumnKey
    rows: tuple[dict, ...]


def _number(value):
    """CSV empty cells represent unknown; no NaN/inf or implicit zero."""
    value = float(value)
    return value if np.isfinite(value) else ""


def point_request(run, lead, lat, lon, *, width=0.25):
    """Small native-grid tile; point must already be an exact GFS grid node."""
    lat, lon = float(lat), (float(lon) + 180.0) % 360.0 - 180.0
    if not np.isfinite([lat, lon]).all() or not (0 <= lat <= 85 and -180 <= lon < 180):
        raise GfsProfileError("PILOT-006: point outside regional research domain")
    if not (lat * 4 == round(lat * 4) and lon * 4 == round(lon * 4)):
        raise GfsProfileError("PILOT-006: exact native grid point required")
    if width not in (0.25, 0.5):
        raise ValueError("PILOT-006: unsupported tile width")
    # The regional decoder normalizes +180 to -180; never straddle that seam.
    west = min(lon, 179.75 - width)
    south = min(lat, 85.0 - width)
    return IcingRequest(run=run, lead=int(lead), point=(lat, lon),
                        bbox=(west, west + width, south, south + width))


def column_from_input(inputs: IcingInput, lat: float, lon: float) -> ResearchColumn:
    """Extract one exact column, preserve all native slots, use strict terrain."""
    lon = (float(lon) + 180.0) % 360.0 - 180.0
    lat = float(lat)
    glat, glon = np.asarray(inputs.lat, float), np.asarray(inputs.lon, float)
    if glat.ndim != 2 or glat.shape != glon.shape:
        raise GfsProfileError("PILOT-006: inconsistent regional grid")
    matches = np.argwhere((glat == lat) & (glon == lon))
    if len(matches) != 1:
        raise GfsProfileError("PILOT-006: exact unique grid node not available")
    iy, ix = matches[0]
    p = np.asarray(inputs.fields["pressure_hpa"], float)
    if not np.array_equal(p, np.asarray(ICING_LEVELS_HPA, float)):
        raise GfsProfileError("PILOT-006: unexpected native pressure inventory")
    raw = {"pressure_hpa": p}
    for name in LEVEL_FIELDS + SURFACE_FIELDS:
        shape = (len(p), *glat.shape) if name in LEVEL_FIELDS else glat.shape
        if name not in inputs.fields:
            # Whole-field absence is explicit unknown, never clear sky.
            raw[name] = np.full((len(p), 1, 1) if name in LEVEL_FIELDS else (1, 1), np.nan)
            continue
        field = np.asarray(inputs.fields[name], float)
        if field.shape != shape:
            raise GfsProfileError(f"PILOT-006: invalid shape for {name}")
        raw[name] = (field[:, iy:iy+1, ix:ix+1] if name in LEVEL_FIELDS
                     else field[iy:iy+1, ix:ix+1])
    f = compute_icing_fields(**raw, strict_terrain=True)
    ps, zs = float(raw["surface_pressure_pa"][0, 0]), float(raw["surface_height_m"][0, 0])
    key = ColumnKey(inputs.run.date, inputs.run.cycle, int(inputs.lead), lat, lon)
    valid_utc = (inputs.run.run_datetime_utc + timedelta(hours=inputs.lead)).isoformat()
    heights = raw["height_gpm"][:, 0, 0]
    coordinate_known = np.isfinite([ps, zs]).all() and ps > 0
    known_coordinates = np.isfinite(heights) & coordinate_known
    present_nodes = known_coordinates & (p * 100 <= ps) & (heights >= zs)
    conflict_column = bool(f["cloud_input_conflict"][0, 0])

    def coverage_status(coverage_key, *valid_keys):
        """Only complete within sampled native levels; no terrain extrapolation."""
        if not bool(f[coverage_key][0, 0]):
            return "unavailable"
        known = np.logical_and.reduce([f[name][:, 0, 0] for name in valid_keys])
        if not known_coordinates.all() or (present_nodes & ~known).any() or conflict_column:
            return "partial"
        return "complete_sampled"

    cloud_status = coverage_status("cloud_liquid_has_coverage", "cloud_liquid_valid_above_ground")
    godske_status = coverage_status("cloud_godske_has_coverage", "cloud_liquid_valid_above_ground", "valid_above_ground")
    sfip_status = coverage_status("composite_has_coverage", "composite_valid_above_ground")
    rows = []
    for k, pressure in enumerate(p):
        def at(name):
            return f[name][k, 0, 0]
        z = float(raw["height_gpm"][k, 0, 0])
        coordinate_known = np.isfinite([ps, zs, z]).all() and ps > 0
        present = bool(coordinate_known and pressure * 100 <= ps and z >= zs)
        status = "present" if present else "below_ground" if coordinate_known else "unknown"
        t = at("temperature_C")
        thermo_known = bool(at("valid_above_ground"))
        q = raw["specific_humidity"][k, 0, 0]
        tk = raw["temperature_k"][k, 0, 0]
        base_known = present and np.isfinite([q, tk]).all() and 0 <= q < 1 and tk > 0
        godske = int(-20 <= t < 0 and at("godske_margin_C") <= 0) if thermo_known else ""
        cloud_known = bool(at("cloud_liquid_valid_above_ground"))
        conflict = bool(at("cloud_input_conflict_level"))
        eligible = bool(at("cloud_liquid_eligible"))
        screen_known = cloud_known and not conflict
        cold_rain = at("rain_water_gm3")
        cold_rain_known = np.isfinite(cold_rain) and np.isfinite(t)
        sfip_known = bool(at("composite_valid_above_ground")) and not conflict
        row = {
            "research_method": RESEARCH_METHOD, "engine_method": METHOD_VERSION,
            "source": "NOAA/NCEP NOMADS GFS 0.25 instant isobaric",
            "source_files": ";".join(path.name for path in inputs.paths),
            "mass_basis": "legacy_v2_condensate_loading_neglected_unverified_GRIB_basis",
            "run_date": key.run_date, "run_cycle": key.run_cycle, "lead_h": key.lead_h,
            "valid_utc": valid_utc, "grid_lat": lat, "grid_lon": lon,
            "pressure_hpa": float(pressure), "terrain_status": status,
            "surface_pressure_pa": _number(ps), "surface_height_gpm": _number(zs),
            "height_gpm": _number(z), "height_above_model_surface_gpm": _number(z-zs) if present else "",
            "in_route_domain": int(0 <= z-zs <= ROUTE_TOP_GPM) if present else (0 if status == "below_ground" else ""),
            "dewpoint_water_c": _number(at("dewpoint_water_C")) if thermo_known else "",
            "rh_water_pct": _number(at("water_RH_pct")) if base_known else "",
            "density_kgm3": _number(at("air_density_kgm3")) if base_known else "",
            "upward_velocity_ms": _number(at("upward_velocity_ms")) if base_known else "",
            "godske_m8d20": godske, "cloud_liquid_gm3": _number(at("cloud_lwc_gm3")),
            "cloud_liquid_screened_gm3": _number(at("cloud_lwc_gm3")) if screen_known and eligible else (0.0 if screen_known else ""),
            "cloud_liquid_eligible": int(eligible) if screen_known else "",
            "cloud_water_conflict": int(conflict) if cloud_known else "",
            "godske_cloud_overlap_node": int(godske == 1 and eligible) if thermo_known and screen_known else "",
            "rain_water_gm3": _number(cold_rain),
            "cold_rain": int(t < 0 and cold_rain >= WATER_THRESHOLD_GM3) if cold_rain_known else "",
            "cloud_ice_gm3": _number(at("cloud_ice_gm3")),
            "sfip_index_0_100": _number(at("composite_index_level")) if sfip_known else "",
            # Column metrics use the full 1000..300 hPa domain, not route 0..4 km.
            "column_overlap_available_gpm": _number(f["cloud_godske_sum_gpm"][0, 0]),
            "column_water_path_available_gm2": _number(f["cloud_slwp_gm2"][0, 0]),
            "column_sfip_max_available_0_100": _number(f["composite_index"][0, 0]),
            "column_cloud_status": cloud_status,
            "column_godske_status": godske_status,
            "column_sfip_status": sfip_status,
            "column_cloud_partial": int(cloud_status != "complete_sampled"),
            "column_godske_partial": int(godske_status != "complete_sampled"),
            "column_sfip_partial": int(sfip_status != "complete_sampled"),
            "column_lower_open": int(f["cloud_godske_lower_open"][0, 0]),
            "column_upper_open": int(f["cloud_godske_upper_open"][0, 0]),
        }
        for name in LEVEL_FIELDS:
            row["raw_" + name] = _number(raw[name][k, 0, 0])
        rows.append(row)
    return ResearchColumn(key, tuple(rows))


def map_point_column(inputs: IcingInput, requested_point) -> ResearchColumn:
    lat, lon = snap_to_gfs_grid(*requested_point)
    return column_from_input(inputs, lat, lon)


def route_columns(data, *, loader=None) -> tuple[ResearchColumn, ...]:
    """Explicit opt-in. Reuse regional strict GRIB IO; never change the route R score."""
    if not 0 < len(data.waypoints) <= MAX_RESEARCH_POINTS:
        raise GfsProfileError("PILOT-006: research limited to 1..25 route points")
    load = loader or load_icing_input
    cached = {}
    result = []
    for point in data.waypoints:
        req = point_request(data.run, point.lead_hour, point.grid_lat, point.grid_lon)
        expected = ColumnKey(data.run.date, data.run.cycle, int(point.lead_hour), *req.point)
        if getattr(point, "valid_time_utc", None) != data.run.run_datetime_utc + timedelta(hours=point.lead_hour):
            raise GfsProfileError("PILOT-006: route valid time mismatch")
        if expected not in cached:
            inputs = load(req)
            if (inputs.run.date, inputs.run.cycle, inputs.lead) != (expected.run_date, expected.run_cycle, expected.lead_h):
                raise GfsProfileError("PILOT-006: loader returned a different run or lead")
            cached[expected] = column_from_input(inputs, *req.point)
        result.append(cached[expected])
    return tuple(result)


def route_rows(data, *, loader=None):
    rows = []
    for point, column in zip(data.waypoints, route_columns(data, loader=loader)):
        for row in column.rows:
            indices = [i for i, p in enumerate(data.levels_hpa) if p == row["pressure_hpa"]]
            legacy = ""
            if len(indices) == 1 and row["terrain_status"] == "present":
                legacy = _number(data.icing_score[indices[0], point.index])
            rows.append({"route_point": point.index, "legacy_icing_score_0_3": legacy, **row})
    return rows


def write_research_csv(path: Path, rows) -> None:
    rows = list(rows)
    if not rows:
        raise ValueError("PILOT-006: no rows")
    with Path(path).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
