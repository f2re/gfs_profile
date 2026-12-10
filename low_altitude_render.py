"""Mobile-first low-altitude display of native GFS levels.

Research renderer only. Both variants share the same screened rows and CSV.
"""
from __future__ import annotations

import numpy as np

from plot_style import METEO, apply_meteo_rcparams, style_axis
from vertical_coordinates import HEIGHT_COLUMN
from wind_visual import add_direction_symbol, wind_from_label
from product_visual_style import PAPER, INK, MUTED, GROUND, GROUND_TINT


def mark_model_ground(ax, *, label=False):
    """Zero is defined by model terrain on a relative-height axis only."""
    ax.spines["bottom"].set_color(GROUND)
    ax.spines["bottom"].set_linewidth(1.7)
    if label:
        ax.annotate("Земля", xy=(0, 0), xycoords=("axes fraction", "data"),
                    xytext=(-14, 0), textcoords="offset points", ha="right", va="center",
                    fontsize=8.4, color=GROUND, weight="bold", annotation_clip=False,
                    bbox=dict(facecolor=GROUND_TINT, edgecolor="none", pad=1.6))


def profile_curve(rows, variable, requested_levels):
    """Break the display curve at an unrepresented native level, not at an
    arbitrary height interval. Do not interpolate across missing native data.
    """
    native = {int(p): i for i, p in enumerate(requested_levels)}
    zz, vv = [], []
    previous = None
    for row in rows.itertuples(index=False):
        p = int(round(row.pressure_hpa))
        index = native.get(p)
        if previous is not None and (index is None or index != previous + 1):
            zz.append(np.nan)
            vv.append(np.nan)
        zz.append(float(getattr(row, HEIGHT_COLUMN)))
        vv.append(float(getattr(row, variable)))
        previous = index
    return np.asarray(vv), np.asarray(zz)


def uncovered_intervals(rows, requested_levels, top):
    z = rows[HEIGHT_COLUMN].to_numpy(dtype=float)
    native = {int(p): i for i, p in enumerate(requested_levels)}
    p = [native.get(int(round(v))) for v in rows["pressure_hpa"]]
    gaps = [(0., float(z[0])), (float(z[-1]), float(top))]
    for i in range(len(z) - 1):
        if p[i] is None or p[i+1] is None or p[i+1] != p[i] + 1:
            gaps.append((float(z[i]), float(z[i+1])))
    return [(a, b) for a, b in gaps if b > a]


def inward_label_alignment(height, top):
    """Anchor label at the true level; extend text inward near plot limits."""
    if height >= top - 250:
        return "top"
    if height <= 250:
        return "bottom"
    return "center"


