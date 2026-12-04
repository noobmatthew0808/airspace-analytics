"""Private permanent SkyLink registry; user reports provider permission for personal storage."""
import json
import os
import re
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from threading import Thread, Event
from tempfile import NamedTemporaryFile
from urllib.request import Request, urlopen
from urllib.error import HTTPError

STATE=Path(__file__).resolve().parents[1]/'.airspace-state'
DB=STATE/'skylink-cache.sqlite3'
KEY=STATE/'skylink.key'
MISS_TTL=7*86400
MONTH_LIMIT=900
DAY_LIMIT=30
HEX=re.compile(r'^[a-f0-9]{6}$')
REG=re.compile(r'^[A-Z0-9-]{2,16}$')
_started=False
_wake=Event()
def connect(path=None):
    db=sqlite3.connect(DB if path is None else path,timeout=1)
    db.execute('CREATE TABLE IF NOT EXISTS identity(hex TEXT PRIMARY KEY,reg TEXT,payload TEXT,expires REAL)')
    db.execute('CREATE TABLE IF NOT EXISTS usage(day TEXT PRIMARY KEY,n INTEGER)')
    db.execute('CREATE TABLE IF NOT EXISTS registry(hex TEXT,reg TEXT,raw_json TEXT NOT NULL,fields TEXT NOT NULL,fetched REAL NOT NULL,PRIMARY KEY(hex,reg))')
    db.execute('CREATE TABLE IF NOT EXISTS misses(hex TEXT,reg TEXT,retry_after REAL,PRIMARY KEY(hex,reg))')
    db.commit()
    return db
DIRECT_KEY=STATE/'skylink-direct.key'
def credentials():
    # Separate filenames prevent sending a direct key to the RapidAPI proxy.
    for mode,path,env in [('direct',DIRECT_KEY,'SKYLINK_API_KEY'),('rapidapi',KEY,'SKYLINK_RAPIDAPI_KEY')]:
        try:token=path.read_text().strip() if path.is_file() else os.getenv(env,'').strip()
        except OSError:continue
        if token:return mode,token
    return '', ''
def key():
    return credentials()[1]
def save_key(payload):
    """Only direct licence credentials are managed by this form."""
    if payload.get('clear') is True:
        DIRECT_KEY.unlink(missing_ok=True)
    else:
        token=payload.get('key')
        if not isinstance(token,str) or not re.fullmatch(r'[!-~]{8,500}',token.strip()):
            raise ValueError('Enter a valid SkyLink API key')
        token=token.strip()
        DIRECT_KEY.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        temp=None
        try:
            with NamedTemporaryFile(mode='w',dir=DIRECT_KEY.parent,delete=False) as out:
                temp=Path(out.name)
                os.fchmod(out.fileno(),0o600)
                out.write(token+'\n')
            os.replace(temp,DIRECT_KEY)
        finally:
            if temp is not None:temp.unlink(missing_ok=True)
    _wake.set()
    return status()

def lookup_request(h,mode,token):
    headers={'User-Agent':'AirspaceAnalytics local reference cache'}
    if mode=='direct':
        base='https://data.skylinkapi.com/v3.1'
        headers['x-api-key']=token
    elif mode=='rapidapi':
        base='https://skylink-api.p.rapidapi.com/v3'
        headers.update({'x-rapidapi-key':token,'x-rapidapi-host':'skylink-api.p.rapidapi.com'})
    else:raise ValueError('No SkyLink credentials')
    return Request(base+'/aircraft/icao24/'+h+'?photos=true',headers=headers)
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
    photos=[]
    for item in a.get('photos') or []:
        if not isinstance(item,dict):continue
        image=item.get('image') or item.get('url')
        link=item.get('link') or image
        credit=clean(item.get('photographer'))
        if isinstance(image,str) and image.startswith('https://') and isinstance(link,str) and link.startswith('https://') and credit:
            photos.append({'image':image,'link':link,'photographer':credit})
    if photos:result['skylink_photos']=photos
    if isinstance(a.get('is_military'),bool):result['is_military']=a['is_military']
    if isinstance(a.get('is_private_operator'),bool):result['is_private_operator']=a['is_private_operator']
    return result
