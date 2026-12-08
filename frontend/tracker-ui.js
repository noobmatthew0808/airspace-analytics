/* Personal flight tracker. No flight log writes. */
import {providerIcons} from './alerts-ui.js';
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const trackerProviderSummary=(name,detail,state)=>providerIcons(false,state)+'<span><strong>'+esc(name)+'</strong><small>'+esc(detail)+'</small></span>';
const names={flightbyte:'FlightByte',aviationstack:'Aviationstack',airlabs:'AirLabs',aerodatabox:'AeroDataBox',mapflights:'map.flights',weather:'Aviation Weather Center'};
const labels={dep_gate:'Departure gate',arr_gate:'Arrival gate',dep_terminal:'Departure terminal',arr_terminal:'Arrival terminal',belt:'Baggage carousel',status:'Flight status',registration:'Aircraft registration',checkin:'Check-in desks',dep_est:'Estimated departure',arr_est:'Estimated arrival',dep_actual:'Reported actual departure',arr_actual:'Reported actual arrival',dep_gate_actual:'Gate departure',arr_gate_actual:'Gate arrival',dep_runway_actual:'Take-off',arr_runway_actual:'Landing'};
const name=s=>s==='airlabs-flight'?'AirLabs · flight details':s==='mapflights-dep'?'map.flights · departures':s==='mapflights-arr'?'map.flights · arrivals':names[s]||s;
const dateLabel=d=>String(d||'').split('-').reverse().join('/');
const clock=t=>String(t||'').match(/T(\d\d:\d\d)/)?.[1]||'—';
const time=t=>new Date(t*1000).toLocaleString('en-GB',{timeZone:'Europe/London',day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit'});
async function api(path,body){
 const res=await fetch('/api/tracker'+path,{cache:'no-store',...(body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})});
 const d=await res.json();if(!res.ok)throw Error(d.error||'Request failed');return d;
}
let generation=0,timer=null,host=null,updating=false,linkedTrip='',linkedMessage='',linkOpened=false;
const val=(t,k)=>t.fields?.[k]?.value||'';
const received=t=>Number.isFinite(t)&&t>0?time(t)+' UK':'';
const status=t=>!t.active&& !['Arrived','Landed','Cancelled','Diverted'].includes(val(t,'status'))?'Paused':t.active&&t.live?.status==='Airborne'&&!['Arrived','Landed','Cancelled','Diverted'].includes(val(t,'status'))?'Airborne':val(t,'status')||'Awaiting flight data';
const field=(t,k,label)=>`<div class="ft-fact"><span>${label}</span><strong>${esc(val(t,k)||'—')}</strong></div>`;
function aerodataPositionMarkup(t){
 const rawLat=val(t,'live_latitude'),rawLon=val(t,'live_longitude');
 if(!rawLat||!rawLon)return '';
 const lat=Number(rawLat),lon=Number(rawLon);
 if(!Number.isFinite(lat)||!Number.isFinite(lon)||Math.abs(lat)>90||Math.abs(lon)>180)return '';
 const details=[val(t,'live_altitude_ft')&&Number.isFinite(Number(val(t,'live_altitude_ft')))?Number(val(t,'live_altitude_ft')).toLocaleString('en-GB')+' ft':'',
  val(t,'live_speed_kt')&&Number.isFinite(Number(val(t,'live_speed_kt')))?val(t,'live_speed_kt')+' kt':'',
  val(t,'live_track_deg')&&Number.isFinite(Number(val(t,'live_track_deg')))?val(t,'live_track_deg')+'° track':'',
  val(t,'live_vsi_fpm')&&Number.isFinite(Number(val(t,'live_vsi_fpm')))?val(t,'live_vsi_fpm')+' ft/min':''].filter(Boolean).join(' · ');
 const raw=val(t,'live_reported_at'),observed=raw&&!Number.isNaN(Date.parse(raw))?new Date(raw).toLocaleString('en-GB',{timeZone:'Europe/London',day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit'})+' UK':'Latest reported position';
 const map='https://www.openstreetmap.org/?mlat='+lat.toFixed(5)+'&mlon='+lon.toFixed(5)+'#map=6/'+lat.toFixed(5)+'/'+lon.toFixed(5);
 return `<div class="ft-live-position"><div><strong>Live position · AeroDataBox</strong><small>${esc([details,observed].filter(Boolean).join(' · '))}</small></div><a class="btn small" href="${esc(map)}" target="_blank" rel="noopener noreferrer">Open map ↗</a></div>`;
}
const airportBoards={LTN:{dep:'https://www.london-luton.co.uk/departures',arr:'https://www.london-luton.co.uk/arrivals'},LGW:{dep:'https://www.gatwickairport.com/flights?destination=D',arr:'https://www.gatwickairport.com/flights?destination=A'},TAT:{dep:'https://www.popradtatry.aero/?lang=en',arr:'https://www.popradtatry.aero/?lang=en'}};
function boardLinks(t){
 const links=[['dep',t.origin],['arr',t.destination]].map(([dir,airport])=>{
  const url=Object.hasOwn(airportBoards,airport)?airportBoards[airport][dir]:null;
  return url?`<a class="btn small" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(airport)} ${dir==='dep'?'departures':'arrivals'} ↗</a>`:'';
 }).filter(Boolean);
 return links.length?`<div class="ft-controls">${links.join(' ')}</div>`:'';
}
const acarsNames={avio:'AvioADSB',vdliq:'vdlIQ',airframes:'Airframes.io',drama:'ACARS Drama',vdliq_open:'vdlIQ Open Data',adsblol_archive:'ADSB.lol Open Data'};
function acarsMarkup(t){
 if(!t.acars)return '<p class="muted">ACARS disabled</p>';
 const age=(Date.parse(new Date().toISOString().slice(0,10))-Date.parse(t.date))/86400000;
 const all=t.messages||[],visible=all.filter(m=>m.text||m.notification==='sent'||m.notification==='failed'||m.notification==='pending');
 const archived=all.filter(m=>!visible.includes(m));
 const messageCard=m=>`<div data-message="${esc(m.summary_key||'')}"><small>${esc(time(m.timestamp))} UK · ${esc(m.protocol||'ACARS')} · ${esc(m.flight||m.reg||'')}</small><strong class="ft-acars-summary">${esc(m.summary||'Datalink message received')}</strong><small class="ft-acars-kind">${esc(m.summary_kind==='AI'?'AI summary':'Local summary')}${m.notification==='sent'?' · Sent to ntfy':m.notification==='failed'?' · Push failed':m.notification==='pending'?' · Queued':m.notification==='expired'?' · Too old to notify':''}</small>${m.text?`<p class="ft-acars-raw">${esc(m.text)}</p>`:'<small>Raw text no longer available</small>'}</div>`;
 const messages=visible.map(messageCard).join('');
 const counts=t.acars_delivery||{};
 const delivery=`<small class="ft-acars-counts">${counts.sent||0} sent · ${counts.pending||0} queued · ${(counts.failed||0)+(counts.unknown||0)+(counts['ntfy not configured']||0)} failed/unconfirmed · ${counts.expired||0} expired</small>`;
 return `<p class="muted ft-acars-status">${esc(t.acars_status||'Waiting for flight data')}</p>${delivery}${messages?`<div class="ft-messages">${messages}</div>`:''}<div class="ft-acars-tools"><label><input type="checkbox" data-opt="acars_notify" ${t.acars_notify!==false?'checked':''}> ACARS notifications</label>${age>=0&&age<=7?'<button class="btn small" data-action="refresh_acars">Recheck ACARS</button>':''}</div>${archived.length?`<details data-section="acars-archive" class="ft-acars-diagnostics"><summary>Archive-only records (${archived.length})</summary><div class="ft-messages">${archived.map(messageCard).join('')}</div></details>`:''}`;
}
function providerStatus(note='',state='',matched){
 const raw=String(note||''),status=String(state||'');
 const http=raw.match(/HTTP\s+(\d{3})/i)?.[1];
 const errors={'401':'API key rejected','402':'Payment or credits required','403':'Access denied','404':'Endpoint or record not found','429':'Request limit reached'};
 if(http)return {label:errors[http]||'Provider error',detail:raw,tone:http==='429'?'wait':'issue'};
 if(status==='Key required')return {label:'API key required',detail:raw||'Configure in Settings → APIs',tone:'wait'};
 if(status==='Cooling down')return {label:'Waiting for allowance',detail:raw,tone:'wait'};
 if(status==='Checking'||raw==='Checking')return {label:'Checking',detail:raw==='Checking'?'':raw,tone:'wait'};
 if(status==='Limited')return {label:'Limited coverage',detail:raw,tone:'wait'};
 if(status==='Unavailable'||raw==='Provider unavailable'||/failed|unavailable/i.test(raw))return {label:'Unavailable',detail:raw,tone:'issue'};
 if(/^Matched flight/i.test(raw)){
  const count=raw.match(/(\d+) fields/)?.[1];
  return {label:'Flight found',detail:[count?count+' fields received':'',raw.split(' · ').slice(2).join(' · ')].filter(Boolean).join(' · '),tone:'ok'};
 }
 if(/No matching (?:data|messages)/i.test(raw))return {label:'No matching data',detail:raw==='No matching data'?'':raw,tone:'neutral'};
 if(status==='Connected')return {label:matched===0?'No messages found':'Connected',detail:raw,tone:matched===0?'neutral':'ok'};
 if(status==='Waiting'||!raw)return {label:'Waiting',detail:raw,tone:'neutral'};
 return {label:'See details',detail:raw,tone:'neutral'};
}
function providerRow(provider,info){
 return `<div class="ft-source-row"><div class="ft-source-top"><b>${esc(provider)}</b><span class="ft-source-state" data-tone="${esc(info.tone)}">${esc(info.label)}</span></div>${info.detail?`<small>${esc(info.detail)}</small>`:''}</div>`;
}
function dataSourcesMarkup(t){
 const flights=(t.sources||[]).map(s=>providerRow(s.provider==='airlabs'?'AirLabs · schedules':name(s.provider),providerStatus(s.note)));
 const acars=Object.entries(t.acars_sources||{}).map(([p,x])=>{
  const info=providerStatus(x.note,x.state,x.matched);
  info.detail=[info.detail,x.matched!=null?x.matched+' matches':'',x.retry_seconds>0?'Retry allowance in '+Math.ceil(x.retry_seconds/60)+' min':''].filter(Boolean).join(' · ');
  return providerRow(acarsNames[p]||p,info);
 });
 const fieldNames={...labels,dep_scheduled:'Scheduled departure',arr_scheduled:'Scheduled arrival',dep_runway_scheduled:'Scheduled take-off',arr_runway_scheduled:'Scheduled landing',dep_runway_est:'Estimated take-off',arr_runway_est:'Estimated landing',dep_data_quality:'Departure data quality',arr_data_quality:'Arrival data quality',dep_runway:'Departure runway',arr_runway:'Arrival runway',api_updated_at:'AeroDataBox record updated',aircraft_type:'Aircraft type',aircraft_hex:'Aircraft ICAO',callsign:'Callsign',arrival_date:'Arrival date',live_latitude:'Live latitude',live_longitude:'Live longitude',live_altitude_ft:'Live altitude',live_speed_kt:'Live speed',live_track_deg:'Live track',live_vsi_fpm:'Vertical speed',live_reported_at:'Position reported',dep_weather:'Departure weather',arr_weather:'Arrival weather'};
 const provenance=Object.entries(t.fields||{}).filter(([k,f])=>fieldNames[k]&&f?.source).map(([k,f])=>`<div class="ft-provenance-row"><b>${esc(fieldNames[k])}</b><small>${esc(name(f.source))}${received(f.at)?' · '+esc(received(f.at)):''}</small></div>`);
 if(t.live?.source)provenance.push(`<div class="ft-provenance-row"><b>Live aircraft status</b><small>${esc(name(t.live.source))}${received(t.live.last_observed_at)?' · '+esc(received(t.live.last_observed_at)):''}</small></div>`);
 const messageSources=(t.messages||[]).filter(m=>m.sources?.length).map(m=>`<div class="ft-provenance-row"><b>${esc(time(m.timestamp))} UK · ${esc(m.protocol||'ACARS')} · ${esc(m.flight||m.reg||'')}${m.label?' · '+esc(m.label):''}</b><small>${esc(m.sources.map(p=>acarsNames[p]||p).join(', '))}</small></div>`);
 return `<div class="ft-source-panel"><h4>Flight data</h4>${flights.length?flights.join(''):'<small>Waiting for the first lookup.</small>'}${provenance.length?`<details class="ft-source-fold" data-section="field-provenance"><summary>Field sources (${provenance.length})</summary>${provenance.join('')}</details>`:''}${t.acars?`<h4>ACARS sources · AI ${esc(t.acars_ai_key_set?t.acars_ai_status||'Not tested':'not configured')}</h4>${acars.length?acars.join(''):'<small>Waiting for ACARS lookup.</small>'}`:''}${messageSources.length?`<details class="ft-source-fold" data-section="message-provenance"><summary>Message sources (${messageSources.length})</summary><div class="ft-source-scroll">${messageSources.join('')}</div></details>`:''}<details class="ft-source-fold" data-section="source-credits"><summary>Provider links &amp; credits</summary><p class="tiny muted">Data: map.flights. Flight data (c) map.flights, adsb.fi; attribution required. Contains information from Mictronics Aircraft Database under ODC Attribution License (ODC-BY 1.0) and plane-alert-db (sdr-enthusiasts) under ODbL 1.0.</p><small><a href="https://vdliq.com/data" target="_blank" rel="noopener noreferrer">vdlIQ archive</a> · <a href="https://app.airframes.io/messages/historical/" target="_blank" rel="noopener noreferrer">Airframes archive</a> · <a href="https://airframes.io" target="_blank" rel="noopener noreferrer">Airframes.io and its community of feeders</a> · <a href="https://github.com/adsblol/aircraft-data-links-2026/releases" target="_blank" rel="noopener noreferrer">ADSB.lol archive</a> · <a href="https://www.acarsd.org/" target="_blank" rel="noopener noreferrer">ACARSd</a></small></details></div>`;
}
function isFutureTrip(t,now=Date.now()/1000){
 // When only a calendar date is known, leave tomorrow visible until its time is known.
 if(!t.active)return false;
 if(Number.isFinite(t.departure_epoch)&&t.departure_epoch>0)return t.departure_epoch>now+86400;
 return Date.parse(t.date+'T00:00:00Z')/1000>now+86400;
}
function splitTrips(trips,now){
 return {current:trips.filter(t=>!isFutureTrip(t,now)),future:trips.filter(t=>isFutureTrip(t,now))};
}
function tripMarkup(t){
 const v=k=>val(t,k);
 const timing=(pre,airport)=>{
  const dep=pre==='dep', runway=dep?'Take-off':'Landing',gate=dep?'Gate departure':'Gate arrival';
  const legacy=pre+'_actual', explicitGate=pre+'_gate_actual';
  const gateKey=v(explicitGate)?explicitGate:(v(legacy)&&t.fields?.[legacy]?.source==='flightbyte'?legacy:'');
  const choices=[[pre+'_runway_actual',runway],[gateKey,gate],[legacy,'Reported actual'],[pre+'_runway_est','Estimated '+runway.toLowerCase()],[pre+'_est','Estimated'],[pre+'_scheduled','Scheduled'],[pre+'_runway_scheduled','Scheduled '+runway.toLowerCase()]];
  const awaitingActual=dep&&['Departed','Airborne','Landed','Arrived'].includes(status(t))&&!choices.slice(0,3).some(([k])=>k&&v(k));
  const [key,label]=awaitingActual?[pre+'_scheduled','Scheduled']:choices.find(([k])=>k&&v(k))||[pre+'_scheduled','Scheduled'];
  const scheduled=v(pre+'_scheduled'),showScheduled=scheduled&&key!==pre+'_scheduled';
  return `<div class="ft-airport"><span>${dep?'DEPARTURE':'ARRIVAL'}</span><strong>${esc(airport)}</strong><b>${clock(v(key))}</b><small>${label} · airport local</small>${awaitingActual?'<small>Actual time not reported yet</small>':''}${gateKey&&key===pre+'_runway_actual'?`<small>${gate} ${clock(v(gateKey))}</small>`:''}${showScheduled?`<small>Scheduled ${clock(scheduled)}</small>`:''}</div>`;
 };
 return `<article class="ft-trip" data-trip="${esc(t.id)}"><header class="ft-trip-head"><div><span class="ft-eyebrow">${esc(dateLabel(t.date))}</span><h2>${esc(t.flight)}</h2></div><span class="ft-status">${esc(status(t))}</span></header>
 <div class="ft-route">${timing('dep',t.origin)}<div class="ft-route-line"><svg viewBox="0 0 24 24" width="24" height="24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M2 16l9-3V5l2-2 2 2v8l7 3v2l-7-1v4l-2 1-2-1v-4l-9 1z"/></svg></div>${timing('arr',t.destination)}</div>
 <div class="ft-facts">${field(t,'dep_terminal','Terminal')}${field(t,'dep_gate','Departure gate')}${field(t,'belt','Baggage belt')}${field(t,'arr_terminal','Arrival terminal')}${field(t,'arr_gate','Arrival gate')}${field(t,'checkin','Check-in')}${v('dep_runway')?field(t,'dep_runway','Departure runway'):''}${v('arr_runway')?field(t,'arr_runway','Arrival runway'):''}</div>
 <div class="ft-airframe"><div><span class="ft-eyebrow">ASSIGNED AIRCRAFT</span><strong>${esc(v('registration')||'Not assigned')}</strong><small>${esc([v('aircraft_type'),t.live?.callsign||v('callsign')].filter(Boolean).join(' · '))}</small></div>${v('registration')&&/^[A-Z0-9-]{2,16}$/.test(v('registration'))?`<a class="btn small" href="https://www.flightradar24.com/data/aircraft/${encodeURIComponent(v('registration').toLowerCase())}" target="_blank" rel="noopener noreferrer">Aircraft history ↗</a>`:''}</div>
 ${aerodataPositionMarkup(t)}${boardLinks(t)}

 <details class="ft-detail" data-section="weather"><summary>Airport weather</summary><div class="ft-weather">${['dep','arr'].map((k,i)=>`<div><b>${esc(i?t.destination:t.origin)}</b><p>${esc(v(k+'_weather')||'No METAR available yet')}</p></div>`).join('')}</div></details>
 <details class="ft-detail" data-section="acars"><summary>Live ACARS <span>${(t.messages||[]).length}</span></summary>${acarsMarkup(t)}</details>
 <details class="ft-detail" data-section="sources"><summary>Data sources</summary>${dataSourcesMarkup(t)}</details>
 <footer class="ft-controls"><label><input type="checkbox" data-opt="notify" ${t.notify?'checked':''}> Push alerts</label><label><input type="checkbox" data-opt="acars" ${t.acars?'checked':''}> ACARS</label><button class="btn small" data-action="${t.active?'pause':'resume'}">${t.active?'Pause':'Resume'}</button>${!t.active&&((Date.parse(new Date().toISOString().slice(0,10))-Date.parse(t.date))/86400000)>=0&&((Date.parse(new Date().toISOString().slice(0,10))-Date.parse(t.date))/86400000)<=7?'<button class="btn small" data-action="refresh_timing">Recheck details</button>':''}<button class="btn small" data-action="delete">Remove</button></footer></article>`;
}
function renderData(d){
 if(!host)return;
 const list=host.querySelector('.ft-list'),suggest=host.querySelector('.ft-suggestions');
 const details=new Map([...list.querySelectorAll('[data-trip]')].map(el=>[el.dataset.trip,[...el.querySelectorAll('details[open]')].map(x=>x.dataset.section)]));
 const scrolls=new Map([...list.querySelectorAll('[data-trip]')].map(el=>[el.dataset.trip,el.querySelector('.ft-messages')?.scrollTop||0]));
 const futureOpen=list.querySelector('.ft-future')?.open||false;
 const {current,future}=splitTrips(d.trips,d.checked_at||Date.now()/1000);
 list.innerHTML=d.trips.length?current.map(tripMarkup).join('')+(future.length?`<details class="ft-future" ${futureOpen?'open':''}><summary>Future flights <span>${future.length}</span></summary><div class="ft-future-list">${future.map(tripMarkup).join('')}</div></details>`:''):'<div class="ft-empty"><h3>No tracked flights yet</h3><p>Add your next journey above. Monitoring runs on your server even when you close the website.</p></div>';
 for(const el of list.querySelectorAll('[data-trip]')){
  if(details.has(el.dataset.trip))for(const detail of el.querySelectorAll('details'))detail.open=details.get(el.dataset.trip).includes(detail.dataset.section);
  const id=el.dataset.trip;
  const messages=el.querySelector('.ft-messages');
  if(messages&&scrolls.has(id))messages.scrollTop=scrolls.get(id);
  if(!linkOpened&&id===linkedTrip){
   const group=el.closest('.ft-future');if(group)group.open=true;
   const ac=el.querySelector('[data-section=acars]');if(ac)ac.open=true;
   linkOpened=true;
   const msg=[...el.querySelectorAll('[data-message]')].find(m=>m.dataset.message===linkedMessage);
   requestAnimationFrame(()=>{if(msg)for(const ancestor of [msg.closest('[data-section=acars-archive]'),msg.closest('[data-section=acars-diagnostics]')])if(ancestor)ancestor.open=true;(msg||ac||el).scrollIntoView({block:'start'});if(msg)msg.classList.add('ft-message-selected')});
  }
  for(const b of el.querySelectorAll('[data-action]'))b.onclick=async()=>{if(b.dataset.action==='delete'&&!confirm('Remove this tracked flight? Your Flights log will not change.'))return;await action({action:b.dataset.action,id});};
  for(const b of el.querySelectorAll('[data-opt]'))b.onchange=()=>action({action:'options',id,notify:el.querySelector('[data-opt=notify]').checked,acars:el.querySelector('[data-opt=acars]').checked,acars_notify:el.querySelector('[data-opt=acars_notify]')?.checked??true});
 }
 suggest.innerHTML=d.suggestions.length?`<span class="ft-eyebrow">SUGGESTED FROM YOUR FLIGHTS LOG</span>${d.suggestions.map((s,i)=>`<div class="ft-suggestion"><div><strong>${esc(s.flight)} <span>${esc(s.origin)} → ${esc(s.destination)}</span></strong><small>${esc(dateLabel(s.date))}</small></div><button class="btn small" data-suggestion="${i}">+ Track</button></div>`).join('')}`:'';
 suggest.hidden=!d.suggestions.length;
 for(const b of suggest.querySelectorAll('[data-suggestion]'))b.onclick=()=>{const s=d.suggestions[Number(b.dataset.suggestion)],form=host.querySelector('form');for(const k of ['flight','date','origin','destination'])form.elements[k].value=s[k];form.elements.arrival_date.value='';host.querySelector('.ft-add').open=true;form.elements.flight.focus();};
 host.querySelector('.ft-count').textContent=d.trips.filter(t=>t.active).length+' active';
}
async function refresh(g=generation){if(updating)return;updating=true;try{const d=await api('');if(g===generation&&host?.isConnected)renderData(d)}catch(e){if(g===generation&&host)host.querySelector('.ft-feedback').textContent=e.message}finally{updating=false}}
async function action(data){if(!host)return;const root=host;try{await api('/action',data);if(root===host){root.querySelector('.ft-feedback').textContent=data.action==='refresh_timing'?'Flight details recheck started. See Data sources for the result.':data.action==='refresh_acars'?'ACARS recheck started. See Data sources for provider results.':'Saved';await refresh()}}catch(e){if(root===host)root.querySelector('.ft-feedback').textContent=e.message}}
export function stopTrackerPage(){generation++;if(timer)clearInterval(timer);timer=null;host=null;}
export async function renderTrackerPage(){
 stopTrackerPage();const g=generation;const page=document.querySelector('#page');const q=new URLSearchParams(location.hash.split('?')[1]||'');linkedTrip=q.get('trip')||'';linkedMessage=q.get('message')||'';linkOpened=false;
 page.innerHTML=`<div class="ft-page"><header class="ft-heading"><div><span class="ft-eyebrow">YOUR NEXT JOURNEY</span><h1>Flight Tracker</h1><p>Live flight updates, gates, baggage and aircraft.</p></div><span class="ft-count">Loading</span></header>
 <div class="ft-suggestions" hidden></div>
 <details class="ft-add" open><summary><b>+ Track a flight</b><span>Flight number and travel date</span></summary>
 <form class="ft-form"><label>Flight number<input name="flight" placeholder="BA123" required maxlength="8"></label><label>Departure date<input name="date" type="date" required></label><label>From (IATA)<input name="origin" placeholder="LGW" required maxlength="3"></label><label>To (IATA)<input name="destination" placeholder="BTS" required maxlength="3"></label><label>Arrival date (optional)<input name="arrival_date" type="date"></label><div class="ft-form-options"><label><input type="checkbox" name="notify" checked> Push notifications</label><label><input type="checkbox" name="acars" checked> Live ACARS</label></div><button class="btn primary" type="submit">Start tracking</button></form></details>
 <p class="ft-feedback" role="status"></p><div class="ft-list"></div><p class="tiny muted">Flight data is best effort. Confirm gates, boarding and baggage with airport displays. Unreported fields stay blank. <a href="#settings">Manage APIs</a></p></div>`;
 host=page.querySelector('.ft-page');
 const form=host.querySelector('form');form.elements.date.value=new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/London',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
 form.onsubmit=async e=>{e.preventDefault();const root=host,b=form.querySelector('button');b.disabled=true;try{const d=Object.fromEntries(new FormData(form));d.notify=form.elements.notify.checked;d.acars=form.elements.acars.checked;await api('/action',{...d,action:'add'});if(root===host){root.querySelector('.ft-feedback').textContent='Flight added. Background monitoring started.';root.querySelector('.ft-add').open=false;await refresh(g)}}catch(err){if(root===host)root.querySelector('.ft-feedback').textContent=err.message}finally{b.disabled=false}};
 await refresh(g);if(g===generation)timer=setInterval(()=>refresh(g),10000);
}
export async function mountTrackerSettings(root){
 if(!root)return;
 try{const d=await api('/settings');if(!root.isConnected)return;
 const rows=Object.entries(d).filter(([p])=>p!=='groq').map(([p,s])=>{
  const detail=(s.key_set?'Key saved':'Key required · Not configured')+' · '+s.used+'/'+s.limit+' requests (rolling 31 days)';
  const state=s.key_set?'saved':'missing';
  return '<details class="ft-provider alert-config alert-provider" data-provider="'+esc(p)+'"><summary class="alert-api-summary">'+trackerProviderSummary(s.name,detail,state)+'</summary><form><label>API key<input type="password" name="key" autocomplete="off" placeholder="'+(s.key_set?'Saved — enter replacement':'Enter key')+'"></label>'+(p==='aerodatabox'?'<label><input name="credit_only" type="checkbox"> I use earned feeder credits only, without paid billing.</label>':'')+'<div><button type="submit" class="btn small">Save key</button> <button type="button" data-clear class="btn small">Remove key</button></div><p role="status" class="tiny muted"></p></form></details>';
 }).join('');
 const groq=d.groq?(()=>{
  const connected=d.groq.status==='Connected',state=d.groq.key_set?(connected?'verified':'saved'):'missing';
  const detail=d.groq.key_set?(connected?'Key saved · Connected':'Key saved · Not verified'):'Key required · Not configured';
  return '<details class="ft-provider alert-config alert-provider" data-provider="groq"><summary class="alert-api-summary">'+trackerProviderSummary('Groq · ACARS AI',detail,state)+'</summary><form><label>API key<input type="password" name="key" autocomplete="new-password" placeholder="'+(d.groq.key_set?'Saved — enter replacement':'Enter key')+'"></label><label>Flight notification link<input name="click_base" type="url" value="'+esc(d.groq.click_base||location.origin+'/analytics')+'" required></label><small class="muted" data-groq-usage>'+d.groq.used+'/'+d.groq.limit+' requests · '+d.groq.tokens+'/'+d.groq.token_limit+' reserved tokens (24h). Public text only; other reports use local summaries.</small><div><button type="submit" class="btn small">Save key</button> <button type="button" data-test class="btn small">Test connection</button> <button type="button" data-clear class="btn small">Remove key</button></div><p role="status" class="tiny muted"></p></form></details>';
 })():'';
 root.innerHTML='<details class="foldout alert-config" id="trackerProviderSettings"><summary><span>Flight Tracker providers</span><small>Free allowances</small></summary><div class="alert-config-stack alert-nested"><p class="tiny muted">Keys stay on the server. Connection results appear in each flight’s Data sources after a lookup. Existing map.flights credentials and keyless weather are reused.</p>'+rows+groq+'</div></details>';
 for(const el of root.querySelectorAll('[data-provider]')){
  const form=el.querySelector('form'),p=el.dataset.provider,notice=form.querySelector('[role=status]');
  async function save(clear){try{await api('/key',{provider:p,clear,key:form.elements.key.value,credit_only:form.elements.credit_only?.checked===true,...(p==='groq'?{click_base:form.elements.click_base.value,link_only:!clear&&!form.elements.key.value&&d.groq.key_set}: {})});form.elements.key.value='';form.elements.key.placeholder=clear?'Enter key':'Saved — enter replacement';notice.textContent=clear?'Key removed':'Key saved; the next eligible tracked-flight lookup will test it.';const saved=!clear,detail=saved?'Key saved · '+(d[p]?.used||0)+'/'+(d[p]?.limit||0)+' requests':'Key required · Not configured';el.querySelector('summary').innerHTML=trackerProviderSummary(p==='groq'?'Groq · ACARS AI':names[p]||p,detail,saved?'saved':'missing')}catch(e){notice.textContent=e.message}}
  form.onsubmit=e=>{e.preventDefault();save(false)};form.querySelector('[data-clear]').onclick=()=>{if(confirm('Remove this API key?'))save(true)};if(p==='groq')form.querySelector('[data-test]').onclick=async()=>{try{notice.textContent='Testing…';const r=await api('/action',{action:'test_ai'});notice.textContent=r.message;const fresh=await api('/settings'),connected=!!r.ok;const detail=fresh.groq.key_set?(connected?'Key saved · Connected':'Key saved · Not verified'):'Key required · Not configured';el.querySelector('summary').innerHTML=trackerProviderSummary('Groq · ACARS AI',detail,fresh.groq.key_set?(connected?'verified':'saved'):'missing');form.querySelector('[data-groq-usage]').textContent=fresh.groq.used+'/'+fresh.groq.limit+' requests · '+fresh.groq.tokens+'/'+fresh.groq.token_limit+' reserved tokens (24h). Public text only; other reports use local summaries.'}catch(e){notice.textContent=e.message}};
 }
 }catch(e){root.textContent=e.message}
}
