from __future__ import annotations

import math
import tempfile
import time
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import BoundaryNorm, ListedColormap
from matplotlib.patches import Rectangle
from PIL import Image

from basemap_cache import local_basemap_overlay
from geocode import GeoPoint
from gfs_core import CACHE_DIR, GfsProfileError, ProgressCallback
from composite_map_io import (
    MAP_BASEMAP_DEFAULT,
    _emit, _validate_basemap, validate_composite_map_frames,
)

WEATHER_CODE_ICONS = {
    "RA": "☔", "SN": "❄", "FZRA": "❄☔", "IP": "◆",
    "RASN": "☔❄", "UP": "◇", "FG": "≋", "TS": "⚡",
    "TSRA": "⚡", "TSSN": "⚡",
}
PRECIP_PHENOMENA = {"RA", "SN", "FZRA", "IP", "RASN", "UP", "TS", "TSRA", "TSSN"}
CLOUD_COLORS = ("#ffffff00", "#e9ecef52", "#d0d5da66", "#aeb6bd75", "#858f988a")
CLOUD_BOUNDS = (0, 20, 40, 60, 80, 101)
PRECIP_COLORS = ("#ffffff00", "#dff6dd80", "#bceabb99", "#83d184ad", "#48b85ac2", "#189643d6", "#086b32e3")
PRECIP_BOUNDS = (0, 0.1, 0.5, 1, 3, 7, 15, 999)
POINT_COLOR = "#D32F2F"
# These are presentations of the existing categorical diagnostics, not new
# meteorological thresholds. Every hazardous native cell remains visible even
# when representative symbols are spaced out on a regional overview.
HAZARD_COLORS = ("#9563B377", "#C7446877", "#CF902E77", "#748C9B77")
HAZARD_CODES = {"TS": 1, "TSRA": 1, "TSSN": 1, "FZRA": 2, "IP": 3, "FG": 4}
SYMBOL_PRIORITY = {"TS": 60, "TSRA": 60, "TSSN": 60, "FZRA": 50, "IP": 40,
                   "FG": 30, "SN": 20, "RASN": 20, "RA": 10, "UP": 10}

def weather_code_icon(code: str) -> str:
    return WEATHER_CODE_ICONS.get(str(code or ""), "")

def _masked(values, mask):
    if values is None:
        return None
    return np.ma.masked_where(~mask, values)


def _line_in_view(points: list[tuple[float, float]], radius_km: float) -> bool:
    limit = radius_km * 1.2
    return any(math.hypot(x, y) <= limit for x, y in points)


def _draw_line_collection(
    ax,
    lines: list[list[tuple[float, float]]],
    *,
    color: str,
    linewidth: float,
    alpha: float,
    zorder: float,
    radius_km: float,
) -> None:
    for pts in lines:
        if len(pts) < 2 or not _line_in_view(pts, radius_km):
            continue
        ax.plot(
            [point[0] for point in pts],
            [point[1] for point in pts],
            color=color,
            linewidth=linewidth,
            alpha=alpha,
            zorder=zorder,
        )


def _basemap_status_text(stats: dict) -> str:
    status = stats.get("status")
    if status == "disabled":
        return "Подложка: базовая"
    if status == "missing_cache":
        warnings = stats.get("warnings") or ["локальный кэш не найден"]
        return "Подложка: " + str(warnings[0])
    if status != "ok":
        return "Подложка: локальный кэш не найден"
    warnings = stats.get("warnings") or []
    warning_text = f" · {warnings[0]}" if warnings else ""
    return f"Подложка: Natural Earth {stats.get('resolution') or ''}{warning_text}"


