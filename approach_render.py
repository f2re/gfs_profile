"""Polar GFS cells and height sections across the full width of each sector."""
from __future__ import annotations

from io import BytesIO
from threading import RLock

import numpy as np
from matplotlib import patheffects
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.colors import ListedColormap, to_rgb
from matplotlib.figure import Figure
from matplotlib.patches import Circle
from matplotlib.path import Path
from matplotlib.transforms import Bbox

from approach_product import GEOD, RANK
from basemap_cache import basemap_data_dir, iter_layer_features
from icing_geography import _resolution, city_candidates, draw_basemap

INK, SUB = "#153147", "#496374"
COLORS = {"na": "#E9EFF3", "red": "#D5787B", "gray": "#8A9CAF", "yellow": "#F0C259", "green": "#087F70"}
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


def _page(height, title, name, subtitle, selected):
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
    caption(.30, .68, subtitle, 12.5, SUB, width=6.7)
    caption(10.2, .68, f"{selected:g} м над землёй", 13, ha="right", weight="bold", width=3)
    labels = [("green", "Сильный сигнал"), ("yellow", "Средний сигнал"),
              ("red", "Нет срабатываний"), ("gray", "Нет оценки")]
    for x, (key, label) in zip((.40, 3.05, 5.79, 8.29), labels):
        caption(x, 1.085, "●", 19, COLORS[key], ha="center")
        caption(x + .20, 1.10, label, 11.7, weight="bold")
    return fig, caption


def _png(fig):
    result = BytesIO()
    fig.canvas.print_png(result)
    fig.clear()
    return result.getvalue()


def _cities(ax, bbox, project, radius, rays):
    """Keep labels outside distance markers, badges and sector boundaries."""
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


def _polar_mesh(cube):
    """Cell edges in map kilometres, with subdivisions only to draw curved arcs."""
    count = cube.ranks.shape[1]
    angles = np.linspace(-15, 345, 12 * count + 1)
    # Keep the outer edge within one screen pixel of the circle for short radii.
    repeat = int(np.ceil(15 / count))
    fine = np.linspace(angles[0], angles[-1], (len(angles)-1) * repeat + 1)
    x, y = _ray(fine[:, None]) * np.asarray(cube.edges)
    return x, y, repeat


def _field(ax, cube):
    x, y, repeat = _polar_mesh(cube)

    def flat(values):
        return np.repeat(values.reshape(-1, len(cube.radii)), repeat, axis=0)

    idx = cube.selected
    ranks = flat(cube.ranks[..., idx])
    ax.pcolormesh(x, y, ranks, cmap=ListedColormap(PALETTE), shading="flat",
                  alpha=.81, vmin=-.5, vmax=len(PALETTE)-.5, zorder=2)
    # A convective signal has no resolved vertical limits. Don't invent them.
    gaps = cube.column_missing | cube.incomplete[..., idx]
    for mask, hatch in ((cube.column_warn, "////"), (gaps, "...")):
        if mask.any():
            ax.pcolor(x, y, np.ma.masked_where(~flat(mask), ranks), facecolors="none",
                      cmap=ListedColormap(["none"]), edgecolors=INK, linewidths=0,
                      hatch=hatch, alpha=.72, zorder=4)


