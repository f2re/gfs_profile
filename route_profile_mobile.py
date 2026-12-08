"""Native-height mobile route pages. No artificial continuous hazard contours."""
from __future__ import annotations

import json
import math
import tempfile
import textwrap
import zipfile
from pathlib import Path

import numpy as np

from ceiling_status import surface_ceiling, route_ceiling_text
from messenger.contracts import ProductAttachment
from plot_style import apply_meteo_rcparams
from route_low_domain import ROUTE_DOMAIN_TOP_GPM, route_native_heights
from vertical_coordinates import native_level_row
from wind_visual import (wind_speed_color, add_wind_glyph, draw_wind_scale, GLYPH_H_PT, WIND_INK)
from product_visual_style import (PAPER, INK, MUTED, GRID, MISSING, DIVIDER, RISK_TINTS,
                                  visibility_tint, ceiling_tint, signal_display_state)
from forecast_presentation import forecast_run_label, route_eta, surface_phenomenon_label
from route_data_quality import diagnostic_known_masks, route_risk_text, route_point_quality

POINTS_PER_PAGE = 5
MAX_INLINE_IMAGES = 4
RENDER_VERSION = "route_native_mobile_ru_v4"
WIDTH = 5.6
GREY = MISSING
ICE = ("#E6EDF1", "#B7DCF6", "#4395D5", "#185795")
CAT = ("#E6EDF1", "#FBE3B5", "#E8A04C", "#AB4E13")
RISK = RISK_TINTS[:4]


def page_groups(count, size=POINTS_PER_PAGE):
    if count < 1 or size < 1:
        raise ValueError("Empty route or page size")
    return [tuple(int(i) for i in group) for group in np.array_split(np.arange(count), math.ceil(count/size))]


def has_native_terrain(data):
    points = getattr(data, "waypoints", ())
    return bool(points) and all(getattr(p, "terrain", None) is not None for p in points)


def _tmp(suffix):
    f = tempfile.NamedTemporaryFile(prefix="gfs_route_mobile_", suffix=suffix, delete=False)
    path = Path(f.name)
    f.close()
    return path


def _finite(v):
    try:
        return math.isfinite(float(v))
    except (TypeError, ValueError, OverflowError):
        return False


def _fmt(v, fmt=".0f"):
    return format(float(v), fmt) if _finite(v) else "—"


def _short(s,n=24):
    return textwrap.shorten(" ".join(str(s).split()),width=n,placeholder="…")


def native_gaps(heights, top):
    z = np.asarray(heights,dtype=float)
    ii = np.flatnonzero(np.isfinite(z)&(z>=0)&(z<=top))
    if not len(ii):
        return [(0.,float(top))]
    gaps = [(0.,float(z[ii[0]])),(float(z[ii[-1]]),float(top))]
    for a,b in zip(ii[:-1],ii[1:]):
        if b != a+1 or z[b]<=z[a]:
            gaps.append((float(min(z[a],z[b])),float(max(z[a],z[b]))))
    return [(a,b) for a,b in gaps if b>a]


def select_label_indices(heights,candidates,*,top,axis_inches,font=12.5,priority=None):
    """Every node remains visible; only colliding numbers are suppressed."""
    z=np.asarray(heights,dtype=float)
    p=np.zeros(len(z)) if priority is None else np.asarray(priority,dtype=float)
    gap=top*(font+3.5)/max(1.,axis_inches*72)
    center=lambda i:min(top-gap/2,max(gap/2,float(z[i])))
    chosen=[]
    for i in sorted(candidates,key=lambda i:(-float(p[i]),float(z[i]),int(i))):
        if all(abs(center(i)-center(j))>=gap for j in chosen):
            chosen.append(i)
    return set(chosen)


