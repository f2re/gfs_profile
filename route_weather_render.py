"""Fixed-scale route maps with local explanations, shared by every messenger.

The renderer preserves native cells and forecast times. It never transports a
weather zone with wind vectors or interpolates a missing forecast frame.
"""
from __future__ import annotations

import math
import textwrap
from datetime import timedelta
from pathlib import Path
from threading import RLock

import numpy as np

from gfs_core import GfsProfileError
from icing_geography import draw_basemap, draw_cities
from icing_render import _axis_edges, _boundary, _projector

LAYERS = ("clouds", "precip", "icing", "thunder", "wind")
LAYER_NAMES = {
    "clouds": "Облачность", "precip": "Осадки", "icing": "Обледенение",
    "thunder": "Условия грозы", "wind": "Сильный ветер", "hazards": "Осадки и АЯ",
}
HAZARD_STYLES = {"icing": ("#1675B5", "..."), "thunder": ("#8A3896", "xx"), "wind": ("#D45C25", "///")}
INK, MUTED, PAPER = "#19384C", "#526C7D", "#F7FAFC"
ROUTE, PREVIOUS = "#153E57", "#7D3980"
UNKNOWN, GROUND, CONFLICT = "#D9E0E5", "#EAD9BD", "#F6D8AF"
_RENDER_LOCK = RLock()


def _get(obj, key, default=None):
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


def _field(frame, name, default=None):
    return _get(frame, "fields", {}).get(name, _get(frame, name, default))


def layer_spec(request, layer):
    """Exact scales and human-readable units for the values supplied by the core."""
    if layer == "hazards":
        return {**layer_spec(request, "precip"), "context": "Осадки, мм/ч · вместе с зонами АЯ",
                "note": "Зелёный — осадки; серый фон — облачность. Цветная штриховка — опасные явления."}
    if layer == "clouds":
        return dict(field="cloud_pct", bounds=[0, 20, 40, 60, 80, 101],
                    colors=["#F4F7F9", "#DCE6EB", "#BCCDD7", "#829DAC", "#496B80"],
                    labels=["0", "20", "40", "60", "80", "100"],
                    context="Общая облачность · весь столб атмосферы · %",
                    note="Темнее — большая доля неба в облаках.")
    if layer == "precip":
        return dict(field="precip_rate_mmh", bounds=[0, .1, .5, 1, 3, 5, 10, 1000],
                    colors=["#F4F7F9", "#D7EEE6", "#AADAC5", "#7AC3A5", "#43A77E", "#16835C", "#07583E"],
                    labels=["0", "0,1", "0,5", "1", "3", "5", "10+"],
                    context="Интенсивность осадков на срок · мм/ч",
                    note="Зелёный — осадки. Шкала показывает интенсивность.")
    if layer == "icing":
        return dict(field="icing_index", bounds=[0, float(np.nextafter(0., 1.)), 20, 40, 60, 80, 101],
                    colors=["#F4F7F9", "#DAEAF4", "#ADD5EA", "#70AED0", "#337FAA", "#135275"],
                    labels=["0", ">0", "20", "40", "60", "80", "100"],
                    context=f"Уровень {request['level']:g} гПа · индекс обледенения 0–100",
                    note="Синий — индекс в облаке с переохлаждённой водой.")
    if layer == "thunder":
        return dict(field="thunder_signal", bounds=[-.5, .5, 1.5],
                    colors=["#F4F7F9", "#8B5AA3"], labels=["нет сигнала", "сигнал модели"],
                    context="Грозовой сигнал · диагностика конвекции и осадков",
                    note="Фиолетовый — условия модельной грозовой диагностики.")
    if layer == "wind":
        threshold = float(request["wind"])
        gust = request.get("wind_field") == "gust"
        return dict(field="gust_ms" if gust else "wind_speed_ms",
                    bounds=[0, threshold*.5, threshold, threshold*1.25, threshold*1.6, 1000],
                    colors=["#ECF3F7", "#C6DCE8", "#F7D4A1", "#EB9C66", "#B8493E"],
                    labels=["0", f"{threshold*.5:g}".replace(".", ","), f"{threshold:g}".replace(".", ","),
                            f"{threshold*1.25:g}".replace(".", ","), f"{threshold*1.6:g}+".replace(".", ",")],
                    context=(f"Порывы у поверхности · порог {threshold:g} м/с" if gust else
                             f"Ветер на 10 м над землёй · порог {threshold:g} м/с"),
                    note=f"Тёплая заливка — выбранный порог от {threshold:g} м/с.")
    raise GfsProfileError("Неизвестный слой карты маршрута")


