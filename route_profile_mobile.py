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
                                  GROUND, GROUND_TINT, VIS_CRITICAL, VIS_REDUCED,
                                  VISIBILITY_KEY, CEILING_KEY, visibility_tint, ceiling_tint, signal_display_state,
                                  visibility_text, ceiling_height_text, interval_text)
from forecast_presentation import forecast_run_label, route_eta, surface_phenomenon_label
from route_data_quality import diagnostic_known_masks, route_risk_text, route_point_quality

POINTS_PER_PAGE = 5
MAX_INLINE_IMAGES = 4
RENDER_VERSION = "route_native_mobile_ru_v5"
WIDTH = 5.6
GREY = MISSING
ICE = ("#E6EDF1", "#B7DCF6", "#4395D5", "#185795")
CAT = ("#E6EDF1", "#FBE3B5", "#E8A04C", "#AB4E13")
RISK = RISK_TINTS[:4]
CLOUD = "#426E87"
TEMPERATURE = ("#DCEEFE", "#FCE4D8")
HUMIDITY = ("#F3F8FC", "#D9ECF9", "#A8D3F0")
RISK_KEY = ("0 нет сигнала", "1 внимание", "2 сложно", "3 высокий риск")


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
    ax.set_ylabel("Высота ΔZg, км",fontsize=11.5,labelpad=3)
    labels=column_labels if column_labels is not None else [f"{data.waypoints[j].distance_km:.0f}" for j in indices]
    ax.set_xticks(range(len(indices)),labels,fontsize=11.5)
    ax.tick_params(axis="x",length=0,pad=4,labelbottom=bottom)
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
    # Zero is the GFS terrain datum. The grey gap above it remains visible,
    # including when the lowest valid isobaric level is far above ground.
    ground=ax.spines["bottom"]
    ground.set_color(GROUND)
    ground.set_linewidth(2.0)
    ground.set_position(("outward",2.0))
    ax.annotate("Земля",xy=(0,0),xycoords="axes fraction",xytext=(-16,-2),
                textcoords="offset points",ha="right",va="center",weight="bold",
                fontsize=10.7,color=GROUND,annotation_clip=False,
                bbox={"boxstyle":"round,pad=.09","fc":GROUND_TINT,"ec":"none"})
    if bottom and column_labels is None:
        ax.annotate("Путь, км",xy=(0,0),xycoords="axes fraction",xytext=(-4,-15),
                    textcoords="offset points",ha="right",va="center",
                    fontsize=10.6,color=MUTED,annotation_clip=False)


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
            priority=np.where(np.isfinite(values),-abs(values),1000)
            font=11.9
            _continuous_column(ax,x,z,values,top,lambda v:TEMPERATURE[int(v>=0)],alpha=1.)
        else:
            values=np.asarray(data.humidity_pct[:,j],float)
            labels=[_fmt(v) if _finite(v) else "?" for v in values]
            priority=np.where(np.isfinite(values),values,1000)
            font=13.
            _continuous_column(ax,x,z,values,top,lambda v:HUMIDITY[2 if v>=90 else 1 if v>=80 else 0],alpha=1.)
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
                        color=INK,zorder=4,clip_on=True)


def _signal_marker(ax, x, y, marker, palette, grade, *, numbered=True):
    """Use the same literal square/circle, outline and ink in plot and key."""
    ax.scatter(x, y, s=198 if numbered else 35, marker=marker,
               fc=palette[grade], ec=palette[3], lw=.65, zorder=3, clip_on=False)
    if numbered:
        ax.text(x, y, str(grade), ha="center", va="center", fontsize=10.6,
                color="white" if grade==3 else INK, weight="bold", zorder=4)


