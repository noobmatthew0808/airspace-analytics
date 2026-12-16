import {mountReferenceSources} from './reference-sources-ui.js';
import {mountSkyLinkSettings} from './skylink-ui.js';
import {renderAlertsPage,mountSettingsProviders} from './alerts-ui.js';
import {stopAcarsPage,mountAcarsSettings} from './acars-ui.js';
import {renderTrackerPage,stopTrackerPage,mountTrackerSettings} from './tracker-ui.js';
import {renderFlightsPage,stopFlightsPage} from './flights-ui.js';
import {renderLiveTerminal,stopLiveTerminal} from './live-terminal.js';
/* Airspace Analytics: dependency-free, responsive client for Aerodrome's read-only API. */
const $ = (q, root=document)=>root.querySelector(q);
const $$ = (q, root=document)=>[...root.querySelectorAll(q)];
const NL = '\n';
const esc = s => String(s??'').replace(/[&<>"']/g, x=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[x]));
const fmt = (n,d=0)=>Number(n||0).toLocaleString('en-GB',{maximumFractionDigits:d});
const pct=(a,b)=>b?`${fmt(a/b*100,1)}%`:'—';
const when=(ts,opts={})=>ts?new Date(ts*1000).toLocaleString('en-GB',{timeZone:'Europe/London',day:'numeric',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit',...opts}):'Not recorded';
const bytes=n=>!n?'0 B':n<1024**2?`${fmt(n/1024,0)} KB`:n<1024**3?`${fmt(n/1024**2,1)} MB`:`${fmt(n/1024**3,2)} GB`;
const short=(t,n=35)=>String(t??'—').length>n?String(t).slice(0,n-1)+'…':String(t??'—');
const loading=(label='Analysing your receiver history…')=>`<div class="loading"><span class="spinner"></span>${esc(label)}</div>`;
const safeError=e=>`<div class="notice error-note"><strong>Couldn't load this view.</strong> ${esc(e.message||e)} <a class="btn small" href="#home">Return home</a></div>`;
const key='airspace-analytics-prefs-v1';
const defaults={metric:'flights',period:'rolling',bucket:'auto',category:'all',type:'all',airline:'all',icao:'all',amount:7,unit:'days',start:'',end:'',chart:'line',theme:'dark',comparison:'previous',offset:1,other_start:'',other_end:'',typeViz:'bars',airlineViz:'bars',operatorScope:'airline'};
const state={...defaults,...readPrefs()};
// Start each fresh page load with the current UK month; year navigation remains available.
delete state.heatYear;delete state.heatMonth;delete state.heatScope;
// Convert old preset preferences to the new single duration picker. A preset
// never reappears as a confusing legacy dropdown after an update.
if(!['rolling','custom','all'].includes(state.period)){
 const previous={last_24h:[24,'hours'],last_7d:[7,'days'],last_30d:[30,'days'],last_90d:[90,'days'],last_365d:[365,'days']};
 const chosen=previous[state.period]||[7,'days'];
 state.period='rolling';state.amount=chosen[0];state.unit=chosen[1];
 try{localStorage.setItem(key,JSON.stringify(state))}catch{}
}

function readPrefs(){try {return JSON.parse(localStorage.getItem(key))||{}}catch{return {}}}
function persist(){localStorage.setItem(key,JSON.stringify(state))}
const savedViewsKey='airspace-analytics-views-v1';
const exclusionKey='airspace-analytics-excluded-average-days';
let sharedPrefs=null;
let sharedRequest=null;
let sharedSyncError='';
function excludedAverageDays(){
 if(sharedPrefs)return sharedPrefs.excluded_days.slice();
 try{
  const stored=localStorage.getItem(exclusionKey);
  if(stored===null)return ['2026-11-09'];
  const list=JSON.parse(stored);
  return Array.isArray(list)?[...new Set(list.filter(s=>typeof s==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(s)))].sort().slice(0,64):[];
 }catch{return ['2026-11-09']}
}
async function setExcludedAverageDays(days){
 const before=excludedAverageDays(),next=[...new Set(days)].sort();
 if(next.length>64)throw Error('Maximum of 64 excluded dates. Include another date again first.');
 for(const day of next.filter(day=>!before.includes(day)))await writeShared({action:'add_day',day});
 for(const day of before.filter(day=>!next.includes(day)))await writeShared({action:'remove_day',day});
}
let launcherEditorExpanded=false;
let followingToday=false;
function ukToday(){return new Date().toLocaleDateString('sv-SE',{timeZone:'Europe/London'})}
function tomorrowUK(day){const noon=new Date(day+'T12:00:00Z');noon.setUTCDate(noon.getUTCDate()+1);return noon.toISOString().slice(0,10)}
function setTodayWindow(){
 const day=ukToday();followingToday=true;zoomHistory.length=0;
 Object.assign(state,{period:'custom',bucket:'hour',start:day+'T00:00',end:tomorrowUK(day)+'T00:00',filtersEnabled:false,category:'all',type:'all',airline:'all',icao:'all'});
 persist();
}
function todayChartSeries(analysis){
 if(!followingToday||analysis.bucket!=='hour')return analysis.series;
 const day=ukToday(),items=new Map(analysis.series.map(x=>[String(x.key),x]));
 const start=Date.parse(day+'T00:00:00Z')-3600000;
 const ukDate=ts=>new Date(ts).toLocaleDateString('sv-SE',{timeZone:'Europe/London'});
 const ukHour=ts=>new Intl.DateTimeFormat('en-GB',{timeZone:'Europe/London',hour:'2-digit',hourCycle:'h23'}).format(new Date(ts));
 const out=[];
 for(let h=0;h<28;h++){
  const ts=start+h*3600000;
  if(ukDate(ts)!==day)continue;
  const key=new Date(ts).toISOString().slice(0,16)+'Z';
  out.push(items.get(key)||{key,label:ukHour(ts)+':00',value:null,has_data:false,samples:0});
 }
 return out;
}
function checkTodayRollover(){
 if(!followingToday||currentPage!=='explore'||state.start.slice(0,10)===ukToday())return;
 setTodayWindow();renderExplore();
}

// A previously paired browser stays paired across reloads without showing a
// password box each time. The updater's server-side token check remains active.
// Built-in launcher entries are deliberately independent of the analytics UI.
// Relative ports use the hostname currently serving the dashboard (also works via Tailscale).
const defaultLinks=[
 {id:'adsb-im',name:'ADSB.im',group:'stats',sub:'Receiver dashboard',port:'1099',path:'/',icon:'radar',brand:'AD',logoDomain:'adsb.im',tone:'teal'},
 {id:'skystats',name:'SkyStats',group:'stats',sub:'Receiver statistics',port:'5173',path:'/',icon:'chart',brand:'SK',logoDomain:'skystats.adsb.sixtopia.net',tone:'violet'},
 {id:'tar1090',name:'tar1090 map',group:'stats',sub:'Live aircraft map',port:'1099',path:'/map/',icon:'plane',brand:'1090',tone:'blue'},
 {id:'aerodrome',name:'Aerodrome',group:'stats',sub:'Aircraft history and live stats',port:'8000',path:'/',icon:'radar',brand:'AE',tone:'teal'},
 {id:'aerodatabox',name:'AeroDataBox',group:'stats',sub:'Manage receivers and earned API credits',url:'https://aerodatabox.com/account/receivers',extraLabel:'How receiver credits work',extraUrl:'https://aerodatabox.com/feed',icon:'plane',brand:'ADB',logoDomain:'aerodatabox.com',tone:'blue'},
 {id:'dozzle',name:'Dozzle',group:'stats',sub:'Container logs',port:'1094',path:'/',icon:'terminal',brand:'DZ',logoDomain:'dozzle.dev',tone:'amber'},
 {id:'fr24',name:'Flightradar24',group:'feeders',sub:'Local feeder status',port:'8754',path:'/',icon:'radar',brand:'24',logoDomain:'flightradar24.com',tone:'gold'},
 {id:'airnav',name:'AirNav Radar',group:'feeders',sub:'EXTRPI737643',url:'https://www.airnavradar.com/stations/EXTRPI737643',icon:'radar',brand:'AN',logoDomain:'airnavradar.com',tone:'green'},
 {id:'flightdeck',name:'FlightDeck',group:'feeders',sub:'Feeder account',url:'https://www.tryflightdeck.com/map/account/feeder',icon:'plane',brand:'FD',logoDomain:'tryflightdeck.com',tone:'sky'},
 {id:'planefinder',name:'Plane Finder',group:'feeders',sub:'Receiver statistics',port:'30053',path:'/stats.html',extraLabel:'Feeder map',extraUrl:'',extraPort:'30053',extraPath:'/map.html',icon:'plane',brand:'PF',logoDomain:'planefinder.net',tone:'blue'},
 {id:'adsbx',name:'ADS-B Exchange',group:'feeders',sub:'Feeder status',url:'https://www.adsbexchange.com/myip/',extraLabel:'Feeder map',extraUrl:'https://globe.adsbexchange.com/?feed=CGyw2ZDXE-Y2',icon:'plane',brand:'AX',logoDomain:'adsbexchange.com',tone:'green'},
 {id:'flightaware',name:'FlightAware',group:'feeders',sub:'Local feeder status',port:'1093',path:'/',icon:'plane',brand:'FA',logoDomain:'flightaware.com',tone:'navy'}
];
const newFeederLinks=[
 {
  "id": "adsblol",
  "name": "adsb.lol",
  "group": "feeders",
  "sub": "Your feeder map and status",
  "url": "https://my.adsb.lol/",
  "extraLabel": "Feeder API key",
  "extraUrl": "https://www.adsb.lol/receiver",
  "icon": "radar",
  "brand": "LOL",
  "logoDomain": "adsb.lol",
  "tone": "teal"
 },
 {
  "id": "airplaneslive",
  "name": "airplanes.live",
  "group": "feeders",
  "sub": "Your feeder statistics",
  "url": "https://airplanes.live/myfeed/",
  "extraLabel": "Live map",
  "extraUrl": "https://globe.airplanes.live/",
  "icon": "plane",
  "brand": "AL",
  "logoDomain": "airplanes.live",
  "tone": "blue"
 },
 {
  "id": "adsbhub",
  "name": "ADSBHub",
  "group": "feeders",
  "sub": "Station statistics and graphs",
  "url": "https://www.adsbhub.org/statistic.php",
  "extraLabel": "Station list",
  "extraUrl": "https://www.adsbhub.org/stations.php",
  "icon": "radar",
  "brand": "AH",
  "logoDomain": "adsbhub.org",
  "tone": "teal"
 },
 {
  "id": "flyitaly",
  "name": "Fly Italy ADSB",
  "group": "feeders",
  "sub": "Feeder status",
  "url": "https://flyitalyadsb.com/en/community/feeder-status/",
  "extraLabel": "Lightcone stats",
  "extraUrl": "https://flyitalyadsb.com/en/community/lightcone/",
  "icon": "plane",
  "brand": "IT",
  "logoDomain": "flyitalyadsb.com",
  "tone": "green"
 },
 {
  "id": "adsbiq",
  "name": "ADSBiq",
  "group": "feeders",
  "sub": "Your stations and signal statistics",
  "url": "https://adsbiq.com/feeder/51a27442-b77e-45a3",
  "extraLabel": "Network stats",
  "extraUrl": "https://adsbiq.com/stats",
  "icon": "radar",
  "brand": "IQ",
  "logoDomain": "adsbiq.com",
  "tone": "blue"
 },
 {
  "id": "avioadsb",
  "name": "AvioADSB",
  "group": "feeders",
  "sub": "Your feeder statistics",
  "url": "https://avioadsb.org/station?id=743cc25e-05b7-472d-a6a7-f7f48d164a64",
  "icon": "plane",
  "brand": "AV",
  "logoDomain": "avioadsb.org",
  "tone": "teal"
 },
 {
  "id": "adsbfi",
  "name": "adsb.fi",
  "group": "feeders",
  "sub": "Feeder connection status",
  "url": "https://adsb.fi/",
  "extraLabel": "Network map",
  "extraUrl": "https://adsb.fi/network",
  "icon": "radar",
  "brand": "FI",
  "logoDomain": "adsb.fi",
  "tone": "blue"
 },
 {
  "id": "opensky",
  "name": "OpenSky Network",
  "group": "feeders",
  "sub": "My sensors and account",
  "url": "https://opensky-network.org/my-opensky/account",
  "icon": "plane",
  "brand": "OS",
  "logoDomain": "opensky-network.org",
  "tone": "navy"
 },
 {
  "id": "dataero",
  "name": "Dataero",
  "group": "feeders",
  "sub": "Feeder stats",
  "url": "https://radar.dataero.eu/user/dashboard",
  "extraLabel": "Map",
  "extraUrl": "https://radar.dataero.eu/map",
  "icon": "radar",
  "brand": "DE",
  "logoDomain": "radar.dataero.eu",
  "tone": "sky"
 }
];
const launcherFeederLinksV11042=[
 {
  "id": "theairtraffic",
  "name": "TheAirTraffic",
  "group": "feeders",
  "sub": "Your feeder status",
  "url": "https://theairtraffic.com/myip",
  "extraLabel": "Live map",
  "extraUrl": "https://globe.theairtraffic.com/",
  "icon": "radar",
  "brand": "AT",
  "logoDomain": "theairtraffic.com",
  "tone": "blue"
 },
 {
  "id": "theairtraffic-mlat",
  "name": "TheAirTraffic MLAT",
  "group": "feeders",
  "sub": "Your Polegate MLAT sync",
  "url": "https://theairtraffic.com/sync/uk-ireland/feeder?id=Polegate_ADS-B",
  "extraLabel": "Feeder network map",
  "extraUrl": "https://theairtraffic.com/feeder-map",
  "icon": "radar",
  "brand": "ML",
  "logoDomain": "theairtraffic.com",
  "tone": "blue"
 },
 {
  "id": "realtraffic",
  "name": "RealTraffic",
  "group": "feeders",
  "sub": "Feeder account dashboard",
  "url": "https://flyrealtraffic.com/account/dashboard",
  "extraLabel": "Live map",
  "extraUrl": "https://flyrealtraffic.com/livemap/",
  "icon": "radar",
  "brand": "RT",
  "logoDomain": "flyrealtraffic.com",
  "tone": "teal"
 },
 {
  "id": "planetrack",
  "name": "PlaneTrack",
  "group": "feeders",
  "sub": "Your provider dashboard",
  "url": "https://planetrack.ai/provider-dashboard.html",
  "extraLabel": "Live map",
  "extraUrl": "https://planetrack.ai/",
  "icon": "radar",
  "brand": "PT",
  "logoDomain": "planetrack.ai",
  "tone": "sky"
 },
 {
  "id": "mlatuk",
  "name": "mlat.uk",
  "group": "feeders",
  "sub": "Receiver stats and MLAT peers",
  "url": "https://www.mlat.uk/network",
  "extraLabel": "Live map",
  "extraUrl": "https://map.mlat.uk/",
  "icon": "radar",
  "brand": "UK",
  "logoDomain": "mlat.uk",
  "tone": "navy"
 },
 {
  "id": "adsbitalia",
  "name": "ADSB Italia",
  "group": "feeders",
  "sub": "Your feeder status",
  "url": "https://www.adsbitalia.it/status.html",
  "extraLabel": "Live map",
  "extraUrl": "https://map.adsbitalia.it/",
  "icon": "radar",
  "brand": "IT",
  "logoDomain": "adsbitalia.it",
  "tone": "green"
 },
 {
  "id": "mapflights",
  "name": "map.flights",
  "group": "feeders",
  "sub": "Station network and coverage",
  "url": "https://map.flights/stations",
  "extraLabel": "Live map",
  "extraUrl": "https://map.flights/",
  "icon": "radar",
  "brand": "MF",
  "logoDomain": "map.flights",
  "tone": "violet"
 },
 {
  "id": "skydex",
  "name": "Skydex",
  "group": "feeders",
  "sub": "Measured receiver coverage",
  "url": "https://skydex.online/adsb/coverage",
  "extraLabel": "Live network map",
  "extraUrl": "https://skydex.online/adsb/live",
  "icon": "radar",
  "brand": "SD",
  "logoDomain": "skydex.online",
  "tone": "teal"
 },
 {
  "id": "planewatch",
  "name": "Plane.watch",
  "group": "feeders",
  "sub": "Feeder account",
  "url": "https://atc.plane.watch/",
  "extraLabel": "Live map",
  "extraUrl": "https://app.plane.watch/",
  "icon": "radar",
  "brand": "PW",
  "logoDomain": "plane.watch",
  "tone": "sky"
 }
];
defaultLinks.push(...newFeederLinks,...launcherFeederLinksV11042);
function migrateLauncherFeederLinks(list){
 const normalize=value=>String(value||'').trim().toLowerCase().replace(/[^a-z0-9]/g,'');
 for(const row of list){
  if(['dataero','dataaero'].includes(normalize(row.id))||['dataero','dataaero'].includes(normalize(row.name)))row.group='feeders';
 }
 for(const item of launcherFeederLinksV11042){
  const existing=list.find(row=>normalize(row.id)===normalize(item.id)||normalize(row.name)===normalize(item.name));
  if(existing){existing.group='feeders';if(['theairtraffic','theairtraffic-mlat','realtraffic'].includes(item.id))Object.assign(existing,{url:item.url,sub:item.sub,extraLabel:item.extraLabel,extraUrl:item.extraUrl});}
  else if(list.length<100)list.push({...item});
 }
 return list;
}
const tatThreeLinks={"group":"feeders","sub":"Live aircraft map","url":"https://globe.theairtraffic.com/","extraLabel":"Feeder status","extraUrl":"https://theairtraffic.com/myip","thirdLabel":"MLAT feeder status","thirdUrl":"https://theairtraffic.com/sync/uk-ireland/feeder?id=Polegate_ADS-B"};
function mergeTatLinks(list){
 const norm=v=>String(v||'').toLowerCase().replace(/[^a-z0-9]/g,'');
 const isMain=r=>norm(r.id)==='theairtraffic'||norm(r.name)==='theairtraffic';
 const isMlat=r=>norm(r.id)==='theairtrafficmlat'||norm(r.name)==='theairtrafficmlat';
 let main=list.find(isMain);
 if(!main){main=list.find(isMlat);if(main)Object.assign(main,{id:'theairtraffic',name:'TheAirTraffic'});}
 if(main){Object.assign(main,{id:'theairtraffic',name:'TheAirTraffic'},tatThreeLinks);for(let i=list.length-1;i>=0;i--)if(list[i]!==main&&(isMain(list[i])||isMlat(list[i])))list.splice(i,1);}
 return list;
}
mergeTatLinks(defaultLinks);
const fr24Stats={extraLabel:'Feeder stats',extraUrl:'https://www.flightradar24.com/account/feed-stats/'};
Object.assign(defaultLinks.find(x=>x.id==='fr24'),fr24Stats);
const linksKey='airspace-analytics-links';
const linksMigration='airspace-links-v19';
function migrateLinks(){
 if(localStorage.getItem(linksMigration))return;
 try {
  const existing=JSON.parse(localStorage.getItem(linksKey));
  if(Array.isArray(existing)){
   // Keep genuine user-added links, without letting older defaults overwrite the new ports.
   const builtIn=/^(adsb\.im|aerodrome|skystats|aircraft map|receiver graphs|dozzle|flightradar24|airnav radar|flightdeck|plane finder|ads-b exchange|flightaware|tar1090 map)$/i;
   const custom=existing.filter(x=>x&&typeof x.name==='string'&&!builtIn.test(x.name.trim()))
     .map(x=>({...x,group:x.group==='feeders'?'feeders':'stats'}));
   localStorage.setItem(linksKey,JSON.stringify([...defaultLinks,...custom]));
  }else localStorage.setItem(linksKey,JSON.stringify(defaultLinks));
 }catch{localStorage.setItem(linksKey,JSON.stringify(defaultLinks))}
 localStorage.setItem(linksMigration,'1');
}
// Repair built-in links exactly once after the v1.9 launcher change.
// Preserve user-created shortcuts rather than wiping all local preferences.
function restoreV193Launcher(){
 const marker='airspace-links-v193-repaired';
 if(localStorage.getItem(marker))return;
 try{
  const previous=JSON.parse(localStorage.getItem(linksKey)||'null');
  const defaultIds=new Set(defaultLinks.map(x=>x.id));
  const defaultNames=new Set(defaultLinks.map(x=>x.name.toLowerCase()));
  const legacyNames=new Set(['aircraft map','receiver graphs','airspace analytics']);
  const added=Array.isArray(previous)?previous.filter(x=>x&&typeof x.name==='string'&&!defaultIds.has(x.id)&&!defaultNames.has(x.name.trim().toLowerCase())&&!legacyNames.has(x.name.trim().toLowerCase())):[];
  localStorage.setItem(linksKey,JSON.stringify([...defaultLinks,...added]));
 }catch{localStorage.setItem(linksKey,JSON.stringify(defaultLinks));}
 localStorage.setItem(marker,'1');
}
function legacyLinks(){
 try{
  migrateLinks();restoreV193Launcher();
  let list=JSON.parse(localStorage.getItem(linksKey));
  if(!Array.isArray(list))list=defaultLinks.slice();
  if(!localStorage.getItem('airspace-feeder-links-v11032')){
   for(const item of newFeederLinks)if(!list.some(x=>x.id===item.id||String(x.name).trim().toLowerCase()===item.name.toLowerCase()))list.push(item);
   const fr24=list.find(x=>x.id==='fr24');if(fr24&&!fr24.extraLabel&&!fr24.extraUrl&&!fr24.extraPort)Object.assign(fr24,fr24Stats);
   localStorage.setItem(linksKey,JSON.stringify(list));
   localStorage.setItem('airspace-feeder-links-v11032','1');
  }
  if(!localStorage.getItem('airspace-feeder-links-v11042')){
   migrateLauncherFeederLinks(list);
   localStorage.setItem(linksKey,JSON.stringify(list));
   localStorage.setItem('airspace-feeder-links-v11042','1');
  }
  if(!localStorage.getItem('airspace-tat-three-v11043')){
   mergeTatLinks(list);localStorage.setItem(linksKey,JSON.stringify(list));localStorage.setItem('airspace-tat-three-v11043','1');
  }
  return list;
 }catch{return defaultLinks.slice()}
}
function getLinks(){return sharedPrefs&&Array.isArray(sharedPrefs.links)?sharedPrefs.links:legacyLinks()}
function storeShared(value){
 sharedPrefs=value;
 try{localStorage.setItem(exclusionKey,JSON.stringify(value.excluded_days));if(value.links)localStorage.setItem(linksKey,JSON.stringify(value.links));}catch{}
 return value;
}
async function postShared(payload){
 const response=await fetch('/api/preferences',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload),cache:'no-store'});
 const result=await response.json();
 if(!response.ok)throw Error(result.error||'Could not save shared settings');
 return result;
}
async function syncShared(){
 if(sharedRequest)return sharedRequest;
 sharedRequest=(async()=>{
  const marker='airspace-shared-browser-v1';
  let client=localStorage.getItem(marker);
  if(!client){
   // Capture old values before downloading shared state. Import each browser once.
   client=globalThis.crypto?.randomUUID?.()||('browser-'+Date.now()+'-'+Math.random().toString(36).slice(2));
   const pending=localStorage.getItem(marker+'-pending')||client;
   localStorage.setItem(marker+'-pending',pending);
   const legacy=localStorage.getItem(exclusionKey);
   let oldDates=null;
   if(legacy!==null){try{const parsed=JSON.parse(legacy);if(Array.isArray(parsed))oldDates=parsed.filter(x=>typeof x==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(x)).slice(0,64)}catch{}}
   const hasLegacyLinks=localStorage.getItem(linksKey)!==null;
   const result=await postShared({action:'migrate',client:pending,excluded_days:oldDates,links:legacyLinks(),has_legacy_links:hasLegacyLinks});
   localStorage.setItem(marker,pending);
   localStorage.removeItem(marker+'-pending');
   return storeShared(result);
  }
  return storeShared(await api('/api/preferences'));
 })().then(value=>{sharedSyncError='';return value;},error=>{sharedSyncError=error.message||'Shared settings unavailable';throw error;}).finally(()=>{sharedRequest=null});
 return sharedRequest;
}
async function writeShared(payload){
 if(!sharedPrefs)await syncShared();
 return storeShared(await postShared(payload));
}
async function putLinks(links){if(!sharedPrefs)await syncShared();await writeShared({action:'links',revision:sharedPrefs.revision,links})}
function icon(name,size=18){
 const paths={
  grid:'<rect x="3" y="3" width="7" height="7" rx="1.4"/><rect x="14" y="3" width="7" height="7" rx="1.4"/><rect x="3" y="14" width="7" height="7" rx="1.4"/><rect x="14" y="14" width="7" height="7" rx="1.4"/>',
  radar:'<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><path d="M12 12l7-7"/><circle cx="16" cy="8" r="1" fill="currentColor"/>',
  chart:'<path d="M3 3v18h18"/><path d="m6 16 5-6 4 3 5-8"/>',
  activity:'<path d="M2 12h4l3-8 5 16 3-8h5"/>',
  layers:'<rect x="4" y="4" width="16" height="16" rx="2"/><path d="M4 10h16M10 4v16"/>',
  compare:'<path d="M3 5h8v14H3zM13 5h8v14h-8z"/><path d="m6 13 2-3 2 2m5 2 2-4 2 1"/>',
  plane:'<path d="M21 3 3 10l7 3 3 7 8-17ZM10 13l5-5"/>',
  database:'<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14c0 1.7 4 3 9 3s9-1.3 9-3V5M3 12c0 1.7 4 3 9 3s9-1.3 9-3"/>',
  settings:'<path d="M12 2v3m0 14v3M2 12h3m14 0h3M4.9 4.9 7 7m10 10 2.1 2.1M19.1 4.9 17 7M7 17l-2.1 2.1"/><circle cx="12" cy="12" r="5"/>',
  external:'<path d="M13 5h6v6m0-6-9 9"/><path d="M19 14v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h4"/>',
  chevron:'<path d="m9 18 6-6-6-6"/>',
  clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l4 2"/>',
  search:'<circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/>',
  menu:'<path d="M4 6h16M4 12h16M4 18h16"/>',
  download:'<path d="M12 3v12m-5-5 5 5 5-5M4 17v4h16v-4"/>',
  refresh:'<path d="M20 12a8 8 0 0 1-14 5M4 12A8 8 0 0 1 18 7M4 17v-5h5m6-5h5V2"/>',
  plus:'<path d="M12 5v14M5 12h14"/>',
  bookmark:'<path d="M5 3h14v18l-7-4-7 4V3Z"/>',
  info:'<circle cx="12" cy="12" r="9"/><path d="M12 11v6m0-10v1"/>',
  bars:'<path d="M5 20v-9m7 9V4m7 16v-6"/>',
  list:'<path d="M4 6h16M4 12h16M4 18h16"/>',
  eye:'<path d="M2 12c2.5-4 5.8-6 10-6s7.5 2 10 6c-2.5 4-5.8 6-10 6S4.5 16 2 12Z"/><circle cx="12" cy="12" r="3"/>',
  upload:'<path d="M12 16V4m-5 5 5-5 5 5M4 18v3h16v-3"/>',
  map:'<path d="m3 5 6-2 6 2 6-2v16l-6 2-6-2-6 2V5ZM9 3v16m6-14v16"/>',
  terminal:'<rect x="2" y="3" width="20" height="18" rx="2"/><path d="m6 8 4 4-4 4m6 0h6"/>',
  shield:'<path d="m12 2 9 4v6c0 5-4 9-9 10-5-1-9-5-9-10V6l9-4Z"/><path d="m8 12 3 3 5-6"/>',
  alert:'<path d="M12 3 2 21h20L12 3Zm0 6v5m0 3v1"/>',
  moon:'<path d="M20 15A8 8 0 0 1 9 4 8 8 0 1 0 20 15Z"/>',
  sun:'<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l2 2m10 10 2 2M19 5l-2 2M7 17l-2 2"/>'
 };
 return `<svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}" viewBox="0 0 24 24" stroke="currentColor" stroke-width="1.6" fill="none" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths[name]||paths.grid}</svg>`;
}
const pages=[['explore','Traffic','chart'],['live','Live ADS-B','terminal'],['alerts','Alerts','bell'],['flights','Flights','plane'],['tracker','Flight Tracker','plane'],['database','Database','database'],['settings','Settings','settings']];
const names={home:'Launcher',...Object.fromEntries(pages.map(x=>[x[0],x[1]]))};
let currentPage='home',currentChart='line',currentAnalytics=null,latestOverview=null,healthInfo=null,activeTimer=null,renderId=0;
let settingsSection='overview',serverStatusSection='network',apiSettingsSection='adsb';
const zoomHistory=[];
// One-time migration: old v1.5 range preferences should not replace the new yearly entry point.
if(!localStorage.getItem('airspace-v16-started')){
 Object.assign(state,{period:'all',bucket:'year',metric:'flights',type:'all',airline:'all',category:'all',icao:'all',chart:'bar',filtersEnabled:false,heatScope:'follow'});
 localStorage.setItem('airspace-v16-started','1');persist();
}
if(state.filtersEnabled===undefined)state.filtersEnabled=false;
if(!['year','month'].includes(state.heatScope))state.heatScope='month';

function setTheme(theme){document.documentElement.dataset.theme=theme||'dark';state.theme=theme;persist()}
setTheme('dark');
setTodayWindow();

function shell(){
 $('#app').innerHTML=`<div class="overlay" id="overlay"></div><div class="layout">
   <aside class="sidebar" id="sidebar" aria-hidden="true"><span id="sidebarDot"></span><span id="sidebarTitle"></span><span id="sidebarDetail"></span><span class="versionValue"></span></aside>
   <div class="workspace"><header class="topbar streamlined-topbar">
     <div class="topbar-left">
       <a class="top-icon-link" href="/" title="Home launcher" aria-label="Home">${icon('grid',19)}</a>
       <a class="top-nav-link" href="/analytics#explore" data-page="explore">Traffic</a>
        <a class="top-nav-link" href="/analytics#live" data-page="live">Live ADS-B</a>
       <a class="top-nav-link" href="/analytics#alerts" data-page="alerts">Alerts</a>
        <a class="top-nav-link" href="/analytics#flights" data-page="flights">Flights</a>
        <a class="top-nav-link" href="/analytics#tracker" data-page="tracker">Flight Tracker</a>
       <strong id="topTitle" class="sr-only">Traffic</strong>
     </div>
     <div class="top-actions">
       <span class="sr-only"><span id="topDot"></span><span id="topStatus"></span></span>
       <a class="top-icon-link top-settings" href="/analytics#settings" data-page="settings" title="Settings" aria-label="Settings">${icon('settings',20)}</a>
     </div>
   </header><main class="content" id="page" aria-live="polite"></main></div>
 </div><div class="toast-wrap" id="toasts" role="status" aria-live="polite"></div>`;
 $('#overlay').onclick=()=>setMenu(false);
}
function nav([id,title,ic]){return `<a class="nav-link" href="#${id}" data-page="${id}">${icon(ic)}<span>${title}</span></a>`}
function setMenu(open){$('#sidebar').classList.toggle('open',open);$('#overlay').classList.toggle('show',open)}
function toast(){/* Quiet personal dashboard: no transient notification overlays. */}
function setStatus(h){healthInfo=h;const good=h?.fresh===true;const msg=good?'Aerodrome connected':h?.ok?'Data may be delayed':'Database unavailable';for(const id of ['sidebarDot','topDot']){$('#'+id).classList.toggle('good',good);$('#'+id).classList.toggle('bad',!!h&&!good)}$('#sidebarTitle').textContent=msg;$('#topStatus').textContent=good?'Data updating':'Check data';$('#sidebarDetail').textContent=h?.last_sighting?`Latest observation: ${when(h.last_sighting)}`:'Read-only historical data connection';}
async function api(path,params={}){const url=new URL(path,location.origin);Object.entries(params).forEach(([k,v])=>{if(v!==null&&v!==undefined&&v!=='')url.searchParams.set(k,String(v))});const res=await fetch(url,{cache:'no-store'});let d;try{d=await res.json()}catch{throw Error('The local website is unavailable.')};if(!res.ok)throw Error(d.error||'Request failed');return d}
const timerDate=(d)=>d?d:new Date().toISOString().slice(0,16);
function title(eyebrow,heading,subtitle='',accessory=''){return `<div class="page-heading"><div><h1 class="page-title">${esc(heading)}</h1>${subtitle&&currentPage!=='explore'?`<p class="page-subtitle">${subtitle}</p>`:''}</div>${accessory}</div>`}
function stat(label,value,meta,ic='chart'){return `<article class="stat-card"><div class="stat-label"><span>${esc(label)}</span><span class="stat-icon">${icon(ic)}</span></div><div class="stat-value">${value}</div><div class="stat-meta">${meta}</div></article>`}
function section(h,sub='',right=''){return `<div class="section-heading"><div><h2>${h}</h2>${sub?`<p>${sub}</p>`:''}</div>${right}</div>`}
const primaryAnalytics={name:'Airspace Analytics',id:'analytics',sub:'Explore your aircraft history',group:'stats',icon:'chart',brand:'AA',logoSrc:'/favicon.svg',tone:'aqua'};
const launcherLogoDomains={planespotters:'planespotters.net',hpradar:'hpradar.com',adsbwin:'adsb.win',flyoverhead:'flyoverhead.com',avdelphi:'avdelphi.com'};
function branding(it){
 const initials=String(it.brand||it.name?.replace(/[^a-zA-Z0-9]/g,'').slice(0,2)||'↗').slice(0,4).toUpperCase();
 const nameKey=String(it.name||'').toLowerCase().replace(/[^a-z0-9]/g,'');
 const domain=String(it.logoDomain||launcherLogoDomains[nameKey]||'').trim();
 const logo=/^[a-z0-9.-]+\.[a-z]{2,}$/i.test(domain)?`<img src="https://www.google.com/s2/favicons?domain=${encodeURIComponent(domain)}&sz=128" alt="" loading="lazy" decoding="async" onerror="this.remove()">`:'';
 const selfLogo=/^\/[a-z0-9/_-]+\.svg$/i.test(it.logoSrc||'')?`<img src="${esc(it.logoSrc)}" alt="" loading="lazy" onerror="this.remove()">`:'';
 const officialLogo=it.id==='aerodrome'?'<img src="/brand/aerodrome.svg" alt="" loading="lazy" onerror="this.remove()">':
   it.id==='skystats'?'<img src="https://raw.githubusercontent.com/tomcarman/skystats/main/docs/logo/logo_icon.png" alt="" loading="lazy" decoding="async" onerror="this.remove()">':'';
 return `<span class="launcher-link-icon brand-${esc(it.tone||'teal')}" aria-hidden="true">${officialLogo||selfLogo||logo}<span class="brand-fallback">${esc(initials)}</span></span>`;
}
function launcherEntry(it,primary=false){
 const destination=primary?'/analytics#explore':hrefFor(it);
 const secondary=!primary&&it.extraLabel?hrefFor({url:it.extraUrl||'',port:it.extraPort||it.port,path:it.extraPath||'/' }):null;
 const third=!primary&&it.thirdLabel?hrefFor({url:it.thirdUrl||'',port:it.thirdPort||'',path:it.thirdPath||'/'}):null;
 const shortcuts=[secondary?`<a class="launcher-sub-link" href="${esc(secondary)}" target="_blank" rel="noopener noreferrer">${icon('map',14)} ${esc(it.extraLabel)} ${icon('external',12)}</a>`:'',third?`<a class="launcher-sub-link" href="${esc(third)}" target="_blank" rel="noopener noreferrer">${icon('radar',14)} ${esc(it.thirdLabel)} ${icon('external',12)}</a>`:''].filter(Boolean);
 return `<div class="launcher-card ${primary?'launcher-primary':''} ${!destination?'disabled':''}">
   <a class="launcher-card-main" ${destination?`href="${esc(destination)}" ${primary?'':'target="_blank" rel="noopener noreferrer"'}`:'aria-disabled="true"'}>
     ${branding(it)}<span class="launcher-link-text"><strong>${esc(it.name)}</strong><small>${esc(it.sub||'Open website')}</small></span><span class="launcher-link-arrow">${icon(primary?'chevron':'external',16)}</span>
   </a>${shortcuts.length?`<div class="launcher-sub-links">${shortcuts.join('')}</div>`:''}
 </div>`;
}
function launcherGroup(heading,items,primary=false){return `<section class="launcher-section"><h2>${esc(heading)}</h2><div class="launcher-list">${primary?launcherEntry(primaryAnalytics,true):''}${items.map(it=>launcherEntry(it)).join('')}</div></section>`}
function hrefFor(link){const host=location.hostname;const proto=location.protocol==='https:'?'https:':'http:';const path=String(link.path||'/');if(link.url){try{const u=new URL(link.url);if(!['http:','https:'].includes(u.protocol))return null;return u.href}catch{return null}}
 if(link.port===''||link.port===null||link.port===undefined)return null;
 const port=link.port?':'+link.port:'';
 return `${proto}//${host}${port}${path.startsWith('/')?path:'/'+path}`;
}

function networkStatusMarkup(){
 return '<section class="settings-network-section"><h2>Network Status</h2><div class="network-panel"><div id="networkCurrent" aria-live="polite">Checking server Wi-Fi…</div><div id="wifiControl"><p class="muted tiny">Checking Wi-Fi switching availability…</p></div><details class="network-history"><summary>Connection history</summary><div id="networkHistory">Waiting for readings…</div><small>Observed intervals only, from installation onwards. Gaps are not measured outages.</small></details></div></section>';
}
function networkProbeLabel(value){return ({reachable:'Reachable',no_reply:'No reply',unknown:'Unknown'})[value]||'Unknown'}
function networkWifiLabel(value){return ({connected:'Connected',disconnected:'Disconnected',connecting:'Connecting',unknown:'Unknown'})[value]||'Unknown'}
function networkDuration(seconds){return seconds<60?seconds+'s':Math.floor(seconds/60)+'m '+seconds%60+'s'}
function renderWifiControl(target,control){
 if(!target||target.dataset.busy==='1')return;
 if(!control?.enabled){
  target.innerHTML='<p class="muted tiny">Wi-Fi switching requires one-time Ubuntu setup. Monitoring works without it.</p><code class="network-setup">cd "$(systemctl show airspace-analytics.service -p WorkingDirectory --value)" &amp;&amp; sudo bash scripts/install-wifi-switch.sh</code>';
  return;
 }
 const last=control.last, busy=last?.state==='switching'&&Date.now()/1000-last.at<360;
 target.innerHTML='<div class="network-heading"><strong>Preferred Wi-Fi</strong><span>'+esc(control.preferred?control.preferred+' GHz':'Unknown')+'</span></div><div class="network-switch-buttons"><button type="button" class="btn small" data-band="2.4" '+(busy?'disabled':'')+'>Switch to 2.4 GHz</button><button type="button" class="btn small" data-band="5" '+(busy?'disabled':'')+'>Switch to 5 GHz</button></div><p class="muted tiny">Retries the preferred band every 30 minutes if visible and the fallback is working. Switching may briefly disconnect the receiver.</p><div class="tiny" role="status">'+esc(wifiControlMessage(last))+'</div>';
 target.querySelectorAll('[data-band]').forEach(b=>b.onclick=async()=>{
  if(!confirm('Switch to '+b.dataset.band+' GHz? The site may temporarily disconnect. The helper will try to restore the previous profile if the switch fails.'))return;
  target.dataset.busy='1';target.querySelectorAll('button').forEach(x=>x.disabled=true);
  target.querySelector('[role=status]').textContent='Requesting switch…';
  try{
   const response=await fetch('/api/monitoring/wifi',{method:'POST',headers:{'Content-Type':'application/json','X-Airspace-Wifi':'1'},body:JSON.stringify({band:b.dataset.band})});
   const data=await response.json();if(!response.ok)throw Error(data.error||'Switch rejected');
   target.querySelector('[role=status]').textContent='Switch accepted. Reconnecting…';
  }catch(e){target.querySelector('[role=status]').textContent='Switch status: '+e.message+' — check again after reconnecting.'}
  finally{setTimeout(()=>{delete target.dataset.busy},4000)}
 });
}
function wifiControlMessage(last){
 if(last?.state==='reverted')return 'Could not connect to that Wi-Fi network. The previous connection was restored.';
 if(last?.state==='rollback_failed')return 'The Wi-Fi switch failed and the previous connection could not be verified. Check the server network locally.';
 const message=String(last?.message||'');
 if(/nmcli|journalctl/i.test(message))return 'The Wi-Fi switch did not complete. Check the server network and try again.';
 return message||'Ready to switch.';
}
async function refreshNetworkStatus(target){
 if(!target?.isConnected)return;
 const controller=new AbortController(), timeout=setTimeout(()=>controller.abort(),5000);
 try{
  const response=await fetch('/api/monitoring/network',{signal:controller.signal,cache:'no-store'});
  if(!response.ok)throw Error('Network status unavailable');
  const d=await response.json(),r=d.current;
  if(!target.isConnected)return;
  if(d.stale||!r){target.textContent='Waiting for a fresh server reading…'}
  else{
   const items=[['Wi-Fi network',r.ssid],['Frequency band',r.band],['Frequency / channel',r.frequency_mhz==null?null:r.frequency_mhz+' MHz'+(r.channel==null?'':' · Ch '+r.channel)],['Signal strength',r.signal_dbm==null?(r.signal_percent==null?null:r.signal_percent+'%'):r.signal_dbm+' dBm'],['Local IP',r.ip],['Router',networkProbeLabel(r.gateway_status)],['Internet probe',networkProbeLabel(r.internet)]];
   target.innerHTML='<div class="network-heading"><strong>'+esc(networkWifiLabel(r.wifi))+'</strong><span class="chip '+(r.wifi==='connected'?'aqua':r.wifi==='disconnected'?'red':'warn')+'">'+esc(r.band||'Band unknown')+'</span></div><dl class="network-grid">'+items.map(([key,value])=>'<div><dt>'+esc(key)+'</dt><dd>'+esc(value??'—')+'</dd></div>').join('')+'</dl><small>Last checked '+esc(when(r.at,{second:'2-digit'}))+' · Ping results, not proof of ISP failure.</small>';
  }
  renderWifiControl(target.parentElement.querySelector('#wifiControl'),d.control);
  const history=target.parentElement.querySelector('#networkHistory');
  if(history)history.innerHTML=(d.history||[]).map(h=>'<div class="network-event"><strong>'+esc(networkWifiLabel(h.wifi))+' · '+esc(h.band||'Band unknown')+'</strong><span>'+esc(h.ssid||'No SSID')+' · Internet: '+esc(networkProbeLabel(h.internet))+' · Router: '+esc(networkProbeLabel(h.gateway_status))+'</span><small>'+esc(when(h.started_at,{second:'2-digit'}))+' · observed '+esc(networkDuration(Math.max(0,h.last_seen-h.started_at)))+'</small></div>').join('')||'No history recorded yet.';
 }catch{if(target.isConnected)target.textContent='Server unreachable or network status unavailable.'}
 finally{clearTimeout(timeout);if(target.isConnected)setTimeout(()=>refreshNetworkStatus(target),10000)}
}


function systemStatusMarkup(){
 return '<section class="settings-network-section"><h2>Live readings</h2><div class="network-panel" id="systemPanel"><div id="systemCurrent" aria-live="polite">Checking server…</div><div class="network-heading"><strong>CPU temperature history</strong><select id="systemRange" aria-label="Temperature history range"><option value="3600">1 hour</option><option value="86400">24 hours</option></select></div><div id="systemGraph">Waiting for readings…</div><small>1-minute samples · Local server history · Gaps are not interpolated.</small></div></section>';
}
function systemTemperatureLabel(t){return t==null?'Unavailable':t>=85?'Hot':t>=70?'Warm':'Normal'}
function systemTemperatureGraph(rows,seconds){
 const end=Math.floor(Date.now()/1000),start=end-seconds;
 const data=rows.filter(r=>Number.isFinite(r.temperature_c)&&Number.isFinite(r.at)&&r.at>=start&&r.at<=end).sort((a,b)=>a.at-b.at);
 if(!data.length)return '<p class="muted tiny">No temperature history recorded yet.</p>';
 const low=Math.min(30,Math.floor(Math.min(...data.map(r=>r.temperature_c))/10)*10),high=Math.max(90,Math.ceil(Math.max(...data.map(r=>r.temperature_c))/10)*10);
 const x=t=>36+ (t-start)/seconds*284,y=t=>105-(t-low)/(high-low)*89;
 let d='',last=null;
 for(const r of data){d+=(last!=null&&r.at-last<=150?' L':' M')+x(r.at).toFixed(1)+' '+y(r.temperature_c).toFixed(1);last=r.at}
 const grid=[low,(low+high)/2,high].map(t=>'<line x1="36" x2="320" y1="'+y(t)+'" y2="'+y(t)+'" stroke="currentColor" opacity=".13"/><text x="31" y="'+(y(t)+3)+'" text-anchor="end" font-size="10" fill="currentColor">'+Math.round(t)+'°</text>').join('');
 const latest=data[data.length-1];
 return '<svg viewBox="0 0 330 130" width="100%" role="img" aria-label="CPU temperature history, latest '+latest.temperature_c.toFixed(1)+' degrees Celsius" style="max-height:220px">'+grid+'<path d="'+d+'" fill="none" stroke="#2bbd96" stroke-width="1.8" stroke-linejoin="round"/><circle cx="'+x(latest.at).toFixed(1)+'" cy="'+y(latest.temperature_c).toFixed(1)+'" r="2.5" fill="#2bbd96"/><text x="36" y="123" font-size="10" fill="currentColor">'+(seconds===3600?'1h ago':'24h ago')+'</text><text x="320" y="123" text-anchor="end" font-size="10" fill="currentColor">Now</text></svg><small>Min '+Math.min(...data.map(r=>r.temperature_c)).toFixed(1)+'°C · Max '+Math.max(...data.map(r=>r.temperature_c)).toFixed(1)+'°C</small>';
}
function mountSystemStatus(panel){
 if(!panel)return;
 const target=panel.querySelector('#systemCurrent'),graph=panel.querySelector('#systemGraph'),range=panel.querySelector('#systemRange');
 let history=[];
 const draw=()=>{graph.innerHTML=systemTemperatureGraph(history,+range.value)};
 range.onchange=draw;
 async function refresh(){
  if(!panel.isConnected)return;
  if(document.hidden){setTimeout(refresh,10000);return}
  const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),5000);
  try{
   const response=await fetch('/api/monitoring/system',{signal:controller.signal,cache:'no-store'});
   if(!response.ok)throw Error('System status unavailable');
   const d=await response.json(),r=d.current;
   if(!panel.isConnected)return;
   history=Array.isArray(d.history)?d.history:[];draw();
   if(d.stale||!r){target.textContent='Waiting for a fresh server reading…';return}
   const t=r.temperature_c,label=systemTemperatureLabel(t),mem=r.memory;
   const profile=({'balanced':'Balanced','performance':'Performance','power-saver':'Power Saver'})[r.power_profile]||'Unavailable';
   const items=[['CPU temperature',t==null?'Unavailable':t.toFixed(1)+'°C'],['CPU usage',r.cpu_percent==null?'Measuring…':r.cpu_percent.toFixed(1)+'%'],['RAM usage',mem?mem.percent.toFixed(1)+'% · '+(mem.used_bytes/1073741824).toFixed(1)+' / '+(mem.total_bytes/1073741824).toFixed(1)+' GiB':'Unavailable'],['Power profile',profile],['Fan speed',r.fan_rpm?.length?r.fan_rpm.map(v=>v+' RPM').join(' / '):'Unavailable']];
   target.innerHTML='<div class="network-heading"><strong>Live readings</strong><span class="chip '+(t==null?'':t>=85?'red':t>=70?'warn':'aqua')+'">'+esc(label)+'</span></div><dl class="network-grid">'+items.map(([key,value])=>'<div><dt>'+esc(key)+'</dt><dd>'+esc(value)+'</dd></div>').join('')+'</dl><small>Last checked '+esc(when(r.at,{second:'2-digit'}))+'</small>';
  }catch{if(panel.isConnected){target.textContent='Server status unavailable.';graph.innerHTML='<p class="muted tiny">Could not refresh history.</p>'}}
  finally{clearTimeout(timeout);if(panel.isConnected)setTimeout(refresh,10000)}
 }
 refresh();
}

