"""Regional plan and height sections of the same twelve sampled radials.

Axes are true bearings from the destination. A wedge summarizes only its
centre line. It is not an interpolation of weather between the radials.
"""
from __future__ import annotations

from collections import Counter
from io import BytesIO
from threading import RLock

import numpy as np
from matplotlib import patheffects
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.collections import LineCollection
from matplotlib.colors import ListedColormap
from matplotlib.figure import Figure
from matplotlib.patches import Circle, Wedge
from matplotlib.path import Path
from matplotlib.transforms import Bbox

from approach_product import GEOD, RANK, percent_green
from basemap_cache import basemap_data_dir, iter_layer_features
from icing_geography import _resolution, city_candidates, draw_basemap

INK, SUB = "#153147", "#496374"
COLORS = {"na": "#EAF0F2", "red": "#C85353", "gray": "#A1AFBB", "yellow": "#EDB549", "green": "#138365"}
ORDER = sorted(COLORS, key=RANK.get)
PALETTE = tuple(COLORS[key] for key in ORDER)
LOCK = RLock()
DPI = 170
WIDTH = 10.5


def _projector(lat, lon):
    """WGS84 azimuthal equidistant projection in kilometres, as for sampling."""
    def project(lons, lats):
        if np.ndim(lons):
            x0 = np.full_like(lons, lon, dtype=float)
            y0 = np.full_like(lats, lat, dtype=float)
        else:
            x0, y0 = lon, lat
        bearing, _, metres = GEOD.inv(x0, y0, lons, lats)
        azimuth = np.radians(bearing)
        return np.sin(azimuth) * metres / 1000, np.cos(azimuth) * metres / 1000

    return project


def _ray(azimuth):
    angle = np.radians(azimuth)
    return np.array([np.sin(angle), np.cos(angle)])


def _interval(radius):
    return next(step for step in (10, 20, 25, 50, 100, 200) if radius <= 6 * step)


def _grid(rows):
    radii = np.unique([r["distance_km"] for r in rows])
    heights = np.unique([r["height_m"] for r in rows])
    by_number = {r["number"]: r["azimuth"] for r in rows}
    if set(by_number) != set(range(1, 13)) or len(radii) < 2 or len(heights) < 2:
        raise ValueError("Для карты нужны 12 направлений и разрезы по высоте и дальности.")
    ranks = np.full((12, len(heights), len(radii)), RANK["gray"], dtype=int)
    hpos = {v: i for i, v in enumerate(heights)}
    rpos = {v: i for i, v in enumerate(radii)}
    for r in rows:
        ranks[r["number"] - 1, hpos[r["height_m"]], rpos[r["distance_km"]]] = RANK[r["color"]]
    return sorted(by_number.items()), radii, heights, ranks


def _page(height, title, name, subtitle, incomplete):
    fig = Figure(figsize=(WIDTH, height), dpi=DPI, facecolor="white")
    FigureCanvasAgg(fig)
    renderer = fig.canvas.get_renderer()

    def caption(x, down, label, size, color=INK, weight="normal", width=None, ha="left"):
        text = fig.text(x / WIDTH, 1 - down / height, label, fontsize=size, color=color,
                        fontweight=weight, ha=ha, va="center", parse_math=False)
        if width:
            ratio = width * DPI / max(1, text.get_window_extent(renderer).width)
            if ratio < 1:
                text.set_fontsize(size * ratio)
        return text

    location = " ".join(str(name).split())
    if len(location) > 35:
        location = location[:34] + "…"
    caption(.30, .31, title, 20, weight="bold", width=5.65)
    caption(10.2, .31, location, 16, ha="right", width=4.0, weight="bold")
    caption(.30, .68, subtitle, 12.5, SUB, width=9.89)
    labels = [("green", "Сильный сигнал"), ("yellow", "Средний сигнал"),
              ("red", "Нет срабатываний"), ("gray", "Нет оценки")]
    for x, (key, label) in zip((.40, 3.05, 5.79, 8.29), labels):
        caption(x, 1.085, "●", 19, COLORS[key], ha="center")
        caption(x + .20, 1.10, label, 11.7, weight="bold")
    if incomplete:
        caption(10.2, height - .18, "Часть данных отсутствует", 10, "#894C09", "bold", ha="right")
    return fig, caption


def _png(fig):
    result = BytesIO()
    fig.canvas.print_png(result)
    fig.clear()
    return result.getvalue()