def layer_description(request, layer):
    spec = layer_spec(request, layer)
    extras = {
        "clouds": "Процент относится к общей облачности. Основание и вершина облаков в этом слое не показаны.",
        "precip": "Каждый кадр показывает мгновенную интенсивность. Цвет не обозначает фазу осадков. Суммы за разные интервалы здесь не анимируются.",
        "icing": "Давление выбранного уровня постоянно. Его высота над землёй меняется по району и времени. Индекс диагностический, его шкала не выражает вероятность в процентах.",
        "thunder": "Сигнал вычислен из параметров конвекции и интенсивности осадков. Штриховка отмечает недостающие данные или неполную оценку.",
        "wind": "Пунктирный фиолетовый контур показывает зону превышения в предыдущий срок. Он позволяет сравнить положение и размер зон. Стрелки скорости перемещения не рассчитываются.",
        "hazards": f"Синие точки — обледенение на {request['level']:g} гПа, фиолетовые кресты — условия грозы, оранжевые штрихи — {'порывы' if request.get('wind_field') == 'gust' else 'ветер на 10 м'} от {request['wind']:g} м/с. Штриховки могут перекрываться. Серая штриховка — неполные данные; подробная оценка доступна в отдельных слоях.",
    }
    extra = extras[layer]
    if layer == "hazards":
        extra += " Коричневые штрихи — выбранный уровень под землёй; обледенение на нём здесь не оценивается."
    return spec["context"] + ". " + spec["note"] + " " + extra


def _validate(data):
    frames = list(data.frames)
    if not frames:
        raise GfsProfileError("Нет кадров карты маршрута")
    if len(frames) > 18:
        raise GfsProfileError("Карта маршрута ограничена 18 кадрами")
    old_time = None
    reference = None
    run_time = data.run.run_datetime_utc
    for frame in frames:
        lat, lon = np.asarray(frame.lat), np.asarray(frame.lon)
        if lat.shape != lon.shape or lat.ndim != 2 or min(lat.shape) < 2:
            raise GfsProfileError("Координаты кадра не соответствуют регулярной карте")
        if not np.isfinite(lat).all() or not np.isfinite(lon).all():
            raise GfsProfileError("В координатах карты есть пропуски")
        if (not np.allclose(lat, lat[:, :1], rtol=0, atol=1e-9) or
                not np.allclose(lon, lon[:1], rtol=0, atol=1e-9)):
            raise GfsProfileError("Карта требует регулярную географическую сетку")
        for axis in (lat[:, 0], lon[0]):
            if not (np.all(np.diff(axis) > 0) or np.all(np.diff(axis) < 0)):
                raise GfsProfileError("Координаты карты должны быть упорядочены")
        if reference is not None and (not np.array_equal(lat, reference[0]) or not np.array_equal(lon, reference[1])):
            raise GfsProfileError("Кадры карты имеют разные сетки")
        reference = lat, lon
        if frame.run != data.run or frame.valid_time_utc != run_time + timedelta(hours=frame.lead_hour):
            raise GfsProfileError("Срок кадра не соответствует выбранному расчёту GFS")
        if old_time is not None and frame.valid_time_utc <= old_time:
            raise GfsProfileError("Сроки карты должны возрастать")
        old_time = frame.valid_time_utc
    return frames


def layer_arrays(frame, request, layer):
    """Show the regional field; return the assessment corridor separately.

    A corridor defines summary statistics, never the visible weather domain.
    Unknown data and pressure levels below terrain retain their meaning on both
    sides of its outline.
    """
    shape = np.asarray(frame.lat).shape
    raw = _field(frame, layer_spec(request, layer)["field"])
    values = np.full(shape, np.nan) if raw is None else np.asarray(raw, dtype=float)
    if values.shape != shape:
        raise GfsProfileError("Поле и координаты карты имеют разные размеры")
    valid = np.isfinite(values) & (values >= 0)
    if layer in {"clouds", "icing"}:
        valid &= values <= 100
    if layer == "thunder":
        valid &= np.isin(values, [0, 1])
    values = np.where(valid, values, np.nan)
    raw_corridor = _field(frame, "corridor_mask")
    corridor = np.ones(shape, dtype=bool) if raw_corridor is None else np.asarray(raw_corridor, dtype=bool)
    if corridor.shape != shape:
        raise GfsProfileError("Коридор и координаты карты имеют разные размеры")
    ground = _mask(frame, "ground_mask", shape) if layer == "icing" else np.zeros(shape, bool)
    conflict = _mask(frame, "icing_conflict", shape) & ~ground if layer == "icing" else np.zeros(shape, bool)
    partial = _mask(frame, "thunder_partial" if layer == "thunder" else "icing_partial", shape) if layer in {"thunder", "icing"} else np.zeros(shape, bool)
    partial &= valid & ~ground & ~conflict
    unknown = ~valid & ~ground & ~conflict
    visible = np.ma.masked_where(ground | conflict | ~valid, values)
    return values, visible, corridor, ground, unknown, partial, conflict