function performanceControlMarkup(){
 return '<section class="settings-network-section"><h2>Performance &amp; Cooling</h2><div class="network-panel" id="performancePanel"><div id="performanceCurrent" aria-live="polite">Checking performance mode…</div><div class="performance-controls"><button class="btn" type="button" data-performance-mode="silent">Silent fans</button><button class="btn" type="button" data-performance-mode="maximum">Maximum performance</button></div><div class="performance-schedule"><label><input id="performanceScheduleEnabled" type="checkbox" checked> Automatic daily schedule</label><div class="performance-times"><label>Quiet mode starts<input id="performanceQuietStart" type="time" value="23:00"></label><label>Maximum performance starts<input id="performanceMaximumStart" type="time" value="02:00"></label></div><button class="btn small" type="button" id="savePerformanceSchedule">Save schedule</button><span id="performanceFeedback" class="tiny muted" role="status"></span></div><small>Silent mode schedules the existing CPU latency service to restart at the next maximum-performance time, then stops it. Maximum performance cancels the pending restart and starts the service. Physical fan speed remains controlled by the laptop.</small></div></section>';
}
function mountPerformanceControl(panel){
 if(!panel)return;
 const current=panel.querySelector('#performanceCurrent'),feedback=panel.querySelector('#performanceFeedback');
 async function refresh(){
  try{const r=await fetch('/api/performance',{cache:'no-store'});if(!r.ok)throw Error();const d=await r.json();
   current.innerHTML='<strong>'+esc(d.active_mode==='maximum'?'Maximum performance':d.active_mode==='silent'?'Silent / cooldown':'Mode unavailable')+'</strong><span class="muted tiny"> · '+'latency service '+(d.latency_service_active?'running':'stopped')+'</span>';
   panel.querySelector('#performanceScheduleEnabled').checked=d.schedule.enabled;
   panel.querySelector('#performanceQuietStart').value=d.schedule.quiet_start;
   panel.querySelector('#performanceMaximumStart').value=d.schedule.maximum_start;
   panel.querySelectorAll('[data-performance-mode]').forEach(b=>b.classList.toggle('selected',b.dataset.performanceMode===d.active_mode));
   feedback.textContent=!d.helper_ready?'Permission helper needs updating. Run: cd "$(systemctl show airspace-analytics.service -p WorkingDirectory --value)" && sudo bash scripts/install.sh':(d.error|| (d.schedule.enabled?'Next automatic switch: '+d.next_switch:'Automatic schedule disabled'));
  }catch{current.textContent='Performance controls unavailable. Refresh the root-owned helper with the dashboard installer.'}
 }
 panel.querySelectorAll('[data-performance-mode]').forEach(b=>b.onclick=async()=>{
  b.disabled=true;feedback.textContent='Applying…';
  try{const r=await fetch('/api/performance',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode:b.dataset.performanceMode})});const d=await r.json();if(!r.ok)throw Error(d.error||'Could not apply mode');feedback.textContent='Mode applied';await refresh()}catch(e){feedback.textContent=e.message}finally{b.disabled=false}
 });
 panel.querySelector('#savePerformanceSchedule').onclick=async()=>{
  const b=panel.querySelector('#savePerformanceSchedule');b.disabled=true;feedback.textContent='Saving…';
  try{const r=await fetch('/api/performance',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({schedule:{enabled:panel.querySelector('#performanceScheduleEnabled').checked,quiet_start:panel.querySelector('#performanceQuietStart').value,maximum_start:panel.querySelector('#performanceMaximumStart').value}})});const d=await r.json();if(!r.ok)throw Error(d.error||'Could not save schedule');feedback.textContent='Schedule saved';await refresh()}catch(e){feedback.textContent=e.message}finally{b.disabled=false}
 };
 refresh();setInterval(()=>{if(panel.isConnected&&!document.hidden)refresh()},15000);
}
async function renderHome(){
 const configured=getLinks();
 $('#page').innerHTML=`<div class="launcher-screen"><header class="launcher-header"><div class="launcher-brand"><span class="launcher-brand-icon">${icon('radar',23)}</span><div><h1>Airspace</h1><span>Your receiver tools</span></div></div><a class="launcher-settings" href="/analytics#settings" title="Manage links" aria-label="Settings">${icon('settings',19)}</a></header>
 ${launcherGroup('View Stats',configured.filter(x=>x.group!=='feeders'),true)}
 ${launcherGroup('Feeder Website Status',configured.filter(x=>x.group==='feeders'))}
 <footer class="launcher-footer"><span><i class="dot" id="launcherDot"></i><span id="launcherStatus">Checking Aerodrome</span></span><a href="/analytics#settings">Manage shortcuts</a></footer></div>`;
 // Inline image onerror attributes are blocked by the CSP. Detect
 // genuine image loads so failed favicon requests retain the initials.
 $$('.launcher-link-icon img').forEach(image=>{
  const ready=()=>image.parentElement?.classList.add('has-logo');
  const failed=()=>image.remove();
  image.addEventListener('load',ready,{once:true});
  image.addEventListener('error',failed,{once:true});
  if(image.complete){if(image.naturalWidth>0)ready();else failed();}
 });
 try{const h=await api('/api/health');if(currentPage!=='home')return;const dot=$('#launcherDot');if(dot)dot.classList.toggle('good',h.fresh===true);$('#launcherStatus').textContent=h.fresh?'Aerodrome connected':h.ok?'Aerodrome history available':'Database unavailable';setStatus(h)}catch{if($('#launcherStatus'))$('#launcherStatus').textContent='Status unavailable'}
}
function queryArgs(groupOverride){return {period:state.period,metric:state.metric,bucket:groupOverride||state.bucket,
 category:state.category,type:state.type,airline:state.airline,icao:state.icao,
 amount:state.amount,unit:state.unit,start:state.start,end:state.end}}
