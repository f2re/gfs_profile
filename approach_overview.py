"""One geographical overview of the selected GFS connectivity examples."""
from __future__ import annotations

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.patches import Circle

from approach_matrix_render import CODES, RIGHT, STATUS, WIDTH, _symbol
from approach_render import COLORS, DPI, INK, LOCK, SUB, _cities, _field, _interval, _png, _ray, _region
from approach_time_render import HALO, _axes, _block, _label, _trace


def _background(ax, cube):
    radius = int(cube.radii[-1])
    _field(ax, cube)
    ax.add_patch(Circle((0, 0), radius, fc="white", alpha=.47, zorder=4.2))
    ax.add_patch(Circle((0, 0), radius, fc="none", ec=SUB, lw=.85, zorder=7))
    for angle in range(15, 360, 30):
        ax.plot(*np.outer(_ray(angle), [0, radius]), lw=1.05, color="white", zorder=7)
    step = _interval(radius)
    for distance in range(step, radius, step):
        if distance > .91*radius:
            continue
        ax.add_patch(Circle((0, 0), distance, fill=False, ec=INK, alpha=.43,
                            lw=.75, ls=(0, (4, 4)), zorder=6))
    return step


def _markers(ax, rows, radius, project):
    avoid = [_ray(angle) for angle in range(15, 360, 30)]
    for row in rows:
        sector, track = row["sector"], row["track"]
        axis = 30*(sector-1)
        angle = track["azimuth"][0] if track is not None else axis
        ray = _ray(angle)
        color = STATUS[row["status"]][0]
        fg = "white" if row["status"] in ("blocked", "clear") else INK
        if track is not None:
            x, y = project(np.asarray(track["lon"]), np.asarray(track["lat"]))
            _trace(ax, x, y, track["severity"], ())
            avoid.extend(_ray(a) for a in np.unique(track["azimuth"][:-1:2]))
            ax.plot(x[0], y[0], "o", ms=9, color=color, mec="white", mew=1.45, zorder=17)
        else:
            ax.text(*(ray*radius*.98), _symbol(row), size=10, weight="bold", ha="center", va="center",
                    color=fg, bbox=dict(fc=color, ec="white", lw=1.1, boxstyle="circle,pad=.26"), zorder=18)
        label = f"{sector:02} · {axis:03}°\n{row['height']:g} м"
        ax.text(*(ray*radius*1.139), label, color=fg, weight="bold", ha="center", va="center",
                size=11.1, linespacing=1.32, zorder=17,
                bbox=dict(boxstyle="round,pad=.33", fc=color, ec="white", lw=1.25))
    ax.plot(0, 0, "o", ms=11, color=INK, mec="white", mew=2, zorder=19)
    ax.plot(0, 0, "o", ms=3, color="white", zorder=20)
    return avoid


def _legend(fig, y, causes, layers):
    for x, (key, text) in zip((.28, 3.21, 6.01, 8.9),
                              (("green", "Сильный сигнал"), ("yellow", "Средний сигнал"),
                               ("red", "Без срабатываний"), ("gray", "Нет оценки"))):
        _block(fig, x, y-.1, .21, .21, COLORS[key])
        _label(fig, x+.30, y, text, 11.5)
    _label(fig, .28, y+.36, "Штрихи — конвекция или ОЯП в столбе. Точки — неполные данные.", 11.5, SUB)
    for i, code in enumerate(causes):
        symbol, description = CODES[code]
        _label(fig, .28+(i % 3)*3.57, y+.74+.33*(i//3),
               f"{symbol}   {description}", 11.4, bold=True, width=3.36)
    footer = fig.get_figheight()-.24
    _label(fig, .28, footer, "Связность по модели не подтверждает возможность полёта.", 11.4, SUB)
    _label(fig, RIGHT, footer, "Основа Natural Earth" if layers else "Без фоновых слоёв",
           10, SUB, align="right")


def render_overview(cube, lat, lon, name, subtitle, prefs, rows):
    """Plot only the selected complete chains. No inferred line for a failed search."""
    selected = [r for r in rows if r["selected"]]
    absent = {r["code"] for r in selected if r["track"] is None}
    causes = [key for key in CODES if key in absent]
    with LOCK:
        fig = Figure(figsize=(WIDTH, 14.44+.33*((len(causes)+2)//3)), dpi=DPI, facecolor="white")
        FigureCanvasAgg(fig)
        _label(fig, .28, .34, "Связность по направлениям", 20, bold=True)
        _label(fig, RIGHT, .34, " ".join(name.split())[:42], 17, bold=True, width=4.05, align="right")
        _label(fig, .28, .76, subtitle, 12.5, SUB, width=8.2)
        _label(fig, RIGHT, .76, "Не для навигации", 12, "#A2420C", bold=True, align="right")
        _label(fig, .28, 1.14, "У края — сектор, азимут и высота входа над землёй.", 12.7, bold=True)
        _label(fig, RIGHT, 1.14, f"{prefs.radius:g} км    •    {prefs.speed:g} км/ч", 12.5, align="right")
        for x, (color, text) in zip((.28, 3.13, 6.5, 8.86), STATUS.values()):
            _block(fig, x, 1.41, .22, .22, color)
            _label(fig, x+.32, 1.52, text, 12.2, bold=True)
        ax = _axes(fig, .28, 1.81, 10.64, 10.64)
        radius = int(cube.radii[-1])
        bbox, project, layers = _region(ax, lat, (lon+180) % 360-180, radius)
        step = _background(ax, cube)
        avoid = _markers(ax, selected, radius, project)
        _cities(ax, bbox, project, radius, avoid)
        detail = ("На линии жёлтым отмечены участки со средним сигналом." if not absent else
                  "Жёлтый на линии — средний сигнал. Знак у края — причина отсутствия связи.")
        if all(r["track"] is None for r in selected):
            detail = "Нет подтверждённых цепочек. У края отмечены ведущие причины."
        _label(fig, .28, 12.73, detail, 11.7, width=8.52)
        _label(fig, RIGHT, 12.73, f"Кольца через {step} км", 11.7, SUB, align="right")
        _label(fig, .28, 13.14, f"Фон на старте   ·   {cube.heights[cube.selected]:g} м над землёй", 13, bold=True)
        _label(fig, RIGHT, 13.14, f"{lat:.4f}°   {lon:.4f}°", 11.7, SUB, align="right")
        _legend(fig, 13.5, causes, layers)
        return _png(fig)
