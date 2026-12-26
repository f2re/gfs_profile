"""Offline linked plan and section. All classifications come from the computed cube."""
from __future__ import annotations

from base64 import b64encode
import json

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


def viewer_html(cube, lat, lon, name, subtitle, *, settings="") -> bytes:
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
        v=_meteorology(cube.v), temp=_meteorology(cube.temp_c),
    )
    # HTML parses script end tags even inside a JS string. Treat all labels as plain text.
    payload = json.dumps(data, allow_nan=False, separators=(",", ":")).replace("<", r"\u003c")
    return _PAGE.replace("@background@", image).replace("@cube@", payload).encode("utf-8")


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
#map{background:url(data:image/png;base64,@background@) center/cover;margin:10px auto;border-radius:8px}
select,button{font:inherit;font-weight:600;border:1px solid #cad6de;border-radius:7px;background:white;color:inherit;cursor:pointer;padding:6px 9px;min-height:36px}
#dirs{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:6px;margin:10px 0}
#dirs button{font-size:12px;padding:3px 0 7px;line-height:1.4;position:relative;overflow:hidden}
#dirs span{position:absolute;left:0;right:0;bottom:0;height:5px}
button b{display:block;font-size:15px}button[aria-pressed=true]{color:white;background:#18354a;border-color:#18354a}
button:hover{border-color:#1b8088}#cut{margin:5px 0}
#details{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin:10px 0}
#details b{display:block;font-size:17px;letter-spacing:-.02em}
#status{margin-top:8px;padding:9px;border-radius:6px;font-weight:650;background:#f1f5f6;font-size:14px;border-left:6px solid}
footer{margin:14px 0}input{accent-color:#18354a}input[type=range]{min-width:80px;flex:1}
label{font-weight:600;font-size:14px}#share{margin:4px 0 14px;font-size:13px}
#link{margin-top:10px;border-top:1px solid #dbe3e6;padding-top:10px}
#link p{margin-top:6px}#levels{display:flex;flex-wrap:wrap;gap:5px;align-items:center}
#levels button{font-size:13px;padding:3px 8px;min-height:31px;border-bottom:3px solid}#trace{vertical-align:middle;width:17px;height:17px}
#angle{margin:5px 0}#trace:disabled+span{color:#7c8b94}
@media(max-width:850px){main{grid-template-columns:1fr}body{padding:12px}article{padding:12px}
section{gap:6px 12px}#details b{font-size:16px}h2{font-size:17px}#share{justify-content:flex-start}}
</style></head>
<body>
<header><div><h1 id="place"></h1><p id="centre"></p></div><b id="time"></b></header>
<section id="legend"></section>
<noscript>Для просмотра интерактивной карты откройте этот файл в браузере с JavaScript.</noscript>
<main>
<article>
<div class="row"><h2>Высота над землёй</h2><select id="level" aria-label="Высота над землёй"></select></div>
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
<div class="row"><small>Высота, м</small><small>Удаление, км · К центру →</small></div>
<canvas id="cut" width="1320" height="540" aria-label="Высотный разрез выбранного азимута"></canvas>
<div class="row"><label for="dist" id="range"></label><input type="range" id="dist" min="0" dir="rtl"></div>
<div id="status" aria-live="polite"></div><div id="details"></div>
<p class="hint">Выберите ячейку разреза, чтобы изменить высоту и удаление. Отрицательная встречная составляющая означает попутный ветер.</p>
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
const pct=v=>v>0&&v<.0005?'<0,1%':v<1&&v>.9995?'>99,9%':fmt(v*100)+'%';
const point=(i,a,j)=>(i*n+a)*D+j, bearing=(i,a)=>(i*30-15+(a+.5)*30/n+360)%360;
let sector=0, sub=n>>1, h=data.selected, d=(D-1)>>1;
el('place').textContent='Направления подлёта · '+data.title;
el('centre').textContent='Центр '+fmt(data.lat,4)+'°, '+fmt(data.lon,4)+'° · '+radius+' км · шаг 10 км';
el('time').textContent=data.subtitle;
el('tip').textContent='Нажмите на карту, чтобы выбрать азимут и удаление. Окружности через '+step+' км. Штриховка обозначает Cb, ливни, грозы или ОЯП в столбе. Точки отмечают неполные данные.';
el('source').textContent='Внизу учтены ветер на 10 м, температура на 2 м и явления в столбе. Разрешение модели ограничивает детализацию. Цвет не определяет допуск к полёту. NOAA/NCEP GFS'+(data.layers?' · Natural Earth':' · Схема без географического фона');
if(data.settings){
 const row=document.createElement('p');row.textContent='Настройки расчёта · '+data.settings;
 el('source').append(row)
}
function swatch(parent,label,color){
 const item=document.createElement('span'), chip=document.createElement('i');
 chip.style.background=color;item.append(chip,label);parent.append(item);
}
for(const k of [4,3,1,2,0])swatch(el('legend'),names[k],pal[k]);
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
const rgb=pal.map(s=>[1,3,5].map(i=>parseInt(s.slice(i,i+2),16)));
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
  const v=rank[p*H+h],x=i%1440,y=(i/1440)|0;
  const hatch=column[p]&1&&(x+y)%15<3;
  const dot=(v&8||column[p]&2)&&x%12<4&&y%12<4;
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
 if(trace.checked&&!trace.disabled){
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
function section(){
 const c=cut.getContext('2d');
 c.clearRect(0,0,1320,540);c.font='30px system-ui';c.textAlign='right';c.textBaseline='middle';
 for(let k=0;k<H;k++){
  const top=8+(H-k-1)*y;
  c.fillStyle=ink;if(k%4===0)c.fillText(heights[k],82,top+y/2);
  for(let j=0;j<D;j++){
   const p=point(sector,sub,j),v=rank[p*H+k],left=92+(D-j-1)*w;
   c.fillStyle=pal[v&7];c.fillRect(left,top,w-1,y-1);
   if(column[p]&1){
    c.beginPath();c.moveTo(left,top+y);c.lineTo(left+w,top);c.strokeStyle=ink;c.lineWidth=2;c.stroke()
   }
   if(v&8||column[p]&2){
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
  const stops=[];let s=0;
  for(const k of [4,3,1,2,0]){
   const t=s+100*data.shares[i][h][k];stops.push(pal[k]+' '+s+'% '+t+'%');s=t
  }
  b.lastChild.style.background='linear-gradient(90deg,'+stops.join(',')+')'
 });
 el('title').textContent='Сектор № '+num(sector)+' · '+az(sector);
 el('area').textContent='Доли площади на '+heights[h]+' м';
 const shares=data.shares[sector][h];el('share').replaceChildren();
 for(const k of [4,3,1,2,0])if(shares[k]||k===4||k===1){
  swatch(el('share'),['Вне оценки','Нет сигнала','Пропуски','Средний','Сильный'][k]+' '+pct(shares[k]),pal[k])
 }
 const p=point(sector,sub,d),i=p*H+h,v=rank[i],bits=reasons.getUint16(i*2,true);
 const u=number(U,i),north=number(V,i),t=number(T,i),course=courses.getUint16(p*2,true)/100%360;
 const a=course*tau/360,head=-u*Math.sin(a)-north*Math.cos(a),cross=Math.abs(u*Math.cos(a)-north*Math.sin(a));
 el('bearing').textContent='Разрез · '+fmt(bearing(sector,sub))+'°';
 el('range').textContent=radii[d]+' км · '+heights[h]+' м';
 const labels=data.labels.filter((s,k)=>bits&(1<<k));
 if(column[p]&1)labels.push('сигнал в столбе');
 if(v&8||column[p]&2)labels.push('данные неполны');
 el('status').style.borderColor=pal[v&7];el('status').textContent=[names[v&7],...labels].join(' · ');
 el('details').replaceChildren();
 for(const [label,value,unit] of [['Встречный',head,' м/с'],['Боковой',cross,' м/с'],['Температура',t,' °C'],
          ['Ветер от',u||north?(Math.atan2(-u,-north)*360/tau+360)%360:NaN,'°'],
          ['Скорость',Math.hypot(u,north),' м/с'],['Курс к центру',course,'°']]){
  const item=document.createElement('div'), title=document.createElement('small'), reading=document.createElement('b');
  title.textContent=label;reading.textContent=Number.isFinite(value)?fmt(value)+unit:'—';
  item.append(title,reading);el('details').append(item)
 }
}
level.onchange=()=>{h=+level.value;show()};dist.oninput=()=>{d=+dist.value;show()};
angle.oninput=()=>{sub=+angle.value;show()};trace.onchange=show;
const clamp=(i,k)=>Math.max(0,Math.min(k-1,i));
cut.onclick=e=>{
 d=clamp(D-1-Math.floor((1320*e.offsetX/cut.clientWidth-92)/w),D);
 h=clamp(H-1-Math.floor((540*e.offsetY/cut.clientHeight-8)/y),H);show()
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
show()
</script></body></html>"""