function field(label,element){return `<label class="field"><span>${esc(label)}</span>${element}</label>`}
const groups=[['auto','Automatic'],['hour','Hourly'],['day','Daily'],['week','Weekly'],['month','Monthly'],['year','Yearly'],['weekday','Average weekday'],['hour_of_day','Average hour'],['month_of_year','Average month']];
const opts=(options,chosen)=>options.map(([val,text])=>`<option value="${esc(val)}" ${chosen===val?'selected':''}>${esc(text)}</option>`).join('');
function metrics(){return `<div class="segmented" role="group" aria-label="Measurement">${[['flights','Visits'],['aircraft','Aircraft'],['observations','Samples']].map(([k,v])=>`<button data-metric="${k}" class="${state.metric===k?'on':''}" type="button">${v}</button>`).join('')}</div>`}
function rangeMode(){return ['rolling','custom','all'].includes(state.period)?state.period:'rolling'}
function initialDates(){
 const now=new Date();const prev=new Date(now.getTime()-7*86400000);
 return [ukDatetime(prev.toISOString()),ukDatetime(now.toISOString())];
}
function controls(extra=false){
 const mode=rangeMode(),[fallbackStart,fallbackEnd]=initialDates();
 return `<div class="control-card compact-controls">
  <div class="range-layout">
   <div class="range-picker" role="group" aria-label="Time period">
    <button class="range-choice ${mode==='rolling'?'selected':''}" type="button" data-range-mode="rolling">Last</button>
    <button class="range-choice ${mode==='custom'?'selected':''}" type="button" data-range-mode="custom">Dates</button>
    <button class="range-choice ${mode==='all'?'selected':''}" type="button" data-range-mode="all">All time</button>
   </div>
   <input type="hidden" id="period" value="${esc(mode)}">
   <div class="range-inputs ${mode==='rolling'?'':'hidden'}" id="rollingBox">
    ${field('Duration',`<input type="number" inputmode="numeric" id="amount" min="1" max="100000" value="${esc(state.amount)}" aria-label="Number of units">`)}
    ${field('Unit',`<select id="unit">${opts([['minutes','Minutes'],['hours','Hours'],['days','Days'],['weeks','Weeks'],['months','Months'],['years','Years']],state.unit)}</select>`)}
   </div>
   <div class="range-inputs date-inputs ${mode==='custom'?'':'hidden'}" id="customBox">
    ${field('From · UK time',`<input type="datetime-local" id="customStart" value="${esc(state.start||fallbackStart)}">`)}
    ${field('To · UK time',`<input type="datetime-local" id="customEnd" value="${esc(state.end||fallbackEnd)}">`)}
   </div>
   <div class="range-group">${field('Group by',`<select id="bucket">${opts(groups,state.bucket)}</select>`)}</div>
   <button class="btn primary compact-apply" id="applyFilters" type="button">Show</button>
  </div>
  <details class="advanced-panel" id="advancedPanel" ${state.category!=='all'||state.type!=='all'||state.airline!=='all'||state.icao!=='all'?'open':''}><summary>${icon('layers',16)} Filters ${[state.category,state.type,state.airline,state.icao].filter(x=>x!=='all').length?'<span class="filter-dot">Active</span>':''}</summary><div class="advanced-grid">
   ${field('Aviation',`<select id="category">${opts([['all','All aviation'],['commercial','Commercial'],['general_aviation','General aviation'],['military','Military'],['helicopter','Helicopters'],['unknown','Unknown']],state.category)}</select>`)}
   ${field('Aircraft type',`<select id="aircraftType"><option value="all">All types</option></select>`)}
   ${field('Airline / operator',`<select id="airline"><option value="all">All operators</option></select>`)}
   ${field('ICAO address',`<input id="icao" placeholder="All aircraft" value="${esc(state.icao==='all'?'':state.icao)}" spellcheck="false" maxlength="12">`)}
   <button class="btn" id="resetFilters" type="button">Clear filters</button>
  </div></details>
  ${extra?'<div class="compact-save"><button class="btn small" id="saveView" type="button">'+icon('bookmark',15)+' Save view</button></div>':''}
 </div>`;
}
function collectControls(){
 state.period=$('#period')?.value||state.period;
 state.bucket=$('#bucket')?.value||state.bucket;
 state.category=$('#category')?.value||state.category;
 state.amount=Number($('#amount')?.value||state.amount);
 state.unit=$('#unit')?.value||state.unit;
 state.start=$('#customStart')?.value||state.start;
 state.end=$('#customEnd')?.value||state.end;
 state.type=$('#aircraftType')?.value||state.type;
 state.airline=$('#airline')?.value||state.airline;
 state.icao=($('#icao')?.value||'').trim().toLowerCase()||'all';
 persist();
}
function initControls(refresh,extra=false){
 $$('[data-metric]').forEach(b=>b.onclick=()=>{collectControls();state.metric=b.dataset.metric;persist();refresh()});
 $$('[data-range-mode]').forEach(b=>b.onclick=()=>{
   collectControls();state.period=b.dataset.rangeMode;
   const [start,end]=initialDates();
   if(state.period==='custom'){state.start=state.start||start;state.end=state.end||end;}
   persist();refresh();
 });
 $('#bucket').onchange=()=>{collectControls();refresh()};
 $('#amount').onchange=()=>{collectControls();refresh()};
 $('#unit').onchange=()=>{collectControls();refresh()};
 $$('#customStart,#customEnd').forEach(x=>x.onchange=()=>{collectControls();if(state.start&&state.end)refresh()});
 $('#applyFilters').onclick=()=>{collectControls();refresh()};
 $('#resetFilters').onclick=()=>{
   const metric=state.metric,period=state.period,amount=state.amount,unit=state.unit,start=state.start,end=state.end,bucket=state.bucket;
   Object.assign(state,{...defaults,metric,period,amount,unit,start,end,bucket});zoomHistory.length=0;persist();refresh()
 };
 if(extra&&$('#saveView'))$('#saveView').onclick=()=>{
  collectControls();const name=prompt('Name this view:');if(!name)return;
  let views=[];try{views=JSON.parse(localStorage.getItem(savedViewsKey))||[]}catch{}
  views=[...views.filter(v=>v.name!==name),{name:name.slice(0,50),query:queryArgs(),saved:Date.now()}].slice(-20);
  localStorage.setItem(savedViewsKey,JSON.stringify(views));toast('View saved');renderSavedViews();
 };
}
let cachedGlobalFilters=null;
async function populateFilters(){
 try{
  if(!cachedGlobalFilters)cachedGlobalFilters=await api('/api/filters');
  fillFilterOptions(null);
 }catch(e){console.warn('Optional filter choices unavailable:',e.message)}
}
function fillFilterOptions(result){
 const type=$('#aircraftType'),air=$('#airline');if(!type||!air)return;
 const types=[['all','All aircraft types'],...((cachedGlobalFilters?.types||result?.breakdowns?.type?.map(x=>x.name)||[])).map(x=>[x,x])];
 const airlines=[['all','All airlines'],...((cachedGlobalFilters?.airlines||result?.breakdowns?.airline?.map(x=>x.name)||[])).map(x=>[x,x])];
 if(state.type!=='all'&&!types.some(x=>x[0]===state.type))types.push([state.type,state.type]);
 if(state.airline!=='all'&&!airlines.some(x=>x[0]===state.airline))airlines.push([state.airline,state.airline]);
 type.innerHTML=opts(types,state.type);air.innerHTML=opts(airlines,state.airline);
}
function renderSavedViews(){const place=$('#savedViews');if(!place)return;let views=[];try{views=JSON.parse(localStorage.getItem(savedViewsKey))||[]}catch{}
 place.innerHTML=views.length?views.map((v,i)=>`<button class="chip aqua" data-view="${i}">${icon('bookmark',12)} ${esc(v.name)}</button>`).join(' '):'<span class="muted tiny">No saved views yet. Save your favourite filters and time groupings.</span>';
 $$('[data-view]',place).forEach(b=>b.onclick=()=>{Object.assign(state,views[+b.dataset.view].query);persist();renderExplore()});
}
function renderChart(series,kind='line',{height=305,mini=false,color='aqua',everyHour=false,axisGroup=''}={}){
 if(!series?.length||series.every(s=>s.value===null||s.value===undefined))return `<div class="chart-empty">No observations in this period.</div>`;
 const desktopMain=window.innerWidth>=1050 && height===305 && axisGroup!=='hour_of_day';
 const n=series.length,W=desktopMain?1120:720,H=desktopMain?248:height,L=55,R=14,T=19,B=49;
 const plotW=W-L-R,plotH=H-T-B;
 const max=Math.max(1,...series.map(s=>Number(s.value)||0));
 // Keep sparse series anchored at the LEFT of the timeline rather than
 // centring a lone year/month as if it filled the whole calendar.
 const guideSlots={year:8,month:12,week:6,day:7,hour:24,hour_of_day:24};
 const slot=plotW/Math.max(n,guideSlots[axisGroup]||n);
 const x=i=>L+slot*(i+.5);
 const y=value=>T+plotH-(Math.max(0,Number(value)||0)/max)*(plotH-9);
 const stroke=({aqua:'var(--aqua)',blue:'var(--blue)',pink:'var(--pink)'})[color]||'var(--aqua)';
 const ticks=Array.from({length:5},(_,i)=>max*i/4);
 let shape='';
 if(kind==='bar'){
   const bw=Math.max(1.2,Math.min(31,slot*.72));
   shape=series.map((s,i)=>s.value==null?'':`<rect class="chart-bar" data-index="${i}" x="${x(i)-bw/2}" y="${y(s.value)}" width="${bw}" height="${Math.max(0,T+plotH-y(s.value))}" rx="${Math.min(2.8,bw/4)}" style="fill:${stroke}"/>`).join('');
 }else{
   const coords=series.map((s,i)=>s.value==null?null:[x(i),y(s.value)]);
   // Gentle, monotone-in-x cubic joins keep peaks truthful without jagged corners.
   let previous=null;
   const path=coords.map(pt=>{if(!pt){previous=null;return ''}if(!previous){previous=pt;return `M${pt[0].toFixed(1)} ${pt[1].toFixed(1)}`;}
    const m=(previous[0]+pt[0])/2;
    const segment=`C${m.toFixed(1)} ${previous[1].toFixed(1)} ${m.toFixed(1)} ${pt[1].toFixed(1)} ${pt[0].toFixed(1)} ${pt[1].toFixed(1)}`;
    previous=pt;return segment;
   }).join(' ');
   shape=`<path class="chart-line" d="${path}" style="stroke:${stroke}"/>`;
   if(n<=80)shape+=coords.map((pt,i)=>pt?`<circle class="chart-point" data-index="${i}" cx="${pt[0]}" cy="${pt[1]}" r="3.3" style="fill:${stroke}"/>`:'').join('');
 }
 const hourTick=s=>{const m=String(s.label).match(/(\d{1,2}):(\d{2})/);return m?m[1].padStart(2,'0'):String(s.label).slice(0,2)};
 const everyTick=everyHour&&n<=25;
 const labels=Math.min(n,mini?10:14),skip=everyTick?1:Math.max(1,Math.ceil(n/labels));
 const axis=series.map((s,i)=>{
   if(i%skip!==0&&i!==n-1)return '';
   const text=everyHour?hourTick(s):axisGroup==='month'?new Date(s.key+'-01T12:00:00Z').toLocaleDateString('en-GB',{month:'short'}):axisGroup==='week'?new Date(s.key+'T12:00:00Z').toLocaleDateString('en-GB',{day:'numeric',month:'short'}):axisGroup==='day'?new Date(s.key+'T12:00:00Z').toLocaleDateString('en-GB',{weekday:'short',day:'numeric'}):short(s.label,11);
   return `<text class="chart-axis ${everyHour?'hour-axis':''}" text-anchor="middle" x="${x(i)}" y="${H-15}">${esc(text)}</text>`;
 }).join('');
 return `<div class="chart-shell"><div class="chart-scroll"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Interactive traffic chart with ${n} intervals, scaled to screen width" preserveAspectRatio="xMidYMid meet">
 ${ticks.map(t=>`<line class="chart-gridline" x1="${L}" x2="${W-R}" y1="${y(t)}" y2="${y(t)}"/><text class="chart-axis" x="${L-9}" y="${y(t)+4}" text-anchor="end">${fmt(t,0)}</text>`).join('')}
 ${axis}${shape}
 ${series.map((s,i)=>`<rect class="chart-hit" data-index="${i}" x="${L+slot*i}" y="${T}" width="${slot}" height="${plotH}"/>`).join('')}
 </svg></div><div class="chart-tooltip hidden" role="status"></div></div>`;
}
function hookChart(container,series,group,drill=true){if(!container||!series)return;const tip=$('.chart-tooltip',container);const wrap=$('.chart-shell',container);if(!tip||!wrap)return;
 $$('.chart-hit',container).forEach(hit=>{
  const index=+hit.dataset.index;
  hit.addEventListener('pointermove',ev=>{
    if(ev.pointerType==='touch')return;
    const s=series[index];tip.innerHTML=`${esc(s.label)}<strong>${s.value===null||s.value===undefined?'—':fmt(s.value,2)}</strong>${s.samples?`<span class="muted">${s.samples} occurrences</span>`:''}`;
    tip.classList.remove('hidden');const box=wrap.getBoundingClientRect();tip.style.left=Math.min(box.width-155,Math.max(0,ev.clientX-box.left+8))+'px';tip.style.top=Math.max(45,ev.clientY-box.top)+'px';
  });
  hit.addEventListener('pointerleave',()=>tip.classList.add('hidden'));
  if(!drill)hit.addEventListener('click',()=>{
    const s=series[index];
    tip.innerHTML=`${esc(s.label)}<strong>${s.value==null?'—':fmt(s.value,2)}</strong>`;
    tip.classList.remove('hidden');
    const area=wrap.getBoundingClientRect(),point=hit.getBoundingClientRect();
    tip.style.left=Math.max(0,Math.min(area.width-142,point.left-area.left))+'px';
    tip.style.top=Math.max(42,point.top-area.top+25)+'px';
  });
  if(drill&&['year','month','week','day','hour'].includes(group))hit.addEventListener('click',()=>drillInto(series[index],group));
 });
}
function ukDatetime(iso){const d=new Date(iso);return d.toLocaleString('sv-SE',{timeZone:'Europe/London'}).replace(' ','T').slice(0,16)}
function drillInto(point,group){
 followingToday=false;
 const key=point.key;let from,to,next;
 if(group==='year'){from=`${key}-01-01T00:00`;to=`${(+key+1)}-01-01T00:00`;next='month'}
 else if(group==='month'){const [y,m]=key.split('-').map(Number);from=`${key}-01T00:00`;to=m===12?`${y+1}-01-01T00:00`:`${y}-${String(m+1).padStart(2,'0')}-01T00:00`;next='week'}
 else if(group==='week'){from=key+'T00:00';const x=new Date(key+'T12:00:00Z');x.setUTCDate(x.getUTCDate()+7);to=x.toISOString().slice(0,10)+'T00:00';if(state.period==='custom'){if(from<state.start)from=state.start;if(to>state.end)to=state.end;}next='day'}
 else if(group==='day'){from=key+'T00:00';const x=new Date(key+'T12:00:00Z');x.setUTCDate(x.getUTCDate()+1);to=x.toISOString().slice(0,10)+'T00:00';next='hour'}
 else if(group==='hour'){from=ukDatetime(key);const x=new Date(Date.parse(key)+3600*1000);to=ukDatetime(x.toISOString());next='hour'}
 if(from&&to){delete state.heatYear;delete state.heatMonth;zoomHistory.push({period:state.period,start:state.start,end:state.end,bucket:state.bucket,amount:state.amount,unit:state.unit});state.period='custom';state.start=from;state.end=to;state.bucket=next;persist();location.hash='#explore';if(currentPage==='explore')renderExplore();}
}
function donut(items){if(!items?.length)return `<div class="empty">No breakdown available.</div>`;
 const top=items.slice(0,5),total=items.reduce((a,x)=>a+Number(x.value),0);
 if(total<=0)return '<div class="empty">No classifications available for this selection.</div>';
 const colors=['#31dfc1','#6795ff','#cb8efa','#f1b970','#e37d92','#52647d'];let at=0;
 const portions=top.map((s,i)=>{const p=s.value/total*100;const segment=`${colors[i]} ${at.toFixed(2)}% ${(at+p).toFixed(2)}%`;at+=p;return segment});
 if(at<100)portions.push(`${colors[5]} ${at.toFixed(2)}% 100%`);
 return `<div class="donut-layout"><div class="donut" style="background:conic-gradient(${portions.join(',')})"><div class="donut-center"><strong>${fmt(total)}</strong><span>${esc(state.metric)}</span></div></div>
 <div class="legend">${top.map((x,i)=>`<div class="legend-row"><span title="${esc(x.name)}"><i class="legend-swatch" style="background:${colors[i]}"></i>${esc(short(x.name,21))}</span><strong>${pct(x.value,total)}</strong></div>`).join('')}${top.length<items.length?`<div class="legend-row"><span><i class="legend-swatch" style="background:${colors[5]}"></i>Other</span><strong>${pct(total-top.reduce((a,x)=>a+x.value,0),total)}</strong></div>`:''}</div></div>`;
}
function breakdownList(items,field,color='aqua'){
 if(!items?.length)return '<div class="empty">No information available for this period.</div>';
 const top=items.slice(0,10),max=top[0].value||1;
 return `<div class="breakdown-list">${top.map(s=>`<div class="breakdown-row" title="Filter by ${esc(s.name)}" data-filter="${esc(field)}" data-value="${esc(s.name)}"><div><div class="breakdown-name">${esc(s.name)}</div><div class="bar-track"><div class="bar-fill ${color==='aqua'?'':color}" style="width:${Math.max(0,s.value/max*100)}%"></div></div></div><strong class="breakdown-value">${fmt(s.value)}</strong></div>`).join('')}</div>`;
}
function bindBreakdowns(){ $$('[data-filter]').forEach(el=>el.onclick=()=>{const f=el.dataset.filter,value=el.dataset.value;if(!['type','airline','category'].includes(f))return;if(f==='airline'&&value.toLowerCase().startsWith('unknown'))return;state.filtersEnabled=true;state[f]=value;persist();renderExplore();toast('Filter applied',`${value} — click Reset to clear.`)}) }
function summaryFor(a){const unit={flights:'estimated visits',aircraft:'unique aircraft',observations:'observation records'}[a.metric];
 return `<div class="summary-row"><div class="summary-item"><span>Period total</span><strong>${fmt(a.total)}</strong></div><div class="summary-item"><span>${a.aggregation_label}</span><strong>${fmt(a.average,2)}</strong></div><div class="summary-item"><span>Highest bucket</span><strong>${fmt(a.peak,2)}</strong></div><div class="summary-item"><span>Distinct aircraft</span><strong>${fmt(a.unique_aircraft)}</strong></div></div>`;
}
// Simple progressive timeline: all years → months → weeks → days → hours.
function resetTimeline(){followingToday=false;delete state.heatYear;delete state.heatMonth;zoomHistory.length=0;Object.assign(state,{period:'all',bucket:'year',start:'',end:'',amount:7,unit:'days',category:'all',type:'all',airline:'all',icao:'all'});persist();}
function periodHeading(data){
 const localDate=d=>new Date(String(d).slice(0,10)+'T12:00:00Z');
 const locale=(d,o)=>localDate(d).toLocaleDateString('en-GB',o);
 const sd=state.start||new Date(data.start*1000).toISOString().slice(0,10);
 if(!state.filtersEnabled&&state.period==='all')return 'All recorded years';
 if(state.bucket==='month')return locale(sd,{year:'numeric'});
 if(state.bucket==='week')return locale(sd,{month:'long',year:'numeric'});
 if(state.bucket==='day')return `Week of ${locale(sd,{day:'numeric',month:'long',year:'numeric'})}`;
 if(state.bucket==='hour')return locale(sd,{weekday:'long',day:'numeric',month:'long',year:'numeric'});
 if(state.period==='all')return 'All recorded years';
 const end=new Date((data.end-1)*1000).toLocaleDateString('en-GB',{timeZone:'Europe/London',day:'numeric',month:'short',year:'numeric'});
 const from=new Date(data.start*1000).toLocaleDateString('en-GB',{timeZone:'Europe/London',day:'numeric',month:'short',year:'numeric'});
 return from===end?from:`${from} – ${end}`;
}
function applyFilterState(){
 if(!state.filtersEnabled)Object.assign(state,{category:'all',type:'all',airline:'all',icao:'all'});
}
// Show the extra ranking only while the Traffic timeline is on one full month.
function isFullMonthChart(){
 if(state.period!=='custom'||state.bucket!=='week')return false;
 const match=/^(\d{4})-(\d{2})-01T00:00$/.exec(String(state.start||''));
 if(!match)return false;
 const year=Number(match[1]),month=Number(match[2]);
 if(month<1||month>12)return false;
 const next=new Date(Date.UTC(year,month,1)).toISOString().slice(0,7)+'-01T00:00';
 return state.end===next;
}
// Rank only the displayed month's recorded dates, retaining absent days last.
function rankMonthDays(series){
 return (Array.isArray(series)?series:[])
  .filter(d=>/^\d{4}-\d{2}-\d{2}$/.test(String(d.key)))
  .sort((a,b)=>{
   const recordedA=a.has_data!==false,recordedB=b.has_data!==false;
   if(recordedA!==recordedB)return recordedB?1:-1;
   return (Number(b.value)||0)-(Number(a.value)||0)||String(a.key).localeCompare(String(b.key));
  });
}
function renderMonthRanking(series,metric){
 const days=rankMonthDays(series);
 if(!days.length)return '<div class="empty">No daily data for this month.</div>';
 const unit={flights:'visits',aircraft:'aircraft',observations:'observations'}[metric]||'visits';
 const max=Math.max(1,...days.filter(d=>d.has_data!==false).map(d=>Number(d.value)||0));
 return '<div class="month-rank-title">Busiest days <small>Most to least · '+esc(unit)+'</small></div>'+
  '<ol class="month-rank-list">'+days.map((d,i)=>{
   const recorded=d.has_data!==false,value=Number(d.value)||0;
   const date=new Date(String(d.key)+'T12:00:00Z').toLocaleDateString('en-GB',
     {weekday:'short',day:'numeric',month:'short'});
   return '<li class="month-rank-row'+(recorded?'':' month-rank-missing')+'">'+
    '<span class="month-rank-place">'+(i+1)+'.</span>'+
    '<time datetime="'+esc(d.key)+'">'+esc(date)+'</time>'+
    '<span class="month-rank-bar"><i style="width:'+
    (recorded?Math.max(0,Math.min(100,value/max*100)):0)+'%"></i></span>'+
    '<strong>'+(recorded?fmt(value):'—')+'</strong></li>';
  }).join('')+'</ol>'+
  '<div class="muted tiny">— means no recorded observations; the receiver may have been offline.</div>';
}

