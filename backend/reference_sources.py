"""Private local aircraft references; user confirms personal retention permission.
No changes to receiver, Aerodrome or the verified live-route cache.
"""
import csv
import gzip
import io
import json
import os
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from threading import Thread, Lock
from urllib.request import Request, urlopen
from urllib.error import HTTPError

STATE=Path(__file__).resolve().parents[1]/'.airspace-state'
TAR=STATE/'tar1090-reference.sqlite3'
ADS=STATE/'adsbdb-reference.sqlite3'
TAR_BASE='https://raw.githubusercontent.com/wiedehopf/tar1090-db/csv/'
API='https://api.adsbdb.com/v0/'
HEX=re.compile(r'^[0-9A-F]{6}$')
REG=re.compile(r'^[A-Z0-9-]{2,16}$')
CALL=re.compile(r'^[A-Z]{3}[0-9][A-Z0-9]{0,4}$')
_started=False
_lock=Lock()
_health={'tar1090_error':'','adsbdb_error':'','tar1090_updated':None,'adsbdb_updated':None}
_retry_after=0

def clean(v):
    if not isinstance(v,(str,int)) or isinstance(v,bool):return ''
    s=str(v).strip()
    return s[:180] if s.lower() not in ('','none','null','unknown','n/a','-','?') else ''

def request(url,limit,timeout=15):
    with urlopen(Request(url,headers={'User-Agent':'AirspaceAnalytics personal reference cache'}),timeout=timeout) as r:
        raw=r.read(limit+1)
    if len(raw)>limit:raise ValueError('Reference response too large')
    return raw

def tar_import(stream,path):
    """Upstream toJson.py: hex;reg;type;flags;description;year;ownop;"""
    count=0
    with closing(sqlite3.connect(path)) as db:
        db.execute('CREATE TABLE aircraft(hex TEXT PRIMARY KEY,reg TEXT,fields TEXT,raw TEXT) WITHOUT ROWID')
        batch=[]
        for row in csv.reader(stream,delimiter=';',escapechar=chr(92),quoting=csv.QUOTE_NONE):
            if len(row)!=8 or row[-1]:continue
            h,r,t,flags,desc,year,owner,_=map(clean,row)
            h=h.upper();r=r.upper()
            if not HEX.fullmatch(h) or not REG.fullmatch(r):continue
            item={'registration':r}
            for k,v in [('aircraft_type',t),('aircraft_type_desc',desc),('registered_owner',owner)]:
                if v:item[k]=v
            if re.fullmatch(r'[12][0-9]{3}',year) and 1900<=int(year)<=time.gmtime().tm_year:item['built']=year
            if flags.startswith('1'):item['is_military']=True
            batch.append((h,r,json.dumps(item),json.dumps(row)));count+=1
            if len(batch)>=2000:
                db.executemany('INSERT OR REPLACE INTO aircraft VALUES(?,?,?,?)',batch);batch=[]
        if batch:db.executemany('INSERT OR REPLACE INTO aircraft VALUES(?,?,?,?)',batch)
        db.commit()
    return count

def tar_lookup(h,reg='',path=None):
    path=TAR if path is None else path
    if not path.is_file() or not HEX.fullmatch(h.upper()):return {}
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=.2)) as db:
            row=db.execute('SELECT reg,fields FROM aircraft WHERE hex=?',(h.upper(),)).fetchone()
            return json.loads(row[1]) if row and (not reg or row[0]==reg.upper()) else {}
    except (OSError,ValueError,sqlite3.Error):return {}

