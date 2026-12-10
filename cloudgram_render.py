"""One labelled cloudgram layout, with aligned blocks for longer forecasts."""
from __future__ import annotations

import math
import tempfile
import textwrap
from pathlib import Path

from cloudgram_mobile import CLOUD_LAYERS, MOBILE_MAX_COLUMNS, mobile_cell, mobile_rows
from forecast_presentation import forecast_run_label, missing_fields_label
from plot_style import apply_meteo_rcparams, CLOUD_COVER_COLORS
from product_visual_style import (
    PAPER, INK, MUTED, GROUND, GROUND_TINT, RISK_TINTS,
    VIS_CRITICAL, VIS_REDUCED, VISIBILITY_KEY, CEILING_KEY, finite,
)
from time_blocks import utc_day_blocks
from wind_visual import contrasting_ink

WIDE_RENDER_VERSION = "cloudgram_wide_ru_v3"
LEFT = 105
MARGIN = 15
LAYERS = {key: (name, km, pressure) for key, name, km, pressure in CLOUD_LAYERS}
RISK_NAMES = ("нет сигнала", "слабый", "средний", "высокий", "гроза")


def _blocks(cells):
    """Bound the aspect ratio without dropping any leads or splitting cells."""
    n = len(cells)
    count = 1 if n <= MOBILE_MAX_COLUMNS else 2 if n <= 12 else 3 if n <= 30 else 4 if n <= 64 else 5
    return [cells[i*n//count:(i+1)*n//count] for i in range(count)]


def _layout(data, simple):
    rows = []
    for key, name in mobile_rows(data, simple):
        if key == "layers":
            rows.extend((k, label) for k, label, *_ in CLOUD_LAYERS)
        else:
            rows.append((key, name))
    heights = {"hazard": 25, "phen": 47, "vis": 26, "ceiling": 29,
               "interval": 23, "precip": 29, "cb": 27, "total": 26}
    averages = {k for cell in data.cells for k, _ in getattr(cell, "cloud_averages", ())}
    for key in LAYERS:
        heights[key] = 33 if simple else 44
    return [(k, name, max(heights[k], 33 if k in averages else 0)) for k, name in rows]


def _notes(data):
    notes = [
        "Явления — по осадкам за период и условиям на срок.",
        "Осадки — за указанные часы до времени столбца.",
        "«Нет» — потолка нет, но облака возможны.",
        "Прочерк и н/д — нет данных. * — оценка неполная.",
        "Риск и конвекция — баллы, а не вероятность в процентах.",
    ]
    if any(c.precip_source == "instant_rate_estimate" for c in data.cells):
        notes[1] = "≈ Осадки оценены по интенсивности за указанные часы."
    if any(getattr(c, "cloud_averages", ()) for c in data.cells):
        notes.extend(["«ср.» — среднее за период, «ср. н/д» — период неизвестен.",
                      "Для средних границы ярусов могут отличаться."])
    if data.missing_fields:
        notes.extend(textwrap.wrap("Пропуски в полях — " + missing_fields_label(data.missing_fields),
                                   width=57, break_long_words=False))
    return notes


def _ground_label(cells):
    elevations = [getattr(c, "surface_elevation_gpm", None) for c in cells]
    if all(finite(value) for value in elevations) and max(elevations) - min(elevations) < 1:
        return f"Рельеф модели · {elevations[0]:.0f} гп.м над уровнем моря"
    return "Поверхность модели · отсюда измеряют потолок"


def _paint_block(ax, cells, rows, simple, width, top):
    """Coordinates and font sizes are points, independent of PNG resolution."""
    from matplotlib.patches import Rectangle

    def box(x, y, w, h, color):
        ax.add_patch(Rectangle((x, y), w, h, facecolor=color, edgecolor="none"))

    def label(x, y, s, size=11, color=INK, weight="normal", align="left"):
        return ax.text(x, y, s, fontsize=size, ha=align, va="center", linespacing=1.06,
                       color=color, weight=weight)

    right = width - MARGIN
    cols = len(cells)
    step = (right - LEFT) / cols
    y = top
    label(MARGIN, y + 12, "Прогноз", 11.5, INK, "bold")
    label(MARGIN, y + 31, "Время UTC", 10.3, MUTED)
    label(MARGIN, y + 45, "От расчёта", 10, MUTED)
    for day, start, end in utc_day_blocks(cells):
        x0 = LEFT + step*start
        box(x0+1, y+1, (end-start+1)*step-2, 19, "#DFEBF4")
        label(x0+(end-start+1)*step/2, y+10.5, day, 11.2, INK, "bold", "center")
    for j, c in enumerate(cells):
        x = LEFT + step*(j+.5)
        label(x, y+31, c.valid_time_utc.strftime("%H:%M"), 11.4, INK, "bold", "center")
        label(x, y+45, f"+{c.lead_hour} ч", 10, MUTED, align="center")
    y += 55
    for key, name, h in rows:
        if key == "total":
            y += 7
            label(MARGIN, y+10, "Облачность, %", 13, INK, "bold")
            for i, color in enumerate(CLOUD_COVER_COLORS):
                box(right-212+i*10, y+5, 10, 10, color)
            label(right, y+10, "Темнее — больше облаков", 10.1, MUTED, align="right")
            y += 23
            label(MARGIN, y+6, "Ярусы могут перекрываться. Проценты не складывают.", 10.5, INK)
            if any(finite(getattr(c, k+"_cloud_pct", None)) and
                   k not in dict(getattr(c, "cloud_averages", ())) for c in cells for k in LAYERS):
                label(MARGIN, y+21, "Высоты ярусов указаны примерно, от уровня моря.", 10.5, MUTED)
            else:
                label(MARGIN, y+21, "Высоты ярусов на этот срок не указаны.", 10.5, MUTED)
            y += 33
        if key in LAYERS:
            title, km, pressure = LAYERS[key]
            has_instant = any(finite(getattr(c, key+"_cloud_pct", None)) and
                              key not in dict(getattr(c, "cloud_averages", ())) for c in cells)
            if not has_instant:
                label(MARGIN, y+h/2, title, 11.3, INK, "bold")
            else:
                label(MARGIN, y+h/2-(7 if simple else 12), title, 11.3, INK, "bold")
                label(MARGIN, y+h/2+(6 if simple else 1), km, 10.5, MUTED)
                if not simple:
                    label(MARGIN, y+h/2+13, pressure, 9.6, MUTED)
        elif key in {"ceiling", "cb"}:
            label(MARGIN, y+h/2-6, name, 10.9, INK, "bold")
            label(MARGIN, y+h/2+6, "над землёй" if key == "ceiling" else "баллы 0–3", 10.1, MUTED)
        else:
            label(MARGIN, y+h/2, name, 10.6 if key in ("vis", "precip") else 11.4,
                  INK, "bold" if key in ("hazard", "total") else "normal")
        for j, cell in enumerate(cells):
            x = LEFT + j*step
            bg, text = mobile_cell(key, cell, simple)
            box(x+1, y+1, step-2, h-2, bg)
            font = 12.5 if key in ("hazard", "vis", "ceiling", "total") else 12.0
            if key == "phen":
                font = min(10.4, (step-4)/5.35)
                if text.startswith("≈ "):
                    if text.startswith("≈ переохла-"):
                        text = text.replace("≈ ", "≈\n", 1)
                        font = min(font, 8.8)
            elif "\n" in text:
                font = min(10.4, (step-4)/4.4)
            elif len(text) >= 5:
                font = min(font, (step-4)/(len(text)*.72))
            label(x+step/2, y+h/2, text, font, contrasting_ink(bg),
                  "bold" if key in ("hazard", "vis", "ceiling", "total") else "normal", "center")
        y += h
        if key == "hazard":
            # Five swatches use exactly the same colours as the five scores.
            w = (right-MARGIN)/5
            for i, title in enumerate(RISK_NAMES):
                x = MARGIN+i*w+(10 if i else 0)
                box(x, y+3, 14, 14, RISK_TINTS[i])
                label(x+7, y+10, str(i), 10, INK, "bold", "center")
                label(x+17, y+10, title, 9.4, MUTED)
            y += 22
        if key == "ceiling":
            label(MARGIN, y+12, "Что означает цвет ячейки", 10.5, MUTED, "bold")
            y += 18
            w = (right-LEFT)/2
            for i, (param, red, amber) in enumerate((
                ("Видимость", *VISIBILITY_KEY),
                ("Потолок", *CEILING_KEY),
            )):
                row_y = y+5+i*20
                label(MARGIN, row_y+9, param, 10.5, INK, "bold")
                for j, (s, color) in enumerate(((red, VIS_CRITICAL), (amber, VIS_REDUCED))):
                    box(LEFT+j*w+1, row_y, w-2, 18, color)
                    label(LEFT+(j+.5)*w, row_y+9, s, 10.5, INK, "bold", "center")
            y += 49
    box(MARGIN, y+1, right-MARGIN, 22, GROUND_TINT)
    box(MARGIN, y+1, right-MARGIN, 1.6, GROUND)
    label(MARGIN+6, y+12, "Земля", 11, GROUND, "bold")
    label(LEFT+3, y+12, _ground_label(cells), 10.2, GROUND)
    return y+23


def render_cloudgram(data, *, simple=False):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    if not data.cells:
        raise ValueError("Нет сроков для облачной диаграммы")
    apply_meteo_rcparams(plt)
    blocks = _blocks(data.cells)
    rows = _layout(data, simple)
    notes = _notes(data)
    width = max(5.8*72, LEFT+MARGIN+max(map(len, blocks))*49.6)
    block_h = sum(h for _, _, h in rows) + 55 + 63 + 22 + 67 + 23
    body_top = 116
    height = body_top + (block_h+16)*len(blocks) + len(notes)*15 + 26
    dpi = min(200, int(9700*72/(width+height)))
    fig = plt.figure(figsize=(width/72, height/72), dpi=dpi, facecolor=PAPER)
    with tempfile.NamedTemporaryFile(prefix="gfs_cloudgram_", suffix=".png", delete=False) as f:
        out = Path(f.name)
    try:
        ax = fig.add_axes([0, 0, 1, 1])
        ax.set(xlim=(0, width), ylim=(height, 0))
        ax.set_axis_off()
        def line(y, text, size, color=INK, weight="normal", right=False):
            ax.text(width-MARGIN if right else MARGIN, y, text, va="center",
                    ha="right" if right else "left", fontsize=size, color=color, weight=weight)
        line(17, "ОБЛАКА И ЯВЛЕНИЯ", 12, MUTED, "bold")
        line(17, "КРАТКО" if simple else "ПОДРОБНО", 10.8, MUTED, "bold", True)
        place = data.location_name or f"Точка {data.requested_lat:.2f}°, {data.requested_lon:.2f}°"
        line(41, place if len(place)<=29 else place[:28]+"…", 18.0, INK, "bold")
        start, end = data.cells[0].valid_time_utc, data.cells[-1].valid_time_utc
        period = f"{start:%d.%m %H:%M}" + (f" — {end:%d.%m %H:%M}" if end!=start else "")
        line(64, f"Прогноз на {period} UTC", 12.0, INK, "bold")
        line(84, forecast_run_label(data.run), 10.8, MUTED)
        line(101, f"Точка {data.requested_lat:.2f}°, {data.requested_lon:.2f}° → "
                  f"узел GFS {data.grid_lat:.2f}°, {data.grid_lon:.2f}°", 10.6, MUTED)
        top = body_top
        for cells in blocks:
            top = _paint_block(ax, cells, rows, simple, width, top) + 16
        for note in notes:
            line(top+3, note, 10.2)
            top += 15
        line(top+6, "Модель GFS  ·  МСК = UTC + 3 ч  ·  Подробнее в /help", 10.2, MUTED)
        fig.savefig(out, dpi=dpi, facecolor=PAPER)
        return out
    except Exception:
        out.unlink(missing_ok=True)
        raise
    finally:
        plt.close(fig)


def write_cloudgram_png(data, mode="pro"):
    return render_cloudgram(data, simple=mode == "simple")
