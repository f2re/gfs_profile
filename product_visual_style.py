"""Shared visual language for model weather products (presentation only).

Unknown and uncovered values are distinct. Colour emphasises values; the
scientific decision thresholds are not changed by this module.
"""
from __future__ import annotations
import math

PAPER = "#F8FAFC"
INK = "#172B3D"
MUTED = "#526779"
GRID = "#DBE4EB"
MISSING = "#E0E6EB"
DIVIDER = "#C3D2DE"
GROUND = "#86562F"
GROUND_TINT = "#F1E5D4"
VIS_CRITICAL = "#F6C9C7"
VIS_REDUCED = "#FBE5BF"
VISIBILITY_KEY = ("менее 1 км", "от 1 до <5 км")
CEILING_KEY = ("ниже 300 м", "от 300 до <1000 м")
RISK_TINTS = ("#EDF1F4", "#F5EDC7", "#F8DBAF", "#F5C8C6", "#D98282")


def finite(value):
    try:
        return math.isfinite(float(value))
    except (ValueError, TypeError, OverflowError):
        return False


def visibility_tint(value):
    """Existing route thresholds: presentation only."""
    if not finite(value) or float(value) < 0:
        return MISSING
    return VIS_CRITICAL if value < 1 else VIS_REDUCED if value < 5 else "#FFFFFF"


def ceiling_tint(value, status):
    if status == "absent":
        return "#FFFFFF"
    if status != "present" or not finite(value) or value < 0:
        return MISSING
    return VIS_CRITICAL if value < 300 else VIS_REDUCED if value < 1000 else "#FFFFFF"


def signal_display_state(value, known):
    """Known zero has no ink; unknown never becomes zero."""
    if not known or not finite(value) or float(value) < 0:
        return "unknown"
    return "active" if float(value) > 0 else "zero"


def precip_amount_text(value):
    if not finite(value) or float(value) < 0:
        return "—"
    if value == 0:
        return "0"
    if value < .05:
        return "<0,1"
    return f"{value:.1f}" if value < 10 else f"{value:.0f}"


def interval_text(value):
    return f"{float(value):g}" if finite(value) and float(value) > 0 else "—"


def visibility_text(value, *, cap=False):
    if not finite(value) or value < 0:
        return "—"
    if cap and value >= 10:
        return "≥10"
    # Very close to a colour boundary, rounding must not change the class.
    if 0 < value < .01:
        return "<0.01"
    if value < 1:
        return f"{value:.2f}" if value < .995 else "<1"
    for limit in (5, 10):
        if value < limit and round(value, 1) == limit:
            return f"<{limit}"
    return f"{value:.1f}".removesuffix(".0")


def ceiling_height_text(value):
    if not finite(value) or value < 0:
        return "—"
    text = f"{value:.0f}"
    for limit in (300, 1000):
        if value < limit and int(text) == limit:
            return f"<{limit}"
    return text