def _mask(frame, name, shape):
    value = _field(frame, name)
    if value is None:
        value = _get(frame, "metadata", {}).get(name)
    if value is None:
        return np.zeros(shape, dtype=bool)
    result = np.asarray(value, dtype=bool)
    if result.shape != shape:
        raise GfsProfileError("Маска карты имеет другой размер")
    return result


def composite_quality(frame, request):
    """Preserve missing/partial coverage separately from the positive overlays."""
    missing = np.zeros_like(frame.lat, dtype=bool)
    labels = []
    for layer in LAYERS:
        _, _, _, _, unknown, partial, conflict = layer_arrays(frame, request, layer)
        # A bounded diagnostic can prove a signal/absence with incomplete
        # predictors. Report that provenance without hatching the entire
        # regional map as unknown. Unresolved cells retain spatial hatching.
        missing |= unknown | conflict
        if np.any(unknown | partial | conflict):
            labels.append(LAYER_NAMES[layer].lower())
    return missing, labels


def _draw_composite_fields(ax, frame, request, xx, yy, clip):
    """Keep every native positive cell, including overlapping and off-route zones."""
    from matplotlib.colors import BoundaryNorm, ListedColormap

    for layer in ("clouds", "precip"):
        _, values, *_ = layer_arrays(frame, request, layer)
        minimum = 20 if layer == "clouds" else .1
        values = np.ma.masked_where(values < minimum, values)
        spec = layer_spec(request, layer)
        colors = (["#FFFFFF", "#E8ECEF", "#DAE0E4", "#CBD3D9", "#B9C4CD"]
                  if layer == "clouds" else spec["colors"])
        cmap = ListedColormap(colors)
        mesh = ax.pcolormesh(xx, yy, values, cmap=cmap, norm=BoundaryNorm(spec["bounds"], cmap.N),
                            shading="flat", zorder=2 if layer == "clouds" else 2.3)
        mesh.set_gid("route_weather_composite_"+layer)
        mesh.set_clip_path(clip)
    ground = _mask(frame, "ground_mask", np.asarray(frame.lat).shape)
    if ground.any():
        overlay = ax.pcolor(xx, yy, np.ma.masked_where(~ground, np.ones_like(ground, dtype=float)),
                            cmap=ListedColormap(["#FFFFFF00"]), edgecolors="#9F7449", linewidth=0,
                            hatch="\\\\", shading="flat", zorder=3.8)
        overlay.set_gid("route_weather_composite_ground")
        overlay.set_clip_path(clip)
    for layer, (color, hatch) in HAZARD_STYLES.items():
        values, visible, *_ = layer_arrays(frame, request, layer)
        positive = values >= request["wind"] if layer == "wind" else values > 0
        shown = np.ma.masked_where(np.ma.getmaskarray(visible) | ~positive, np.ones_like(values))
        overlay = ax.pcolor(xx, yy, shown, cmap=ListedColormap(["#FFFFFF00"]),
                            edgecolors=color, linewidth=0, hatch=hatch, shading="flat", zorder=4)
        overlay.set_gid("route_weather_composite_"+layer)
        overlay.set_clip_path(clip)
    missing, _ = composite_quality(frame, request)
    if missing.any():
        overlay = ax.pcolor(xx, yy, np.ma.masked_where(~missing, np.ones_like(missing, dtype=float)),
                            cmap=ListedColormap(["#FFFFFF00"]), edgecolors="#8F9BA5", linewidth=0,
                            hatch="--", shading="flat", zorder=4.2)
        overlay.set_gid("route_weather_composite_missing")
        overlay.set_clip_path(clip)


def _grid(ax, bbox, project, clip=None):
    west, east, south, north = bbox
    for coordinate, low, high in (("lon", west, east), ("lat", south, north)):
        step = max(.25, 10 ** math.floor(math.log10(max(high-low, .01))) / 2)
        while (high-low)/step > 5:
            step *= 2
        for value in np.arange(math.ceil(low/step)*step, high+.001, step):
            lons = np.full(80, value) if coordinate == "lon" else np.linspace(west, east, 80)
            lats = np.linspace(south, north, 80) if coordinate == "lon" else np.full(80, value)
            xx, yy = project(lons, lats)
            line, = ax.plot(xx, yy, color="#BAC9D2", lw=.5, ls=":", zorder=7)
            if clip is not None:
                line.set_clip_path(clip)
            if low+.05*(high-low) < value < high-.05*(high-low):
                if coordinate == "lon":
                    x, y = project(value, south+.018*(north-south))
                    ax.text(x, y, f"{value:g}°", ha="center", va="bottom", fontsize=9.2,
                            color=MUTED, zorder=11, bbox=dict(fc="white", ec="none", alpha=.8, pad=1))
                else:
                    x, y = project(west+.018*(east-west), value)
                    ax.text(x, y, f"{value:g}°", ha="left", va="center", fontsize=9.2,
                            color=MUTED, zorder=11, bbox=dict(fc="white", ec="none", alpha=.8, pad=1))