def _cities(ax, bbox, project, radius, rays):
    """Keep labels outside distance markers, badges and the sampled rays."""
    west, east, south, north = bbox
    cities = {name: (pop, lon, lat) for name, lon, lat, pop, *_ in city_candidates(bbox)}
    places = basemap_data_dir() / "natural_earth/10m/ne_10m_populated_places"
    resolution = ("10m" if all(places.with_suffix(ext).is_file() for ext in (".shp", ".shx", ".dbf"))
                  else _resolution("places"))
    if resolution:
        try:
            for city in iter_layer_features("places", (south, north, west, east), resolution):
                lon, lat = city.points[0]
                if city.name and south < lat < north and west < lon < east:
                    cities.setdefault(city.name, (city.population or 0, lon, lat))
        except (OSError, ValueError):
            pass
    renderer = ax.figure.canvas.get_renderer()
    occupied = [t.get_window_extent(renderer).expanded(1.4, 1.65) for t in ax.texts]
    routes = [Path(ax.transData.transform([[0, 0], ray * radius * 1.05])) for ray in rays]
    inset = ax.bbox.expanded(.98, .98)
    angles = np.linspace(0, 2*np.pi, 181)
    rim = Path(ax.transData.transform(.976 * radius * np.c_[np.cos(angles), np.sin(angles)]))
    placed = 0
    for name, (_, lon, lat) in sorted(cities.items(), key=lambda item: -item[1][0])[:80]:
        if placed == 24:
            break
        x, y = project(lon, lat)
        if np.hypot(x, y) < .09 * radius or not inset.contains(*ax.transData.transform((x, y))):
            continue
        label = ax.annotate(name, (x, y), textcoords="offset points", xytext=(4, 4),
                            fontsize=9.8, color=INK, zorder=12, parse_math=False)
        label.set_path_effects([patheffects.withStroke(linewidth=3, foreground="white")])
        for dx, dy in ((5, 3), (-5, 3), (5, -3), (-5, -3)):
            label.set_position((dx, dy))
            label.set_ha("left" if dx > 0 else "right")
            label.set_va("bottom" if dy > 0 else "top")
            box = label.get_window_extent(renderer).expanded(1.11, 1.45)
            dot = Bbox.from_bounds(*ax.transData.transform((x, y)), 1, 1).padded(6)
            if not all(inset.contains(*p) for p in box.get_points()):
                continue
            if any(b.overlaps(box) or b.overlaps(dot) for b in occupied):
                continue
            if rim.intersects_bbox(box, filled=False):
                continue
            if any(line.intersects_bbox(box, filled=False) for line in routes):
                continue
            occupied.extend([box, dot])
            placed += 1
            ax.plot(x, y, "o", ms=3.5, color=INK, mec="white", mew=.65, zorder=11)
            break
        else:
            label.remove()


def _region(ax, lat, lon, radius):
    extent = radius * 1.26
    ax.set(xlim=(-extent, extent), ylim=(-extent, extent), xticks=[], yticks=[],
           facecolor="#F3F5F4", aspect="equal")
    for edge in ax.spines.values():
        edge.set_color("#D5DFE3")
    margin = extent * np.sqrt(2) / 110
    half_width = np.degrees(np.arcsin(min(1, np.sin(np.radians(margin)) /
                                           max(np.cos(np.radians(lat)), 1e-8))))
    west, east = lon - half_width, lon + half_width
    if west < -180 or east > 180 or abs(lat) + margin >= 90:
        west, east = -180, 180
    bbox = west, east, max(-90, lat - margin), min(90, lat + margin)
    project = _projector(lat, lon)
    layers = draw_basemap(ax, bbox, project, ax.patch)
    return bbox, project, layers


def _green_share(data):
    active = data[data != RANK["na"]]
    return np.mean(active == RANK["green"]) if active.size else 0.0


def _plan(grid, lat, lon, name, subtitle, incomplete):
    bearings, radii, heights, ranks = grid
    radius = radii[-1]
    height = 12.66
    fig, caption = _page(height, "Направления подлёта", name, subtitle, incomplete)
    ax = fig.add_axes([.30 / WIDTH, 1 - 11.24 / height, 9.9 / WIDTH, 9.9 / height])
    bbox, project, layers = _region(ax, lat, ((lon + 180) % 360) - 180, radius)
    rays = []
    edges = np.r_[0, (radii[1:] + radii[:-1]) / 2, radius]
    for number, azimuth in bearings:
        ray = _ray(azimuth)
        rays.append(ray)
        peak = ranks[number-1].max(axis=0)
        color = PALETTE[peak.max()]
        fraction = _green_share(ranks[number-1])
        opacity = .12 + .54 * fraction if peak.max() == RANK["green"] else .24
        centre = 90 - azimuth
        ax.add_patch(Wedge((0, 0), radius, centre-15, centre+15, fc=color, alpha=opacity,
                           ec="white", lw=1.2, zorder=2))
        ax.add_patch(Wedge((0, 0), radius, centre-15, centre+15, width=.047*radius,
                           fc=color, ec="white", lw=1, zorder=6))
        ax.plot(*np.outer(ray, [0, radius*.95]), color="white", lw=6.4, zorder=7)
        points = np.outer(edges, ray)
        segments = np.stack((points[:-1], points[1:]), axis=1)
        ax.add_collection(LineCollection(segments, lw=4.6, colors=[PALETTE[i] for i in peak], zorder=8))
        ax.annotate("", xy=ray*radius*.885, xytext=ray*radius*.956,
                    arrowprops={"arrowstyle": "-|>", "color": INK, "lw": 1.5,
                                "path_effects": [patheffects.withStroke(linewidth=3, foreground="white")]},
                    zorder=10)
        x, y = ray * radius * 1.13
        ax.text(x, y, f"{number:02d}  {azimuth:03.0f}°", va="center", ha="center",
                fontsize=11, color="white", weight="bold", zorder=13,
                bbox=dict(fc=INK, ec="white", lw=1, boxstyle="round,pad=.38"))
    step = _interval(radius)
    for distance in range(step, int(radius), step):
        if distance > .92*radius:
            continue
        ax.add_patch(Circle((0, 0), distance, fill=False, ec=INK, lw=.68,
                            alpha=.54, ls=(0, (4, 4)), zorder=6))
        ax.text(*(_ray(45) * distance), f"{distance}", va="center", ha="center",
                fontsize=9.2, weight="bold", color=INK, zorder=10,
                bbox=dict(fc="white", ec="none", alpha=.9, boxstyle="round,pad=.14"))
    ax.plot(0, 0, "o", ms=13, color=INK, mec="white", mew=2.2, zorder=14)
    ax.plot(0, 0, "o", ms=4, color="white", zorder=15)
    _cities(ax, bbox, project, radius, rays)
    caption(.30, 11.50, f"Радиус {radius:g} км   ·   Шаг {radii[1]:g} км   ·   До {heights[-1]/1000:g} км над землёй",
            12, weight="bold")
    caption(10.2, 11.50, f"{lat:.4f}°   {lon:.4f}°", 11, ha="right")
    caption(.30, 11.86, "Азимут от точки. Лепесток показывает максимум по лучу, линия — по высоте на каждом удалении.",
            11, SUB, width=9.9)
    caption(.30, 12.17, "Чем насыщеннее зелёная заливка, тем больше доля ячеек, где сигнал сильный.", 11, SUB)
    caption(.30, 12.48, "Основа Natural Earth" if layers else "Схема без фоновых слоёв карты", 10, SUB)
    return _png(fig)