def render_mobile_profile(result, rows, zs, ps, path, *, requested_levels, top=4000.):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import MaxNLocator

    apply_meteo_rcparams(plt)
    fig = plt.figure(figsize=(4.5, 9.1), dpi=240, facecolor=PAPER)
    z = rows[HEIGHT_COLUMN].to_numpy(dtype=float)
    speed = rows["wind_speed_ms"].to_numpy(dtype=float)
    valid = np.flatnonzero(np.isfinite(speed))
    try:
        fig.text(.045,.979,getattr(result,"location_name","") or "Нижняя атмосфера",fontsize=20,weight="bold",color=METEO.axis_text,va="top")
        fig.text(.045,.940,"0–4000 гп.м над модельным рельефом",fontsize=9.1,color=METEO.axis_text,va="top")
        fig.text(.045,.917,f"Прогноз на {result.valid_time_utc:%d.%m.%Y %H:%M UTC}",
                 fontsize=10.2,weight="bold",color=METEO.axis_text,va="top")
        fig.text(.045,.894,f"Расчёт GFS: {result.run.run_datetime_utc:%d.%m %H:%M UTC} · +{result.lead_hour} ч",
                 fontsize=9,color=METEO.muted_text,va="top")
        if valid.size:
            j = valid[np.argmax(speed[valid])]
            peak = rows.iloc[j]
            vmax = f"{speed[j]:.1f} м/с"
            peak_text = f"Vmax · {peak.pressure_hpa:g} гПа / {z[j]:.0f} гп.м"
        else:
            vmax, peak_text = "нет данных", "Vmax недоступен"
        fig.text(.045,.860,vmax,fontsize=18,weight="bold",color=METEO.axis_text,va="top")
        fig.text(.045,.826,peak_text,fontsize=8.5,color=METEO.muted_text,va="top")
        fig.text(.64,.858,f"{len(rows)} уровней",fontsize=12,weight="bold",color=METEO.axis_text,va="top")
        fig.text(.64,.826,f"{z.min():.0f}–{z.max():.0f} гп.м",fontsize=8.5,color=METEO.muted_text,va="top")

        gs = fig.add_gridspec(2,2,left=.155,right=.957,bottom=.115,top=.782,wspace=.21,hspace=.30)
        axes = [fig.add_subplot(gs[i,j]) for i,j in ((0,0),(0,1),(1,0),(1,1))]
        gaps = uncovered_intervals(rows, requested_levels, top)
        for i, ax in enumerate(axes):
            style_axis(ax)
            ax.set_ylim(0,top)
            ax.set_yticks(np.arange(0,top+1,1000))
            mark_model_ground(ax, label=i%2==0)
            ax.tick_params(length=2,pad=2,labelsize=8.3,labelleft=i%2==0)
            for a,b in gaps:
                ax.axhspan(a,b,facecolor="#D8DFE4",alpha=.85,lw=0,zorder=0)
            if i%2==0:
                ax.set_ylabel("ΔZg, гп.м",fontsize=9,labelpad=2)
            else:
                ax.tick_params(axis="y",length=0)

        ax=axes[0]
        for variable,color,label in (("temperature_c",METEO.temperature,"T"),("dewpoint_c",METEO.dewpoint,"Td")):
            values, heights=profile_curve(rows,variable,requested_levels)
            ax.plot(values,heights,linestyle="--" if label=="Td" else "-",marker=None if label=="Td" else "o",ms=3,lw=1.9,color=color,label=label)
        temp=np.concatenate([rows["temperature_c"].to_numpy(float),rows["dewpoint_c"].to_numpy(float)])
        temp=temp[np.isfinite(temp)]
        if temp.size and temp.min()-5<=0<=temp.max()+5:
            ax.axvline(0,color=METEO.freezing,ls="--",lw=.8)
        ax.set_title("T / Td, °C",loc="left",fontsize=10.5,weight="bold")
        ax.xaxis.set_major_locator(MaxNLocator(4))
        ax.legend(loc="upper right",fontsize=8,frameon=False,handlelength=1.3,borderpad=.1,labelspacing=.3)

        ax=axes[1]
        rh, heights=profile_curve(rows,"relative_humidity_pct",requested_levels)
        ax.plot(rh,heights,"o-",color=METEO.humidity,lw=1.6,ms=3)
        ax.fill_betweenx(heights,0,rh,color=METEO.humidity,alpha=.055)
        ax.set_xlim(0,100);ax.set_xticks([0,50,100])
        ax.set_title("Влажность, %",loc="left",fontsize=10.5,weight="bold")

        ax=axes[2]
        values, heights=profile_curve(rows,"wind_speed_ms",requested_levels)
        ax.plot(values,heights,"o-",color=METEO.wind,lw=1.6,ms=3)
        ax.set_xlim(0,max(4,np.ceil(float(np.max(speed[valid]))/4)*4) if valid.size else 4)
        ax.xaxis.set_major_locator(MaxNLocator(4))
        ax.set_title("Скорость, м/с",loc="left",fontsize=10.5,weight="bold")

        ax=axes[3]
        ax.set_title("Ветер: направление",loc="left",fontsize=9.9,weight="bold")
        ax.set_xlim(0,1);ax.set_xticks([])
        axis_inches=ax.get_position().height*fig.get_figheight()
        # Point view uses the same north-up symbols as the route. Pressure is
        # available in the detailed panel and CSV, not repeated on this panel.
        from route_profile_mobile import select_label_indices
        chosen=select_label_indices(z,range(len(z)),top=top,axis_inches=axis_inches,font=19,
                                    priority=np.where(np.isfinite(speed),speed,-1))
        gap=top*22.5/max(1.,axis_inches*72)
        for i,row in enumerate(rows.itertuples(index=False)):
            ax.plot([.01,.08],[z[i],z[i]],color=MUTED,lw=.7)
            if i not in chosen:
                continue
            y=min(top-gap/2,max(gap/2,float(z[i])))
            if abs(y-z[i])>1e-6:
                ax.plot([.08,.08],[z[i],y],color=MUTED,lw=.6)
            add_direction_symbol(ax,.28,y,row.wind_speed_ms,row.wind_dir_deg,size=15.)
            ax.text(.70,y,wind_from_label(row.wind_speed_ms,row.wind_dir_deg),fontsize=9.7,color=INK,
                    ha="center",va="center",clip_on=True)

        fig.text(.045,.085,"Север ↑ · стрелка — куда дует ветер · градусы — откуда",fontsize=8.5,color=MUTED)
        fig.text(.045,.061,"T — температура · Td — точка росы · серое — нет данных",fontsize=8.1,color=METEO.muted_text)
        fig.text(.045,.037,f"Точка {result.requested_lat:.2f}°, {result.requested_lon:.2f}° → узел {result.grid_lat:.2f}°, {result.grid_lon:.2f}°",fontsize=8.1,color=METEO.muted_text)
        fig.text(.045,.013,f"GFS · рельеф {zs:.0f} гп.м · давление поверхности {ps:.0f} гПа",fontsize=8.1,color=METEO.muted_text)
        fig.savefig(path,dpi=240,facecolor=METEO.figure_bg)
    finally:
        plt.close(fig)
