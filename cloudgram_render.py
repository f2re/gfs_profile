from __future__ import annotations

import tempfile
from pathlib import Path

from cloudgram_product import CloudgramCell, CloudgramData
from cloudgram_plot import (
    CloudgramRow,
    PRO_ROWS as LEGACY_PRO_ROWS,
    SIMPLE_ROWS,
    _draw_cloud_layers_cell,
    _draw_icon,
    _hour_lead_labels,
    _pro_cell,
    _set_icon_y_scale,
    _simple_cell,
)
from plot_style import METEO, add_footer, apply_meteo_rcparams, style_axis
from time_guides_plot import draw_utc_day_guides
from forecast_presentation import forecast_run_label, surface_phenomenon_label, missing_fields_label
from product_visual_style import interval_text
from route_data_quality import surface_data_quality, convection_data_quality


PRO_ROWS = tuple(
    CloudgramRow(
        row.key,
        "Потолок облаков" if row.key == "ceiling" else "Конвект.\nпотенциал" if row.key == "cb" else row.label,
        "м над землёй" if row.key == "ceiling" else row.unit,
    )
    for row in LEGACY_PRO_ROWS
)


def _audited_simple_cell(row: CloudgramRow, cell: CloudgramCell):
    if row.key == "wx_simple":
        return _pro_cell(CloudgramRow("phen", "", ""), cell)
    if row.key != "storm_simple":
        return _simple_cell(row, cell)
    if cell.phenomena in {"TSRA", "TSSN", "TS"}:
        return "#DC2626", "icon:storm_3", "#FFFFFF"
    if int(cell.cb_score) >= 2:
        return "#EEE5FF", "пот.", "#6D28D9"
    if int(cell.cb_score) == 1:
        return "#F6F2FF", "слаб.", "#7C3AED"
    return "#FFFFFF", "", METEO.axis_text


def _pro_footer(data: CloudgramData) -> str:
    missing = f" Нет полей: {missing_fields_label(data.missing_fields)}." if data.missing_fields else ""
    intervals = sorted({float(cell.precip_interval_hours) for cell in data.cells if cell.precip_interval_hours is not None})
    interval_text = "/".join(f"{value:g}" for value in intervals) + " ч" if intervals else "интервал"
    return (
        f"Модель GFS · осадки за {interval_text} до времени столбца · потолок: нет — отсутствует, — — нет данных\n"
        f"Конвекция 0–3 · риск 0–4; * — неполнота; ≈ — оценка по интенсивности.{missing}"
    )


def _simple_footer(data: CloudgramData) -> str:
    missing = f" · нет полей: {missing_fields_label(data.missing_fields)}" if data.missing_fields else ""
    return (
        "Модель GFS · облака: верх / середина / низ · осадки за указанный период до срока\n"
        f"«пот.» — конвективный потенциал; риск 0–4; * — неполнота; ≈ — оценка по интенсивности{missing}"
    )