function calendarSelection(){
 const tail=ukToday().slice(0,7);
 const selected=state.heatScope?(state.period==='custom'&&state.start?state.start.slice(0,7):tail):tail;
 const year=Number(state.heatYear||selected.slice(0,4));
 const month=Number(state.heatMonth||selected.slice(5,7));
 const mode=state.heatScope==='year'?'year':'month';
 const pad=n=>String(n).padStart(2,'0');
 const from=mode==='year'?`${year}-01-01T00:00`:`${year}-${pad(month)}-01T00:00`;
 const to=mode==='year'?`${year+1}-01-01T00:00`:(month===12?`${year+1}-01-01T00:00`:`${year}-${pad(month+1)}-01T00:00`);
 return {mode,year,month,from,to};
}
function scheduleActivityCalendarRefresh(rid,filters,delay=calendarRefreshInterval){
 if(activityCalendarRefreshTimer)clearTimeout(activityCalendarRefreshTimer);
 activityCalendarRefreshTimer=setTimeout(()=>{
  activityCalendarRefreshTimer=0;
  if(rid!==renderId||currentPage!=='explore')return;
  loadActivityCalendar(rid,filters).catch(()=>{});
 },delay);
}
function renderActivityCalendar(series,selection,filters,freshness){
 const target=$('#heatmap');if(!target)return;
 target.innerHTML=window.AirspaceCalendar.render(series,{level:selection.mode,year:selection.year,month:selection.month,metric:filters.metric});
 const range=$('#heatmapRange');if(range)range.textContent=freshness||'';
 $$('[data-heat-month]',$('#heatmap')).forEach(button=>button.onclick=()=>{
  const [year,month]=button.dataset.heatMonth.split('-').map(Number);
  state.heatYear=year;state.heatMonth=month;state.heatScope='month';persist();activityCalendarMode='calendar';
  $('#heatmap').innerHTML=loading('Loading this month…');
  loadActivityCalendar(renderId,filters).catch(()=>{});
 });
 const back=$('[data-heat-back]',$('#heatmap'));
 if(back)back.onclick=()=>{
  delete state.heatMonth;state.heatScope='year';persist();activityCalendarMode='calendar';
  $('#heatmap').innerHTML=loading('Loading this year…');
  loadActivityCalendar(renderId,filters).catch(()=>{});
 };
 const toggle=$('[data-heat-graph]',$('#heatmap'));
 if(toggle){
  const calendar=$('[data-calendar-view]',$('#heatmap'));
  const table=$('[data-calendar-rank-view]',$('#heatmap'));
  const showTable=()=>{
   if(!calendar||!table)return;
   table.innerHTML=renderMonthRanking(series,filters.metric);calendar.hidden=true;table.hidden=false;
   activityCalendarMode='table';toggle.textContent='Calendar';toggle.setAttribute('aria-expanded','true');
  };
  const showCalendar=()=>{
   if(!calendar||!table)return;
   calendar.hidden=false;table.hidden=true;activityCalendarMode='calendar';
   toggle.textContent='Table';toggle.setAttribute('aria-expanded','false');
  };
  toggle.onclick=()=>activityCalendarMode==='table'?showCalendar():showTable();
  activityCalendarMode==='table'?showTable():showCalendar();
 }
}
async function loadActivityCalendar(rid,filters){
 if(activityCalendarRefreshTimer){clearTimeout(activityCalendarRefreshTimer);activityCalendarRefreshTimer=0}
 const request=++activityCalendarRequestId,selection=calendarSelection(),cacheKey=calendarSnapshotKey(selection,filters);
 const saved=readCalendarSnapshot(cacheKey);
 if(saved)renderActivityCalendar(saved.series,selection,filters,'· cached · updating');
 else{const range=$('#heatmapRange');if(range)range.textContent='Loading activity calendar…';}
 const nowUK=new Date().toLocaleString('sv-SE',{timeZone:'Europe/London'}).replace(' ','T');
 let response={series:[]};
 try{
  if(selection.from<nowUK){
   let attempt=0;
   while(true){
    try{response=await api('/api/analytics',{...filters,period:'custom',start:selection.from,end:selection.to,bucket:'day'});break;}
    catch(e){
     const message=String(e.message||e);
     if(message.includes('Start must be before end'))break;
     if(!/database is busy|analysis is already running/i.test(message)||attempt>=3)throw e;
     await new Promise(resolve=>setTimeout(resolve,1000*(2**attempt++)));
     if(rid!==renderId||request!==activityCalendarRequestId)return;
    }
   }
  }
  if(rid!==renderId||request!==activityCalendarRequestId)return;
  const stale=response._cache_stale===true;
  const fresh={series:Array.isArray(response.series)?response.series:[]};
  if(!stale)try{localStorage.setItem(cacheKey,JSON.stringify({...fresh,savedAt:Date.now()}))}catch{}
  if(stale&&saved)renderActivityCalendar(saved.series,selection,filters,'· cached · updating');
  else renderActivityCalendar(fresh.series,selection,filters,stale?'· cached · updating':'· live');
  scheduleActivityCalendarRefresh(rid,filters,stale?30000:calendarRefreshInterval);
  return response;
 }catch(error){
  if(rid===renderId&&request===activityCalendarRequestId&&currentPage==='explore'){
   if(saved){const range=$('#heatmapRange');if(range)range.textContent='· cached · retrying';}
   else{$('#heatmap').innerHTML=safeError(error);const range=$('#heatmapRange');if(range)range.textContent='';}
   scheduleActivityCalendarRefresh(rid,filters,30000);
  }
  throw error;
 }
}
function drawCurrentChart(){
 if(!currentAnalytics)return;
 const visibleSeries=todayChartSeries(currentAnalytics);
 $('#exploreChart').innerHTML=renderChart(visibleSeries,state.chart||'bar',{everyHour:currentAnalytics.bucket==='hour',axisGroup:currentAnalytics.bucket});
 hookChart($('#exploreChart'),visibleSeries,currentAnalytics.bucket);
 $$('#lineSwitch,#barSwitch').forEach(b=>b.classList.toggle('selected',b.id===(state.chart==='line'?'lineSwitch':'barSwitch')));
}
function latestSelection(a,scope){
 // Construct UK calendar windows; local time strings are interpreted by the backend.
 const dt=new Date((a.end-1)*1000).toLocaleString('sv-SE',{timeZone:'Europe/London'}).slice(0,10);
 const [yr,mo,day]=dt.split('-').map(Number);
 const pad=n=>String(n).padStart(2,'0');
 const date=(y,m,d)=>`${y}-${pad(m)}-${pad(d)}`;
 let start,end;
 if(scope==='year'){start=`${yr}-01-01`;end=`${yr+1}-01-01`;}
 else if(scope==='month'){start=date(yr,mo,1);end=mo===12?date(yr+1,1,1):date(yr,mo+1,1);}
 else if(scope==='week'){
  const noon=new Date(dt+'T12:00:00Z');const dow=(noon.getUTCDay()+6)%7;
  noon.setUTCDate(noon.getUTCDate()-dow);start=noon.toISOString().slice(0,10);
  noon.setUTCDate(noon.getUTCDate()+7);end=noon.toISOString().slice(0,10);
 }else{
  start=dt;const noon=new Date(dt+'T12:00:00Z');noon.setUTCDate(noon.getUTCDate()+1);end=noon.toISOString().slice(0,10);
 }
 return {period:'custom',start:start+'T00:00',end:end+'T00:00'};
}
const patternSnapshotPrefix='airspace-analytics-patterns-cache-v1:';
const patternRefreshInterval=300000;
let patternsRequestId=0,patternRefreshTimer=0;
const trafficSnapshotPrefix='airspace-analytics-traffic-cache-v1:';
const analyticsRefreshInterval=300000;
let analyticsRefreshTimer=0,analyticsRequestId=0;
function trafficSnapshotKey(args){
 const key={period:args.period,metric:args.metric,bucket:args.bucket,amount:args.amount,unit:args.unit,start:args.start,end:args.end};
 return trafficSnapshotPrefix+encodeURIComponent(JSON.stringify(key));
}
function readTrafficSnapshot(key){
 try{const value=JSON.parse(localStorage.getItem(key));return value&&value.data&&Array.isArray(value.data.series)?value:null}catch{return null}
}
function saveTrafficSnapshot(key,data,savedAt=Date.now()){
 try{localStorage.setItem(key,JSON.stringify({savedAt,data}))}catch{}
}
function patternFilters(){return {metric:state.metric,category:state.filtersEnabled?state.category:'all',type:state.filtersEnabled?state.type:'all',airline:state.filtersEnabled?state.airline:'all',icao:state.filtersEnabled?state.icao:'all'}}
function patternSnapshotKey(filters,excluded){return patternSnapshotPrefix+encodeURIComponent(JSON.stringify({filters,excluded}))}
function readPatternSnapshot(key){try{const value=JSON.parse(localStorage.getItem(key));return value&&Array.isArray(value.weekday)&&Array.isArray(value.hourly)?value:null}catch{return null}}

const calendarSnapshotPrefix='airspace-analytics-calendar-cache-v1:';
const calendarRefreshInterval=300000;
let activityCalendarRequestId=0,activityCalendarRefreshTimer=0,activityCalendarMode='calendar';
function calendarSnapshotKey(selection,filters){return calendarSnapshotPrefix+encodeURIComponent(JSON.stringify({from:selection.from,to:selection.to,mode:selection.mode,filters}))}
function readCalendarSnapshot(key){try{const value=JSON.parse(localStorage.getItem(key));return value&&Array.isArray(value.series)?value:null}catch{return null}}
function renderPatternStats(all){
 $('#weekdayPattern').innerHTML=renderWeekBars(all.weekday,true);
 $('#hourPattern').innerHTML=renderChart(all.hourly,'bar',{height:230,everyHour:true,axisGroup:'hour_of_day'});
 hookChart($('#hourPattern'),all.hourly,'hour_of_day',false);
}
function restorePatternSnapshot(filters){
 const key=patternSnapshotKey(filters,excludedAverageDays()),saved=readPatternSnapshot(key);
 if(saved){renderPatternStats(saved);const status=$('#patternFreshness');if(status)status.textContent='· cached · updating'}
 return saved;
}

