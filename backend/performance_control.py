"""Daily controls for the existing adsb-cpu-latency.service."""
from datetime import datetime, time as clock_time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import json, os, subprocess, threading, time, uuid

STATE=Path(__file__).resolve().parents[1]/'.airspace-state'/'performance-schedule.json'
ZONE=ZoneInfo('Europe/London')
REQUEST=STATE.parent/'performance-request'
RESULT=Path('/run/airspace-performance-control/result.json')
_lock=threading.RLock()
_started=False
_config={'enabled':True,'quiet_start':'23:00','maximum_start':'02:00'}
_active=None
_error=None
_manual_until=None

def _valid_time(value):
    if not isinstance(value,str) or len(value)!=5 or value[2]!=':': raise ValueError('Times must use HH:MM')
    try: clock_time.fromisoformat(value)
    except ValueError: raise ValueError('Times must use HH:MM') from None
    return value

def _validate(config):
    if config['quiet_start']==config['maximum_start']: raise ValueError('The two schedule times must be different')

def _read():
    global _config
    try:
        d=json.loads(STATE.read_text())
        c={'enabled':d['enabled'],'quiet_start':_valid_time(d['quiet_start']),'maximum_start':_valid_time(d['maximum_start'])}
        if type(c['enabled']) is not bool: raise ValueError()
        _validate(c); _config=c
    except (OSError,ValueError,KeyError,TypeError): pass

def _write():
    STATE.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    tmp=STATE.with_suffix('.tmp'); tmp.write_text(json.dumps(_config,separators=(',',':')))
    tmp.chmod(0o600); tmp.replace(STATE)

def _scheduled_mode(now=None):
    now=now or datetime.now(ZONE)
    if not _config['enabled']: return None
    q=clock_time.fromisoformat(_config['quiet_start']); m=clock_time.fromisoformat(_config['maximum_start'])
    t=now.timetz().replace(tzinfo=None)
    if q>m: return 'silent' if t>=q or t<m else 'maximum'
    return 'silent' if q<=t<m else 'maximum'

def _next_switch(now=None):
    now=now or datetime.now(ZONE)
    if not _config['enabled']: return None
    times=(clock_time.fromisoformat(_config['quiet_start']),clock_time.fromisoformat(_config['maximum_start']))
    candidates=[datetime.combine(day,t,ZONE) for day in (now.date(),now.date()+timedelta(days=1)) for t in times]
    return min(x for x in candidates if x>now)

def _seconds_until_maximum(now=None):
    now=now or datetime.now(ZONE)
    target=clock_time.fromisoformat(_config['maximum_start'])
    nxt=datetime.combine(now.date(),target,ZONE)
    if nxt<=now: nxt+=timedelta(days=1)
    return max(1,int((nxt-now).total_seconds()))

def _helpers_current():
    """Confirm root-owned copies match the reviewed project helper scripts."""
    root=Path(__file__).resolve().parents[1]
    pairs=((root/'scripts/performance-control.sh',Path('/usr/local/sbin/airspace-performance-control')),
           (root/'scripts/performance-control-request.sh',Path('/usr/local/sbin/airspace-performance-control-request')))
    try:
        return all(source.is_file() and installed.is_file() and source.read_bytes()==installed.read_bytes()
                   for source,installed in pairs)
    except OSError:
        return False

def _apply(mode, delay_seconds=None):
    global _active,_error
    if not _helpers_current():
        raise RuntimeError('The root-owned performance helper needs updating. Run the Airspace Analytics installer once.')
    if mode=='silent':
        if not isinstance(delay_seconds,int) or not 1<=delay_seconds<=86400: raise ValueError('Invalid cooldown duration')
    else: delay_seconds=0
    request_id=uuid.uuid4().hex
    tmp=REQUEST.with_suffix('.tmp')
    tmp.write_text(mode+'\n'+str(delay_seconds)+'\n'+request_id+'\n')
    tmp.replace(REQUEST)
    deadline=time.monotonic()+18
    while time.monotonic()<deadline:
        try:
            result=json.loads(RESULT.read_text())
            if result.get('request_id')==request_id:
                if not result.get('ok'): raise RuntimeError(result.get('error','Performance helper failed')[:220])
                _active=mode; _error=None
                return
        except (OSError,ValueError):
            pass
        time.sleep(.2)
    raise RuntimeError('Timed out waiting for the system performance controller')

def _worker():
    global _manual_until
    last_minute=None
    while True:
        try:
            with _lock:
                now=datetime.now(ZONE)
                if _manual_until and now>=_manual_until: _manual_until=None
                minute=now.strftime('%Y-%m-%d %H:%M')
                if minute!=last_minute:
                    target=_scheduled_mode(now)
                    if target and _manual_until is None and target!=_active:
                        if not _helpers_current():
                            _error='The root-owned performance helper needs updating. Run the Airspace Analytics installer once.'
                        else:
                            _apply(target,_seconds_until_maximum(now) if target=='silent' else None)
                    last_minute=minute
        except Exception as exc:
            global _error
            _error=str(exc)[:220]
        time.sleep(10)

def start():
    global _started
    with _lock:
        if _started: return
        _read(); _started=True
    threading.Thread(target=_worker,name='performance-scheduler',daemon=True).start()

def _service_active():
    try:
        r=subprocess.run(['/usr/bin/systemctl','is-active','adsb-cpu-latency.service'],capture_output=True,text=True,timeout=2)
        return r.returncode==0 and r.stdout.strip()=='active'
    except (OSError,subprocess.SubprocessError): return False

def snapshot():
    with _lock:
        now=datetime.now(ZONE); nxt=_next_switch(now)
        return {'schedule':dict(_config),'active_mode':_active,'scheduled_mode':_scheduled_mode(now),
                'next_switch':nxt.strftime('%H:%M %Z') if nxt else None,
                'latency_service_active':_service_active(),'helper_ready':_helpers_current(),'error':_error}

def update(payload):
    global _manual_until, _config
    if set(payload)=={'mode'}:
        mode=payload['mode']
        if mode not in ('silent','maximum'): raise ValueError('Choose silent or maximum')
        with _lock:
            _apply(mode,_seconds_until_maximum() if mode=='silent' and _config['enabled'] else (7200 if mode=='silent' else None))
            _manual_until=_next_switch() if _config['enabled'] else None
            return snapshot()
    if set(payload)=={'schedule'} and isinstance(payload['schedule'],dict):
        s=payload['schedule']
        if set(s)!={'enabled','quiet_start','maximum_start'} or type(s['enabled']) is not bool: raise ValueError('Invalid schedule')
        c={'enabled':s['enabled'],'quiet_start':_valid_time(s['quiet_start']),'maximum_start':_valid_time(s['maximum_start'])}
        _validate(c)
        with _lock:
            old=_config; _config=c
            try:
                _write(); _manual_until=None
                target=_scheduled_mode()
                if target: _apply(target,_seconds_until_maximum() if target=='silent' else None)
            except Exception:
                _config=old
                raise
            return snapshot()
    raise ValueError('Choose a mode or provide a schedule')