def lookup(hexcode,registration='',path=None,now=None):
    path=DB if path is None else path
    if not path.is_file():return {}
    try:
        with closing(connect(path)) as db:
            row=find(db,hexcode.lower(),registration.upper())
            if row:return json.loads(row[0])
            # Preserve any successful old-format data. New full requests supersede it.
            row=db.execute('SELECT reg,payload FROM identity WHERE hex=?',(hexcode.lower(),)).fetchone()
            if row and (not registration or registration.upper()==row[0]):return json.loads(row[1])
    except (OSError,sqlite3.Error,ValueError):pass
    return {}
def find(db,h,reg):
    if reg:return db.execute('SELECT fields FROM registry WHERE hex=? AND reg=?',(h,reg)).fetchone()
    return db.execute('SELECT fields FROM registry WHERE hex=? ORDER BY fetched DESC LIMIT 1',(h,)).fetchone()
def store(db,h,reg,payload,now):
    fields=parse(payload,h,reg)
    if not fields:return False
    db.execute('INSERT INTO registry VALUES (?,?,?,?,?) ON CONFLICT(hex,reg) DO NOTHING',(h,fields['registration'],json.dumps(payload,ensure_ascii=False),json.dumps(fields,ensure_ascii=False),now))
    db.commit()
    return True
def status():
    now=datetime.now(timezone.utc).strftime('%Y-%m-%d')
    mode,token=credentials()
    result={'enabled':bool(token),'credential_type':mode,'direct_key_saved':DIRECT_KEY.is_file(),'stored_aircraft':0,'requests_today':0,'requests_this_month':0,'monthly_limit':MONTH_LIMIT,'daily_limit':DAY_LIMIT}
    if not DB.is_file():return result
    try:
        with closing(connect()) as db:
            result['stored_aircraft'],result['last_saved']=db.execute('SELECT COUNT(*),MAX(fetched) FROM registry').fetchone()
            result['requests_today']=db.execute('SELECT COALESCE(SUM(n),0) FROM usage WHERE day=?',(now,)).fetchone()[0]
            result['requests_this_month']=db.execute('SELECT COALESCE(SUM(n),0) FROM usage WHERE day LIKE ?',(now[:7]+'%',)).fetchone()[0]
    except (OSError,sqlite3.Error):pass
    return result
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
    from . import live_details
    mode,token=credentials()
    if not token:return
    STATE.mkdir(parents=True,exist_ok=True)
    feed=live_details._readsb()
    now=time.time()
    with closing(connect()) as db:
        db.execute('DELETE FROM misses WHERE retry_after<=?',(now,));db.commit()
        for a in feed.get('aircraft',[]):
            h=str(a.get('hex','')).lower();reg=str(a.get('r','')).strip().upper()
            if not HEX.fullmatch(h):continue
            try:
                if not 0<=float(a.get('seen',999))<=30:continue
            except (ValueError,TypeError):continue
            if credentials()!=(mode,token):return
            if find(db,h,reg):continue
            if db.execute('SELECT 1 FROM misses WHERE hex=? AND reg=? AND retry_after>?',(h,reg,now)).fetchone():continue
            if not reserve(db,time.time()):break
            request=lookup_request(h,mode,token)
            try:
                with urlopen(request,timeout=12) as response:
                    payload=json.loads(response.read(1048576))
            except HTTPError as e:
                if e.code in (401,403,429):
                    print('[skylink] API returned HTTP '+str(e.code)+'; pausing requests',flush=True)
                    _wake.wait(3600 if e.code==429 else 900)
                    return
                if e.code!=404:return
                payload={'found':False}
            except (OSError,ValueError):return
            if not store(db,h,reg,payload,time.time()):
                # Failed lookups are not permanent: the upstream registry can improve.
                db.execute('INSERT OR REPLACE INTO misses VALUES (?,?,?)',(h,reg,time.time()+MISS_TTL))
                db.commit()
            time.sleep(1.1)
def _loop():
    while True:
        _wake.clear()
        try:run_once()
        except Exception:pass # Never log credentials or response contents.
        _wake.wait(15)
def start():
    global _started
    if _started:return
    _started=True
    Thread(target=_loop,name='skylink-reference-cache',daemon=True).start()
