"""Research-only time × native geopotential height view using windgram data."""
from __future__ import annotations

import tempfile
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from messenger.contracts import CommonProductResult, ProductAttachment
from plot_style import apply_meteo_rcparams
from route_profile_mobile import _axis, _node_labels, POINTS_PER_PAGE
from windgram_product import build_windgram_data, windgram_matrices
from wind_visual import draw_wind_scale, WIND_VISUAL_VERSION
from product_visual_style import PAPER, INK, MUTED
from forecast_presentation import forecast_run_label


def render_time_height(data,point,path,top=4000):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    if len(data.leads)>POINTS_PER_PAGE:
        raise ValueError("Research height-time view supports at most five leads per page")
    speed,direction,u,v,temp,rh=windgram_matrices(data)
    heights=np.full(speed.shape,np.nan)
    pi={p:i for i,p in enumerate(data.levels_hpa)}
    li={lead:i for i,lead in enumerate(data.leads)}
    for cell in data.cells:
        if cell.level_status=="present" and cell.height_above_model_surface_gpm is not None:
            heights[pi[cell.pressure_hpa],li[cell.lead_hour]]=cell.height_above_model_surface_gpm
    if not np.any(np.isfinite(heights)&(heights>=0)&(heights<=top)):
        raise ValueError("No verified native height nodes")
    view=SimpleNamespace(wind_speed_ms=speed,wind_dir_deg=direction,u_wind_ms=u,v_wind_ms=v,
                         temperature_c=temp,humidity_pct=rh,levels_hpa=data.levels_hpa)
    valid={cell.lead_hour:cell.valid_time_utc for cell in data.cells}
    labels=[valid[lead].strftime("%d.%m\n%H:%M")+"\n+"+str(lead)+" ч" for lead in data.leads]
    indices=tuple(range(len(data.leads)))
    apply_meteo_rcparams(plt)
    fig=plt.figure(figsize=(5.6,10.1),dpi=200,facecolor=PAPER)
    try:
        fig.text(.045,.975,"ВРЕМЯ × ВЫСОТА",fontsize=13,weight="bold",color="#39576B",va="top")
        fig.text(.045,.94,str(point.label)[:38],fontsize=20,weight="bold",color="#182838",va="top")
        fig.text(.045,.898,forecast_run_label(data.run),fontsize=10.8,color=INK,va="top")
        fig.text(.045,.870,f"Прогноз: +{data.leads[0]}…+{data.leads[-1]} ч от расчёта · UTC",fontsize=11.2,color=INK,va="top")
        fig.text(.045,.842,f"0–{top/1000:g} км над рельефом модели · узел {data.grid_lat:.2f}°, {data.grid_lon:.2f}°",fontsize=10.7,color=MUTED,va="top")
        gs=fig.add_gridspec(2,1,left=.159,right=.973,top=.795,bottom=.155,hspace=.22)
        for row,kind,title in ((0,"wind","Ветер, м/с"),(1,"rh","Относительная влажность, %")):
            ax=fig.add_subplot(gs[row])
            _axis(ax,view,indices,heights,top,title,column_labels=labels,bottom=row==1)
            _node_labels(ax,view,indices,heights,top,kind,True)
            if kind=="wind":
                draw_wind_scale(ax)
        fig.text(.045,.088,"Столбец — дата и время прогноза UTC; +ч от расчёта.",fontsize=10.4,color=INK)
        fig.text(.045,.062,"Север ↑ · стрелка — куда, градусы — откуда дует.",fontsize=10.4,color=INK)
        fig.text(.045,.036,"○ штиль · ?/— н/д · серое — нет покрытия.",fontsize=10.8,color=INK)
        fig.text(.045,.010,"GFS data · исследовательский формат",fontsize=10.5,color=MUTED)
        fig.savefig(path,dpi=200,facecolor=fig.get_facecolor())
    finally:
        plt.close(fig)


def build_time_height_sample(point,run,lead_from=24,lead_to=36,step=3):
    data=build_windgram_data(run,point.lat,point.lon,lead_from=lead_from,lead_to=lead_to,step=step,top_hpa=500,param="wind")
    paths=[]
    try:
        for suffix in (".png",".csv"):
            f=tempfile.NamedTemporaryFile(prefix="gfs_time_height_",suffix=suffix,delete=False);paths.append(Path(f.name));f.close()
        png,csv=paths
        render_time_height(data,point,png)
        data.to_frame().to_csv(csv,index=False,encoding="utf-8-sig")
        return CommonProductResult(product="windgram_height_research",summary="Время × высота · 0–4000 гп.м над рельефом модели · эксперимент",
             attachments=[ProductAttachment("image",png,png.name,"Ветер и RH · нативная высота","image/png"),
                          ProductAttachment("file",csv,csv.name,"Нативные значения и время","text/csv")],
             metadata={"experimental":True,"model":"GFS 0.25","run_date":run.date,"run_cycle":run.cycle,
                       "source":"NOMADS","grid_lat":data.grid_lat,"grid_lon":data.grid_lon,"leads":data.leads,
                       "vertical_domain_gpm":[0,4000],"requested_pressure_levels_hpa":data.levels_hpa,
                       "height_coordinate":"Zg minus model surface Zg (gpm)","horizontal_coordinate":"valid UTC",
                       "wind_visual_version":WIND_VISUAL_VERSION})
    except Exception:
        for p in paths:p.unlink(missing_ok=True)
        raise
