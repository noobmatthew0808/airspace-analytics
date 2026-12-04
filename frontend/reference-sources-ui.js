export function mountReferenceSources(root){
 if(!root)return;
 root.innerHTML='<details class="foldout"><summary><span>Aircraft reference databases</span><small>Key-free</small></summary><div style="padding:14px"><div class="detail-grid"><div class="detail-item"><small>tar1090-db aircraft</small><strong data-tar>—</strong></div><div class="detail-item"><small>ADSBdb aircraft</small><strong data-aircraft>—</strong></div><div class="detail-item"><small>ADSBdb callsigns</small><strong data-route>—</strong></div></div><p class="tiny muted" role="status"></p><button type="button" class="btn small">Refresh status</button></div></details>';
 const details=root.querySelector('details'),notice=root.querySelector('[role=status]');
 async function read(){
  try{
   const response=await fetch('/api/aircraft/reference/status',{cache:'no-store'});
   if(!response.ok)throw Error('Reference status unavailable');
   const s=await response.json();
   if(!root.isConnected)return;
   for(const [selector,key] of [['[data-tar]','tar1090_aircraft'],['[data-aircraft]','adsbdb_aircraft'],['[data-route]','adsbdb_routes']])root.querySelector(selector).textContent=Number(s[key]||0).toLocaleString('en-GB');
   notice.textContent=[s.tar1090_error,s.adsbdb_error].filter(Boolean).join(' · ')||'Automatic background updates; no API key required.';
  }catch(e){notice.textContent=e.message}
 }
 details.addEventListener('toggle',()=>{if(details.open)read()});
 root.querySelector('button').onclick=read;
}
