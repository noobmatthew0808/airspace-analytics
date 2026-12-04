"""Independent read-only airframe identity and receiver history, no flight tracker."""
from contextlib import closing
import csv
import re
import sqlite3
from pathlib import Path
from functools import lru_cache
from . import data, airframe_metadata, skylink_cache

METADATA = Path(__file__).resolve().parents[1]/'.airspace-state'/'aircraft-metadata.csv'
HEX = re.compile(r'^[0-9a-fA-F]{6}$')
REG = re.compile(r'^[A-Z0-9-]{2,16}$')

@lru_cache(maxsize=1)
def _metadata_index(path, modified):
    # Optional user-supplied local CSV, loaded once per file change.
    # Only keep airframe fields, not owner addresses or unrelated personal information.
    index={}
    with open(path,encoding='utf-8-sig',newline='') as f:
        for row in csv.DictReader(f):
            row={str(k).lower().strip():str(v or '').strip() for k,v in row.items() if k}
            h=(row.get('icao24') or row.get('icao_hex') or row.get('hex') or '').lower()
            r=(row.get('registration') or '').upper()
            if not HEX.fullmatch(h) or not REG.fullmatch(r):continue
            item={'registration':r}
            for dest,keys in {
                'serial_number':('serialnumber','serial_number','msn'),
                'first_flight_date':('firstflightdate','first_flight_date'),
                'built':('built','year_manufactured','year_built'),
                'operator':('operator','operatoricao'),
                'aircraft_type_desc':('model','aircraft_type_desc'),
                'aircraft_type':('typecode','aircraft_type')
            }.items():
                value=next((row[k] for k in keys if row.get(k) and row[k].lower() not in ('none','null','nan','unknown')),None)
                if value:item[dest]=value[:150]
            index[(h,r)]=item
    return index

def _extra(hexcode,registration):
    if not REG.fullmatch(registration):return {}
    try:
        if METADATA.stat().st_size>200_000_000:return {}
        return _metadata_index(str(METADATA),METADATA.stat().st_mtime_ns).get((hexcode,registration),{})
    except (OSError,ValueError,csv.Error):return {}

def identity(hexcode,registration=''):
    if not HEX.fullmatch(hexcode):raise data.DataError('Invalid ICAO hex')
    h=hexcode.lower()
    registration=str(registration or '').strip().upper()
    aircraft={}
    try:
        with closing(data.connection()) as db:
            row=db.execute('SELECT * FROM seen_aircraft WHERE icao=? OR icao=? LIMIT 1',(h,h.upper())).fetchone()
            if row:aircraft=dict(row)
    except (OSError,sqlite3.Error,data.DataError):pass
    localreg=str(aircraft.get('registration') or '').strip().upper()
    # A changed registration must not inherit old airframe information.
    if REG.fullmatch(registration) and localreg and localreg!=registration:
        aircraft={}
    reg=registration if REG.fullmatch(registration) else localreg
    for k,v in {**airframe_metadata.lookup(h,reg),**_extra(h,reg)}.items():
        if not aircraft.get(k):aircraft[k]=v
    for k,v in skylink_cache.lookup(h,reg).items():
        if not aircraft.get(k):aircraft[k]=v
    from . import reference_sources
    for k,v in reference_sources.enrich(h,reg).items():
        if not aircraft.get(k):aircraft[k]=v
    if reg and not aircraft.get('registration'):aircraft['registration']=reg
    return aircraft

def profile(hexcode,registration=''):
    aircraft=identity(hexcode,registration)
    h=hexcode.lower()
    days=[]
    status='ok'
    try:
        with closing(data.connection()) as db:
            # Do not scan the much larger all_sightings table: this page needs daily sessions only.
            rows=db.execute('SELECT * FROM aircraft_track_daily WHERE icao IN (?,?) ORDER BY day_bucket DESC LIMIT 120',(h,h.upper())).fetchall()
            days=[dict(r) for r in rows]
    except (OSError,sqlite3.Error,data.DataError):
        status='unavailable'
    return {'aircraft':aircraft,'days':days,'history_status':status}


def track(hexcode,start,end):
    """Recorded receiver positions within an explicit time interval."""
    if not HEX.fullmatch(hexcode):raise data.DataError('Invalid ICAO hex')
    try:start,end=float(start),float(end)
    except (ValueError,TypeError):raise data.DataError('Invalid time interval')
    if not 0<=start<end or end-start>86401:raise data.DataError('Maximum replay interval is one day')
    with closing(data.connection()) as db:
        rows=db.execute('SELECT seen_at,lat,lon,altitude FROM all_sightings WHERE icao IN (?,?) AND seen_at>=? AND seen_at<=? AND lat IS NOT NULL AND lon IS NOT NULL ORDER BY seen_at',(hexcode.lower(),hexcode.upper(),start,end)).fetchall()
    return {'timestamp':start,'trace':[[r['seen_at']-start,r['lat'],r['lon'],r['altitude']] for r in rows]}
