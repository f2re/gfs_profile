"""Lightweight map extent policy shared by current and saved messenger flows."""
from __future__ import annotations

import math

MAP_RADIUS_KM = 500.0
MAP_MAX_RADIUS_KM = 1000.0
MAP_RADIUS_CHOICES = (100, 250, 500, 750, 1000)
MAP_MAX_GRID_POINTS = 20000


def checked_map_radius(value: float) -> float:
    try:
        radius = float(value)
        if isinstance(value, bool) or not math.isfinite(radius) or not 1 <= radius <= MAP_MAX_RADIUS_KM:
            raise ValueError
        return radius
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError(f"Радиус обзора должен быть в диапазоне 1..{MAP_MAX_RADIUS_KM:g} км") from exc
