"""Two static views of the timed connectivity grid, shared by all messengers."""
from __future__ import annotations

from collections import Counter

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.patches import Circle, Wedge
import numpy as np

from approach_matrix import CODES, LABEL, evidence_lines, interval_code, sector_direction
from approach_render import DPI, INK, LOCK, SUB, _png
from approach_time_render import (
    CEILING, CLOUD, HALO, ICE, _axes, _block, _clock, _edges, _hatched, _label, _trace,
)

STATUS = {
    "clear": ("#246785", "Без срабатываний"),
    "yellow": ("#EEC05A", "С жёлтыми участками"),
    "blocked": ("#864166", "Путь не найден"),
    "unknown": ("#A2AFBC", "Нет оценки"),
}
WIDTH = 11.2
RIGHT = WIDTH - .28
ACCENTS = {"blocked": "#864166", "clear": "#246785", "yellow": "#87520B", "unknown": "#496374"}
DATA_X = 3.22


def _header(height, title, name, subtitle, prefs):
    fig = Figure(figsize=(WIDTH, height), dpi=DPI, facecolor="white")
    FigureCanvasAgg(fig)
    _label(fig, .28, .34, title, 20, bold=True, width=5.85)
    _label(fig, RIGHT, .34, "→ " + " ".join(name.split())[:42], 18, bold=True, width=4.49, align="right")
    _label(fig, .28, .76, subtitle, 13.5, SUB, width=7.82)
    finish = f"{prefs.finish:g} м" if prefs.finish else "авто"
    _label(fig, .28, 1.14, f"Радиус {prefs.radius:g} км    ·    {prefs.speed:g} км/ч    ·    Набор / снижение "
           f"{prefs.climb:g} / {prefs.descent:g} м/с    ·    В центре {finish}", 13, width=10.6)
    return fig


def _symbol(row):
    if row["status"] == "clear":
        return "✓"
    fallback = {"yellow": "≈", "blocked": "×", "unknown": "?"}
    return CODES.get(interval_code(row), (fallback[row["status"]],))[0]


