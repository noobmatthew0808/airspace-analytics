"""Opt-in SkyLink reference data cache; no route or live-position queries."""
import json
import os
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from threading import Thread
from urllib.request import Request, urlopen
from urllib.error import HTTPError

STATE=Path(__file__).resolve().parents[1]/'.airspace-state'
DB=STATE/'skylink-cache.sqlite3'
KEY=STATE/'skylink.key'
TTL=86400
MONTH_LIMIT=900
DAY_LIMIT=30
HEX=re.compile(r'^[a-f0-9]{6}$')
REG=re.compile(r'^[A-Z0-9-]{2,16}$')
_started=False
def connect(path=None):
    db=sqlite3.connect(DB if path is None else path,timeout=1)
    db.execute('CREATE TABLE IF NOT EXISTS identity(hex TEXT PRIMARY KEY,reg TEXT,payload TEXT,expires REAL)')
    db.execute('CREATE TABLE IF NOT EXISTS usage(day TEXT PRIMARY KEY,n INTEGER)')
    return db
def key():
    try:return KEY.read_text().strip() if KEY.is_file() else os.getenv('SKYLINK_RAPIDAPI_KEY','').strip()
    except OSError:return ''
def clean(value):
    if isinstance(value,(str,int)) and not isinstance(value,bool):
        v=str(value).strip()
        if v.lower() not in ('','unknown','null','none','n/a','-'):return v[:180]
    return ''
def parse(payload,hexcode,registration=''):
    if not isinstance(payload,dict) or payload.get('found') is False:return {}
    a=payload.get('aircraft')
    if not isinstance(a,dict) or clean(a.get('icao24')).lower()!=hexcode:return {}
    reg=clean(a.get('registration')).upper()
    if not REG.fullmatch(reg) or (registration and reg!=registration):return {}
    result={'registration':reg}
    for dest,keys in {'aircraft_type':('icao_type','type_code'),'aircraft_type_desc':('type_name','manufacturer_and_model'),'manufacturer':('manufacturer',),'operator':('owner_operator',),'operator_icao':('airline_code',),'serial_number':('serial_number',),'built':('year_built',),'country':('country',)}.items():
        v=next((clean(a.get(k)) for k in keys if clean(a.get(k))), '')
        if v:result[dest]=v
    return result
def lookup(hexcode,registration='',path=None,now=None):
    path=DB if path is None else path
    now=time.time() if now is None else now
    if not path.is_file() or not key():return {}
    try:
        with closing(connect(path)) as db:
            row=db.execute('SELECT reg,payload FROM identity WHERE hex=? AND expires>?',(hexcode.lower(),now)).fetchone()
            if row and (not registration or registration.upper()==row[0]):return json.loads(row[1])
    except (OSError,sqlite3.Error,ValueError):pass
    return {}
def reserve(db,now):
    day=datetime.fromtimestamp(now,timezone.utc).strftime('%Y-%m-%d')
    db.execute('BEGIN IMMEDIATE')
    total=db.execute('SELECT COALESCE(SUM(n),0) FROM usage WHERE day LIKE ?',(day[:7]+'%',)).fetchone()[0]
    n=db.execute('SELECT n FROM usage WHERE day=?',(day,)).fetchone()
    if total>=MONTH_LIMIT or (n and n[0]>=DAY_LIMIT):
        db.rollback();return False
    db.execute('INSERT INTO usage VALUES (?,1) ON CONFLICT(day) DO UPDATE SET n=n+1',(day,))
    db.commit();return True
def run_once():
    from . import live_details, airframe_metadata
    token=key()
    if not token:return
    STATE.mkdir(parents=True,exist_ok=True)
    feed=live_details._readsb()
    now=time.time()
    with closing(connect()) as db:
        db.execute('DELETE FROM identity WHERE expires<=?',(now,));db.commit()
        for a in feed.get('aircraft',[]):
            h=str(a.get('hex','')).lower();reg=str(a.get('r','')).strip().upper()
            if not HEX.fullmatch(h):continue
            try:
                if not 0<=float(a.get('seen',999))<=30:continue
            except (ValueError,TypeError):continue
            # Do not spend quota where the independent local registry is sufficient.
            local=airframe_metadata.lookup(h,reg)
            if (a.get('year') or local.get('built') or local.get('first_flight_date')) and local.get('serial_number') and (a.get('ownOp') or local.get('operator')):continue
            row=db.execute('SELECT reg FROM identity WHERE hex=? AND expires>?',(h,now)).fetchone()
            if row and (not reg or not row[0] or row[0]==reg):continue
            if not reserve(db,time.time()):break
            request=Request('https://skylink-api.p.rapidapi.com/v3/aircraft/icao24/'+h+'?photos=false',headers={'x-rapidapi-key':token,'x-rapidapi-host':'skylink-api.p.rapidapi.com','User-Agent':'AirspaceAnalytics local reference cache'})
            try:
                with urlopen(request,timeout=12) as response:
                    result=parse(json.loads(response.read(262144)),h,reg)
            except HTTPError as e:
                if e.code in (401,403,429):return
                result={}
            except (OSError,ValueError):return
            db.execute('INSERT OR REPLACE INTO identity VALUES (?,?,?,?)',(h,result.get('registration',reg),json.dumps(result),time.time()+TTL))
            db.commit()
            time.sleep(1.1)
def _loop():
    while True:
        try:run_once()
        except Exception:pass # Never log credentials or response contents.
        time.sleep(15)
def start():
    global _started
    if _started:return
    _started=True
    Thread(target=_loop,name='skylink-reference-cache',daemon=True).start()
