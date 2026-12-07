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

MOBILE_MAX_COLUMNS = 6
RENDER_VERSION = "cloudgram_mobile_v1"


def mobile_rows(data, simple=False):
    # Keep source accumulation intervals visible even when they differ by lead.
    intervals=[interval_text(c.precip_interval_hours) for c in data.cells]
    common=len(set(intervals))==1 and intervals[0]!="—"
    rows=[("hazard","Риск 0–4"),("phen","Явления"),("vis","VIS, км"),("ceiling","ВНГО, м"),
          ("precip","Осадки, мм"+("\nза "+intervals[0]+" ч" if common else ""))]
    if not common:
        rows.append(("interval","Δt, ч"))
    rows.append(("total","Облака, %"))
    rows.extend([("layers","В / С / Н")] if simple else [("high","  верх"),("mid","  сред"),("low","  низ")])
    rows.append(("cb","Конвекция" if simple else "Конв. 0–3"))
    return rows


def mobile_cell(key, cell, simple=False):
    if key in ("total","high","mid","low"):
        value=getattr(cell,key+"_cloud_pct",None)
        return (_cloud_band_color(value),f"{value:.0f}") if finite(value) else (MISSING,"—")
    if key=="interval":
        v=interval_text(cell.precip_interval_hours)
        return (MISSING if v=="—" else "#FFFFFF",v)
    if key=="hazard":
        n=int(cell.hazard_score)
        return RISK_TINTS[max(0,min(4,n))],str(n)
    if key=="precip":
        bg,_,_=_pro_cell(CloudgramRow(key,"",""),cell)
        return bg,precip_amount_text(cell.precip_mm)
    if key=="cb" and simple:
        n=int(cell.cb_score)
        return ("#F5C8C6","TSRA") if cell.phenomena=="TSRA" else ("#EEE5FF","пот.") if n>=2 else ("#F5F2FA","слаб.") if n==1 else ("#FFFFFF","0")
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
    height=max(6.3,1.9+.48*len(rows))
    fig=plt.figure(figsize=(5.8,height),dpi=200,facecolor=PAPER)
    f=tempfile.NamedTemporaryFile(prefix="gfs_cloudgram_mobile_",suffix=".png",delete=False)
    out=Path(f.name);f.close()
    try:
        fig.text(.045,.976,"ОБЛАКА И ЯВЛЕНИЯ",fontsize=13,weight="bold",color=MUTED,va="top")
        fig.text(.955,.976,"КРАТКО" if simple else "ПРО",fontsize=12,weight="bold",color=MUTED,ha="right",va="top")
        fig.text(.045,.929,f"GFS {data.run.date} {data.run.cycle}Z",fontsize=17,weight="bold",color=INK,va="top")
        fig.text(.045,.876,f"Узел {data.grid_lat:.2f}°, {data.grid_lon:.2f}° · UTC · +{data.leads[0]}…+{data.leads[-1]} ч",
                 fontsize=10.8,color=INK,va="top")
        ax=fig.add_axes([.246,.142,.727,.678])
        ax.set_xlim(-.5,n-.5);ax.set_ylim(len(rows)-.5,-1.8);ax.set_axis_off()
        for day,start,end in utc_day_blocks(data.cells):
            ax.text((start+end)/2,-1.53,day,ha="center",va="center",fontsize=12,weight="bold",color=INK)
            if start:
                ax.plot([start-.5,start-.5],[-1.78,len(rows)-.5],color=DIVIDER,lw=1.4,zorder=5)
        for x,c in enumerate(data.cells):
            ax.text(x,-.99,c.valid_time_utc.strftime("%HZ"),ha="center",va="center",fontsize=12.3,weight="bold",color=INK)
            ax.text(x,-.64,f"+{c.lead_hour}",ha="center",va="center",fontsize=10,color=MUTED)
        for y,(key,label) in enumerate(rows):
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
                ax.add_patch(Rectangle((x-.48,y-.46),.96,.92,facecolor=bg,edgecolor=PAPER,lw=.6))
                ax.text(x,y,txt,ha="center",va="center",fontsize=12.2 if n<=5 else 11.4,
                        color=contrasting_ink(bg),weight="bold" if key in {"hazard","vis","ceiling"} else "medium")
            if key in {"hazard","ceiling","interval","low","layers"}:
                ax.plot([-.5,n-.5],[y+.5,y+.5],color=DIVIDER,lw=.7,zorder=4)
        fig.text(.045,.094,"ВНГО над землёй · «нет» — нет потолка · — нет данных.",fontsize=10.2,color=INK)
        fig.text(.045,.060,("В/С/Н — верх / сред / низ; темнее — больше облаков." if simple else
                 "Риск и конвекция — модельные баллы; не вероятность."),fontsize=10.2,color=INK)
        if data.missing_fields:
            note="Нет полей: "+", ".join(data.missing_fields)
            fig.text(.045,.012,textwrap.shorten(note,width=66,placeholder="…"),fontsize=9.7,color=MUTED)
        else:
            fig.text(.045,.025,"GFS data · модельные баллы",fontsize=10.2,color=MUTED)
        fig.savefig(out,dpi=200,facecolor=PAPER)
        return out
    except Exception:
        out.unlink(missing_ok=True)
        raise
    finally:
        plt.close(fig)