def _diagnostic_nodes(ax,data,indices,h,top):
    axis_inches=ax.get_position().height*ax.figure.get_figheight()
    for x,j in enumerate(indices):
        z=h[:,j];valid=np.isfinite(z)&(z>=0)&(z<=top)
        known_masks=diagnostic_known_masks(data,j)
        # Cloud is a proxy; retain each positive native node, not a
        # fabricated continuous cloud layer. Known zero is deliberately blank.
        for i in np.flatnonzero(valid):
            cloud_known=known_masks["cloud"][i]
            state=signal_display_state(data.cloud_mask[i,j],cloud_known)
            if state=="unknown":
                ax.scatter(x-.30,z[i],s=24,marker="x",color=MUTED,zorder=3,clip_on=False)
            elif state=="active":
                ax.scatter(x-.30,z[i],s=33,marker="D",color=CLOUD,zorder=3,clip_on=False)
        for field,lane,palette in (("icing_score",0.,ICE),("turbulence_score",.30,CAT)):
            scores=np.asarray(getattr(data,field)[:,j],float)
            known=known_masks["icing" if field=="icing_score" else "turbulence"]
            # Keep every mark at its own height, even near ground. Where a
            # numbered badge would cross the datum or cover a neighbour,
            # draw a compact mark in the exact same grade colour.
            inset=top*7.8/(axis_inches*72)
            visible=np.flatnonzero(valid&(~known|(scores>0)))
            active=[i for i in visible if known[i] and inset<=z[i]<=top-inset
                    and all(abs(z[i]-z[k])>=1.35*inset for k in visible if k!=i)]
            selected=select_label_indices(z,active,top=top,
                        axis_inches=axis_inches,font=13.5,priority=scores)
            for i in np.flatnonzero(valid):
                state=signal_display_state(scores[i],known[i])
                if state=="zero":
                    continue
                if state=="unknown":
                    ax.scatter(x+lane,z[i],s=24,marker="x",color=MUTED,zorder=3,clip_on=False)
                    continue
                grade=max(0,min(3,int(scores[i])))
                _signal_marker(ax,x+lane,z[i],"s" if field=="icing_score" else "o",
                               palette,grade,numbered=i in selected)


def _precip_period(surface):
    source=getattr(surface,"precip_source","accumulation")
    period=interval_text(getattr(surface,"precip_interval_hours",None))
    if source=="missing" or period=="—":
        return "—"
    return ("≈ " if source=="instant_rate_estimate" else "")+f"за {period} ч"


def _surface_table(ax,data,indices,h):
    from matplotlib.patches import Rectangle
    row_sizes=(18,27,39,39,17,23,23,20)
    edges=np.r_[0,np.cumsum(row_sizes)]
    centers=(edges[:-1]+edges[1:])/2
    ax.set_axis_off();ax.set_xlim(-.5,len(indices)-.5);ax.set_ylim(edges[-1],0)
    ax.set_title("По точкам маршрута · время UTC",loc="left",fontsize=14.2,weight="bold",color=INK,pad=7)
    names=("Путь, км","Прибытие","Прогноз\nGFS","Явления","Осадки¹","Видимость,\nкм","Потолок\nоблаков, м","Риск 0–3")
    for y,name in zip(centers,names):
        ax.text(-.016,y,name,transform=ax.get_yaxis_transform(),ha="right",va="center",
                fontsize=10.9,color=INK,clip_on=False)
    for x,j in enumerate(indices):
        p=data.waypoints[j];s=p.surface;c=surface_ceiling(s)
        ceiling="нет" if c.status=="absent" else "?" if c.agl_m is None else ceiling_height_text(c.agl_m)
        vis=getattr(s,"visibility_km",None)
        vt=visibility_text(vis)
        grade=max(0,min(3,int(p.risk_score)))
        quality=route_point_quality(data,j)
        vals=(f"{p.distance_km:.0f}",route_eta(data,p).strftime("%d.%m\n%H:%M"),
              p.valid_time_utc.strftime("%d.%m\n%H:%M")+f"\n+{p.lead_hour} ч",
              surface_phenomenon_label(s,compact=True),_precip_period(s),vt,ceiling,route_risk_text(data,j))
        backgrounds=("#EDF2F6","#FFFFFF","#FFFFFF","#FFFFFF",GREY if vals[4]=="—" else "#EDF2F6",
                     visibility_tint(vis),ceiling_tint(c.agl_m,c.status),RISK[grade] if quality["available"] else GREY)
        for row,label in enumerate(vals):
            y=centers[row];half=row_sizes[row]/2
            ax.add_patch(Rectangle((x-.48,y-half+.65),.96,2*half-1.3,fc=backgrounds[row],ec="none"))
            font=(12.2,10.6,10.1,9.8,10.6,12.2,12.2,12.2)[row]
            if row==3 and label.startswith("≈ ") and len(indices)==POINTS_PER_PAGE:
                label=label.replace("≈ ","≈",1)
                font=9.0
            ax.text(x,y,label,ha="center",va="center",fontsize=font,
                    weight="bold" if row in (0,5,6,7) else "normal",color=INK,clip_on=True)


