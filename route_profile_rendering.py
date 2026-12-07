from __future__ import annotations

"""Two-mode route-profile renderer.

Objective GFS fields and point risk are shared. ``simple`` uses restrained
display smoothing and pictograms; ``pro`` keeps an academic layer set. Card
boundaries and aggregated risk are identical in both modes.
"""

from pathlib import Path

import numpy as np

import route_profile_plot as _legacy
import route_profile_render_professional as _professional
import route_profile_render_simple as _simple
from route_profile import RouteProfileData
from route_profile_mobile import has_native_terrain, render_route_page, render_route_overview, page_groups, write_route_product_attachments
from route_profile_icons import draw_hazard_icon
from route_profile_render_common import confirmed_thunder
from route_profile_visual_style import PALETTE

_COMMON_FEATURES = frozenset({"native_height_domain_0_4000", "native_waypoint_columns", "portrait_pages",
                              "separate_ice_cat_lanes", "surface_table", "coverage_gaps",
                              "no_horizontal_smoothing", "full_route_pages", "screen_vector_arrows", "wind_speed_scale"})
ROUTE_RENDER_FEATURES = {
    "simple": _COMMON_FEATURES | {"wind_flow_arrows"},
    "pro": _COMMON_FEATURES | {"wind_flow_arrows", "numeric_wind_from", "separate_thermodynamic_sheet", "temperature_dewpoint_pairs", "rh_values", "focus_0_2000"},
}


def render_features(mode: str) -> frozenset[str]:
    name = str(mode).strip().lower()
    if name not in ROUTE_RENDER_FEATURES:
        raise ValueError("mode must be simple or pro")
    return ROUTE_RENDER_FEATURES[name]


def _surface_masks(data: RouteProfileData) -> tuple[np.ndarray, np.ndarray]:
    thunder = np.asarray([confirmed_thunder(point) for point in data.waypoints], dtype=bool)
    precip = np.asarray([(point.surface.precip_mm or 0.0) >= 0.2 for point in data.waypoints], dtype=bool) & ~thunder
    return thunder, precip


def _draw_simple_surface_weather(ax, data: RouteProfileData) -> None:
    thunder, precip = _surface_masks(data)
    for mask, key, pressure, size, color in (
        (thunder, "thunder", 973.0, 0.037, PALETTE.thunder),
        (precip, "precip", 980.0, 0.026, PALETTE.precip),
    ):
        runs = _legacy._mask_runs(mask)
        if len(runs) > 5:
            runs = sorted(runs, key=lambda item: item[1] - item[0], reverse=True)[:5]
        for start, end in sorted(runs):
            center = float(np.mean([data.waypoints[index].distance_km for index in range(start, end + 1)]))
            draw_hazard_icon(ax, key, center, pressure, size=size, color=color, zorder=10)


def _draw_professional_surface_tags(ax, data: RouteProfileData) -> None:
    thunder, precip = _surface_masks(data)
    for mask, text, pressure, color in (
        (thunder, "TSRA", 970.0, PALETTE.thunder),
        (precip, "RA", 982.0, PALETTE.precip),
    ):
        runs = _legacy._mask_runs(mask)
        if len(runs) > 8:
            runs = sorted(runs, key=lambda item: item[1] - item[0], reverse=True)[:8]
        for start, end in sorted(runs):
            center = float(np.mean([data.waypoints[index].distance_km for index in range(start, end + 1)]))
            ax.text(
                center,
                pressure,
                text,
                ha="center",
                va="center",
                fontsize=5.8,
                fontweight="bold",
                color=color,
                zorder=10,
                bbox={"boxstyle": "round,pad=0.16", "fc": "white", "ec": color, "lw": 0.7, "alpha": 0.91},
            )


def write_route_profile_png(data: RouteProfileData) -> Path:
    """Single-image compatibility API; full native delivery uses attachments."""
    if has_native_terrain(data):
        groups = page_groups(len(data.waypoints))
        count = len(groups) * (3 if data.mode == "pro" else 1)
        if len(groups) > 1:
            return render_route_overview(data, count, archive_present=False)
        return render_route_page(data, groups[0], page=1, page_count=1)
    # Legacy fixtures without model terrain retain the pressure-coordinate view.
    if data.mode == "pro":
        return _professional.render_professional_route_profile(data)
    return _simple.render_simple_route_profile(data)


# Presentation-only integration patches. Objective fields and point risk are not
# modified here.
_simple._draw_surface_weather = _draw_simple_surface_weather
_professional._draw_surface_tags = _draw_professional_surface_tags
_legacy.write_route_profile_png = write_route_profile_png
