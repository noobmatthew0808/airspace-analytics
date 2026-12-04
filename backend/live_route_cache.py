"""Continuously detect local aircraft and resolve routes independently of viewers."""
from contextlib import closing
from pathlib import Path
from threading import Thread, Lock, Event
import math
import re
import sqlite3
import time

from . import data, live_details, contact_tracks

PATH = Path(__file__).resolve().parents[1] / '.airspace-state' / 'live-routes.sqlite3'
TTL = 30 * 60  # after LAST reception, not after lookup
MISS_TTL = 60
SCAN_SECONDS = 2
RETRY_SECONDS = 15
ROUTE = re.compile(r'^[A-Z]{3} – [A-Z]{3}$')
CALL = re.compile(r'^[A-Z]{3}[0-9][A-Z0-9]{0,4}$')
_start_lock = Lock()
_snapshot_lock = Lock()
_wake = Event()
_started = False
_attempted = {}
_fallback_attempted = {}
_current = {}
_status = {'last_scan': None, 'last_lookup': None, 'receiver_ok': False, 'error': None}

def connect(path):
    db = sqlite3.connect(path, timeout=1)
    db.execute('PRAGMA busy_timeout=1000')
    return db

def initialize(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('CREATE TABLE IF NOT EXISTS routes (hex TEXT NOT NULL, callsign TEXT NOT NULL, route TEXT NOT NULL, resolved REAL NOT NULL, last_seen REAL NOT NULL, PRIMARY KEY(hex,callsign))')
        if 'last_seen' not in {row[1] for row in db.execute('PRAGMA table_info(routes)')}:
            db.execute('ALTER TABLE routes ADD COLUMN last_seen REAL NOT NULL DEFAULT 0')
            db.execute('UPDATE routes SET last_seen=resolved')
        contact_tracks.initialize(db)
        db.commit()

def read(items, path=None, now=None, include_misses=False):
    path = PATH if path is None else path
    now = time.time() if now is None else now
    if not path.is_file() or not items:
        return {}
    try:
        with closing(connect(path)) as db:
            out = {}
            for hexcode, call in items:
                row = db.execute('SELECT route,resolved,last_seen FROM routes WHERE hex=? AND callsign=?',(hexcode,call)).fetchone()
                if row and now-row[2] < (TTL if row[0] else MISS_TTL) and (row[0] or include_misses):
                    out[(hexcode,call)] = row[0]
            return out
    except (OSError,sqlite3.Error):
        return {}

def save(rows, path=None, now=None, sightings=None):
    path = PATH if path is None else path
    now = time.time() if now is None else now
    if not rows:return
    entries=[]
    for (h,c),r in rows.items():
        if not r or not ROUTE.fullmatch(r):continue
        seen=now if sightings is None else sightings.get((h,c),now)
        entries.append((h,c,r,now,seen))
    if not entries:return
    with closing(connect(path)) as db:
        db.executemany('INSERT INTO routes(hex,callsign,route,resolved,last_seen) VALUES (?,?,?,?,?) '
                       'ON CONFLICT(hex,callsign) DO UPDATE SET route=excluded.route,resolved=excluded.resolved,last_seen=MAX(routes.last_seen,excluded.last_seen)',entries)
        db.commit()

def observations(feed, now=None):
    now=time.time() if now is None else now
    current={}
    stamp=feed.get('now',now)
    if not isinstance(stamp,(int,float)) or not math.isfinite(stamp) or abs(now-stamp)>30:return current
    for p in feed.get('aircraft',[]):
        if not isinstance(p,dict):continue
        h=str(p.get('hex','')).upper()
        c=str(p.get('flight','')).strip().upper()
        if not live_details._HEX.fullmatch(h) or not CALL.fullmatch(c):continue
        try:
            age=float(p.get('seen',0))
            if not math.isfinite(age) or not 0<=age<=30:continue
        except (TypeError,ValueError):continue
        current[(h,c)]=(p,min(now,stamp)-age)
    return current

def touch(current,path=None,now=None):
    """Extend a valid route only for the same observed hex+callsign.
    A route already expired during an outage is never resurrected by touch."""
    path=PATH if path is None else path
    now=time.time() if now is None else now
    with closing(connect(path)) as db:
        db.executemany('UPDATE routes SET last_seen=? WHERE hex=? AND callsign=? AND route<>? AND last_seen>? AND last_seen<?',
                       [(seen,h,c,'',now-TTL,seen-5) for (h,c),(_,seen) in current.items()])
        db.execute('DELETE FROM routes WHERE last_seen<=?',(now-TTL,))
        db.commit()

def remember_live(rows,feed):
    """Also retain routes found by existing on-demand lookup, if truly live."""
    if not PATH.is_file():return
    now=time.time()
    current=observations(feed,now)
    matched={k:r for k,r in rows.items() if k in current and r}
    try:save(matched,now=now,sightings={k:v[1] for k,v in current.items()})
    except (OSError,sqlite3.Error):pass

def cached(query):
    items=live_details.parse_items(query.get('items',''))
    if query.get('active')=='1' or query.get('status')=='1':
        with _snapshot_lock:
            active=list(_current)
            status=dict(_status)
        if query.get('active')=='1' and not items:items=active
    rows=read(items)
    from . import reference_sources
    display=dict(rows)
    for h,c in items:
        if (h,c) not in display:
            candidate=reference_sources.route(c)
            if candidate:display[(h,c)]=candidate
    result={'aircraft':{h:{'callsign':c,'route':r} for (h,c),r in display.items()}}
    if query.get('status')=='1':
        known=read(active)
        total=0
        try:
            if PATH.is_file():
                with closing(connect(PATH)) as db:
                    total=db.execute('SELECT COUNT(*) FROM routes WHERE route<>? AND last_seen>?',('',time.time()-TTL)).fetchone()[0]
        except (OSError,sqlite3.Error):pass
        result['status']={**status,'worker_started':_started,'active_aircraft':len(active),'active_with_route':len(known),'cached_routes':total,'scan_seconds':SCAN_SECONDS,'retention_seconds':TTL}
    return result

def resolve(current,path=None):
    path=PATH if path is None else path
    items=list(current)
    known=read(items,path=path)
    now=time.monotonic()
    for attempts in (_attempted,_fallback_attempted):
        for k in list(attempts):
            if k not in current or now-attempts[k]>=600:del attempts[k]
    # Brand-new callsigns first, then the oldest attempted unresolved aircraft.
    pending=sorted((k for k in items if k not in known and now-_attempted.get(k,float('-inf'))>=RETRY_SECONDS),
                   key=lambda k:_attempted.get(k,float('-inf')))[:40]
    if not pending:return 0
    for k in pending:_attempted[k]=now
    local={}
    try:
        with closing(data.connection()) as db:
            calls=list(dict.fromkeys(c for _,c in pending))
            for row in db.execute('SELECT callsign,origin_icao,dest_icao FROM route_cache WHERE callsign IN ('+','.join('?' for _ in calls)+')',calls):
                route=live_details._route(row['origin_icao'],row['dest_icao'])
                if route:local[str(row['callsign']).upper()]=route
    except (OSError,sqlite3.Error,ValueError,data.DataError):
        pass
    sightings={k:v[1] for k,v in current.items()}
    # Persist local hits before doing any network work.
    resolved={k:local[k[1]] for k in pending if k[1] in local}
    save(resolved,path=path,sightings=sightings)
    missing=[k for k in pending if k not in resolved]
    online=live_details._batch_tar_routes(missing,{h:p for (h,c),(p,_) in current.items()}) if missing else {}
    hits={k:online[k[1]] for k in missing if online.get(k[1]) and ROUTE.fullmatch(online[k[1]])}
    save(hits,path=path,sightings=sightings)
    resolved.update(hits)
    # Rotate the slower fallback fairly instead of retrying the first two aircraft forever.
    fallback=sorted((k for k in missing if k not in hits and now-_fallback_attempted.get(k,float('-inf'))>=60),
                    key=lambda k:_fallback_attempted.get(k,float('-inf')))[:2]
    for h,c in fallback:
        _fallback_attempted[(h,c)]=now
        route=live_details._lookup_from_aerodrome(c)
        if route and ROUTE.fullmatch(route):
            save({(h,c):route},path=path,sightings=sightings)
            resolved[(h,c)]=route
    return len(resolved)

def warm_once(path=None):
    """Deterministic single cycle for tests and diagnostics."""
    path=PATH if path is None else path
    current=observations(live_details._readsb())
    touch(current,path=path)
    return resolve(current,path=path)

def _scan_loop():
    global _current
    while True:
        try:
            initialize(PATH) if not PATH.is_file() else None
            feed=live_details._readsb()
            current=observations(feed)
            touch(current)
            try:
                with closing(connect(PATH)) as db:
                    contact_tracks.capture(db,feed)
                    db.commit()
            except (OSError,sqlite3.Error) as exc:
                print('[contact tracks] '+str(exc)[:160],flush=True)
            with _snapshot_lock:
                _current=current
                _status.update(last_scan=time.time(),receiver_ok=live_details._valid_aircraft_snapshot(feed),error=None)
            _wake.set()
        except Exception as exc:
            with _snapshot_lock:_status.update(receiver_ok=False,error=str(exc)[:160])
            print('[route scan] '+str(exc)[:160],flush=True)
        time.sleep(SCAN_SECONDS)

def _lookup_loop():
    while True:
        _wake.wait(timeout=SCAN_SECONDS)
        _wake.clear()
        try:
            with _snapshot_lock:current=dict(_current)
            if current:
                resolve(current)
                with _snapshot_lock:_status['last_lookup']=time.time()
        except Exception as exc:
            print('[route lookup] '+str(exc)[:160],flush=True)
            with _snapshot_lock:_status['error']=str(exc)[:160]

def start():
    global _started
    with _start_lock:
        if _started:return
        # Migrate an existing cache before any worker accesses it.
        try:initialize(PATH)
        except (OSError,sqlite3.Error) as exc:
            print('[route cache init] '+str(exc)[:160],flush=True)
            return
        _started=True
        Thread(target=_scan_loop,name='live-route-scan',daemon=True).start()
        Thread(target=_lookup_loop,name='live-route-lookup',daemon=True).start()
