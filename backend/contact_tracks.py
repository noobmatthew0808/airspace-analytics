"""Full local contact tracks, independent of open viewers. No Aerodrome writes."""
from contextlib import closing
import math
import sqlite3
import time
from . import live_details

def initialize(db):
    db.execute('CREATE TABLE IF NOT EXISTS contact_sessions (hex TEXT PRIMARY KEY, started REAL NOT NULL, last_seen REAL NOT NULL, last_position REAL NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS contact_points (hex TEXT NOT NULL, stamp REAL NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL, altitude REAL, PRIMARY KEY(hex,stamp))')

def capture(db,feed,now=None):
    now=time.time() if now is None else now
    stamp=feed.get('now',now)
    if not isinstance(stamp,(int,float)) or not math.isfinite(stamp) or abs(now-stamp)>30:return
    for a in feed.get('aircraft',[]):
        if not isinstance(a,dict):continue
        h=str(a.get('hex','')).upper()
        if not live_details._HEX.fullmatch(h):continue
        try:
            seen=float(a.get('seen',0));age=float(a.get('seen_pos',999));lat=float(a['lat']);lon=float(a['lon'])
            if not (0<=seen<=30 and 0<=age<=60 and -90<=lat<=90 and -180<=lon<=180):continue
            t=min(now,stamp)-age
            alt=a.get('alt_baro')
            alt=-1 if alt=='ground' else float(alt) if alt is not None else None
            if alt is not None and not math.isfinite(alt):alt=None
        except (KeyError,ValueError,TypeError,OverflowError):continue
        row=db.execute('SELECT started,last_seen,last_position FROM contact_sessions WHERE hex=?',(h,)).fetchone()
        if row is None or t-row[2]>600:
            db.execute('DELETE FROM contact_points WHERE hex=?',(h,))
            db.execute('INSERT OR REPLACE INTO contact_sessions VALUES (?,?,?,?)',(h,t,min(now,stamp)-seen,t))
            db.execute('INSERT OR IGNORE INTO contact_points VALUES (?,?,?,?,?)',(h,t,lat,lon,alt))
        elif t>=row[2]+5:
            db.execute('INSERT OR IGNORE INTO contact_points VALUES (?,?,?,?,?)',(h,t,lat,lon,alt))
            db.execute('UPDATE contact_sessions SET last_seen=MAX(last_seen,?),last_position=? WHERE hex=?',(min(now,stamp)-seen,t,h))
        else:
            db.execute('UPDATE contact_sessions SET last_seen=MAX(last_seen,?) WHERE hex=?',(min(now,stamp)-seen,h))
    db.execute('DELETE FROM contact_points WHERE hex IN (SELECT hex FROM contact_sessions WHERE last_seen<?)',(now-1800,))
    db.execute('DELETE FROM contact_sessions WHERE last_seen<?',(now-1800,))

def read(query):
    from . import live_route_cache
    items=live_details.parse_items(query.get('items',''))
    output={}
    if not live_route_cache.PATH.is_file():return {'aircraft':output}
    try:
        with closing(live_route_cache.connect(live_route_cache.PATH)) as db:
            for h,_ in items:
                session=db.execute('SELECT started,last_seen FROM contact_sessions WHERE hex=?',(h,)).fetchone()
                if session is None or session[1]<time.time()-1800:continue
                rows=db.execute('SELECT stamp,lat,lon,altitude FROM contact_points WHERE hex=? ORDER BY stamp',(h,)).fetchall()
                output[h]={'timestamp':session[0],'trace':[[t-session[0],lat,lon,'ground' if alt==-1 else alt] for t,lat,lon,alt in rows]}
    except (OSError,sqlite3.Error):pass
    return {'aircraft':output}