def _draw_legend(fig, data: dict) -> None:
    """Use the map's exact colours, lower bin edges and symbol dictionary."""
    interval = float(data.get("precip_interval_hours") or 0.0)
    period = f"за {interval:g} ч" if interval > 0 else "за период"
    estimate = data.get("precip_source") == "PRATE integrated"
    amount = f"Осадки {period}, мм" + (" · оценка" if estimate else "")
    def label(x, y, text, size=11, *, color="#263238", bold=False, align="left"):
        fig.text(x, y, text, ha=align, va="center", color=color,
                 weight="bold" if bold else "normal", fontsize=size)

    def scale(x, width, title, values, colors, bounds):
        label(x, .210, title, 12, bold=True)
        if values is None:
            label(x, .180, "нет данных")
            return
        step = width / len(colors)
        for i, (color, level) in enumerate(zip(colors, bounds)):
            fig.add_artist(Rectangle((x+i*step, .184), step, .013,
                                     transform=fig.transFigure, facecolor=color,
                                     edgecolor="#C9D4DE", linewidth=.5))
            label(x+(i+.5)*step, .171, f"{level:g}+".replace(".", ","), 10, align="center")

    scale(.044, .36, "Облачность, %", data.get("cloud"), CLOUD_COLORS, CLOUD_BOUNDS)
    scale(.46, .50, amount, data.get("precip"), PRECIP_COLORS, PRECIP_BOUNDS)
    label(.043, .145, "+", 18, color=POINT_COLOR, bold=True)
    label(.082, .145, "выбранная точка", bold=True)
    label(.406, .145, "км — видимость")
    if data.get("u500") is not None and data.get("v500") is not None:
        label(.655, .145, "→ куда дует ветер на 500 гПа")
    symbols = (
        ("RA", "дождь"), ("SN", "снег"), ("TS", "гроза"),
        ("FZRA", "переохлаждённый дождь"), ("IP", "ледяная крупа"), ("FG", "видимость <1 км"),
        ("RASN", "дождь со снегом"), ("UP", "вид осадков не уточнён"),
    )
    for i, (code, meaning) in enumerate(symbols):
        x = (.064, .433, .745)[i%3]
        y = .117 - .025*(i//3)
        if code in HAZARD_CODES:
            fig.add_artist(Rectangle((x-.017, y-.009), .034, .018,
                transform=fig.transFigure, facecolor=HAZARD_COLORS[HAZARD_CODES[code]-1], edgecolor="none"))
        label(x, y, weather_code_icon(code), 13, align="center")
        label(x+.032, y, meaning, 10.7)
    label(.73, .067, "у значка — мм/ч", 10.7)
    label(.043, .048, "Цветная заливка — все ячейки явления; значки — отдельные узлы", 9.8)


def _phenomenon_font_size(x: np.ndarray, y: np.ndarray, pixel_size: int) -> float:
    density = max(x.shape) if getattr(x, "ndim", 0) >= 2 else 1
    base = 10.0 if pixel_size >= 1100 else 8.5
    if density <= 10:
        return base
    if density <= 16:
        return base - 1.0
    return max(6.0, base - 2.0)


def _format_rate(value: float | None) -> str:
    if value is None or not math.isfinite(float(value)):
        return ""
    numeric = max(0.0, float(value))
    if numeric < 10:
        return f"{numeric:.1f}"
    return f"{numeric:.0f}"


def _hazard_grid(data: dict) -> np.ma.MaskedArray | None:
    codes = data.get("phenomenon_code")
    if codes is None:
        return None
    mask = np.asarray(data["mask"], dtype=bool)
    code_grid = np.asarray(codes, dtype=object)
    if code_grid.shape != mask.shape:
        return None
    values = np.zeros(mask.shape, dtype=float)
    for code, category in HAZARD_CODES.items():
        values[(code_grid == code) & mask] = category
    return np.ma.masked_where(values == 0, values)


def _draw_hazard_zones(ax, data: dict):
    values = _hazard_grid(data)
    if values is None or not values.count():
        return None
    mesh = ax.pcolormesh(data["x"], data["y"], values,
                        cmap=ListedColormap(HAZARD_COLORS),
                        norm=BoundaryNorm([.5, 1.5, 2.5, 3.5, 4.5], 4),
                        shading="auto", zorder=3.7)
    mesh.set_gid("composite_map_hazard_zones")
    return mesh


def _phenomenon_indices(data: dict, *, pixel_size: int):
    """Pick legible symbols at their original cells, with hazardous cells first."""
    mask = np.asarray(data["mask"], dtype=bool)
    codes = np.asarray(data["phenomenon_code"], dtype=object)
    cells = [tuple(index) for index in np.argwhere(mask)
             if str(codes[tuple(index)] or "") in WEATHER_CODE_ICONS]
    if float(data.get("radius_km", 100)) <= 100:
        return cells
    x, y = np.asarray(data["x"]), np.asarray(data["y"])
    # Tile count is fixed for a given output size and radius throughout an
    # animation. No stride can accidentally skip a small dangerous zone.
    count = 13 if pixel_size >= 1100 else 11
    span = 2.16 * float(data["radius_km"])
    rates = data.get("precip_rate_mmh")
    rates = np.asarray(rates, dtype=float) if rates is not None else None
    if rates is not None and rates.shape != mask.shape:
        rates = None
    chosen = {}
    for index in cells:
        cell_x = (float(x[index])/span + .5)*count
        cell_y = (float(y[index])/span + .5)*count
        tile = (math.floor(cell_x), math.floor(cell_y))
        code = str(codes[index])
        rate = float(rates[index]) if rates is not None else 0.0
        rate = rate if math.isfinite(rate) else 0.0
        rank = (SYMBOL_PRIORITY.get(code, 0), rate,
                -((cell_x-tile[0]-.5)**2 + (cell_y-tile[1]-.5)**2))
        if tile not in chosen or rank > chosen[tile][0]:
            chosen[tile] = (rank, index)
    return [value[1] for value in chosen.values()]


def _ring_distances(radius_km: float) -> list[float]:
    step = next(value for value in (25, 50, 100, 200, 250, 500) if value >= radius_km/5)
    rings = list(np.arange(step, radius_km+.001, step))
    if not rings or not math.isclose(rings[-1], radius_km):
        rings.append(radius_km)
    return rings


def _draw_phenomena_cells(ax, data: dict, *, pixel_size: int, reserved_boxes=()) -> None:
    codes = data.get("phenomenon_code")
    if codes is None:
        return
    x = np.asarray(data["x"])
    y = np.asarray(data["y"])
    mask = np.asarray(data["mask"], dtype=bool)
    code_grid = np.asarray(codes, dtype=object)
    if code_grid.shape != x.shape:
        return
    rate_grid = data.get("precip_rate_mmh")
    if rate_grid is not None:
        rate_grid = np.asarray(rate_grid, dtype=float)
        if rate_grid.shape != x.shape:
            rate_grid = None

    regional = float(data.get("radius_km", 100)) > 100
    font_size = 9.2 if regional else _phenomenon_font_size(x, y, pixel_size)
    for row, col in _phenomenon_indices(data, pixel_size=pixel_size):
        code = str(code_grid[row, col] or "")
        icon = weather_code_icon(code)
        if not icon:
            continue
        rate_text = ""
        if code in PRECIP_PHENOMENA and rate_grid is not None:
            rate_text = _format_rate(float(rate_grid[row, col]))
        text = icon if not rate_text else f"{icon}\n{rate_text}"
        edge = HAZARD_COLORS[HAZARD_CODES[code]-1][:7] if regional and code in HAZARD_CODES else "#90a4ae" if code == "FG" else "#90caf9"
        artist = ax.text(
            float(x[row, col]),
            float(y[row, col]),
            text,
            fontsize=font_size,
            color="#263238",
            ha="center",
            va="center",
            linespacing=0.78,
            bbox={
                "boxstyle": "round,pad=0.12",
                "facecolor": "white",
                "edgecolor": edge,
                "linewidth": 0.5,
                "alpha": 0.80,
            },
            zorder=11,
        )
        if reserved_boxes:
            bounds = artist.get_window_extent(ax.figure.canvas.get_renderer()).expanded(1.12, 1.15)
            if any(bounds.overlaps(box) for box in reserved_boxes):
                artist.remove()


def _draw_city_labels(ax, cities, radius_km):
    """Reserve readable geographic anchors in display coordinates, not grid cells."""
    from matplotlib.transforms import Bbox
    renderer = ax.figure.canvas.get_renderer()
    # A small clear label area around the selected point; all weather fills stay.
    center = ax.transAxes.transform([[.465, .465], [.535, .535]])
    occupied = [Bbox.from_extents(*center.reshape(-1))]
    extent = ax.get_window_extent(renderer)
    for name, cx, cy in cities:
        if abs(cx) > radius_km*1.05 or abs(cy) > radius_km*1.05:
            continue
        ax.scatter([cx], [cy], s=11, color="#37474f", zorder=13)
        artist = ax.annotate(name, (cx, cy), xytext=(5, 3), textcoords="offset points",
            fontsize=7.5, color="#263238", ha="left", va="bottom", zorder=14,
            bbox={"boxstyle": "round,pad=0.08", "facecolor": "white", "edgecolor": "none", "alpha": .88})
        for dx, dy in ((5, 3), (-5, 3), (5, -5), (-5, -5)):
            artist.set_position((dx, dy))
            artist.set_ha("left" if dx > 0 else "right")
            artist.set_va("bottom" if dy > 0 else "top")
            bounds = artist.get_window_extent(renderer).expanded(1.06, 1.2)
            if (bounds.x0 >= extent.x0 and bounds.x1 <= extent.x1
                    and bounds.y0 >= extent.y0 and bounds.y1 <= extent.y1
                    and not any(bounds.overlaps(box) for box in occupied)):
                occupied.append(bounds)
                break
        else:
            artist.remove()
    return occupied


def _draw_visibility_labels(ax, data: dict) -> None:
    visibility = data.get("visibility")
    if visibility is None:
        return
    x = np.asarray(data["x"])
    y = np.asarray(data["y"])
    mask = np.asarray(data["mask"], dtype=bool)
    vis_grid = np.asarray(visibility, dtype=float)
    if vis_grid.shape != x.shape:
        return
    codes = data.get("phenomenon_code")
    code_grid = np.asarray(codes, dtype=object) if codes is not None else None
    rows, cols = x.shape
    step = max(1, int(max(rows, cols) / 8))
    for row in range(0, rows, step):
        for col in range(0, cols, step):
            if not mask[row, col]:
                continue
            vis = float(vis_grid[row, col])
            if not math.isfinite(vis) or vis >= 10.0:
                continue
            # FG is already rendered cell-by-cell as a phenomenon. Keep the numeric
            # visibility label only where it does not collide with another symbol.
            if code_grid is not None and weather_code_icon(str(code_grid[row, col] or "")):
                continue
            text = f"{vis:.1f} км" if vis < 2 else f"{vis:.0f} км"
            ax.text(
                float(x[row, col]),
                float(y[row, col]),
                text,
                fontsize=7.0,
                color="#455a64",
                ha="center",
                va="center",
                bbox={"boxstyle": "round,pad=0.12", "facecolor": "white", "edgecolor": "#cfd8dc", "alpha": 0.78},
                zorder=10.5,
            )


def write_composite_map_png(
    data: dict,
    path: Path | None = None,
    *,
    pixel_size: int = 1280,
    basemap_overlay: dict | None = None,
    progress_callback: ProgressCallback | None = None,
) -> Path:
    _emit(progress_callback, stage="map_plot", message="Строю композитную карту")
    point: GeoPoint = data["point"]
    radius_km = float(data["radius_km"])
    if path is None:
        path = CACHE_DIR / f"map_{data['run'].date}_{data['run'].cycle}_f{data['lead_hour']:03d}_{int(time.time())}.png"
    # Keep a stable point layout across PNG sizes and all frames of a GIF.
    dpi = pixel_size / 8
    # Use almost the full card width for the map; the legend is a separate strip.
    fig, ax = plt.subplots(figsize=(8, 11), dpi=dpi)
    fig.patch.set_facecolor("white")
    ax.set_facecolor("white")
    fig.subplots_adjust(left=.065, right=.985, top=.915, bottom=.245)
    limit = radius_km * 1.08
    ax.set_xlim(-limit, limit)
    ax.set_ylim(-limit, limit)
    ax.set_aspect("equal", adjustable="box")
    ax.apply_aspect()

    basemap = _validate_basemap(str(data.get("basemap", MAP_BASEMAP_DEFAULT)))
    basemap_overlay = (
        basemap_overlay
        if basemap_overlay is not None
        else local_basemap_overlay(point.lat, point.lon, radius_km, basemap)
    )
    water = basemap_overlay.get("water_polygons") or []
    rivers = basemap_overlay.get("river_lines") or []
    roads = basemap_overlay.get("road_lines") or []
    admin_lines = basemap_overlay.get("admin_lines") or []
    coastline_lines = basemap_overlay.get("coastline_lines") or []
    cities = basemap_overlay.get("city_points") or []
    overlay_stats = basemap_overlay.get("stats") or {}
    data["overlay_summary"] = overlay_stats
    data["overlay_footer"] = _basemap_status_text(overlay_stats)
    for pts in water:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        ax.fill(xs, ys, facecolor="#dff3fb", edgecolor="#9cc8d8", linewidth=0.5, alpha=0.9, zorder=1)

    x = np.asarray(data["x"])
    y = np.asarray(data["y"])
    mask = np.asarray(data["mask"], dtype=bool)
    cloud = _masked(data.get("cloud"), mask)
    precip = _masked(data.get("precip"), mask)

    if cloud is not None:
        cloud_cmap = ListedColormap(CLOUD_COLORS)
        cloud_norm = BoundaryNorm(CLOUD_BOUNDS, cloud_cmap.N)
        ax.pcolormesh(x, y, cloud, cmap=cloud_cmap, norm=cloud_norm, shading="auto", zorder=2)
    if precip is not None:
        precip_cmap = ListedColormap(PRECIP_COLORS)
        precip_norm = BoundaryNorm(PRECIP_BOUNDS, precip_cmap.N)
        ax.pcolormesh(
            x,
            y,
            precip,
            cmap=precip_cmap,
            norm=precip_norm,
            shading="auto",
            edgecolors="#ffffff60" if radius_km <= 100 else "none",
            linewidth=0.25 if radius_km <= 100 else 0,
            zorder=3,
        )
    _draw_hazard_zones(ax, data)

    _draw_line_collection(ax, coastline_lines, color="#6b8794", linewidth=0.75, alpha=0.82, zorder=4.1, radius_km=radius_km)
    _draw_line_collection(ax, water, color="#78b8cf", linewidth=0.55, alpha=0.92, zorder=4.2, radius_km=radius_km)
    _draw_line_collection(ax, admin_lines, color="#78909c", linewidth=0.55, alpha=0.55, zorder=4.35, radius_km=radius_km)
    _draw_line_collection(ax, roads, color="#b89f78", linewidth=0.75, alpha=0.72, zorder=4.5, radius_km=radius_km)
    _draw_line_collection(ax, rivers, color="#3f9ec0", linewidth=0.95, alpha=0.94, zorder=5, radius_km=radius_km)

    for ring in _ring_distances(radius_km):
        circle = plt.Circle((0, 0), ring, fill=False, linewidth=0.8, linestyle="--", edgecolor="#90a4ae", alpha=0.8, zorder=8)
        ax.add_patch(circle)
        ax.text(
            ring / math.sqrt(2),
            ring / math.sqrt(2),
            f"{int(ring)} км",
            fontsize=8,
            color="#607d8b",
            ha="center",
            va="center",
            bbox={"boxstyle": "round,pad=0.12", "facecolor": "white", "edgecolor": "none", "alpha": 0.78},
            zorder=9,
        )

    if data.get("u500") is not None and data.get("v500") is not None:
        step = max(1, int(max(x.shape) / 9))
        uu = np.ma.masked_where(~mask, data["u500"])
        vv = np.ma.masked_where(~mask, data["v500"])
        ax.quiver(
            x[::step, ::step],
            y[::step, ::step],
            uu[::step, ::step],
            vv[::step, ::step],
            color="#263238",
            alpha=0.72,
            scale=360,
            width=0.0032,
            headwidth=3.2,
            zorder=6,
        )

    # Regional maps preserve every hazardous native cell in the coloured layer,
    # then label representative original cells without crowding the overview.
    reserved_boxes = _draw_city_labels(ax, cities, radius_km)
    _draw_phenomena_cells(ax, data, pixel_size=pixel_size, reserved_boxes=reserved_boxes)
    _draw_visibility_labels(ax, data)

    from matplotlib import patheffects
    selected_point = ax.scatter([0], [0], marker="+", s=170, color=POINT_COLOR, linewidths=2.4, zorder=15)
    selected_point.set_path_effects([patheffects.withStroke(linewidth=5.2, foreground="white")])

    limit = radius_km * 1.08
    ax.set_xlim(-limit, limit)
    ax.set_ylim(-limit, limit)
    ax.set_aspect("equal", adjustable="box")
    tick_step = next(value for value in (25, 50, 100, 200, 250, 500) if value >= radius_km/2)
    ticks = np.arange(-math.floor(radius_km / tick_step) * tick_step, radius_km + 0.1, tick_step)
    ax.set_xticks(ticks)
    ax.set_yticks(ticks)
    ax.grid(True, color="#eceff1", linewidth=0.7, zorder=0)
    ax.tick_params(labelsize=8, colors="#607d8b")
    ax.text(.015, .015, "км от точки", transform=ax.transAxes, fontsize=8,
            color="#526779", bbox=dict(fc="white", ec="none", alpha=.8, pad=2), zorder=12)
    ax.annotate("Север", xy=(.95, .97), xytext=(.95, .91), xycoords="axes fraction",
                ha="center", va="center", fontsize=8, color="#263238",
                arrowprops=dict(arrowstyle="-|>", color="#263238"), zorder=12)
    from forecast_presentation import forecast_run_label
    title = f"{point.label} · прогноз на {data['valid_time']:%d.%m.%Y %H:%M} UTC"
    subtitle = f"{forecast_run_label(data['run'])} · +{data['lead_hour']} ч · радиус {int(radius_km)} км"
    ax.set_title(title + "\n" + subtitle, fontsize=12, color="#263238", pad=12)
    _draw_legend(fig, data)
    footer = "Модель GFS · 0.25°"
    overlay_footer = data.get("overlay_footer")
    if overlay_footer:
        footer += " · " + str(overlay_footer)
    if data.get("precip_source") == "PRATE integrated":
        footer += " · Оценка осадков по интенсивности"
    fig.text(.045, .028, footer, fontsize=9.3, color="#526779")
    if data.get("missing"):
        import textwrap
        names = {"ветер_500": "ветер на 500 гПа", "CAPE/CIN 180–0 hPa": "параметры конвекции"}
        missing = ", ".join(names.get(k, k) for k in sorted(data["missing"]))
        fig.text(.045, .017, textwrap.fill("Нет данных — " + missing, 101),
                 va="top", fontsize=8.6, color="#526779")
    fig.subplots_adjust(left=.065, right=.985, top=.915, bottom=.245)
    fig.savefig(path, dpi=dpi, facecolor="white")
    plt.close(fig)
    try:
        image = Image.open(path).convert("RGB")
        image.save(path, optimize=True)
    except Exception:
        pass
    _emit(progress_callback, stage="map_plot_done", message="Карта готова")
    return path


def write_composite_map_gif(
    frames: list[dict],
    path: Path | None = None,
    progress_callback: ProgressCallback | None = None,
) -> Path:
    validate_composite_map_frames(frames)
    if path is None:
        first = frames[0]
        path = CACHE_DIR / f"map_{first['run'].date}_{first['run'].cycle}_anim_{int(time.time())}.gif"
    basemap = _validate_basemap(str(frames[0].get("basemap", MAP_BASEMAP_DEFAULT)))
    point: GeoPoint = frames[0]["point"]
    basemap_overlay = local_basemap_overlay(point.lat, point.lon, float(frames[0]["radius_km"]), basemap)
    images: list[Image.Image] = []
    with tempfile.TemporaryDirectory() as tmp:
        for index, frame in enumerate(frames, start=1):
            _emit(
                progress_callback,
                stage="map_animation_frame",
                message=f"Строю кадр {index}/{len(frames)}",
                index=index,
                total=len(frames),
                lead_hour=frame["lead_hour"],
            )
            png_path = Path(tmp) / f"frame_{index:03d}.png"
            write_composite_map_png(frame, png_path, pixel_size=960, basemap_overlay=basemap_overlay)
            images.append(Image.open(png_path).convert("P", palette=Image.ADAPTIVE, colors=96))
        images[0].save(path, save_all=True, append_images=images[1:], duration=650, loop=0, optimize=True)
    _emit(progress_callback, stage="map_animation_done", message="Анимация готова")
    return path
