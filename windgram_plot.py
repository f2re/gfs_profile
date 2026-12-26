from __future__ import annotations

import math
import tempfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from plot_style import (
    METEO,
    add_footer,
    apply_meteo_rcparams,
    humidity_cmap_and_norm,
    style_axis,
    temperature_cmap_and_norm,
    value_text_color,
    wind_speed_cmap_and_norm,
)
from time_guides_plot import draw_utc_day_guides
from windgram_product import WindgramData, normalize_windgram_param, windgram_matrices
from wind_visual import (add_direction_symbol, wind_speed_label, wind_palette, contrasting_ink, wind_flow_unit, draw_wind_scale)
from product_visual_style import PAPER, INK, MUTED, MISSING, DIVIDER, GROUND, GROUND_TINT
from time_blocks import utc_day_blocks
from forecast_presentation import forecast_run_label

PARAM_TITLES = {
    "wind": "скорость ветра V",
    "temp": "температура T",
    "rh": "относительная влажность RH",
}
PARAM_COLORBAR_LABELS = {
    "wind": "Скорость ветра V, м/с",
    "temp": "Температура T, °C",
    "rh": "Относительная влажность RH, %",
}
PARAM_FOOTERS = {
    "wind": "скорость ветра, м/с",
    "temp": "температура, °C",
    "rh": "влажность, %",
}


@dataclass(frozen=True)
class _LeadGuideItem:
    valid_time_utc: datetime


def _safe_suffix(data: WindgramData, param: str) -> str:
    suffix = f"_{param}_{data.run.date}_{data.run.cycle}_f{data.leads[0]:03d}_to_f{data.leads[-1]:03d}_{data.grid_lat:.3f}_{data.grid_lon:.3f}.png"
    return suffix.replace("-", "m").replace(" ", "_")


def _flow_arrow_components(wind_dir_deg: float) -> tuple[float, float]:
    """Return screen-oriented unit vector for where the wind flows.

    wind_dir_deg is meteorological FROM direction. The arrow shows TO direction.
    In the rendered axis y is inverted, so north/up is negative data-y.
    """

    to_dir = (wind_dir_deg + 180.0) % 360.0
    radians = math.radians(to_dir)
    dx = math.sin(radians)
    dy = -math.cos(radians)
    return dx, dy


def _mean_height_km(values: list[float]) -> float | None:
    finite = np.asarray([value for value in values if value is not None and np.isfinite(value)], dtype=float)
    if finite.size == 0:
        return None
    return float(np.nanmean(finite) / 1000.0)


def _height_labels_by_level(data: WindgramData) -> dict[int, str]:
    """Return labels with mean GFS geopotential height MSL by pressure level."""

    heights: dict[int, list[float]] = defaultdict(list)
    for cell in data.cells:
        if cell.height_m is not None and np.isfinite(cell.height_m):
            heights[cell.pressure_hpa].append(float(cell.height_m))

    labels: dict[int, str] = {}
    for level in data.levels_hpa:
        mean_km = _mean_height_km(heights.get(level) or [])
        if mean_km is None:
            labels[level] = f"{level}\nZgср —"
        else:
            labels[level] = f"{level}\nZgср {mean_km:.1f} км"
    return labels


def _lead_guide_items(data: WindgramData) -> list[_LeadGuideItem]:
    """Return one UTC-guide item per lead column."""

    lead_times: dict[int, datetime] = {}
    for cell in data.cells:
        lead_times.setdefault(int(cell.lead_hour), cell.valid_time_utc)
    return [_LeadGuideItem(lead_times[lead]) for lead in data.leads if lead in lead_times]


def _x_tick_labels(data: WindgramData) -> list[str]:
    labels: list[str] = []
    dense = len(data.leads) > 25
    for lead in data.leads:
        if dense:
            labels.append(f"+{lead}")
        else:
            valid = data.run.run_datetime_utc + timedelta(hours=lead)
            labels.append(f"+{lead}\n{valid:%HZ}")
    return labels


def _format_cell_value(value: float, param: str) -> str:
    return f"{value:.0f}"


