"""PILOT-006 actual-input parity and independent-tile packing audit.

One input must give exactly the same diagnostics through both adapters.
Different NOMADS tiles may be repacked; compatibility is based on the actual
GRIB messages' ecCodes packingError, never a generic meteorological epsilon.
"""
from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace

import numpy as np

from icing_io import load_icing_input
from icing_research import column_from_input, point_request, route_columns

RAW_NAMES = {
    "t": "raw_temperature_k", "q": "raw_specific_humidity", "gh": "raw_height_gpm",
    "clwmr": "raw_cloud_water_kgkg", "tcc": "raw_cloud_fraction_pct",
    "icmr": "raw_cloud_ice_kgkg", "rwmr": "raw_rain_water_kgkg", "w": "raw_vertical_velocity_pas",
}
SURFACE_NAMES = {"sp": "surface_pressure_pa", "orog": "surface_height_gpm",
                 "gh": "surface_height_gpm"}
DISCRETE = (
    "terrain_status", "in_route_domain", "godske_m8d20", "cloud_liquid_eligible",
    "cloud_water_conflict", "godske_cloud_overlap_node", "cold_rain",
    "column_cloud_status", "column_godske_status", "column_sfip_status",
    "column_cloud_partial", "column_godske_partial", "column_sfip_partial",
    "column_lower_open", "column_upper_open",
)


def packing_intervals_overlap(a, b, error_a, error_b):
    """Necessary compatibility: two reported packing-error intervals overlap."""
    if not np.isfinite([a, b]).all():
        return False
    if a == b:
        return True
    if error_a is None or error_b is None:
        return False
    if not np.isfinite([error_a, error_b]).all() or min(error_a, error_b) < 0:
        return False
    return abs(a-b) <= error_a + error_b


def _packing_snapshot(inputs, lat, lon):
    """Read the actual Section 5 receipts and ecCodes double values at the node."""
    import eccodes as ec

    def get(gid, key):
        try:
            return ec.codes_get(gid, key)
        except ec.CodesInternalError:
            return None

    snapshot = {}
    lon = (lon + 180) % 360 - 180
    for path in inputs.paths:
        with path.open("rb") as stream:
            while True:
                gid = ec.codes_grib_new_from_file(stream)
                if gid is None:
                    break
                try:
                    short, level_type = get(gid, "shortName"), get(gid, "typeOfLevel")
                    if level_type == "surface" and short in SURFACE_NAMES:
                        key = (SURFACE_NAMES[short], None)
                    elif level_type == "isobaricInhPa" and short in RAW_NAMES:
                        key = (RAW_NAMES[short], float(ec.codes_get(gid, "level")))
                    else:
                        continue
                    if key in snapshot:
                        raise RuntimeError(f"duplicate GRIB message {key}")
                    if (int(ec.codes_get(gid, "dataDate")) != int(inputs.run.date) or
                            int(ec.codes_get(gid, "dataTime")) != int(inputs.run.cycle)*100 or
                            int(ec.codes_get(gid, "endStep")) != inputs.lead or
                            get(gid, "stepType") != "instant"):
                        raise RuntimeError(f"wrong GRIB time for {key}")
                    latitudes = ec.codes_get_array(gid, "latitudes")
                    longitudes = (ec.codes_get_array(gid, "longitudes") + 180) % 360 - 180
                    matches = np.flatnonzero((latitudes == lat) & (longitudes == lon))
                    if len(matches) != 1:
                        raise RuntimeError(f"missing exact GRIB node {key}")
                    index = int(matches[0])
                    value = float(ec.codes_get_array(gid, "values")[index])
                    missing = not np.isfinite(value)
                    if get(gid, "bitmapPresent") == 1:
                        missing |= ec.codes_get_array(gid, "bitmap")[index] == 0
                    if (get(gid, "numberOfMissing") or 0) > 0:
                        missing |= value == get(gid, "missingValue")
                    snapshot[key] = {
                        "value": None if missing else value,
                        "template": get(gid, "dataRepresentationTemplateNumber"),
                        "packing_type": get(gid, "packingType"),
                        "reference": get(gid, "referenceValue"),
                        "binary_scale": get(gid, "binaryScaleFactor"),
                        "decimal_scale": get(gid, "decimalScaleFactor"),
                        "bits_per_value": get(gid, "bitsPerValue"),
                        "packing_error": get(gid, "packingError"),
                    }
                finally:
                    ec.codes_release(gid)
    return snapshot


def _decoded_matches(row_value, ec_value):
    if row_value == "":
        return ec_value is None
    if ec_value is None:
        return False
    # cfgrib may expose float32; verify the exact cast, not a chosen tolerance.
    return row_value == ec_value or row_value == float(np.float32(ec_value))


