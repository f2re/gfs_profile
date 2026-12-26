"""Two static views of the timed connectivity grid, shared by both bots."""
from __future__ import annotations

from collections import Counter
import textwrap

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
import numpy as np

from approach_matrix import CODES, cause_text, interval_code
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


def _header(height, title, name, subtitle, prefs):
    fig = Figure(figsize=(WIDTH, height), dpi=DPI, facecolor="white")
    FigureCanvasAgg(fig)
    _label(fig, .28, .34, title, 20, bold=True, width=6.9)
    _label(fig, RIGHT, .34, " ".join(name.split())[:42], 17, bold=True, width=3.4, align="right")
    _label(fig, .28, .76, subtitle, 12.5, SUB, width=8.2)
    finish = f"{prefs.finish:g} м" if prefs.finish else "авто"
    _label(fig, .28, 1.13, f"Радиус {prefs.radius:g} км    •    {prefs.speed:g} км/ч    •    Набор / снижение "
           f"{prefs.climb:g} / {prefs.descent:g} м/с    •    Высота в центре {finish}", 12, width=10.6)
    return fig


def _symbol(row):
    if row["status"] == "clear":
        return "✓"
    fallback = {"yellow": "≈", "blocked": "×", "unknown": "?"}
    return CODES.get(interval_code(row), (fallback[row["status"]],))[0]


