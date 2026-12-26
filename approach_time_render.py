"""Map and time-matched vertical section of a model connectivity diagnostic."""
from __future__ import annotations

from datetime import timedelta

import numpy as np
from matplotlib import patheffects
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.collections import LineCollection
from matplotlib.colors import LinearSegmentedColormap, ListedColormap
from matplotlib.figure import Figure
from matplotlib.patches import Circle, Rectangle

from approach_render import COLORS, DPI, INK, LOCK, SUB, _field, _cities, _interval, _png, _ray, _region

CLOUD = LinearSegmentedColormap.from_list(
    "gfs_layer_cloud", ("#FBFDFE", "#D4E2EB", "#A0BDCF", "#638BA8", "#365D7E"))
CLOUD.set_bad("#E8E9EB")
ICE = "#6B389E"
CEILING = "#AE470F"
TRACE = "#132F46"
HALO = [patheffects.withStroke(linewidth=4, foreground="white")]


def _edges(samples):
    """Clip endpoint cells to the actual extent of the series."""
    values = np.asarray(samples, dtype=float)
    return np.r_[values[0], (values[:-1] + values[1:])/2, values[-1]]


def _hatched(ax, x, y, mask, pattern, ink):
    if np.any(mask):
        ax.pcolor(x, y, np.ma.masked_where(~mask, np.ones(mask.shape)),
                  cmap=ListedColormap(["none"]), edgecolors=ink, linewidths=0,
                  hatch=pattern, zorder=3)


def _label(fig, x, down, text, size=11, color=INK, *, bold=False, width=None, align="left"):
    """Place text in figure inches, shrinking long location labels to their column."""
    w, h = fig.get_size_inches()
    artist = fig.text(x / w, 1 - down / h, text, fontsize=size, color=color, va="center",
                      ha=align, weight="bold" if bold else "normal", parse_math=False)
    if width:
        measured = artist.get_window_extent(fig.canvas.get_renderer()).width
        if measured > width * fig.dpi:
            artist.set_fontsize(size * width * fig.dpi / measured)
    return artist


def _axes(fig, x, down, width, height):
    w, h = fig.get_size_inches()
    return fig.add_axes((x/w, 1-(down+height)/h, width/w, height/h))


def _block(fig, x, down, width, height, color, **kwargs):
    w, h = fig.get_size_inches()
    fig.add_artist(Rectangle((x/w, 1-(down+height)/h), width/w, height/h,
                             transform=fig.transFigure, facecolor=color, **kwargs))


def _trace(ax, x, y, severity, markers):
    """Severity at i describes the incoming segment i-1 → i."""
    coords = np.column_stack([x, y])
    line = ax.plot(x, y, lw=4.2, color=TRACE, zorder=14, solid_capstyle="round")[0]
    line.set_path_effects([patheffects.withStroke(linewidth=6.8, foreground="white")])
    warn = np.asarray(severity)[1:] == 1
    if warn.any():
        segments = np.stack([coords[:-1], coords[1:]], axis=1)
        ax.add_collection(LineCollection(segments[warn], linewidths=2.5, color="#FFCA44", zorder=15))
    for n, i in enumerate(markers, 1):
        ax.text(x[i], y[i], str(n), color="white", size=10, weight="bold",
                ha="center", va="center", zorder=16,
                bbox=dict(boxstyle="circle,pad=.26", fc=TRACE, ec="white", lw=1.25))


def _map(fig, cube, lat, lon, track, markers):
    radius = int(cube.radii[-1])
    ax = _axes(fig, .35, 1.42, 7.76, 7.76)
    bbox, project, layers = _region(ax, lat, (lon+180) % 360-180, radius)
    _field(ax, cube)
    ax.add_patch(Circle((0, 0), radius, fc="white", alpha=.37, zorder=4.2))
    ax.add_patch(Circle((0, 0), radius, fc="none", ec=SUB, lw=.7, zorder=7))
    avoid = []
    for i in range(12):
        ray = _ray(30*i-15)
        avoid.append(ray)
        ax.plot(*np.outer(ray, [0, radius]), lw=1, color="white", zorder=7)
        ax.text(*(_ray(30*i) * radius * 1.143), f"{i+1:02} · {30*i:03}°",
                fontsize=9.2, color=INK, weight="bold", ha="center", va="center",
                bbox=dict(boxstyle="round,pad=.26", fc="white", ec="#BCCCD4", lw=.65), zorder=13)
    x, y = project(np.asarray(track["lon"]), np.asarray(track["lat"]))
    _trace(ax, x, y, track["severity"], markers)
    # Put distance labels on the side opposite the trace.
    tick_ray = _ray(30 * round(float(track["azimuth"][0]) / 30) + 165)
    for distance in range(_interval(radius), radius, _interval(radius)):
        if distance > .9 * radius:
            continue
        ax.add_patch(Circle((0, 0), distance, fill=False, ec=SUB, alpha=.66,
                            lw=.7, ls=(0, (4, 4)), zorder=6))
        ax.text(*(tick_ray * distance), str(distance), va="center", ha="center",
                size=9, weight="bold", color=INK, zorder=9, path_effects=HALO)
    avoid.extend(_ray(a) for a in np.unique(np.asarray(track["azimuth"])[:-1]))
    _cities(ax, bbox, project, radius, avoid)
    return bool(layers)