async function fillPatterns(rid,a,calendarPromise){
 const run=++patternsRequestId;
 const filters=patternFilters(),excluded=excludedAverageDays(),cacheKey=patternSnapshotKey(filters,excluded);
 const renderStats=async()=>{
   let hasData=!!readPatternSnapshot(cacheKey);
   const schedule=delay=>{if(patternRefreshTimer)clearTimeout(patternRefreshTimer);patternRefreshTimer=setTimeout(()=>{patternRefreshTimer=0;renderStats().catch(()=>{})},delay)};
   if(rid!==renderId||run!==patternsRequestId||currentPage!=='explore')return;
   try{
    const all=await api('/api/patterns',{...filters,period:'all',exclude_days:excluded.join(',')});
    if(rid!==renderId||run!==patternsRequestId)return;
    if(all._cache_stale===true){
     if(!hasData){renderPatternStats(all);hasData=true}
     const status=$('#patternFreshness');if(status)status.textContent='· cached · updating';
     schedule(30000);return;
    }
    renderPatternStats(all);hasData=true;
    try{localStorage.setItem(cacheKey,JSON.stringify({savedAt:Date.now(),weekday:all.weekday,hourly:all.hourly}))}catch{}
    const status=$('#patternFreshness');if(status)status.textContent='· all time';
    schedule(patternRefreshInterval);
   }catch(error){
    if(rid!==renderId||run!==patternsRequestId)return;
    if(hasData){const status=$('#patternFreshness');if(status)status.textContent='· cached · retrying'}
    schedule(30000);
    if(!hasData)throw error;
   }
 };
 const renderCalendar=()=>calendarPromise;
 if(patternRefreshTimer){clearTimeout(patternRefreshTimer);patternRefreshTimer=0}
 // Keep the first uncached load serial against SQLite; a failed calendar
 // request must not prevent the weekday/hour request from being attempted.
 const calendarResult=await Promise.allSettled([renderCalendar()]);
 const statsResult=await Promise.allSettled([renderStats()]);
 if(rid!==renderId||run!==patternsRequestId)return;
 if(statsResult[0].status==='rejected'){
  for(const id of ['weekdayPattern','hourPattern']){const el=$('#'+id);if(el)el.innerHTML=safeError(statsResult[0].reason);}
 }
 if(calendarResult[0].status==='rejected'){
  const el=$('#heatmap');if(el)el.innerHTML=safeError(calendarResult[0].reason);
 }
}
function renderTrafficAnalytics(a){
 currentAnalytics=a;fillFilterOptions(a);
 $('#exploreStats').innerHTML='<div class="mini-stat"><span>Period total</span><strong>'+fmt(a.total)+'</strong></div><div class="mini-stat"><span>'+esc(a.aggregation_label)+'</span><strong>'+fmt(a.average,2)+'</strong></div><div class="mini-stat"><span>Peak interval</span><strong>'+fmt(a.peak,2)+'</strong></div><div class="mini-stat"><span>Unique aircraft</span><strong>'+fmt(a.unique_aircraft)+'</strong></div>';
 $('#chartLabel').textContent={flights:'Estimated flight visits',aircraft:'Unique aircraft',observations:'Recorded observations'}[a.metric];
 $('#chartPeriod').textContent=periodHeading(a);
 $('#chartMeta').textContent='Grouped by '+(a.bucket==='hour'?'hour':a.bucket==='day'?'day':a.bucket==='week'?'week':a.bucket==='month'?'month':'year')+(a._cache_stale===true?' · cached · updating':'');
 $('#pointCount').textContent=todayChartSeries(a).length+' intervals';
 $('#monthRankToggle').classList.toggle('hidden',!(a.bucket==='week'&&isFullMonthChart()));
 drawCurrentChart();
 function showBreakdowns(){
  const pie=state.typeViz==='pie';
  $('#categoryDonut').innerHTML=pie?donut(a.breakdowns.category):breakdownList(a.breakdowns.category,'category','aqua');
  $('#typeBars').innerHTML=pie?donut(a.breakdowns.type):breakdownList(a.breakdowns.type,'type','blue');
  const op=a.breakdowns[state.operatorScope||'airline']||a.breakdowns.airline;
  $('#airlineBars').innerHTML=pie?donut(op):breakdownList(op,'airline','pink');
  $('#breakdownVizSwitch').textContent=pie?'Show bars':'Show pies';bindBreakdowns();
 }
 $('#breakdownVizSwitch').onclick=()=>{state.typeViz=state.typeViz==='pie'?'bars':'pie';persist();showBreakdowns()};
 $('#operatorScope').onchange=()=>{state.operatorScope=$('#operatorScope').value;persist();showBreakdowns()};
 showBreakdowns();
}
function scheduleAnalyticsRefresh(rid,delay){
 if(analyticsRefreshTimer)clearTimeout(analyticsRefreshTimer);
 analyticsRefreshTimer=setTimeout(()=>{
  analyticsRefreshTimer=0;
  if(rid===renderId&&currentPage==='explore')loadTrafficAnalytics(rid).catch(()=>{});
 },delay);
}
function restoreTrafficAnalyticsSnapshot(args){
 if(state.filtersEnabled)return null;
 const saved=readTrafficSnapshot(trafficSnapshotKey(args));
 if(saved)renderTrafficAnalytics({...saved.data,_cache_stale:true});
 return saved;
}
async function loadTrafficAnalytics(rid,saved){
 const run=++analyticsRequestId;
 if(analyticsRefreshTimer){clearTimeout(analyticsRefreshTimer);analyticsRefreshTimer=0}
 try{
  const a=await api('/api/analytics',queryArgs());
  if(rid!==renderId||run!==analyticsRequestId)return;
  const serverSavedAt=Number(a._cache_saved_at||0)*1000;
  if(a._cache_stale===true&&saved&&saved.savedAt>serverSavedAt){
   scheduleAnalyticsRefresh(rid,30000);
   return;
  }
  renderTrafficAnalytics(a);
  if(!state.filtersEnabled){
   const key=trafficSnapshotKey(queryArgs());
   if(a._cache_stale!==true)saveTrafficSnapshot(key,a);
   else if(!saved)saveTrafficSnapshot(key,a,serverSavedAt||Date.now());
  }
  scheduleAnalyticsRefresh(rid,a._cache_stale===true?30000:analyticsRefreshInterval);
 }catch(error){
  if(rid!==renderId||run!==analyticsRequestId)return;
  if(!currentAnalytics){
   $('#exploreStats').innerHTML='';
   $('#exploreChart').innerHTML=safeError(error);
  }else{
   const meta=$('#chartMeta');
   if(meta&&!meta.textContent.includes('cached'))meta.textContent+=' · cached · retrying';
  }
  scheduleAnalyticsRefresh(rid,30000);
 }
}
async function renderExplore(){const rid=++renderId;currentAnalytics=null;applyFilterState();activityCalendarMode='calendar';if(analyticsRefreshTimer){clearTimeout(analyticsRefreshTimer);analyticsRefreshTimer=0}if(activityCalendarRefreshTimer){clearTimeout(activityCalendarRefreshTimer);activityCalendarRefreshTimer=0}
 $('#page').innerHTML=`<div class="traffic-page-title">${title('','Traffic')}${metrics()}</div>`+`
 <details class="foldout traffic-filter-panel" id="trafficFilterPanel"><summary><span>${icon('layers',17)} Traffic filters <small id="filterModeLabel">${state.filtersEnabled?'On':'Off'}</small></span>${icon('chevron',17)}</summary>
  <div class="traffic-filter-actions"><button class="btn small ${state.filtersEnabled?'primary':''}" id="filtersToggle" type="button">Filters ${state.filtersEnabled?'on':'off'}</button><button class="btn small" id="filtersReset" type="button">Reset</button></div>
  <div class="${state.filtersEnabled?'':'filters-disabled'}" id="filtersBody">${controls(false)}</div>
 </details>
 <section class="main-chart-panel"><div class="main-chart-head"><div><div id="chartPeriod" class="chart-period">Loading period…</div><h2 id="chartLabel">Estimated flight visits</h2><div id="chartMeta" class="muted tiny">Loading…</div></div>
 <div class="chart-tools"><button class="btn small ${zoomHistory.length?'':'hidden'}" id="zoomBack" type="button">${icon('chevron',13)} Zoom out</button><button class="btn small" id="zoomReset" type="button">All years</button><button class="btn small hidden" id="monthRankToggle" type="button" aria-controls="monthRankPanel" aria-expanded="false">Graph</button><span class="chart-toggle"><button class="btn small" id="barSwitch" type="button">Bars</button><button class="btn small" id="lineSwitch" type="button">Line</button></span></div></div>
 <div id="exploreStats" class="compact-stats">${loading()}</div>
 <div id="exploreChart" class="chart-frame">${loading()}</div>
 <div id="monthRankPanel" class="month-rank-panel" hidden></div>
 <div class="chart-foot"><span id="pointCount">—</span><span>Tap a bar or point to see the next level</span></div></section>
 <details class="foldout" id="breakdownDetails" open><summary><span>${icon('layers',18)} Breakdowns <small>Category · aircraft type · operator</small></span>${icon('chevron',17)}</summary><div class="breakdown-head"><button class="btn small" id="breakdownVizSwitch" type="button">${state.typeViz==='pie'?'Show bars':'Show pies'}</button></div>
 <div class="grid-three breakdown-grid"><div class="panel"><h3 class="panel-title">Aviation category</h3><div id="categoryDonut">${loading()}</div></div><div class="panel"><h3 class="panel-title">Aircraft types</h3><div id="typeBars">${loading()}</div></div><div class="panel"><select id="operatorScope" class="breakdown-scope" aria-label="Operator breakdown">${opts([['airline','Airlines · commercial'],['operator','Operators · all']],state.operatorScope||'airline')}</select><div id="airlineBars">${loading()}</div></div></div></details>
 <div class="panel pattern-section"><div class="panel-top"><h3 class="panel-title">Activity calendar</h3></div><div id="heatmapRange" class="muted tiny"></div><div id="heatmap">${loading()}</div></div>
 <div class="pattern-subgrid"><div class="panel"><h3 class="panel-title">Average by weekday <small class="muted" id="patternFreshness" aria-live="polite">· all time</small></h3><div id="weekdayPattern">${loading()}</div></div><div class="panel"><h3 class="panel-title">Average by hour <small class="muted">· all time</small></h3><div id="hourPattern">${loading()}</div></div></div>`;
 if(patternRefreshTimer){clearTimeout(patternRefreshTimer);patternRefreshTimer=0}
 const trafficFilters=patternFilters();
 restorePatternSnapshot(trafficFilters);
 const selection=calendarSelection(),calendarKey=calendarSnapshotKey(selection,trafficFilters),savedCalendar=readCalendarSnapshot(calendarKey);
 if(savedCalendar)renderActivityCalendar(savedCalendar.series,selection,trafficFilters,'· cached · updating');
 initControls(()=>{if(state.filtersEnabled){followingToday=false;zoomHistory.length=0;renderExplore()}},false);populateFilters();
 const savedTraffic=restoreTrafficAnalyticsSnapshot(queryArgs());
 $$('[data-metric]').forEach(b=>b.onclick=()=>{state.metric=b.dataset.metric;persist();renderExplore()});
 $('#filtersToggle').onclick=()=>{followingToday=false;state.filtersEnabled=!state.filtersEnabled;if(!state.filtersEnabled)resetTimeline();persist();renderExplore();};
 $('#filtersReset').onclick=()=>{state.filtersEnabled=false;resetTimeline();renderExplore()};
 $('#lineSwitch').onclick=()=>{state.chart='line';persist();drawCurrentChart()};
 $('#barSwitch').onclick=()=>{state.chart='bar';persist();drawCurrentChart()};
 $('#zoomBack').onclick=()=>{followingToday=false;const prev=zoomHistory.pop();if(prev){Object.assign(state,prev);persist();renderExplore()}};
 $('#zoomReset').onclick=()=>{resetTimeline();renderExplore()};
 $('#monthRankToggle').onclick=async()=>{
  const button=$('#monthRankToggle'),panel=$('#monthRankPanel');
  if(!currentAnalytics||!isFullMonthChart())return;
  if(!panel.hidden){panel.hidden=true;button.setAttribute('aria-expanded','false');return;}
  panel.hidden=false;button.setAttribute('aria-expanded','true');
  panel.innerHTML=loading('Ranking the days…');
  try{
   const daily=await api('/api/analytics',queryArgs('day'));
   if(rid!==renderId||panel.hidden)return;
   panel.innerHTML=renderMonthRanking(daily.series,daily.metric);
  }catch(error){
   if(rid!==renderId||panel.hidden)return;
   panel.innerHTML='<div class="empty">'+esc(error.message||error)+'</div>';
  }
 };
 loadTrafficAnalytics(rid,savedTraffic).finally(()=>{
   if(rid!==renderId||currentPage!=='explore')return;
   const calendarPromise=loadActivityCalendar(rid,trafficFilters);
   calendarPromise.catch(()=>{});
   fillPatterns(rid,null,calendarPromise).catch(()=>{});
  });
}
function renderWeekBars(series,shortLabels=false){if(!series?.length)return '<div class="empty">No data available.</div>';
 const observed=series.filter(x=>x.samples>0&&x.value!==null);
 if(!observed.length)return '<div class="empty">No recorded days in this range.</div>';
 const max=Math.max(...observed.map(x=>x.value),1);
 return `<div class="pattern-bars">${series.map(s=>{
  const has=s.samples>0&&s.value!==null;
  return `<div class="pattern-col" title="${esc(s.label)}: ${has?fmt(s.value,2)+' average from '+s.samples+' recorded day(s)':'No recorded days'}"><strong class="tiny muted">${has?fmt(s.value,1):'—'}</strong><div class="pattern-bar ${has?'':'missing'}" style="height:${has?Math.max(2,150*s.value/max):2}px"></div><small>${esc(shortLabels?String(s.label).slice(0,3):s.label)}</small></div>`;
 }).join('')}</div>`;
}
function renderHeatmap(cells,onlyWeekday=null){if(!cells?.length)return '<div class="empty">No hourly observations.</div>';
 const max=Math.max(1,...cells.map(x=>Number(x.value)||0)),colorScale=v=>{
  if(v===null||v===undefined)return 'var(--panel2)';const f=Math.max(0,Math.min(1,Math.pow(v/max,.65)));return `hsl(${Math.round(224-67*f)} 89% ${Math.round(15+44*f)}%)`;
 };
 const cols=[...Array(24)].map((_,h)=>`<div class="heat-label">${h%3===0?String(h).padStart(2,'0'):''}</div>`).join('');
 const weekdays=['Mon','Tue','Wed','Thu','Fri','Sat','Sun'];
 return `<div class="heat-outer"><div class="heatmap"><span></span>${cols}${weekdays.map((d,wd)=>onlyWeekday!==null&&wd!==onlyWeekday?'':`<span class="heat-day">${d}</span>${cells.filter(x=>x.weekday===wd).map(x=>`<div class="heat-cell" tabindex="0" title="${d} ${String(x.hour).padStart(2,'0')}:00 — ${x.samples?`avg ${fmt(x.value,2)}, ${x.samples} recorded hours`:'No samples'}" style="background:${colorScale(x.value)}"></div>`).join('')}`).join('')}</div></div><div class="heat-legend"><span>Less busy</span>${[.08,.24,.43,.65,.85].map(x=>`<i style="background:hsl(${Math.round(224-67*x)} 89% ${Math.round(15+44*x)}%)"></i>`).join('')}<span>More busy</span></div>`;
}
async function renderPatterns(){const rid=++renderId;
 $('#page').innerHTML=title('','Patterns')+
 controls(false)+`<div class="panel"><div class="panel-top"><div><h2 class="panel-title">Day × hour heatmap</h2></div></div><div id="heatmap">${loading()}</div></div>
 
 <div class="pattern-subgrid"><div class="panel"><h3 class="panel-title">Average by weekday</h3><div id="weekdayPattern">${loading()}</div></div>
 <div class="panel"><h3 class="panel-title">Average by hour</h3><div id="hourPattern">${loading()}</div></div></div>
`;
 initControls(renderPatterns);populateFilters();
 try{const a=await api('/api/patterns',queryArgs());if(rid!==renderId)return;
 $('#heatmap').innerHTML=renderHeatmap(a.heatmap);
 $('#weekdayPattern').innerHTML=renderWeekBars(a.weekday,true);
 $('#hourPattern').innerHTML=renderChart(a.hourly,'bar',{height:230,everyHour:true});hookChart($('#hourPattern'),a.hourly,'hour_of_day',false);
 }catch(e){if(rid!==renderId)return;['heatmap','weekdayPattern','hourPattern'].forEach(x=>$('#'+x).innerHTML=safeError(e))}
}
function comparisonFields(){return `<div class="secondary-controls" style="margin:0 0 16px;border:none;padding:0">
 ${field('Compare against',`<select id="comparison">${opts([['previous','An earlier equivalent period'],['year_ago','Same dates last year'],['custom','Another custom date range']],state.comparison)}</select>`)}
 <label class="field" id="offsetField"><span>Periods back</span><input id="offset" type="number" min="1" max="100" step="1" value="${esc(state.offset)}"></label>
 </div><div class="custom-controls ${state.comparison==='custom'?'':'hidden'}" id="otherBox" style="margin-bottom:15px">
 ${field('Compare from (UK)',`<input type="datetime-local" id="otherStart" value="${esc(state.other_start)}">`)}
 ${field('Compare to (UK)',`<input type="datetime-local" id="otherEnd" value="${esc(state.other_end)}">`)}
 </div>`;}
