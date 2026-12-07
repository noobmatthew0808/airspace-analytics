// SkyLink credentials are submitted only to the local server, never stored in browser storage.
import {providerIcons} from './alerts-ui.js';
export function mountSkyLinkSettings(root){
 if(!root)return;
 root.innerHTML='<details class="foldout alert-config alert-provider"><summary class="alert-api-summary">'+providerIcons(false,'missing')+'<span><strong>SkyLink · Aircraft database</strong><small data-state>Key required · Not configured</small></span></summary><form class="ft-provider" style="padding:14px"><p class="tiny muted">Permanent aircraft identity records from your receiver. Routes are unchanged.</p><label>SkyLink API key<input type="password" name="key" autocomplete="new-password" autocapitalize="none" spellcheck="false" placeholder="Enter direct SkyLink licence key"></label><div><button type="submit" class="btn small">Save key</button> <button type="button" data-clear class="btn small">Remove key</button> <button type="button" data-refresh class="btn small">Refresh</button></div><div class="detail-grid" style="margin-top:12px"><div class="detail-item"><small>Stored aircraft</small><strong data-count>—</strong></div><div class="detail-item"><small>Requests today</small><strong data-day>—</strong></div><div class="detail-item"><small>Requests this month</small><strong data-month>—</strong></div><div class="detail-item"><small>Last aircraft saved</small><strong data-last>—</strong></div></div><p role="status" class="tiny muted"></p></form></details>';
 const details=root.querySelector('details'),form=root.querySelector('form'),notice=form.querySelector('[role=status]'),input=form.elements.key;
 let busy=false, generation=0;
 function render(s){
  root.querySelector('[data-state]').textContent=s.enabled?'Key configured':'Key required · Not configured';
  root.querySelector('.alert-api-icons').outerHTML=providerIcons(false,s.enabled?'saved':'missing');
  input.placeholder=s.direct_key_saved?'Saved — enter replacement':'Enter direct SkyLink licence key';
  form.querySelector('[data-clear]').disabled=!s.direct_key_saved;
  form.querySelector('[data-count]').textContent=Number(s.stored_aircraft||0).toLocaleString('en-GB');
  form.querySelector('[data-day]').textContent=s.requests_today+' / '+s.daily_limit;
  form.querySelector('[data-month]').textContent=s.requests_this_month+' / '+s.monthly_limit;
  form.querySelector('[data-last]').textContent=s.last_saved?new Date(s.last_saved*1000).toLocaleString('en-GB'):'Not yet';
 }
 async function read(){
  const id=++generation;
  try{
   const res=await fetch('/api/aircraft/skylink/status',{cache:'no-store'}),s=await res.json();
   if(!res.ok)throw Error(s.error||'Could not load SkyLink status');
   if(root.isConnected&&id===generation)render(s);
  }catch(e){if(root.isConnected&&id===generation)notice.textContent=e.message;}
 }
 async function save(clear){
  if(busy)return;
  busy=true;++generation;
  form.querySelector('[type=submit]').disabled=true;
  form.querySelector('[data-clear]').disabled=true;
  notice.textContent=clear?'Removing…':'Saving…';
  try{
   const payload=clear?{clear:true}:{key:input.value};
   const res=await fetch('/api/aircraft/skylink/key',{method:'POST',headers:{'Content-Type':'application/json','X-Airspace-SkyLink':'1'},body:JSON.stringify(payload),cache:'no-store'});
   const s=await res.json();
   if(!res.ok)throw Error(s.error||'Could not save key');
   input.value='';render(s);
   notice.textContent=clear?(s.enabled?'Saved key removed; another configured credential remains active.':'Key removed. Stored aircraft retained.'):'Key saved locally. Background collection will use it; refresh to see progress.';
  }catch(e){notice.textContent=e.message;await read();}
  finally{busy=false;form.querySelector('[type=submit]').disabled=false;}
 }
 details.addEventListener('toggle',()=>{if(details.open&&!busy)read();});
 form.onsubmit=e=>{e.preventDefault();if(!input.value.trim()){notice.textContent='Enter your SkyLink key first.';return;}save(false);};
 form.querySelector('[data-clear]').onclick=()=>{if(confirm('Remove the saved SkyLink key? Your aircraft database will be kept.'))save(true);};
 form.querySelector('[data-refresh]').onclick=()=>{if(!busy)read();};
 read();
}
