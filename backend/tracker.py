"""Personal trip tracking; independent of flight log and Aerodrome writes."""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from contextlib import contextmanager, closing
import json, math, os, re, sqlite3, threading, time, uuid
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from . import alerts, flights_log, flights_cache, acars, new_networks, live_details, tracker_ai

PATH=Path(__file__).resolve().parents[1]/'.airspace-state'/'tracker.sqlite3'
PROVIDERS={'flightbyte':('FlightByte',110,600),'aviationstack':('Aviationstack',90,900),
           'airlabs':('AirLabs',900,300),'aerodatabox':('AeroDataBox',60,600),
           'mapflights':('map.flights',200,180),'weather':('Aviation Weather Center',200,900)}
PRIORITY={'mapflights':4,'flightbyte':3,'aerodatabox':3,'aviationstack':2,'airlabs':1,'weather':1,'tracker_live':2}
LABELS={'dep_gate':'Departure gate','arr_gate':'Arrival gate','dep_terminal':'Departure terminal',
        'arr_terminal':'Arrival terminal','belt':'Baggage carousel','status':'Flight status',
        'registration':'Aircraft registration','checkin':'Check-in desks','dep_est':'Estimated departure',
        'arr_est':'Estimated arrival','dep_actual':'Reported actual departure','arr_actual':'Reported actual arrival',
        'dep_gate_actual':'Gate departure','arr_gate_actual':'Gate arrival',
        'dep_runway_actual':'Take-off','arr_runway_actual':'Landing'}
AIRPORT_FIELDS=frozenset(('dep_gate','arr_gate','dep_terminal','arr_terminal','belt','checkin'))
PUSH_FIELDS=AIRPORT_FIELDS|{'registration'}
PUSH_MAX_AGE=20*60
STATUS_ALIASES={'scheduled':('Scheduled',0),'expected':('Scheduled',0),'unknown':('Scheduled',0),
    'delayed':('Delayed',0),'checkin':('Check-in',1),'check-in':('Check-in',1),'boarding':('Boarding',2),
    'gateclosed':('Gate closed',3),'gate closed':('Gate closed',3),'departed':('Departed',4),
    'active':('Departed',4),'enroute':('Departed',4),'en route':('Departed',4),'airborne':('Departed',4),
    'inflight':('Departed',4),'in flight':('Departed',4),'approaching':('Departed',4),
    'landed':('Landed',5),'arrived':('Arrived',6),'completed':('Arrived',6),
    'canceleduncertain':('Status uncertain',0),
    'canceled':('Cancelled',7),'cancelled':('Cancelled',7),'diverted':('Diverted',7)}
_lock=threading.RLock()
_started=False
_busy=set()
_sessions={}
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def _open(req,timeout=10):
    return build_opener(ProxyHandler({}),NoRedirect()).open(req,timeout=timeout)
