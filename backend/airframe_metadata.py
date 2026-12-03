"""Optional aircraft enrichment from public OpenSky CSV; background import, local reads."""
import csv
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
from xml.etree import ElementTree

DB=Path(__file__).resolve().parents[1]/'.airspace-state'/'opensky-airframes.sqlite3'
LIST='https://s3.opensky-network.org/data-samples?list-type=2&prefix=metadata/'
BASE='https://opensky-network.org/datasets/metadata/'
HEX=re.compile(r'^[0-9a-f]{6}$')
REG=re.compile(r'^[A-Z0-9-]{2,16}$')
_lock=Lock()
_started=False
MAX_BYTES=200_000_000
FIELDS={'serial_number':('serialnumber','serial_number','msn'),
        'first_flight_date':('firstflightdate','first_flight_date'),
        'built':('built','yearmanufactured','year_manufactured','year_built'),
        'operator':('operator','operatoricao'),
        'operator_icao':('operatoricao',),
        'registered_owner':('owner',),
        'aircraft_type_desc':('model',),
        'aircraft_type':('typecode',)}
def clean(v):
    v=str(v or '').strip()
    return v[:160] if v and v.lower() not in ('unknown','none','null','nan','n/a','-','?') else ''
def import_csv(stream,dest):
    header=stream.readline()
    quote="'" if header.lstrip('\ufeff').startswith("'") else '"'
    reader=csv.DictReader(iter_with_header(header.lstrip('\ufeff'),stream),quotechar=quote)
    columns={x.lower().strip() for x in reader.fieldnames or []}
    if not {'icao24','registration'}<=columns:raise ValueError('Unexpected OpenSky CSV schema')
    count=0
    with closing(sqlite3.connect(dest)) as db:
        db.execute('CREATE TABLE airframes(hex TEXT,reg TEXT,payload TEXT,PRIMARY KEY(hex,reg)) WITHOUT ROWID')
        batch=[]
        for row in reader:
            row={k.lower().strip():clean(v) for k,v in row.items() if k}
            h=row.get('icao24','').lower();reg=row.get('registration','').upper()
            if not HEX.fullmatch(h) or not REG.fullmatch(reg):continue
            item={key:next((row[k] for k in keys if row.get(k)), '') for key,keys in FIELDS.items()}
            item={k:v for k,v in item.items() if v}
            if not item:continue
            batch.append((h,reg,json.dumps(item,ensure_ascii=False)))
            count+=1
            if len(batch)>=2000:
                db.executemany('INSERT OR REPLACE INTO airframes VALUES(?,?,?)',batch);batch=[]
        if batch:db.executemany('INSERT OR REPLACE INTO airframes VALUES(?,?,?)',batch)
        if count<1:raise ValueError('Empty aircraft dataset')
        db.commit()
    return count
def iter_with_header(header,stream):
    yield header
    yield from stream
def lookup(hexcode,reg,path=None):
    path=DB if path is None else path
    if not path.is_file() or not REG.fullmatch(reg):return {}
    try:
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=0.2)) as db:
            row=db.execute('SELECT payload FROM airframes WHERE hex=? AND reg=?',(hexcode.lower(),reg)).fetchone()
            return json.loads(row[0]) if row else {}
    except (OSError,sqlite3.Error,ValueError):return {}
def refresh():
    DB.parent.mkdir(parents=True,exist_ok=True)
    with urlopen(Request(LIST,headers={'User-Agent':'AirspaceAnalytics metadata import'}),timeout=20) as response:
        listing=response.read(2_000_001)
    if len(listing)>2_000_000:raise ValueError('Listing too large')
    root=ElementTree.fromstring(listing)
    names=[node.text.rsplit('/',1)[-1] for node in root.iter() if node.tag.endswith('}Key') and node.text]
    names=sorted(n for n in names if re.fullmatch(r'aircraft-database-complete-\d{4}-\d{2}\.csv',n))
    if not names:raise ValueError('No OpenSky snapshot available')
    name=names[-1]
    version=DB.with_suffix('.version')
    if DB.is_file() and version.is_file() and version.read_text()==name:return
    raw=DB.with_suffix('.csv.part');tmp=DB.with_suffix('.sqlite.part')
    try:
        tmp.unlink(missing_ok=True)
        with urlopen(Request(BASE+name,headers={'User-Agent':'AirspaceAnalytics metadata import'}),timeout=45) as response,raw.open('wb') as out:
            size=0
            while chunk:=response.read(1024*1024):
                size+=len(chunk)
                if size>MAX_BYTES:raise ValueError('Aircraft snapshot too large')
                out.write(chunk)
        with raw.open(encoding='utf-8-sig',newline='',errors='replace') as source:
            count=import_csv(source,tmp)
        if count<1000:raise ValueError('Unexpectedly small aircraft dataset')
        os.replace(tmp,DB);version.write_text(name)
        print('[airframe metadata] imported '+str(count)+' OpenSky rows',flush=True)
    finally:
        raw.unlink(missing_ok=True);tmp.unlink(missing_ok=True)
def _loop():
    while True:
        try:refresh()
        except Exception as exc:print('[airframe metadata] '+str(exc)[:150],flush=True)
        time.sleep(86400)
def start():
    global _started
    with _lock:
        if _started:return
        _started=True
        Thread(target=_loop,name='airframe-metadata-import',daemon=True).start()
