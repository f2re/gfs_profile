"""Availability is independent of the numeric maximum of known route signals."""
from __future__ import annotations

import math
import numpy as np

from ceiling_status import surface_ceiling
from route_low_domain import ROUTE_DOMAIN_TOP_GPM, route_domain_mask
from vertical_coordinates import native_level_row


def _finite(value):
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def diagnostic_known_masks(data, point_index):
    """Masks shared by PNG and CSV; geometry alone never proves a diagnosis."""
    j = point_index
    def column(name):
        values = getattr(data, name, None)
        return (np.full(len(data.levels_hpa), np.nan) if values is None
                else np.asarray(values, float)[:, j])
    temperature = column("temperature_c")
    rh = column("humidity_pct")
    wind = np.isfinite(column("u_wind_ms")) & np.isfinite(column("v_wind_ms"))
    masks = {
        "cloud": np.isfinite(temperature) & np.isfinite(rh),
        "icing": np.isfinite(column("icing_score")) & np.isfinite(temperature) & np.isfinite(rh),
        "turbulence": np.isfinite(column("turbulence_score")) & wind,
        "wind": wind & np.isfinite(column("wind_speed_ms")),
    }
    profile = getattr(data.waypoints[j], "profile", None)
    if profile is not None and not profile.empty:
        for i, pressure in enumerate(data.levels_hpa):
            row = native_level_row(profile, pressure)
            for kind in ("cloud", "icing", "turbulence"):
                key = kind + "_proxy_known"
                if key in profile:
                    value = row.get(key, False) if row is not None else False
                    masks[kind][i] = _finite(value) and bool(value)
            if "vertical_shear_ms_per_km" in profile:
                masks["turbulence"][i] &= row is not None and _finite(row.get("vertical_shear_ms_per_km"))
    return masks


def convection_data_quality(surface):
    """Every input capable of changing thunder_score must have known coverage."""
    values = [getattr(surface, key, None) for key in
              ("cape_jkg", "cin_jkg", "convective_cloud_pct", "conv_precip_mm", "conv_precip_rate_mmh")]
    interval = getattr(surface, "conv_precip_interval_hours", None)
    complete = (all(_finite(value) for value in values) and _finite(interval) and float(interval) > 0
                and getattr(surface, "cape_layer", "180–0 hPa AGL") == "180–0 hPa AGL")
    available = any(_finite(values[i]) for i in (0, 2, 3, 4))
    return {"complete": bool(complete), "available": bool(available)}


def surface_data_quality(surface):
    """Report missing inputs separately from the diagnostic grade."""
    missing = []
    available = False
    surface_known = {
        "видимость": _finite(getattr(surface, "visibility_km", None)),
        "облачный потолок": surface_ceiling(surface).status != "unknown",
        "осадки": _finite(getattr(surface, "precip_mm", None)) and _finite(getattr(surface, "precip_interval_hours", None))
            and getattr(surface, "precip_source", "accumulation") == "accumulation",
        "конвекция": convection_data_quality(surface)["complete"],
    }
    for label, known in surface_known.items():
        available |= known
        if not known:
            missing.append(label)
    # A diagnosed positive phenomenon is still evidence when other fields lack coverage.
    available |= str(getattr(surface, "phenomena", "—") or "—") != "—"
    available |= _finite(getattr(surface, "precip_rate_mmh", None))
    available |= convection_data_quality(surface)["available"]
    return {"complete": not missing, "available": bool(available), "missing": missing}


def route_point_quality(data, point_index):
    """Return known-signal availability and completeness without changing R."""
    point = data.waypoints[point_index]
    domain = route_domain_mask(data)[:, point_index]
    masks = diagnostic_known_masks(data, point_index)
    surface = surface_data_quality(point.surface)
    missing = list(surface["missing"])
    available = surface["available"]
    terrain = getattr(point, "terrain", None)
    coordinate_gap = False
    if terrain is not None:
        pressure = np.asarray(data.levels_hpa, float)
        heights = np.asarray(data.height_m[:, point_index], float) - terrain.surface.zg_gpm
        above_top = pressure[np.isfinite(heights) & (heights > ROUTE_DOMAIN_TOP_GPM)]
        # A missing coordinate below the first verified above-domain level can
        # belong to 0–4 km. Never infer its height or silently drop its coverage.
        upper_boundary_pressure = above_top.max() if above_top.size else 0.0
        excluded = getattr(terrain, "excluded_below_ground", ())
        physical = (pressure <= terrain.surface.pressure_hpa) & (pressure > upper_boundary_pressure)
        physical &= ~np.isin(pressure, excluded)
        coordinate_gap = bool((physical & ~np.isfinite(heights)).any())
    if not domain.any() or coordinate_gap:
        missing.append("вертикальное покрытие")
    if domain.any():
        for key, label in (("icing", "обледенение"), ("turbulence", "болтанка"), ("wind", "ветер")):
            known = masks[key][domain]
            available |= bool(known.any())
            if not known.all():
                missing.append(label)
        profile = getattr(point, "profile", None)
        if profile is not None and "liquid_microphysics_complete" in profile:
            for i in np.flatnonzero(domain):
                row = native_level_row(profile, data.levels_hpa[i])
                if row is None:
                    continue
                temperature = row.get("temperature_c")
                complete = row.get("liquid_microphysics_complete", False)
                if _finite(temperature) and -30 <= float(temperature) <= .5 and not (_finite(complete) and bool(complete)):
                    missing.append("жидкая вода: частичные поля / оценка по T и влажности")
                    break
    return {"complete": not missing, "available": bool(available), "missing": missing}


def route_risk_text(data, point_index):
    quality = route_point_quality(data, point_index)
    if not quality["available"]:
        return "н/д"
    return str(int(data.waypoints[point_index].risk_score)) + ("" if quality["complete"] else "*")
