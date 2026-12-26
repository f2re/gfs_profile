'use strict';
const el=id=>document.getElementById(id), text=(id,value)=>el(id).textContent=value;
const bytes=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));
const num=i=>String(i+1).padStart(2,'0'), az=i=>String(i*30).padStart(3,'0')+'°';
const degree=x=>Number(x.toFixed(4))===x?x.toFixed(4):String(x);
const clock=(track,j)=>new Date(track.start+track.elapsed[j]*1000).toISOString().slice(11,16);
const stamp=iso=>iso.slice(8,10)+'.'+iso.slice(5,7)+' '+iso.slice(11,16);
const ink='#12374d', tau=Math.PI*2;
const platform=location.pathname.split('/').pop();
const bridge=platform==='telegram'?window.Telegram?.WebApp:window.WebApp;
const statusKey={
 clear:['До центра без срабатываний','#246785','✓'],yellow:['До центра с жёлтыми участками','#EEC05A','≈'],
 blocked:['Путь не найден','#864166','×'],unknown:['Нет оценки','#94a6b8','?']
};
const layers={
 ranks:[['Н/П','#E9EFF3'],['Без сигн.','#D5787B'],['Пропуск','#8A9CAF'],['Средний','#F0C259'],['Сильный','#087F70']],
 icing:[['Нет','#dce8ef'],['Есть','#7045ab'],['Нет данных','#8a9caf']],
 cloud:[['0–24%','#eaf2f6'],['25–49%','#abc9df'],['50–74%','#6696bb'],['75–100%','#285372'],['Пропуск','#8a9caf']]
};
const movement=['radius','speed','climb','descent','finish','start'];
let config,point,job,data,active,t,q,fields,background,markDirection,tab='map',finding=0;
const sleep=ms=>new Promise(done=>setTimeout(done,ms));

async function api(action,body={}){
 let res;
 try{res=await fetch(location.pathname+'/'+action,{method:'POST',cache:'no-store',
  headers:{'Content-Type':'application/json'},body:JSON.stringify({...body,initData:bridge?.initData})})}
 catch{throw Error('Связь прервалась. Откройте приложение заново для проверки расчёта.')}
 const response=await res.json().catch(()=>null);
 if(!res.ok||!response)throw Error(response?.detail||'Сервер не отвечает. Попробуйте ещё раз.');
 return response;
}

