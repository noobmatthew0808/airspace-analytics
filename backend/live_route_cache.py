"""Persistent, bounded live route warmup. Never writes to Aerodrome."""
from contextlib import closing
from pathlib import Path
from threading import Thread, Lock
import re
import sqlite3
import time

from . import data, live_details

PATH = Path(__file__).resolve().parents[1] / '.airspace-state' / 'live-routes.sqlite3'
TTL = 6 * 3600
MISS_TTL = 15 * 60
ROUTE = re.compile(r'^[A-Z]{3} – [A-Z]{3}$')
CALL = re.compile(r'^[A-Z]{3}[0-9][A-Z0-9]{0,4}$')
_start_lock = Lock()
_started = False
_attempted = {}

def connect(path):
    db = sqlite3.connect(path, timeout=1)
    db.execute('PRAGMA busy_timeout=1000')
    return db

def initialize(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(path)) as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('CREATE TABLE IF NOT EXISTS routes (hex TEXT NOT NULL, callsign TEXT NOT NULL, route TEXT NOT NULL, resolved REAL NOT NULL, PRIMARY KEY(hex,callsign))')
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
                row = db.execute('SELECT route,resolved FROM routes WHERE hex=? AND callsign=?',(hexcode,call)).fetchone()
                if row and now-(row[1]) < (TTL if row[0] else MISS_TTL) and (row[0] or include_misses):
                    out[(hexcode,call)] = row[0]
            return out
    except (OSError,sqlite3.Error):
        return {}

def save(rows, path=None, now=None):
    path = PATH if path is None else path
    now = time.time() if now is None else now
    if not rows:return
    with closing(connect(path)) as db:
        db.executemany('INSERT INTO routes VALUES (?,?,?,?) ON CONFLICT(hex,callsign) DO UPDATE SET route=excluded.route,resolved=excluded.resolved',
                       [(h,c,r,now) for (h,c),r in rows.items() if not r or ROUTE.fullmatch(r)])
        db.execute('DELETE FROM routes WHERE resolved < ?',(now-7*86400,))
        db.commit()

def cached(query):
    items=live_details.parse_items(query.get('items',''))
    rows=read(items)
    return {'aircraft':{h:{'callsign':c,'route':r} for (h,c),r in rows.items()}}

def warm_once(path=None):
    path = PATH if path is None else path
    feed=live_details._readsb()
    current={}
    for p in feed.get('aircraft',[]):
        if not isinstance(p,dict):continue
        h=str(p.get('hex','')).upper()
        c=str(p.get('flight','')).strip().upper()
        if not live_details._HEX.fullmatch(h) or not CALL.fullmatch(c):continue
        try:
            if float(p.get('seen',0))>30:continue
        except (TypeError,ValueError):continue
        current[h]=p
    items=[(h,str(p['flight']).strip().upper()) for h,p in current.items()]
    known=read(items,path=path,include_misses=True)
    now=time.monotonic()
    for k in list(_attempted):
        if now-_attempted[k]>=120:del _attempted[k]
    pending=[k for k in items if k not in known and k not in _attempted][:40]
    for k in pending:_attempted[k]=now
    if not pending:return 0
    # Existing Aerodrome DB remains read-only. Only resolve genuinely missing callsigns.
    local={}
    try:
        with closing(data.connection()) as db:
            calls=list(dict.fromkeys(c for _,c in pending))
            for row in db.execute('SELECT callsign,origin_icao,dest_icao FROM route_cache WHERE callsign IN ('+','.join('?' for _ in calls)+')',calls):
                route=live_details._route(row['origin_icao'],row['dest_icao'])
                if route:local[str(row['callsign']).upper()]=route
    except (OSError,sqlite3.Error,ValueError):
        pass
    missing=[k for k in pending if k[1] not in local]
    online=live_details._batch_tar_routes(missing,current) if missing else {}
    resolved={}
    slow=0
    for h,c in pending:
        route=local.get(c) or online.get(c)
        if not route and slow<2:
            slow+=1
            route=live_details._lookup_from_aerodrome(c)
        if route and ROUTE.fullmatch(route):
            resolved[(h,c)]=route
        # Do not persist transient busy/network misses for 15 minutes.
        # Existing resolver caches negative results and applies backoff itself.
    save(resolved,path=path)
    return len(resolved)

def _loop():
    while True:
        try:
            initialize(PATH)
            warm_once()
        except Exception as exc:
            print('[route warmup] '+str(exc)[:160],flush=True)
        time.sleep(30)

def start():
    global _started
    with _start_lock:
        if _started:return
        _started=True
        Thread(target=_loop,name='live-route-warmup',daemon=True).start()