def _annotate_cell(ax, x: int, y: int, value: float, wind_dir: float, n_leads: int, param: str, *, wind_speed=None, background=None) -> None:
    color = contrasting_ink(background) if background is not None else value_text_color(value, param=param)
    label = wind_speed_label(value) if param=="wind" else _format_cell_value(value,param)
    fontsize=12 if n_leads<=8 else 10 if n_leads<=25 else 9
    ax.text(x,y+.22,label,ha="center",va="center",fontsize=fontsize,color=color,fontweight="bold")
    speed=value if param=="wind" else wind_speed
    add_direction_symbol(ax,x,y-.24,speed,wind_dir,size=18 if n_leads<=8 else 14 if n_leads<=25 else 12,color=color)


def _param_matrix_and_style(data: WindgramData, param: str):
    speed, direction, _, _, temperature, humidity = windgram_matrices(data)
    if param == "temp":
        cmap, norm = temperature_cmap_and_norm()
        return temperature, direction, cmap, norm
    if param == "rh":
        cmap, norm = humidity_cmap_and_norm()
        return humidity, direction, cmap, norm
    cmap, norm = wind_palette()
    return speed, direction, cmap, norm


def _ground_cells(data: WindgramData) -> set[tuple[int, int]]:
    """Never infer terrain from missing values or a pressure threshold."""
    return {
        (cell.pressure_hpa, cell.lead_hour)
        for cell in data.cells if getattr(cell, "level_status", None) == "below_ground"
    }


def _draw_empty_cell(ax, x, y, *, ground: bool, mobile: bool) -> None:
    from matplotlib.patches import Rectangle
    width, height = (.96, .92) if mobile else (1., 1.)
    ax.add_patch(Rectangle(
        (x - width / 2, y - height / 2), width, height,
        facecolor=GROUND_TINT if ground else MISSING, edgecolor=PAPER, lw=.6,
    ))
    ax.text(
        x, y, "×" if ground else "—", ha="center", va="center",
        fontsize=14 if mobile else 11, weight="bold", color=GROUND if ground else MUTED,
    )


def _draw_status_key(fig, *, has_ground: bool, mobile: bool) -> None:
    y = .114 if mobile else .071
    size = 10.8 if mobile else 10
    # The ground label is longer than the missing-data label. Centre the pair.
    split = .5 + .9 / fig.get_figwidth()
    missing_x = .045 if mobile else .5
    if has_ground:
        missing_x = .70 if mobile else split + .01
        fig.text(
            .045 if mobile else split - .01, y, "×  Земля · уровень ниже поверхности",
            ha="left" if mobile else "right", va="center", fontsize=size,
            weight="bold", color=GROUND, bbox=dict(fc=GROUND_TINT, ec="none", pad=3),
        )
    fig.text(
        missing_x, y, "—  нет данных", ha="left" if mobile or has_ground else "center",
        va="center", fontsize=size, weight="bold", color=MUTED,
        bbox=dict(fc=MISSING, ec="none", pad=3),
    )