function option(id,value,label){
 el(id).add(new Option(label,value));
}
function controls(){
 for(const id of ['focus','start','finish'])option(id,0,'Авто');
 for(let i=0;i<12;i++)for(const id of ['sector','focus'])option(id,i+1,num(i)+' · '+az(i));
 for(let m=250;m<=5000;m+=250)for(const id of ['alt','finish','start'])option(id,m,m+' м');
 for(const lead of config.leads)option('lead',lead,'+'+lead+' ч');
 el('lead').value=24;
 function check(k,name){
  const label=document.createElement('label'), input=document.createElement('input');
  input.type='checkbox'; input.id='use-'+k;label.append(input,name);
  return label;
 }
 for(const [k,[title,unit,min,max]] of Object.entries(config.limits)){
  const row=document.createElement('div');
  row.append(check(k,title+' · '+unit));
  for(const part of [0,1]){
   const input=document.createElement('input');
   Object.assign(input,{id:k+part,type:'number',required:true,min,max,step:'any',inputMode:'decimal'});
   input.setAttribute('aria-label',title+(part?' верхняя граница':' нижняя граница'));row.append(input);
  }
  el('limits').append(row);
 }
 for(const [k,title] of Object.entries(config.hazards))el('hazards').append(check(k,title));
}
function fill(p){
 for(const k of movement)el(k).value=p[k];
 el('focus').value=p.sector;
 for(const k of Object.keys(config.limits)){
  el(k+0).value=p[k][0];el(k+1).value=p[k][1];
 }
 for(const k of Object.keys({...config.limits,...config.hazards}))el('use-'+k).checked=!p.disabled.includes(k);
}
function parameters(){
 const values=movement.map(k=>k+'='+el(k).value);
 values.push('sector='+el('focus').value);
 for(const k of Object.keys(config.limits))values.push(k+'='+el(k+0).value+':'+el(k+1).value);
 for(const k of Object.keys({...config.limits,...config.hazards}))values.push(k+'='+(el('use-'+k).checked?'on':'off'));
 return values.join(' ');
}
function showRecent(items=[],expanded=false){
 const box=el('recent'),more=el('more-points');
 el('history').hidden=!items.length;box.replaceChildren();
 more.hidden=items.length<=4;more.setAttribute('aria-expanded',String(expanded));
 more.textContent=expanded?'Свернуть':'Все ('+items.length+')';
 more.onclick=()=>showRecent(items,!expanded);
 for(const p of items.slice(0,expanded?10:4)){
  const b=document.createElement('button'),title=document.createElement('span'),coord=document.createElement('span');
  b.type='button';title.textContent=p.label;coord.textContent=degree(p.lat)+'°, '+degree(p.lon)+'°';
  b.append(title,coord);b.dataset.id=p.id;b.setAttribute('aria-pressed',String(p.id===point?.id));
  b.onclick=()=>{choosePoint(p);if(expanded)showRecent(items,false)};
  box.append(b);
 }
}
function choosePoint(p){
 finding++;
 for(const b of el('recent').children)b.setAttribute('aria-pressed',String(p.id===b.dataset.id));
 point=p;el('query').value=p.label||[p.lat,p.lon].join(' ');
 text('coords',degree(p.lat)+'°  ·  '+degree(p.lon)+'°');
 text('places','');text('error','');
}
function edit(){
 text('error','');
 if(data){
  fill({...data.prefs,sector:active.sector,start:active.height});
  el('lead').value=data.lead;
  choosePoint(data.point);
 }
 el('sheet').showModal(); el('sheet').scrollTop=0;
}
el('edit').onclick=edit;
el('back').onclick=()=>el('sheet').close();
el('query').oninput=()=>{
 for(const b of el('recent').children)b.setAttribute('aria-pressed','false');
 finding++;point=null;text('coords','');text('places','');text('error','');
};
async function find(){
 const seq=++finding;
 text('error','');text('places','');text('coords','Ищу точку…');
 try{
  const places=await api('find',{query:el('query').value});
  if(finding!==seq)return;
  text('coords','');
  if(!places.length)throw Error('Точка не найдена. Уточните город или координаты.');
  if(places.length===1){choosePoint(places[0]);return true}
  for(const p of places){
   const b=document.createElement('button');
   b.type='button';b.textContent=p.label+' · '+degree(p.lat)+'°, '+degree(p.lon)+'°';
   b.onclick=()=>choosePoint(p);el('places').append(b);
  }
  text('error','Уточните населённый пункт.');
 }catch(err){if(seq===finding){text('coords','');text('error',err.message)}}
}
el('find').onclick=find;
el('query').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();find()}};
el('params').addEventListener('invalid',e=>{if(el('limits').contains(e.target))el('thresholds').open=true},true);
el('params').onsubmit=async e=>{
 e.preventDefault();el('run').disabled=true;
 try{
  if(!point&&!await find())return;
  const selected=point.id?{recent_id:point.id}:{point};
  const reply=await api('calculate',{...selected,lead:+el('lead').value,settings:parameters()});
  showRecent(reply.recent);
  text('save-warning',reply.remembered===false?'Не удалось сохранить точку в истории.':'');
  el('sheet').close();await waitJob(reply.id);
 }catch(err){text('error',err.message)}
 finally{el('run').disabled=false}
};
el('busy').oncancel=e=>e.preventDefault();
el('stop').onclick=async()=>{
 el('stop').disabled=true;
 try{await api('cancel',{id:job});text('progress','Останавливаю…')}
 catch(err){text('progress',err.message);el('stop').disabled=false}
};
async function waitJob(id){
 job=id;el('stop').disabled=false;
 text('progress','Проверяю доступность прогноза…');el('busy').showModal();
 try{
  for(;;){
   const s=await api('status',{id});
   if(s.state==='done')break;
   if(s.state!=='running')throw Error(s.message);
   if(!el('stop').disabled)text('progress',s.message);
   await sleep(1600);
  }
  el('stop').disabled=true;text('progress','Загружаю данные…');
  display(await api('result',{id}));
 }catch(err){
  el('busy').close();el('sheet').showModal();text('error',err.message);
 }finally{job=null;el('busy').close()}
}
function legend(id,entries){
 const box=el(id);box.replaceChildren();
 for(const [title,color] of entries){
  const span=document.createElement('span'),i=document.createElement('i');
  i.style.backgroundColor=color;span.append(i,title);box.append(span);
 }
}
function display(result){
 data=result;fields={};
 for(const k of ['ranks','partial','column','cloud','icing'])fields[k]=bytes(data[k]);
 const scale=data.ceilingScale;
 fields.ceiling=bytes(scale.bins);
 layers.ceiling=scale.labels.map((label,i)=>[label,scale.colors[i]]);
 text('ceiling-note',scale.note);
 background=new Image();
 background.onload=()=>{if(tab==='map')drawPlan()};
 background.src='data:image/png;base64,'+data.background;
 text('city',data.name);
 text('run','Сохранить и пересчитать');
 text('info',stamp(data.run)+'  +'+data.lead+' ч  →  '+stamp(data.valid)+' UTC · '+data.valid.slice(0,4));
 const p=data.prefs;
 text('foot',p.radius+' км · '+p.speed+' км/ч · ↑ '+p.climb+' / ↓ '+p.descent+' м/с · центр '+(p.finish?p.finish+' м':'авто')+
  ' · Узел GFS '+data.grid.join('°, ')+'°');
 el('view').hidden=false;
 markDirection=directionTable(data,statusKey,r=>{select(r);show('map');window.scrollTo(0,0)});
 makeMatrix();select(data.rows.find(r=>r.focus)||data.rows[0]);show(tab);
}
function show(name){
 tab=name;
 for(const b of document.querySelectorAll('nav button')){
  b.setAttribute('aria-pressed',b.dataset.tab===name);
  el(b.dataset.tab).hidden=b.dataset.tab!==name;
 }
 if(tab==='map')drawPlan();
 if(tab==='cut'&&t)inspect();
}
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>show(b.dataset.tab));
function row(s,h){return data.rows[(s-1)*20+h/250-1]}
function select(r){
 active=r;t=r.track;markDirection(r);
 el('sector').value=r.sector;el('alt').value=r.height;
 const [name,color]=statusKey[r.status];
 el('summary').style.borderColor=color;
 text('status',name+'  ·  № '+num(r.sector-1)+' · '+r.direction+' '+az(r.sector-1)+' · '+r.height+' м');
 text('why',[r.detail,r.reason.includes(', ')?(r.status==='yellow'?'На всём пути — ':'По всем вариантам — ')+r.reason:''].filter(Boolean).join(' · '));
 el('profile').hidden=!t;el('gap').hidden=!!t;
 if(t){
  const j=t.km.length-1;
  text('stats',clock(t,0)+' → '+clock(t,j)+' UTC  ·  '+Math.round(t.elapsed[j]/60)+' мин  ·  '+t.height[j]+' м в центре');
  el('step').max=j;q=Math.max(0,t.km.indexOf(r.km));el('step').value=q;
 }else text('stats','');
 for(const b of el('matrix').querySelectorAll('button'))b.setAttribute('aria-pressed',b.dataset.key===r.sector+'-'+r.height);
 if(tab==='map')drawPlan();
 if(tab==='cut'&&t)inspect();
}
el('alt').onchange=el('sector').onchange=()=>select(row(+el('sector').value,+el('alt').value));
el('layer').onchange=drawPlan;
function makeMatrix(){
 const box=el('matrix');box.replaceChildren();
 function label(value){const b=document.createElement('b');b.textContent=value;box.append(b)}
 label('м'); for(let i=0;i<12;i++)label(num(i));
 for(let m=5000;m>=250;m-=250){
  label(m);
  for(let s=1;s<=12;s++){
   const r=row(s,m),b=document.createElement('button'),[title,color,mark]=statusKey[r.status];
   b.textContent=mark;b.style.backgroundColor=color;b.style.color=['yellow','unknown'].includes(r.status)?ink:'white';
   b.dataset.key=s+'-'+m;
   b.setAttribute('aria-label','Сектор '+s+' · '+m+' м · '+title+' '+r.detail);
   b.onclick=()=>{select(r);show(t?'cut':'map');window.scrollTo(0,0)};box.append(b);
  }
 }
 legend('gridkey',Object.values(statusKey).map(([name,color,mark])=>[mark+' '+name,color]));
}
function bin(k,p,h){
 const idx=p*data.heights.length+h;
 if(k==='ceiling')return fields.ceiling[p];
 const v=fields[k][idx];
 if(k==='cloud')return v===255?4:Math.min(3,Math.floor(v/25));
 return v===255?2:v;
}
function drawPlan(){
 const c=el('wheel').getContext('2d'),R=480/1.26;
 const angle=a=>(a-90)*tau/360,xy=(a,r)=>[Math.cos(angle(a))*r,Math.sin(angle(a))*r];
 const layer=el('layer').value,colors=layers[layer],h=data.heights.indexOf(active.height);
 text('slice',layer==='ceiling'?'Над землёй':active.height+' м · на входе');
 el('ceiling-note').hidden=layer!=='ceiling';
 const {n,edges,radius}=data,D=edges.length-1;
 legend('mapkey',layer==='ranks'&&!fields.ranks.includes(0)?colors.slice(1):colors);
 c.clearRect(0,0,960,960);if(background.naturalWidth)c.drawImage(background,0,0,960,960);
 c.save();c.translate(480,480);c.globalAlpha=.70;
 for(let i=0;i<12*n;i++){
  const a=angle(i*30/n-15),b=angle((i+1)*30/n-15);
  for(let j=0;j<D;j++){
   const p=i*D+j,lo=edges[j]*R/radius,hi=edges[j+1]*R/radius;
   c.beginPath();c.arc(0,0,hi,a,b);c.arc(0,0,lo,b,a,true);c.closePath();
   c.fillStyle=colors[bin(layer,p,h)][1];c.fill();
   if(layer==='ranks'&&(fields.column[p]||fields.partial[p*data.heights.length+h])){
    const [x,y]=xy((i+.5)*30/n-15,(lo+hi)/2);c.fillStyle=ink;
    if(fields.column[p]){c.beginPath();c.moveTo(x-3,y+3);c.lineTo(x+3,y-3);c.lineWidth=2;c.strokeStyle=ink;c.stroke()}
    else c.fillRect(x-1.5,y-1.5,3,3);
   }
  }
 }
 c.globalAlpha=1;c.setLineDash([5,7]);c.strokeStyle='#13384777';c.lineWidth=1.8;
 for(let r=radius>=200?50:20;r<radius;r+=radius>=200?50:20){
  c.beginPath();c.arc(0,0,r*R/radius,0,tau);c.stroke();
 }
 c.setLineDash([]);c.textAlign='center';c.textBaseline='middle';c.font='bold 33px system-ui';
 for(let j=1;j<=12;j++){
  const i=(active.sector-1+j)%12,a=i*30,selected=j===12;
  c.beginPath();c.moveTo(0,0);c.arc(0,0,R,angle(a-15),angle(a+15));c.closePath();
  c.strokeStyle=selected?ink:'#ffffffaa';c.lineWidth=selected?5:2;c.stroke();
  const [x,y]=xy(a,R+47);c.beginPath();c.arc(x,y,36,0,tau);
  c.fillStyle=selected?ink:'#ffffffee';c.fill();c.fillStyle=selected?'white':ink;c.fillText(num(i),x,y);
 }
 if(t)traceLine(c,t.km.map((km,j)=>xy(t.azimuth[j],km*R/radius)),1.5,t,q,ink);
 else if(active.km!==null){
  c.beginPath();c.arc(0,0,Math.max(5,(active.km+5)*R/radius),0,tau);
  c.strokeStyle=statusKey[active.status][1];c.lineWidth=7;c.stroke();
 }
 c.beginPath();c.arc(0,0,10,0,tau);c.fillStyle=ink;c.fill();c.strokeStyle='white';c.lineWidth=3;c.stroke();c.restore();
}
el('wheel').onclick=e=>{
 const box=e.currentTarget.getBoundingClientRect(),x=e.clientX-box.left-box.width/2,y=e.clientY-box.top-box.height/2;
 if(Math.hypot(x,y)>box.width*.5||Math.hypot(x,y)<8)return;
 select(row(Math.floor((Math.atan2(x,-y)*360/tau+375)%360/30)+1,active.height));
};
function inspect(){
 q=+el('step').value;
 const cloud=bytes(t.cloud),flags=bytes(t.flags),base=new DataView(bytes(t.base).buffer);
 crossTime(el('section'),t,cloud,flags,base,q,clock,num,ink);
 text('pos',t.km[q]+' км · '+clock(t,q)+' UTC · '+(t.km[q]?'№ '+num(t.sector[q]-1):'Центр'));
 const i=q*20+t.height[q]/250-1,b=base.getFloat32(q*4,true),f=flags[i];
 const yn=v=>['Нет','Есть'][v]||'Нет данных';
 const values=[['Высота',t.height[q]+' м'],['Азимут',t.km[q]?t.azimuth[q].toFixed(1)+'°':'—'],
  ['Облачность',cloud[i]===255?'Нет данных':cloud[i]+' %'],['ВНГО над землёй',b===Infinity?'Нет потолка':Number.isNaN(b)?'Нет данных':Math.round(b)+' м'],
  ['Обледенение',yn(f&3)],['Болтанка',yn(f>>2)]];
 const box=el('metrics');box.replaceChildren();
 for(const [label,value] of values){
  const node=document.createElement('div'),b=document.createElement('b');
  b.textContent=value;node.append(label,b);box.append(node);
 }
}
el('step').oninput=inspect;
el('section').onclick=e=>{
 const rect=e.currentTarget.getBoundingClientRect(),fraction=((e.clientX-rect.left)/rect.width*1200-116)/1020;
 const distance=i=>Math.abs(t.elapsed[i]-fraction*t.elapsed[t.elapsed.length-1]);
 el('step').value=t.elapsed.reduce((best,_,j)=>distance(j)<distance(best)?j:best,0);inspect();
};
async function init(){
 bridge?.ready?.();if(platform==='telegram')bridge?.expand?.();
 config=await api('init');controls();fill(config.prefs);showRecent(config.recent);
 el('edit').disabled=false;text('info','Укажите точку и параметры для расчёта');
 const raw=platform==='telegram'?new URLSearchParams(location.search).get('point'):config.start;
 if(raw){
  try{
   const [lat,lon,label,lead]=JSON.parse(new TextDecoder().decode(bytes(raw.replace(/-/g,'+').replace(/_/g,'/'))));
   if(Number.isFinite(lat)&&Number.isFinite(lon)&&config.leads.includes(lead)){
    choosePoint({lat,lon,label});el('lead').value=lead;
   }
  }catch{ /* Ignore an invalid optional launch point. */ }
 }
 if(config.active)await waitJob(config.active);else edit();
}
init().catch(err=>text('info',err.message));