def refresh_tar():
    TAR.parent.mkdir(parents=True,exist_ok=True)
    version=request(TAR_BASE+'version',128).decode().strip()
    if not re.fullmatch(r'[0-9]+[.][0-9]+[.][0-9]+',version):raise ValueError('Invalid tar1090 snapshot version')
    marker=TAR.with_suffix('.version')
    if TAR.is_file() and marker.is_file() and marker.read_text()==version:return
    tmp=TAR.with_suffix('.part')
    try:
        tmp.unlink(missing_ok=True)
        compressed=request(TAR_BASE+'aircraft.csv.gz',25_000_000,60)
        with gzip.GzipFile(fileobj=io.BytesIO(compressed)) as gz:
            # Bound uncompressed size before parsing.
            raw=gz.read(200_000_001)
        if len(raw)>200_000_000:raise ValueError('Snapshot too large')
        count=tar_import(io.StringIO(raw.decode('utf-8',errors='replace')),tmp)
        if count<1000:raise ValueError('Incomplete tar1090 snapshot')
        os.replace(tmp,TAR);marker.write_text(version)
        _health.update(tar1090_updated=time.time(),tar1090_error='')
    finally:tmp.unlink(missing_ok=True)

def connect(path=None):
    path=ADS if path is None else path
    db=sqlite3.connect(path,timeout=1)
    db.execute('CREATE TABLE IF NOT EXISTS records(kind TEXT,key TEXT,identity TEXT,raw TEXT,fields TEXT,fetched REAL,PRIMARY KEY(kind,key,identity,fetched))')
    db.execute('CREATE INDEX IF NOT EXISTS reference_latest ON records(kind,key,fetched DESC)')
    db.execute('CREATE TABLE IF NOT EXISTS attempts(kind TEXT,key TEXT,identity TEXT,retry REAL,PRIMARY KEY(kind,key,identity))')
    db.commit()
    return db

def parse_aircraft(payload,h,reg=''):
    response=payload.get('response') if isinstance(payload,dict) else None
    a=response.get('aircraft') if isinstance(response,dict) else None
    if not isinstance(a,dict) or clean(a.get('mode_s')).upper()!=h.upper():return {}
    r=clean(a.get('registration')).upper()
    if not REG.fullmatch(r) or (reg and r!=reg.upper()):return {}
    out={'registration':r}
    for dest,key in [('aircraft_type','icao_type'),('aircraft_type_desc','type'),('manufacturer','manufacturer'),('registered_owner','registered_owner'),('country','registered_owner_country_name'),('operator_icao','registered_owner_operator_flag_code'),('adsbdb_photo_url','url_photo'),('adsbdb_photo_thumbnail','url_photo_thumbnail')]:
        v=clean(a.get(key))
        if v and (not dest.startswith('adsbdb_photo') or v.startswith('https://')):out[dest]=v
    return out

def parse_route(payload,call):
    from .live_details import _route
    response=payload.get('response') if isinstance(payload,dict) else None
    a=response.get('flightroute') if isinstance(response,dict) else None
    if not isinstance(a,dict) or call not in (clean(a.get('callsign')).upper(),clean(a.get('callsign_icao')).upper(),clean(a.get('callsign_iata')).upper()):return {}
    origin=a.get('origin');dest=a.get('destination')
    if not isinstance(origin,dict) or not isinstance(dest,dict):return {}
    route=_route(origin.get('iata_code') or origin.get('icao_code'),dest.get('iata_code') or dest.get('icao_code'))
    return {'route':route} if route else {}

def save(db,kind,key,identity,payload,fields,now):
    if fields:
        db.execute('INSERT OR IGNORE INTO records VALUES(?,?,?,?,?,?)',(kind,key,identity,json.dumps(payload),json.dumps(fields),now))
    retry=now+( (30*86400 if kind=='aircraft' else 6*3600) if fields else 3600 )
    db.execute('INSERT OR REPLACE INTO attempts VALUES(?,?,?,?)',(kind,key,identity,retry))
    db.commit()

def lookup(kind,key,identity='',path=None,now=None):
    path=ADS if path is None else path
    if not path.is_file():return {}
    now=time.time() if now is None else now
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=.2)) as db:
            row=db.execute('SELECT identity,fields,fetched FROM records WHERE kind=? AND key=? ORDER BY fetched DESC LIMIT 1',(kind,key.upper())).fetchone()
            if not row or (identity and row[0]!=identity.upper()) or (kind=='route' and now-row[2]>6*3600):return {}
            return json.loads(row[1])
    except (OSError,ValueError,sqlite3.Error):return {}