def _sections(grid, rows, name, subtitle, incomplete):
    bearings, radii, heights, ranks = grid
    radius = radii[-1]
    height = 15.33
    fig, caption = _page(height, "Разрезы по направлениям", name, subtitle, incomplete)
    caption(.30, 1.52, "↑  Высота над землёй, км", 12, weight="bold")
    caption(10.2, 1.52, f"Удаление, км   ·   Шаг {radii[1]:g} км   ·   К точке →", 12, ha="right", weight="bold")
    palette = ListedColormap(PALETTE)
    step = _interval(radius)
    xticks = [d for d in range(0, int(radius), step) if d < radius - step*.55] + [radius]
    peak = ranks.max(axis=(1, 2))
    causes = {n: Counter() for n, _ in bearings}
    for row in rows:
        n = row["number"]
        if row["color"] in ("green", "yellow") and RANK[row["color"]] == peak[n - 1]:
            causes[n].update(row.get("reasons", ())[:1])
    for i, (number, azimuth) in enumerate(bearings):
        col, line = i % 2, i // 2
        x, y = .56 + col * 5.06, 2.18 + line * 2.10
        ax = fig.add_axes([x/WIDTH, 1-(y+1.40)/height, 4.44/WIDTH, 1.40/height])
        data = ranks[i]
        key = ORDER[peak[i]]
        caption(x, y-.23, "●", 17, COLORS[key])
        caption(x+.26, y-.22, f"{number:02d}   {azimuth:03.0f}°", 13, weight="bold")
        if causes[number]:
            cause = causes[number].most_common(1)[0][0]
            cause = {"встречный": "встречный ветер", "боковой": "боковой ветер"}.get(cause, cause)
            caption(x+3.50, y-.22, cause, 11.2, SUB, width=2.08, ha="right")
        share = _green_share(data)
        label = percent_green(share)
        caption(x+4.44, y-.22, label, 12, COLORS["green"], "bold", ha="right")
        ax.pcolormesh(radii, heights/1000, data, shading="nearest", cmap=palette,
                      vmin=-.5, vmax=len(COLORS)-.5, edgecolors=(1, 1, 1, .22), linewidth=.22)
        ax.set(xticks=xticks, yticks=range(6), ylim=(0, 5), xlim=(radius, 0))
        ax.grid(color="white", alpha=.45, lw=.55)
        ax.tick_params(colors=SUB, length=0, labelsize=9.3, pad=5)
        for edge in ax.spines.values():
            edge.set_visible(False)
    caption(.30, 14.71, "Процент — доля зелёных ячеек разреза. Рядом указана частая причина максимального сигнала.",
            11.1, SUB, width=9.9)
    note = ("Светлый фон • нет применимых критериев. Эти ячейки исключены из доли."
            if np.any(ranks == RANK["na"]) else
            f"В нижнем ряду ({heights[0]:g} м) учтены и явления во всём столбе.")
    caption(.30, 15.15, note, 10, SUB)
    return _png(fig)


def render_approach(rows, lat, lon, name, subtitle):
    """Return deterministic PNGs without global pyplot state or network I/O."""
    grid = _grid(rows)
    incomplete = bool(np.any(grid[-1] == RANK["gray"])) or any(row.get("incomplete") for row in rows)
    with LOCK:
        return (_plan(grid, lat, lon, name, subtitle, incomplete),
                _sections(grid, rows, name, subtitle, incomplete))
