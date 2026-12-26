"""Two static views of the timed connectivity grid, shared by both bots."""
from __future__ import annotations

from collections import Counter
import textwrap

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
import numpy as np

from approach_render import DPI, INK, LOCK, SUB, _png
from approach_time_render import (
    CEILING, CLOUD, HALO, ICE, _axes, _block, _clock, _edges, _hatched, _label, _trace,
)

STATUS = {
    "clear": ("#246785", "Без сигналов"),
    "yellow": ("#EEC05A", "Средний сигнал"),
    "blocked": ("#864166", "Разрыв"),
    "unknown": ("#A2AFBC", "Нет оценки"),
}
CODES = {
    "head": ("В", "Встречный ветер"), "cross": ("Б", "Боковой ветер"),
    "temp": ("Т", "Температура"), "ceiling": ("Н", "ВНГО"),
    "icing": ("Л", "Обледенение"), "turbulence": ("Бл", "Болтанка"),
    "cb": ("Cb", "Кучево-дождевые облака"), "thunder": ("Г", "Гроза"),
    "severe": ("ОЯ", "Опасное явление"), "showers": ("Лв", "Ливень"),
    "fog": ("Тм", "Туман"), "mist": ("Д", "Дымка"), "blizzard": ("М", "Метель"),
    "vertical": ("↕", "Набор / снижение"), "bounds": ("Гр", "Границы высот"),
    "finish": ("Ц", "Высота в центре"), "missing": ("?", "Нехватка данных"),
    "limit": ("Нп", "Нет подтверждения"),
}
WIDTH = 11.2
RIGHT = WIDTH - .28


def _header(height, title, name, subtitle, prefs):
    fig = Figure(figsize=(WIDTH, height), dpi=DPI, facecolor="white")
    FigureCanvasAgg(fig)
    _label(fig, .28, .34, title, 20, bold=True, width=6.9)
    _label(fig, RIGHT, .34, " ".join(name.split())[:42], 17, bold=True, width=3.4, align="right")
    _label(fig, .28, .76, subtitle, 12.5, SUB, width=8.2)
    _label(fig, RIGHT, .76, "Не для навигации", 12, "#A2420C", bold=True, align="right")
    finish = f"{prefs.finish:g} м" if prefs.finish else "авто"
    _label(fig, .28, 1.13, f"Радиус {prefs.radius:g} км    •    {prefs.speed:g} км/ч    •    Набор / снижение "
           f"{prefs.climb:g} / {prefs.descent:g} м/с    •    Высота в центре {finish}", 12, width=10.6)
    _label(fig, .28, height-.26, "Связность по модели не подтверждает возможность полёта.", 12, SUB)
    return fig


def _symbol(row):
    if row["status"] == "clear":
        return "✓"
    fallback = {"yellow": "≈", "blocked": "×", "unknown": "?"}
    return CODES.get(row["code"], (fallback[row["status"]],))[0]


