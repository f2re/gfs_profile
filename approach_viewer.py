"""Offline linked plan and section. All classifications come from the computed cube."""
from __future__ import annotations

from base64 import b64encode
from datetime import timezone
import json
from html import escape

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from approach_render import LOCK, PALETTE, _cities, _interval, _png, _ray, _region


def _background(lat, lon, radius):
    with LOCK:
        fig = Figure(figsize=(10, 10), dpi=118)
        FigureCanvasAgg(fig)
        ax = fig.add_axes([0, 0, 1, 1])
        bbox, project, layers = _region(ax, lat, lon, radius)
        _cities(ax, bbox, project, radius, [_ray(i) for i in range(0, 360, 30)])
        return b64encode(_png(fig)).decode("ascii"), bool(layers)


def _pack(values, dtype="u1"):
    return b64encode(np.asarray(values, dtype=dtype).tobytes()).decode("ascii")


def _meteorology(values):
    # Hundredths are enough for a one-decimal readout. Never reclassify these values.
    return _pack(np.where(np.isfinite(values), np.rint(values * 100), -32768), "<i2")


_VOLUME = ("cloud_pct", "lwc_gm3", "icing_index", "shear_ms_km")
_COLUMN = ("ceiling_m", "vis_m", "precip_mmh", "gust_ms", "conv_mmh", "cape_jkg", "terrain_m")
_FLAGS = ("icing", "turbulence", "cb", "showers", "thunder", "severe", "fog", "mist", "blizzard")


def _weather(cube):
    """Keep absence of a ceiling (+inf), missing data (NaN) and zero distinct."""
    fields = getattr(cube, "weather", None) or {}
    packed = {}
    for key in (*_VOLUME, *_COLUMN, *_FLAGS):
        if key not in fields:
            continue
        values = np.asarray(fields[key], dtype=float)
        if values.shape != cube.ranks.shape:
            raise ValueError(f"Неверная размерность поля {key}")
        if key not in (*_VOLUME, "icing", "turbulence"):
            # Surface and whole-column fields have one value per location.
            values = values[..., 0]
        if key in _FLAGS:
            packed[key] = _pack(np.where(np.isin(values, (0, 1)), values, 255))
        else:
            packed[key] = _pack(values, "<f4")
    return packed


def _track(track):
    """Only include the sampled section used by the offline viewer."""
    if track is None:
        return None
    start = track["start"]
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    result = dict(start=int(start.timestamp()*1000))
    for key in ("speed", "climb", "descent"):
        result[key] = float(track[key])
    for key in ("height", "km", "sector", "severity"):
        result[key] = np.asarray(track[key], dtype=int).tolist()
    for key in ("azimuth", "elapsed"):
        result[key] = np.asarray(track[key], dtype=float).round(4).tolist()
    # Whole percentages for display. Each diagnostic uses two bits (no, yes, missing).
    cloud = np.asarray(track["cloud_pct"], dtype=float)
    result["cloud"] = _pack(np.where(np.isfinite(cloud), np.rint(cloud), 255))
    flags = np.zeros_like(cloud, dtype="u1")
    for key, shift in (("icing", 0), ("turbulence", 2)):
        values = np.asarray(track[key], dtype=float)
        flags |= np.where(np.isin(values, (0, 1)), values, 2).astype("u1") << shift
    result["flags"] = _pack(flags)
    result["base"] = _pack(track["ceiling_m"], "<f4")
    return result


def _time_rows(rows):
    return [dict(sector=int(r["sector"]), height=int(r["height"]), status=r["status"],
                 code=r["code"], reason=r["reason"], selected=bool(r["selected"]),
                 focus=bool(r["focus"]), km=None if r["km"] is None else int(r["km"]),
                 track=_track(r["track"])) for r in rows]


def viewer_html(cube, lat, lon, name, subtitle, *, settings="", time_png=b"", timing="", rows=None) -> bytes:
    """No external URLs, remote scripts, model requests or browser storage."""
    radius = int(cube.radii[-1])
    image, layers = _background(lat, lon, radius)
    data = dict(
        title=str(name), subtitle=str(subtitle), settings=settings, lat=float(lat), lon=float(lon),
        layers=layers, palette=PALETTE, radius=radius, step=_interval(radius),
        radii=cube.radii.tolist(), edges=cube.edges.tolist(), heights=cube.heights.tolist(),
        selected=int(cube.selected), n=cube.ranks.shape[1], labels=list(cube.labels),
        ranks=_pack(cube.ranks | (cube.incomplete.astype("u1") << 3)),
        column=_pack(cube.column_warn.astype("u1") | (cube.column_missing.astype("u1") << 1)),
        shares=np.nan_to_num(cube.shares).tolist(), paths=cube.paths.tolist(),
        traces=cube.traces.tolist(), course=_pack(np.rint(cube.courses % 360 * 100), "<u2"),
        reasons=_pack(cube.reason_bits, "<u2"), u=_meteorology(cube.u),
        v=_meteorology(cube.v), temp=_meteorology(cube.temp_c), weather=_weather(cube),
    )
    if rows:
        data["rows"] = _time_rows(rows)
        data["timing"] = timing
    # HTML parses script end tags even inside a JS string. Treat all labels as plain text.
    payload = json.dumps(data, allow_nan=False, separators=(",", ":")).replace("<", r"\u003c")
    panel = ""
    if rows:
        panel = _TIME_PANEL
    elif time_png:
        panel = ('<details><summary>По времени · открыть карту и вертикальный разрез</summary>'
                 f'<p>{escape(timing)}</p><img alt="Связность с изменением высоты" '
                 f'src="data:image/png;base64,{b64encode(time_png).decode("ascii")}"></details>')
    elif timing:
        panel = f'<p class="note">{escape(timing)}</p>'
    return (_PAGE.replace("@background@", image).replace("@timing@", panel)
            .replace("@timed_css@", _TIME_CSS if rows else "")
            .replace("@timed_js@", _TIME_JS if rows else "")
            .replace("@cube@", payload).encode("utf-8"))


