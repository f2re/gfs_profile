"""Native GFS terrain-coordinate contract (not geometric terrain clearance).

The isobaric fields and the native HGT/PRES surface reference must come from
the same point subset, run and lead. Unknown terrain is not sea level.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd


HEIGHT_COLUMN = "height_above_model_surface_gpm"
METHOD_VERSION = "native_surface_mask_v1"


@dataclass(frozen=True)
class ModelSurface:
    zg_gpm: float
    pressure_hpa: float

    def __post_init__(self):
        if not np.isfinite([self.zg_gpm, self.pressure_hpa]).all():
            raise ValueError("Missing or invalid native surface reference")
        if not -1000 <= self.zg_gpm <= 10000 or not 0 < self.pressure_hpa <= 1100:
            raise ValueError("Invalid native surface HGT/PRES range")


@dataclass(frozen=True)
class TerrainAudit:
    surface: ModelSurface
    excluded_below_ground: tuple[float, ...]
    invalid_coordinates: int

    def metadata(self):
        return {
            "method": METHOD_VERSION,
            "surface_source": "GFS HGT/PRES surface, same point/run/lead",
            "surface_zg_gpm": self.surface.zg_gpm,
            "surface_pressure_hpa": self.surface.pressure_hpa,
            "height_coordinate": "Zg - model surface Zg (gpm); not geometric clearance",
            "excluded_below_ground_hpa": list(self.excluded_below_ground),
            "invalid_coordinate_rows": self.invalid_coordinates,
        }


def read_model_surface(datasets) -> ModelSurface:
    """Read scalar native PRES (Pa) and HGT (gpm) without a guessed datum.

    ecCodes exposes native GFS HGT:surface as orog with units m. Do not
    accept geopotential z (m2 s-2) as height or pressure reduced to MSL.
    """
    from gfs_subset import GribFieldSelector, select_grib_field

    def read(names, allowed_units):
        field = select_grib_field(datasets, GribFieldSelector(
            names=names, type_of_level=("surface",), step_types=("instant",),
        ))
        if field is None:
            raise ValueError(f"Missing native surface field: {names[0]}")
        array = field.data_array
        units = str(array.attrs.get("units") or array.attrs.get("GRIB_units") or "").strip().lower()
        if units and units not in allowed_units:
            raise ValueError(f"Unexpected native surface unit: {units}")
        values = np.asarray(array.values, dtype=float)
        if values.size != 1 or not np.isfinite(values.flat[0]):
            raise ValueError(f"Invalid scalar native surface field: {names[0]}")
        return float(values.flat[0])

    p_pa = read(("sp", "pres"), {"pa", "pascal", "pascals"})
    zg = read(("orog", "gh", "hgt"), {"gpm", "m", "gp m", "geopotential metre", "geopotential meter"})
    return ModelSurface(zg, p_pa / 100.0)


def screen_native_levels(frame: pd.DataFrame, surface: ModelSurface):
    """Return a copy with physical levels only, before derivative diagnostics.

    Strict intersection: p <= Ps and Zg >= Zg_s. Invalid coordinates and
    below-ground native levels are counted separately. No values are changed,
    invented or silently remapped to another pressure level.
    """
    p = frame["pressure_hpa"].to_numpy(dtype=float)
    z = frame["geopotential_height_m"].to_numpy(dtype=float)
    finite = np.isfinite(p) & np.isfinite(z) & (p > 0)
    below = finite & ((p > surface.pressure_hpa) | (z < surface.zg_gpm))
    keep = finite & ~below
    out = frame.loc[keep].copy()
    out[HEIGHT_COLUMN] = out["geopotential_height_m"] - surface.zg_gpm
    if "level_source" not in out:
        out["level_source"] = "GFS isobaric"
    audit = TerrainAudit(surface, tuple(sorted(set(float(v) for v in p[below]), reverse=True)),
                         int(np.count_nonzero(~finite)))
    return out.reset_index(drop=True), audit


def native_level_row(frame, level_hpa):
    """Exact native pressure selection; never borrow a neighbouring level."""
    if frame.empty or "pressure_hpa" not in frame:
        return None
    p = frame["pressure_hpa"].to_numpy(dtype=float)
    selected = frame.loc[np.isfinite(p) & np.isclose(p, float(level_hpa), rtol=0, atol=1e-4)]
    return selected.iloc[0] if len(selected) == 1 else None


def level_status(audit, level_hpa, row):
    if row is not None:
        return "present"
    if audit is not None and any(abs(float(level_hpa)-p) <= 1e-4 for p in audit.excluded_below_ground):
        return "below_ground"
    return "unknown"