def _contour_mask(ax, x, y, mask, *, color, style, width=1.25):
    values = np.ma.asarray(mask, dtype=float)
    known = values.compressed()
    if known.size and np.any(known >= .5) and np.any(known < .5):
        contour = ax.contour(x, y, values, levels=[.5], colors=[color],
                             linewidths=width, linestyles=style, corner_mask=False, zorder=9)
        return any(len(segment) > 1 for level in contour.allsegs for segment in level)
    return False


def _fit_text(fig, artist, width=.91, minimum=9.5):
    """Fit headers and explanations to the card without truncating their units."""
    renderer = fig.canvas.get_renderer()
    measured = artist.get_window_extent(renderer).width
    allowed = fig.bbox.width * width
    if measured > allowed:
        artist.set_fontsize(max(minimum, artist.get_fontsize() * allowed / measured))


def _route_title(data):
    names = [textwrap.shorten(str(p.label), 28, placeholder="…") for p in (data.origin, data.destination)]
    return " → ".join(names)


def is_synthetic(data):
    return any(bool(_get(frame, "metadata", {}).get("synthetic", False)) for frame in data.frames)


def _previous_wind(frame, previous, spec, threshold, corridor):
    if previous is None:
        return None
    before = _field(previous, spec["field"])
    if (before is None or previous.run != frame.run or previous.valid_time_utc >= frame.valid_time_utc or
            not np.array_equal(previous.lat, frame.lat) or not np.array_equal(previous.lon, frame.lon)):
        return None
    before = np.asarray(before, dtype=float)
    if before.shape != corridor.shape:
        return None
    valid = np.isfinite(before) & (before >= 0)
    if not np.any(valid):
        return None
    # Unknown nodes must never form a zero-valued zone. The previous field is
    # visible across the same regional extent as the current field.
    return np.ma.masked_where(~valid, (before >= threshold).astype(float))


def _map_layout(bbox, project, *, header=1.02, footer=1.42):
    """Allocate the map from its projected proportions, rather than a small slot."""
    outline = _boundary(bbox, project)
    width = 5.64
    ratio = float(np.ptp(outline[:, 1]) / np.ptp(outline[:, 0]))
    map_height = float(np.clip(width * ratio, 2.2, 9.5))
    height = header + map_height + footer
    return outline, height, [.03, footer/height, .94, map_height/height]


def _draw_route(ax, data, project):
    from matplotlib import patheffects
    rx, ry = project(np.asarray(data.route_lon), np.asarray(data.route_lat))
    line, = ax.plot(rx, ry, color=ROUTE, lw=2.1, zorder=12,
                   path_effects=[patheffects.Stroke(linewidth=4.8, foreground="white"), patheffects.Normal()])
    line.set_gid("route_weather_route")
    for ex, ey, name in ((rx[0], ry[0], "А"), (rx[-1], ry[-1], "Б")):
        marker, = ax.plot(ex, ey, "o", ms=16.5, color=ROUTE, markeredgecolor="white", markeredgewidth=1.3, zorder=15)
        marker.set_gid("icing_selected_point_marker")
        ax.text(ex, ey, name, ha="center", va="center", weight="bold", fontsize=11, color="white", zorder=16)


def _geographic_reference(ax, bbox, project):
    """Local geographic north and a spherical distance scale, not motion vectors."""
    from matplotlib import patheffects
    west, east, south, north = bbox
    lat = south + .09*(north-south)
    lon = west + .08*(east-west)
    phi = np.deg2rad(lat)
    max_delta = np.deg2rad(.22*(east-west))
    available = 6371 * np.arccos(np.clip(np.sin(phi)**2 + np.cos(phi)**2*np.cos(max_delta), -1, 1))
    power = 10**math.floor(math.log10(max(available, .001)))
    distance = max(value for value in (power/2, power, 2*power, 5*power) if value <= available)
    delta = np.rad2deg(np.arccos(np.clip((np.cos(distance/6371)-np.sin(phi)**2)/np.cos(phi)**2, -1, 1)))
    xx, yy = project(np.array([lon, lon+delta]), np.array([lat, lat]))
    line, = ax.plot(xx, yy, color=INK, lw=1.8, zorder=14,
                   path_effects=[patheffects.Stroke(linewidth=4.8, foreground="white"), patheffects.Normal()])
    line.set_gid("route_weather_distance_scale")
    ax.annotate(f"{distance:g} км", (float(np.mean(xx)), float(np.mean(yy))), xytext=(0, 5),
                textcoords="offset points", ha="center", fontsize=9, color=INK, zorder=14,
                bbox=dict(fc="white", ec="none", alpha=.9, pad=1.5))
    lon_n, lat_n = east-.09*(east-west), north-.13*(north-south)
    nx, ny = project(lon_n, lat_n)
    tx, ty = project(lon_n, lat_n+.055*(north-south))
    ax.annotate("", (tx, ty), xytext=(nx, ny), arrowprops=dict(arrowstyle="-|>", color=INK, lw=1.2), zorder=14)
    ax.annotate("Север", (nx, ny), xytext=(0, -7), textcoords="offset points", ha="center", va="top",
                fontsize=9, color=INK, zorder=14, bbox=dict(fc="white", ec="none", alpha=.9, pad=1.5))