def _matrix(rows, name, subtitle, prefs):
    used = [key for key in CODES if any(interval_code(r) == key and r["status"] != "clear" for r in rows)]
    count = Counter(r["status"] for r in rows)
    dy, dx, x0, y0 = .56, .82, 1.05, 3.86
    bottom = y0 + 20*dy
    fig = _header(bottom+1.06+.4*((len(used)+2)//3), "Высоты входа по секторам", name, subtitle, prefs)
    _label(fig, RIGHT, .76, f"До центра   {count['clear']+count['yellow']} из {len(rows)}",
           14, bold=True, align="right", width=2.6)
    _label(fig, .28, 1.54, "Слева — высота входа над землёй, м   ·   Сверху — азимут от центра к точке входа", 13, SUB, width=10.6)
    for x, width, (key, (color, label)) in zip((.28, 3.13, 6.43, 9.02), (2.46, 2.88, 2.23, 1.63), STATUS.items()):
        _block(fig, x, 1.81, .22, .22, color)
        _label(fig, x+.29, 1.92, f"{label}  {count[key]}", 12, bold=True, width=width)
    _label(fig, .28, 2.32, "В ячейке — код причины и расстояние до центра, км. В жёлтой — первое срабатывание.",
           13, width=10.6)
    _block(fig, .28, 2.60, 10.64, 1.18, "#EFF4F7")
    for down, text in ((2.84, "№"), (3.19, "Откуда"), (3.54, "Ось")):
        _label(fig, .92, down, text, 11.5, SUB, align="right", width=.6)
    for j, h in enumerate(range(5000, 0, -250)):
        _label(fig, .89, y0+(j+.5)*dy, str(h), 13, INK if h % 1000 == 0 else SUB,
               bold=h % 1000 == 0, align="right")
    for i in range(12):
        x = x0+dx*i
        _label(fig, x+dx/2, 2.84, f"{i+1:02}", 14.5, bold=True, align="center")
        _label(fig, x+dx/2, 3.19, sector_direction(i+1), 14, bold=True, align="center", width=.75)
        _label(fig, x+dx/2, 3.54, f"{i*30:03}°", 13, SUB, align="center")
        sector = rows[20*i:20*i+20]
        for row in sector:
            y = y0+(5000-row["height"])/250*dy
            color = STATUS[row["status"]][0]
            fill = "#F5E6EE" if row["status"] == "blocked" else color
            fg = {"clear": "white", "blocked": color}.get(row["status"], INK)
            _block(fig, x+.009, y+.008, dx-.018, dy-.016, fill)
            if row["status"] == "blocked":
                _block(fig, x+.009, y+.008, .033, dy-.016, color)
            if row["selected"]:
                for pad, edge, lw in ((.025, INK, 2.25), (.048, "white", 1.3)):
                    _block(fig, x+pad, y+pad, dx-2*pad, dy-2*pad, "none", edgecolor=edge, lw=lw)
            km = row["km"]
            _label(fig, x+dx/2, y+(.183 if km is not None else dy/2), _symbol(row),
                   12.6, fg, bold=True, align="center", width=.68)
            if km is not None:
                _label(fig, x+dx/2, y+.390, f"{km+10}–{km}", 11.2, INK, align="center", width=.70)
        total = sum(r["status"] in ("clear", "yellow") for r in sector)
        summary = "—" if all(r["status"] == "unknown" for r in sector) else str(total)
        _label(fig, x+dx/2, bottom+.24, summary, 14.5, bold=True, align="center")
    _label(fig, .9, bottom+.24, "из 20", 11, SUB, align="right")
    _label(fig, .28, bottom+.65, "Внизу — число высот с путём до центра. В рамке — пример на схеме направлений и разрезе.", 13, width=10.6)
    for i, key in enumerate(used):
        code, label = CODES[key]
        x, y = .28+3.6*(i % 3), bottom+1.08+.39*(i//3)
        _label(fig, x, y, code, 12.5, INK, bold=True, width=.65)
        _label(fig, x+.74, y, label, 12.4, width=2.70)
    return _png(fig)


def _sector_bar(fig, x, down, width, track, xe):
    """Keep the last approach sector through the centre, where bearing is undefined."""
    sectors = np.asarray(track["sector"])
    starts = np.r_[0, 1+np.flatnonzero(np.diff(sectors[:-1]))]
    short = False
    for j, (i, k) in enumerate(zip(starts, np.r_[starts[1:], len(sectors)])):
        left = x+width*(1-xe[i]/xe[0])
        span = width*(xe[i]-xe[k])/xe[0]
        _block(fig, left, down, span, .19, ("#28485D", "#597A8C")[j % 2])
        if span >= .19:
            _label(fig, left+span/2, down+.094, f"{sectors[i]:02.0f}", 9, "white",
                   bold=True, align="center", width=span-.015)
        else:
            short = True
    if short:
        return "→".join(f"{sectors[i]:02.0f}" for i in starts)


def _profile(fig, y, track):
    km = np.asarray(track["km"], dtype=float)
    xe, ze = _edges(km), _edges(np.arange(250, 5001, 250))
    x = DATA_X+.51
    w = RIGHT-x-.12
    ax = _axes(fig, x, y, w, 1.08)
    cloud, ice, turb = (np.asarray(track[key], dtype=float).T for key in ("cloud_pct", "icing", "turbulence"))
    ax.pcolormesh(xe, ze, np.ma.masked_invalid(cloud), cmap=CLOUD, vmin=0, vmax=100)
    _hatched(ax, xe, ze, ice == 1, "////", ICE)
    _hatched(ax, xe, ze, turb == 1, "\\\\\\", "#A76700")
    _hatched(ax, xe, ze, ~(np.isfinite(cloud) & np.isfinite(ice) & np.isfinite(turb)), "...", SUB)
    ceiling = np.asarray(track["ceiling_m"], dtype=float)
    valid = (ceiling >= 0) & (ceiling <= 5000)
    base = ax.hlines(ceiling[valid], xe[:-1][valid], xe[1:][valid], lw=1.5, color=CEILING, zorder=8)
    base.set_path_effects(HALO)
    gaps = np.isnan(ceiling)
    if gaps.any():
        ax.scatter(km[gaps], np.full(gaps.sum(), 110), s=12, marker="x", color=SUB, zorder=6)
    _trace(ax, km, track["height"], track["severity"], ())
    ax.set(xlim=(km[0], 0), ylim=(0, 5200), yticks=[0, 2500, 5000], xticks=[])
    ax.grid(color=INK, alpha=.22, lw=.5)
    ax.tick_params(labelsize=10, length=0, pad=2, colors=SUB)
    for spine in ax.spines.values():
        spine.set_color("#B3C3CD")
    transition = _sector_bar(fig, x, y+1.10, w, track, xe)
    for j in (0, len(km)//2, len(km)-1):
        pos = x+w*(1-km[j]/km[0])
        align = "left" if j == 0 else "right" if j == len(km)-1 else "center"
        tick = transition if transition and align == "center" else f"{km[j]:g} км"
        _label(fig, pos, y+1.46, tick, 11.3, SUB, align=align, width=3.4)


def _compass(fig, y, sector):
    # The marked arc points from the centre to the entry, not along the track.
    centre = (.80, fig.get_figheight()-y)
    angle = 90 - 30*(sector-1)
    for patch in (Circle(centre, .34, fc="white", ec="#BDCDD7", lw=1.5),
                  Wedge(centre, .42, angle-15, angle+15, width=.136, fc=INK)):
        patch.set_transform(fig.dpi_scale_trans)
        fig.add_artist(patch)
    _label(fig, centre[0], y, f"{sector:02}", 15.5, bold=True, align="center")


def _interval(fig, y, row, radius):
    """One radial span, never an inferred position or an incomplete track."""
    km = row["km"]
    if km is None:
        return
    color = STATUS[row["status"]][0]
    label = "Впервые на" if row["status"] == "yellow" else "Участок"
    if row["status"] == "unknown" and interval_code(row) == "missing":
        label = "Пропуск"
    _label(fig, RIGHT-.12, y, f"{label} {km+10:g}–{km:g} км", 13.3, bold=True, align="right", width=2.29)
    x, w = 7.09, 1.33
    _block(fig, x, y-.07, w, .14, "#CDD9DF")
    span = w*10/radius
    _block(fig, x+w*(radius-km-10)/radius, y-.10, span, .20, color)


def _panel_height(row):
    if row["track"] is None:
        return 1.36
    return 2.90 if row["status"] == "yellow" else 2.20


def _panel(fig, y, row, prefs, hits, unknown):
    status, sector, track = row["status"], row["sector"], row["track"]
    h = _panel_height(row)
    stripe = STATUS[status][0]
    _block(fig, .28, y, 10.64, h-.07, "#F2F6F8" if sector % 2 else "#FAFBFC", zorder=-1)
    _block(fig, .28, y, .055, h-.07, stripe)
    _block(fig, 3.05, y+.08, .012, h-.23, "#CCDAE3")
    _compass(fig, y+.49, sector)
    _label(fig, 1.33, y+.30, f"{sector_direction(sector)} · {30*(sector-1):03}°",
           15.5, bold=True, width=1.61)
    _label(fig, 1.33, y+.70, f"Вход {row['height']:g} м", 13.2, width=1.61)
    tally = f"До центра   {hits} / 20 высот" if status != "unknown" else f"Без оценки   {unknown} / 20 высот"
    _label(fig, .48, y+h-.31, tally, 12, SUB, width=2.44)
    _label(fig, DATA_X, y+.28, LABEL[status], 14.4, ACCENTS[status], bold=True,
           width=3.78 if row["km"] is not None else 7.48)
    _interval(fig, y+.28, row, prefs.radius)
    if status != "clear":
        primary, secondary = evidence_lines(row, prefs)
        _label(fig, DATA_X, y+.69, primary, 15, bold=True, width=7.53)
        _label(fig, DATA_X, y+1.06, secondary, 13.4, SUB, width=7.53)
    if track is not None:
        times = _clock(track)
        rollover = " (+1)" if times[-1].date() != times[0].date() else ""
        _label(fig, .48, y+1.13, f"В центре {track['height'][-1]:g} м", 14, bold=True, width=2.44)
        _label(fig, .48, y+1.51, f"{times[0]:%H:%M}–{times[-1]:%H:%M}{rollover}", 13, SUB, width=2.44)
        _profile(fig, y+h-1.70, track)


def _legend(fig, y):
    _label(fig, .28, y, "Облачность, %", 12.5, bold=True)
    bar = _axes(fig, .28, y+.22, 2.02, .17)
    bar.imshow(np.arange(101)[None, :], extent=(0, 100, 0, 1), aspect="auto", cmap=CLOUD)
    bar.set(yticks=[], xticks=[0, 50, 100])
    bar.tick_params(labelsize=10, length=0, colors=SUB)
    for edge in bar.spines.values():
        edge.set_color("#AEC0CA")
    for x, hatch, ink, label in ((2.74, "////", ICE, "Обледенение"), (5.65, '\\\\\\', "#A76700", "Болтанка"),
                                 (8.35, "...", SUB, "Пропуски")):
        _block(fig, x, y-.10, .33, .20, "#EFF3F5", edgecolor=ink, hatch=hatch, lw=.2)
        _label(fig, x+.46, y, label, 12.5)
    _block(fig, 2.74, y+.41, .33, .04, CEILING)
    _label(fig, 3.2, y+.43, "ВНГО до 5 км", 12)
    _label(fig, 5.65, y+.43, "×  ВНГО неизвестна", 12, SUB)
    _label(fig, .28, y+.90, "Тёмная линия — высота пути, жёлтые участки — в заданном диапазоне. Внизу — номера секторов.",
           12, width=10.6)


def _comparison(rows, name, subtitle, prefs):
    selected = [r for r in rows if r["selected"]]
    hits = Counter(r["sector"] for r in rows if r["status"] in ("clear", "yellow"))
    unknown = Counter(r["sector"] for r in rows if r["status"] == "unknown")
    profiles = any(row["track"] is not None for row in selected)
    stopped = any(row["status"] == "blocked" for row in selected)
    start = 3.47 if stopped else 2.79
    bottom = start + sum(_panel_height(r) for r in selected)
    fig = _header(bottom+(1.47 if profiles else .20), "Подлёт с 12 направлений", name, subtitle, prefs)
    _label(fig, RIGHT, .76, f"До центра   {sum(hits.values())} из {len(rows)}", 14,
           bold=True, align="right", width=2.6)
    _label(fig, .28, 1.55, "В каждом секторе показан один пример из 20 высот входа. В таблице он в рамке.", 13.5, width=10.6)
    guide = "Азимут от центра к точке входа   ·   Высота над землёй, м"
    _label(fig, .28, 1.92, guide + ("   ·   Время UTC" if profiles else "   ·   Для этих высот разрезов нет"),
           13, SUB, width=10.6)
    if stopped:
        _label(fig, .28, 2.28, "Если путь не найден, указана самая частая причина остановки на этом участке.",
               12.8, width=10.6)
        _label(fig, .28, 2.60, "Из отклонённых вариантов взят максимум по этому критерию, для температуры — минимум.",
               12.8, width=10.6)
    _block(fig, .28, start-.59, 10.64, .49, INK)
    _label(fig, .46, start-.35, "Сектор · откуда", 13, "white", bold=True)
    _label(fig, DATA_X, start-.35, "Результат и критерий", 13, "white", bold=True)
    _label(fig, RIGHT-.12, start-.35, "Расстояние до центра", 13, "white", bold=True, align="right")
    y = start
    for row in selected:
        _panel(fig, y, row, prefs, hits[row["sector"]], unknown[row["sector"]])
        y += _panel_height(row)
    if profiles:
        _legend(fig, bottom+.26)
    return _png(fig)


def render_matrix(rows, name, subtitle, prefs):
    """Rows are sector-major, ascending by input height, one selection per sector."""
    with LOCK:
        return _matrix(rows, name, subtitle, prefs), _comparison(rows, name, subtitle, prefs)
