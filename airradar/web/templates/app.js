function $(id){return document.getElementById(id);}
async function tick(){try{const r=await fetch('/status.json',{cache:'no-store'});const s=await r.json();
for(const k in s){const el=$('st-'+k);if(el)el.textContent=s[k];}
if(s.health_level)$('st-health').className='badge '+s.health_level;
$('st-data_age').className=s.health_level==='ok'?'ok':'';}catch(e){}}
setInterval(tick,2000);
function setLoc(lat,lon,note,label){
 lat=Number(lat);lon=Number(lon);
 $('location').value=lat.toFixed(5)+', '+lon.toFixed(5);
 $('home_label').value=label||'';$('target').textContent=label?'\u25c6 '+label:'';
 $('maplink').href='https://www.openstreetmap.org/?mlat='+lat.toFixed(5)+'&mlon='+lon.toFixed(5)+'#map=12/'+lat.toFixed(4)+'/'+lon.toFixed(4);
 $('locmsg').textContent=note+' Press Save to use it.';}
function typedLoc(){$('home_label').value='';$('target').textContent='';}
async function ipLocate(){
 /* Browsers only give precise location to https pages, and this page is plain http.
    Fall back to the approximate location of the internet connection (city level). */
 $('locmsg').textContent='Asking get.geojs.io for an approximate location...';
 try{const r=await fetch('https://get.geojs.io/v1/ip/geo.json');const g=await r.json();
  if(!g.latitude)throw 0;
  setLoc(g.latitude,g.longitude,'Approximate location of your internet connection'+(g.city?' ('+g.city+')':'')+
   ', can be several km off: check it on the map.');}
 catch(e){$('locmsg').textContent='Could not find your location. Paste coordinates from a map instead.';}}
function locate(){
 if(window.isSecureContext&&navigator.geolocation){
  $('locmsg').textContent='Asking this device for its location...';
  navigator.geolocation.getCurrentPosition(
   p=>setLoc(p.coords.latitude,p.coords.longitude,'Location of this device (within '+Math.round(p.coords.accuracy)+' m).'),
   ()=>ipLocate(),{enableHighAccuracy:true,timeout:15000});
 }else ipLocate();}
function updChannel(){const c=document.querySelector('input[name=update_channel]:checked');return c?c.value:'';}
async function post(url){const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:'channel='+encodeURIComponent(updChannel())});return r.json();}
async function checkUpdate(){
 $('updmsg').textContent='Checking GitHub...';$('updinst').hidden=true;
 try{const d=await post('/update/check');
  if(d.error){$('updmsg').textContent=d.error;$('updmsg').className='hint caution-text';return;}
  $('updmsg').className='hint';
  const ch=(d.channel||'').toUpperCase();
  $('updmsg').textContent=d.update?('NEW '+ch+': '+d.latest+' (running '+d.current+')'):('UP TO DATE ('+ch+'): '+d.current);
  if(d.update){$('updinst').hidden=false;$('updinst').textContent='INSTALL '+d.latest;}}
 catch(e){$('updmsg').textContent='Check failed.';}}
async function installUpdate(){
 if(!confirm('Install the update? The radar tests it, installs it and restarts (about 2 minutes).'))return;
 $('updinst').hidden=true;
 const d=await post('/update/install');
 if(d.error){$('updmsg').textContent=d.error;return;}
 $('updmsg').textContent='UPDATING: testing, installing, restarting. This page comes back by itself.';
 const t0=Date.now();
 const poll=setInterval(async()=>{try{const r=await fetch('/update.json',{cache:'no-store'});const u=await r.json();
  if(u.state&&u.state!=='running'&&u.time*1000>t0-5000){clearInterval(poll);
   $('updmsg').textContent=u.message.toUpperCase();$('st-version').textContent=u.version||'';}}catch(e){}},4000);}
let apTimer=null;
function findAirport(){
 clearTimeout(apTimer);
 apTimer=setTimeout(async()=>{
  const q=$('apq').value.trim(),ul=$('aplist');
  if(q.length<2){ul.innerHTML='';return;}
  try{const r=await fetch('/airports?q='+encodeURIComponent(q));const list=await r.json();
   ul.innerHTML='';
   if(!list.length){ul.innerHTML='<li><small>NO AIRPORT FOUND</small></li>';return;}
   for(const a of list){
    const li=document.createElement('li');li.tabIndex=0;
    const code=a.code+(a.iata?' / '+a.iata:'');
    li.append(code+'  '+a.name+' ');const sm=document.createElement('small');
    sm.textContent=[a.city,a.country].filter(Boolean).join(', ');li.append(sm);
    const pick=()=>{setLoc(a.lat,a.lon,a.name+' ('+code+').',(a.code+' '+a.name).toUpperCase());ul.innerHTML='';$('apq').value='';};
    li.onclick=pick;li.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();pick();}};
    ul.append(li);}
  }catch(e){}},250);}