_PAGE = r"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:">
<title>Направления подлёта · GFS</title>
<style>
*{box-sizing:border-box}
body{margin:0 auto;max-width:1460px;background:#f3f6f7;color:#18354a;font:15px/1.4 system-ui,sans-serif;padding:20px 3vw;overflow-wrap:anywhere}
h1,h2,p{margin:0}h1{font-size:clamp(24px,2.2vw,34px);letter-spacing:-.035em}h2{font-size:19px;letter-spacing:-.02em}
header,section,.row{display:flex;align-items:center;gap:8px;justify-content:space-between;flex-wrap:wrap}
header{margin:0 0 12px}header p,small,footer,.hint{color:#506779;font-size:13px}
section{justify-content:flex-start;gap:6px 18px;font-size:13px;padding-bottom:14px;font-weight:600}
i{display:inline-block;width:13px;height:13px;border-radius:3px;margin-right:5px;vertical-align:-2px}
main{display:grid;grid-template-columns:1.03fr 1fr;gap:16px;align-items:start}
article{background:white;border:1px solid #dbe3e6;border-radius:14px;min-width:0;padding:16px 18px}
canvas{width:100%;display:block;cursor:crosshair;touch-action:manipulation}
#map,#time-map{background:url(data:image/png;base64,@background@) center/cover;margin:10px auto;border-radius:8px}
select,button{font:inherit;font-weight:600;border:1px solid #cad6de;border-radius:7px;background:white;color:inherit;cursor:pointer;padding:6px 9px;min-height:36px}
#dirs{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:6px;margin:10px 0}
#dirs button{font-size:12px;padding:3px 0 7px;line-height:1.4;position:relative;overflow:hidden}
#dirs span{position:absolute;left:0;right:0;bottom:0;height:5px}
button b{display:block;font-size:15px}button[aria-pressed=true]{color:white;background:#18354a;border-color:#18354a}
button:hover{border-color:#1b8088}#cut{margin:5px 0}
#details,#aloft,#surface{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin:10px 0}
#details b,#aloft b,#surface b{display:block;font-size:17px;letter-spacing:-.02em}
#status{margin-top:8px;padding:9px;border-radius:6px;font-weight:650;background:#f1f5f6;font-size:14px;border-left:6px solid}
details,.note{border-radius:10px;margin-bottom:14px;padding:10px 14px;background:#dfeeea}
summary{font-weight:650;cursor:pointer}
details img{max-width:100%;display:block;margin:10px auto}
details p{white-space:pre-line;margin-top:12px}
nav{display:flex;gap:5px;flex-wrap:wrap;margin-bottom:10px}
nav button{font-size:14px;padding:6px 13px}
#meteorology{margin-bottom:10px}
#meteorology h3{font-size:14px;margin:10px 0 4px;padding-top:9px;border-top:1px solid #dbe3e6}
#meteorology p{font-size:13px;margin:4px 0}
#aloft,#surface{gap:5px}
#aloft b,#surface b{font-size:15px}
#share{justify-content:flex-start;gap:4px 14px}
#level:disabled{opacity:.6}
[hidden]{display:none!important}
footer{margin:14px 0}input{accent-color:#18354a}input[type=range]{min-width:80px;flex:1}
label{font-weight:600;font-size:14px}#share{margin:4px 0 14px;font-size:13px}
#link{margin-top:10px;border-top:1px solid #dbe3e6;padding-top:10px}
#link p{margin-top:6px}#levels{display:flex;flex-wrap:wrap;gap:5px;align-items:center}
#levels button{font-size:13px;padding:3px 8px;min-height:31px;border-bottom:3px solid}#trace{vertical-align:middle;width:17px;height:17px}
#angle{margin:5px 0}#trace:disabled+span{color:#7c8b94}
@media(max-width:850px){main{grid-template-columns:1fr}body{padding:12px}article{padding:12px}
nav{display:grid;grid-template-columns:repeat(2,1fr)}nav button{padding:4px}section{gap:6px 12px}#details b,#aloft b,#surface b{font-size:16px}h2{font-size:17px}#share{justify-content:flex-start}}
@timed_css@
</style></head>
<body>
<header><div><h1 id="place"></h1><p id="centre"></p></div><b id="time"></b></header>
@timing@
<nav id="layers" aria-label="Слой карты и разреза" hidden></nav>
<section id="legend"></section>
<noscript>Для просмотра интерактивной карты откройте этот файл в браузере с JavaScript.</noscript>
<main>
<article>
<div class="row"><h2 id="map-title">Высота над землёй</h2><select id="level" aria-label="Высота над землёй"></select></div>
<canvas id="map" width="1440" height="1440" aria-label="Карта с выбором азимута и удаления"></canvas>
<p class="hint" id="tip"></p>
<div id="link">
<div class="row"><b id="connection"></b><label><input type="checkbox" id="trace"><span>Показать линию</span></label></div>
<p class="hint" id="levels"></p>
<p class="hint">Сплошная линия соединяет ячейки без сильного сигнала от края сектора до центра на одной высоте над землёй. Пунктир показывает выбранный разрез. Это проверка по сетке, без учёта манёвренности и изменения погоды во времени. Для навигации не предназначена.</p>
</div>
</article>
<article>
<div class="row"><h2 id="title"></h2><small id="area"></small></div>
<div id="dirs"></div><div class="row" id="share"></div>
<div class="row"><label for="angle" id="bearing"></label><input type="range" id="angle" min="0"></div>
<div class="row"><small id="axis">Высота, м</small><small>Удаление, км · К центру →</small></div>
<canvas id="cut" width="1320" height="540" aria-label="Высотный разрез выбранного азимута"></canvas>
<div class="row"><label for="dist" id="range"></label><input type="range" id="dist" min="0" dir="rtl"></div>
<div id="status" aria-live="polite"></div><div id="details"></div>
<div id="meteorology" hidden>
<div id="vertical"><h3 id="alt-heading"></h3><div id="aloft"></div>
<p class="hint" id="diagnosis"></p></div>
<h3 id="surface-title">Весь столб и поверхность</h3><div id="surface"></div>
<p id="events"></p><p id="unknown" class="hint"></p>
</div>
<p class="hint" id="select-note"></p>
</article>
</main>
<footer id="source"></footer>
<script>
"use strict";
const data=@cube@;
const el=id=>document.getElementById(id), map=el('map'), cut=el('cut'), level=el('level');
const dist=el('dist'), angle=el('angle'), trace=el('trace'), pal=data.palette;
const {n,heights,radii,edges,radius,step}=data,H=heights.length,D=radii.length;
const names=['Неприменимо','Нет срабатываний','Нет оценки','Средний сигнал','Сильный сигнал'];
const bytes=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));
const words=s=>new DataView(bytes(s).buffer);
const rank=bytes(data.ranks), column=bytes(data.column), reasons=words(data.reasons), courses=words(data.course);
const U=words(data.u), V=words(data.v), T=words(data.temp);
const number=(field,j)=>{const v=field.getInt16(2*j,true);return v===-32768?NaN:v/100};
const ink='#18354a', tau=2*Math.PI, R=720/1.26;
const num=i=>String(i+1).padStart(2,'0'), az=i=>String(i*30).padStart(3,'0')+'°';
const fmt=(v,digits=1)=>Number.isFinite(v)?v.toFixed(digits).replace('.',','):'—';
const pct=v=>v>0&&v<.0005?'<0,1%':v<1-1e-10&&v>.9995?'>99,9%':fmt(v*100)+'%';
const point=(i,a,j)=>(i*n+a)*D+j, bearing=(i,a)=>(i*30-15+(a+.5)*30/n+360)%360;
let sector=0, sub=n>>1, h=data.selected, d=(D-1)>>1;
el('place').textContent='Направления подлёта · '+data.title;
el('centre').textContent='Центр '+fmt(data.lat,4)+'°, '+fmt(data.lon,4)+'° · '+radius+' км · шаг 10 км';
el('time').textContent=data.subtitle;
const guide='Нажмите на карту, чтобы выбрать азимут и удаление. Окружности через '+step+' км. Штриховка обозначает Cb, ливни, грозы или ОЯП в столбе. Точки отмечают неполные данные.';
el('source').textContent='Внизу учтены ветер на 10 м, температура на 2 м и явления в столбе. Разрешение модели ограничивает детализацию. Цвет не определяет допуск к полёту. NOAA/NCEP GFS'+(data.layers?' · Natural Earth':' · Схема без географического фона');
if(data.settings){
 const row=document.createElement('p');row.textContent='Настройки расчёта · '+data.settings;
 el('source').append(row)
}
function swatch(parent,label,color){
 const item=document.createElement('span'), chip=document.createElement('i');
 chip.style.background=color;item.append(chip,label);parent.append(item);
}
const wx=data.weather||{}, field={}, flags={};
for(const [key,raw] of Object.entries(wx)){
 if(['cloud_pct','lwc_gm3','icing_index','shear_ms_km','ceiling_m','vis_m','precip_mmh',
     'gust_ms','conv_mmh','cape_jkg','terrain_m'].includes(key)){
  field[key]=words(raw)
 }else flags[key]=bytes(raw)
}
const value=(key,i)=>field[key]?.getFloat32(4*i,true)??NaN;
const flag=(key,i)=>flags[key]?.[i]??255;
const missing='#95A3B2';
const layers={
 rank:{title:'Общая оценка',colors:pal,labels:names,order:[4,3,1,2,0]},
 cloud:{title:'Облачность',colors:['#EEF5F6','#B6DCE4','#73B3CD','#417FA7','#21476B',missing],
        labels:['0%','>0 и <25%','25–<50%','50–<75%','75–100%','Нет данных']},
 ice:{title:'Обледенение',colors:['#EBF3F5','#B4D5F0','#789BD5','#5D60BA','#48347D','#D45A3A',missing],
      labels:['Нет сигнала','SFIP >0 и <25','25–<50','50–<75','75–100','Замерзающий дождь','Нет данных']},
 base:{title:'ВНГО',colors:['#7E4162','#C16E64','#E2AB56','#A2BFC5','#456F86','#EFF4F4',missing],
       labels:['<200 м','200–400 м','>400 и <1000 м','1000–<2000 м','≥2000 м','Потолка нет','Нет данных']}
};
let layer='rank',scheme=layers.rank,colors=pal,indices=rank,rgb;
function layerBin(p,k){
 const j=p*H+k;
 if(layer==='base'){
  const z=value('ceiling_m',p);
  return z===Infinity?5:!Number.isFinite(z)||z<0?6:z<200?0:z<=400?1:z<1000?2:z<2000?3:4
 }
 if(layer==='cloud'){
  const c=value('cloud_pct',j);
  return c<0||c>100||!Number.isFinite(c)?5:c===0?0:c<25?1:c<50?2:c<75?3:4
 }
 const signal=flag('icing',j),score=value('icing_index',j);
 if(signal===0)return 0;
 if(signal!==1)return 6;
 if(k===0)return 5;
 return score>0&&score<=100?(score<25?1:score<50?2:score<75?3:4):6
}
function chooseLayer(key){
 layer=key;scheme=layers[key];colors=scheme.colors;
 rgb=colors.map(s=>[1,3,5].map(i=>parseInt(s.slice(i,i+2),16)));
 indices=layer==='rank'?rank:Uint8Array.from({length:rank.length},(_,i)=>layerBin(Math.floor(i/H),i%H));
 for(const b of el('layers').children)b.setAttribute('aria-pressed',b.dataset.layer===key);
 el('legend').replaceChildren();
 for(const k of scheme.order||colors.keys())swatch(el('legend'),scheme.labels[k],colors[k]);
 const base=key==='base';
 el('map-title').textContent=base?'ВНГО над землёй · весь столб':'Высота над землёй';
 el('axis').textContent=base?'ВНГО, м':'Высота, м';
 el('details').hidden=el('vertical').hidden=level.hidden=base;
 cut.height=base?164:540;
 el('link').hidden=key!=='rank';
 el('tip').textContent=key==='rank'?guide:'Пунктир показывает разрез. Окружности через '+step+' км. '+{
   cloud:'Доля облачности на выбранной высоте. В нижнем ряду могут отсутствовать данные.',
   ice:'SFIP — модельный индекс от 0 до 100. Его значения не являются вероятностью. Нижний ряд показывает замерзающий дождь.',
   base:'Одна высота потолка на каждый столб. Полоса показывает ВНГО вдоль выбранного азимута. Границы цветовой шкалы фиксированы.'
 }[key];
 el('select-note').textContent=base?'Выберите удаление на полосе ВНГО или на карте.':
   'Выберите ячейку разреза, чтобы изменить высоту и удаление. Отрицательная встречная составляющая означает попутный ветер.';
 cut.setAttribute('aria-label',base?'Высота нижней границы облаков по удалению':'Высотный разрез выбранного азимута')
}
for(const [key,ok] of [['rank',true],['cloud',field.cloud_pct],['ice',flags.icing],['base',field.ceiling_m]]){
 if(!ok)continue;
 const b=document.createElement('button');b.dataset.layer=key;b.textContent=layers[key].title;
 b.onclick=()=>{chooseLayer(key);show()};el('layers').append(b)
}
el('layers').hidden=el('layers').children.length===1;
el('meteorology').hidden=!Object.keys(wx).length;
function coverage(s){
 if(layer==='rank')return data.shares[s][h];
 const result=colors.map(()=>0);
 for(let a=0;a<n;a++)for(let j=0;j<D;j++){
  result[indices[point(s,a,j)*H+h]]+=(edges[j+1]**2-edges[j]**2)/(radius**2*n)
 }
 return result
}
angle.max=n-1;dist.max=D-1;
heights.forEach((alt,k)=>level.add(new Option(alt+' м'+(k?'':' · поверхность'),k)));
for(let i=0;i<12;i++){
 const b=document.createElement('button'), label=document.createElement('b');
 label.textContent=num(i);b.append(label,az(i),document.createElement('span'));
 b.onclick=()=>{sector=i;sub=n>>1;show()};el('dirs').append(b);
}
// Precomputed pixel-to-bin lookup avoids anti-alias seams and extra map downloads.
const cm=map.getContext('2d'), raster=cm.createImageData(1440,1440);
const grid=new Int32Array(1440*1440).fill(-1);

const bins=new Uint16Array(10001);
for(let j=0,k=0;j<=10000;j++){while(k<D-1&&j*radius/10000>=edges[k+1])k++;bins[j]=k}
for(let y=0;y<1440;y++)for(let x=0;x<1440;x++){
 const u=x-719.5,v=719.5-y,r=Math.sqrt(u*u+v*v)/R;
 if(r>1)continue;
 const arc=(Math.atan2(u,v)/tau+1+1/24)%1;
 grid[y*1440+x]=Math.floor(arc*12*n)*D+bins[Math.round(r*10000)]
}
function plan(){
 const c=cm,pixels=raster.data;
 for(let i=0;i<grid.length;i++){
  const p=grid[i];if(p<0)continue;
  const v=indices[p*H+h],x=i%1440,y=(i/1440)|0;
  const hatch=layer==='rank'&&column[p]&1&&(x+y)%15<3;
  const dot=layer==='rank'&&(v&8||column[p]&2)&&x%12<4&&y%12<4;
  const color=hatch||dot?[32,48,62]:rgb[v&7],k=i*4;
  pixels[k]=color[0];pixels[k+1]=color[1];pixels[k+2]=color[2];
  pixels[k+3]=hatch||dot?225:Math.floor(p/(D*n))===sector?188:146
 }
 c.putImageData(raster,0,0);c.save();c.translate(720,720);
 c.textAlign='center';c.textBaseline='middle';
 for(let j=step;j<radius;j+=step){
  c.beginPath();c.arc(0,0,j*R/radius,0,tau);c.strokeStyle='#17344988';c.lineWidth=2;c.setLineDash([6,7]);c.stroke()
 }
 c.setLineDash([]);
 for(let m=1;m<=12;m++){
  const i=(sector+m)%12,a=tau*i/12-Math.PI/2;
  c.beginPath();c.moveTo(0,0);c.arc(0,0,R,a-tau/24,a+tau/24);c.closePath();
  c.strokeStyle=i===sector?ink:'#ffffffdb';c.lineWidth=i===sector?5:2;c.stroke();
  const x=1.12*R*Math.cos(a),y=1.12*R*Math.sin(a);
  c.beginPath();c.roundRect(x-77,y-32,154,64,12);c.fillStyle=i===sector?ink:'#fff';c.fill();
  c.lineWidth=2;c.strokeStyle=ink;c.stroke();c.fillStyle=i===sector?'#fff':ink;
  c.font='bold 29px system-ui';c.fillText(num(i)+'  '+az(i),x,y)
 }
 const a=bearing(sector,sub)*tau/360;
 c.beginPath();c.moveTo(0,0);c.lineTo(R*Math.sin(a),-R*Math.cos(a));
 c.strokeStyle=ink;c.lineWidth=3;c.setLineDash([11,8]);c.stroke();c.setLineDash([]);
 if(layer==='rank'&&trace.checked&&!trace.disabled){
  c.beginPath();
  data.traces[sector][h].forEach((q,j)=>{
   const b=bearing(sector,q)*tau/360,r=radii[j]*R/radius;
   c.lineTo(r*Math.sin(b),-r*Math.cos(b))
  });
  c.lineJoin='round';c.strokeStyle='white';c.lineWidth=13;c.stroke();
  c.strokeStyle='#14374f';c.lineWidth=7;c.stroke()
 }
 const r=radii[d]*R/radius;
 c.beginPath();c.arc(r*Math.sin(a),-r*Math.cos(a),14,0,tau);c.fillStyle=ink;
 c.fill();c.strokeStyle='white';c.lineWidth=5;c.stroke();c.restore()
}
const w=1210/D,y=480/H;
function ceilingStrip(c){
 c.clearRect(0,0,1320,164);c.font='29px system-ui';c.textAlign='center';c.textBaseline='middle';
 for(let j=0;j<D;j++){
  const p=point(sector,sub,j),left=92+(D-j-1)*w,z=value('ceiling_m',p);
  c.fillStyle=colors[indices[p*H]];c.fillRect(left,46,w-1,64);
  if(j!==D-1&&(radii[j]%step||radius-radii[j]<step*.65))continue;
  c.fillStyle=ink;c.fillText(z===Infinity?'нет':fmt(z,0),left+w/2,20);
  c.fillText(radii[j],left+w/2,140)
 }
 c.fillStyle=ink;c.fillText('м',35,20);c.fillText('км',35,140);
 c.strokeStyle=ink;c.lineWidth=4;c.strokeRect(92+(D-d-1)*w,46,w,64)
}
function section(){
 const c=cut.getContext('2d');
 if(layer==='base'){ceilingStrip(c);return}
 c.clearRect(0,0,1320,540);c.font='30px system-ui';c.textAlign='right';c.textBaseline='middle';
 for(let k=0;k<H;k++){
  const top=8+(H-k-1)*y;
  c.fillStyle=ink;if(k%4===0)c.fillText(heights[k],82,top+y/2);
  for(let j=0;j<D;j++){
   const p=point(sector,sub,j),v=indices[p*H+k],left=92+(D-j-1)*w;
   c.fillStyle=colors[v&7];c.fillRect(left,top,w-1,y-1);
   if(layer==='rank'&&column[p]&1){
    c.beginPath();c.moveTo(left,top+y);c.lineTo(left+w,top);c.strokeStyle=ink;c.lineWidth=2;c.stroke()
   }
   if(layer==='rank'&&(v&8||column[p]&2)){
    c.fillStyle=ink;c.fillRect(left+w/2-2,top+y/2-2,4,4)
   }
  }
 }
 c.textAlign='center';c.fillStyle=ink;
 for(let j=0;j<D;j++){
  if(j!==D-1&&(radii[j]%step||radius-radii[j]<step*.65))continue;
  c.fillText(radii[j],92+(D-j-.5)*w,518)
 }
 const left=92+(D-d-1)*w,top=8+(H-h-1)*y;
 c.strokeStyle=ink;c.lineWidth=4;c.strokeRect(left,8,w,480);c.strokeRect(92,top,1210,y);
 c.strokeStyle='white';c.strokeRect(left+3,top+3,w-6,y-6)
}
function metric(parent,label,text){
 const item=document.createElement('div'), title=document.createElement('small'), reading=document.createElement('b');
 title.textContent=label;reading.textContent=text;item.append(title,reading);parent.append(item)
}
function measure(x,digits,unit){
 if(!Number.isFinite(x))return '—';
 if(x>0&&x<10**(-digits))return '<'+fmt(10**(-digits),digits)+unit;
 return fmt(x,digits)+unit
}
function meteo(p,i){
 if(el('meteorology').hidden)return;
 const aloft=el('aloft'),ground=el('surface'),ceiling=value('ceiling_m',p);
 const signal=f=>f===1?'есть':f===0?'нет':'—';
 aloft.replaceChildren();ground.replaceChildren();
 el('alt-heading').textContent=h?'На высоте '+heights[h]+' м':'У поверхности';
 metric(aloft,'Облачность',measure(value('cloud_pct',i),1,'%'));
 metric(aloft,'Водность',measure(value('lwc_gm3',i),4,' г/м³'));
 metric(aloft,'SFIP · 0–100',h?measure(value('icing_index',i),1,''):'—');
 metric(aloft,h?'Обледенение':'Замерз. дождь',signal(flag('icing',i)));
 metric(aloft,'Сдвиг ветра',h?measure(value('shear_ms_km',i),1,' м/с/км'):'—');
 metric(aloft,'Болтанка',h?signal(flag('turbulence',i)):'—');
 el('diagnosis').textContent=h?'Сдвиг и болтанка относятся к слою '+heights[h-1]+'–'+heights[h]+' м. SFIP — индекс, не вероятность.':
   'На 10 м используется признак замерзающего дождя GFS (CFRZR). SFIP и болтанка здесь не оцениваются.';
 metric(ground,'ВНГО',ceiling===Infinity?'нет потолка':measure(ceiling,0,' м'));
 metric(ground,'Видимость',measure(value('vis_m',p),0,' м'));
 metric(ground,'Осадки',measure(value('precip_mmh',p),2,' мм/ч'));
 if(field.gust_ms)metric(ground,'Порывы',measure(value('gust_ms',p),1,' м/с'));
 if(field.cape_jkg)metric(ground,'CAPE',measure(value('cape_jkg',p),0,' Дж/кг'));
 if(field.conv_mmh)metric(ground,'Конв. осадки',measure(value('conv_mmh',p),2,' мм/ч'));
 const terrain=value('terrain_m',p);
 el('surface-title').textContent='Весь столб и поверхность'+(Number.isFinite(terrain)?' · рельеф '+fmt(terrain,0)+' м над ур. моря':'');
 const yes=[],unknown=[];
 for(const [key,label] of Object.entries({cb:'Cb',showers:'ливень',thunder:'гроза',severe:'ОЯП',fog:'туман',mist:'дымка',blizzard:'метель'})){
  const v=flag(key,p);
  if(v===1)yes.push(label);else if(v!==0)unknown.push(label)
 }
 el('events').textContent=yes.length?'Признаки явлений · '+yes.join(', '):
     unknown.length===7?'Признаки явлений не оценены.':'По доступным полям нет сигналов явлений в столбе.';
 el('unknown').textContent=(unknown.length?'Нет данных · '+unknown.join(', ')+'. ':'')+'Прочерк означает отсутствие данных или неприменимость показателя.'
}
function show(){
 level.value=h;dist.value=d;angle.value=sub;
 const path=data.paths[sector][h];
 trace.disabled=path!==1&&path!==2;
 el('connection').textContent=h===0?'Поверхность · связь не оценивается':
   ['Разрыв по сетке до центра','До центра · с жёлтыми ячейками','До центра · только красные','Данных для оценки недостаточно'][path];
 const levels=el('levels');levels.replaceChildren('Связные уровни, м');
 heights.forEach((z,k)=>{
  const status=data.paths[sector][k];
  if(!k||![1,2].includes(status))return;
  const button=document.createElement('button');
  button.textContent=z;button.setAttribute('aria-pressed',k===h);
  button.title=status===2?'Только красные ячейки':'Есть жёлтые ячейки';
  button.style.borderBottomColor=pal[status===2?1:3];
  button.onclick=()=>{h=k;trace.checked=true;show()};levels.append(button)
 });
 if(!levels.children.length)levels.textContent='На доступных уровнях связь по сетке не установлена.';
 plan();section();
 [...el('dirs').children].forEach((b,i)=>{
  b.setAttribute('aria-pressed',sector===i);
  const stops=[],parts=coverage(i);let s=0;
  for(const k of scheme.order||colors.keys()){
   const t=s+100*parts[k];stops.push(colors[k]+' '+s+'% '+t+'%');s=t
  }
  b.lastChild.style.background='linear-gradient(90deg,'+stops.join(',')+')'
 });
 el('title').textContent='Сектор № '+num(sector)+' · '+az(sector);
 el('area').textContent=layer==='base'?'Доли площади по ВНГО':'Доли площади на '+heights[h]+' м';
 const shares=coverage(sector);el('share').replaceChildren();
 for(const k of scheme.order||colors.keys())if(shares[k]||layer==='rank'&&(k===4||k===1)){
  const labels=layer==='rank'?['Вне оценки','Нет сигнала','Пропуски','Средний','Сильный']:scheme.labels;
  swatch(el('share'),labels[k]+' · '+pct(shares[k]),colors[k])
 }
 const p=point(sector,sub,d),i=p*H+h,v=rank[i],bits=reasons.getUint16(i*2,true);
 const u=number(U,i),north=number(V,i),t=number(T,i),course=courses.getUint16(p*2,true)/100%360;
 const a=course*tau/360,head=-u*Math.sin(a)-north*Math.cos(a),cross=Math.abs(u*Math.cos(a)-north*Math.sin(a));
 el('bearing').textContent='Разрез · '+fmt(bearing(sector,sub))+'°';
 el('range').textContent=radii[d]+' км'+(layer==='base'?'':' · '+heights[h]+' м');
 meteo(p,i);
 if(layer==='base'){
  const z=value('ceiling_m',p);
  el('status').style.borderColor=colors[indices[i]];
  el('status').textContent='ВНГО · '+(z===Infinity?'нет потолка':Number.isFinite(z)?measure(z,0,' м над землёй'):'нет данных');
  return
 }
 const labels=data.labels.filter((s,k)=>bits&(1<<k));
 if(column[p]&1)labels.push('сигнал в столбе');
 if(v&8||column[p]&2)labels.push('данные неполны');
 el('status').style.borderColor=pal[v&7];el('status').textContent=[layer==='rank'?names[v&7]:'Общая оценка · '+names[v&7],...labels].join(' · ');
 el('details').replaceChildren();
 for(const [label,value,unit] of [['Встречный',head,' м/с'],['Боковой',cross,' м/с'],['Температура',t,' °C'],
          ['Ветер от',u||north?(Math.atan2(-u,-north)*360/tau+360)%360:NaN,'°'],
          ['Скорость',Math.hypot(u,north),' м/с'],['Курс к центру',course,'°']]){
  metric(el('details'),label,Number.isFinite(value)?fmt(value)+unit:'—')
 }
}
level.onchange=()=>{h=+level.value;show()};dist.oninput=()=>{d=+dist.value;show()};
angle.oninput=()=>{sub=+angle.value;show()};trace.onchange=show;
const clamp=(i,k)=>Math.max(0,Math.min(k-1,i));
cut.onclick=e=>{
 d=clamp(D-1-Math.floor((1320*e.offsetX/cut.clientWidth-92)/w),D);
 if(layer!=='base')h=clamp(H-1-Math.floor((540*e.offsetY/cut.clientHeight-8)/y),H);show()
};
map.onclick=e=>{
 const x=e.offsetX/map.clientWidth-.5,y=.5-e.offsetY/map.clientHeight,r=Math.hypot(x,y)*2.52;
 if(r>.002){
  const i=Math.floor(((Math.atan2(x,y)/tau+1+1/24)%1)*12*n);
  sector=Math.floor(i/n);sub=r<=1?i%n:n>>1
 }
 if(r<=1)d=bins[Math.round(10000*r)];
 show()
};
chooseLayer('rank');show()
@timed_js@
</script></body></html>"""


_TIME_CSS = r"""
#timed{margin:12px 0 22px}
#timed>div.row{margin-bottom:10px}
#timed .time-grid{display:grid;grid-template-columns:43% 1fr;gap:14px;align-items:start}
#timed #time-grid{display:grid;grid-template-columns:38px repeat(12,minmax(0,1fr));gap:3px;
 align-items:center;text-align:center;font-size:12px;font-variant-numeric:tabular-nums}
#time-grid button{border:0;border-radius:4px;padding:0;min-height:25px;line-height:1}
#time-grid button[aria-pressed=true],#time-grid button:hover{box-shadow:inset 0 0 0 2px #fff,0 0 0 2px #112f44;z-index:1}
#time-grid small{display:block;font-size:11px;letter-spacing:-.05em}
#time-grid .active{color:#12577a;text-decoration:underline;text-underline-offset:2px}
#time-key,#wx-key{gap:3px 12px;padding:8px 0 0;font-size:12px}
#time-grid+#time-key{display:grid;grid-template-columns:repeat(2,1fr)}
#time-summary{font-weight:650;font-size:15px;border-left:6px solid;background:#f1f5f6;padding:8px 10px;border-radius:6px;margin:7px 0}
#time-readout{display:grid;grid-template-columns:45% 1fr;align-items:center;gap:16px}
#time-map{cursor:default}
#time-facts{line-height:1.5;font-size:14px}
#time-facts small{display:block;margin-top:5px}
#time-section{margin:6px 0 3px}
#time-cursor{font-size:14px;font-weight:650;margin:5px 0}
#time-profile{border-top:1px solid #dce4e8;padding-top:10px}
#time-profile .hint,#timed article>.hint{margin-top:6px}
#time-help{white-space:pre-line}
#timed a{font-size:13px;color:#246785}
#still{margin-bottom:10px}
#wx-key i{width:18px}
#wx-key .clouds{background:linear-gradient(to right,#f4f9fc,#365d7e);width:48px}
#wx-key .ice{background:repeating-linear-gradient(135deg,#713e9e 0 2px,#fff 2px 5px)}
#wx-key .turb{background:repeating-linear-gradient(45deg,#b47d00 0 2px,#fff 2px 5px)}
#wx-key .base{background:linear-gradient(#fff 35%,#b34816 35% 65%,#fff 65%)}
#wx-key .gap{background:radial-gradient(#506779 1px,white 1px) 0 0/5px 5px}
@media(max-width:1080px){
 #timed .time-grid{grid-template-columns:45% 1fr;gap:10px}
 #timed article{padding:10px}
 #timed #time-grid{gap:2px}
 #time-grid small{font-size:10px}
 #time-readout{gap:9px}
 #time-facts,#time-facts small{font-size:12px}
}
@media(max-width:850px){#timed .time-grid{grid-template-columns:1fr}#time-readout{grid-template-columns:46% 1fr}}
@media(max-width:480px){
 #timed #time-grid{grid-template-columns:31px repeat(12,minmax(0,1fr));font-size:11px}
 #time-grid small{font-size:9px}
 #time-grid button{min-height:23px}
 #time-readout{display:block}
 #time-map{max-width:290px;margin-bottom:4px}
 #time-facts{display:grid;grid-template-columns:1fr 1fr;gap:4px 10px;font-size:13px}
 #time-key{font-size:11px}
}
"""


_TIME_PANEL = """
<div id="timed">
<div class="row"><h2>Связность с учётом времени</h2><a href="#still">К срезу на старте ↓</a></div>
<div class="time-grid">
<article>
<div class="row"><b>Начальная высота, м</b><small>№ сектора · азимут</small></div>
<div id="time-grid" aria-label="Сектор и начальная высота над землёй"></div>
<section id="time-key"></section>
<p class="hint">Выберите ячейку. Точка отмечает результат сравнения высот внутри сектора. Рамка показывает ваш выбор.</p>
</article>
<article id="time-card">
<div class="row"><h2 id="time-heading"></h2><a href="#timed">К матрице ↑</a></div>
<p id="time-summary" aria-live="polite"></p>
<div id="time-readout">
<canvas id="time-map" width="850" height="850" aria-label="Карта выбранного сектора"></canvas>
<div id="time-facts"></div>
</div>
<div id="time-profile">
<div class="row"><b>Разрез по времени · UTC</b><small>Высота над землёй, м</small></div>
<canvas id="time-section" width="1200" height="510" aria-label="Модельная цепочка и погодные явления по времени"></canvas>
<div class="row"><label for="time-step" id="time-distance"></label><input type="range" min="0" id="time-step"></div>
<p id="time-cursor"></p><p id="time-values" class="hint"></p>
<section id="wx-key">
<span><i class="clouds"></i>Облачность 0–100%</span>
<span><i class="ice"></i>Обледенение</span>
<span><i class="turb"></i>Болтанка</span>
<span><i class="base"></i>ВНГО до 5 км</span>
<span><i class="gap"></i>Пропуски</span><span>× ВНГО неизвестна</span>
</section>
<p class="hint">По двум соседним срокам модели взята меньшая ВНГО. Штриховка означает сигнал хотя бы в одном сроке. Жёлтый отрезок линии означает средний сигнал.</p>
</div>
<p class="hint">Проверка связности ячеек модели GFS. Линия не предназначена для навигации и не подтверждает возможность полёта.</p>
</article>
</div>
<p class="hint" id="time-help"></p>
</div>
<h2 id="still">Срез на момент старта</h2>
"""


_TIME_JS = r"""
{
const statuses={
 clear:['Без срабатываний','#246785'],yellow:['Средний сигнал','#EEC05A'],
 blocked:['Разрыв по сетке','#864166'],unknown:['Нет оценки','#A2AFBC']
};
const matrix=el('time-grid'),slider=el('time-step'),chart=el('time-section');
const cells=new Map(), columns=[],levels=[];
const rows=data.rows,byKey=new Map(rows.map(r=>[r.sector*10000+r.height,r]));
const label=r=>'Сектор № '+num(r.sector-1)+' · '+az(r.sector-1)+' · '+r.height+' м';
const clock=(t,j,date=false)=>{
 const iso=new Date(t.start+t.elapsed[j]*1000).toISOString();
 return date?iso.slice(8,10)+'.'+iso.slice(5,7)+' '+iso.slice(11,19):iso.slice(11,16)
};
const interval=r=>r.km===null?'':(r.status==='yellow'?'Первый жёлтый участок':'Участок')+
   ' · '+Math.min(radius,r.km+10)+' → '+r.km+' км от центра';
let active,t,cloud,flags,base,q;
el('time-help').textContent=data.timing||'';
for(const [name,color] of Object.values(statuses))swatch(el('time-key'),name,color);
matrix.append('м');
for(let s=0;s<12;s++){
 const head=document.createElement('b'),a=document.createElement('small');
 head.textContent=num(s);a.textContent=az(s);head.append(a);matrix.append(head);columns.push(head)
}
for(let k=20;k>0;k--){
 const head=document.createElement('b');head.textContent=k*250;levels[k]=head;matrix.append(head);
 for(let s=1;s<=12;s++){
  const r=byKey.get(s*10000+k*250);
  if(!r){matrix.append(document.createElement('span'));continue}
  const b=document.createElement('button'),[status,color]=statuses[r.status];
  b.style.background=color;b.style.color=['clear','blocked'].includes(r.status)?'white':ink;
  b.title=[label(r),status,r.reason,interval(r)].filter(Boolean).join(' · ');
  b.setAttribute('aria-label',b.title);b.setAttribute('aria-pressed','false');
  if(r.selected)b.textContent='●';
  b.onclick=()=>{select(r);if(matchMedia('(max-width:850px)').matches)el('time-card').scrollIntoView({block:'start'})};
  matrix.append(b);cells.set(r,b)
 }
}
function select(r){
 if(active){
  cells.get(active).setAttribute('aria-pressed','false');
  columns[active.sector-1].className=levels[active.height/250].className=''
 }
 active=r;t=r.track;cells.get(r).setAttribute('aria-pressed','true');
 columns[r.sector-1].className=levels[r.height/250].className='active';
 const [status,color]=statuses[r.status],info=el('time-facts');
 el('time-heading').textContent=label(r);
 el('time-summary').textContent=[t?'Есть связь до центра · '+status.toLowerCase():status,
   r.reason,interval(r)].filter(Boolean).join(' · ');
 el('time-summary').style.borderColor=color;
 el('time-profile').hidden=!t;info.replaceChildren();
 if(!t){
  metric(info,'Начальный сектор',num(r.sector-1)+' · '+az(r.sector-1));
  metric(info,'Высота на старте',r.height+' м над землёй');
  const p=document.createElement('p');p.className='hint';
  p.textContent='На карте выделен начальный сектор.'+(r.km===null?'':' Кольцо отмечает ближнюю границу участка по удалению. Азимут явления не определён.');
  info.append(p);miniMap();return
 }
 const last=t.km.length-1;
 cloud=bytes(t.cloud);flags=bytes(t.flags);base=words(t.base);
 metric(info,'Старт → центр · UTC',clock(t,0,true).replace(' ',' ')+' → '+clock(t,last,true).replace(' ',' '));
 metric(info,'Высота на старте → в центре',t.height[0]+' → '+t.height[last]+' м');
 metric(info,'Скорость · набор / снижение',t.speed+' км/ч · '+String(t.climb).replace('.',',')+' / '+String(t.descent).replace('.',',')+' м/с');
 metric(info,'Участки со средним сигналом',t.severity.slice(1).filter(Boolean).length+' из '+last);
 slider.max=last;slider.value=r.km===null?0:Math.max(0,t.km.indexOf(r.km));inspect()
}
function traceLine(c,xy,scale){
 c.lineJoin='round';c.lineCap='round';
 for(const [size,color] of [[13,'white'],[8,ink],[4,'#FBC13D']]){
  c.lineWidth=size*scale;c.strokeStyle=color;c.beginPath();
  xy.forEach(([x,y],j)=>{if(!j||size===4&&!t.severity[j])c.moveTo(x,y);else c.lineTo(x,y)});
  c.stroke()
 }
 const [x,y]=xy[q];c.beginPath();c.arc(x,y,10*scale,0,tau);c.fillStyle=ink;c.fill();
 c.strokeStyle='white';c.lineWidth=3*scale;c.stroke()
}
function miniMap(){
 const c=el('time-map').getContext('2d'),r=425/1.26,angle=deg=>deg*tau/360-Math.PI/2;
 const xy=(deg,km)=>[Math.cos(angle(deg))*r*km/radius,Math.sin(angle(deg))*r*km/radius];
 c.clearRect(0,0,850,850);c.save();c.translate(425,425);c.textAlign='center';c.textBaseline='middle';
 for(let k=step;k<radius;k+=step){
  c.beginPath();c.arc(0,0,r*k/radius,0,tau);c.setLineDash([5,6]);c.strokeStyle='#43677888';c.lineWidth=2;c.stroke()
 }
 c.setLineDash([]);
 for(let j=1;j<=12;j++){
  const i=(active.sector-1+j)%12,selected=j===12;
  c.beginPath();c.moveTo(0,0);c.arc(0,0,r,angle(i*30-15),angle(i*30+15));c.closePath();
  if(selected){c.fillStyle=statuses[active.status][1]+'48';c.fill()}
  c.strokeStyle=selected?ink:'#536F8577';c.lineWidth=selected?4:1.5;c.stroke();
  const [x,y]=xy(i*30,radius*1.137);
  c.beginPath();c.arc(x,y,31,0,tau);c.fillStyle=selected?ink:'#ffffffec';c.fill();
  c.fillStyle=selected?'white':ink;c.font='bold 31px system-ui';c.fillText(num(i),x,y)
 }
 if(t)traceLine(c,t.km.map((km,j)=>xy(t.azimuth[j],km)),1.55);
 else if(active.km!==null){
  c.beginPath();c.arc(0,0,Math.max(6,r*active.km/radius),0,tau);
  c.strokeStyle=statuses[active.status][1];c.lineWidth=6;c.stroke()
 }
 c.restore()
}
function crossTime(){
 const c=chart.getContext('2d'),last=t.km.length-1,x=j=>116+1020*t.elapsed[j]/t.elapsed[last];
 const y=h=>397-334*h/5000,edge=j=>j<=0?x(0):j>last?x(last):(x(j-1)+x(j))/2;
 c.clearRect(0,0,1200,510);c.font=chart.clientWidth<450?'37px system-ui':'30px system-ui';c.textBaseline='middle';
 for(let j=0;j<=last;j++){
  const a=edge(j),w=edge(j+1)-a;
  for(let k=0;k<20;k++){
   const z=(k+1)*250,top=y(z+125),h=y(z-125)-top,i=j*20+k,f=flags[i];
   const v=cloud[i]/100;
   c.fillStyle=cloud[i]===255?'#E7E9ED':'rgb('+(244-190*v)+','+(249-156*v)+','+(252-126*v)+')';
   c.fillRect(a,top,w+.5,h+.5);
   for(const sign of [-1,1]){
    if((sign<0?f&3:f>>2)!==1)continue;
    c.save();c.beginPath();c.rect(a,top,w,h);c.clip();
    c.strokeStyle=sign<0?'#6B389E':'#AD7100';c.lineWidth=3;c.beginPath();
    for(let l=-h;l<w+h;l+=11){c.moveTo(a+l,top);c.lineTo(a+l+sign*h,top+h)}
    c.stroke();c.restore()
   }
   if(cloud[i]===255||f&10){c.fillStyle='#506779';c.fillRect(a+w/2-2,top+h/2-2,4,4)}
  }
  const b=base.getFloat32(4*j,true);
  if(b>=0&&b<=5000){
   c.fillStyle='white';c.fillRect(a,y(b)-5,w,10);
   c.fillStyle='#B34816';c.fillRect(a,y(b)-3,w,6)
  }else if(Number.isNaN(b)){c.fillStyle=ink;c.textAlign='center';c.fillText('×',a+w/2,385)}
 }
 c.fillStyle=ink;c.textAlign='right';
 for(let h=0;h<=5000;h+=1000){
  c.fillText(h,98,y(h));c.fillStyle='#18354a35';c.fillRect(x(0),y(h),1020,2);c.fillStyle=ink
 }
 c.textAlign='center';let prev=-Infinity;
 const count=chart.clientWidth<450?3:5;
 for(let j=0;j<count;j++){
  const i=Math.round(last*j/(count-1)),p=x(i);
  if(j!==count-1&&(p-prev<128||x(last)-p<128))continue;
  prev=p;c.fillStyle=ink;c.fillText(clock(t,i),p,24);c.fillText(t.km[i],p,480)
 }
 c.textAlign='right';c.fillText('км',62,480);c.fillText('№',93,428);
 let start=0,group=0;
 for(let j=1;j<=last;j++){
  if(j<last&&t.sector[j]===t.sector[start])continue;
  const a=edge(start),width=edge(j===last?last+1:j)-a;
  c.fillStyle=group++%2?'#54788C':'#244C66';c.fillRect(a,408,width,40);
  c.textAlign='center';c.fillStyle='white';if(width>39)c.fillText(num(t.sector[start]-1),a+width/2,428);
  start=j
 }
 c.fillStyle='#12374d90';c.fillRect(x(q)-2,54,4,346);
 traceLine(c,t.height.map((h,j)=>[x(j),y(h)]),1.1)
}
function inspect(){
 q=+slider.value;
 const i=q*20+t.height[q]/250-1,b=base.getFloat32(q*4,true),f=flags[i];
 const signal=v=>v===1?'есть':v===0?'нет':'нет данных';
 const position=t.km[q]?'№ '+num(t.sector[q]-1)+' · '+fmt(t.azimuth[q])+'°':'Центр';
 el('time-distance').textContent=t.km[q]+' км до центра';
 el('time-cursor').textContent=clock(t,q,true)+' UTC · '+position+' · '+t.height[q]+' м';
 el('time-values').textContent='Облачность '+(cloud[i]===255?'—':cloud[i]+'%')+
   ' · обледенение '+signal(f&3)+' · болтанка '+signal(f>>2)+' · ВНГО '+(b===Infinity?'нет потолка':measure(b,0,' м'));
 miniMap();crossTime()
}
slider.oninput=inspect;
chart.onclick=e=>{
 const elapsed=(1200*e.offsetX/chart.clientWidth-116)/1020*t.elapsed[t.elapsed.length-1];
 slider.value=t.elapsed.reduce((best,v,i)=>Math.abs(v-elapsed)<Math.abs(t.elapsed[best]-elapsed)?i:best,0);
 inspect()
};
select(rows.find(r=>r.focus)||rows.find(r=>r.track)||rows[0])
}
"""