def wind_label_priorities(values, candidates):
    """Protect the lowest available node before resolving label collisions.

    The native markers are not altered. Peak speed, missing state and top
    coverage are preferred next, subject to the available display space.
    """
    values=np.asarray(values,float)
    ids=np.asarray(candidates,dtype=int)
    priority=np.zeros(len(values),dtype=float)
    if ids.size:
        finite=ids[np.isfinite(values[ids])]
        if finite.size:
            ranked=finite[np.argsort(values[finite],kind="stable")]
            priority[ranked]=np.arange(len(ranked),dtype=float)/max(1,len(ranked))
            priority[finite[np.argmax(values[finite])]]+=3
        priority[ids[~np.isfinite(values[ids])]]+=2
        priority[ids[-1]]+=1
        priority[ids[0]]+=8
    return priority


def _align(y,top):
    return "bottom" if y<=120 else "top" if y>=top-120 else "center"


def _wind_bg(v):
    return wind_speed_color(v)


def _flow_arrow(dd):
    if not _finite(dd):
        return "?"
    # dd is meteorological FROM; arrow points TO.
    return ("↑","↗","→","↘","↓","↙","←","↖")[int(((float(dd)+180+22.5)%360)//45)]


def _axis(ax,data,indices,h,top,title,*,bottom=True,column_labels=None):
    from matplotlib.patches import Rectangle
    ax.set_xlim(-.5,len(indices)-.5);ax.set_ylim(0,top)
    ax.set_facecolor("white")
    major=1000 if top>2000 else 500
    ticks=np.arange(0,top+1,major)
    ax.set_yticks(ticks,[f"{v/1000:g}" for v in ticks],fontsize=11.5)
    ax.set_yticks(np.arange(0,top+1,major/2),minor=True)
    ax.set_ylabel("ΔZg, км",fontsize=12,labelpad=3)
    labels=column_labels if column_labels is not None else [f"{data.waypoints[j].distance_km:.0f}" for j in indices]
    ax.set_xticks(range(len(indices)),labels,fontsize=11.5)
    ax.tick_params(axis="x",length=0,pad=2,labelbottom=bottom)
    ax.tick_params(axis="y",length=2,pad=2)
    ax.set_title(title,loc="left",fontsize=15,weight="bold",color=INK,pad=7)
    ax.grid(axis="y",which="major",color=DIVIDER,lw=.65)
    ax.grid(axis="y",which="minor",color=GRID,lw=.32)
    ax.set_axisbelow(True)
    for x,j in enumerate(indices):
        for a,b in native_gaps(h[:,j],top):
            ax.add_patch(Rectangle((x-.49,a),.98,b-a,fc=GREY,ec="none",zorder=0))
        ax.axvline(x-.5,color=DIVIDER,lw=.65,zorder=1)
    for name,spine in ax.spines.items():
        spine.set_visible(name in ("left","bottom"))
        spine.set_color(DIVIDER);spine.set_linewidth(.7)


def _continuous_column(ax,x,z,values,top,color,*,u=None,v=None,alpha=.47):
    """Only draw inside a pair of adjacent valid native nodes.

    The horizontal axis stays discrete. Wind colour is interpolated from U/V,
    not the scalar speed or direction. Labels still show original nodes.
    """
    from matplotlib.collections import PolyCollection

    verts=[];colors=[]
    for i in range(len(z)-1):
        a,b=float(z[i]),float(z[i+1])
        if not np.isfinite([a,b,values[i],values[i+1]]).all() or not 0<=a<b<=top:
            continue
        edges=np.linspace(a,b,13)
        for j,(lo,hi) in enumerate(zip(edges[:-1],edges[1:])):
            f=(j+.5)/12
            if u is not None:
                if not np.isfinite([u[i],u[i+1],v[i],v[i+1]]).all():
                    continue
                value=math.hypot(u[i]+f*(u[i+1]-u[i]),v[i]+f*(v[i+1]-v[i]))
            else:
                value=values[i]+f*(values[i+1]-values[i])
            verts.append([(x-.47,lo),(x+.47,lo),(x+.47,hi),(x-.47,hi)])
            colors.append(color(value))
    if verts:
        ax.add_collection(PolyCollection(verts,facecolors=colors,edgecolors="none",alpha=alpha,zorder=1))


def _node_labels(ax,data,indices,h,top,kind,pro):
    axis_inches=ax.get_position().height*ax.figure.get_figheight()
    for x,j in enumerate(indices):
        z=h[:,j];valid=np.isfinite(z)&(z>=0)&(z<=top)
        if kind=="wind":
            values=np.asarray(data.wind_speed_ms[:,j],float)
            dirs=np.asarray(data.wind_dir_deg[:,j],float)
            _continuous_column(ax,x,z,values,top,_wind_bg,u=data.u_wind_ms[:,j],v=data.v_wind_ms[:,j],alpha=.90)
            candidates=np.flatnonzero(valid)
            priority=wind_label_priorities(values,candidates)
            chosen=select_label_indices(z,candidates,top=top,axis_inches=axis_inches,font=GLYPH_H_PT,
                                        priority=priority)
            # Native height ticks are retained even when the label would collide.
            # Inward label offsets are connected to the true native coordinate.
            gap=top*(GLYPH_H_PT+3.5)/max(1.,axis_inches*72)
            for i in candidates:
                ax.plot([x-.48,x-.415],[z[i],z[i]],color=WIND_INK if np.isfinite(values[i]) else "#8495A0",
                        lw=1.0,zorder=3,solid_capstyle="butt")
                if i in chosen:
                    label_z=min(top-gap/2,max(gap/2,float(z[i])))
                    if abs(label_z-z[i])>1e-6:
                        ax.plot([x-.415,x-.415],[z[i],label_z],color="#657F90",lw=.7,zorder=3)
                    add_wind_glyph(ax,x,z[i],values[i],dirs[i],pro=pro,label_z=label_z)
            continue
        elif kind=="temp":
            values=np.asarray(data.temperature_c[:,j],float)
            profile=getattr(data.waypoints[j],"profile",None)
            labels=[]
            for k,v in enumerate(values):
                row=native_level_row(profile,data.levels_hpa[k]) if profile is not None else None
                td=row.get("dewpoint_c") if row is not None else None
                labels.append(f"{v:.0f}/{_fmt(td)}" if _finite(v) else "?")
            colors=[("#F7D9CB" if v>=0 else "#CBE3F8") if _finite(v) else GREY for v in values]
            priority=np.where(np.isfinite(values),-abs(values),1000)
            font=12.6
            _continuous_column(ax,x,z,values,top,lambda v:"#F7D9CB" if v>=0 else "#CBE3F8")
        else:
            values=np.asarray(data.humidity_pct[:,j],float)
            labels=[_fmt(v) if _finite(v) else "?" for v in values]
            colors=[("#A7D2EF" if v>=90 else "#D0E5F4" if v>=80 else "#EDF2F6") if _finite(v) else GREY for v in values]
            priority=np.where(np.isfinite(values),values,1000)
            font=13.
            _continuous_column(ax,x,z,values,top,lambda v:"#A7D2EF" if v>=90 else "#D0E5F4" if v>=80 else "#EDF2F6")
        candidates=np.flatnonzero(valid)
        # Prioritise coverage endpoints and extrema, then thin only the text.
        if candidates.size:
            priority=priority.copy()
            priority[candidates[[0,-1]]]+=200
            finite_ids=candidates[np.isfinite(values[candidates])]
            if finite_ids.size:
                priority[finite_ids[np.argmin(values[finite_ids])]]+=150
                priority[finite_ids[np.argmax(values[finite_ids])]]+=150
        chosen=select_label_indices(z,candidates,top=top,axis_inches=axis_inches,font=font+4,priority=priority)
        for i in candidates:
            ax.plot([x-.47,x-.405],[z[i],z[i]],color=MUTED if _finite(values[i]) else "#9AA8B3",
                    lw=.8,zorder=3,solid_capstyle="butt")
            if i in chosen:
                ax.text(x,z[i],labels[i],ha="center",va=_align(z[i],top),fontsize=font,
                        color=INK,weight="medium",zorder=4,clip_on=True)


def _diagnostic_nodes(ax,data,indices,h,top):
    axis_inches=ax.get_position().height*ax.figure.get_figheight()
    for x,j in enumerate(indices):
        z=h[:,j];valid=np.isfinite(z)&(z>=0)&(z<=top)
        profile=getattr(data.waypoints[j],"profile",None)
        known_masks=diagnostic_known_masks(data,j)
        # Cloud is a proxy; retain each positive native node, not a
        # fabricated continuous cloud layer. Known zero is deliberately blank.
        for i in np.flatnonzero(valid):
            cloud_known=known_masks["cloud"][i]
            state=signal_display_state(data.cloud_mask[i,j],cloud_known)
            if state=="unknown":
                ax.scatter(x-.30,z[i],s=18,marker="x",color=MUTED,zorder=3)
            elif state=="active":
                ax.scatter(x-.30,z[i],s=28,marker="D",color="#64849A",zorder=3)
        for field,lane,palette in (("icing_score",0.,ICE),("turbulence_score",.30,CAT)):
            scores=np.asarray(getattr(data,field)[:,j],float)
            known=known_masks["icing" if field=="icing_score" else "turbulence"]
            selected=select_label_indices(z,np.flatnonzero(valid&(~known|(scores>0))),top=top,
                        axis_inches=axis_inches,font=11.8,priority=np.where(known,scores,4))
            for i in np.flatnonzero(valid):
                state=signal_display_state(scores[i],known[i])
                if state=="zero":
                    continue
                if state=="unknown":
                    ax.scatter(x+lane,z[i],s=18,marker="x",color=MUTED,zorder=3)
                    if i in selected:
                        ax.text(x+lane,z[i],"?",ha="center",va=_align(z[i],top),fontsize=11.8,color="#596B79",clip_on=True,zorder=4)
                    continue
                grade=max(0,min(3,int(scores[i])))
                ax.scatter(x+lane,z[i],s=30,marker="s" if field=="icing_score" else "o",
                           fc=palette[grade],ec=palette[max(1,grade)],lw=.65,zorder=3)
                if grade and i in selected:
                    ax.text(x+lane,z[i],str(grade),ha="center",va=_align(z[i],top),fontsize=11.8,
                            color="white" if grade==3 else INK,weight="bold",clip_on=True,zorder=4,
                            bbox={"boxstyle":"round,pad=.11","fc":palette[grade],"ec":"none"})


def _surface_table(ax,data,indices,h):
    from matplotlib.patches import Rectangle
    row_sizes=(.8,1.25,1.8,1.8,.9,.9,.9)
    edges=np.r_[0,np.cumsum(row_sizes)]
    centers=(edges[:-1]+edges[1:])/2
    ax.set_axis_off();ax.set_xlim(-.5,len(indices)-.5);ax.set_ylim(edges[-1],0)
    ax.set_title("По точкам маршрута · время UTC",loc="left",fontsize=14.2,weight="bold",color=INK,pad=7)
    names=("Путь, км","Прибытие","Прогноз\nGFS","Явления¹","Видимость,\nкм","Потолок\nоблаков, м","Риск 0–3")
    for y,name in zip(centers,names):
        ax.text(-.58,y,name,ha="right",va="center",fontsize=10.9,color=INK,clip_on=False)
    for x,j in enumerate(indices):
        p=data.waypoints[j];s=p.surface;c=surface_ceiling(s)
        ceiling="нет" if c.status=="absent" else "?" if c.agl_m is None else f"{c.agl_m:.0f}"
        vis=getattr(s,"visibility_km",None)
        vt=_fmt(vis,".2f" if _finite(vis) and float(vis)<1 else ".1f")
        grade=max(0,min(3,int(p.risk_score)))
        quality=route_point_quality(data,j)
        vals=(f"{p.distance_km:.0f}",route_eta(data,p).strftime("%d.%m\n%H:%M"),
              p.valid_time_utc.strftime("%d.%m\n%H:%M")+f"\n+{p.lead_hour} ч",
              surface_phenomenon_label(s,compact=True),vt,ceiling,route_risk_text(data,j))
        for row,label in enumerate(vals):
            y=centers[row];half=row_sizes[row]/2
            bg=((RISK[grade] if quality["available"] else GREY) if row==6 else visibility_tint(vis) if row==4 else
                ceiling_tint(c.agl_m,c.status) if row==5 else "#EDF2F6" if row==0 else "#FFFFFF")
            ax.add_patch(Rectangle((x-.48,y-half+.035),.96,2*half-.07,fc=bg,ec="none"))
            ax.text(x,y,label,ha="center",va="center",fontsize=10.1 if row==2 else 10.6 if row in (1,3) else 12.2,
                    weight="bold" if row in (0,4,5,6) else "normal",color=INK,clip_on=True)


def _header(fig,data,top,page,page_count,kind):
    fig.text(.045,.976,"МАРШРУТ · "+("ПРО" if data.mode=="pro" else "ПРОСТОЙ"),fontsize=13,weight="bold",color="#39576B",va="top")
    fig.text(.955,.976,f"{page}/{page_count}",fontsize=13,ha="right",va="top",color="#39576B",weight="bold")
    route_title=f"{_short(data.origin.label,21)} → {_short(data.destination.label,21)}"
    fig.text(.045,.946,route_title,fontsize=min(19,720/max(1,len(route_title))),weight="bold",color=INK,va="top")
    fig.text(.045,.914,forecast_run_label(data.run),fontsize=11.0,color=MUTED,va="top")
    start=route_eta(data,data.waypoints[0])
    fig.text(.045,.892,f"Вылет: {start:%d.%m %H:%M} UTC · +{data.departure_lead} ч от расчёта",fontsize=11.0,color=INK,va="top")
    fig.text(.045,.870,f"{data.total_distance_km:.0f} км · {data.speed_kmh} км/ч · {len(data.waypoints)} точек · слой 0–{top/1000:g} км",fontsize=11.3,color=INK,va="top")


def _diagnostic_legend(ax):
    for x,label,color in ((.43,"◆ Облака","#64849A"),(.67,"■ Облед.","#185795"),(.91,"● Болт.","#AB4E13")):
        ax.text(x,1.025,label,transform=ax.transAxes,ha="center",va="bottom",
                fontsize=10.7,color=color,weight="bold",clip_on=False)


def render_route_page(data,indices,*,kind="core",top=ROUTE_DOMAIN_TOP_GPM,page=1,page_count=1):
    if kind not in ("core","thermal") or not 0<top<=ROUTE_DOMAIN_TOP_GPM:
        raise ValueError("Invalid route view")
    if not has_native_terrain(data):
        raise ValueError("Для высотного разреза требуется нативный рельеф GFS")
    if not 1<=len(indices)<=POINTS_PER_PAGE:
        raise ValueError("Invalid mobile route page width")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    apply_meteo_rcparams(plt)
    h=route_native_heights(data);core=kind=="core"
    fig=plt.figure(figsize=(WIDTH,13.9 if core else 9.5),dpi=200,facecolor=PAPER)
    path=None
    try:
        gs=fig.add_gridspec(3 if core else 2,1,left=.213,right=.973,top=.824,bottom=.158 if core else .09,
                            hspace=.27 if core else .24,height_ratios=[3.5,4.2,3.0] if core else [1,1])
        ax=fig.add_subplot(gs[1 if core else 0]);bx=fig.add_subplot(gs[2 if core else 1]);pro=data.mode=="pro"
        _header(fig,data,top,page,page_count,kind)
        if core:
            _surface_table(fig.add_subplot(gs[0]),data,indices,h)
            _axis(ax,data,indices,h,top,"Ветер, м/с",bottom=False)
            _node_labels(ax,data,indices,h,top,"wind",pro)
            draw_wind_scale(ax)
            _axis(bx,data,indices,h,top,"Сигналы")
            _diagnostic_legend(bx)
            _diagnostic_nodes(bx,data,indices,h,top)
            intervals=sorted({float(p.surface.precip_interval_hours) for p in data.waypoints if _finite(getattr(p.surface,"precip_interval_hours",None))})
            period="/".join(f"{n:g}" for n in intervals) or "неизвестное число"
            estimated=any(getattr(p.surface,"precip_source","accumulation")=="instant_rate_estimate" for p in data.waypoints)
            footers=(
                ("¹ Явления: ≈ — оценка осадков по интенсивности на срок." if estimated else
                 f"¹ Явления: осадки за {period} ч до срока и поля на срок."),
                "Прибытие — по скорости; прогноз — ближайший срок GFS.",
                "Высота над рельефом модели; потолок облаков — над землёй.",
                "Облед. — обледенение; болт. — болтанка; баллы 0–3.",
                "Пусто — нет сигнала; ×/?/н/д — нет данных; серое — нет покрытия.",
                "Риск: весь слой 0–4 км + поверхность; * — неполные данные.",
                "Север ↑; стрелка — куда дует, градусы — откуда; ○ — штиль.",
            )
            for y,line in zip((.125,.108,.091,.074,.057,.040,.023),footers):
                fig.text(.045,y,line,fontsize=9.8,color=INK)
        else:
            _axis(ax,data,indices,h,top,"Температура / точка росы, °C",bottom=False)
            _node_labels(ax,data,indices,h,top,"temp",True)
            _axis(bx,data,indices,h,top,"Относительная влажность, %")
            _node_labels(bx,data,indices,h,top,"rh",True)
            fig.text(.045,.048,"X — км · числа на нативных узлах · серое — нет покрытия.",fontsize=10.4,color=INK)
            fig.text(.045,.016,"Модель GFS · влажность не равна облачной доле.",fontsize=10.4,color=MUTED)
        path=_tmp(".png");fig.savefig(path,dpi=200,facecolor=fig.get_facecolor())
        return path
    except Exception:
        if path is not None:path.unlink(missing_ok=True)
        raise
    finally:
        plt.close(fig)


def render_route_overview(data,page_count,*,archive_present=True):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    apply_meteo_rcparams(plt)
    h=route_native_heights(data)
    fig=plt.figure(figsize=(WIDTH,9.8),dpi=200,facecolor="#F4F7F9")
    path=None
    try:
        fig.text(.055,.96,"Маршрут · обзор участков",fontsize=20,weight="bold",color=INK,va="top")
        fig.text(.055,.91,f"{_short(data.origin.label,22)} → {_short(data.destination.label,22)}",fontsize=15,weight="bold",color=INK,va="top")
        fig.text(.055,.875,forecast_run_label(data.run),fontsize=11.2,color=MUTED,va="top")
        start,end=route_eta(data,data.waypoints[0]),route_eta(data)
        fig.text(.055,.847,f"Вылет {start:%d.%m %H:%M} · прибытие {end:%d.%m %H:%M} UTC",fontsize=11.2,color=INK,va="top")
        first,last=min(p.valid_time_utc for p in data.waypoints),max(p.valid_time_utc for p in data.waypoints)
        fig.text(.055,.819,f"Прогноз GFS: {first:%d.%m %H:%M} — {last:%d.%m %H:%M} UTC",fontsize=11.2,color=INK,va="top")
        fig.text(.055,.791,f"{data.total_distance_km:.0f} км · {data.speed_kmh} км/ч · {len(data.waypoints)} точек · слой 0–4 км",fontsize=11.2,color=INK,va="top")
        for i,group in enumerate(np.array_split(np.arange(len(data.waypoints)),min(5,len(data.waypoints)))):
            a,b=data.waypoints[group[0]],data.waypoints[group[-1]]
            qualities=[route_point_quality(data,int(j)) for j in group]
            known_grades=[int(data.waypoints[j].risk_score) for j,q in zip(group,qualities) if q["available"]]
            grade=max(known_grades) if known_grades else 0
            risk=(str(grade)+("" if all(q["complete"] for q in qualities) else "*")) if known_grades else "н/д"
            y=.735-i*.118;v=np.asarray(data.wind_speed_ms[:,group],float);z=h[:,group]
            w=v[np.isfinite(z)&(z<=ROUTE_DOMAIN_TOP_GPM)&np.isfinite(v)]
            vmax=_fmt(w.max()) if w.size else "?"
            vv=[data.waypoints[j].surface.visibility_km for j in group if _finite(getattr(data.waypoints[j].surface,"visibility_km",None))]
            vis=_fmt(min(vv),".2f") if vv else "?"
            ceiling=route_ceiling_text(data.waypoints[j].surface for j in group)
            distance=(f"{a.distance_km:.0f} км" if len(group)==1 else f"{a.distance_km:.0f}–{b.distance_km:.0f} км")
            fig.text(.06,y,f"{distance} · точки: {len(group)}",fontsize=14,weight="bold",color=INK,va="top")
            fig.text(.94,y,f"Балл {risk}",fontsize=13,weight="bold",color=INK,ha="right",va="top",
                     bbox={"boxstyle":"round,pad=.25","fc":RISK[max(0,min(3,grade))] if known_grades else GREY,"ec":"none"})
            fig.text(.06,y-.030,f"Ветер до {vmax} м/с · видимость от {vis} км",fontsize=11.4,color=INK,va="top")
            fig.text(.06,y-.055,f"Потолок облаков: {ceiling}",fontsize=11.4,color=INK,va="top")
            fig.text(.06,y-.079,f"Прибытие: {route_eta(data,a):%H:%M}–{route_eta(data,b):%H:%M} UTC",fontsize=10.4,color=MUTED,va="top")
        note=f"Все {page_count} листов — в ZIP; CSV отдельно." if archive_present else "Сводка; подробные листы — через /route."
        fig.text(.055,.105,note,fontsize=11.6,weight="bold",color=INK)
        fig.text(.055,.078,"Балл 0–3 по доступным данным; * — неполная оценка.",fontsize=10.4,color=INK)
        fig.text(.055,.053,"н/д — нет оценки; уровни 0–4 км над рельефом модели.",fontsize=10.4,color=INK)
        fig.text(.055,.028,"Модель GFS · явления, методы и узлы расчёта — в листах и CSV.",fontsize=10.4,color=MUTED)
        path=_tmp(".png");fig.savefig(path,dpi=200,facecolor=fig.get_facecolor());return path
    except Exception:
        if path is not None:path.unlink(missing_ok=True)
        raise
    finally:
        plt.close(fig)


def write_route_product_attachments(data):
    """Bound the number of chat messages, preserve every detailed page."""
    groups=page_groups(len(data.waypoints));kinds=("core","focus","thermal") if data.mode=="pro" else ("core",)
    page_count=len(groups)*len(kinds);pages=[];generated=[]
    try:
        for g,indices in enumerate(groups,1):
            for kind in kinds:
                page=len(pages)+1
                focus=kind=="focus"
                top=2000 if focus else ROUTE_DOMAIN_TOP_GPM
                path=render_route_page(data,indices,kind="core" if focus else kind,top=top,page=page,page_count=page_count)
                generated.append(path)
                label="нижний слой" if focus else "ветер и диагностика" if kind=="core" else "температура и влажность"
                pages.append(ProductAttachment("image",path,f"route_{g:02d}_{kind}.png",
                    f"Маршрут · {label} · лист {page}/{page_count} · 0–{top/1000:g} км над рельефом модели","image/png"))
        if page_count<=MAX_INLINE_IMAGES:
            return pages
        cover=render_route_overview(data,page_count);generated.append(cover)
        archive=_tmp(".zip");generated.append(archive)
        with zipfile.ZipFile(archive,"w",compression=zipfile.ZIP_STORED) as z:
            for a in pages:z.write(a.path,a.filename)
            z.writestr("manifest.json",json.dumps({"render_version":RENDER_VERSION,"pages":page_count,
                "points":len(data.waypoints),"groups":[list(g) for g in groups],"run":data.run.date+"/"+data.run.cycle,
                "vertical_domain_gpm":[0,4000],"views":list(kinds),"focus_domain_gpm":[0,2000] if data.mode=="pro" else None},indent=2))
        for a in pages:a.path.unlink(missing_ok=True)
        return [ProductAttachment("image",cover,"route_overview.png","Обзор всего маршрута · 0–4 км","image/png"),
                ProductAttachment("file",archive,"route_pages.zip",f"Все {page_count} листов, все {len(data.waypoints)} точек","application/zip")]
    except Exception:
        for path in generated:path.unlink(missing_ok=True)
        raise