def _audit_tiles(wide, narrow, map_col, route_col):
    if map_col.key != route_col.key or len(map_col.rows) != len(route_col.rows):
        raise RuntimeError("PILOT-006: mismatched map/route key or inventory")
    lat, lon = map_col.key.grid_lat, map_col.key.grid_lon
    a, b = _packing_snapshot(wide, lat, lon), _packing_snapshot(narrow, lat, lon)
    errors, raw_diffs, raw_checked, derived_deltas = [], 0, 0, {}
    surface_checked = False
    for m, r in zip(map_col.rows, route_col.rows):
        pressure = m["pressure_hpa"]
        if pressure != r["pressure_hpa"]:
            errors.append(f"pressure mismatch {pressure}")
            continue
        raw_keys = [(name, pressure) for name in RAW_NAMES.values()]
        if not surface_checked:
            raw_keys += [(name, None) for name in set(SURFACE_NAMES.values())]
            surface_checked = True
        for name, level in raw_keys:
            key = (name, level)
            if key not in a or key not in b:
                errors.append(f"missing GRIB packing receipt {key}")
                continue
            first, second = a[key], b[key]
            av, bv = first["value"], second["value"]
            raw_checked += 1
            if not (_decoded_matches(m[name], av) and _decoded_matches(r[name], bv)):
                errors.append(f"cfgrib/ecCodes decode mismatch {key}")
            if av == bv and m[name] == r[name]:
                continue
            raw_diffs += 1
            compatible = (av is not None and bv is not None and
                          packing_intervals_overlap(av, bv, first["packing_error"], second["packing_error"]))
            receipt = {"field": name, "level_hpa": level, "wide": first, "narrow": second,
                       "wide_cfgrib": m[name], "narrow_cfgrib": r[name],
                       "packing_compatible": compatible}
            print("PILOT-006 packing " + json.dumps(receipt, sort_keys=True, allow_nan=False))
            if not compatible:
                errors.append(f"incompatible raw values {key}")
        for key in DISCRETE:
            if m[key] != r[key]:
                errors.append(f"{pressure} hPa {key}: {m[key]} != {r[key]}")
        for key, value in m.items():
            if key == "source_files" or key in DISCRETE or key.startswith("raw_") or key in SURFACE_NAMES.values():
                continue
            other = r[key]
            if isinstance(value, float) and isinstance(other, float):
                derived_deltas[key] = max(derived_deltas.get(key, 0), abs(value-other))
            elif value != other:
                errors.append(f"{pressure} hPa {key}: {value} != {other}")
    print("PILOT-006 tile audit " + json.dumps({
        "lead_h": map_col.key.lead_h, "raw_checked": raw_checked, "raw_differences": raw_diffs,
        "max_derived_absolute_deltas": derived_deltas, "errors": errors,
    }, sort_keys=True, allow_nan=False))
    if errors:
        raise RuntimeError("PILOT-006: cross-tile gate failed: " + "; ".join(errors[:8]))


def run_pilot006_smoke(*profiles):
    failures = []
    for profile in profiles:
        run, lead = profile.run, profile.lead_hour
        lat, lon = profile.grid_lat, profile.grid_lon
        try:
            wide = load_icing_input(point_request(run, lead, lat, lon, width=.5))
            map_col = column_from_input(wide, lat, lon)
            point = SimpleNamespace(index=0, grid_lat=lat, grid_lon=lon, lead_hour=lead,
                                    valid_time_utc=run.run_datetime_utc + timedelta(hours=lead))
            route = SimpleNamespace(run=run, waypoints=[point])
            same, = route_columns(route, loader=lambda req: wide)
            if same != map_col:
                raise RuntimeError("PILOT-006: identical-input parity failed")
            if not any(row["terrain_status"] == "present" and row["sfip_index_0_100"] != "" for row in map_col.rows):
                raise RuntimeError("PILOT-006: no valid research SFIP nodes")
            print(f"PILOT-006: +{lead} {lat},{lon}: {len(map_col.rows)} native rows; identical-input parity PASS")
            narrow = load_icing_input(point_request(run, lead, lat, lon))
            route_col, = route_columns(route, loader=lambda req: narrow)
            _audit_tiles(wide, narrow, map_col, route_col)
            print(f"PILOT-006: +{lead} cross-tile packing compatibility and categorical parity PASS")
        except Exception as exc:
            print(f"PILOT-006: +{lead} FAIL {type(exc).__name__}: {exc}")
            failures.append(f"+{lead}: {exc}")
    if failures:
        raise RuntimeError("PILOT-006 live gate blocked: " + "; ".join(failures))