def _plan(cube, lat, lon, name, subtitle):
    radius = cube.radii[-1]
    height = 12.76
    fig, caption = _page(height, "Направления подлёта", name, subtitle, cube.heights[cube.selected])
    ax = fig.add_axes([.30 / WIDTH, 1 - 11.24 / height, 9.9 / WIDTH, 9.9 / height])
    bbox, project, layers = _region(ax, lat, ((lon + 180) % 360) - 180, radius)
    _field(ax, cube)
    rays = []
    for i in range(12):
        azimuth = i*30
        boundary = _ray(azimuth-15)
        rays.append(boundary)
        ax.plot(*np.outer(boundary, [0, radius]), color="white", lw=1.25, alpha=.90, zorder=7)
        x, y = _ray(azimuth) * radius * 1.13
        ax.text(x, y, f"{i+1:02d}  {azimuth:03d}°", va="center", ha="center",
                fontsize=11, color="white", weight="bold", zorder=13,
                bbox=dict(fc=INK, ec="white", lw=1, boxstyle="round,pad=.38"))
    ax.add_patch(Circle((0, 0), radius, fill=False, ec=INK, lw=.9, alpha=.74, zorder=8))
    step = _interval(radius)
    for distance in range(step, int(radius), step):
        if distance > .92*radius:
            continue
        ax.add_patch(Circle((0, 0), distance, fill=False, ec=INK, lw=.72,
                            alpha=.6, ls=(0, (4, 4)), zorder=6))
        ax.text(*(_ray(45) * distance), f"{distance}", va="center", ha="center",
                fontsize=9.2, weight="bold", color=INK, zorder=10,
                bbox=dict(fc="white", ec="none", alpha=.9, boxstyle="round,pad=.14"))
    ax.plot(0, 0, "o", ms=10, color=INK, mec="white", mew=2.1, zorder=14)
    ax.plot(0, 0, "o", ms=3, color="white", zorder=15)
    _cities(ax, bbox, project, radius, rays)
    caption(.30, 11.51, f"Радиус {radius:g} км   ·   Шаг 10 км   ·   Секторы по 30°", 12, weight="bold")
    caption(10.2, 11.51, f"{lat:.4f}°   {lon:.4f}°", 11, ha="right")
    caption(.30, 11.86, "Азимут от центра. Цвет в каждой части сектора относится к высоте карты.", 11, SUB)
    caption(.30, 12.16, "Штриховка — Cb, ливень или гроза в столбе. Точки — неполные данные.", 11, SUB)
    caption(.30, 12.52, "Основа Natural Earth" if layers else "Схема без фоновых слоёв карты", 10, SUB)
    if (cube.ranks[..., cube.selected] == RANK["na"]).any():
        caption(10.2, 12.52, "Светлый фон — критерии неприменимы", 10, SUB, ha="right")
    return _png(fig)


def _section_cells(ranks):
    """Count all angular samples equally within one distance/height bin.

    For a tie choose the higher-ranked class. A minority strong signal must
    remain visible even if only one off-axis sample triggered the threshold.
    """
    counts = np.stack([(ranks == r).sum(axis=0).T for r in range(len(RANK))], axis=-1)
    main = len(RANK) - 1 - np.argmax(counts[..., ::-1], axis=-1)
    fraction = counts.max(axis=-1) / ranks.shape[0]
    secondary = (main != RANK["green"]) & (counts[..., RANK["green"]] > 0)
    return main, fraction, secondary


def _share(fraction):
    if not np.isfinite(fraction):
        return "—"
    pct = round(float(fraction) * 100, 10)
    return "<1%" if 0 < pct < .5 else ">99%" if 99.5 <= pct < 100 else f"{pct:.0f}%"


