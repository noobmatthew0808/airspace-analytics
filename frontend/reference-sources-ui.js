import {providerIcons} from './alerts-ui.js';
export function mountReferenceSources(root){
 if(!root)return;
 root.innerHTML='<details class="foldout alert-config alert-provider"><summary class="alert-api-summary">'+providerIcons(true,'pending')+'<span><strong>Aircraft reference databases</strong><small data-state>No key required · Not checked</small></span></summary><div style="padding:14px"><div class="detail-grid"><div class="detail-item"><small>tar1090-db aircraft</small><strong data-tar>—</strong></div><div class="detail-item"><small>ADSBdb aircraft</small><strong data-aircraft>—</strong></div><div class="detail-item"><small>ADSBdb callsigns</small><strong data-route>—</strong></div></div><p class="tiny muted" role="status"></p><button type="button" class="btn small">Refresh status</button></div></details>';
 const details=root.querySelector('details'),notice=root.querySelector('[role=status]');
 async function read(){
  try{
   const response=await fetch('/api/aircraft/reference/status',{cache:'no-store'});
   if(!response.ok)throw Error('Reference status unavailable');
   const s=await response.json();
   if(!root.isConnected)return;
   for(const [selector,key] of [['[data-tar]','tar1090_aircraft'],['[data-aircraft]','adsbdb_aircraft'],['[data-route]','adsbdb_routes']])root.querySelector(selector).textContent=Number(s[key]||0).toLocaleString('en-GB');
   const error=[s.tar1090_error,s.adsbdb_error].filter(Boolean).join(' · ');
   notice.textContent=error||'Automatic background updates; no API key required.';
   root.querySelector('[data-state]').textContent=error?'No key required · Connection failed':'No key required · Verified';
   root.querySelector('.alert-api-icons').outerHTML=providerIcons(true,error?'missing':'verified');
  }catch(e){notice.textContent=e.message}
 }
 details.addEventListener('toggle',()=>{if(details.open)read()});
 root.querySelector('button').onclick=read;
}