def _block(fig, y, height, *, left=.213, right=.973):
    """Place a panel in print points from the top, independent of data range."""
    full=fig.get_figheight()*72
    return fig.add_axes((left,1-(y+height)/full,right-left,height/full))


def _line(fig, y, label, *, x=.045, size=10.7, color=INK, weight="normal", ha="left"):
    fig.text(x, 1-y/(fig.get_figheight()*72), label, fontsize=size, color=color,
             weight=weight, va="center", ha=ha)


def _band_key(fig, y, labels, colors, *, widths=None, left=.045, right=.973, fontsize=10.5):
    """Colour and text are paired; no need to decode the legend by hue alone."""
    from matplotlib.patches import Rectangle
    ax=_block(fig,y,19,left=left,right=right)
    ax.set_axis_off()
    widths=widths or [1/len(labels)]*len(labels)
    x=0.
    for label,color,width in zip(labels,colors,widths):
        ax.add_patch(Rectangle((x+.003,0),width-.006,1,fc=color,ec="none"))
        ax.text(x+width/2,.5,label,va="center",ha="center",fontsize=fontsize,
                color=INK,weight="bold")
        x+=width


def _risk_key(fig, y):
    _band_key(fig,y,RISK_KEY,RISK,widths=(.26,.23,.20,.31),fontsize=10.4)


def _surface_key(fig):
    _risk_key(fig,360)
    _line(fig,393,"Риск · максимум у земли и в слое 0–4 км · * данные неполные")
    _line(fig,417,"Видимость",weight="bold")
    _line(fig,438,"Потолок облаков",weight="bold")
    _band_key(fig,407,VISIBILITY_KEY,(VIS_CRITICAL,VIS_REDUCED),
              left=.341,widths=(.44,.56))
    _band_key(fig,428,CEILING_KEY,(VIS_CRITICAL,VIS_REDUCED),
              left=.341,widths=(.44,.56))
    _line(fig,461,"Потолок над землёй · «нет» — без потолка, облака возможны.",color=MUTED)


def _header(fig,data,top,page,page_count):
    _line(fig,23,"МАРШРУТ · "+("ПРО" if data.mode=="pro" else "ПРОСТОЙ"),
          size=13,weight="bold",color="#39576B")
    _line(fig,23,f"{page}/{page_count}",x=.955,size=13,ha="right",weight="bold",color="#39576B")
    title=f"{_short(data.origin.label,21)} → {_short(data.destination.label,21)}"
    _line(fig,49,title,size=min(19,605/max(1,len(title))),weight="bold")
    _line(fig,74,forecast_run_label(data.run),size=11.1,color=MUTED)
    start=route_eta(data,data.waypoints[0])
    _line(fig,92,f"Вылет {start:%d.%m %H:%M} UTC · +{data.departure_lead} ч от расчёта",size=11.1)
    _line(fig,110,f"{data.total_distance_km:.0f} км · {data.speed_kmh} км/ч · точек {len(data.waypoints)} · слой 0–{top/1000:g} км",size=11.1)


