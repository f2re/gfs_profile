function traceLine(c,xy,scale,t,q,ink){
 c.lineJoin='round';c.lineCap='round';
 for(const [size,color] of [[13,'white'],[8,ink],[4,'#FBC13D']]){
  c.lineWidth=size*scale;c.strokeStyle=color;c.beginPath();
  xy.forEach(([x,y],j)=>{if(!j||size===4&&!t.severity[j])c.moveTo(x,y);else c.lineTo(x,y)});
  c.stroke()
 }
 const [x,y]=xy[q];c.beginPath();c.arc(x,y,10*scale,0,Math.PI*2);c.fillStyle=ink;c.fill();
 c.strokeStyle='white';c.lineWidth=3*scale;c.stroke()
}
function crossTime(chart,t,cloud,flags,base,q,clock,num,ink){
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
 traceLine(c,t.height.map((h,j)=>[x(j),y(h)]),1.1,t,q,ink)
}

// The same sector comparison controls the signed Mini App and standalone HTML.
function directionTable(data,statuses,onPick){
 const panel=document.getElementById('directions'),box=document.getElementById('ranking');
 const buttons=new Map();
 box.replaceChildren();
 panel.open=false;
 panel.hidden=!data.directions?.length;
 function make(tag,text){
  const node=document.createElement(tag);
  node.textContent=text;return node
 }
 const hint=make('p','Для каждого сектора проверено 20 высот. Выше в списке те, где больше путей без сигналов. При равенстве учитываем все пути до центра. Нажмите на строку для разбора.');
 hint.className='hint';
 const header=document.createElement('div');
 for(const text of ['Сектор · вход','Без сигналов','До центра','Нет оценки'])header.append(make('span',text));
 box.append(hint,header);
 for(const item of data.directions||[]){
  const r=data.rows.find(row=>row.sector===item.sector&&row.height===item.height);
  const b=document.createElement('button'),[status,color]=statuses[r.status];
  const title=num(r.sector-1)+' · '+r.direction+' '+az(r.sector-1);
  const side=make('span',title);
  side.append(make('small','Вход '+r.height+' м'));
  b.type='button';b.style.borderLeftColor=color;
  b.setAttribute('aria-label',title+', вход '+r.height+' м. '+status+'. Без срабатываний '+item.clear+
    ', до центра '+item.total+', без оценки '+item.unknown+' из 20');
  b.append(side,make('span',item.clear),make('span',item.total),make('span',item.unknown));
  b.onclick=()=>{panel.open=false;onPick(r)};
  buttons.set(r,b);box.append(b);
 }
 return selected=>buttons.forEach((b,r)=>b.setAttribute('aria-pressed',String(r===selected)));
}