def render_route_weather_frame(data, frame, layer, path, *, previous=None, index=0, pixel_size=1120, map_path=None):
    """Render all loaded weather cells; reserve the corridor for route assessment."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.colors import BoundaryNorm, ListedColormap
    from matplotlib.figure import Figure
    from matplotlib.lines import Line2D
    from matplotlib.path import Path as MplPath
    from matplotlib.patches import PathPatch, Rectangle

    spec = layer_spec(data.request, layer)
    shape = np.asarray(frame.lat).shape
    values, visible, corridor, ground, unknown, partial, conflict = layer_arrays(frame, data.request, layer)
    previous_zone = _previous_wind(frame, previous, spec, data.request["wind"], corridor) if layer == "wind" else None
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    project = _projector(data.bbox)
    ground_key = layer == "hazards" and any(_mask(f, "ground_mask", np.asarray(f.lat).shape).any() for f in data.frames)
    outline, height, rect = _map_layout(data.bbox, project, footer=1.65 if ground_key else 1.42)
    x, y = project(np.asarray(frame.lon), np.asarray(frame.lat))
    xx, yy = project(*np.meshgrid(_axis_edges(np.asarray(frame.lon)[0]), _axis_edges(np.asarray(frame.lat)[:, 0])))
    with _RENDER_LOCK:
        fig = Figure(figsize=(6, height), dpi=pixel_size/6, facecolor=PAPER)
        FigureCanvasAgg(fig)
        try:
            # Positions are physical inches, so a larger map does not inflate
            # the header, key, or typography.
            def label(inches, text, size=10.4, *, color=INK, weight="normal", x=.03, align="left"):
                artist = fig.text(x, inches/height, text, ha=align, va="center", fontsize=size,
                                  color=color, weight=weight, fontfamily="DejaVu Sans")
                if align == "left":
                    _fit_text(fig, artist, width=.97-x)
                return artist
            def key(xpos, ypos, color, text, hatch=None, edge=MUTED):
                fig.add_artist(Rectangle((xpos, (ypos-.045)/height), .024, .09/height,
                                         transform=fig.transFigure, facecolor=color, hatch=hatch,
                                         edgecolor=edge, lw=.35))
                label(ypos, text, 9.8, x=xpos+.033)
            kicker = ("ТЕСТОВЫЕ ДАННЫЕ · " if is_synthetic(data) else "ОБЗОР РАЙОНА · ") + LAYER_NAMES[layer].upper()
            label(height-.13, kicker, 10.3, color=MUTED, weight="bold")
            title = _route_title(data)
            label(height-.38, title, 18.8, weight="bold")
            label(height-.66, f"{frame.valid_time_utc:%d.%m.%Y %H:%M} UTC · +{frame.lead_hour} ч · кадр {index+1}/{len(data.frames)}", 12.3, weight="bold")
            label(height-.88, f"GFS 0,25° · модель · расчёт {data.run.run_datetime_utc:%d.%m %H:%M} UTC · NOMADS", 9.8, color=MUTED)
            ax = fig.add_axes(rect, gid="route_weather_map")
            clip = PathPatch(MplPath(outline), fc="#FFFFFF", ec="#B9C9D3", lw=.8)
            ax.add_patch(clip)
            draw_basemap(ax, data.bbox, project, clip)
            if layer == "hazards":
                _draw_composite_fields(ax, frame, data.request, xx, yy, clip)
            else:
                cmap = ListedColormap(spec["colors"])
                mesh = ax.pcolormesh(xx, yy, visible, cmap=cmap, norm=BoundaryNorm(spec["bounds"], cmap.N), shading="flat", zorder=2)
                mesh.set_gid("route_weather_field")
                mesh.set_clip_path(clip)
            quality_masks = () if layer == "hazards" else ((ground, GROUND, "ground"), (unknown, UNKNOWN, "unknown"), (conflict, CONFLICT, "conflict"))
            for mask, color, name in quality_masks:
                if np.any(mask):
                    overlay = ax.pcolormesh(xx, yy, np.ma.masked_where(~mask, np.ones(shape)),
                                           cmap=ListedColormap([color]), shading="flat", zorder=3.2)
                    overlay.set_gid("route_weather_"+name)
                    overlay.set_clip_path(clip)
            hatches = () if layer == "hazards" else ((unknown, "///", "#8196A4"), (partial, ".", "#8DA0AC"), (conflict, "xx", "#9B7449"))
            for mask, hatching, color in hatches:
                if np.any(mask):
                    hatch = ax.contourf(x, y, mask.astype(float), levels=[.5, 1.5], colors="none", hatches=[hatching], zorder=3.5)
                    hatch.set_edgecolor(color)
                    hatch.set_linewidth(0)
                    hatch.set_clip_path(clip)
            _grid(ax, data.bbox, project, clip)
            _contour_mask(ax, x, y, corridor, color="#718796", style="--", width=.9)
            previous_contour = False
            if previous_zone is not None:
                previous_contour = _contour_mask(ax, x, y, previous_zone, color=PREVIOUS, style="--", width=1.5)
            _draw_route(ax, data, project)
            ax.set_xlim(outline[:, 0].min(), outline[:, 0].max())
            ax.set_ylim(outline[:, 1].min(), outline[:, 1].max())
            ax.set_aspect("equal", adjustable="box")
            ax.set_axis_off()
            _geographic_reference(ax, data.bbox, project)
            draw_cities(ax, data.bbox, project, clip)
            label(1.29, spec["context"], 10.3, weight="bold")
            width = .94 / len(spec["colors"])
            for j, color in enumerate(spec["colors"]):
                fig.add_artist(Rectangle((.03+j*width, 1.10/height), width, .09/height,
                                         transform=fig.transFigure, facecolor=color, edgecolor="white", lw=.5))
            if layer == "thunder":
                for j, text in enumerate(spec["labels"]):
                    label(.99, text, 10.1, x=.03+(j+.5)*width, align="center")
            else:
                for j, text in enumerate(spec["labels"]):
                    label(.99, text, 10.1, x=.03+j*width,
                          align="left" if j == 0 else "right" if j == len(spec["colors"]) else "center")
            context = data.request.get("context", 500)
            label(.78, f"Обзор {context:g} км · серый пунктир — коридор ±{data.request['corridor']:g} км", 9.8, weight="bold")
            if layer == "hazards":
                if ground_key:
                    key(.03, 1.52, "white", f"Коричневые штрихи — {data.request['level']} гПа под землёй", "\\\\", edge="#9F7449")
                key(.03, .57, "white", f"Обледенение · {data.request['level']} гПа", "...", edge=HAZARD_STYLES["icing"][0])
                key(.51, .57, "white", "Условия грозы", "xx", edge=HAZARD_STYLES["thunder"][0])
                key(.03, .37, "white", f"{'Порывы' if data.request.get('wind_field') == 'gust' else 'Ветер 10 м'} ≥{data.request['wind']:g} м/с", "///", edge=HAZARD_STYLES["wind"][0])
                key(.51, .37, "#CBD3D9", "Облачность")
                missing, incomplete = composite_quality(frame, data.request)
                label(.17, "Серая штриховка — неполные данные; подробности в отдельных слоях" if missing.any()
                      else "Неполные входы: " + ", ".join(incomplete) + "; доступные сигналы показаны" if incomplete
                      else "Зоны могут перекрываться. Время кадра относится ко всей карте", 9.7, color=MUTED)
            else:
                key(.03, .57, UNKNOWN, "нет данных", "///")
            if layer == "icing":
                key(.35, .57, GROUND, "уровень под землёй")
            elif layer == "hazards":
                pass
            elif layer == "wind" and previous_contour:
                fig.add_artist(Line2D([.35, .41], [.57/height, .57/height], transform=fig.transFigure, color=PREVIOUS, lw=1.5, ls="--"))
                label(.57, f"зона на {previous.valid_time_utc:%d.%m %H:%M} UTC", 9.8, x=.43)
            elif np.any(partial):
                label(.57, "точки — неполная оценка", 9.8, x=.35)
            else:
                label(.57, "Погода видна по всей карте", 9.8, x=.35)
            if layer == "hazards":
                pass
            elif layer == "icing":
                if np.any(conflict):
                    key(.03, .37, CONFLICT, "Кресты — холодная вода при 0% облачности", "xx")
                elif np.any(partial):
                    label(.37, "Точечная штриховка — неполная оценка", 9.8)
                else:
                    label(.37, spec["note"], 9.8)
                agl = _field(frame, "icing_agl_m")
                finite = np.array([]) if agl is None else np.asarray(agl)[corridor & ~ground & np.isfinite(agl)]
                text = f"В коридоре: высота уровня ≈ {finite.min():.0f}–{finite.max():.0f} м над землёй" if finite.size else "В коридоре: высота уровня над землёй недоступна"
                label(.17, text, 9.7, color=MUTED)
            elif layer == "wind" and previous_zone is not None and not previous_contour:
                if np.all(previous_zone.compressed() >= .5):
                    status = f"все доступные узлы ≥{data.request['wind']:g} м/с"
                elif np.any(previous_zone.compressed() >= .5):
                    status = "превышения есть, граница не определена"
                else:
                    status = "без превышения в доступных данных"
                label(.37, f"На {previous.valid_time_utc:%d.%m %H:%M} UTC — {status}", 9.8)
                label(.17, spec["note"], 9.8, color=MUTED)
            else:
                label(.37, spec["note"], 10.1, weight="bold")
                label(.17, "Предыдущий срок недоступен для сравнения" if layer == "wind" and previous is not None and previous_zone is None else "Последовательность сроков показывает изменение погодных зон", 9.7, color=MUTED)
            for j in range(len(data.frames)):
                fig.add_artist(Rectangle((.03+j*.94/len(data.frames), .035/height), .94/len(data.frames)-.002, .025/height,
                                         transform=fig.transFigure, facecolor=ROUTE if j == index else "#D6E0E7", edgecolor="none"))
            fig.savefig(out, format="png", dpi=pixel_size/6, facecolor=PAPER,
                        metadata={"Title": title, "Description": layer_description(data.request, layer)})
            if map_path is not None:
                # Export the already drawn geographic axes for the HTML player.
                # The same projected cells, overlays, route and labels are used
                # in both views; the print card remains the PNG/video source.
                map_target = Path(map_path)
                map_target.parent.mkdir(parents=True, exist_ok=True)
                fig.canvas.draw()
                map_box = ax.get_window_extent().transformed(fig.dpi_scale_trans.inverted())
                fig.savefig(map_target, format="png", dpi=pixel_size/6, facecolor=PAPER,
                            bbox_inches=map_box, pad_inches=.01,
                            metadata={"Title": title, "Description": layer_description(data.request, layer),
                                      "View": "geographic_axes"})
            return out
        finally:
            fig.clear()

def write_route_weather_outputs(data, output_dir=None, progress_callback=None, cancel_event=None):
    from route_weather_animation import write_route_weather_outputs as write_outputs
    return write_outputs(data, output_dir, progress_callback, cancel_event)


def render_route_weather_overview(data, path, *, pixel_size=1120):
    """Regional cloud context with five first-frame summaries inside the corridor."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.colors import BoundaryNorm, ListedColormap
    from matplotlib.figure import Figure
    from matplotlib.path import Path as MplPath
    from matplotlib.patches import PathPatch, Rectangle

    frame = data.frames[0]
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    project = _projector(data.bbox)
    rows = []
    for layer in LAYERS:
        values, visible, corridor, ground, unknown, partial, conflict = layer_arrays(frame, data.request, layer)
        available = visible[corridor].compressed()
        maximum = float(available.max()) if available.size else None
        if maximum is None:
            value = "нет оценки"
        elif layer == "thunder":
            value = "есть сигнал" if maximum >= 1 else "нет сигнала"
        elif layer == "icing":
            value = "индекс <0,1" if 0 < maximum < .1 else f"индекс до {maximum:.1f}".replace(".0", "").replace(".", ",")
        else:
            unit = {"clouds": "%", "precip": "мм/ч", "wind": "м/с"}[layer]
            value = f"<0,1 {unit}" if 0 < maximum < .1 else f"до {maximum:.1f} {unit}".replace(".0 ", " ").replace(".", ",")
        title = LAYER_NAMES[layer]
        if layer == "icing":
            title += f" · {data.request['level']:g} гПа"
        elif layer == "wind":
            title = ("Порывы" if data.request.get("wind_field") == "gust" else "Ветер на 10 м") + f" · порог {data.request['wind']:g} м/с"
        quality = ""
        if np.any(conflict & corridor):
            quality = "Есть конфликт облачности и жидкой воды"
        elif np.any(unknown & corridor):
            quality = "Есть пропуски данных"
        elif np.any(partial & corridor):
            quality = "Неполные данные для диагностики"
        elif np.any(ground & corridor):
            quality = "Уровень местами ниже поверхности земли"
        rows.append((title, value, quality, .44 if quality else .28))
    footer = 1.0 + sum(row[3] for row in rows)
    outline, height, rect = _map_layout(data.bbox, project, footer=footer)
    with _RENDER_LOCK:
        fig = Figure(figsize=(6, height), dpi=pixel_size/6, facecolor=PAPER)
        FigureCanvasAgg(fig)
        try:
            def label(y, value, size=10.5, *, x=.03, weight="normal", color=INK, align="left", width=.94):
                artist = fig.text(x, y/height, value, va="center", ha=align, fontsize=size,
                                  weight=weight, color=color, fontfamily="DejaVu Sans")
                _fit_text(fig, artist, width=width)
                return artist
            label(height-.13, ("ТЕСТОВЫЕ ДАННЫЕ · " if is_synthetic(data) else "ОБЗОР РАЙОНА · ")+"ОБЛАЧНОСТЬ", 10.3, weight="bold", color=MUTED)
            label(height-.38, _route_title(data), 18.8, weight="bold")
            label(height-.66, f"{frame.valid_time_utc:%d.%m.%Y %H:%M} UTC · +{frame.lead_hour} ч", 12.3, weight="bold")
            label(height-.88, f"GFS 0,25° · модель · расчёт {data.run.run_datetime_utc:%d.%m %H:%M} UTC · NOMADS", 9.8, color=MUTED)
            ax = fig.add_axes(rect, gid="route_weather_map")
            clip = PathPatch(MplPath(outline), fc="#FFFFFF", ec="#BACAD3", lw=.8)
            ax.add_patch(clip)
            draw_basemap(ax, data.bbox, project, clip)
            _, clouds, corridor, _, unknown, _, _ = layer_arrays(frame, data.request, "clouds")
            spec = layer_spec(data.request, "clouds")
            x, y = project(np.asarray(frame.lon), np.asarray(frame.lat))
            xx, yy = project(*np.meshgrid(_axis_edges(np.asarray(frame.lon)[0]), _axis_edges(np.asarray(frame.lat)[:, 0])))
            colors = ListedColormap(spec["colors"])
            mesh = ax.pcolormesh(xx, yy, clouds, cmap=colors, norm=BoundaryNorm(spec["bounds"], colors.N), shading="flat", zorder=2)
            mesh.set_gid("route_weather_field")
            mesh.set_clip_path(clip)
            if np.any(unknown):
                missing = ax.pcolormesh(xx, yy, np.ma.masked_where(~unknown, np.ones_like(unknown)),
                                       cmap=ListedColormap([UNKNOWN]), shading="flat", zorder=3.2)
                missing.set_gid("route_weather_unknown")
                missing.set_clip_path(clip)
                hatch = ax.contourf(x, y, unknown.astype(float), levels=[.5, 1.5], colors="none", hatches=["///"], zorder=3.5)
                hatch.set_edgecolor("#8196A4")
                hatch.set_linewidth(0)
                hatch.set_clip_path(clip)
            _grid(ax, data.bbox, project, clip)
            _contour_mask(ax, x, y, corridor, color="#718796", style="--", width=.9)
            _draw_route(ax, data, project)
            ax.set_xlim(outline[:, 0].min(), outline[:, 0].max())
            ax.set_ylim(outline[:, 1].min(), outline[:, 1].max())
            ax.set_aspect("equal", adjustable="box")
            ax.set_axis_off()
            _geographic_reference(ax, data.bbox, project)
            draw_cities(ax, data.bbox, project, clip)
            label(footer-.13, "На карте — общая облачность, % · штриховка — нет данных", 10.1, weight="bold")
            width = .94/len(spec["colors"])
            for j, color in enumerate(spec["colors"]):
                fig.add_artist(Rectangle((.03+j*width, (footer-.31)/height), width, .08/height,
                                         transform=fig.transFigure, facecolor=color, edgecolor="white", lw=.5))
            for j, text in enumerate(spec["labels"]):
                label(footer-.41, text, 9.7, x=.03+j*width,
                      align="left" if j == 0 else "right" if j == len(spec["colors"]) else "center")
            label(footer-.62, f"Максимумы в коридоре ±{data.request['corridor']:g} км · обзор {data.request.get('context', 500):g} км", 10.5, weight="bold")
            y = footer-.88
            for title, value, quality, row_height in rows:
                label(y, title, 10.8, weight="bold", width=.57)
                label(y, value, 11.4, x=.97, width=.36, align="right", weight="bold")
                if quality:
                    label(y-.16, quality, 9.6, color=MUTED)
                y -= row_height
            label(.12, f"А → Б {data.distance_km:.0f} км · серый пунктир — коридор оценки · {len(data.frames)} сроков в HTML", 9.7, color=MUTED)
            fig.savefig(target, format="png", dpi=pixel_size/6, facecolor=PAPER,
                        metadata={"Title": _route_title(data), "Description": "На карте общая облачность всего района. Максимумы пяти слоёв по доступным узлам коридора на первый срок."})
            return target
        finally:
            fig.clear()