@contextmanager
def db():
    PATH.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    with closing(sqlite3.connect(str(PATH),timeout=8)) as c, c:
        c.row_factory=sqlite3.Row
        c.executescript("""
        CREATE TABLE IF NOT EXISTS trips(id TEXT PRIMARY KEY, spec TEXT NOT NULL, fields TEXT NOT NULL DEFAULT '{}', active INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS keys(provider TEXT PRIMARY KEY, secret TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS attempts(provider TEXT NOT NULL, at INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS state(trip TEXT, provider TEXT, next INTEGER, note TEXT, PRIMARY KEY(trip,provider));
        CREATE TABLE IF NOT EXISTS timeline(id INTEGER PRIMARY KEY, trip TEXT, field TEXT, value TEXT, source TEXT, at INTEGER, delivery TEXT DEFAULT 'none');
        CREATE TABLE IF NOT EXISTS acars_history(trip TEXT, fingerprint TEXT, observed REAL, message TEXT NOT NULL, PRIMARY KEY(trip,fingerprint));
        CREATE TABLE IF NOT EXISTS acars_summaries(trip TEXT, fingerprint TEXT, observed REAL, expires REAL, summary TEXT NOT NULL, public_text TEXT NOT NULL DEFAULT '', ai_state TEXT NOT NULL, delivery TEXT NOT NULL, metadata TEXT NOT NULL DEFAULT '{}', PRIMARY KEY(trip,fingerprint));
        CREATE TABLE IF NOT EXISTS ai_attempts(at REAL NOT NULL, tokens INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS ai_config(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)
        try:os.chmod(PATH,0o600)
        except OSError:pass
        yield c

def _date(value):
    s=str(value or '').strip()
    if re.fullmatch(r'\d{2}/\d{2}/\d{4}',s):s=s[6:]+'-'+s[3:5]+'-'+s[:2]
    try:return date.fromisoformat(s).isoformat()
    except ValueError:raise ValueError('Enter a valid flight date') from None
def _code(value):
    s=str(value or '').strip().upper()
    if not re.fullmatch(r'[A-Z]{3}',s):raise ValueError('Enter three-letter IATA airport codes')
    return s
def _flight(value):
    s=re.sub(r'\s+','',str(value or '').upper())
    if not re.fullmatch(r'[A-Z0-9]{2}\d{1,5}[A-Z]?',s):raise ValueError('Enter an airline flight number, e.g. BA123')
    return s
def clean(data):
    flight=_flight(data.get('flight'))
    day=_date(data.get('date'))
    origin,destination=_code(data.get('origin')),_code(data.get('destination'))
    if origin==destination:raise ValueError('Departure and arrival airports must differ')
    arrival=_date(data['arrival_date']) if data.get('arrival_date') else ''
    if arrival and abs((date.fromisoformat(arrival)-date.fromisoformat(day)).days)>2:raise ValueError('Check arrival date')
    if abs((date.fromisoformat(day)-date.today()).days)>365:raise ValueError('Choose a flight within one year')
    return dict(flight=flight,date=day,origin=origin,destination=destination,arrival_date=arrival,notify=data.get('notify') is True,acars=data.get('acars') is True)
def identity(s):return tuple(s[k] for k in ('flight','date','origin','destination'))
def suggestions(rows,existing,today=None):
    today=today or datetime.now(ZoneInfo('Europe/London')).date().isoformat()
    seen={identity(x) for x in existing}
    out=[]
    for row in rows:
        try:s=clean(dict(flight=row.get('flight_code'),date=row.get('date'),origin=row.get('from_airport'),destination=row.get('to_airport')))
        except (ValueError,TypeError):continue
        if s['date']<today or identity(s) in seen:continue
        seen.add(identity(s));out.append(s)
    return sorted(out,key=lambda s:s['date'])[:5]

def _keys(c):return {r['provider']:r['secret'] for r in c.execute('SELECT * FROM keys')}
def _usage(c,p,now):
    window=86400 if p in ('mapflights','weather') else 31*86400
    return c.execute('SELECT count(*) FROM attempts WHERE provider=? AND at>?',(p,now-window)).fetchone()[0]
def settings():
    now=int(time.time())
    with _lock,db() as c:
        keys=_keys(c)
        result={p:{'name':name,'key_set':bool(keys.get(p)),'used':_usage(c,p,now),'limit':limit}
                for p,(name,limit,_) in PROVIDERS.items() if p not in ('mapflights','weather')}
        used,tokens=_ai_usage(c,now,86400)
        config=_ai_config(c)
        result['groq']={'name':'Groq · ACARS summaries','key_set':bool(keys.get('groq')),'used':used,'limit':tracker_ai.DAILY_REQUESTS,
                        'tokens':tokens,'token_limit':tracker_ai.DAILY_TOKENS,'click_base':config.get('click_base',''),'status':config.get('status','Not tested')}
        return result
def save_key(data):
    p=data.get('provider')
    if p not in ('flightbyte','aviationstack','airlabs','aerodatabox','groq'):raise ValueError('Invalid provider')
    with _lock,db() as c:
        if p=='groq':
            if data.get('click_base'):c.execute("INSERT OR REPLACE INTO ai_config VALUES('click_base',?)",(tracker_ai.base_url(data['click_base']),))
            if data.get('link_only'):return {'ok':True}
            c.execute("INSERT OR REPLACE INTO ai_config VALUES('status','Not tested')")
            c.execute("DELETE FROM ai_config WHERE key='retry_after'")
        if data.get('clear'):c.execute('DELETE FROM keys WHERE provider=?',(p,))
        else:
            key=str(data.get('key','')).strip()
            if not re.fullmatch(r'[A-Za-z0-9._-]{8,500}',key):raise ValueError('Invalid API key format')
            if p=='groq' and not key.startswith('gsk_'):raise ValueError('Enter a valid Groq key')
            if p=='aerodatabox' and data.get('credit_only') is not True:raise ValueError('Confirm direct feeder credits only; no paid subscription')
            c.execute('INSERT OR REPLACE INTO keys VALUES(?,?)',(p,key))
        c.execute('DELETE FROM state WHERE provider=? OR provider=?',(p,p+'-flight'))
    return {'ok':True}
def mutate(data):
    action=data.get('action')
    if action=='test_ai':return _test_ai()
    with _lock,db() as c:
        if action=='add':
            spec=clean(data)
            spec['acars_since']=time.time()
            spec['acars_notify']=data.get('acars_notify') is not False
            for row in c.execute('SELECT * FROM trips'):
                if identity(json.loads(row['spec']))==identity(spec):raise ValueError('This flight is already in your tracker')
            if c.execute('SELECT count(*) FROM trips').fetchone()[0]>=100:raise ValueError('Remove older tracked flights first')
            if c.execute('SELECT count(*) FROM trips WHERE active=1').fetchone()[0]>=8:raise ValueError('Maximum eight active trips')
            c.execute('INSERT INTO trips(id,spec) VALUES(?,?)',(uuid.uuid4().hex,json.dumps(spec)))
        elif action in ('pause','resume','delete','options','refresh','refresh_timing','refresh_acars'):
            id=str(data.get('id',''))
            row=c.execute('SELECT * FROM trips WHERE id=?',(id,)).fetchone()
            if not row:raise ValueError('Flight not found')
            if action=='delete':
                for table,col in (('trips','id'),('timeline','trip'),('state','trip'),('acars_history','trip'),('acars_summaries','trip')):c.execute('DELETE FROM '+table+' WHERE '+col+'=?',(id,))
                _stop_acars(id)
            elif action in ('pause','resume'):
                if action=='resume' and c.execute('SELECT count(*) FROM trips WHERE active=1 AND id<>?',(id,)).fetchone()[0]>=8:raise ValueError('Maximum eight active trips')
                c.execute('UPDATE trips SET active=? WHERE id=?',(int(action=='resume'),id))
                if action=='pause':_capture_acars(c,id);_stop_acars(id)
                else:
                    spec=json.loads(row['spec']);spec['acars_since']=time.time()
                    c.execute('UPDATE trips SET spec=? WHERE id=?',(json.dumps(spec),id))
            elif action=='options':
                spec=json.loads(row['spec'])
                if (data.get('acars') is True and not spec.get('acars')) or (data.get('acars_notify') is True and not spec.get('acars_notify',True)) or (data.get('notify') is True and not spec.get('notify')):
                    spec['acars_since']=time.time()
                spec.update(notify=data.get('notify') is True,acars=data.get('acars') is True)
                if 'acars_notify' in data:spec['acars_notify']=data['acars_notify'] is True
                c.execute('UPDATE trips SET spec=? WHERE id=?',(json.dumps(spec),id))
                if not spec['acars']:_capture_acars(c,id);_stop_acars(id)
            elif action=='refresh_acars':
                spec=json.loads(row['spec']);now=int(time.time())
                if not spec['acars']:raise ValueError('Enable ACARS for this flight first')
                if not -7<=_due_date(spec,now)<=0:raise ValueError('ACARS recheck is available within seven days')
                fields=json.loads(row['fields'])
                window=_acars_window(spec,fields)
                if not window or window[0]>now:raise ValueError('Flight time not known or flight is not yet near departure')
                _capture_acars(c,id)
                _stop_acars(id)
                _start_acars(id,spec,fields,window)
            elif action=='refresh_timing':
                # One manual, quota-limited historical lookup; do not resume the trip.
                spec=json.loads(row['spec']);now=int(time.time())
                if row['active'] or not -7<=_due_date(spec,now)<=0:
                    raise ValueError('Recheck is available for paused flights from the last seven days')
                key=_keys(c).get('flightbyte')
                if not key:raise ValueError('Save your FlightByte key in Settings first')
                if 'flightbyte' in _busy:raise ValueError('FlightByte is already checking a flight; try again shortly')
                if not _claim(c,id,'flightbyte',spec,now,json.loads(row['fields'])):
                    raise ValueError('FlightByte cooldown or free request allowance reached')
                _busy.add('flightbyte')
                threading.Thread(target=_work,args=(id,spec,'flightbyte',key,json.loads(row['fields'])),
                                 kwargs={'historical':True},daemon=True,name='tracker-flightbyte-recheck').start()
            elif action=='refresh':
                # Manual refresh never overrides provider cooldown or quota.
                pass
        else:raise ValueError('Unknown tracker action')
    return {'ok':True}

def _dict(v):return v if isinstance(v,dict) else {}
def _norm(v):return re.sub(r'\s+','',str(v or '').upper())
def _text(v):
    if not isinstance(v,(str,int,float)) or isinstance(v,bool):return ''
    s=str(v).strip()[:180]
    return s if s.lower() not in ('','unknown','n/a','null','none','-') else ''
def _put(out,**fields):
    out.update({k:s for k,v in fields.items() if (s:=_text(v))})
def _time(v):
    if not isinstance(v,str):return ''
    try:return datetime.fromisoformat(v.replace('Z','+00:00')).isoformat()
    except ValueError:return ''
def _clock(out,prefix,scheduled,estimated,actual=None):
    _put(out,**{prefix+'_scheduled':_time(scheduled),prefix+'_est':_time(estimated),prefix+'_actual':_time(actual)})
    if prefix=='arr' and _time(scheduled):out['arrival_date']=_time(scheduled)[:10]
def _matches(s,flight,origin,destination,day):
    return (_norm(flight)==s['flight'] and _norm(origin)==s['origin'] and _norm(destination)==s['destination'] and str(day or '')[:10]==s['date'])
def _one(rows):return rows[0] if len(rows)==1 else {}
def parse_flightbyte(payload,s):
    d=_dict(payload);dep=_dict(d.get('departure'));arr=_dict(d.get('arrival'))
    if not _matches(s,str(d.get('carrierCode',''))+str(d.get('flightNumber','')),_dict(dep.get('airport')).get('iata'),_dict(arr.get('airport')).get('iata'),d.get('date')):return {}
    out={}
    for pre,row in (('dep',dep),('arr',arr)):
        _put(out,**{pre+'_gate':row.get('gate'),pre+'_terminal':row.get('terminal')})
        t=_dict(row.get('times'))
        def local(field):
            stamp=_dict(t.get(field))
            value=_time(stamp.get('local'))
            if value:return value
            try:
                dt=datetime.fromisoformat(str(stamp.get('utc','')).replace('Z','+00:00'))
                return dt.astimezone(ZoneInfo(_dict(row.get('airport')).get('timezone'))).isoformat() if dt.tzinfo else ''
            except (ValueError,KeyError,TypeError):return ''
        # Gate and runway events are distinct; never use one as the other.
        _clock(out,pre,local('scheduledGate'),local('estimatedGate'))
        _put(out,**{pre+'_gate_actual':local('actualGate'),
                    pre+'_runway_scheduled':local('scheduledRunway'),
                    pre+'_runway_est':local('estimatedRunway'),
                    pre+'_runway_actual':local('actualRunway')})
        # Keep documented UTC instants for scheduling; displayed times remain airport-local.
        for field,suffix in (('scheduledGate','scheduled'),('estimatedGate','estimated'),('actualGate','actual'),('actualRunway','runway_actual')):
            instant=_time(_dict(t.get(field)).get('utc'))
            if instant and datetime.fromisoformat(instant).tzinfo:
                out[pre+'_window_'+suffix]=instant
    state=_dict(d.get('status'))
    phase=state.get('phase')
    _put(out,belt=arr.get('baggage'),status=phase if phase in ('scheduled','boarding','departed','en_route','landed','arrived','cancelled','diverted') else state.get('label'),registration=_dict(d.get('equipment')).get('tailNumber'),aircraft_type=_dict(d.get('equipment')).get('name'))
    return out
def parse_aviationstack(payload,s):
    rows=_dict(payload).get('data')
    if not isinstance(rows,list):return {}
    r=_one([x for x in rows if isinstance(x,dict) and _matches(s,_dict(x.get('flight')).get('iata'),_dict(x.get('departure')).get('iata'),_dict(x.get('arrival')).get('iata'),x.get('flight_date'))])
    if not r:return {}
    out={}
    for pre,field in (('dep','departure'),('arr','arrival')):
        x=_dict(r.get(field))
        _put(out,**{pre+'_gate':x.get('gate'),pre+'_terminal':x.get('terminal')})
        _clock(out,pre,x.get('scheduled'),x.get('estimated'),x.get('actual'))
    _put(out,belt=_dict(r.get('arrival')).get('baggage'),status=r.get('flight_status'),registration=_dict(r.get('aircraft')).get('registration'),aircraft_type=_dict(r.get('aircraft')).get('iata'))
    return out
def parse_airlabs(payload,s):
    rows=_dict(payload).get('response')
    if isinstance(rows,dict):rows=[rows]
    if not isinstance(rows,list):return {}
    r=_one([x for x in rows if isinstance(x,dict) and _matches(s,x.get('flight_iata'),x.get('dep_iata'),x.get('arr_iata'),x.get('dep_time'))])
    if not r:return {}
    out={}
    for pre in ('dep','arr'):
        _put(out,**{pre+'_gate':r.get(pre+'_gate'),pre+'_terminal':r.get(pre+'_terminal')})
        _clock(out,pre,r.get(pre+'_time'),r.get(pre+'_estimated'),r.get(pre+'_actual'))
    _put(out,belt=r.get('arr_baggage'),status=r.get('status'),registration=r.get('reg_number'),aircraft_type=r.get('aircraft_icao'),callsign=r.get('flight_icao'))
    return out
def parse_airlabs_flight(payload,s):
    # The single-flight endpoint has no date parameter. Reject another day's leg.
    out=parse_airlabs(payload,s)
    # Only consume documented single-flight fields; never treat them as runway actuals.
    if out:
        rows=_dict(payload).get('response')
        if isinstance(rows,dict):
            hx=str(rows.get('hex') or '').lower()
            if re.fullmatch(r'[a-f0-9]{6}',hx):out['aircraft_hex']=hx
            for pre in ('dep','arr'):
                for key,suffix in (('time_ts','scheduled'),):
                    stamp=rows.get(pre+'_'+key)
                    if isinstance(stamp,(int,float)) and not isinstance(stamp,bool):
                        try:out[pre+'_window_'+suffix]=datetime.fromtimestamp(stamp,timezone.utc).isoformat()
                        except (ValueError,OSError,OverflowError):pass
    return {k:v for k,v in out.items() if k in AIRPORT_FIELDS or k in
            ('registration','aircraft_type','aircraft_hex','callsign','status','dep_scheduled','arr_scheduled','dep_est','arr_est','dep_actual','arr_actual','arrival_date','dep_window_scheduled','arr_window_scheduled','dep_window_estimated','arr_window_estimated','dep_window_actual','arr_window_actual')}

def parse_aerodatabox(payload,s):
    if not isinstance(payload,list):return {}
    r=_one([x for x in payload if isinstance(x,dict) and _matches(s,x.get('number'),_dict(_dict(x.get('departure')).get('airport')).get('iata'),_dict(_dict(x.get('arrival')).get('airport')).get('iata'),_dict(_dict(x.get('departure')).get('scheduledTime')).get('local'))])
    if not r:return {}
    out={};state=str(r.get('status') or '').strip().lower()
    departed=state in ('departed','enroute','approaching','arrived')
    arrived=state=='arrived'
    for pre,k in (('dep','departure'),('arr','arrival')):
        x=_dict(r.get(k))
        _put(out,**{pre+'_gate':x.get('gate'),pre+'_terminal':x.get('terminal')})
        revised=_dict(x.get('revisedTime')).get('local')
        predicted=_dict(x.get('predictedTime')).get('local')
        runway=_dict(x.get('runwayTime')).get('local')
        movement_complete=departed if pre=='dep' else arrived
        _clock(out,pre,_dict(x.get('scheduledTime')).get('local'),'' if movement_complete else (revised or predicted),
               revised if movement_complete and not runway else None)
        if runway:
            _put(out,**{pre+('_runway_actual' if movement_complete else '_runway_est'):runway})
        _put(out,**{pre+'_runway':x.get('runway')})
        if revised and runway and movement_complete and revised!=runway:
            _put(out,**{pre+'_gate_actual':revised})
        quality=x.get('quality')
        if isinstance(quality,list):
            _put(out,**{pre+'_data_quality':', '.join(q for q in quality if q in ('Basic','Live','Approximate'))})
    _put(out,belt=_dict(r.get('arrival')).get('baggageBelt'),checkin=_dict(r.get('departure')).get('checkInDesk'),status=r.get('status'),registration=_dict(r.get('aircraft')).get('reg'),aircraft_hex=_dict(r.get('aircraft')).get('modeS'),aircraft_type=_dict(r.get('aircraft')).get('model'),callsign=r.get('callSign'),api_updated_at=_time(r.get('lastUpdatedUtc')))
    location=_dict(r.get('location'))
    lat,lon=location.get('lat'),location.get('lon')
    if (isinstance(lat,(int,float)) and not isinstance(lat,bool) and math.isfinite(lat) and -90<=lat<=90
            and isinstance(lon,(int,float)) and not isinstance(lon,bool) and math.isfinite(lon) and -180<=lon<=180):
        out['live_latitude']=f'{lat:.5f}'
        out['live_longitude']=f'{lon:.5f}'
        altitude=_dict(location.get('altitude')).get('feet')
        speed=_dict(location.get('groundSpeed')).get('kt')
        track=_dict(location.get('trueTrack')).get('deg')
        vsi=location.get('vsiFpm')
        for key,value,suffix,digits in (
            ('live_altitude_ft',altitude,'',0),('live_speed_kt',speed,'',0),
            ('live_track_deg',track,'',0),('live_vsi_fpm',vsi,'',0)):
            if isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value):
                out[key]=str(round(value))
        reported=_time(location.get('reportedAtUtc'))
        if reported:out['live_reported_at']=reported
    return out
def parse_board(payload,s,direction,day,now=None):
    now=time.time() if now is None else now
    d=_dict(payload);airport=s['origin'] if direction=='dep' else s['destination']
    other=s['destination'] if direction=='dep' else s['origin']
    if d.get('iata')!=airport or d.get('dir')!=direction or d.get('date')!=day or d.get('truncated') is True:return {}
    rows=d.get('rows')
    if not isinstance(rows,list):return {}
    r=_one([x for x in rows if isinstance(x,dict) and (_norm(x.get('flightNumber'))==s['flight'] or s['flight'] in [_norm(v) for v in (x.get('codeshares') or []) if isinstance(v,str)]) and _dict(x.get('counterpart')).get('iata')==other and x.get('basis') in ('board','schedule')])
    if not r:return {}
    out={}
    # Board times are absolute instants; display using its own airport timezone.
    def local(v):
        t=_time(v)
        try:
            dt=datetime.fromisoformat(t)
            return dt.astimezone(ZoneInfo(d['tz'])).isoformat() if dt.tzinfo else ''
        except (ValueError,KeyError,TypeError):return ''
    planned=local(r.get('planTime'))
    if not planned or planned[:10]!=day:return {}
    _clock(out,direction,planned,local(r.get('estTime')))
    _put(out,callsign=r.get('callsign'),aircraft_type=r.get('typecode'))
    stamp=new_networks._stamp(d.get('boardFetched'))
    if d.get('source')=='feed' and r.get('basis')=='board' and stamp is not None and -10<=now-stamp<=900:
        _put(out,**{direction+'_gate':r.get('gate'),direction+'_terminal':r.get('terminal')})
        if direction=='arr':_put(out,belt=r.get('belt'))
        if direction=='dep':_put(out,status=r.get('status'))
    else:
        out.pop(direction+'_est',None)
    return out

def _json(url,key='',header='X-API-Key'):
    req=Request(url,headers={'Accept':'application/json','User-Agent':'AirspaceAnalytics-Tracker/1',**({header:key} if key else {})})
    try:
        with _open(req) as res:
            raw=res.read(3_000_001)
        if len(raw)>3_000_000:raise ValueError('Response too large')
        return json.loads(raw) if raw else {}
    except HTTPError as e:raise ValueError('HTTP '+str(e.code)) from None
    except (URLError,OSError,ValueError,TypeError):raise ValueError('Provider unavailable or invalid JSON') from None
def _request(p,s,key,fields):
    flight=s['flight'];day=s['date']
    if p=='flightbyte':
        return parse_flightbyte(_json('https://api.flightbyte.dev/v1/flights/'+flight[:2]+'/'+flight[2:]+'/'+day+'?'+urlencode({'origin':s['origin'],'destination':s['destination']}),key),s)
    if p=='aviationstack':
        return parse_aviationstack(_json('https://api.aviationstack.com/v1/flights?'+urlencode({'access_key':key,'flight_iata':flight,'dep_iata':s['origin'],'arr_iata':s['destination'],'limit':10})),s)
    if p=='airlabs':
        return parse_airlabs(_json('https://airlabs.co/api/v9/schedules?'+urlencode({'api_key':key,'flight_iata':flight,'dep_iata':s['origin'],'arr_iata':s['destination']})),s)
    if p=='aerodatabox':
        query=urlencode({'dateLocal':day,'dateLocalRole':'Departure','withLocation':'true'})
        return parse_aerodatabox(_json('https://api.aerodatabox.com/flights/number/'+flight+'?'+query,key),s)
    if p=='weather':
        out={}
        airports=live_details._airports()
        for pre,port in (('dep',s['origin']),('arr',s['destination'])):
            code=next((icao for icao,iata in airports.items() if iata==port and re.fullmatch(r'[A-Z]{4}',icao)),None)
            if not code:continue
            # Charge at most two requests per scheduled weather cycle; grouped in one URL below.
            out[pre]=code
        if not out:return {}
        data=_json('https://aviationweather.gov/api/data/metar?'+urlencode({'ids':','.join(out.values()),'format':'json'}))
        return {pre+'_weather':r['rawOb'] for pre,code in out.items() for r in (data if isinstance(data,list) else []) if isinstance(r,dict) and r.get('icaoId')==code and _text(r.get('rawOb'))}
    raise ValueError('Unknown provider')

def _field(fields,k):return _dict(fields.get(k)).get('value','')
def _due_date(s,now):
    d=date.fromisoformat(s['date'])
    return (d-datetime.fromtimestamp(now,timezone.utc).date()).days
def _eligible(s,p,now):
    delta=_due_date(s,now)
    if delta < -2:return False
    if p in ('flightbyte','aerodatabox'):return delta<=7
    return delta<=1
def _instant(fields,keys):
    for k in keys:
        try:
            dt=datetime.fromisoformat(_field(fields,k).replace('Z','+00:00'))
            if dt.tzinfo:return dt.timestamp()
        except (ValueError,TypeError,OverflowError):pass
    return None

def _airport_window(fields,now,s=None):
    def instant(keys,side):
        return _acars_instant(fields,keys,s[side]) if s else _instant(fields,keys)
    dep=instant(('dep_window_estimated','dep_est','dep_window_scheduled','dep_scheduled'),'origin')
    arr=instant(('arr_window_estimated','arr_est','arr_window_scheduled','arr_scheduled'),'destination')
    landed=instant(('arr_window_actual','arr_window_runway_actual','arr_gate_actual','arr_runway_actual'),'destination')
    if landed is not None:
        return 'arrival' if -1800<=now-landed<=5400 else 'finished' if now-landed>5400 else 'normal'
    if arr is not None and arr-3600<=now<=arr+5400:return 'arrival'
    if dep is not None and dep-3*3600<=now<=dep+1800:return 'departure'
    if dep is not None and arr is not None and dep<now<arr:return 'inflight'
    return 'normal'

def _poll_delay(p,s,now,fields,scope=None):
    delta=_due_date(s,now)
    window=_airport_window(fields,now,s)
    if p=='flightbyte':
        if window=='arrival':return 600
        if window=='departure':
            dep=_acars_instant(fields,('dep_window_estimated','dep_est','dep_window_scheduled','dep_scheduled'),s['origin'])
            return 300 if dep is not None and dep-2700<=now<=dep+1800 else 900
        if window=='inflight':return 900
        if window=='finished':return 6*3600
        return 1800 if delta==0 else 6*3600 if -1<=delta<=1 else 12*3600
    if p=='airlabs':
        if scope=='flight':
            return 300 if window in ('departure','arrival','inflight') else 1800
        return 900 if -1<=delta<=0 else 3600
    interval=PROVIDERS[p][2]
    delay=interval if delta==0 else max(interval,3600 if -1<=delta<=1 else 6*3600)
    return max(delay,1800 if delta==0 else 6*3600) if p in ('aviationstack','aerodatabox') else delay

def _claim(c,id,p,s,now,fields=None,scope=None):
    name,limit,interval=PROVIDERS[p]
    if _usage(c,p,now)>=limit:return False
    slot=p+'-'+scope if scope else p
    r=c.execute('SELECT next FROM state WHERE trip=? AND provider=?',(id,slot)).fetchone()
    if r and r['next']>now:return False
    delay=_poll_delay(p,s,now,fields or {},scope)
    # Both AirLabs endpoints share one persisted request allowance.
    c.execute('INSERT INTO attempts VALUES(?,?)',(p,now))
    c.execute('INSERT OR REPLACE INTO state VALUES(?,?,?,?)',(id,slot,now+delay,'Checking'))
    return True
def _status(value):
    return STATUS_ALIASES.get(str(value or '').strip().lower().replace('_',' '),(str(value or ''),-1))

def _effective_status(fields):
    current=_dict(fields.get('status'))
    label,rank=_status(current.get('value'))
    # A confirmed arrival/departure is stronger than a stale schedule status.
    evidence=[('arr_gate_actual','Arrived',6),('arr_runway_actual','Landed',5),('arr_actual','Landed',5),
              ('dep_runway_actual','Departed',4),('dep_gate_actual','Departed',4),('dep_actual','Departed',4)]
    for key,name,phase in evidence:
        if _field(fields,key) and phase>rank:
            current=dict(fields[key],value=name);label,rank=name,phase
    if current and label:return dict(current,value=label)
    return {}

def _repair_status(fields):
    status=_effective_status(fields)
    if status:fields['status']=status

def _assignment_push(spec,fields,k,now):
    if k not in PUSH_FIELDS or not spec.get('notify'):return False
    if _due_date(spec,now)<-1:return False
    window=_acars_window(spec,fields)
    phase=_status(_field(fields,'status'))[1]
    if phase>=7:return False
    if k in ('dep_gate','dep_terminal','checkin','registration') and phase>=4:return False
    if window and now>window[1]+3600:return False
    if phase>=5 and not window:return False
    return True

def _merge(fields,values,p,now):
    changes=[]
    for k,v in values.items():
        v=_text(v)
        if not v:continue
        previous=_dict(fields.get(k));old=previous.get('value')
        if k=='status':
            previous=_effective_status(fields);old=previous.get('value')
            v,rank=_status(v);oldrank=_status(old)[1]
            if oldrank>=4 and (rank<oldrank or (oldrank>=5 and rank==7)):continue
            if rank<0 and oldrank>=0:continue
            # Operational progression is allowed from any matching provider.
            if rank>oldrank:previous={}
        if k.endswith('_est') and (_field(fields,k[:3]+'_actual') or _field(fields,k[:3]+'_gate_actual') or _field(fields,k[:3]+'_runway_actual')):continue
        if previous and previous.get('source')!=p:
            oldp=PRIORITY.get(previous.get('source'),0);newp=PRIORITY[p]
            # FlightByte wins ties with AeroDataBox on estimates.
            if k.endswith('_est') or '_window_estimated' in k:
                if previous.get('source')=='flightbyte':oldp+=.5
                if p=='flightbyte':newp+=.5
                if oldp>newp and now-previous.get('at',0)<7200:continue
            if oldp>newp and (k.endswith('_actual') or now-previous.get('at',0)<1800):continue
        if old!=v and k in LABELS:changes.append((k,v))
        fields[k]={'value':v,'source':p,'at':now}
    _repair_status(fields)
    return changes
def _board_request(s,key,fields,direction):
    day=s['date'] if direction=='dep' else s.get('arrival_date') or _field(fields,'arrival_date')
    if not day:return {}
    airport=s['origin'] if direction=='dep' else s['destination']
    delta=(date.fromisoformat(day)-datetime.now(timezone.utc).date()).days
    if delta not in (-1,0,1):return {}
    value=new_networks._request(new_networks.MAP,'/airports/'+airport+'/day-board?'+urlencode({'dir':direction,'day':delta}),key)
    return parse_board(value,s,direction,day)

def _work(id,s,p,key,fields,scope=None,historical=False):
    now=int(time.time())
    result={};note='Provider unavailable'
    try:
        if p=='airlabs' and scope=='flight':
            result=parse_airlabs_flight(_json('https://airlabs.co/api/v9/flight?'+urlencode({'api_key':key,'flight_iata':s['flight']})),s)
        else:
            result=_board_request(s,key,fields,scope) if p=='mapflights' else _request(p,s,key,fields)
        if historical:
            # Recheck timing and airport assignments only; do not change status or send old notifications.
            result={k:v for k,v in result.items() if k in AIRPORT_FIELDS or k=='arrival_date' or k.endswith(('_scheduled','_est','_actual'))}
        note='Matched flight · '+str(len(result))+' fields' if result else 'No matching data'
        if result and p!='weather':
            reported=[label for k,label in (('dep_gate','dep gate'),('arr_gate','arr gate'),('belt','belt'),('checkin','check-in')) if k in result]
            note+=' · '+(', '.join(reported) if reported else 'No gate/belt/desk reported')
            if 'dep_gate' not in result and not (p=='mapflights' and scope=='arr'):note+=' · departure gate not supplied'
    except (ValueError,OSError,TypeError,KeyError) as e:
        result={};note=(str(e).replace(key,'[redacted]') if key else str(e))[:100]
    finally:
        with _lock,db() as c:
            row=c.execute('SELECT * FROM trips WHERE id=?',(id,)).fetchone()
            # Do not publish in-flight requests from removed or replaced credentials.
            key_valid=p in ('mapflights','weather') or _keys(c).get(p)==key
            if row and (row['active'] or historical) and key_valid:
                spec=json.loads(row['spec']);current=json.loads(row['fields'])
                changes=_merge(current,result,p,now)
                c.execute('UPDATE trips SET fields=? WHERE id=?',(json.dumps(current),id))
                for k,v in changes:
                    push=_assignment_push(spec,current,k,now) and not historical
                    # Superseded assignments must not be delivered from the backlog.
                    if push:c.execute("UPDATE timeline SET delivery='superseded' WHERE trip=? AND field=? AND delivery='pending'",(id,k))
                    c.execute('INSERT INTO timeline(trip,field,value,source,at,delivery) VALUES(?,?,?,?,?,?)',(id,k,v,p,now,'pending' if push else 'none'))
                slot=p if not scope else p+'-'+scope
                c.execute('UPDATE state SET note=? WHERE trip=? AND provider=?',(note,id,slot))
                if 'HTTP 429' in note or 'HTTP 402' in note or 'HTTP 401' in note or 'HTTP 403' in note:
                    c.execute('UPDATE state SET next=max(next,?) WHERE trip=? AND provider=?',(now+3600,id,slot))
            _busy.discard(p)

def _mapkey():
    with alerts._lock,alerts.connect() as c:
        return alerts._mapflights_key(c) if alerts._provider_tests(c).get('mapflights',{}).get('ok') else ''
def _acars_fingerprint(m):
    import hashlib
    value=json.dumps([round(m.get('timestamp',0),2),m.get('reg',''),m.get('flight',''),
                      m.get('label',''),m.get('text','')],ensure_ascii=False)
    return hashlib.sha256(value.encode()).hexdigest()

def _ai_config(c):
    return {r['key']:r['value'] for r in c.execute('SELECT * FROM ai_config')}

def _ai_usage(c,now,window):
    r=c.execute('SELECT count(*),coalesce(sum(tokens),0) FROM ai_attempts WHERE at>?',(now-window,)).fetchone()
    return r[0],r[1]

def _queue_acars(c,id,m,trip,now):
    fp=tracker_ai.key_for(m)
    # Raw retention is bounded by source; only eligible public text goes to AI.
    sources=set(m.get('sources',[]))
    expires=float(m.get('timestamp',now))+(3600 if sources=={'avio'} else 7*86400)
    if expires<=now:return
    public=tracker_ai.public_text(m)
    notify=False;late=False
    if trip and trip['active']:
        spec=json.loads(trip['spec']);fields=json.loads(trip['fields'])
        window=_acars_window(spec,fields)
        start=spec.get('acars_since',now)
        stamp=m.get('timestamp',0)
        notify=bool(spec.get('acars') and spec.get('notify') and spec.get('acars_notify',True) and window
                    and window[0]<=stamp<=min(now+10,window[1]) and stamp>=start
                    and m.get('match')!='text match'
                    and bool(m.get('text')) and sources.intersection(acars.PROVIDERS))
        late=notify and (stamp<now-PUSH_MAX_AGE or now>window[1]+900)
        notify=notify and not late
    metadata={k:m.get(k) for k in ('timestamp','reg','flight','hex','protocol','label','sources','id','sequence')}
    # Preserve public vdlIQ records and the separately bounded Airframes copy.
    retained=str(m.get('text') or '') if sources.intersection({'vdliq','vdliq_open'}) and m.get('public_category') in tracker_ai.PUBLIC else ''
    raw_until=0
    # Airframes permits personal noncommercial use. Keep a bounded private
    # local copy of returned flight messages for 24 hours, not a bulk archive.
    # No unclassified raw text is sent to Groq or ntfy.
    if not retained and 'airframes' in sources and m.get('match')!='text match' and m.get('text') and now<m['timestamp']+86400:
        retained=str(m['text'])[:4000];raw_until=m['timestamp']+86400
    metadata.update(summary_key=fp,text=retained,archived=True,raw_available=bool(m.get('text')),raw_until=raw_until)
    c.execute('INSERT OR IGNORE INTO acars_summaries VALUES(?,?,?,?,?,?,?,?,?)',
              (id,fp,m['timestamp'],expires,tracker_ai.fallback(m),public,'pending' if public else 'local','pending' if notify else 'expired' if late else 'none',json.dumps(metadata)))
    # A later provider merge can supply an allowed raw copy; never reset delivery.
    if retained:
        c.execute("UPDATE acars_summaries SET metadata=? WHERE trip=? AND fingerprint=? AND coalesce(json_extract(metadata,'$.text'),'')=''",(json.dumps(metadata),id,fp))

def _capture_acars(c,id):
    session=_sessions.get(id)
    if not session:return
    data=acars.peek_trip(session[1])
    if not data:return
    # Only archive metadata for messages whose content is not explicitly public.
    # Avio-only messages are never retained beyond its live policy.
    trip=c.execute('SELECT * FROM trips WHERE id=?',(id,)).fetchone()
    now=time.time()
    for msg in data['messages']:
        if trip:_queue_acars(c,id,msg,trip,now)
        allowed=[p for p in msg.get('sources',[]) if p in ('vdliq','vdliq_open','adsblol_archive')]
        if not allowed or msg.get('match')=='text match':continue
        key=_acars_fingerprint(msg)
        saved={k:msg.get(k) for k in ('timestamp','reg','flight','hex','protocol','label','public_category')}
        saved['sources']=allowed
        saved['text']=msg.get('text','') if msg.get('public_category') in ('position','weather','oooi','ats_operational') else ''
        saved['archived']=True
        saved['summary_key']=tracker_ai.key_for(msg)
        c.execute('INSERT OR IGNORE INTO acars_history VALUES(?,?,?,?)',(id,key,msg['timestamp'],json.dumps(saved)))
    c.execute('DELETE FROM acars_history WHERE trip=? AND fingerprint NOT IN (SELECT fingerprint FROM acars_history WHERE trip=? ORDER BY observed DESC LIMIT 500)',(id,id))
    c.execute("DELETE FROM acars_summaries WHERE trip=? AND delivery!='pending' AND fingerprint NOT IN (SELECT fingerprint FROM acars_summaries WHERE trip=? ORDER BY observed DESC LIMIT 500)",(id,id))

def _saved_acars(c,id,live):
    found={m.get('summary_key') or tracker_ai.key_for(m):m for m in live}
    for row in c.execute('SELECT fingerprint,message FROM acars_history WHERE trip=? ORDER BY observed DESC LIMIT 500',(id,)):
        m=json.loads(row['message'])
        fp=m.get('summary_key') or tracker_ai.key_for(m)
        if fp not in found:found[fp]=m
    for row in c.execute('SELECT fingerprint,metadata FROM acars_summaries WHERE trip=? AND expires>? ORDER BY observed DESC LIMIT 500',(id,time.time())):
        m=json.loads(row['metadata'])
        if m.get('raw_until') and m['raw_until']<=time.time():m['text']=''
        if row['fingerprint'] not in found or (m.get('text') and not found[row['fingerprint']].get('text')):found[row['fingerprint']]=m
    # Archive metadata is supplementary, not a second copy of a visible raw
    # message. Suppress only matching metadata records with compatible identity.
    raw=[m for m in found.values() if m.get('text')]
    def duplicate_metadata(m):
        if m.get('text') or not m.get('label') or m.get('raw_available'):return False
        for x in raw:
            if abs(x.get('timestamp',0)-m.get('timestamp',0))>2 or x.get('label')!=m.get('label'):continue
            if m.get('sequence') and x.get('sequence') and m['sequence']!=x['sequence']:continue
            if m.get('protocol') and x.get('protocol') and m['protocol']!=x['protocol']:continue
            if m.get('hex') and x.get('hex') and m['hex']!=x['hex']:continue
            if m.get('reg') and x.get('reg') and _norm(m['reg'])!=_norm(x['reg']):continue
            if (m.get('hex') and m['hex']==x.get('hex')) or (m.get('reg') and _norm(m['reg'])==_norm(x.get('reg'))):return True
        return False
    return sorted((m for m in found.values() if not duplicate_metadata(m)),key=lambda m:m.get('timestamp',0),reverse=True)[:500]

def _attach_summaries(c,id,items):
    summaries={r['fingerprint']:r for r in c.execute('SELECT fingerprint,summary,ai_state,delivery FROM acars_summaries WHERE trip=?',(id,))}
    for m in items:
        fp=m.get('summary_key') or tracker_ai.key_for(m)
        r=summaries.get(fp)
        m['summary_key']=fp
        m['summary']=r['summary'] if r else tracker_ai.fallback(m)
        m['summary_kind']='AI' if r and r['ai_state']=='ai' else 'Local'
        m['notification']=r['delivery'] if r else 'none'

def _test_ai():
    now=time.time()
    items=['METAR EGLL 011200Z 24010KT 9999 FEW020 10/05 Q1015']
    tokens=tracker_ai.estimate(items)
    with _lock,db() as c:
        key=_keys(c).get('groq','')
        if not key:raise ValueError('Save your Groq key first')
        day,dt=_ai_usage(c,now,86400);minute,mt=_ai_usage(c,now,60)
        if day>=tracker_ai.DAILY_REQUESTS or dt+tokens>tracker_ai.DAILY_TOKENS or minute>=tracker_ai.MINUTE_REQUESTS or mt+tokens>tracker_ai.MINUTE_TOKENS:
            raise ValueError('AI free allowance reached; try later')
        c.execute('INSERT INTO ai_attempts VALUES(?,?)',(now,tokens))
    status='Connected'
    try:
        if not tracker_ai.summarize(key,items).get(0):status='No usable AI summary returned'
    except (ValueError,OSError) as e:status=tracker_ai.safe_error(e)
    with _lock,db() as c:
        if _keys(c).get('groq')==key:
            c.execute("INSERT OR REPLACE INTO ai_config VALUES('status',?)",(status,))
            if status=='Connected':c.execute("DELETE FROM ai_config WHERE key='retry_after'")
    return {'ok':status=='Connected','message':status}

def _summarize_pending():
    now=time.time()
    with _lock,db() as c:
        rows=c.execute("SELECT * FROM acars_summaries WHERE ai_state='pending' AND expires>? ORDER BY CASE delivery WHEN 'pending' THEN 0 ELSE 1 END,observed LIMIT ?",(now,tracker_ai.BATCH)).fetchall()
        if not rows:return
        key=_keys(c).get('groq','')
        while len(rows)>1 and tracker_ai.estimate([r['public_text'] for r in rows])>tracker_ai.MINUTE_TOKENS:rows=rows[:-1]
        items=[r['public_text'] for r in rows]
        tokens=tracker_ai.estimate(items)
        day,dt=_ai_usage(c,now,86400);minute,mt=_ai_usage(c,now,60)
        cfg=_ai_config(c)
        try:cooldown=float(cfg.get('retry_after','0'))
        except ValueError:cooldown=0
        allowed=bool(key and now>=cooldown and day<tracker_ai.DAILY_REQUESTS and dt+tokens<=tracker_ai.DAILY_TOKENS
                     and minute<tracker_ai.MINUTE_REQUESTS and mt+tokens<=tracker_ai.MINUTE_TOKENS)
        # Preserve eligible summaries when only the minute bucket is exhausted.
        # A pending live notification still gets its local summary if waiting
        # would be too late, or if the key/day budget is unavailable.
        if not allowed and key and now>=cooldown and day<tracker_ai.DAILY_REQUESTS and dt+tokens<=tracker_ai.DAILY_TOKENS and all(now-r['observed']<PUSH_MAX_AGE-60 for r in rows):return
        # Claim usage before I/O; no quota reset by restart or changing keys.
        if allowed:c.execute('INSERT INTO ai_attempts VALUES(?,?)',(now,tokens))
        for r in rows:c.execute("UPDATE acars_summaries SET ai_state='local',public_text='' WHERE trip=? AND fingerprint=?",(r['trip'],r['fingerprint']))
    if not allowed:return
    out={};status='Connected'
    try:out=tracker_ai.summarize(key,items)
    except (ValueError,OSError) as e:status=tracker_ai.safe_error(e)
    with _lock,db() as c:
        if _keys(c).get('groq')!=key:return
        c.execute("INSERT OR REPLACE INTO ai_config VALUES('status',?)",(status,))
        if status!='Connected':c.execute("INSERT OR REPLACE INTO ai_config VALUES('retry_after',?)",(str(now+300),))
        for i,summary in out.items():
            if isinstance(i,int) and 0<=i<len(rows):
                r=rows[i]
                c.execute("UPDATE acars_summaries SET summary=?,ai_state='ai' WHERE trip=? AND fingerprint=?",(summary,r['trip'],r['fingerprint']))

def _deliver_acars():
    with _lock,db() as c:
        now=time.time()
        c.execute("UPDATE acars_summaries SET delivery='expired' WHERE delivery='pending' AND observed<?",(now-PUSH_MAX_AGE,))
        try:
            if now<float(_ai_config(c).get('push_next','0')):return
        except ValueError:pass
        row=c.execute("SELECT a.*,t.spec,t.active FROM acars_summaries a JOIN trips t ON t.id=a.trip WHERE a.delivery='pending' AND a.ai_state!='pending' ORDER BY a.observed LIMIT 1").fetchone()
        if not row:return
        c.execute("UPDATE acars_summaries SET delivery='sending' WHERE trip=? AND fingerprint=?",(row['trip'],row['fingerprint']))
        spec=json.loads(row['spec']);base=_ai_config(c).get('click_base','')
    state='skipped'
    if row['active'] and row['expires']>time.time() and spec.get('notify') and spec.get('acars') and spec.get('acars_notify',True):
        try:
            with alerts._lock,alerts.connect() as c:cfg,token=alerts.notifier(c)
            if cfg['topic']:
                headers={'Title':spec['flight']+' - ACARS','Priority':'3','Cache':'yes','Content-Type':'text/plain'}
                if not base:
                    local=alerts._tar1090_local_click_url()
                    if local:base=local.split(':1099/')[0]
                if base:headers['Click']=tracker_ai.base_url(base)+'#tracker?trip='+row['trip']+'&message='+row['fingerprint']
                if token:headers['Authorization']='Bearer '+token
                with _open(Request(cfg['server']+'/'+cfg['topic'],data=row['summary'].encode(),headers=headers,method='POST')) as response:
                    state='sent' if 200<=response.status<300 else 'failed'
            else:state='ntfy not configured'
        except HTTPError as e:
            if e.code==429:
                state='pending'
                try:delay=max(30,min(3600,float(e.headers.get('Retry-After','60'))))
                except (ValueError,TypeError,AttributeError):delay=60
            else:state='failed'
        except (ValueError,OSError,KeyError):state='failed'
    with _lock,db() as c:
        c.execute('UPDATE acars_summaries SET delivery=? WHERE trip=? AND fingerprint=?',(state,row['trip'],row['fingerprint']))
        c.execute("INSERT OR REPLACE INTO ai_config VALUES('push_next',?)",(str(time.time()+(delay if state=='pending' else 5)),))

def _stop_acars(id):
    old=_sessions.pop(id,None)
    if old:acars.stop({'id':old[1]})

def _acars_instant(fields,keys,airport):
    # UTC fields are preferred. Only use known airport zones for legacy naive values.
    zones={'LGW':'Europe/London','LTN':'Europe/London','JER':'Europe/Jersey','TAT':'Europe/Bratislava','BTS':'Europe/Bratislava','TFS':'Atlantic/Canary','TFN':'Atlantic/Canary','BER':'Europe/Berlin'}
    for k in keys:
        try:
            dt=datetime.fromisoformat(_field(fields,k))
            if dt.tzinfo:return dt.timestamp()
            if airport in zones:return dt.replace(tzinfo=ZoneInfo(zones[airport])).timestamp()
        except (ValueError,TypeError,KeyError,OverflowError):pass
    return None

def _acars_window(s,fields):
    dep=_acars_instant(fields,('dep_window_actual','dep_gate_actual','dep_window_runway_actual','dep_runway_actual','dep_window_estimated','dep_est','dep_window_scheduled','dep_scheduled'),s['origin'])
    arr=_acars_instant(fields,('arr_window_actual','arr_gate_actual','arr_window_runway_actual','arr_runway_actual','arr_window_estimated','arr_est','arr_window_scheduled','arr_scheduled'),s['destination'])
    if dep is None or arr is None or not 0<arr-dep<=34*3600:return None
    return (dep-3600,arr+1800)

def _matched_live(s,fields,now):
    # Registration alone is not enough: it may still be on the inbound leg.
    # Require fresh airborne data and an exact callsign OR a corroborated route.
    reg=_field(fields,'registration');call=_field(fields,'callsign')
    window=_acars_window(s,fields)
    if not window or not window[0]<=now<=window[1] or not reg or not re.fullmatch(r'[A-Z0-9-]{2,16}',reg) or not flights_cache._started:return {}
    if _status(_field(fields,'status'))[1]>=5:return {}
    live=flights_cache.read(reg)['aircraft'].get(reg,{})
    stamp=live.get('last_observed_at')
    observed=_norm(live.get('callsign'))
    if not isinstance(stamp,(int,float)) or not 0<=now-stamp<=120 or stamp<window[0] or not observed or not re.fullmatch(r'[A-Z0-9]{2,8}',observed) or not str(live.get('status','')).startswith('Flying'):return {}
    route=re.sub(r'[^A-Z0-9]','',str(live.get('route','')).upper())
    expected=s['origin']+s['destination']
    if route and route!=expected:return {}
    if observed!=_norm(call) and not (route==expected and live.get('route_confidence') in ('reported','plausible','cached')):return {}
    return dict(live,callsign=observed,status='Airborne')

def _start_acars(id,s,fields,window):
    reg=_field(fields,'registration');call=_field(fields,'callsign')
    live=_matched_live(s,fields,time.time())
    if live:call=live['callsign']
    # Do not reuse an ICAO from a stale assignment: both fields must have
    # come from the same provider response.
    h=fields.get('aircraft_hex',{});r=fields.get('registration',{})
    hx=_field(fields,'aircraft_hex') if reg and h.get('source')==r.get('source') and h.get('at')==r.get('at') else ''
    result=acars.search_trip(id,s['flight'],reg,call,*window,**({'hexcode':hx} if hx else {}))
    _sessions[id]=(reg or s['flight'],result['id'])
    return result

def tick():
    now=int(time.time())
    mapkey=_mapkey()
    with _lock,db() as c:
        keys=_keys(c)
        rows=c.execute('SELECT * FROM trips WHERE active=1').fetchall()
        c.execute('DELETE FROM attempts WHERE at<?',(now-32*86400,))
        c.execute('DELETE FROM acars_history WHERE observed<?',(now-7*86400,))
        c.execute('DELETE FROM acars_summaries WHERE expires<=?',(now,))
        c.execute("UPDATE acars_summaries SET metadata=json_set(metadata,'$.text','','$.raw_until',0) WHERE json_extract(metadata,'$.raw_until')>0 AND json_extract(metadata,'$.raw_until')<=?",(now,))
        c.execute('DELETE FROM ai_attempts WHERE at<?',(now-86400,))
        for id,session in list(_sessions.items()):
            _capture_acars(c,id)
            if not acars.peek_trip(session[1]):_sessions.pop(id,None)
        # Keep provider-derived flight data for at most seven days after the last update.
        c.execute("DELETE FROM timeline WHERE at<?",(now-7*86400,))
        for row in c.execute('SELECT id,fields FROM trips').fetchall():
            fields=json.loads(row['fields']);trim={k:v for k,v in fields.items() if now-v.get('at',0)<7*86400}
            _repair_status(trim)
            if trim!=fields:c.execute('UPDATE trips SET fields=? WHERE id=?',(json.dumps(trim),row['id']))
        tracked=[]
        for row in rows:
            id=row['id'];s=json.loads(row['spec']);fields=json.loads(row['fields'])
            if _due_date(s,now)<-2:
                c.execute('UPDATE trips SET active=0 WHERE id=?',(id,));continue
            _repair_status(fields)
            window=_acars_window(s,fields)
            reg=_field(fields,'registration')
            if reg and window and window[0]<=now<=window[1] and _status(_field(fields,'status'))[1]<5:
                tracked.append(reg)
                live=_matched_live(s,fields,now)
                if live and _status(_field(fields,'status'))[1]<4:
                    _merge(fields,{'status':'Departed'},'tracker_live',int(live['last_observed_at']))
                    c.execute('UPDATE trips SET fields=? WHERE id=?',(json.dumps(fields),id))
            if _status(_field(fields,'status'))[1] in (5,6) and window and now>window[1]+3600:continue
            for p,key in {**keys,'mapflights':mapkey,'weather':''}.items():
                if p not in PROVIDERS or p in _busy or not _eligible(s,p,now) or (p!='weather' and not key):continue
                # Avoid spending scarce fallback calls if the airport board is current
                # and the fields it can supply are already populated.
                if p in ('aviationstack','aerodatabox') and all(_field(fields,k) and now-fields[k]['at']<900 for k in ('dep_gate','belt','status','registration','dep_scheduled','arr_scheduled')):continue
                # Do not stop FlightByte when assignments first appear: gates/belts can change.
                # _poll_delay conserves requests away from the travel windows.
                if p=='mapflights':
                    if new_networks.api_budget.remaining(new_networks.MAP)>0:continue
                    scope=next((x for x in ('dep','arr') if (x=='dep' or s.get('arrival_date') or _field(fields,'arrival_date')) and not c.execute('SELECT 1 FROM state WHERE trip=? AND provider=? AND next>?',(id,p+'-'+x,now)).fetchone()),None)
                    if not scope or _usage(c,p,now)>=PROVIDERS[p][1]:continue
                    c.execute('INSERT INTO attempts VALUES(?,?)',(p,now))
                    delay=180 if _due_date(s,now)==0 else 1800
                    c.execute('INSERT OR REPLACE INTO state VALUES(?,?,?,?)',(id,p+'-'+scope,now+delay,'Checking'))
                elif p=='airlabs':
                    scope=None
                    # Prefer a due single-flight lookup during the operational window,
                    # then use the independent schedules slot on the next worker cycle.
                    delta=_due_date(s,now)
                    window=_airport_window(fields,now,s)
                    live_due=(-1<=delta<=0 or window in ('departure','arrival')) and not c.execute(
                        'SELECT 1 FROM state WHERE trip=? AND provider=? AND next>?',(id,'airlabs-flight',now)).fetchone()
                    if live_due:scope='flight'
                    if not _claim(c,id,p,s,now,fields,scope):continue
                else:
                    scope=None
                    if not _claim(c,id,p,s,now,fields):continue
                _busy.add(p)
                threading.Thread(target=_work,args=(id,s,p,key,fields,scope),daemon=True,name='tracker-'+p).start()
    flights_cache.set_tracker_registrations(tracked)
    # Flight-specific sessions remain active through overnight arrival.
    for row in rows:
        id=row['id'];s=json.loads(row['spec']);fields=json.loads(row['fields'])
        if not s['acars'] or not -2<=_due_date(s,now)<=1:continue
        window=_acars_window(s,fields)
        if not window or not window[0]<=now<=window[1]+36*3600:continue
        try:
            with _lock:
                if 'acars_since' not in s:
                    s['acars_since']=now
                    with db() as c:c.execute('UPDATE trips SET spec=? WHERE id=?',(json.dumps(s),id))
                _start_acars(id,s,fields,window)
        except (ValueError,OSError):pass

def deliver():
    with _lock,db() as c:
        now=time.time()
        c.execute("UPDATE timeline SET delivery='expired' WHERE delivery='pending' AND at<?",(now-PUSH_MAX_AGE,))
        c.execute("UPDATE timeline SET delivery='suppressed' WHERE delivery='pending' AND field NOT IN ("+','.join('?' for _ in PUSH_FIELDS)+")",tuple(PUSH_FIELDS))
        row=c.execute("SELECT t.*,s.spec,s.active,s.fields FROM timeline t JOIN trips s ON t.trip=s.id WHERE delivery='pending' ORDER BY t.id LIMIT 1").fetchone()
        if not row:return
        spec=json.loads(row['spec'])
        # Claim before send to avoid repeated notifications on restart.
        c.execute("UPDATE timeline SET delivery='sending' WHERE id=?",(row['id'],))
    state='skipped'
    fields=json.loads(row['fields']);_repair_status(fields)
    if row['active'] and _assignment_push(spec,fields,row['field'],time.time()) and _field(fields,row['field'])==row['value']:
        try:
            with alerts._lock,alerts.connect() as c:cfg,token=alerts.notifier(c)
            if cfg['topic']:
                headers={'Title':spec['flight']+' - '+LABELS[row['field']],'Priority':'3','Cache':'yes','Content-Type':'text/plain'}
                if token:headers['Authorization']='Bearer '+token
                body=(LABELS[row['field']]+': '+row['value']+' ('+PROVIDERS[row['source']][0]+')').encode()
                with _open(Request(cfg['server']+'/'+cfg['topic'],data=body,headers=headers,method='POST')) as response:
                    state='sent' if 200<=response.status<300 else 'failed'
            else:state='ntfy not configured'
        except (ValueError,OSError,KeyError):state='failed'
    with _lock,db() as c:c.execute('UPDATE timeline SET delivery=? WHERE id=?',(state,row['id']))
def snapshot():
    now=int(time.time())
    with _lock,db() as c:
        result=[]
        for row in c.execute('SELECT * FROM trips ORDER BY active DESC').fetchall():
            s=json.loads(row['spec']);fields=json.loads(row['fields']);id=row['id']
            _repair_status(fields)
            item={**s,'id':id,'active':bool(row['active']),'fields':fields,'sources':[dict(x) for x in c.execute('SELECT provider,note,next FROM state WHERE trip=?',(id,))],
                  'events':[dict(x) for x in c.execute('SELECT field,value,source,at,delivery FROM timeline WHERE trip=? ORDER BY id DESC LIMIT 25',(id,))]}
            item['departure_epoch']=_acars_instant(fields,('dep_window_scheduled','dep_scheduled','dep_window_estimated','dep_est'),s['origin'])
            item['acars_notify']=s.get('acars_notify',True)
            live=_matched_live(s,fields,now) if row['active'] else {}
            if live:item['live']={k:live.get(k) for k in ('status','source','hex','last_observed_at','callsign')}
            session=_sessions.get(id)
            if s['acars']:
                window=_acars_window(s,fields)
                item['acars_status']='Awaiting scheduled flight times' if not window else 'Waiting for departure window' if now<window[0] else 'Recheck ACARS to search the flight history' if now>window[1] else 'Waiting for ACARS provider worker'
                if session:
                    try:
                        messages=acars.read(session[1])
                        item['messages']=messages['messages'][:500];item['acars_sources']=messages['providers']
                        ident=messages.get('identity',{})
                        item['acars_status']='Searching '+messages['query']+(' / '+ident['hex'].upper() if ident.get('hex') else ' · resolving ICAO')+' · '+str(len(messages['messages']))+' live matches'
                    except ValueError:pass
                item['messages']=_saved_acars(c,id,item.get('messages',[]))
                _attach_summaries(c,id,item['messages'])
                counts={r['delivery']:r['n'] for r in c.execute('SELECT delivery,count(*) AS n FROM acars_summaries WHERE trip=? GROUP BY delivery',(id,))}
                item['acars_delivery']=counts
                item['acars_ai_status']=_ai_config(c).get('status','Not tested')
                item['acars_ai_key_set']=bool(_keys(c).get('groq'))
            result.append(item)
        existing=[dict(x) for x in result]
    # No network request when opening tracker: use the existing log cache.
    rows=flights_log._CACHE.get('rows') or []
    return {'trips':sorted(result,key=lambda x:(not x['active'],x['date'])),'suggestions':suggestions(rows,existing),'checked_at':now}
def start():
    global _started
    if _started:return
    _started=True
    def run():
        while True:
            try:tick();deliver()
            except Exception as e:print('Tracker refresh failed: '+type(e).__name__,flush=True)
            time.sleep(5)
    with _lock,db() as c:
        # A process interruption during delivery has unknown outcome; do not resend.
        c.execute("UPDATE acars_summaries SET delivery='unknown' WHERE delivery='sending'")
    threading.Thread(target=run,daemon=True,name='airspace-tracker').start()
    def ai_run():
        while True:
            try:_summarize_pending();_deliver_acars()
            except Exception as e:print('Tracker summary worker failed: '+type(e).__name__,flush=True)
            time.sleep(1)
    threading.Thread(target=ai_run,daemon=True,name='airspace-tracker-ai').start()