def _clock(track):
    return [track["start"] + timedelta(seconds=float(s)) for s in track["elapsed"]]


def _summary(fig, track, markers, times):
    x = 8.48
    _label(fig, x, 1.64, "Движение к центру", 16, bold=True)
    _label(fig, x, 2.07, f"{times[0]:%d.%m %H:%M} → {times[-1]:%d.%m %H:%M:%S} UTC",
           13, bold=True, width=3.9)
    _label(fig, x, 2.51, "Путевая скорость", color=SUB)
    _label(fig, 12.4, 2.51, f"{track['speed']:g} км/ч", 12, bold=True, align="right")
    _label(fig, x, 2.89, "Набор / снижение", color=SUB)
    _label(fig, 12.4, 2.89, f"{track['climb']:g} / {track['descent']:g} м/с", 12, bold=True, align="right")
    _block(fig, x, 3.17, 3.92, .012, "#D6E2E6")
    _label(fig, x, 3.54, "Точки на карте и разрезе", 14, bold=True)
    for j, labels in enumerate([("№", "UTC", "км", "Сектор", "Высота")] + [
            (str(n), f"{times[i]:%H:%M}", f"{track['km'][i]:g}",
             f"{track['sector'][i]:02.0f}" if track['km'][i] else "Центр",
             f"{track['height'][i]:g} м") for n, i in enumerate(markers, 1)]):
        down = 3.98 + .42*j
        if j % 2:
            _block(fig, x-.06, down-.20, 4.04, .4, "#F0F5F7")
        for k, (dx, label) in enumerate(zip((.11, .79, 1.54, 2.37, 3.44), labels)):
            _label(fig, x+dx, down, label, 11.5 if j else 10,
                   INK if j else SUB, bold=j > 0 and k in (0, 4), align="center")
    _label(fig, x, 6.58, "На линии", 13, bold=True)
    for j, label in enumerate(("Без срабатываний", "Средний сигнал")):
        down = 6.95 + .34*j
        _block(fig, x, down-.038, .37, .076, TRACE)
        if j:
            _block(fig, x, down-.019, .37, .038, "#FFCA44")
        _label(fig, x+.52, down, label)
    _label(fig, x, 7.79, "На карте в момент старта", 13, bold=True)
    for j, (key, label) in enumerate((("green", "Сильный сигнал"), ("yellow", "Средний"),
                                      ("red", "Без срабатываний"), ("gray", "Нет оценки"))):
        left, down = x+(j % 2)*2.38, 8.17 + (j//2)*.34
        _block(fig, left, down-.073, .16, .146, COLORS[key])
        _label(fig, left+.24, down, label, 10.5)
    _label(fig, x, 8.89, "Штрихи — Cb, ливень или гроза", 10.5, SUB)
    _label(fig, x, 9.13, "Точки — неполные данные", 10.5, SUB)


def _cross_section(fig, track, markers, times):
    ax = _axes(fig, .93, 10.59, 11.30, 3.48)
    km = np.asarray(track["km"], dtype=float)
    z = np.arange(250, 5001, 250)
    xe, ze = _edges(km), _edges(z)
    clouds, icing, turbulence = (np.asarray(track[k], dtype=float).T
                                 for k in ("cloud_pct", "icing", "turbulence"))
    ax.pcolormesh(xe, ze, np.ma.masked_invalid(clouds), cmap=CLOUD, vmin=0, vmax=100)
    _hatched(ax, xe, ze, icing == 1, "////", ICE)
    _hatched(ax, xe, ze, turbulence == 1, "\\\\\\", "#B47800")
    missing = ~(np.isfinite(clouds) & np.isfinite(icing) & np.isfinite(turbulence))
    _hatched(ax, xe, ze, missing, "...", SUB)
    # Do not connect isolated cloud decks through clear or unknown columns.
    ceiling = np.asarray(track["ceiling_m"], dtype=float)
    visible = np.isfinite(ceiling) & (ceiling >= 0) & (ceiling <= 5000)
    lines = ax.hlines(ceiling[visible], xe[:-1][visible], xe[1:][visible],
                      color=CEILING, lw=2.1, zorder=8)
    lines.set_path_effects(HALO)
    ax.scatter(km[np.isnan(ceiling)], np.full(np.isnan(ceiling).sum(), 85),
               marker="x", color=SUB, s=16, zorder=6)
    _trace(ax, km, track["height"], track["severity"], markers)
    step = _interval(km[0])
    ticks = [v for v in range(0, int(km[0]), step) if km[0]-v >= .55*step] + [km[0]]
    ax.set(xlim=(km[0], 0), ylim=(0, 5150), xticks=ticks, yticks=range(0, 5001, 500))
    ax.set_facecolor("#F0F3F5")
    ax.grid(color=INK, alpha=.15, lw=.55)
    ax.tick_params(axis="both", labelsize=10.5, colors=SUB, pad=6, length=0)
    ax.tick_params(axis="y", pad=12)
    for edge in ax.spines.values():
        edge.set_color("#ACBBCA")
    for n, i in enumerate(markers, 1):
        ax.axvline(km[i], color=INK, alpha=.5, ls=(0, (3, 3)), lw=.9, zorder=5)
        ax.text(km[i], 1.035, f"{n} · {times[i]:%H:%M}", weight="bold", size=11,
                va="bottom", ha="center", color=INK, transform=ax.get_xaxis_transform())
    # Azimuth at the centre is undefined. Extend the last inbound sector.
    sectors = np.asarray(track["sector"])
    start = np.r_[0, 1+np.flatnonzero(np.diff(sectors[:-1]))]
    stop = np.r_[start[1:], len(km)]
    strip = _axes(fig, .93, 14.47, 11.3, .29)
    strip.set(xlim=(km[0], 0), ylim=(0, 1))
    strip.set_axis_off()
    for j, (a, b) in enumerate(zip(start, stop)):
        strip.axvspan(xe[b], xe[a], fc=("#274F68", "#557389")[j % 2])
        if xe[a]-xe[b] > km[0]*.016:
            strip.text((xe[b]+xe[a])/2, .5, f"{sectors[a]:02.0f}", color="white", weight="bold",
                       ha="center", va="center", fontsize=9.5)
    _label(fig, .33, 14.61, "№", 10, bold=True)
    _label(fig, .93, 14.99, "Сектор", 10.5, SUB)
    _label(fig, 12.23, 14.99, "Удаление от центра, км", 10.5, SUB, align="right")


def _legend(fig):
    _label(fig, .35, 15.42, "Облачность в слое, %", 11.5, bold=True)
    bar = _axes(fig, .35, 15.68, 3.33, .16)
    bar.imshow(np.arange(101)[None, :], extent=(0, 100, 0, 1), aspect="auto", cmap=CLOUD)
    bar.set(yticks=[], xticks=range(0, 101, 25))
    bar.tick_params(length=0, labelsize=9.5, colors=SUB)
    for edge in bar.spines.values():
        edge.set_color("#D0DBE1")
    for j, (pattern, color, label) in enumerate((
            ("////", ICE, "Обледенение"), ("\\\\\\", "#B47800", "Болтанка"),
            ("...", SUB, "Пропуски"))):
        left = 4.15+2.93*j
        _block(fig, left, 15.35, .38, .20, "#EAF1F6", edgecolor=color, hatch=pattern, lw=.3)
        _label(fig, left+.51, 15.45, label, 11.5)
    _block(fig, 4.15, 15.86, .38, .034, CEILING)
    _label(fig, 4.66, 15.88, "ВНГО до 5 км", 11.5)
    _label(fig, 7.08, 15.88, "×   ВНГО неизвестна", 11.5, SUB)


def render_time(cube, lat, lon, name, subtitle, track, *, note=""):
    """Render one selected model chain, ordered from the outer ring inwards."""
    times = _clock(track)
    markers = np.round(np.linspace(0, len(times)-1, 5)).astype(int)
    with LOCK:
        fig = Figure(figsize=(12.8, 16.78), dpi=DPI, facecolor="white")
        FigureCanvasAgg(fig)
        _label(fig, .35, .35, "Подлёт с учётом времени", 20, bold=True)
        _label(fig, 12.4, .35, " ".join(name.split())[:45], 17, bold=True, width=6, align="right")
        _label(fig, .35, .78, subtitle, 12.5, SUB, width=8.3)
        _label(fig, 12.4, .78, f"Вход · №{track['sector'][0]:02.0f} · {track['height'][0]:g} м",
               12.5, bold=True, align="right")
        _label(fig, .35, 1.19, f"Карта на старте   ·   {cube.heights[cube.selected]:g} м над землёй"
               f"   ·   Радиус {cube.radii[-1]:g} км", 13, bold=True)
        _label(fig, 12.4, 1.19, f"Центр {lat:.4f}°   {lon:.4f}°", 10.8, SUB, align="right")
        layers = _map(fig, cube, lat, lon, track, markers)
        _summary(fig, track, markers, times)
        _label(fig, .35, 9.64, "Разрез по времени прохождения", 16.5, bold=True)
        _label(fig, 12.4, 9.64, "Высота над землёй, м   ·   Время UTC", 11.5, SUB, align="right")
        _label(fig, .35, 9.98, "ВНГО показана для справки. Штриховка означает сигнал хотя бы в одном из двух соседних сроков.", 11.2, SUB)
        _cross_section(fig, track, markers, times)
        _legend(fig)
        _label(fig, .35, 16.49, note, 11.5, SUB, width=9.3)
        _label(fig, 12.4, 16.49, "Основа Natural Earth" if layers else "Без фоновых слоёв карты",
               10.5, SUB, align="right")
        return _png(fig)
