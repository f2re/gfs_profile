"""One native-height route domain for diagnostics and presentation."""
from __future__ import annotations

import numpy as np

ROUTE_DOMAIN_TOP_GPM = 4000.0
ROUTE_NATIVE_TOP_HPA = 300
ROUTE_DOMAIN_VERSION = "route_native_low_domain_v1"


def route_native_heights(data):
    """Geopotential height difference above each verified model surface.

    Preserve every native coordinate; never infer terrain from the first
    isobaric level. No terrain -> unknown, not zero.
    """
    height = np.asarray(data.height_m, dtype=float)
    result = np.full(height.shape, np.nan)
    pressure = np.asarray(data.levels_hpa, dtype=float)
    for j, point in enumerate(data.waypoints):
        audit = getattr(point, "terrain", None)
        if audit is None:
            continue
        surface = audit.surface
        h = height[:, j] - surface.zg_gpm
        valid = np.isfinite(h) & (h >= 0) & (pressure <= surface.pressure_hpa)
        result[:, j] = np.where(valid, h, np.nan)
    return result


def route_domain_mask(data, top=ROUTE_DOMAIN_TOP_GPM):
    heights = route_native_heights(data)
    return np.isfinite(heights) & (heights <= top)


def route_domain_column(data, field, point_index):
    """Limit existing vertical risk policy to native nodes in 0–4000 gpm.

    Legacy callers/analytic fixtures without the new coordinate contract keep
    their historical calculation. Native service requires verified terrain.
    """
    values = np.asarray(getattr(data, field)[:, point_index], dtype=float)
    points = getattr(data, "waypoints", ())
    if (not hasattr(data, "height_m") or not hasattr(data, "levels_hpa")
            or len(points) <= point_index or getattr(points[point_index], "terrain", None) is None):
        return values
    surface = points[point_index].terrain.surface
    h = np.asarray(data.height_m[:, point_index], dtype=float) - surface.zg_gpm
    p = np.asarray(data.levels_hpa, dtype=float)
    mask = np.isfinite(h) & (h >= 0) & (h <= ROUTE_DOMAIN_TOP_GPM) & (p <= surface.pressure_hpa)
    return np.where(mask, values, np.nan)


def finite_max_or_zero(values):
    a = np.asarray(values, dtype=float)
    valid = a[np.isfinite(a)]
    return float(np.max(valid)) if valid.size else 0.0