def _diagnostic_legend(fig,y):
    _line(fig,y,"Сигналы модели",size=14.6,weight="bold")
    _line(fig,y,"1–3 балла · от слабого к сильному",x=.973,ha="right",color=MUTED)
    ax=_block(fig,y+12,24,left=.045)
    ax.set_axis_off()
    ax.set_xlim(0,1)
    ax.set_ylim(0,1)
    ax.scatter(.018,.5,s=38,marker="D",color=CLOUD)
    for x,label in ((.045,"Облачность"),(.410,"Обледенение"),(.818,"Болтанка")):
        ax.text(x,.5,label,fontsize=10.6,weight="bold",color=INK,va="center")
    for start,marker,palette in ((.285,"s",ICE),(.693,"o",CAT)):
        for grade in (1,2,3):
            _signal_marker(ax,start+(grade-1)*.045,.5,marker,palette,grade)


def _thermal_key(fig,y,labels,colors):
    _band_key(fig,y,labels,colors,left=.213)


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
    fig=plt.figure(figsize=(WIDTH,15.4 if core else 10.3),dpi=200,facecolor=PAPER)
    path=None
    try:
        _header(fig,data,top,page,page_count)
        if core:
            _surface_table(_block(fig,148,206),data,indices,h)
            _surface_key(fig)
            pro=data.mode=="pro"
            ax=_block(fig,507,211)
            _axis(ax,data,indices,h,top,"Ветер, м/с",bottom=False)
            _node_labels(ax,data,indices,h,top,"wind",pro)
            draw_wind_scale(ax)
            _line(fig,736,"Север ↑ · стрелка показывает, куда дует ветер · ○ штиль",color=MUTED)
            if pro:
                _line(fig,752,"Градусы показывают, откуда дует ветер.",color=MUTED)
            _diagnostic_legend(fig,780)
            bx=_block(fig,824,153)
            _axis(bx,data,indices,h,top,"")
            _diagnostic_nodes(bx,data,indices,h,top)
            _line(fig,1011,"Ромб — признак облачности · малые значки — балл по цвету.")
            _line(fig,1028,"Нет значка — нет сигнала · × / ? / — / н/д — нет данных.")
            _line(fig,1045,"Серый фон на разрезах — нет покрытия по высоте.")
            _line(fig,1062,"Высота ΔZg отсчитывается от земли по рельефу GFS.")
            estimated=any(getattr(data.waypoints[j].surface,"precip_source","accumulation")=="instant_rate_estimate"
                          for j in indices)
            note=("¹ Осадки до срока прогноза · ≈ оценка по интенсивности." if estimated else
                  "¹ Период осадков заканчивается в указанный час прогноза.")
            _line(fig,1079,note,size=10.2,color=MUTED)
            _line(fig,1095,"Прибытие по скорости · прогноз на ближайший срок GFS.",size=10.2,color=MUTED)
        else:
            _line(fig,143,"Температура / точка росы, °C",size=14.6,weight="bold")
            _thermal_key(fig,159,("Температура <0 °C","Температура ≥0 °C"),TEMPERATURE)
            ax=_block(fig,188,200)
            _axis(ax,data,indices,h,top,"",bottom=False)
            _node_labels(ax,data,indices,h,top,"temp",True)
            _line(fig,420,"Относительная влажность, %",size=14.6,weight="bold")
            _thermal_key(fig,436,("менее 80 %","80–<90 %","от 90 %"),HUMIDITY)
            bx=_block(fig,466,186)
            _axis(bx,data,indices,h,top,"")
            _node_labels(bx,data,indices,h,top,"rh",True)
            _line(fig,689,"Высота ΔZg отсчитывается от земли по рельефу GFS.")
            _line(fig,706,"Серый фон — нет покрытия по высоте · ? / — нет данных.")
            _line(fig,723,"Влажность — степень насыщения воздуха влагой.",color=MUTED)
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
        fig.text(.055,.127,note,fontsize=11.6,weight="bold",color=INK)
        _risk_key(fig,625)
        fig.text(.055,.063,"Балл — максимум на участке по доступным данным.",fontsize=10.6,color=INK)
        fig.text(.055,.040,"* — неполные данные · н/д — нет оценки.",fontsize=10.6,color=INK)
        fig.text(.055,.017,"Высота над землёй по модели GFS · подробности в CSV.",fontsize=10.4,color=MUTED)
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