function overlayChart(left,right){const A=left?.series||[],B=right?.series||[];
 if(!A.length||!B.length)return '<div class="empty">Not enough data to compare these windows.</div>';
 const n=Math.max(A.length,B.length),W=Math.max(760,Math.min(n*12+80,12000)),H=320,L=57,R=20,T=21,bot=43;
 const ymax=Math.max(1,...A.map(x=>x.value),...B.map(x=>x.value));const xx=i=>L+(n===1?0:i/(n-1)*(W-L-R));const yy=v=>T+(1-v/ymax)*(H-T-bot);
 const pts=a=>a.map((v,i)=>`${i?'L':'M'}${xx(i).toFixed(1)} ${yy(v.value).toFixed(1)}`).join(' ');
 const ticks=Array.from({length:5},(_,i)=>i*ymax/4);
 return `<div class="chart-shell"><div class="chart-scroll"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Comparison of two historical traffic series">
  ${ticks.map(t=>`<line class="chart-gridline" x1="${L}" y1="${yy(t)}" x2="${W-R}" y2="${yy(t)}"/><text class="chart-axis" x="${L-7}" y="${yy(t)+3}" text-anchor="end">${fmt(t)}</text>`).join('')}
  <path d="${pts(A)}" fill="none" stroke="var(--aqua)" stroke-width="2.4"/>
  <path d="${pts(B)}" fill="none" stroke="var(--blue)" stroke-width="2.4" stroke-dasharray="6,4"/>
  ${Array.from({length:6},(_,i)=>`<text x="${L+i*(W-L-R)/5}" y="${H-11}" class="chart-axis" text-anchor="middle">${fmt(i*100/5)}%</text>`).join('')}
 </svg></div></div><div class="chart-footer"><span><i class="legend-swatch" style="background:var(--aqua)"></i>Selected period</span><span><i class="legend-swatch" style="background:var(--blue)"></i>Comparison period</span><span>Horizontal axis = progress through each period</span></div>`;
}
async function renderCompare(){const rid=++renderId;
 $('#page').innerHTML=title('','Compare periods')+`<div class="analytics-tabs"><a href="#explore">Traffic</a><a href="#patterns">Patterns</a><a class="selected" href="#compare">Compare</a></div>`+
 controls(false)+`<div class="control-card">${comparisonFields()}<button class="btn primary" id="runComparison">${icon('compare')} Compare periods</button></div>
 <div id="compareResults">${loading()}</div>`;
 initControls(renderCompare);populateFilters();
 if(state.comparison==='year_ago')$('#offsetField').classList.add('hidden');
 $('#comparison').onchange=()=>{const c=$('#comparison').value;$('#offsetField').classList.toggle('hidden',c==='custom'||c==='year_ago');$('#otherBox').classList.toggle('hidden',c!=='custom')};
 $('#runComparison').onclick=()=>{collectControls();state.comparison=$('#comparison').value;state.offset=+($('#offset').value||1);state.other_start=$('#otherStart')?.value||'';state.other_end=$('#otherEnd')?.value||'';persist();renderCompare()};
 try{const args={...queryArgs(),comparison:state.comparison,offset:state.offset,other_start:state.other_start,other_end:state.other_end};
   const d=await api('/api/compare',args);if(rid!==renderId)return;
   const dir=d.difference>0?'positive':d.difference<0?'negative':'',txt=d.change_percent===null?'Insufficient comparable baseline':`${d.change_percent>0?'+':''}${fmt(d.change_percent,1)}% compared`;
   const mx=Math.max(d.left.total,d.right.total,1);
   $('#compareResults').innerHTML=`<div class="comparison-header">
     <div class="compare-period"><span class="tiny muted"><i class="period-color"></i>Selected period</span><div class="big">${fmt(d.left.total)}</div><div class="tiny muted">${when(d.left.start)} – ${when(d.left.end)}</div></div>
     <div class="compare-period other"><span class="tiny muted"><i class="period-color"></i>Comparison period</span><div class="big">${fmt(d.right.total)}</div><div class="tiny muted">${when(d.right.start)} – ${when(d.right.end)}</div></div>
   </div><div class="panel" style="margin-top:16px"><div class="panel-top"><h3 class="panel-title">Difference</h3><span class="chip ${dir==='positive'?'aqua':dir==='negative'?'red':''}">${esc(txt)}</span></div><div class="delta ${dir}" style="font-size:24px;margin:0 0 14px">${d.difference>0?'+':''}${fmt(d.difference)} ${esc(state.metric)}</div>
   <div class="compare-tracks"><span class="muted">Selected</span><div class="compare-track"><div class="compare-fill" style="width:${d.left.total/mx*100}%"></div></div><span class="muted">Comparison</span><div class="compare-track"><div class="compare-fill other" style="width:${d.right.total/mx*100}%"></div></div></div></div>
   ${section('Traffic comparison')}
   <div class="panel">${overlayChart(d.left,d.right)}</div>
   ${section('Averages')}
   <div class="grid-two"><div class="panel"><h3 class="panel-title">Selected period</h3>${summaryFor(d.left)}</div><div class="panel"><h3 class="panel-title">Comparison period</h3>${summaryFor(d.right)}</div></div>`;
 }catch(e){if(rid===renderId)$('#compareResults').innerHTML=safeError(e)}
}
async function renderAircraft(){const rid=++renderId;
 $('#page').innerHTML=title('','Aircraft')+
 `<div class="control-card"><div class="secondary-controls" style="border:0;padding:0;margin:0;align-items:center">${field('Search aircraft',`<input id="aircraftQuery" placeholder="e.g. A388, EZY, 4CA123" autocomplete="off" style="min-width:240px">`)}<button class="btn primary" id="aircraftGo">${icon('search')} Search</button></div></div>
 <div class="panel"><div class="panel-top"><div><h3 class="panel-title">Aircraft registry</h3><p class="panel-subtitle">Searches Aerodrome's previously detected aircraft</p></div><span class="chip aqua" id="aircraftCount">—</span></div><div id="aircraftList">${loading()}</div></div><div id="aircraftDetail"></div>`;
 let activeSearch=0;
 const search=async()=>{const seq=++activeSearch;const q=$('#aircraftQuery').value;$('#aircraftList').innerHTML=loading('Searching aircraft…');
  try{const d=await api('/api/aircraft',{q,limit:60});if(rid!==renderId||seq!==activeSearch)return;
   $('#aircraftCount').textContent=`${d.items.length} results`;
   $('#aircraftList').innerHTML=d.items.length?`<div class="table-wrap"><table><thead><tr><th>ICAO hex</th><th>Callsign</th><th>Type</th><th>Category</th><th>Operator</th><th>Last recorded</th></tr></thead><tbody>${d.items.map(it=>`<tr class="aircraft-row" data-icao="${esc(it.icao)}"><td class="mono">${esc(it.icao)}</td><td>${esc(it.last_callsign||'—')}</td><td>${esc(it.aircraft_type||'—')}</td><td>${esc(it.category||'—')}</td><td>${esc(short(it.operator,28))}</td><td>${when(it.last_seen_at)}</td></tr>`).join('')}</tbody></table></div>`:'<div class="empty">No matching aircraft yet.</div>';
   $$('.aircraft-row').forEach(row=>row.onclick=()=>showAircraft(row.dataset.icao));
  }catch(e){if(rid===renderId)$('#aircraftList').innerHTML=safeError(e)}};
 $('#aircraftGo').onclick=search;$('#aircraftQuery').addEventListener('keydown',e=>{if(e.key==='Enter')search()});await search();
}
async function showAircraft(icao){const target=$('#aircraftDetail');if(!target)return;target.innerHTML=`${section('Aircraft details')}<div class="panel">${loading()}</div>`;
 try{const d=await api('/api/aircraft/'+encodeURIComponent(icao));if(!$('#aircraftDetail'))return;
 const x=d.aircraft;
 target.innerHTML=`${section('Aircraft '+esc(icao),'Historical metadata and latest retained observations.')}
 <div class="panel"><div class="detail-grid">${[['Registration',x.registration||'Unavailable'],['Type',x.aircraft_type||'Unknown'],['Description',x.aircraft_type_desc||'Unknown'],['Operator',x.operator||'Unknown'],['Category',x.category||'Unknown'],['Country',x.country||'Unknown'],['First detected',when(x.first_seen_at)],['Last detected',when(x.last_seen_at)],['Observations',fmt(x.sighting_count)]].map(([k,v])=>`<div class="detail-item"><small>${esc(k)}</small><strong>${esc(v)}</strong></div>`).join('')}</div></div>
 ${section('Recent sightings')}
 <div class="panel"><div class="table-wrap"><table><thead><tr><th>Recorded</th><th>Callsign</th><th>Latitude</th><th>Longitude</th><th>Altitude</th><th>Speed</th><th>Squawk</th></tr></thead><tbody>${d.sightings.map(s=>`<tr><td>${when(s.seen_at)}</td><td>${esc(s.callsign||'—')}</td><td>${esc(s.lat??'—')}</td><td>${esc(s.lon??'—')}</td><td>${esc(s.altitude??'—')}</td><td>${esc(s.speed??'—')}</td><td>${esc(s.squawk??'—')}</td></tr>`).join('')}</tbody></table></div></div>`;
 target.scrollIntoView({behavior:'smooth',block:'start'});
 }catch(e){target.innerHTML=safeError(e)}
}
let dbPage=1;
async function renderDatabase(){const rid=++renderId;
 $('#page').innerHTML=title('','Database','','<a class="btn small" href="#settings">← Settings</a>')+
 `<div class="control-card"><div class="secondary-controls" style="border:0;margin:0;padding:0">
 ${field('Database table',`<select id="dbTable"><option>Loading tables…</option></select>`)}
 ${field('Search ICAO / callsign / operator',`<input type="search" id="dbSearch" placeholder="Optional filter">`)}
 <button class="btn primary" id="dbApply">${icon('search')} Search</button><button class="btn" id="dbExport">${icon('download')} Export CSV</button>
 </div></div>
 <div class="panel"><div class="panel-top"><div><h3 class="panel-title" id="dbTitle">Stored observations</h3></div><span class="chip" id="dbPageInfo">—</span></div><div id="dbResults">${loading()}</div>
 <div class="table-pager"><span class="muted tiny" id="dbCaption">Read-only query</span><div class="setting-actions"><button class="btn small" id="dbPrev">← Previous</button><button class="btn small" id="dbNext">Next →</button></div></div></div>`;
 try{const d=await api('/api/database/tables');if(rid!==renderId)return;
 $('#dbTable').innerHTML=opts(d.tables.map(x=>[x.name,x.name.replaceAll('_',' ')]),'all_sightings');
 const load=async()=>{
  const name=$('#dbTable').value,q=$('#dbSearch').value;$('#dbResults').innerHTML=loading();
  try{const t=await api('/api/database/rows',{table:name,page:dbPage,limit:30,q});if(rid!==renderId)return;
   $('#dbTitle').textContent=name.replaceAll('_',' ');$('#dbPageInfo').textContent=`Page ${t.page}`;
   $('#dbPrev').disabled=dbPage===1;$('#dbNext').disabled=!t.has_more;
   $('#dbCaption').textContent=`${t.rows.length} records on this page · ${t.columns.length} columns`;
   $('#dbResults').innerHTML=t.rows.length?`<div class="table-wrap"><table><thead><tr>${t.columns.map(c=>`<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>${t.rows.map(r=>`<tr>${t.columns.map(c=>`<td title="${esc(r[c])}">${esc(r[c]??'—')}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`:'<div class="empty">No records found for this search.</div>';
  }catch(e){if(rid===renderId)$('#dbResults').innerHTML=safeError(e)}
 };
 $('#dbApply').onclick=()=>{dbPage=1;load()};$('#dbTable').onchange=()=>{dbPage=1;load()};$('#dbSearch').onkeydown=e=>{if(e.key==='Enter'){dbPage=1;load()}};
 $('#dbPrev').onclick=()=>{dbPage=Math.max(1,dbPage-1);load()};$('#dbNext').onclick=()=>{dbPage++;load()};
 $('#dbExport').onclick=()=>{const u=new URL('/api/database/export',location.origin);u.searchParams.set('table',$('#dbTable').value);u.searchParams.set('q',$('#dbSearch').value);window.location.href=u.toString()};
 dbPage=1;await load();
 }catch(e){if(rid===renderId)$('#dbResults').innerHTML=safeError(e)}
}
function settingsRow(title,desc,body){return `<div class="settings-group"><div><h3>${title}</h3>${desc?`<p>${desc}</p>`:''}</div><div>${body}</div></div>`}
function settingsLinks(){return `<p class="tiny muted">Tap a shortcut, paste the website address, then select Save changes. For a local app, use Local connection settings instead of a website address.</p><div class="shortcut-list" id="shortcutList">${getLinks().map((it,i)=>`<details class="shortcut-edit-row" data-linkindex="${i}"><summary class="shortcut-edit-summary"><span class="shortcut-edit-name">${esc(it.name)}</span><small class="muted">${it.group==='feeders'?'Feeder status':'View Stats'}</small>${icon('chevron',15)}</summary><div class="shortcut-edit-main">${field('Name',`<input class="link-name" value="${esc(it.name)}" maxlength="50">`)}${field('Group',`<select class="link-group">${opts([['stats','View Stats'],['feeders','Feeder Status']],it.group||'stats')}</select>`)}<div class="shortcut-url-field">${field('Main website address',`<input class="link-url" value="${esc(it.url||'')}" placeholder="https://…">`)}</div></div>
 <details class="shortcut-extras" ${!it.url&&it.port!==undefined?'open':''}><summary>Local connection and logo settings</summary><div class="shortcut-edit-main">${field('Local port',`<input class="link-port" value="${esc(it.port??'')}" placeholder="5173" inputmode="numeric">`)}${field('Local path',`<input class="link-path" value="${esc(it.path||'/')}" placeholder="/">`)}${field('Logo website',`<input class="link-logo-domain" value="${esc(it.logoDomain||'')}" placeholder="flightaware.com">`)}</div></details>
 <details class="shortcut-extras" ${it.extraLabel?'open':''}><summary>Optional second button (e.g. Map)</summary><div class="shortcut-edit-main">${field('Button label',`<input class="link-extra-label" value="${esc(it.extraLabel||'')}" placeholder="Feeder map">`)}<div class="shortcut-url-field">${field('Second website address',`<input class="link-extra-url" value="${esc(it.extraUrl||'')}" placeholder="https://…">`)}</div></div><details class="shortcut-extras" ${!it.extraUrl&&(it.extraPort||it.extraPath)?'open':''}><summary>Local second button settings</summary><div class="shortcut-edit-main">${field('Local port',`<input class="link-extra-port" value="${esc(it.extraPort||'')}" inputmode="numeric" placeholder="30053">`)}${field('Local path',`<input class="link-extra-path" value="${esc(it.extraPath||'/')}" placeholder="/map.html">`)}</div></details></details>
 <details class="shortcut-extras" ${it.thirdLabel?'open':''}><summary>Optional third button</summary><div class="shortcut-edit-main">${field('Button label',`<input class="link-third-label" value="${esc(it.thirdLabel||'')}" placeholder="Feeder status">`)}<div class="shortcut-url-field">${field('Third website address',`<input class="link-third-url" value="${esc(it.thirdUrl||'')}" placeholder="https://…">`)}</div></div><details class="shortcut-extras" ${!it.thirdUrl&&(it.thirdPort||it.thirdPath)?'open':''}><summary>Local third button settings</summary><div class="shortcut-edit-main">${field('Local port',`<input class="link-third-port" value="${esc(it.thirdPort||'')}" inputmode="numeric" placeholder="1099">`)}${field('Local path',`<input class="link-third-path" value="${esc(it.thirdPath||'/')}" placeholder="/fr24/">`)}</div></details></details>
 <div class="shortcut-edit-actions"><span class="shortcut-save-status tiny muted" role="status"></span><button class="btn small primary" type="button" data-save-shortcuts>Save changes</button><button class="btn small" data-reorder="up" data-pos="${i}" title="Move up" ${i===0?'disabled':''}>↑</button><button class="btn small" data-reorder="down" data-pos="${i}" title="Move down" ${i===getLinks().length-1?'disabled':''}>↓</button><button class="btn small danger" data-remove="${i}" title="Remove shortcut">Remove</button></div></details>`).join('')}</div>
 <div class="setting-actions shortcut-actions"><button class="btn" id="addLink" type="button">${icon('plus',15)} Add link</button><button class="btn primary" id="saveLinks" type="button">Save links</button><button class="btn" id="restoreLinks" type="button">Restore defaults</button></div>`}
function collectSettingsLinks(){const original=getLinks();return $$('[data-linkindex]').map(el=>{
 const idx=Number(el.dataset.linkindex),port=$('.link-port',el).value.trim(),path=$('.link-path',el).value.trim()||'/',url=$('.link-url',el).value.trim();
 const extraPort=$('.link-extra-port',el).value.trim(),extraUrl=$('.link-extra-url',el).value.trim(),logoDomain=$('.link-logo-domain',el).value.trim();
 const thirdPort=$('.link-third-port',el).value.trim(),thirdPath=$('.link-third-path',el).value.trim()||'/';
 for(const value of [port,extraPort,thirdPort])if(value&&(!/^\d{1,5}$/.test(value)||Number(value)<1||Number(value)>65535))throw Error('Port must be 1–65535');
 const thirdUrl=$('.link-third-url',el).value.trim(),thirdLabel=$('.link-third-label',el).value.trim().slice(0,32);
 for(const value of [url,extraUrl,thirdUrl])if(value&&!/^https?:\/\//i.test(value))throw Error('URLs must begin with http:// or https://');
 if(logoDomain&&!/^[a-z0-9.-]+\.[a-z]{2,}$/i.test(logoDomain))throw Error('Logo domain should look like flightaware.com');
 return {...original[idx],name:$('.link-name',el).value.trim().slice(0,50)||'New link',group:$('.link-group',el).value,sub:original[idx]?.sub||'Application shortcut',port,path,url,logoDomain,extraLabel:$('.link-extra-label',el).value.trim().slice(0,32),extraPort,extraUrl,thirdLabel,thirdUrl,thirdPort,thirdPath,extraPath:$('.link-extra-path',el).value.trim()||'/',icon:original[idx]?.icon||'external'};
})}
// Suggestions use existing read-only daily analytics; never save anything without a click.
function suggestedAverageExclusions(visitsSeries, observationSeries, firstRecordedDate, today, excluded=[]) {
 const dayPattern=/^\d{4}-\d{2}-\d{2}$/;
 const observationByDay=new Map((observationSeries||[]).filter(x=>dayPattern.test(String(x.key))).map(x=>[x.key,x]));
 const ignored=new Set(excluded);
 const complete=(visitsSeries||[]).filter(x=>{
  const other=observationByDay.get(x.key);
  return dayPattern.test(String(x.key))&&x.key>firstRecordedDate&&x.key<today&&
   x.has_data===true&&other?.has_data===true&&
   Number.isFinite(Number(x.value))&&Number.isFinite(Number(other.value))&&Number(other.value)>0;
 }).map(x=>({date:x.key,visits:Number(x.value),observations:Number(observationByDay.get(x.key).value)}))
  .sort((a,b)=>a.date.localeCompare(b.date));
 const median=values=>{
  const nums=values.slice().sort((a,b)=>a-b),n=nums.length;
  return n%2?nums[(n-1)/2]:(nums[n/2-1]+nums[n/2])/2;
 };
 const suggestions=[];
 for(let i=0;i<complete.length;i++){
  const day=complete[i];
  if(ignored.has(day.date))continue;
  const previous=complete.slice(Math.max(0,i-35),i).filter(x=>!ignored.has(x.date));
  if(previous.length<7)continue;
  const weekday=new Date(day.date+'T12:00:00Z').getUTCDay();
  const sameWeekday=previous.filter(x=>new Date(x.date+'T12:00:00Z').getUTCDay()===weekday);
  const matched=sameWeekday.length>=2;
  if(!matched)continue;
  const peers=sameWeekday;
  const usualVisits=median(peers.map(x=>x.visits));
  const usualObservations=median(peers.map(x=>x.observations));
  if(usualVisits<15||usualObservations<150)continue;
  const visitDrop=1-day.visits/usualVisits;
  const observationDrop=1-day.observations/usualObservations;
  // Require two independent activity indicators to agree; ordinary quiet days
  // or days with missing data are not enough to suggest an exclusion.
  if(visitDrop<0.50||observationDrop<0.35)continue;
  suggestions.push({
   date:day.date,visits:day.visits,usualVisits:Math.round(usualVisits),
   visitDrop:Math.round(visitDrop*100),observations:day.observations,
   usualObservations:Math.round(usualObservations),observationDrop:Math.round(observationDrop*100),
   comparisonDays:peers.length,sameWeekday:matched,score:visitDrop+observationDrop
  });
 }
 return suggestions.sort((a,b)=>b.score-a.score||b.date.localeCompare(a.date)).slice(0,6);
}

 const reviewMetrics={flights:'Visits',aircraft:'Aircraft',observations:'Samples'};
 function combinedActivity(values,baseline){
  const ratios=Object.keys(reviewMetrics).map(m=>Number.isFinite(values?.[m])&&Number.isFinite(baseline?.[m])&&baseline[m]>0?100*values[m]/baseline[m]:null);
  return ratios.every(Number.isFinite)?ratios.reduce((a,b)=>a+b,0)/3:null;
 }
 // A review-priority index, not a probability of receiver failure.
 // Preserve the existing recommendation tiers, then rank within each tier
 // by the strongest quantified evidence. Do not add correlated deficits.
 function exclusionPriorityScore(x,priority){
  if(priority<0)return priority===-1?0:null;
  const combined=combinedActivity(x,x.metric_typical);
  const weighted=x.combined_weighted_missing??x.traffic_weighted_missing;
  const evidence=Math.max(0,Number.isFinite(x.coverage)?100-x.coverage:0,
   Number.isFinite(weighted)?weighted:0,
   Number.isFinite(x.longest_gap)&&x.expected>0?100*x.longest_gap/x.expected:0,
   Number.isFinite(combined)?100-combined:0);
  const [floor,ceiling]=priority===2?[80,100]:priority===1?[50,79]:[25,49];
  return Math.round(floor+(ceiling-floor)*Math.min(100,evidence)/100);
 }
 function exclusionScoreMarkup(score){
  if(!Number.isFinite(score))return '';
  return '<div class="exclusion-priority"><span>Exclusion priority</span><strong>'+score+'/100</strong><div class="exclusion-priority-track"><i style="width:'+score+'%"></i></div></div>';
 }
 function exclusionAssessment(x, low=null, trafficAvailable=true) {
  const known=Number.isFinite(x.coverage);
  const weighted=Number.isFinite(x.combined_weighted_missing)?x.combined_weighted_missing:(!x.metric_typical&&Number.isFinite(x.traffic_weighted_missing)?x.traffic_weighted_missing:0);
  if(x.partial||x.before_history||(x.first_day&&!(known&&x.coverage<85)))
   return {level:'Not assessed',priority:-2,reasons:[x.partial?'Day is still incomplete.':x.before_history?'Date predates available recording history.':'First recording day is not eligible unless coverage is below 85%.']};
  const severe=known&&(x.coverage<85||weighted>=15), review=known&&(x.coverage<95||x.longest_gap>=60||weighted>=5);
  const combined=combinedActivity(x,x.metric_typical);
  const drops=Object.keys(reviewMetrics).filter(m=>Number.isFinite(x.metric_typical?.[m])&&x.metric_typical[m]>0&&Number.isFinite(x[m])&&x[m]<=0.8*x.metric_typical[m]);
  const unusual=x.metric_typical?combined!==null&&combined<=75&&drops.length>=2:Number.isFinite(x.typical)&&x.typical>0&&x.observations<=x.typical*0.65;
  const reasons=[];
  if(known&&x.coverage<95)reasons.push('Recording coverage '+x.coverage.toFixed(1)+'% (below '+(x.coverage<85?'85':'95')+'%).');
  if(known&&x.longest_gap>=60)reasons.push('Longest gap '+Math.floor(x.longest_gap/60)+'h '+String(x.longest_gap%60).padStart(2,'0')+'m (at least 60 minutes).');
  if(known&&weighted>=5)reasons.push('Traffic-weighted missing coverage '+weighted.toFixed(1)+'% (at least '+(weighted>=15?'15':'5')+'%).');
  if(unusual)reasons.push(x.metric_typical?'Combined traffic '+Math.round(100-combined)+'% below typical; '+drops.map(m=>reviewMetrics[m]).join(', ')+' at least 20% below typical.':'Observations '+Math.round((1-x.observations/x.typical)*100)+'% below matching weekdays (at least 35%).');
  if(low)reasons.push('Flights '+low.visitDrop+'% and observations '+low.observationDrop+'% below earlier matching weekdays.');
  if(severe||review||low||unusual){const priority=severe?2:review?1:0;return {level:severe?'Recommend exclusion':review?'Review coverage':'Review low traffic',priority,score:exclusionPriorityScore(x,priority),reasons}}
  if(!known||!trafficAvailable)return {level:'Assessment incomplete',priority:-2,reasons:[!known?'Recording coverage unavailable.':'Secondary traffic check unavailable.']};
  return {level:'No flag',priority:-1,score:0,reasons:['No automatic threshold met.',...(Number.isFinite(x.typical)?[]:['Not enough matching weekdays for a typical traffic baseline.'])]};
 }
 function coverageSuggestions(rows, excluded=[], traffic=[]) {
  const ignored=new Set(excluded), byDate=new Map(traffic.map(x=>[x.date,x]));
  return rows.filter(x=>!ignored.has(x.date))
   .map(x=>{const low=byDate.get(x.date),assessment=exclusionAssessment(x,low);return {...x,traffic:low||null,...assessment}})
   .filter(x=>x.priority>=0).sort((a,b)=>b.score-a.score||Math.max(100-(b.coverage??100),b.combined_weighted_missing??b.traffic_weighted_missing??0)-Math.max(100-(a.coverage??100),a.combined_weighted_missing??a.traffic_weighted_missing??0)||b.date.localeCompare(a.date));
 }
 // Re-run the same secondary traffic check with just the selected saved date
 // hypothetically included. Never modify the actual settings or peer exclusions.
 function savedExclusionAssessment(day, cache, excluded) {
  const row=cache.coverage.days.find(x=>x.date===day);
  if(!row)return {level:'Not assessed',priority:-2,reasons:['Outside the last 90 completed recorded days, or no recording history.']};
  let low=null;
  if(cache.trafficInputs){
   const {visits,observations,first,today,bad}=cache.trafficInputs;
   low=suggestedAverageExclusions(visits,observations,first,today,[...excluded.filter(d=>d!==day),...bad]).find(x=>x.date===day)||null;
  }
  return exclusionAssessment(row,low,!!row.metric_typical||!!cache.trafficInputs);
 }
 function renderSavedExclusionAssessments(fold,cache){
  const excluded=excludedAverageDays();
  for(const label of $$('[data-exclusion-assessment]',fold)){
   const result=savedExclusionAssessment(label.dataset.exclusionAssessment,cache,excluded);
   label.textContent=result.priority===2?'Would recommend exclusion':result.priority>=0?'Would flag for review':result.priority===-1?'Would not flag':result.level;
   if(Number.isFinite(result.score))label.textContent+=' · '+result.score+'/100';
   label.className='exclusion-assessment-label '+(result.priority===2?'recommend':result.priority>=0?'review':result.priority===-1?'clear':'');
   const detail=$('.exclusion-assessment-detail',label.closest('details'));
   if(detail)detail.innerHTML='<strong>Automatic assessment: '+esc(result.level)+'</strong>'+exclusionScoreMarkup(result.score)+result.reasons.map(r=>'<div>'+esc(r)+'</div>').join('');
  }
 }
 function exclusionDuration(minutes){
  return Number.isFinite(minutes)?Math.floor(minutes/60)+'h '+String(minutes%60).padStart(2,'0')+'m':'Unavailable';
 }

 function coverageMarkup(x, hourly=false, graphsOnly=false){
  const known=Number.isFinite(x.coverage),pct=known?Math.max(0,Math.min(100,x.coverage)):0;
  let out='<div class="exclusion-stats"><span>Recording coverage</span><strong>'+(known?pct.toFixed(1)+'%':'Unavailable')+'</strong>'+
   '<span>Recorded time</span><strong>'+exclusionDuration(x.recorded)+'</strong>'+
   '<span>Missing minute records</span><strong>'+exclusionDuration(known?x.expected-x.recorded:null)+'</strong>'+
   '<span>Longest recording gap</span><strong>'+exclusionDuration(x.longest_gap)+'</strong></div>';
  if(known)out+='<div class="exclusion-coverage-bar" role="img" aria-label="'+esc(pct+' percent recorded')+'"><i style="width:'+pct+'%"></i></div>';
  out+='<div class="exclusion-metric-table"><span>Metric</span><span>Recorded</span><span>Typical</span><span>Change</span>'+Object.entries(reviewMetrics).map(([m,label])=>{
   const v=x[m],t=x.metric_typical?.[m],change=Number.isFinite(t)&&t>0&&Number.isFinite(v)?Math.round(100*(v/t-1)):null;
   return '<strong>'+label+'</strong><span>'+(Number.isFinite(v)?fmt(v):'—')+'</span><span>'+(Number.isFinite(t)?fmt(t):'—')+'</span><span>'+(change===null?'—':(change>0?'+':'')+change+'%')+'</span>';
  }).join('')+'</div>';
  const combined=combinedActivity(x,x.metric_typical);
  out+='<p class="muted tiny"><strong>Combined daily activity: '+(combined===null?'Insufficient baseline':combined.toFixed(1)+'% of typical')+'</strong></p>';
  if(Number.isFinite(x.combined_weighted_missing))out+='<p class="muted tiny"><strong>Traffic-weighted missing coverage: '+x.combined_weighted_missing.toFixed(1)+'%</strong></p>';
  const peers=x.peers||[], weekday=new Date(x.date+'T12:00:00Z').toLocaleDateString('en-GB',{weekday:'long',timeZone:'Europe/London'});
  out+='<p class="muted tiny">Matching '+esc(weekday)+'s (before and after): '+peers.length+' eligible weeks'+(peers.length>=2?'':' · baseline unavailable')+'.</p>';
  if(graphsOnly)out='';
  if(hourly&&peers.length&&combined!==null){
   const series=[x,...peers].map(p=>({date:p.date,value:combinedActivity(p,x.metric_typical)}));
   const max=Math.max(100,...series.map(p=>p.value??0));
   out+='<div class="exclusion-legend">Combined daily activity · 100% = typical</div><div class="exclusion-week-graph">'+series.map((p,i)=>'<div class="exclusion-week-row"><span>'+esc(p.date)+(i===0?' (selected)':'')+'</span><div><i style="width:'+100*(p.value??0)/max+'%"></i></div><strong>'+(p.value===null?'—':p.value.toFixed(1)+'%')+'</strong></div>').join('')+'</div>';
  }
  if(hourly&&x.hours?.length){
   const hours=x.hours;
   out+='<div class="exclusion-legend">Hourly coverage · green recorded, red missing</div>'+
    '<div class="exclusion-hour-chart" style="--hours:'+hours.length+'" role="group" aria-label="Hourly recording coverage">'+hours.map((h,i)=>{
     const percent=h.recorded===null?0:100*h.recorded/Math.max(1,h.expected);
     const label=h.label+': '+(h.recorded===null?'coverage unavailable':h.recorded+' of '+h.expected+' minutes recorded');
     return '<div class="exclusion-hour" title="'+esc(label)+'" aria-label="'+esc(label)+'"><div class="exclusion-hour-track '+(h.recorded===null?'unknown':'')+'"><i style="height:'+Math.max(0,Math.min(100,percent))+'%"></i></div><span>'+((i%6===0||i===hours.length-1)?esc(h.label.slice(0,2)):'&nbsp;')+'</span></div>';
    }).join('')+'</div>';
   out+='<div class="exclusion-hour-controls" role="group" aria-label="Hourly traffic metric">'+Object.entries({combined:'Combined',...reviewMetrics}).map(([m,label])=>'<button type="button" class="btn small'+(m==='combined'?' active':'')+'" data-exclusion-metric="'+m+'" aria-pressed="'+(m==='combined')+'">'+label+'</button>').join('')+'</div>'+
    '<div class="exclusion-hour-profile">'+exclusionHourlyProfile(x,'combined')+'</div>';
  }
  return out+(!graphsOnly&&x.first_day?'<p class="muted tiny">First recorded day · possibly partial</p>':'')+
   (!graphsOnly&&x.partial?'<p class="muted tiny">Partial day</p>':'')+
   (!graphsOnly&&x.before_history?'<p class="muted tiny">No recording history</p>':'');
 }
 function exclusionHourlyProfile(x,metric='combined'){
  const hours=x.hours||[],keys=Object.keys(reviewMetrics);
  if(!hours.length||!(metric==='combined'||keys.includes(metric)))return '';
  let points;
  if(metric==='combined'){
   const hasTypical=keys.every(m=>hours.every(h=>Number.isFinite(h.metric_typical?.[m]))&&hours.reduce((sum,h)=>sum+h.metric_typical[m],0)>0);
   const scale=Object.fromEntries(keys.map(m=>[m,hours.reduce((sum,h)=>sum+(hasTypical?h.metric_typical[m]:(h[m]||0)),0)/hours.length]));
   points=hours.map(h=>({actual:combinedActivity(h,scale),typical:hasTypical?combinedActivity(h.metric_typical,scale):null}));
  }else{
   points=hours.map(h=>({actual:Number.isFinite(h[metric])?h[metric]:null,typical:Number.isFinite(h.metric_typical?.[metric])?h.metric_typical[metric]:null}));
  }
  const hasTypical=points.some(h=>Number.isFinite(h.typical)),max=Math.max(1,...points.map(h=>Math.max(h.actual??0,h.typical??0)));
  const label=metric==='combined'?'Combined hourly activity':'Hourly '+reviewMetrics[metric];
  const format=v=>Number.isFinite(v)?fmt(v,metric==='combined'?1:0):'—';
  let out='<div class="exclusion-legend">'+label+'</div><div class="exclusion-profile-key"><span><i class="actual"></i> Actual</span><span><i class="typical"></i> '+(hasTypical?'Typical':'No typical baseline')+'</span></div>';
  if(!points.some(h=>Number.isFinite(h.actual)))return out+'<p class="muted tiny">Profile unavailable</p>';
  return out+'<div class="exclusion-hour-chart" style="--hours:'+hours.length+'" role="group" aria-label="'+esc(label)+'">'+hours.map((h,i)=>{
   const point=points[i],description=h.label+': '+label+' '+format(point.actual)+'; typical '+format(point.typical);
   return '<div class="exclusion-hour" title="'+esc(description)+'" aria-label="'+esc(description)+'"><div class="exclusion-hour-track traffic"><i style="height:'+100*(point.actual??0)/max+'%"></i>'+(Number.isFinite(point.typical)?'<b class="exclusion-hour-typical" style="height:'+100*point.typical/max+'%"></b>':'')+'</div><span>'+((i%6===0||i===hours.length-1)?esc(h.label.slice(0,2)):'&nbsp;')+'</span></div>';
  }).join('')+'</div>';
 }
 function bindExclusionMetricControls(target,row){
  const profile=$('.exclusion-hour-profile',target);
  if(!profile)return;
  const buttons=$$('[data-exclusion-metric]',target);
  for(const btn of buttons)btn.onclick=()=>{
   const metric=btn.dataset.exclusionMetric;
   profile.innerHTML=exclusionHourlyProfile(row,metric);
   for(const other of buttons){const active=other===btn;other.classList.toggle('active',active);other.setAttribute('aria-pressed',String(active))}
  };
 }
 async function exclusionCoverageRequest(params={}){
  for(let attempt=0;;attempt++){
   try{return await api('/api/exclusion-coverage',{...params,exclude_days:excludedAverageDays().join(',')})}
   catch(e){if(attempt>=4||!/already (running|processing)/i.test(String(e.message)))throw e;await new Promise(resolve=>setTimeout(resolve,500*2**attempt))}
  }
 }
 async function loadExclusionDate(details){
  const target=$('.exclusion-date-detail',details),day=details.dataset.coverageDay;
  if(!details.open||!target||target.dataset.loaded||target.dataset.loading)return;
  target.dataset.loading='yes';target.innerHTML=loading('Checking recorded minutes…');
  try{
   const result=await exclusionCoverageRequest({date:day});
   const row=result.days?.[0];if(!row)throw Error('No history available for this date');
   target.innerHTML=coverageMarkup(row,true,!!details.closest('.suggested-exclusion-row'))+'<p class="muted tiny exclusion-monitor">Checking monitoring…</p>';
   bindExclusionMetricControls(target,row);
   target.dataset.loaded='yes';
   const monitor=$('.exclusion-monitor',target);
   try{
    const health=await api('/api/monitoring/healthchecks');
    const checks=(health.checks||[]).filter(c=>c.name==='ADSB.im Receiver'||c.name==='Ubuntu Server');
    const overlaps=checks.flatMap(c=>(c.outages||[]).map(o=>{
     const start=Date.parse(o.started_at)/1000,end=o.ended_at?Date.parse(o.ended_at)/1000:Date.now()/1000;
     return {name:c.name,minutes:Math.ceil(Math.max(0,Math.min(row.end,end)-Math.max(row.start,start))/60)};
    }).filter(o=>o.minutes>0));
    monitor.textContent=overlaps.length?'Monitoring overlaps: '+overlaps.map(o=>o.name+' '+exclusionDuration(o.minutes)).join(' · '):
     health.error||!checks.length||checks.some(c=>c.history_error||c.status==='not_found')?'Monitoring history incomplete':'No logged outage';
   }catch{monitor.textContent='Monitoring unavailable'}
  }catch(e){target.innerHTML='<p class="muted tiny">'+esc(e.message)+'</p><button class="btn small" type="button">Retry</button>';$('button',target).onclick=()=>loadExclusionDate(details)}
  finally{delete target.dataset.loading}
 }

 let excludedEditorExpanded=false;
let suggestedExclusionCache=null;
let suggestedExclusionRequest=null;
function averageExclusionSettings(){
 const days=excludedAverageDays();
 const kept=sharedPrefs?.kept_days||[];
 const reviewed='<details class="foldout exclusion-reviewed"><summary>Rejected suggestions · '+kept.length+' kept included</summary>'+ (kept.length?kept.slice().reverse().map(day=>'<div class="exclusion-reviewed-row"><details class="foldout exclusion-date" data-coverage-day="'+esc(day)+'"><summary>'+esc(day)+'<span class="exclusion-assessment-label" data-exclusion-assessment="'+esc(day)+'">Checking automatic assessment…</span></summary><div class="exclusion-assessment-detail muted tiny"></div><div class="exclusion-date-detail"><p class="muted tiny">Open to view recording coverage.</p></div></details><button class="btn small" type="button" data-review-day="'+esc(day)+'">Review again</button></div>').join(''):'<p class="muted tiny">No rejected suggestions yet.</p>')+'</details>';
 const list=days.map(day=>'<div class="exclusion-saved-row"><details class="foldout exclusion-date" data-coverage-day="'+esc(day)+'"><summary>'+esc(day)+'<span class="exclusion-assessment-label" data-exclusion-assessment="'+esc(day)+'">Checking automatic assessment…</span></summary><div class="exclusion-assessment-detail muted tiny"></div><div class="exclusion-date-detail"><p class="muted tiny">Open to view recording coverage.</p></div></details><button class="btn small" type="button" data-include-day="'+esc(day)+'">Include again</button></div>').join('')||'<span class="muted">All recorded dates are included.</span>';
 return '<details class="foldout" id="excludedDaysEditor" '+(excludedEditorExpanded?'open':'')+'><summary>'+days.length+' excluded date(s)</summary>'+
  '<div class="setting-actions"><input id="excludeDate" type="date" value="2026-11-09" aria-label="Date to exclude"><button class="btn" id="addExcludedDay" type="button">Exclude</button></div>'+
  '<div id="excludedDaysList">'+list+'</div>'+
  '<small class="muted">Averages only · synced across devices</small>'+
  '<section class="suggested-exclusions" aria-label="Suggested dates to exclude"><div class="suggested-exclusions-head"><strong>Suggested dates to exclude</strong><small class="muted">Review only · never automatic</small></div>'+
  '<div id="suggestedExclusions" aria-live="polite"><p class="muted tiny">Open this section to check for unusually low data.</p></div></section><div class="exclusion-reviewed-wrap">'+reviewed+'</div></details>';
}
async function loadSuggestedAverageExclusions(){
 const fold=$('#excludedDaysEditor'),target=$('#suggestedExclusions');
 if(!fold?.open||!target)return;
 target.innerHTML=loading('Checking recent daily activity…');
 try{
  const today=ukToday();
  if(!suggestedExclusionCache||suggestedExclusionCache.day!==today||suggestedExclusionCache.excluded!==excludedAverageDays().join(',')||Date.now()-suggestedExclusionCache.at>300000){
   if(!suggestedExclusionRequest){
    // The backend limits concurrent database analyses. Run both serially
    // and retry only contention errors with bounded backoff.
    suggestedExclusionRequest=(async()=>{
     const excluded=excludedAverageDays().join(',');
     const coverage=await exclusionCoverageRequest();
     return {day:today,at:Date.now(),coverage,traffic:[],excluded};
    })().finally(()=>{suggestedExclusionRequest=null});
   }
   suggestedExclusionCache=await suggestedExclusionRequest;
  }
  if(currentPage!=='settings'||$('#excludedDaysEditor')!==fold||!fold.open)return;
  if(suggestedExclusionCache.excluded!==excludedAverageDays().join(',')){suggestedExclusionCache=null;return loadSuggestedAverageExclusions()}
  renderSavedExclusionAssessments(fold,suggestedExclusionCache);
  const candidates=coverageSuggestions(suggestedExclusionCache.coverage.days,[...excludedAverageDays(),...(sharedPrefs?.kept_days||[])],suggestedExclusionCache.traffic);
   const note='<p class="muted tiny">Last 90 days · priority score, not a probability</p>';
   if(!candidates.length){
    target.innerHTML=note+'<p class="muted tiny">'+(suggestedExclusionCache.coverage.minute_data_available?'No pending suggestions.':'Coverage unavailable.')+'</p>';return;
   }
   target.innerHTML=note+'<div class="suggested-exclusions-list">'+candidates.map((x,i)=>
    '<div class="suggested-exclusion-row"><div class="suggested-exclusion-info"><strong>#'+(i+1)+' · '+esc(x.date)+' · '+esc(x.level)+'</strong>'+exclusionScoreMarkup(x.score)+
    coverageMarkup(x)+(x.traffic?'<p class="muted tiny">Flights −'+x.traffic.visitDrop+'%, observations −'+x.traffic.observationDrop+'% vs previous matching weekdays.</p>':'')+
    '<details class="foldout exclusion-date" data-coverage-day="'+esc(x.date)+'"><summary>Hourly details</summary><div class="exclusion-date-detail"></div></details></div>'+
    '<div class="exclusion-review-actions"><button class="btn small primary" type="button" data-suggest-exclude="'+esc(x.date)+'">Exclude</button><button class="btn small" type="button" data-keep-day="'+esc(x.date)+'">Don’t exclude</button></div></div>').join('')+'</div>';
   $$('[data-coverage-day]',target).forEach(el=>el.addEventListener('toggle',()=>loadExclusionDate(el)));
   $$('[data-suggest-exclude]',target).forEach(btn=>btn.onclick=async()=>{
   const day=btn.dataset.suggestExclude,excluded=excludedAverageDays();
   if(excluded.includes(day))return;
   if(excluded.length>=64){
    target.insertAdjacentHTML('afterbegin','<p class="muted tiny">Maximum of 64 excluded dates. Include another date again first.</p>');
    return;
   }
   btn.disabled=true;
   try{await writeShared({action:'add_day',day});excludedEditorExpanded=true;refreshExclusionPanel();}
   catch(e){btn.disabled=false;target.insertAdjacentHTML('afterbegin','<p class="notice error-note">'+esc(e.message)+'</p>')}
  });
   for(const btn of $$('[data-keep-day]',target))btn.onclick=()=>saveExclusionDecision(btn,'keep_day',btn.dataset.keepDay);
 }catch(e){
  if(currentPage==='settings'&&$('#excludedDaysEditor')===fold&&fold.open)
   {for(const label of $$('[data-exclusion-assessment]',fold))label.textContent='Assessment unavailable';
    target.innerHTML='<p class="muted tiny">Suggestions unavailable: '+esc(String(e.message||e).replace(/\.$/,''))+'. Existing exclusions are unaffected.</p><button class="btn small" type="button" id="retrySuggestedExclusions">Retry</button>';$('#retrySuggestedExclusions').onclick=loadSuggestedAverageExclusions;}
 }
}
async function saveExclusionDecision(btn,action,day){
 if(!day||btn.disabled)return;
 btn.disabled=true;
 try{await writeShared({action,day});refreshExclusionPanel()}
 catch(e){btn.disabled=false;const feedback=$('#sharedSettingsFeedback');if(feedback){feedback.textContent=e.message||String(e);feedback.className='notice error-note'}}
}
function bindExclusionPanel(){
 const excludedFold=$('#excludedDaysEditor');if(!excludedFold)return;
 excludedFold.addEventListener('toggle',()=>{excludedEditorExpanded=excludedFold.open;if(excludedFold.open)loadSuggestedAverageExclusions()});
 if(excludedFold.open)loadSuggestedAverageExclusions();
 for(const el of $$('[data-coverage-day]',excludedFold))el.addEventListener('toggle',()=>loadExclusionDate(el));
 $('#addExcludedDay').onclick=()=>saveExclusionDecision($('#addExcludedDay'),'add_day',$('#excludeDate').value);
 $$('[data-include-day]').forEach(b=>b.onclick=()=>saveExclusionDecision(b,'keep_day',b.dataset.includeDay));
 for(const b of $$('[data-review-day]',excludedFold))b.onclick=()=>saveExclusionDecision(b,'review_day',b.dataset.reviewDay);
}
function refreshExclusionPanel(){
 const fold=$('#excludedDaysEditor');if(!fold||currentPage!=='settings')return;
 excludedEditorExpanded=fold.open;const rejectedOpen=$('.exclusion-reviewed',fold)?.open;
 fold.outerHTML=averageExclusionSettings();
 if(rejectedOpen)$('.exclusion-reviewed',$('#excludedDaysEditor')).open=true;
 bindExclusionPanel();
}
let exclusionSyncBusy=false;
async function syncExclusionPanel(){
 if(exclusionSyncBusy||currentPage!=='settings'||!$('#excludedDaysEditor'))return;
 exclusionSyncBusy=true;
 try{
  const before=JSON.stringify([sharedPrefs?.excluded_days,sharedPrefs?.kept_days]);
  const latest=await api('/api/preferences');
  if(sharedPrefs&&latest.revision<sharedPrefs.revision)return;
  storeShared(latest);
  if(before!==JSON.stringify([latest.excluded_days,latest.kept_days]))refreshExclusionPanel();
 }catch{/* Never replace saved decisions with an empty browser fallback. */}
 finally{exclusionSyncBusy=false}
}
function updateBox(){return `<div class="auth-box">
  <div class="status-row" style="margin-bottom:9px"><i class="dot" id="updateDot"></i><strong id="updateHeading">Checking GitHub…</strong></div>
  <div class="tiny muted break-word" id="updateDetails"></div>
  <div class="setting-actions"><button class="btn" id="checkUpdates">${icon('refresh')} Check GitHub</button><button class="btn primary" id="applyUpdate">Update now</button><button class="btn" id="rollbackUpdate">Restore previous</button></div>
  <div class="tiny muted" id="updateProgress"></div>
 </div>`}

function appUpdatesBox(){return `<div class="app-store-manager">
   <p class="tiny muted">Track up to 25 Apple App Store links. Checks run every 10 minutes; version changes use your existing ntfy topic.</p>
   <form class="app-store-add-form" id="appStoreAddForm">
    <label class="field"><span>App Store link</span><input id="appStoreLinkInput" type="url" inputmode="url" autocomplete="url" placeholder="https://apps.apple.com/gb/app/example/id123456789" required></label>
    <button class="btn primary" type="submit">${icon('plus',15)} Add app</button>
   </form>
   <div id="appStoreFeedback" class="tiny muted" role="status" aria-live="polite"></div>
   <div id="appStoreEntries" class="app-store-entry-list" aria-live="polite">${loading()}</div>
  </div>`}

let appStoreOpenKeys=new Set();
let appStoreTracked=[];
function appStoreKey(app){return String(app.country||'gb').toLowerCase()+':'+String(app.app_id||'')}
function appStoreCard(app){
 const key=appStoreKey(app),name=app.app||app.label||'App Store app';
 const checked=app.checked_at?new Date(app.checked_at*1000).toLocaleString('en-GB',{hour12:false}):'Not checked yet';
 const failed=!!app.error&&!!app.checked_at;
 const state=failed?(app.version?'Last check failed':'Check unavailable'):app.version?'Version '+app.version:'Not checked yet';
 const tone=failed?'warn':app.version?'aqua':'';
 const release=app.release_notes||'No release notes supplied by Apple.';
 return `<details class="foldout settings-monitor-card app-store-entry" data-app-store-card="${esc(key)}" ${appStoreOpenKeys.has(key)?'open':''}>
  <summary class="settings-monitor-summary"><span><strong>${esc(name)}</strong><small>${esc(state)}</small></span>${icon('chevron',17)}</summary>
  <div class="settings-monitor-content"><div class="auth-box app-store-entry-content">
   <div class="app-store-version"><span class="chip ${tone}">${esc(failed?'Check unavailable':app.version?'Current version':'Not checked')}</span>${app.version?`<strong>Version ${esc(app.version)}</strong>`:''}</div>
   <p class="tiny muted app-store-checked">${esc(app.error||('Last checked '+checked))}</p>
   <div class="app-store-release-notes">${esc(release)}</div>
   <div class="setting-actions"><button class="btn app-store-check" type="button" data-app-check="${esc(key)}">${icon('refresh',15)} Check now</button><a class="btn" href="${esc(app.url||'')}" target="_blank" rel="noopener noreferrer">Open App Store</a><button class="btn danger app-store-remove" type="button" data-app-remove="${esc(key)}">Remove</button></div>
  </div></div>
 </details>`;
}
function renderAppStoreUpdates(data){
 const target=$('#appStoreEntries');if(!target)return;
 const current=[...target.querySelectorAll('[data-app-store-card][open]')].map(el=>el.dataset.appStoreCard);
 for(const key of current)appStoreOpenKeys.add(key);
 appStoreTracked=Array.isArray(data?.apps)?data.apps.map(app=>({app_id:String(app.app_id),country:String(app.country||'gb').toLowerCase(),url:app.url,label:app.app||app.label||''})):[];
 target.innerHTML=appStoreTracked.length?data.apps.map(appStoreCard).join(''):'<div class="auth-box tiny muted">No App Store links are being monitored. Add one above to get started.</div>';
 target.querySelectorAll('[data-app-store-card]').forEach(el=>el.addEventListener('toggle',()=>{
  if(el.open)appStoreOpenKeys.add(el.dataset.appStoreCard);else appStoreOpenKeys.delete(el.dataset.appStoreCard);
 }));
}
async function refreshAppStoreUpdates(){
 try{renderAppStoreUpdates(await api('/api/app-updates'))}
 catch(e){const target=$('#appStoreEntries');if(target)target.innerHTML='<p class="notice error-note">'+esc(e.message||'App Store monitor unavailable')+'</p>'}
}
async function postAppStore(path,payload){
 const response=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)});
 const data=await response.json();if(!response.ok)throw Error(data.error||'App Store update failed');return data;
}
function parseAppStoreLink(value){
 let url;try{url=new URL(value)}catch{throw Error('Paste a valid Apple App Store link')}
 if(url.protocol!=='https:'||url.hostname!=='apps.apple.com')throw Error('Use a link from apps.apple.com');
 const match=url.pathname.match(/\/id(\d{5,20})(?:$|\/)/i);if(!match)throw Error('The link must include its numeric App Store app ID');
 const parts=url.pathname.split('/').filter(Boolean),country=parts[0]&&/^[a-z]{2}$/i.test(parts[0])?parts[0].toLowerCase():'gb';
 return {app_id:match[1],country,url:`https://apps.apple.com/${country}/app/id${match[1]}`};
}
function bindAppStoreControls(){
 const form=$('#appStoreAddForm'),entries=$('#appStoreEntries');if(!form||!entries)return;
 const feedback=message=>{const target=$('#appStoreFeedback');if(target)target.textContent=message||''};
 form.onsubmit=async event=>{
  event.preventDefault();const input=$('#appStoreLinkInput'),button=form.querySelector('button[type="submit"]');
  try{
   const app=parseAppStoreLink(input.value.trim()),key=appStoreKey(app);
   if(appStoreTracked.some(item=>appStoreKey(item)===key))throw Error('That app is already being monitored');
   button.disabled=true;feedback('Saving App Store link…');
   const saved=await postAppStore('/api/app-updates/apps',{apps:[...appStoreTracked,app]});
   renderAppStoreUpdates(saved);input.value='';feedback('Link added. Checking Apple…');
   const checked=await postAppStore('/api/app-updates/check',{app_id:app.app_id,country:app.country});
   renderAppStoreUpdates(checked);feedback('App Store link added and checked.');
  }catch(e){feedback(e.message||'App Store link could not be added')}
  finally{button.disabled=false}
 };
 entries.onclick=async event=>{
  const check=event.target.closest('[data-app-check]'),remove=event.target.closest('[data-app-remove]');
  if(check){
   const [country,appId]=check.dataset.appCheck.split(':');check.disabled=true;feedback('Checking Apple App Store…');
   try{renderAppStoreUpdates(await postAppStore('/api/app-updates/check',{app_id:appId,country}));feedback('App Store check complete.')}
   catch(e){feedback(e.message||'App Store check failed')}
   finally{check.disabled=false}
   return;
  }
  if(remove){
   const key=remove.dataset.appRemove;remove.disabled=true;
   try{const saved=await postAppStore('/api/app-updates/apps',{apps:appStoreTracked.filter(app=>appStoreKey(app)!==key)});appStoreOpenKeys.delete(key);renderAppStoreUpdates(saved);feedback('App removed from monitoring.')}
   catch(e){feedback(e.message||'App could not be removed');remove.disabled=false}
  }
 };
}

function monitoringBox(){
 return '<div class="hc-wrapper"><div class="hc-toolbar"><span class="tiny muted" id="hcCheckedAt">Loading health checks…</span><button type="button" class="btn small" id="hcRefresh">'+icon('refresh',14)+' Refresh</button></div>'+
  '<div id="hcDetails" aria-live="polite"><p class="tiny muted">Loading health checks…</p></div></div>';
}
function hcDate(iso){
 if(!iso)return 'Not recorded';
 const d=new Date(iso);
 return Number.isNaN(d.getTime())?'Not recorded':d.toLocaleString('en-GB',{timeZone:'Europe/London',day:'2-digit',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false});
}
function hcDuration(value){
 if(value===null||value===undefined)return '—';
 const seconds=Number(value);
 if(!Number.isFinite(seconds)||seconds<0)return '—';
 const s=Math.floor(seconds),d=Math.floor(s/86400),h=Math.floor(s%86400/3600),m=Math.floor(s%3600/60),sec=s%60;
 if(d)return d+'d '+h+'h';
 if(h)return h+'h '+m+'m';
 if(m)return m+'m '+sec+'s';
 return sec+'s';
}
function hcCheckCard(c){
 const labels={up:'Up',grace:'Late',down:'Down',paused:'Paused',new:'Not started',not_found:'Unavailable',unknown:'Unknown'};
 const tones={up:'aqua',grace:'warn',down:'red',paused:'warn'};
 const state=String(c.status||'unknown'),tag=labels[state]||'Unknown',tone=tones[state]||'';
 if(state==='not_found'){
  return '<div class="hc-check"><div class="hc-check-top"><strong>'+esc(c.name)+'</strong><span class="chip">'+tag+'</span></div><p class="tiny muted">'+esc(c.note||'Check not available')+'</p></div>';
 }
 const stats=[
  ['Last heartbeat',hcDate(c.last_ping)],
  ['Next expected',hcDate(c.next_ping)],
  ['Heartbeat interval',hcDuration(c.period_seconds)],
  ['Grace period',hcDuration(c.grace_seconds)],
  ['Pings recorded',c.ping_count===undefined||c.ping_count===null?'—':String(c.ping_count)]
 ];
 const incidents=Array.isArray(c.outages)?c.outages:[];
 const latest=incidents[0];
 const downtime=latest?'Last downtime: '+hcDate(latest.started_at)+(latest.ongoing?' · Ongoing':''):c.history_error?'Last downtime unavailable':'No downtime in available history';
 const incidentMarkup=incidents.length?incidents.map(x=>
  '<div class="hc-incident"><div><strong>'+esc(hcDate(x.started_at))+'</strong><small class="muted">'+
  (x.ongoing?'Ongoing outage':'Recovered '+esc(hcDate(x.ended_at)))+'</small></div><span>'+esc(hcDuration(x.duration_seconds))+'</span></div>'
 ).join(''):'<p class="tiny muted">No outages found in the available history.</p>';
 return '<details class="hc-check" data-hc-name="'+esc(c.name)+'"><summary class="hc-check-top"><span class="hc-check-heading"><strong>'+esc(c.name)+'</strong><small>'+esc(downtime)+'</small></span><span class="chip '+tone+'">'+esc(tag)+'</span>'+icon('chevron',15)+'</summary>'+
  '<div class="hc-check-content"><div class="hc-metrics">'+stats.map(x=>'<div class="hc-metric"><small>'+esc(x[0])+'</small><strong>'+esc(x[1])+'</strong></div>').join('')+'</div>'+
  '<div class="hc-section-title">Downtime history</div><div class="hc-incidents">'+incidentMarkup+'</div>'+
  (c.history_error?'<p class="tiny muted">'+esc(c.history_error)+'</p>':'')+
  '</div></details>';
}
let hcRequestActive=false;
async function refreshHealthchecks(force=false){
 const container=$('#hcDetails');
 if(!container||hcRequestActive)return;
 hcRequestActive=true;
 const expandedChecks=new Set([...container.querySelectorAll('details.hc-check[open]')].map(el=>el.dataset.hcName));
 if(force)container.innerHTML=loading('Refreshing monitoring history…');
 try{
  const d=await api('/api/monitoring/healthchecks',force?{refresh:1}:{});
  if(currentPage!=='settings'||settingsSection!=='server'||serverStatusSection!=='healthchecks')return;
  const target=$('#hcDetails');
  if(!target)return;
  target.innerHTML=d.error?'<p class="notice error-note">'+esc(d.error)+'</p>':
   '<div class="hc-list">'+(d.checks||[]).map(hcCheckCard).join('')+'</div><p class="tiny muted hc-footnote">'+esc(d.history_note||'')+'</p>';
  for(const el of target.querySelectorAll('details.hc-check')){if(expandedChecks.has(el.dataset.hcName))el.open=true}
  if($('#hcCheckedAt'))$('#hcCheckedAt').textContent='Last checked: '+hcDate(d.checked_at);
 }catch(e){
  if($('#hcDetails')&&currentPage==='settings'&&settingsSection==='server'&&serverStatusSection==='healthchecks')$('#hcDetails').innerHTML='<p class="notice error-note">'+esc(e.message||'Monitoring unavailable')+'</p>';
 }finally{hcRequestActive=false}
}

const settingsCategories=[['overview','Overview','Overview'],['apis','APIs','APIs'],['server','Server','Server Status'],['updates','Updates','Website Updates'],['appstore','Apps','App Store Monitoring']];
const serverStatusTabs=[['network','Network','Network'],['readings','Live','Live readings'],['performance','Cooling','Performance & Cooling'],['healthchecks','Health','Health checks']];
const apiSettingsTabs=[['adsb','ADS-B','ADS-B providers'],['skylink','SkyLink','SkyLink'],['reference','Reference','Aircraft reference databases'],['tracker','Tracker','Flight Tracker providers'],['acars','ACARS','ACARS providers']];
function settingsTabsMarkup(items,kind){
 const category=kind==='category',server=kind==='server';
 const selected=category?settingsSection:server?serverStatusSection:apiSettingsSection;
 const attr=category?'data-settings-category':server?'data-server-tab':'data-api-tab';
 const cls=category?'settings-category-tab':server?'server-status-tab':'api-settings-tab';
 const label=category?'Settings sections':server?'Server status sections':'API sections';
 const prefix=category?'settings-panel-':server?'server-panel-':'api-panel-';
 const tabClass=server?'settings-subtabs':category?'settings-category-tabs':'settings-api-tabs';
 return '<div class="settings-tabs '+tabClass+'" role="tablist" aria-label="'+label+'">'+items.map(([id,text,fullText])=>{
  const active=selected===id;
  return '<button type="button" class="settings-tab '+cls+'" '+attr+'="'+id+'" role="tab" aria-label="'+esc(fullText||text)+'" title="'+esc(fullText||text)+'" aria-selected="'+active+'" aria-controls="'+prefix+id+'" tabindex="'+(active?'0':'-1')+'">'+text+'</button>';
 }).join('')+'</div>';
}
function settingsTabPanel(id,body,kind='category'){
 const category=kind==='category',server=kind==='server';
 const active=category?settingsSection===id:server?serverStatusSection===id:apiSettingsSection===id;
 const attr=category?'data-settings-panel':server?'data-server-panel':'data-api-panel';
 const prefix=category?'settings-panel-':server?'server-panel-':'api-panel-';
 return '<section class="settings-tab-panel" id="'+prefix+id+'" '+attr+'="'+id+'" role="tabpanel" '+(active?'':'hidden')+'>'+body+'</section>';
}
function settingsMarkup(){
 const overview='<div class="settings-panel-heading"><h2>Overview</h2><p>Dashboard shortcuts, Traffic averages, and the Aerodrome database.</p></div>'+
  settingsRow('Launcher links','Your dashboard shortcuts','<details class="foldout" id="launcherEditor" '+(launcherEditorExpanded?'open':'')+'><summary>Manage launcher links</summary>'+settingsLinks()+'</details>')+
  settingsRow('Excluded days','Dates omitted from Traffic averages',averageExclusionSettings())+
  settingsRow('Aerodrome database','Read-only receiver history','<a id="databaseInfo" class="database-hitbox" href="/analytics#database" title="Open database" aria-label="Browse database">'+loading()+'</a>');
 const apis='<div class="settings-panel-heading"><h2>APIs</h2><p>Aircraft identity, positions, flight status, and datalink messages.</p></div>'+
  settingsTabsMarkup(apiSettingsTabs,'api')+'<div class="api-settings-stack">'+
  settingsTabPanel('adsb','<div id="settingsAdsbProviders"></div>','api')+
  settingsTabPanel('skylink','<div id="settingsSkyLink"></div>','api')+
  settingsTabPanel('reference','<div id="settingsReferenceSources"></div>','api')+
  settingsTabPanel('tracker','<div id="settingsTrackerProviders"></div>','api')+
  settingsTabPanel('acars','<div id="settingsAcarsProviders"></div>','api')+'</div>';
 const server='<div class="settings-panel-heading"><h2>Server Status</h2><p>Network connection, live readings, performance controls, and uptime checks.</p></div>'+
  settingsTabsMarkup(serverStatusTabs,'server')+
  settingsTabPanel('network',networkStatusMarkup(),'server')+
  settingsTabPanel('readings',systemStatusMarkup(),'server')+
  settingsTabPanel('performance',performanceControlMarkup(),'server')+
  settingsTabPanel('healthchecks',settingsRow('Health checks','Website uptime and recorded downtime',monitoringBox()),'server');
 const updates='<div class="settings-panel-heading"><h2>Website Updates</h2><p>Check the GitHub version, install updates, or restore the previous version.</p></div>'+
  settingsRow('GitHub updates','Airspace Analytics website',updateBox());
 const appstore='<div class="settings-panel-heading"><h2>App Store Monitoring</h2><p>Track App Store versions and release notifications.</p></div>'+appUpdatesBox();
 return title('','Settings','Manage APIs, server health, and website updates.')+
  '<div class="settings-workspace"><div id="sharedSettingsFeedback" role="status" class="muted tiny">'+(sharedSyncError?esc('Shared settings unavailable; showing local copy. '+sharedSyncError):'')+'</div>'+
  settingsTabsMarkup(settingsCategories,'category')+
  settingsTabPanel('overview',overview)+settingsTabPanel('apis',apis)+settingsTabPanel('server',server)+
  settingsTabPanel('updates',updates)+settingsTabPanel('appstore',appstore)+'</div>';
}
function bindSettingsTabs(){
 const activate=(kind,id)=>{
  const category=kind==='category',server=kind==='server',items=category?settingsCategories:server?serverStatusTabs:apiSettingsTabs;
  if(!items.some(item=>item[0]===id))id=items[0][0];
  if(category)settingsSection=id;else if(server)serverStatusSection=id;else apiSettingsSection=id;
  const buttonAttr=category?'data-settings-category':server?'data-server-tab':'data-api-tab';
  const panelAttr=category?'data-settings-panel':server?'data-server-panel':'data-api-panel';
  $$('['+buttonAttr+']').forEach(button=>{const active=button.getAttribute(buttonAttr)===id;button.setAttribute('aria-selected',String(active));button.tabIndex=active?0:-1});
  $$('['+panelAttr+']').forEach(panel=>{panel.hidden=panel.getAttribute(panelAttr)!==id});
  if(category&&id==='appstore')refreshAppStoreUpdates();
  if(server&&id==='healthchecks')refreshHealthchecks();
 };
 $$('[data-settings-category]').forEach(button=>button.onclick=()=>activate('category',button.dataset.settingsCategory));
 $$('[data-server-tab]').forEach(button=>button.onclick=()=>activate('server',button.dataset.serverTab));
 $$('[data-api-tab]').forEach(button=>button.onclick=()=>activate('api',button.dataset.apiTab));
 activate('category',settingsSection);activate('server',serverStatusSection);activate('api',apiSettingsSection);
}
function updateProgressText(status){
 if(status.state==='complete')return status.detail||'Website restarted. Update complete.';
 if(status.state==='success')return 'Update installed. Waiting for the website to restart…';
 return status.state==='idle'?'':status.state+': '+(status.detail||'');
}
function setUpdateProgress(status){
 const target=$('#updateProgress');if(!target)return;
 target.textContent=updateProgressText(status);
 target.className='tiny muted update-progress'+(status.state==='complete'?' is-complete':'');
}
async function renderSettings(){const rid=++renderId;
 $('#page').innerHTML=settingsMarkup();
 bindSettingsTabs();
 refreshNetworkStatus($('#networkCurrent'));
 mountSystemStatus($('#systemPanel'));
 mountPerformanceControl($('#performancePanel'));
 mountSettingsProviders($('#settingsAdsbProviders'));mountSkyLinkSettings($('#settingsSkyLink'));mountReferenceSources($('#settingsReferenceSources'));mountAcarsSettings($('#settingsAcarsProviders'));mountTrackerSettings($('#settingsTrackerProviders'));
 $('#launcherEditor').ontoggle=()=>{launcherEditorExpanded=$('#launcherEditor').open};
 bindExclusionPanel();
 $('#hcRefresh').onclick=()=>refreshHealthchecks(true);
 bindAppStoreControls();

 $$('.shortcut-edit-row').forEach(row=>row.addEventListener('toggle',()=>{if(row.open)$$('.shortcut-edit-row').forEach(other=>{if(other!==row)other.open=false});}));
 function settingsError(e){const area=$('#sharedSettingsFeedback');if(area){area.textContent=e.message||String(e);area.className='notice error-note'}}
 async function saveLinks(){try{await putLinks(collectSettingsLinks());const area=$('#sharedSettingsFeedback');if(area){area.textContent='Shortcuts saved on server';area.className='muted tiny'}return true}catch(e){settingsError(e);return false}}
 $('#saveLinks').onclick=()=>saveLinks();
 for(const b of $$('[data-save-shortcuts]'))b.onclick=async()=>{const status=b.parentElement.querySelector('.shortcut-save-status');b.disabled=true;status.textContent='Saving…';try{status.textContent=await saveLinks()?'Saved on server':'Not saved — check Settings message';}finally{b.disabled=false}};
 $('#addLink').onclick=async()=>{if(!await saveLinks())return;const xs=getLinks().slice();xs.push({name:'New link',group:'stats',sub:'Application shortcut',port:'',path:'/',url:'',icon:'external'});try{await putLinks(xs);await renderSettings();const rows=$$('.shortcut-edit-row');if(rows.length)rows[rows.length-1].open=true}catch(e){settingsError(e)}};
 $('#restoreLinks').onclick=async()=>{if(!confirm('Restore all default shortcuts? This replaces your custom shortcut list.'))return;try{await putLinks(defaultLinks);renderSettings()}catch(e){settingsError(e)}};
 $$('[data-remove]').forEach(b=>b.onclick=async()=>{if(!await saveLinks())return;const xs=getLinks().slice();xs.splice(+b.dataset.remove,1);try{await putLinks(xs);renderSettings()}catch(e){settingsError(e)}});
 $$('[data-reorder]').forEach(b=>b.onclick=async()=>{if(!await saveLinks())return;const xs=getLinks().slice(),i=+b.dataset.pos,j=i+(b.dataset.reorder==='up'?-1:1);if(j<0||j>=xs.length)return;[xs[i],xs[j]]=[xs[j],xs[i]];try{await putLinks(xs);renderSettings()}catch(e){settingsError(e)}});
 $('#checkUpdates').onclick=async()=>{
  $('#updateDetails').textContent='Checking GitHub…';try{const d=await api('/api/update/check',{refresh:1});setUpdateInfo(d)}catch(e){$('#updateDetails').textContent=e.message}
 };
 $('#applyUpdate').onclick=()=>launchUpdate('apply');
 $('#rollbackUpdate').onclick=()=>launchUpdate('rollback');
 async function launchUpdate(mode){
  if(!confirm(mode==='rollback'?'Restore the previous working website version and restart only this service?':'Download the latest code from your configured GitHub repository and restart only this website?'))return;
  $('#updateProgress').textContent='Starting the updater…';
  try{const res=await fetch('/api/update/'+mode,{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});
   const d=await res.json();if(!res.ok){throw Error(d.error||'Update request failed');}
   toast(mode==='rollback'?'Rollback requested':'Update requested','The updater will restart only the Airspace Analytics service.');
   let attempts=0;
   const poll=async()=>{if(!$('#updateProgress'))return;attempts++;
    try{const status=await api('/api/update/status');setUpdateProgress(status);
      if(['failed','current','complete'].includes(status.state)){clearInterval(timer);if(status.state==='failed')toast('Update failed',status.detail,true);if(status.state==='complete')setTimeout(()=>location.reload(),1200)}
    }catch{}if(attempts>90){clearInterval(timer);const target=$('#updateProgress');if(target&&target.textContent.includes('restarting'))target.textContent='Restart check timed out. Reload Settings to check the current status.'}};
   const timer=setInterval(poll,2000);poll();
  }catch(e){toast('Update failed to start',e.message,true);$('#updateProgress').textContent=e.message}
 }
 try{const [d,u,s]=await Promise.all([api('/api/health'),api('/api/update/check'),api('/api/update/status')]);if(rid!==renderId)return;
  $('#databaseInfo').innerHTML=`<div class="detail-grid">${[
   ['Database',d.db_path],['Current size',bytes(d.db_size_bytes)],['Oldest observation',when(d.first_sighting)],
   ['Most recent',when(d.last_sighting)],['Observations',fmt(d.raw_observations)],['Unique aircraft',fmt(d.total_aircraft)]
  ].map(([k,v])=>`<div class="detail-item"><small>${esc(k)}</small><strong class="break-word">${esc(v)}</strong></div>`).join('')}</div>`;
  setUpdateInfo(u);setUpdateProgress(s);
 }catch(e){if(rid===renderId)$('#databaseInfo').innerHTML=safeError(e)}
}
function setUpdateInfo(d){if(!$('#updateDetails'))return;
 $('#updateHeading').textContent=d.available?'New version available':d.configured?'Repository is up to date':'GitHub unavailable';
 $('#updateDot').classList.toggle('good',d.configured&&!d.available);$('#updateDot').classList.toggle('bad',!!d.error);
 $('#updateDetails').innerHTML=`<div class="detail-grid">${[['Version',d.version],['Installed',d.local_sha||'—'],['GitHub',d.remote_sha||'—']].map(([k,v])=>`<div class="detail-item"><small>${esc(k)}</small><strong>${esc(v)}</strong></div>`).join('')}</div>
 ${d.error?`<p style="color:var(--orange)">${esc(d.error)}</p>`:''}`;
}
async function loadPage(){stopLiveTerminal();stopFlightsPage();stopAcarsPage();stopTrackerPage();const fallback=location.pathname==='/analytics'?'explore':'home';const hash=(location.hash||'#'+fallback).slice(1).split('?')[0];currentPage=hash==='patterns'?'explore':hash==='acars'?'tracker':names[hash]?hash:fallback;renderId++;document.body.classList.toggle('launcher-mode',currentPage==='home');document.title=(currentPage==='home'?'Airspace · Launcher':names[currentPage]+' · Airspace Analytics');
 $$('.top-nav-link,.top-settings').forEach(el=>el.classList.toggle('active',el.dataset.page===currentPage||(currentPage==='database'&&el.dataset.page==='settings')));
 $('#topTitle').textContent=names[currentPage];setMenu(false);
 window.scrollTo({top:0,behavior:'instant'});
 if(currentPage==='explore'&&followingToday&&state.start.slice(0,10)!==ukToday())setTodayWindow();
 const routes={home:renderHome,explore:renderExplore,live:renderLiveTerminal,alerts:renderAlertsPage,flights:renderFlightsPage,tracker:renderTrackerPage,database:renderDatabase,settings:renderSettings};
 const page=currentPage,request=renderId;
 try{
  if(['home','settings','explore'].includes(page)){try{await syncShared()}catch(e){console.warn('Shared settings unavailable',e.message)}}
  if(currentPage!==page||renderId!==request)return;
  await routes[page]();
 }catch(e){if(currentPage===page)$('#page').innerHTML=safeError(e)}
}
async function refreshStatus(){try{const h=await api('/api/health');setStatus(h)}catch{setStatus(null)}}
function boot(){shell();window.addEventListener('hashchange',loadPage);loadPage();refreshStatus();api('/api/config').then(d=>$$('.versionValue').forEach(x=>x.textContent='v'+d.version)).catch(()=>{});activeTimer=setInterval(()=>{refreshStatus();checkTodayRollover();if(currentPage==='settings'&&settingsSection==='server'&&serverStatusSection==='healthchecks')refreshHealthchecks();if(currentPage==='settings'&&settingsSection==='appstore')refreshAppStoreUpdates()},60000);setInterval(syncExclusionPanel,15000);document.addEventListener('visibilitychange',()=>{if(!document.hidden){checkTodayRollover();syncExclusionPanel()}})}
boot();
