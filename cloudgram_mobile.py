"""Compact short-range cloudgram. Use the existing diagnostics and source units."""
from __future__ import annotations

import tempfile
from pathlib import Path

from cloudgram_plot import CloudgramRow, _pro_cell, _cloud_band_color
from ceiling_status import surface_ceiling
from plot_style import apply_meteo_rcparams
from product_visual_style import PAPER, INK, MUTED, MISSING, DIVIDER, RISK_TINTS, finite, precip_amount_text, interval_text
from time_blocks import utc_day_blocks
from wind_visual import contrasting_ink
from forecast_presentation import forecast_run_label, surface_phenomenon_label, missing_fields_label
from route_data_quality import surface_data_quality, convection_data_quality

MOBILE_MAX_COLUMNS = 6
RENDER_VERSION = "cloudgram_mobile_ru_v2"


def mobile_rows(data, simple=False):
    # Keep source accumulation intervals visible even when they differ by lead.
    intervals=[interval_text(c.precip_interval_hours) if c.precip_source == "accumulation" else "—" for c in data.cells]
    common=len(set(intervals))==1 and intervals[0]!="—"
    rows=[("hazard","Риск 0–4"),("phen","Явления¹"),("vis","Видимость,\nкм"),("ceiling","Потолок\nоблаков, м"),
          ("precip","Осадки, мм"+("\nза "+intervals[0]+" ч" if common else ""))]
    if not common:
        rows.append(("interval","Период\nосадков, ч"))
    rows.append(("total","Облака, %"))
    rows.extend([("layers","В / С / Н")] if simple else [("high","  верх"),("mid","  сред"),("low","  низ")])
    rows.append(("cb","Конвекция\n0–3"))
    return rows


def mobile_cell(key, cell, simple=False):
    if key in ("total","high","mid","low"):
        value=getattr(cell,key+"_cloud_pct",None)
        return (_cloud_band_color(value),f"{value:.0f}") if finite(value) else (MISSING,"—")
    if key=="interval":
        v=interval_text(cell.precip_interval_hours)
        if cell.precip_source == "instant_rate_estimate":
            v="≈"+v
        return (MISSING if v=="—" else "#FFFFFF",v)
    if key=="hazard":
        n=int(cell.hazard_score)
        quality=surface_data_quality(cell)
        return (RISK_TINTS[max(0,min(4,n))],str(n)+("" if quality["complete"] else "*")) if quality["available"] else (MISSING,"н/д")
    if key=="precip":
        bg,_,_=_pro_cell(CloudgramRow(key,"",""),cell)
        return bg,("≈" if cell.precip_source == "instant_rate_estimate" else "")+precip_amount_text(cell.precip_mm)
    if key=="cb":
        n=int(cell.cb_score)
        quality=convection_data_quality(cell)
        label=str(n)+("" if quality["complete"] else "*")
        return (("#EEE5FF" if n>=2 else "#F5F2FA" if n==1 else "#FFFFFF"),label) if quality["available"] else (MISSING,"н/д")
    bg,label,_=_pro_cell(CloudgramRow(key,"",""),cell)
    if key=="vis" and finite(cell.visibility_km) and 0<=cell.visibility_km<1:
        # Preserve 50/100/200 m distinctions; do not round to 0.1 km.
        label=f"{cell.visibility_km:.2f}"
    return bg,label


