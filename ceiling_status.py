"""Native GFS cloudCeiling semantics shared by products and renderers."""
from __future__ import annotations

import math
from typing import Iterable, Literal, NamedTuple

GFS_NO_CEILING_M = 20000.0
GFS_NO_CEILING_TOLERANCE_M = 1.0
CeilingStatus = Literal["present", "absent", "unknown"]


class CeilingValue(NamedTuple):
    agl_m: float | None
    status: CeilingStatus


def native_ceiling(value: object) -> CeilingValue:
    """Do not confuse a GRIB missing value with the UPP 20 km sentinel.

    Heights outside the supported range remain unknown. The existing one-metre
    packing tolerance applies on both sides of the sentinel, not to all larger
    values. Zero is a valid surface ceiling; no terrain subtraction is needed.
    """
    try:
        height = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return CeilingValue(None, "unknown")
    if not math.isfinite(height) or height < 0:
        return CeilingValue(None, "unknown")
    if abs(height - GFS_NO_CEILING_M) <= GFS_NO_CEILING_TOLERANCE_M:
        return CeilingValue(None, "absent")
    if height > GFS_NO_CEILING_M:
        return CeilingValue(None, "unknown")
    return CeilingValue(height, "present")


def surface_ceiling(surface: object) -> CeilingValue:
    """Read normalized AGL; legacy raw field is only a no-ceiling witness."""
    height = getattr(surface, "ceiling_m", None)
    if height is not None:
        return native_ceiling(height)
    raw = native_ceiling(getattr(surface, "ceiling_msl_gpm", None))
    return raw if raw.status == "absent" else CeilingValue(None, "unknown")


def route_ceiling_text(surfaces: Iterable[object]) -> str:
    """Minimum known ceiling; mark incomplete coverage, never infer clear sky."""
    values = tuple(surface_ceiling(surface) for surface in surfaces)
    heights = [value.agl_m for value in values if value.agl_m is not None]
    unknown = not values or any(value.status == "unknown" for value in values)
    if heights:
        return f"{min(heights):.0f} м" + ("*" if unknown else "")
    return "?" if unknown else "нет"