def enrich(h,reg=''):
    item=tar_lookup(h,reg)
    reg=reg or item.get('registration','')
    for k,v in lookup('aircraft',h,reg).items():
        if not item.get(k):item[k]=v
    return item

def route(call):
    r=lookup('route',call).get('route','')
    # Static scheduled route is not position-verified. Preserve uncertainty.
    return '?? '+r if r else ''

def adsb_once():
    global _retry_after
    from . import live_details, live_route_cache
    now=time.time()
    if now<_retry_after:return
    feed=live_details._readsb()
    stamp=feed.get('now',0)
    if not isinstance(stamp,(int,float)) or abs(now-stamp)>30:return
    candidates=[]
    for a in feed.get('aircraft',[]):
        if not isinstance(a,dict):continue
        h=clean(a.get('hex')).upper();reg=clean(a.get('r')).upper();c=clean(a.get('flight')).upper()
        try:
            if not 0<=float(a.get('seen',999))<=30:continue
        except (TypeError,ValueError):continue
        if not HEX.fullmatch(h):continue
        if not REG.fullmatch(reg):reg=tar_lookup(h).get('registration','')
        candidates.append(('aircraft',h,reg))
        if CALL.fullmatch(c) and not live_route_cache.read([(h,c)]):candidates.append(('route',c,''))
    ADS.parent.mkdir(parents=True,exist_ok=True)
    with closing(connect()) as db:
        count=0
        for kind,key,identity in dict.fromkeys(candidates):
            retry=db.execute('SELECT retry FROM attempts WHERE kind=? AND key=? AND identity=?',(kind,key,identity)).fetchone()
            if retry and retry[0]>now:continue
            if count>=8:break
            try:
                payload=json.loads(request(API+('aircraft/' if kind=='aircraft' else 'callsign/')+key,1_000_000,8))
            except HTTPError as e:
                if e.code==404:payload={}
                else:
                    _retry_after=time.time()+(600 if e.code==429 else 120)
                    _health['adsbdb_error']='HTTP '+str(e.code);return
            except (OSError,ValueError):
                _retry_after=time.time()+120;_health['adsbdb_error']='API unavailable';return
            fields=parse_aircraft(payload,key,identity) if kind=='aircraft' else parse_route(payload,key)
            save(db,kind,key,fields.get('registration',identity) if kind=='aircraft' else '',payload,fields,time.time())
            # If receiver lacks a registration, remember the attempt under the original empty key too.
            if kind=='aircraft' and fields.get('registration',identity)!=identity:
                db.execute('INSERT OR REPLACE INTO attempts VALUES(?,?,?,?)',(kind,key,identity,time.time()+30*86400));db.commit()
            count+=1;_health.update(adsbdb_updated=time.time(),adsbdb_error='')
            time.sleep(1.1)

def status():
    result=dict(_health)
    for key,path,sql in [('tar1090_aircraft',TAR,'SELECT count(*) FROM aircraft'),('adsbdb_aircraft',ADS,"SELECT count(DISTINCT key) FROM records WHERE kind='aircraft'"),('adsbdb_routes',ADS,"SELECT count(DISTINCT key) FROM records WHERE kind='route'")]:
        result[key]=0
        try:
            if path.is_file():
                with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=.2)) as db:result[key]=db.execute(sql).fetchone()[0]
        except (OSError,sqlite3.Error):pass
    return result

def _loop(fn,key,delay):
    while True:
        try:fn()
        except Exception as exc:_health[key]=str(exc)[:150]
        time.sleep(delay)

def start():
    global _started
    with _lock:
        if _started:return
        _started=True
        Thread(target=_loop,args=(refresh_tar,'tar1090_error',86400),daemon=True,name='tar1090-reference').start()
        Thread(target=_loop,args=(adsb_once,'adsbdb_error',15),daemon=True,name='adsbdb-reference').start()