def _write_grid(data: CloudgramData, rows, cell_func, *, title: str, footer: str, simple: bool) -> Path:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    apply_meteo_rcparams(plt)
    rows = tuple(rows) + (CloudgramRow("interval", "Период осадков", "ч до срока"),)
    n_cols = len(data.cells)
    n_rows = len(rows)
    fig_width = max(10.0, n_cols * (0.54 if not simple else 0.44))
    fig_height = 4.8 if simple else 7.0

    tmp = tempfile.NamedTemporaryFile(prefix="gfs_cloudgram", suffix=".png", delete=False)
    out_path = Path(tmp.name)
    tmp.close()
    fig = None
    try:
        fig, ax = plt.subplots(figsize=(fig_width, fig_height), facecolor=METEO.figure_bg)
        ax.set_facecolor(METEO.axes_bg)
        _set_icon_y_scale(ax, fig_width=fig_width, fig_height=fig_height, n_cols=n_cols, n_rows=n_rows)
        for y, row in enumerate(rows):
            for x, cell in enumerate(data.cells):
                if row.key == "cloud_layers":
                    _draw_cloud_layers_cell(ax, x, y, cell, Rectangle, simple=False)
                    continue
                if row.key == "cloud_simple":
                    _draw_cloud_layers_cell(ax, x, y, cell, Rectangle, simple=True)
                    continue
                if row.key == "interval":
                    facecolor, text, text_color = "#FFFFFF", interval_text(cell.precip_interval_hours), METEO.axis_text
                else:
                    facecolor, text, text_color = cell_func(row, cell)
                if row.key in {"precip", "interval"} and cell.precip_source == "instant_rate_estimate":
                    text = "≈" + text
                if row.key in {"hazard", "hazard_simple"}:
                    quality = surface_data_quality(cell)
                    text = str(cell.hazard_score) + ("" if quality["complete"] else "*") if quality["available"] else "н/д"
                if row.key == "cb":
                    quality = convection_data_quality(cell)
                    text = str(cell.cb_score) + ("" if quality["complete"] else "*") if quality["available"] else "н/д"
                line_width = 1.05 if row.key in {"hazard", "hazard_simple"} else 0.75
                ax.add_patch(Rectangle((x - 0.5, y - 0.5), 1, 1, facecolor=facecolor, edgecolor="#FFFFFF", linewidth=line_width))
                if text.startswith("icon:"):
                    _draw_icon(ax, text.split(":", 1)[1], x, y)
                elif text:
                    ax.text(x, y, text, ha="center", va="center", fontsize=10.0 if simple else 9.5, color=text_color, fontweight="bold")

        y_date = n_rows + (0.08 if simple else 0.22)
        draw_utc_day_guides(ax, data.cells, y_date, fontsize=9)
        if not simple:
            for y in (0.5, 2.5, 4.5):
                ax.axhline(y, color="#53687D", linewidth=1.05, alpha=0.72)
        ax.set_xlim(-0.5, n_cols - 0.5)
        ax.set_ylim(n_rows + (0.34 if simple else 0.58), -0.5)
        ax.set_xticks(range(n_cols))
        ax.set_xticklabels(_hour_lead_labels(data, sparse=n_cols > 60), rotation=0, fontsize=9)
        ax.set_yticks(range(n_rows))
        ax.set_yticklabels([f"{row.label}\n{row.unit}" if row.unit else row.label for row in rows], fontsize=10)
        ax.set_xlabel("Время прогноза UTC; +ч от расчёта · * у балла — неполные данные")
        ax.set_ylabel("Параметр")
        ax.set_title(title, fontsize=13, fontweight="bold", color=METEO.axis_text, pad=12)
        style_axis(ax, grid=False)
        ax.tick_params(which="both", length=0, labelsize=9)
        ax.title.set_fontsize(13)
        ax.xaxis.label.set_fontsize(10)
        ax.yaxis.label.set_fontsize(10)
        add_footer(fig, footer, y=0.014, fontsize=9)
        fig.tight_layout(rect=(0, 0.12 if simple else 0.10, 1, 1))
        fig.savefig(out_path, dpi=180, bbox_inches="tight")
    except Exception:
        out_path.unlink(missing_ok=True)
        raise
    finally:
        if fig is not None:
            plt.close(fig)
    return out_path


def _write_cloudgram_pro_png(data: CloudgramData) -> Path:
    title = (
        f"Облака и явления · подробно\n"
        f"{data.location_name or 'Точка'} · {forecast_run_label(data.run)} · +{data.leads[0]}…+{data.leads[-1]} ч\n"
        f"Точка {data.requested_lat:.2f}, {data.requested_lon:.2f} · узел {data.grid_lat:.2f}, {data.grid_lon:.2f}"
    )
    return _write_grid(data, PRO_ROWS, _pro_cell, title=title, footer=_pro_footer(data), simple=False)


def _write_cloudgram_simple_png(data: CloudgramData) -> Path:
    title = (
        f"Облака и явления · кратко\n"
        f"{data.location_name or 'Точка'} · {forecast_run_label(data.run)} · +{data.leads[0]}…+{data.leads[-1]} ч\n"
        f"Точка {data.requested_lat:.2f}, {data.requested_lon:.2f} · узел {data.grid_lat:.2f}, {data.grid_lon:.2f}"
    )
    return _write_grid(data, SIMPLE_ROWS, _audited_simple_cell, title=title, footer=_simple_footer(data), simple=True)


def write_cloudgram_png(data: CloudgramData, mode: str = "pro") -> Path:
    from cloudgram_mobile import MOBILE_MAX_COLUMNS, render_mobile_cloudgram
    if 1 <= len(data.cells) <= MOBILE_MAX_COLUMNS:
        return render_mobile_cloudgram(data, simple=mode=="simple")
    if mode == "simple":
        return _write_cloudgram_simple_png(data)
    return _write_cloudgram_pro_png(data)