def _matrix(rows, name, subtitle, prefs):
    used = [key for key in CODES if any(interval_code(r) == key and r["status"] != "clear" for r in rows)]
    count = Counter(r["status"] for r in rows)
    dy, dx, x0, y0 = .54, .82, 1.05, 3.46
    bottom = y0 + 20*dy
    fig = _header(bottom+1.48+.39*((len(used)+2)//3), "Путь до центра по высотам входа", name, subtitle, prefs)
    _label(fig, RIGHT, .76, f"До центра   {count['clear']+count['yellow']} из {len(rows)}",
           13, bold=True, align="right", width=2.35)
    _label(fig, .28, 1.58, "Путь найден", 13, bold=True)
    _label(fig, 6.43, 1.58, "Остановка или нет оценки", 13, bold=True)
    for x, width, (key, (color, label)) in zip((.28, 3.13, 6.43, 9.02), (2.46, 2.88, 2.23, 1.63), STATUS.items()):
        _block(fig, x, 1.81, .22, .22, color)
        _label(fig, x+.29, 1.92, f"{label}  {count[key]}", 12, bold=True, width=width)
    _label(fig, .28, 2.32, "Сливовый — где остановился расчёт. Жёлтый — первый участок в заданном диапазоне. Расстояние от центра, км.",
           12, width=10.6)
    _label(fig, .89, 2.87, "Вход", 11.5, SUB, align="right")
    _label(fig, .89, 3.21, "м", 12, SUB, align="right")
    for j, h in enumerate(range(5000, 0, -250)):
        _label(fig, .89, y0+(j+.5)*dy, str(h), 13, INK if h % 1000 == 0 else SUB,
               bold=h % 1000 == 0, align="right")
    for i in range(12):
        x = x0+dx*i
        _label(fig, x+dx/2, 2.87, f"{i+1:02}", 15.5, bold=True, align="center")
        _label(fig, x+dx/2, 3.21, f"{i*30:03}°", 12.5, SUB, align="center")
        sector = rows[20*i:20*i+20]
        for row in sector:
            y = y0+(5000-row["height"])/250*dy
            color = STATUS[row["status"]][0]
            fg = "white" if row["status"] in ("blocked", "clear") else INK
            _block(fig, x+.009, y+.008, dx-.018, dy-.016, color)
            if row["selected"]:
                for pad, edge, lw in ((.018, INK, 2.0), (.04, "white", 1.5)):
                    _block(fig, x+pad, y+pad, dx-2*pad, dy-2*pad, "none", edgecolor=edge, lw=lw)
            km = row["km"]
            _label(fig, x+dx/2, y+(.17 if km is not None else dy/2), _symbol(row),
                   12.2, fg, bold=True, align="center", width=.69)
            if km is not None:
                _label(fig, x+dx/2, y+.376, f"{km+10}–{km}", 10.6, fg, align="center", width=.70)
        total = sum(r["status"] in ("clear", "yellow") for r in sector)
        _label(fig, x+dx/2, bottom+.24, str(total), 14.5, bold=True, align="center")
    _label(fig, .9, bottom+.24, "из 20", 11, SUB, align="right")
    _label(fig, .28, bottom+.65, "Внизу — число высот с путём до центра. В рамке — пример на карте и разрезе.", 12.5)
    _label(fig, .28, bottom+1.05, "Высоты над землёй   ·   Столбцы — номер сектора и азимут от центра", 12, SUB)
    for i, key in enumerate(used):
        code, label = CODES[key]
        x, y = .28+3.6*(i % 3), bottom+1.5+.39*(i//3)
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


def _panel(fig, x, y, row, prefs):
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
        note = "Без срабатываний"
        if row["status"] == "yellow":
            km = row["km"]
            where = f" {km+10}–{km} км" if km is not None else ""
            note = f"Первый жёлтый участок{where} · {cause_text(row, prefs)}"
        _label(fig, x, y+2.61, note, 11.5, width=5.11, bold=True)
    else:
        _label(fig, x+1.32, y+.20, f"Вход {row['height']:g} м", 11.5, bold=True)
        _label(fig, x+5.11, y+.20, label, 12, SUB, bold=True, align="right")
        _block(fig, x, y+.48, 5.11, 2.29, "#F3F6F8")
        _block(fig, x, y+.48, .05, 2.29, color)
        km = row["km"]
        reason = cause_text(row, prefs)
        for i, text in enumerate(textwrap.wrap(reason, width=38, max_lines=3, placeholder="…")):
            _label(fig, x+.2, y+.87+.33*i, text, 13, bold=True, width=4.78)
        if row["status"] == "blocked" and ", " in row["reason"]:
            other = row["reason"].split(", ")[1:]
            for i, text in enumerate(textwrap.wrap("Также — " + ", ".join(other), width=45,
                                                   max_lines=2, placeholder="…")):
                _label(fig, x+.2, y+1.24+.28*i, text, 11, SUB, width=4.78)
        if km is None:
            return
        distance = f"Участок {km+10:g}–{km:g} км от центра"
        _label(fig, x+.2, y+1.86, distance, 12.4)
        # Mark only the failed interval. No track exists for these rows.
        _block(fig, x+.2, y+2.10, 4.71, .14, "#CDD9DF")
        scale = 4.71/prefs.radius
        _block(fig, x+.2+scale*(prefs.radius-km-10), y+2.10, 10*scale, .14, color)
        _label(fig, x+.2, y+2.48, f"Вход · {prefs.radius} км", 10.8, SUB)
        _label(fig, x+4.91, y+2.48, "Центр · 0 км", 10.8, SUB, align="right")


def _comparison(rows, name, subtitle, prefs):
    selected = [r for r in rows if r["selected"]]
    profiles = any(row["track"] is not None for row in selected)
    fig = _header(22.13 if profiles else 20.97, "Разрезы по секторам входа", name, subtitle, prefs)
    detail = ("Слева — вход, справа — центр   ·   Высота над землёй, м   ·   Время UTC   ·   Под графиком — сектор" if profiles else
              "Для этих высот разрезов нет. На шкале расстояний отмечен участок остановки или пропуск данных.")
    _label(fig, .28, 1.54, detail, 12.2, width=10.6)
    for x, (color, label) in zip((.28, 3.15, 6.50, 9.04), STATUS.values()):
        _block(fig, x, 1.82, .21, .21, color)
        _label(fig, x+.31, 1.925, label, 11.9, bold=True)
    for i, row in enumerate(selected):
        _panel(fig, .28+5.49*(i % 2), 2.26+3.10*(i//2), row, prefs)
    if not profiles:
        return _png(fig)
    _label(fig, .28, 21.0, "Облачность, %", 11.5, bold=True)
    bar = _axes(fig, .28, 21.23, 2.02, .17)
    bar.imshow(np.arange(101)[None, :], extent=(0, 100, 0, 1), aspect="auto", cmap=CLOUD)
    bar.set(yticks=[], xticks=[0, 50, 100])
    bar.tick_params(labelsize=10, length=0, colors=SUB)
    for edge in bar.spines.values():
        edge.set_color("#AEC0CA")
    for x, hatch, ink, label in ((2.74, "////", ICE, "Обледенение"), (5.65, "\\\\\\", "#A76700", "Болтанка"),
                                 (8.35, "...", SUB, "Пропуски")):
        _block(fig, x, 20.90, .33, .20, "#EFF3F5", edgecolor=ink, hatch=hatch, lw=.2)
        _label(fig, x+.46, 21.0, label, 11.5)
    _block(fig, 2.74, 21.40, .33, .04, CEILING)
    _label(fig, 3.2, 21.42, "ВНГО до 5 км", 11.5)
    _label(fig, 5.65, 21.42, "×  ВНГО неизвестна", 11.5, SUB)
    _label(fig, .28, 21.84, "Жёлтая линия — значение в заданном диапазоне. Для остановки указана самая частая причина.", 11.5)
    return _png(fig)


def render_matrix(rows, name, subtitle, prefs):
    """Rows are sector-major, ascending by input height, one selection per sector."""
    with LOCK:
        return _matrix(rows, name, subtitle, prefs), _comparison(rows, name, subtitle, prefs)