def _sections(cube, name, subtitle):
    radius = cube.radii[-1]
    height = 16.45
    selected = cube.heights[cube.selected]
    fig, caption = _page(height, "Секторы по высоте", name, subtitle, selected)
    caption(.30, 1.52, "↑  Высота над землёй, км", 12, weight="bold")
    caption(10.2, 1.52, "Удаление, км   ·   Шаг 10 км   ·   К центру →", 12, ha="right", weight="bold")
    palette = np.array([to_rgb(c) for c in PALETTE])
    step = _interval(radius)
    xticks = [d for d in range(0, int(radius), step) if d < radius - step*.55] + [radius]
    heights = cube.heights / 1000
    z = np.r_[0., (heights[1:]+heights[:-1])/2, heights[-1]]
    relation = ListedColormap([INK, COLORS["yellow"], COLORS["red"], COLORS["gray"]])
    for i in range(12):
        col, line = i % 2, i // 2
        x, y = .56 + col * 5.06, 2.18 + line * 2.10
        left, bottom = x/WIDTH, 1-(y+1.40)/height
        ax = fig.add_axes([left, bottom, 4.22/WIDTH, 1.40/height])
        caption(x, y-.22, f"{i+1:02d}   {i*30:03d}°", 13, weight="bold")
        caption(x+1.87, y-.22, f"{selected:g} м", 10.8, SUB, ha="center")
        active = np.any(cube.ranks[i, :, :, cube.selected] != RANK["na"])
        for dx, key in ((2.53, "green"), (3.53, "red")):
            fraction = cube.shares[i, cube.selected, RANK[key]]
            if not active:
                fraction = np.nan
            caption(x+dx, y-.22, "●", 14, COLORS[key])
            caption(x+dx+.24, y-.22, _share(fraction), 11.8, weight="bold")
        main, fraction, secondary = _section_cells(cube.ranks[i])
        colors = np.dstack([palette[main], .30 + .70 * fraction])
        ax.pcolormesh(cube.edges, z, colors, shading="flat")
        missing = np.any(cube.incomplete[i], axis=0).T | cube.column_missing[i].any(axis=0)
        k, j = np.where(missing & (main != RANK["gray"]))
        ax.hlines((z[k] + 3*z[k+1])/4, cube.edges[j], cube.edges[j+1], color=INK, lw=.55)
        k, j = np.where(secondary)
        ax.scatter((cube.edges[j] + cube.edges[j+1])/2, (z[k] + z[k+1])/2,
                   color="#064D44", s=6, ec="white", lw=.25, zorder=5)
        ax.set(xticks=xticks, yticks=range(6), ylim=(0, 5), xlim=(radius, 0))
        ax.vlines(cube.edges[1:-1], 0, 5, color="white", alpha=.43, lw=.44)
        ax.hlines(z[1:-1], 0, radius, color="white", alpha=.25, lw=.35)
        ax.grid(axis="y", color="white", alpha=.55, lw=.5)
        ax.tick_params(colors=SUB, length=0, labelsize=9.3, pad=5)
        # Small markers denote the selected height without covering any data.
        for xpos, mark in ((0, ">"), (1, "<")):
            ax.plot(xpos, selected/1000, marker=mark, color=INK, ms=5, zorder=8,
                    clip_on=False, transform=ax.get_yaxis_transform())
        strip = fig.add_axes([(x+4.32)/WIDTH, bottom, .12/WIDTH, 1.40/height])
        strip.pcolormesh([0, 1], z, cube.paths[i, :, None], cmap=relation,
                         vmin=-.5, vmax=3.5, linewidth=.22, edgecolors="white")
        strip.set_axis_off()
        for edge in ax.spines.values():
            edge.set_visible(False)
    caption(.30, 14.71, f"Проценты — доли площади на {selected:g} м. Цвет ячейки преобладает по ширине сектора.",
            11.1, SUB, width=9.9)
    caption(.30, 15.01, "Чем ярче цвет, тем больше его доля. Точка отмечает локальный сильный сигнал.", 11, SUB)
    if cube.incomplete.any() or cube.column_missing.any():
        caption(.30, 15.30, "Чёрточка — неполные данные.", 10.5, SUB)
    if (cube.ranks == RANK["na"]).any():
        caption(10.2, 15.30, "Светлый фон — нет применимых критериев.", 10.5, SUB, ha="right")
    caption(.30, 15.61, "Полоса справа — найден ли путь до центра на одной высоте.", 11, weight="bold")
    for x, code, label in ((.30, 2, "Без срабатываний"), (3.01, 1, "С жёлтыми участками"),
                           (6.07, 0, "Путь не найден"), (8.14, 3, "Нет оценки")):
        caption(x, 15.95, "■", 12, relation(code))
        caption(x+.24, 15.95, label, 10.9, SUB)
    caption(.30, 16.26, "Нижний ряд — 10 м и явления в столбе. Расстояние уменьшается от края к центру.",
            10.4, SUB, width=9.9)
    return _png(fig)


def render_approach(cube, lat, lon, name, subtitle):
    """Return deterministic PNGs without global pyplot state or network I/O."""
    with LOCK:
        return (_plan(cube, lat, lon, name, subtitle), _sections(cube, name, subtitle))