def _matrix(rows, name, subtitle, prefs):
    # Only display codes actually used so a few common causes remain easy to find.
    used = [key for key in CODES if any(r["code"] == key and r["status"] != "clear" for r in rows)]
    lines = max(1, (len(used) + 2)//3)
    fig = _header(13.47+.365*lines, "Связность по высотам входа", name, subtitle, prefs)
    count = Counter(r["status"] for r in rows)
    for i, (key, (color, label)) in enumerate(STATUS.items()):
        x = (.28, 3.03, 6.47, 8.68)[i]
        _block(fig, x, 1.46, .23, .23, color)
        _label(fig, x+.33, 1.575, f"{label}  {count[key]}", 12.5, bold=True, width=(2.25, 2.95, 1.7, 2)[i])
    x0, y0, dx, dy = 1.05, 2.55, .82, .405
    _label(fig, .87, 2.01, "Вход", 11.5, SUB, align="right")
    _label(fig, .87, 2.33, "м", 12, SUB, align="right")
    for j, h in enumerate(range(5000, 0, -250)):
        _label(fig, .89, y0+(j+.5)*dy, str(h), 13, INK if h % 1000 == 0 else SUB,
               bold=h % 1000 == 0, align="right")
    bottom = y0 + 20*dy
    for i in range(12):
        x = x0+dx*i
        _label(fig, x+dx/2, 2.01, f"{i+1:02}", 15.5, bold=True, align="center")
        _label(fig, x+dx/2, 2.33, f"{i*30:03}°", 12.5, SUB, align="center")
        sector = rows[20*i:20*i+20]
        tally = Counter(r["status"] for r in sector)
        for row in sector:
            y = y0+(5000-row["height"])/250*dy
            color = STATUS[row["status"]][0]
            fg = "white" if row["status"] in ("blocked", "clear") else INK
            _block(fig, x+.009, y+.008, dx-.018, dy-.016, color)
            if row["selected"]:
                for pad, edge, lw in ((.022, INK, 2.1), (.049, "white", 1.45)):
                    _block(fig, x+pad, y+pad, dx-2*pad, dy-2*pad, "none", edgecolor=edge, lw=lw)
            _label(fig, x+dx/2, y+dy/2, _symbol(row), 13.8, fg, bold=True, align="center")
        _label(fig, x+dx/2, bottom+.24, str(tally["clear"]+tally["yellow"]),
               14.5, bold=True, align="center")
        offset = x+.024
        for key, (color, _) in STATUS.items():
            width = (dx-.048)*tally[key]/20
            if width:
                _block(fig, offset, bottom+.45, width, .14, color)
                offset += width
    _label(fig, .9, bottom+.24, "из 20", 11, SUB, align="right")
    _label(fig, .28, 11.57, "Под столбцом — число высот со связью и доли четырёх статусов.", 12.5)
    _label(fig, .28, 11.94, "В рамке — высота для сравнения. Высоты указаны над землёй.", 12.5)
    _label(fig, .28, 12.41, "Ведущая причина", 14, bold=True)
    _label(fig, RIGHT, 12.41, "✓  Без сигналов     ≈  Средний сигнал     ×  Разрыв", 11.5, SUB, align="right")
    for i, key in enumerate(used):
        code, label = CODES[key]
        x, y = .28+3.6*(i % 3), 12.84+.365*(i//3)
        _label(fig, x+.19, y, code, 13.5, STATUS["blocked"][0], bold=True, align="center")
        _label(fig, x+.51, y, label, 12.5, width=2.92)
    if not used:
        _label(fig, .28, 12.84, "Для этой выборки отдельные причины не указаны.", 12.5, SUB)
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


def _profile(fig, x, y, track):
    km = np.asarray(track["km"], dtype=float)
    xe, ze = _edges(km), _edges(np.arange(250, 5001, 250))
    ax = _axes(fig, x+.53, y+.48, 4.58, 1.46)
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
    transition = _sector_bar(fig, x+.53, y+1.955, 4.58, track, xe)
    for j in (0, len(km)//2, len(km)-1):
        pos = x+.53+4.58*(1-km[j]/km[0])
        align = "left" if j == 0 else "right" if j == len(km)-1 else "center"
        tick = transition if transition and align == "center" else f"{km[j]:g} км"
        _label(fig, pos, y+2.295, tick, 10.5, SUB, align=align, width=2.6)


def _panel(fig, x, y, row):
    color, label = STATUS[row["status"]]
    sector, track = row["sector"], row["track"]
    _block(fig, x, y+.02, .51, .36, color)
    fg = "white" if row["status"] in ("blocked", "clear") else INK
    _label(fig, x+.255, y+.20, f"{sector:02}", 13, fg, bold=True, align="center")
    _label(fig, x+.61, y+.20, f"{30*(sector-1):03}°", 12, bold=True)
    if track is not None:
        clock = _clock(track)
        h = track["height"]
        _label(fig, x+1.32, y+.20, f"{h[0]:g} → {h[-1]:g} м", 11.5, bold=True, width=1.86)
        rollover = " (+1)" if clock[-1].date() != clock[0].date() else ""
        _label(fig, x+5.11, y+.20, f"{clock[0]:%H:%M}–{clock[-1]:%H:%M}{rollover}",
               11.2, align="right", width=1.79)
        _profile(fig, x, y, track)
    else:
        _label(fig, x+1.32, y+.20, f"Вход {row['height']:g} м", 11.5, bold=True)
        _label(fig, x+5.11, y+.20, label, 12, SUB, bold=True, align="right")
        _block(fig, x, y+.48, 5.11, 1.94, "#F3F6F8")
        _block(fig, x, y+.48, .05, 1.94, color)
        km = row["km"]
        distance = f"Участок {km+10:g}–{km:g} км от центра" if km is not None else "Удаление неизвестно"
        _label(fig, x+.2, y+.87, distance, 13, bold=True)
        reason = row["reason"] or CODES.get(row["code"], ("", "Причина неизвестна"))[1]
        for i, text in enumerate(textwrap.wrap(reason, width=39, max_lines=3, placeholder="…")):
            _label(fig, x+.2, y+1.32+.33*i, text, 12.5, width=4.78)


def _comparison(rows, name, subtitle, prefs):
    selected = [r for r in rows if r["selected"]]
    profiles = any(row["track"] is not None for row in selected)
    fig = _header(19.63 if profiles else 18.33, "Разрезы по секторам входа", name, subtitle, prefs)
    detail = ("Высота над землёй, м   •   Время UTC   •   Полоса под разрезом — номер сектора" if profiles else
              "Для выбранных высот нет подтверждённых цепочек. Показаны причины и участки проверки.")
    _label(fig, .28, 1.54, detail, 12.2, width=10.6)
    for x, (color, label) in zip((.28, 3.05, 6.5, 8.65), STATUS.values()):
        _block(fig, x, 1.82, .21, .21, color)
        _label(fig, x+.31, 1.925, label, 12, bold=True)
    for i, row in enumerate(selected):
        _panel(fig, .28+5.49*(i % 2), 2.26+2.61*(i//2), row)
    if not profiles:
        return _png(fig)
    _label(fig, .28, 18.04, "Облачность, %", 11.5, bold=True)
    bar = _axes(fig, .28, 18.27, 2.02, .17)
    bar.imshow(np.arange(101)[None, :], extent=(0, 100, 0, 1), aspect="auto", cmap=CLOUD)
    bar.set(yticks=[], xticks=[0, 50, 100])
    bar.tick_params(labelsize=10, length=0, colors=SUB)
    for edge in bar.spines.values():
        edge.set_color("#AEC0CA")
    for x, hatch, ink, label in ((2.74, "////", ICE, "Обледенение"), (5.65, "\\\\\\", "#A76700", "Болтанка"),
                                 (8.35, "...", SUB, "Пропуски")):
        _block(fig, x, 17.94, .33, .20, "#EFF3F5", edgecolor=ink, hatch=hatch, lw=.2)
        _label(fig, x+.46, 18.04, label, 11.5)
    _block(fig, 2.74, 18.44, .33, .04, CEILING)
    _label(fig, 3.2, 18.46, "ВНГО до 5 км", 11.5)
    _label(fig, 5.65, 18.46, "×  ВНГО неизвестна", 11.5, SUB)
    _label(fig, .28, 18.97, "На линии жёлтым отмечены участки со средним сигналом.", 11.5)
    return _png(fig)


def render_matrix(rows, name, subtitle, prefs):
    """Rows are sector-major, ascending by input height, one selection per sector."""
    with LOCK:
        return _matrix(rows, name, subtitle, prefs), _comparison(rows, name, subtitle, prefs)
