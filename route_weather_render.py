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
    "thunder": "Условия грозы", "wind": "Сильный ветер",
}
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
    }
    return spec["context"] + ". " + spec["note"] + " " + extras[layer]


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
    """Separate unavailable data, below-ground pressure levels and contradictions."""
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
    ground = _mask(frame, "ground_mask", shape) & corridor if layer == "icing" else np.zeros(shape, bool)
    conflict = _mask(frame, "icing_conflict", shape) & corridor & ~ground if layer == "icing" else np.zeros(shape, bool)
    partial = _mask(frame, "thunder_partial" if layer == "thunder" else "icing_partial", shape) if layer in {"thunder", "icing"} else np.zeros(shape, bool)
    partial &= corridor & valid & ~ground & ~conflict
    unknown = ~valid & ~ground & ~conflict & corridor
    visible = np.ma.masked_where(~corridor | ground | conflict | ~valid, values)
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
    valid = np.isfinite(before) & (before >= 0) & corridor
    if not np.any(valid):
        return None
    # Unknown and outside-corridor nodes must never form a zero-valued zone.
    # Otherwise a contour would draw a false meteorological edge around them.
    return np.ma.masked_where(~valid, (before >= threshold).astype(float))


def render_route_weather_frame(data, frame, layer, path, *, previous=None, index=0, pixel_size=1120):
    """Render a single exact forecast frame with a constant scale and extent."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.colors import BoundaryNorm, ListedColormap
    from matplotlib.figure import Figure
    from matplotlib.path import Path as MplPath
    from matplotlib.patches import PathPatch, Rectangle
    from matplotlib import patheffects

    spec = layer_spec(data.request, layer)
    shape = np.asarray(frame.lat).shape
    values, visible, corridor, ground, unknown, partial, conflict = layer_arrays(frame, data.request, layer)
    previous_zone = _previous_wind(frame, previous, spec, data.request["wind"], corridor) if layer == "wind" else None
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    project = _projector(data.bbox)
    x, y = project(np.asarray(frame.lon), np.asarray(frame.lat))
    # Project cell corners, preserving the native GFS resolution.
    lon_edges = _axis_edges(np.asarray(frame.lon)[0])
    lat_edges = _axis_edges(np.asarray(frame.lat)[:, 0])
    xx, yy = project(*np.meshgrid(lon_edges, lat_edges))
    with _RENDER_LOCK:
        fig = Figure(figsize=(6, 7.65), dpi=pixel_size/6, facecolor=PAPER)
        FigureCanvasAgg(fig)
        try:
            def label(ypos, text, size=11, *, color=INK, weight="normal", x=.045, align="left"):
                artist = fig.text(x, ypos, text, ha=align, va="center", fontsize=size,
                                  color=color, weight=weight, fontfamily="DejaVu Sans")
                if align == "left":
                    _fit_text(fig, artist, width=.955-x)
                return artist
            kicker = ("ТЕСТОВЫЕ ДАННЫЕ · " if is_synthetic(data) else "КАРТА МАРШРУТА · ") + LAYER_NAMES[layer].upper()
            label(.975, kicker, 10.8, color=MUTED, weight="bold")
            title = _route_title(data)
            label(.938, title, 20.5, weight="bold")
            label(.901, f"{frame.valid_time_utc:%d.%m.%Y %H:%M} UTC · +{frame.lead_hour} ч", 14.1, weight="bold")
            label(.870, f"Расчёт GFS {data.run.run_datetime_utc:%d.%m %H:%M} UTC · кадр {index+1}/{len(data.frames)}", 10.7, color=MUTED)
            label(.843, spec["context"], 10.7)
            ax = fig.add_axes([.045, .285, .91, .535])
            outline = _boundary(data.bbox, project)
            clip = PathPatch(MplPath(outline), fc="#FFFFFF", ec="#B9C9D3", lw=.8)
            ax.add_patch(clip)
            installed = draw_basemap(ax, data.bbox, project, clip)
            cmap = ListedColormap(spec["colors"])
            norm = BoundaryNorm(spec["bounds"], cmap.N)
            mesh = ax.pcolormesh(xx, yy, visible, cmap=cmap, norm=norm, shading="flat", zorder=2)
            mesh.set_clip_path(clip)
            outside = np.ma.masked_where(corridor, np.ones(shape))
            overlay = ax.pcolormesh(xx, yy, outside, cmap=ListedColormap(["#ECF0F3"]), shading="flat", alpha=.85, zorder=3)
            overlay.set_clip_path(clip)
            for mask, color in ((ground, GROUND), (unknown, UNKNOWN), (conflict, CONFLICT)):
                if np.any(mask):
                    overlay = ax.pcolormesh(xx, yy, np.ma.masked_where(~mask, np.ones(shape)),
                                           cmap=ListedColormap([color]), shading="flat", zorder=3.2)
                    overlay.set_clip_path(clip)
            if np.any(unknown):
                hatch = ax.contourf(x, y, unknown.astype(float), levels=[.5, 1.5], colors="none", hatches=["///"], zorder=3.5)
                hatch.set_edgecolor("#8196A4")
                hatch.set_linewidth(0)
                hatch.set_clip_path(clip)
            if np.any(partial):
                hatch = ax.contourf(x, y, partial.astype(float), levels=[.5, 1.5], colors="none", hatches=["."], zorder=3.5)
                hatch.set_edgecolor("#8DA0AC")
                hatch.set_linewidth(0)
                hatch.set_clip_path(clip)
            if np.any(conflict):
                hatch = ax.contourf(x, y, conflict.astype(float), levels=[.5, 1.5], colors="none", hatches=["xx"], zorder=3.5)
                hatch.set_edgecolor("#9B7449")
                hatch.set_linewidth(0)
                hatch.set_clip_path(clip)
            _grid(ax, data.bbox, project, clip)
            _contour_mask(ax, x, y, corridor, color="#718796", style="--", width=.9)
            previous_contour = False
            if previous_zone is not None:
                previous_contour = _contour_mask(ax, x, y, previous_zone, color=PREVIOUS, style="--", width=1.5)
            rx, ry = project(np.asarray(data.route_lon), np.asarray(data.route_lat))
            ax.plot(rx, ry, color=ROUTE, lw=2.1, zorder=12,
                    path_effects=[patheffects.Stroke(linewidth=4.8, foreground="white"), patheffects.Normal()])
            endpoints = ((rx[0], ry[0], "А"), (rx[-1], ry[-1], "Б"))
            ax.set_xlim(outline[:, 0].min(), outline[:, 0].max())
            ax.set_ylim(outline[:, 1].min(), outline[:, 1].max())
            ax.set_aspect("equal", adjustable="box")
            ax.set_axis_off()
            # Endpoint names are above the map. Compact letters preserve the field.
            for ex, ey, name in endpoints:
                marker, = ax.plot(ex, ey, "o", ms=16.5, color=ROUTE, markeredgecolor="white", markeredgewidth=1.3, zorder=15)
                marker.set_gid("icing_selected_point_marker")
                ax.text(ex, ey, name, ha="center", va="center", weight="bold", fontsize=11,
                        color="white", zorder=16)
            draw_cities(ax, data.bbox, project, clip)
            label(.263, spec["note"], 10.5, weight="bold")
            width = .91 / len(spec["colors"])
            for j, color in enumerate(spec["colors"]):
                fig.add_artist(Rectangle((.045+j*width, .232), width, .017,
                                         transform=fig.transFigure, facecolor=color, edgecolor="white", lw=.5))
            if layer == "thunder":
                for j, text in enumerate(spec["labels"]):
                    label(.216, text, 10.7, x=.045+(j+.5)*width, align="center")
            else:
                for j, text in enumerate(spec["labels"]):
                    pos = .045 + j * width
                    final_edge = j == len(spec["colors"])
                    label(.216, text, 10.5, x=pos, align="left" if j == 0 else "right" if final_edge else "center")
            label(.182, f"А → Б · {data.distance_km:.0f} км · коридор ±{data.request['corridor']:g} км", 11.2, weight="bold")
            fig.add_artist(Rectangle((.045, .147), .03, .016, facecolor=UNKNOWN, hatch="///", edgecolor=MUTED, lw=.3, transform=fig.transFigure))
            label(.155, "нет данных", 10.2, x=.085)
            if layer == "icing":
                fig.add_artist(Rectangle((.39, .147), .03, .016, facecolor=GROUND, edgecolor="#A27C50", lw=.3, transform=fig.transFigure))
                label(.155, "уровень под землёй", 10.2, x=.43)
            else:
                label(.155, "Светло-серое — вне коридора", 10.0, x=.39)
            if layer == "wind" and previous_contour:
                from matplotlib.lines import Line2D
                fig.add_artist(Line2D([.045, .105], [.123, .123], transform=fig.transFigure,
                                      color=PREVIOUS, lw=1.5, ls="--"))
                label(.123, f"Зона в предыдущий срок · {previous.valid_time_utc:%d.%m %H:%M} UTC", 10.3, x=.12)
            elif layer == "wind" and previous_zone is not None:
                if np.all(previous_zone.compressed() >= .5):
                    status = f"все доступные узлы ≥{data.request['wind']:g} м/с"
                elif np.any(previous_zone.compressed() >= .5):
                    status = "превышения есть, граница не определена"
                else:
                    status = "без превышения в доступных данных"
                label(.123, f"На {previous.valid_time_utc:%d.%m %H:%M} UTC — {status}", 10.3)
            elif layer == "wind" and previous is not None:
                label(.123, "Предыдущий срок недоступен для сравнения", 10.3)
            elif np.any(conflict):
                fig.add_artist(Rectangle((.045, .115), .03, .016, facecolor=CONFLICT, hatch="xx", edgecolor=MUTED, lw=.3, transform=fig.transFigure))
                label(.123, "Кресты — холодная вода при 0% облачности", 10.3, x=.085)
            elif np.any(partial):
                label(.123, "Точечная штриховка — неполная оценка", 10.3)
            elif layer != "icing":
                label(.123, "Прогноз на указанный час по всему коридору", 10.3)
            if layer == "icing":
                agl = _field(frame, "icing_agl_m")
                finite = np.array([]) if agl is None else np.asarray(agl)[corridor & ~ground & np.isfinite(agl)]
                if finite.size:
                    label(.088, f"Высота уровня над землёй ≈ {finite.min():.0f}–{finite.max():.0f} м", 10.3, color=MUTED)
                else:
                    label(.088, "Высота уровня над землёй недоступна", 10.3, color=MUTED)
            else:
                label(.088, "Положение зон меняется по срокам GFS", 10.3, color=MUTED)
            source = "GFS 0,25° · модель · NOMADS"
            if not installed:
                source += " · географическая сетка"
            label(.057, source, 10.1, color=MUTED)
            # Keep the timeline independent of chart data and never cover the map.
            n = len(data.frames)
            for j in range(n):
                fig.add_artist(Rectangle((.045+j*.91/n, .025), .91/n-.002, .007,
                                         transform=fig.transFigure, facecolor=ROUTE if j == index else "#D6E0E7", edgecolor="none"))
            fig.savefig(out, format="png", dpi=pixel_size/6, facecolor=PAPER,
                        metadata={"Title": title, "Description": layer_description(data.request, layer)})
            return out
        finally:
            fig.clear()


def write_route_weather_outputs(data, output_dir=None, progress_callback=None, cancel_event=None):
    from route_weather_animation import write_route_weather_outputs as write_outputs
    return write_outputs(data, output_dir, progress_callback, cancel_event)


def render_route_weather_overview(data, path, *, pixel_size=1120):
    """A route and first-frame maxima, without mixing five fields into one map."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.colors import ListedColormap
    from matplotlib.figure import Figure
    from matplotlib.path import Path as MplPath
    from matplotlib.patches import PathPatch, FancyBboxPatch
    from matplotlib import patheffects

    frame = data.frames[0]
    target = Path(path)
    project = _projector(data.bbox)
    with _RENDER_LOCK:
        fig = Figure(figsize=(6, 8.2), dpi=pixel_size/6, facecolor=PAPER)
        FigureCanvasAgg(fig)
        try:
            def label(y, value, size=11, *, x=.045, weight="normal", color=INK, align="left", width=.91):
                artist = fig.text(x, y, value, va="center", ha=align, fontsize=size,
                                  weight=weight, color=color, fontfamily="DejaVu Sans")
                _fit_text(fig, artist, width=width)
                return artist
            label(.973, "ТЕСТОВЫЕ ДАННЫЕ · 5 СЛОЁВ" if is_synthetic(data) else "ПОГОДА ВДОЛЬ МАРШРУТА · 5 СЛОЁВ", 10.8, weight="bold", color=MUTED)
            label(.939, _route_title(data), 20.5, weight="bold")
            label(.905, f"Обзор на {frame.valid_time_utc:%d.%m.%Y %H:%M} UTC · +{frame.lead_hour} ч", 13.5, weight="bold")
            label(.875, f"Расчёт GFS {data.run.run_datetime_utc:%d.%m %H:%M} UTC", 10.7, color=MUTED)
            last = data.frames[-1]
            label(.848, f"В файле · {frame.valid_time_utc:%d.%m %H:%M} — {last.valid_time_utc:%d.%m %H:%M} UTC · {len(data.frames)} сроков", 10.7)
            ax = fig.add_axes([.045, .492, .91, .332])
            outline = _boundary(data.bbox, project)
            clip = PathPatch(MplPath(outline), fc="#F3F2EC", ec="#BACAD3", lw=.8)
            ax.add_patch(clip)
            draw_basemap(ax, data.bbox, project, clip)
            corridor = np.asarray(frame.corridor_mask, dtype=bool)
            x, y = project(np.asarray(frame.lon), np.asarray(frame.lat))
            xx, yy = project(*np.meshgrid(_axis_edges(np.asarray(frame.lon)[0]), _axis_edges(np.asarray(frame.lat)[:, 0])))
            field = ax.pcolormesh(xx, yy, np.ma.masked_where(~corridor, np.ones_like(corridor)),
                                 shading="flat", cmap=ListedColormap(["#D9E8EF"]), zorder=2)
            field.set_clip_path(clip)
            _grid(ax, data.bbox, project, clip)
            _contour_mask(ax, x, y, corridor, color="#718796", style="--", width=.9)
            rx, ry = project(data.route_lon, data.route_lat)
            ax.plot(rx, ry, color=ROUTE, lw=2, zorder=12,
                    path_effects=[patheffects.Stroke(linewidth=4.8, foreground="white"), patheffects.Normal()])
            for ex, ey, letter in ((rx[0], ry[0], "А"), (rx[-1], ry[-1], "Б")):
                marker, = ax.plot(ex, ey, "o", ms=16.5, color=ROUTE, markeredgecolor="white", markeredgewidth=1.3, zorder=15)
                marker.set_gid("icing_selected_point_marker")
                ax.text(ex, ey, letter, ha="center", va="center", weight="bold", fontsize=11, color="white", zorder=16)
            ax.set_xlim(outline[:, 0].min(), outline[:, 0].max())
            ax.set_ylim(outline[:, 1].min(), outline[:, 1].max())
            ax.set_aspect("equal", adjustable="box")
            ax.set_axis_off()
            draw_cities(ax, data.bbox, project, clip)
            label(.47, f"А → Б · {data.distance_km:.0f} км · коридор ±{data.request['corridor']:g} км", 11.2, weight="bold")
            label(.446, "Пунктир — граница коридора. Слои открываются в HTML.", 10.0, color=MUTED)
            for row, layer in enumerate(LAYERS):
                ytop = .414-row*.068
                fig.add_artist(FancyBboxPatch((.045, ytop-.047), .91, .060, boxstyle="round,pad=.003,rounding_size=.008",
                                             transform=fig.transFigure, facecolor="white", edgecolor="#DAE4EA", lw=.7))
                values, visible, corridor, ground, unknown, partial, conflict = layer_arrays(frame, data.request, layer)
                available = visible.compressed()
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
                title = LAYER_NAMES[layer] + (f" · {data.request['level']} гПа" if layer == "icing" else "")
                label(ytop-.002, title, 11.2, x=.07, width=.5, weight="bold")
                label(ytop-.002, value, 12.6, x=.93, width=.35, weight="bold", align="right")
                notes = {
                    "clouds": "Общая облачность, весь столб атмосферы",
                    "precip": "Мгновенная интенсивность на срок",
                    "icing": "Диагностический индекс, шкала 0–100",
                    "thunder": "Модельная диагностика, не вероятность",
                    "wind": ("Порывы у поверхности" if data.request.get("wind_field") == "gust" else "Ветер на 10 м") + f" · порог {data.request['wind']:g} м/с",
                }
                quality = ""
                if np.any(conflict):
                    quality = "Есть конфликт облачности и жидкой воды"
                elif np.any(unknown):
                    quality = "Есть пропуски данных"
                elif np.any(partial):
                    quality = "Неполные данные для диагностики"
                elif np.any(ground):
                    quality = "Уровень местами ниже поверхности земли"
                label(ytop-.026, quality or notes[layer], 10.0, x=.07, width=.86, color=MUTED)
            label(.055, "Максимумы доступных узлов GFS в коридоре на первый срок.", 10.1, color=MUTED)
            label(.029, "GFS 0,25° · модель · NOMADS · прогноз по срокам", 10.1, color=MUTED)
            fig.savefig(target, format="png", dpi=pixel_size/6, facecolor=PAPER,
                        metadata={"Title": _route_title(data), "Description": "Пять слоёв. Максимумы по доступным узлам коридора на первый срок."})
            return target
        finally:
            fig.clear()