def render_mobile_cloudgram(data, *, simple=False):
    if not 1<=len(data.cells)<=MOBILE_MAX_COLUMNS:
        raise ValueError("Short cloudgram requires 1–6 leads")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    import textwrap

    apply_meteo_rcparams(plt)
    rows=mobile_rows(data,simple)
    n=len(data.cells)
    row_heights=[1.65 if key=="phen" else 1.0 for key,_ in rows]
    edges=[0.0]
    for value in row_heights:
        edges.append(edges[-1]+value)
    centers=[(edges[i]+edges[i+1])/2 for i in range(len(rows))]
    height=max(7.5,3.0+.48*sum(row_heights))
    fig=plt.figure(figsize=(5.8,height),dpi=200,facecolor=PAPER)
    f=tempfile.NamedTemporaryFile(prefix="gfs_cloudgram_mobile_",suffix=".png",delete=False)
    out=Path(f.name);f.close()
    try:
        fig.text(.045,.976,"ОБЛАКА И ЯВЛЕНИЯ",fontsize=13,weight="bold",color=MUTED,va="top")
        fig.text(.955,.976,"КРАТКО" if simple else "ПРО",fontsize=12,weight="bold",color=MUTED,ha="right",va="top")
        place=data.location_name or f"Точка {data.requested_lat:.2f}°, {data.requested_lon:.2f}°"
        fig.text(.045,.939,textwrap.shorten(place,width=38,placeholder="…"),fontsize=19,weight="bold",color=INK,va="top")
        fig.text(.045,.901,f"Прогноз: {data.cells[0].valid_time_utc:%d.%m %H:%M} — {data.cells[-1].valid_time_utc:%d.%m %H:%M} UTC",
                 fontsize=11.5,weight="bold",color=INK,va="top")
        fig.text(.045,.873,forecast_run_label(data.run),fontsize=10.5,color=MUTED,va="top")
        fig.text(.045,.847,f"+{data.leads[0]}…+{data.leads[-1]} ч от расчёта · узел {data.grid_lat:.2f}°, {data.grid_lon:.2f}°",
                 fontsize=10.2,color=MUTED,va="top")
        ax=fig.add_axes([.225,.177,.748,.625])
        ax.set_xlim(-.5,n-.5);ax.set_ylim(edges[-1],-1.7);ax.set_axis_off()
        for day,start,end in utc_day_blocks(data.cells):
            ax.text((start+end)/2,-1.30,day,ha="center",va="center",fontsize=12,weight="bold",color=INK)
            if start:
                ax.plot([start-.5,start-.5],[-1.65,edges[-1]],color=DIVIDER,lw=1.4,zorder=5)
        for x,c in enumerate(data.cells):
            ax.text(x,-.73,c.valid_time_utc.strftime("%H:%M"),ha="center",va="center",fontsize=12.3,weight="bold",color=INK)
            ax.text(x,-.29,f"+{c.lead_hour} ч",ha="center",va="center",fontsize=10,color=MUTED)
        for row_index,(key,label) in enumerate(rows):
            y=centers[row_index]
            half=row_heights[row_index]/2
            ax.text(-.60,y,label,ha="right",va="center",fontsize=11.5 if key!="precip" else 10.7,
                    color=INK,weight="medium",clip_on=False)
            for x,c in enumerate(data.cells):
                if key=="layers":
                    for i,name in enumerate(("high","mid","low")):
                        value=getattr(c,name+"_cloud_pct",None)
                        bg=_cloud_band_color(value) if finite(value) else MISSING
                        ax.add_patch(Rectangle((x-.48,y-.46+i*.92/3),.96,.92/3,facecolor=bg,edgecolor=PAPER,lw=.5))
                        if not finite(value):
                            ax.text(x,y-.46+(i+.5)*.92/3,"—",ha="center",va="center",fontsize=8,color=MUTED)
                    continue
                bg,txt=mobile_cell(key,c,simple)
                ax.add_patch(Rectangle((x-.48,y-half+.04),.96,2*half-.08,facecolor=bg,edgecolor=PAPER,lw=.6))
                ax.text(x,y,txt,ha="center",va="center",fontsize=(9.4 if n<=5 else 8.4) if key=="phen" else 12.2 if n<=5 else 11.4,
                        color=contrasting_ink(bg),weight="bold" if key in {"hazard","vis","ceiling"} else "medium")
            if key in {"hazard","ceiling","interval","low","layers"}:
                ax.plot([-.5,n-.5],[y+half,y+half],color=DIVIDER,lw=.7,zorder=4)
        fig.text(.045,.145,"¹ Явления: оценка по осадкам за период и полям на срок.",fontsize=10.1,color=INK)
        estimated=any(c.precip_source == "instant_rate_estimate" for c in data.cells)
        fig.text(.045,.119,"≈ Осадки: интенсивность на срок × заданные часы." if estimated else
                 "Осадки — за указанные часы до времени столбца.",fontsize=10.1,color=INK)
        fig.text(.045,.093,"Потолок над землёй · «нет» — отсутствует · — нет данных.",fontsize=10.1,color=INK)
        fig.text(.045,.067,"Балл со * — неполные данные; 0 — нет сигнала.",fontsize=10.1,color=INK)
        fig.text(.045,.041,("В/С/Н: верх / середина / низ; темнее — больше облаков." if simple else
                 "Риск 0–4 и конвекция 0–3 — баллы, не вероятность."),fontsize=10.1,color=INK)
        if data.missing_fields:
            note="Нет полей: "+missing_fields_label(data.missing_fields)
            fig.text(.045,.015,"GFS · "+textwrap.shorten(note,width=61,placeholder="…"),fontsize=9.7,color=MUTED)
        else:
            fig.text(.045,.015,"Модель GFS · МСК = UTC + 3 ч · подробнее: /help",fontsize=10.1,color=MUTED)
        fig.savefig(out,dpi=200,facecolor=PAPER)
        return out
    except Exception:
        out.unlink(missing_ok=True)
        raise
    finally:
        plt.close(fig)