def _write_short_windgram(data, selected_param):
    """Phone-first pressure grid; all source levels and leads retained."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    apply_meteo_rcparams(plt)
    values,directions,cmap,norm=_param_matrix_and_style(data,selected_param)
    speed=windgram_matrices(data)[0]
    levels=list(reversed(data.levels_hpa))
    ground_cells = _ground_cells(data)
    height_labels=_height_labels_by_level(data)
    n=len(data.leads); nr=len(levels)
    fig=plt.figure(figsize=(5.8,max(7.4,2.0+nr*.52)),dpi=200,facecolor=PAPER)
    f=tempfile.NamedTemporaryFile(prefix="gfs_windgram_mobile_",suffix=_safe_suffix(data,selected_param),delete=False)
    path=Path(f.name); f.close()
    try:
        heading={"wind":"ВЕТЕР","temp":"ТЕМПЕРАТУРА","rh":"ВЛАЖНОСТЬ"}[selected_param]
        fig.text(.045,.978,heading+" ПО УРОВНЯМ",fontsize=13,weight="bold",color=MUTED,va="top")
        if selected_param=="wind":
            scale_ax=fig.add_axes([.55,.957,.42,.021]); scale_ax.set_axis_off()
            draw_wind_scale(scale_ax,start=0.,end=1.,bottom=.03,height=.24,label_y=.32)
        place=data.location_name or f"Точка {data.requested_lat:.2f}°, {data.requested_lon:.2f}°"
        fig.text(.045,.943,place[:42],fontsize=18,weight="bold",color=INK,va="top")
        first=data.run.run_datetime_utc+timedelta(hours=data.leads[0])
        last=data.run.run_datetime_utc+timedelta(hours=data.leads[-1])
        fig.text(.045,.912,f"Прогноз: {first:%d.%m %H:%M} — {last:%d.%m %H:%M} UTC",fontsize=11.2,color=INK,va="top")
        fig.text(.045,.886,forecast_run_label(data.run,model=data.model_label),fontsize=10.2,color=MUTED,va="top")
        fig.text(.045,.861,f"+{data.leads[0]}…+{data.leads[-1]} ч от расчёта · узел {data.grid_lat:.2f}°, {data.grid_lon:.2f}°",fontsize=10.2,color=MUTED,va="top")
        ax=fig.add_axes([.229,.142,.743,.671])
        ax.set_xlim(-.5,n-.5);ax.set_ylim(nr-.5,-1.70);ax.set_axis_off()
        for day,start,end in utc_day_blocks(_lead_guide_items(data)):
            ax.text((start+end)/2,-1.46,day,ha="center",va="center",fontsize=12,weight="bold",color=INK)
            if start: ax.plot([start-.5,start-.5],[-1.68,nr-.5],color=DIVIDER,lw=1.2,zorder=5)
        for x,lead in enumerate(data.leads):
            valid=data.run.run_datetime_utc+timedelta(hours=lead)
            ax.text(x,-.96,valid.strftime("%H:%M"),ha="center",va="center",fontsize=12.4,weight="bold",color=INK)
            ax.text(x,-.64,f"+{lead} ч",ha="center",va="center",fontsize=10.1,color=MUTED)
        ax.text(-.59,-1.03,"гПа",ha="right",va="center",fontsize=11.2,color=INK,weight="bold")
        ax.text(-.59,-.65,"Zgср, км",ha="right",va="center",fontsize=10.2,color=MUTED)
        for y,p in enumerate(levels):
            src=nr-1-y
            # Original mean MSL height, not a terrain-relative coordinate.
            zlabel=height_labels[p].split("\n")[-1].replace("Zgср ","").replace(" км","")
            ax.text(-.59,y-.17,str(p),ha="right",va="center",fontsize=12.0,color=INK,weight="bold")
            ax.text(-.59,y+.20,zlabel,ha="right",va="center",fontsize=10.2,color=MUTED)
            for x,lead in enumerate(data.leads):
                value=values[src,x]
                ground = (p, lead) in ground_cells
                if ground or not np.isfinite(value):
                    _draw_empty_cell(ax, x, y, ground=ground, mobile=True)
                    continue
                bg=cmap(norm(value))
                ax.add_patch(Rectangle((x-.48,y-.46),.96,.92,facecolor=bg,edgecolor=PAPER,lw=.6))
                ink=contrasting_ink(bg)
                number=wind_speed_label(value) if selected_param=="wind" else _format_cell_value(value,selected_param)
                ax.text(x,y+.24,number,ha="center",va="center",fontsize=13.7,color=ink,weight="bold")
                add_direction_symbol(ax,x,y-.22,speed[src,x],directions[src,x],size=13.5,color=ink)
        _draw_status_key(fig, has_ground=bool(ground_cells), mobile=True)
        fig.text(.045,.078,f"Число — {PARAM_FOOTERS[selected_param]} · стрелка — куда дует ветер",fontsize=10.6,color=INK)
        fig.text(.045,.052,"Север ↑ · ○ штиль · ? направление неизвестно",fontsize=10.6,color=INK)
        fig.text(.045,.021,"Zgср — средняя высота над морем · МСК = UTC + 3 ч",fontsize=10.2,color=MUTED)
        fig.savefig(path,dpi=200,facecolor=PAPER)
        return path
    except Exception:
        path.unlink(missing_ok=True)
        raise
    finally:
        plt.close(fig)


def write_windgram_png(data: WindgramData, param: str | None = None) -> Path:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    selected_param = normalize_windgram_param(param or data.param)
    if 1<=len(data.leads)<=6 and len(data.levels_hpa)<=20:
        return _write_short_windgram(data,selected_param)
    apply_meteo_rcparams(plt)

    value_matrix, direction, cmap, norm = _param_matrix_and_style(data, selected_param)

    levels_top_down = list(reversed(data.levels_hpa))
    height_labels = _height_labels_by_level(data)
    value_plot = value_matrix[::-1, :]
    direction_plot = direction[::-1, :]
    speed_plot = windgram_matrices(data)[0][::-1, :]
    n_levels, n_leads = value_plot.shape
    ground_cells = _ground_cells(data)

    cell_width = 0.64 if n_leads <= 25 else 0.43
    fig_width = max(7.8 if n_leads <= 8 else 12.0, n_leads * cell_width)
    fig_height = max(8.5, n_levels * 0.63)

    tmp = tempfile.NamedTemporaryFile(prefix="gfs_windgram", suffix=_safe_suffix(data, selected_param), delete=False)
    out_path = Path(tmp.name)
    tmp.close()

    fig = None
    try:
        fig, ax = plt.subplots(figsize=(fig_width, fig_height), facecolor=METEO.figure_bg)
        image = ax.imshow(value_plot, cmap=cmap, norm=norm, aspect="auto", origin="upper", interpolation="nearest")

        ax.set_xticks(range(n_leads))
        ax.set_xticklabels(_x_tick_labels(data), rotation=90 if n_leads > 25 else 0, fontsize=9)
        ax.set_yticks(range(n_levels))
        ax.set_yticklabels([height_labels[level] for level in levels_top_down], fontsize=9.5)
        ax.set_xlabel("Срок прогноза и UTC-время")
        ax.set_ylabel("Давление, гПа / средняя высота над морем, км")
        ax.set_title(
            f"{data.location_name or 'Точка'} · {PARAM_TITLES[selected_param]} по уровням\n"
            f"{forecast_run_label(data.run,model=data.model_label)} · "
            f"+{data.leads[0]}…+{data.leads[-1]} ч от расчёта · узел {data.grid_lat:.2f}, {data.grid_lon:.2f}",
            fontsize=10.5,
            fontweight="bold",
            color=METEO.axis_text,
            pad=12,
        )

        style_axis(ax, grid=False)
        ax.tick_params(labelsize=9)
        ax.title.set_fontsize(13)
        ax.xaxis.label.set_fontsize(10)
        ax.yaxis.label.set_fontsize(10)
        draw_utc_day_guides(ax, _lead_guide_items(data), -0.86, fontsize=9)
        ax.set_xticks([x - 0.5 for x in range(1, n_leads)], minor=True)
        ax.set_yticks([y - 0.5 for y in range(1, n_levels)], minor=True)
        ax.grid(which="minor", linewidth=0.65, color="#FFFFFF", alpha=0.92)
        ax.tick_params(which="minor", bottom=False, left=False)

        for y in range(n_levels):
            for x in range(n_leads):
                value = value_plot[y, x]
                wind_dir = direction_plot[y, x]
                ground = (levels_top_down[y], data.leads[x]) in ground_cells
                if ground or not math.isfinite(value):
                    _draw_empty_cell(ax, x, y, ground=ground, mobile=False)
                    continue
                _annotate_cell(ax,x,y,float(value),float(wind_dir),n_leads,selected_param,
                               wind_speed=speed_plot[y,x],background=cmap(norm(value)))

        ax.set_xlim(-0.5, n_leads - 0.5)
        ax.set_ylim(n_levels - 0.5, -1.15)
        colorbar = fig.colorbar(image, ax=ax, pad=0.012, fraction=0.032)
        colorbar.set_label(PARAM_COLORBAR_LABELS[selected_param], color=METEO.axis_text)
        if selected_param=="wind":
            colorbar.set_ticks([0,5,10,15,20,30])
        colorbar.ax.tick_params(labelsize=9.5, colors=METEO.axis_text)
        colorbar.outline.set_edgecolor(METEO.spine)
        colorbar.outline.set_linewidth(0.8)

        _draw_status_key(fig, has_ground=bool(ground_cells), mobile=False)
        add_footer(
            fig,
            ("GFS data" if data.model_label.startswith("GFS") else data.model_label)
            + f" · Цвет и число — {PARAM_FOOTERS[selected_param]} · стрелка — куда дует ветер"
            + "\nСевер ↑ · ○ штиль · ? направление неизвестно · Zgср — средняя высота над морем",
            y=0.012,
        )
        fig.tight_layout(rect=(0, 0.10, 1, 1))
        fig.savefig(out_path, dpi=180, bbox_inches="tight")
    except Exception:
        out_path.unlink(missing_ok=True)
        raise
    finally:
        if fig is not None:
            plt.close(fig)
    return out_path
