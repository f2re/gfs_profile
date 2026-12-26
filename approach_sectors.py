"""Polar sampling and fixed-AGL connectivity for one GFS valid time.

Connectivity is a property of the sampled field. It is not a flight plan.
Axis data remain available alongside area and angular-width statistics.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import math

import numpy as np

from approach_product import GEOD, RANK, classify, diagnose, radial_geometry
from approach_settings import HAZARDS, LIMITS, SURFACE_HAZARDS
from gfs_core import GfsProfileError

COLUMN = ("cb", "showers", "thunder")
# Preserve columns and ordering in existing CSV and viewer data.
CONTEXT_FLAGS = COLUMN + SURFACE_HAZARDS
LABELS = tuple(value[0] for value in LIMITS.values()) + tuple(HAZARDS.values())
_BITS = {label: 1 << i for i, label in enumerate(LABELS)}
PATH_NAMES = ("путь не найден", "до центра с жёлтыми участками", "до центра без срабатываний", "нет оценки")


@dataclass
class SectorCube:
    heights: np.ndarray
    radii: np.ndarray
    edges: np.ndarray
    selected: int
    ranks: np.ndarray
    incomplete: np.ndarray
    column_warn: np.ndarray
    column_missing: np.ndarray
    shares: np.ndarray
    paths: np.ndarray
    traces: np.ndarray
    u: np.ndarray
    v: np.ndarray
    temp_c: np.ndarray
    courses: np.ndarray
    reason_bits: np.ndarray
    azimuths: np.ndarray
    axis: list
    labels: tuple = LABELS
    weather: dict | None = None


def weather_fields(profiles, shape):
    """Level fields and column context. Preserve clear (inf) versus unknown (nan)."""
    out = {}
    for key in ("cloud_pct", "lwc_gm3", "icing_index", "shear_ms_km", "icing", "turbulence"):
        def get(row):
            return (row["hazards"].get(key) if key in HAZARDS else row.get(key))
        out[key] = np.array([[get(row) for row in col] for col in profiles], float).reshape(shape)
    out["turbulence"][..., 0] = np.nan
    for key in ("ceiling_m", "vis_m", "precip_mmh", "gust_ms", "conv_mmh", "cape_jkg",
                "terrain_m", *CONTEXT_FLAGS):
        values = [p[0]["hazards"].get(key) if key in HAZARDS else p[0].get(key) for p in profiles]
        out[key] = np.broadcast_to(np.array(values, float).reshape(*shape[:-1], 1), shape)
    return out


def subdivisions(radius):
    """Odd count retains the exact centre line and limits the outer arc to 10 km."""
    return math.ceil(math.radians(30) * radius / 10) | 1


def sector_geometry(lat, lon, radius, *, count=None):
    # Reuse validation and the geodesic definition of the original 12 axes.
    next(radial_geometry(lat, lon, radius))
    n = count or subdivisions(radius)
    if n < 3 or n % 2 != 1:
        raise ValueError("Требуется нечётное число направлений внутри сектора.")
    for sector in range(12):
        for j in range(n):
            angle = (sector * 30 + (j - n // 2) * (30 / n)) % 360
            for r in range(0, radius + 1, 10):
                x, y, back = GEOD.fwd(lon, lat, angle, r * 1000) if r else (lon, lat, angle + 180)
                yield dict(number=sector + 1, azimuth=angle, distance_km=r, lat=y, lon=x,
                           course_deg=back % 360)


def area_shares(ranks, edges):
    """AEQD plan area, keeping missing area explicit in the denominator."""
    weights = np.diff(np.square(np.asarray(edges, dtype=float)))
    weights /= weights.sum()
    values = np.stack([np.einsum("sdh,d->sh", (ranks == code).mean(axis=1), weights)
                     for code in range(len(RANK))], axis=-1)
    return values / values.sum(axis=-1, keepdims=True)


def _wind_status(u, v, bearing, prefs):
    # Same signed along-track projection as in the point classifier. Recheck
    # both ends on the actual geodesic segment when the azimuth changes.
    from approach_product import wind_components_array
    head, cross = wind_components_array(u, v, bearing[..., None])
    status = np.zeros_like(head, dtype=np.uint8)
    for key, value in (("head", head), ("cross", cross)):
        if key in prefs.disabled:
            continue
        lo, hi = getattr(prefs, key)
        status = np.maximum(status, np.select(
            [~np.isfinite(value), value > hi, value >= lo], [2, 3, 1], default=0))
    return status.astype(np.uint8)


def _link_checks(x, y, profiles, heights, prefs, cancel_event=None):
    """Check straight and lateral links at <= 0.9 km spacing on WGS84.

    The nearest 0.25° node can change twice in one 10 km interval. A missing
    intermediate profile must never create a connection. Grid nodes in use
    are already decoded by read_approach; no forecast requests in this loop.
    """
    nodes = {}
    for profile in profiles:
        p = profile[0]
        nodes.setdefault((p["grid_lat"], p["grid_lon"]), profile)
    lookup = np.full((721, 1440), -1, np.int32)
    stationary = np.full((len(nodes) + 1, len(heights)), 2, np.uint8)
    u = np.full(stationary.shape, np.nan)
    v = np.full_like(u, np.nan)
    # Reuse classification for all non-directional criteria. Last row is unknown.
    no_wind = replace(prefs, disabled=tuple(set(prefs.disabled) | {"head", "cross"}))
    aloft = no_wind.aloft()
    for idx, ((lat, lon), col) in enumerate(nodes.items()):
        lookup[round(lat * 4) + 360, round(lon * 4) % 1440] = idx
        flags = col[0]["hazards"]
        checks = [flags.get(k) for k in COLUMN if k not in prefs.disabled]
        column = 3 if any(checks) else 2 if None in checks else 0
        for h, row in enumerate(col):
            u[idx, h], v[idx, h] = row["u"], row["v"]
            values = {"temp": row["temp_c"], "ceiling": row["ceiling_m"]}
            color, _, missing = classify(values, row["hazards"], no_wind if heights[h] == 10 else aloft)
            stationary[idx, h] = max(column, 3 if color == "green" else 2 if missing
                                     else 1 if color == "yellow" else 0)
    links = {}
    for step in (0, -1, 1):
        source = slice(None, -1) if step > 0 else slice(1, None) if step < 0 else slice(None)
        dest = slice(1, None) if step > 0 else slice(None, -1) if step < 0 else slice(None)
        start, end = (slice(None), source, slice(1, None)), (slice(None), dest, slice(None, -1))
        bearing, _, distance = GEOD.inv(x[start], y[start], x[end], y[end])
        status = np.zeros((*distance.shape, len(heights)), dtype=np.uint8)
        for i in range(17):
            if cancel_event is not None and cancel_event.is_set():
                raise GfsProfileError("Расчёт подлёта отменён.")
            lon, lat, back = GEOD.fwd(x[start], y[start], bearing, distance * (i / 16))
            if i == 0 or i == 16:
                # Avoid floating-point roundoff switching nodes at a half-grid tie.
                lon, lat = (x[start], y[start]) if i == 0 else (x[end], y[end])
            ids = lookup[np.rint(lat * 4).astype(int) + 360, np.rint(lon * 4).astype(int) % 1440]
            np.maximum(status, stationary[ids], out=status)
            np.maximum(status, _wind_status(u[ids], v[ids], back + 180, prefs), out=status)
        links[step] = status
    return links


def connectivity(ranks, incomplete, column_warn, column_missing, links=None):
    """Fixed-level dynamic programming within each 30° sector.

    A possible but unverified crossing of missing data yields 'unknown',
    never a trace. Minimize yellow steps before lateral shifts. Compute
    outward from the common centre, then trace the solution inward.
    """
    sectors, width, length, levels = ranks.shape
    unknown = incomplete | column_missing[..., None] | (ranks == RANK["gray"]) | (ranks == RANK["na"])
    closed = (ranks == RANK["green"]) | column_warn[..., None]
    state = np.select([closed, unknown, ranks == RANK["yellow"]], [3, 2, 1], default=0)
    # One unknown costs more than a whole path of intermediate cells.
    unit = length + 1
    penalty = np.array([0, unit, unit**2, np.inf])
    cost = penalty[state[:, :, 0]]
    directions = np.zeros(ranks.shape, dtype=np.int8)
    for r in range(1, length):
        here, inner = state[:, :, r], state[:, :, r - 1]
        straight = here if links is None else np.maximum(here, links[0][:, :, r - 1])
        best = cost + penalty[straight]
        if r > 1:  # all bearings have the same spatial endpoint at r=0
            for step in (-1, 1):
                src, dst = (slice(None, -1), slice(1, None)) if step == 1 else (slice(1, None), slice(None, -1))
                # Both orthogonal neighbours must also pass; no corner cutting.
                edge = np.maximum(np.maximum(here[:, src], here[:, dst]), inner[:, src])
                if links is not None:
                    edge = np.maximum(edge, links[step][:, :, r - 1])
                candidate = cost[:, dst] + penalty[edge] + 1
                better = candidate < best[:, src]
                directions[:, src, r][better] = step
                best[:, src] = np.minimum(best[:, src], candidate)
        cost = best
    # Prefer a central sample for paths with equal scores.
    order = np.argsort(abs(np.arange(width) - width // 2), kind="stable")
    choice = order[cost[:, order].argmin(axis=1)]
    score = cost.min(axis=1)
    paths = np.select([~np.isfinite(score), score >= unit**2, score >= unit],
                      [0, 3, 1], default=2).astype(np.uint8)
    paths[:, 0] = 3  # 10 m is a surface diagnostic, not a route level
    traces = np.full((sectors, levels, length), -1, dtype=np.int16)
    s, h = np.indices(choice.shape)
    valid = (paths == 1) | (paths == 2)
    for r in reversed(range(length)):
        traces[:, :, r][valid] = choice[valid]
        choice += directions[s, choice, r, h]
    return paths, traces


def evaluate_sectors(geometry, profiles, heights, prefs, cancel_event=None):
    """Classify one angular slice at a time to bound memory at 500 km."""
    radii = np.arange(0, prefs.radius + 1, 10)
    edges = np.r_[0., (radii[1:] + radii[:-1]) / 2, prefs.radius]
    width, remainder = divmod(len(geometry), 12 * len(radii))
    if remainder or width < 3 or width % 2 != 1 or len(geometry) != len(profiles):
        raise GfsProfileError("Неполная геометрия секторов.")
    shape = (12, width, len(radii), len(heights))
    ranks = np.empty(shape, np.uint8)
    incomplete = np.empty(shape, bool)
    reasons = np.empty(shape, np.uint16)
    u, v, temp = (np.empty(shape) for _ in range(3))
    warn, missing = (np.zeros(shape[:-1], bool) for _ in range(2))
    def point_field(key):
        return np.array([p[key] for p in geometry]).reshape(shape[:-1])
    courses = point_field("course_deg")
    azimuths = point_field("azimuth")[:, :, 0]
    axis = []
    keys = [key for key in COLUMN if key not in prefs.disabled]
    for i in range(12 * width):
        if cancel_event is not None and cancel_event.is_set():
            raise GfsProfileError("Расчёт подлёта отменён.")
        s, j = divmod(i, width)
        sl = slice(i * len(radii), (i + 1) * len(radii))
        rows = diagnose(geometry[sl], profiles[sl], heights, prefs)
        if j == width // 2:
            axis.extend(rows)
        for d, profile in enumerate(profiles[sl]):
            flags = profile[0]["hazards"]
            warn[s, j, d] = any(flags.get(k) is True for k in keys)
            missing[s, j, d] = any(flags.get(k) is None for k in keys)
        for index, row in enumerate(rows):
            d, h = divmod(index, len(heights))
            pos = (s, j, d, h)
            ranks[pos] = RANK[row["color"]]
            incomplete[pos] = row["incomplete"]
            reasons[pos] = sum(_BITS[label] for label in row["reasons"])
            u[pos], v[pos], temp[pos] = row["u"], row["v"], row["temp_c"]
    x, y = point_field("lon"), point_field("lat")
    links = _link_checks(x, y, profiles, heights, prefs, cancel_event)
    paths, traces = connectivity(ranks, incomplete, warn, missing, links)
    selected = list(heights).index(prefs.height)
    if not np.any(ranks[..., selected] != RANK["na"]):
        # For example a ground-only fog criterion cannot describe a 1 km slice.
        selected = int(np.argmax((ranks != RANK["na"]).any(axis=(0, 1, 2))))
    return SectorCube(np.array(heights), radii, edges, selected,
                      ranks, incomplete, warn, missing, area_shares(ranks, edges), paths, traces,
                      u, v, temp, courses, reasons, azimuths, axis, weather=weather_fields(profiles, shape))
