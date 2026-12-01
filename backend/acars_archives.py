"""Bounded, keyless searches of published datalink archives (not receiver feeds).
Only documented public vdlIQ categories carry text; raw ADSB.lol records yield
flight-matched metadata only. Never retain downloaded files or station identities.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import math
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

SOURCES=('vdliq_open','adsblol_archive')
NAMES={'vdliq_open':'vdlIQ Open Data','adsblol_archive':'ADSB.lol Open Data'}
PUBLIC_CATEGORIES=frozenset(('position','weather','oooi','ats_operational'))
MAX_ASSETS=48
MAX_COMPRESSED=48*1024*1024
MAX_ASSET=12*1024*1024
MAX_EXPANDED=24*1024*1024
MAX_MATCHES=500
MAX_SECONDS=90
HOSTS=frozenset(('api.github.com','github.com','release-assets.githubusercontent.com',
                 'objects.githubusercontent.com','github-releases.githubusercontent.com'))
FILENAME=re.compile(r'adsblol-adl-(acars|vdl2|hfdl)_(\d{8}-\d{6})_(\d{8}-\d{6})\.jsonl\.zst')
_index_cache={}

class ArchiveRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        u=urlsplit(newurl)
        if u.scheme!='https' or u.hostname not in HOSTS or u.username or u.password or u.port not in (None,443):
            raise ValueError('Unexpected archive redirect')
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def _download(url,limit):
    u=urlsplit(url)
    if u.scheme!='https' or u.hostname not in HOSTS or u.username or u.password or u.port not in (None,443):
        raise ValueError('Unexpected archive host')
    req=Request(url,headers={'User-Agent':'AirspaceAnalytics-PublicArchive/1','Accept':'application/vnd.github+json' if u.hostname=='api.github.com' else 'application/octet-stream'})
    with build_opener(ProxyHandler({}),ArchiveRedirect()).open(req,timeout=8) as response:
        raw=response.read(limit+1)
    if len(raw)>limit:raise ValueError('Archive file exceeds size limit')
    return raw

def _dict(v):return v if isinstance(v,dict) else {}
def _str(v):return v if isinstance(v,str) else ''
def _id(v):return re.sub(r'[^A-Z0-9]','',_str(v).upper())
def _reg(v):return _str(v).strip().lstrip('.').upper()[:20]
def _hex(v):
    v=_str(v).lower()
    return v if re.fullmatch(r'[a-f0-9]{6}',v) else ''
def _flight(v):
    v=_id(v)
    m=re.fullmatch(r'([A-Z0-9]{2,3}?)(\d+)([A-Z]?)',v)
    return m[1]+str(int(m[2]))+m[3] if m else v

def _stamp(v):
    try:
        if isinstance(v,datetime):
            return v.replace(tzinfo=timezone.utc).timestamp() if v.tzinfo is None else v.timestamp()
        if isinstance(v,str):
            return _stamp(datetime.fromisoformat(v.replace('Z','+00:00')))
        if isinstance(v,(int,float)) and not isinstance(v,bool) and math.isfinite(v):
            return float(v)/1000 if v>1e11 else float(v)
    except (ValueError,OverflowError,OSError):pass
    return None

def _days(since,until):
    a=datetime.fromtimestamp(since,timezone.utc).date()
    b=datetime.fromtimestamp(until,timezone.utc).date()
    return [a+timedelta(days=i) for i in range(min(3,(b-a).days+1))]

def _matches(row,identity,since,until):
    stamp=_stamp(row.get('timestamp'))
    if stamp is None or not since<=stamp<=until:return False
    wanted_reg=_id(identity.get('reg'));wanted_hex=_hex(identity.get('hex'))
    reg=_id(row.get('tail'));hx=_hex(row.get('icaoHex'))
    if wanted_reg and reg and reg!=wanted_reg:return False
    if wanted_hex and hx and hx!=wanted_hex:return False
    if wanted_reg and reg==wanted_reg:return True
    if wanted_hex and (hx==wanted_hex or wanted_hex in (_hex(row.get('fromHex')),_hex(row.get('toHex')))):return True
    aliases={_flight(x) for x in identity.get('aliases',[]) if x}
    return bool(_flight(row.get('flightNumber')) and _flight(row.get('flightNumber')) in aliases)

def _asset_rows(repo,tag,get):
    cachekey=(repo,tag)
    cached=_index_cache.get(cachekey)
    if get is _download and cached and cached[0]>time.monotonic():return cached[1]
    prefix='https://api.github.com/repos/'+repo+'/releases/'
    try:d=json.loads(get(prefix+'tags/'+quote(tag,safe=''),2_000_000))
    except HTTPError as e:
        if e.code==404:return []
        raise
    if not isinstance(d,dict) or not isinstance(d.get('assets'),list):raise ValueError('Invalid archive release index')
    assets=d['assets']
    # Releases with many assets may be truncated in the tag response.
    if len(assets)>=100:
        rid=d.get('id')
        if not isinstance(rid,int):raise ValueError('Invalid archive release ID')
        assets=[]
        for page in range(1,7):
            batch=json.loads(get(prefix+str(rid)+'/assets?per_page=100&page='+str(page),2_000_000))
            if not isinstance(batch,list):raise ValueError('Invalid archive asset list')
            assets.extend(batch)
            if len(batch)<100:break
    rows=[]
    for a in assets:
        if not isinstance(a,dict):continue
        name=a.get('name');size=a.get('size')
        if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,160}',name) or not isinstance(size,int) or size<=0:continue
        url='https://github.com/'+repo+'/releases/download/'+quote(tag,safe='')+'/'+quote(name,safe='')
        rows.append({'name':name,'size':size,'url':url,'digest':_str(a.get('digest'))})
    if get is _download:
        _index_cache[cachekey]=(time.monotonic()+1800,rows)
        if len(_index_cache)>32:_index_cache.pop(next(iter(_index_cache)),None)
    return rows

def _asset_blob(asset,get):
    raw=get(asset['url'],MAX_ASSET)
    if len(raw)!=asset['size']:raise ValueError('Archive file size changed')
    digest=asset.get('digest','')
    if digest.startswith('sha256:') and hashlib.sha256(raw).hexdigest()!=digest[7:]:
        raise ValueError('Archive checksum mismatch')
    return raw

def _zstd_lines(raw):
    # Ubuntu's Python 3.14 supports compression.zstd; older installations may
    # provide zstandard. No background package installation or shell execution.
    try:
        from compression import zstd
        reader=zstd.ZstdFile(io.BytesIO(raw),'rb')
    except ImportError:
        try:import zstandard
        except ImportError:raise ValueError('Zstandard reader unavailable (Python 3.14 or zstandard required)') from None
        reader=io.BufferedReader(zstandard.ZstdDecompressor().stream_reader(io.BytesIO(raw)))
    total=0
    with reader:
        while True:
            line=reader.readline(131073)
            if not line:break
            total+=len(line)
            if len(line)>131072 or total>MAX_EXPANDED:raise ValueError('Archive decompression limit reached')
            try:
                obj=json.loads(line)
                if isinstance(obj,dict):yield obj
            except (ValueError,UnicodeError):continue

def _parquet_rows(raw):
    try:import pyarrow.parquet as pq
    except ImportError:
        try:import duckdb
        except ImportError:raise ValueError('Parquet reader unavailable (pyarrow or duckdb required)') from None
        # Local file only; no DuckDB extension auto-install or remote SQL.
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory(prefix='airspace-public-archive-') as tmp:
            path=Path(tmp)/'data.parquet'
            path.write_bytes(raw)
            with duckdb.connect(':memory:',config={'memory_limit':'128MB','threads':'1','autoload_known_extensions':'false','autoinstall_known_extensions':'false'}) as con:
                cursor=con.execute('SELECT timestamp, icaoHex, fromHex, toHex, tail, flightNumber, label, sourceType, text, public_category FROM read_parquet(?) LIMIT 1000001',[str(path)])
                cols=[x[0] for x in cursor.description]
                count=0
                while True:
                    batch=cursor.fetchmany(1024)
                    if not batch:break
                    count+=len(batch)
                    if count>1_000_000:raise ValueError('Parquet row limit reached')
                    for row in batch:yield dict(zip(cols,row))
        return
    file=pq.ParquetFile(io.BytesIO(raw))
    cols=['timestamp','icaoHex','fromHex','toHex','tail','flightNumber','label','sourceType','text','public_category']
    if file.metadata.num_rows>1_000_000:raise ValueError('Parquet row limit reached')
    if not set(cols)<=set(file.schema_arrow.names):raise ValueError('Unrecognized public archive schema')
    for batch in file.iter_batches(batch_size=1024,columns=cols):
        yield from batch.to_pylist()

def _metadata(raw,protocol):
    """Documented acarsdec/dumpvdl2/dumphfdl decoder structures.
    Do not expose raw text, RF data or feeder IDs from this open archive.
    """
    d=_dict(raw)
    if protocol=='acars':
        if 'timestamp' not in d or 'label' not in d:return None
        stamp=_stamp(d.get('timestamp'));a=d;reg=_reg(a.get('tail'));hx=''
        direction=''
        seq=_str(a.get('msgno'))
    else:
        root=_dict(d.get(protocol));clock=_dict(root.get('t'))
        sec=clock.get('sec');usec=clock.get('usec',0)
        if not isinstance(sec,(int,float)) or not isinstance(usec,(int,float)):return None
        stamp=_stamp(sec+usec/1e6)
        if protocol=='vdl2':
            link=_dict(root.get('avlc'));a=_dict(link.get('acars'))
            addresses=[_dict(link.get(k)) for k in ('src','dst')]
            hexes={_hex(x.get('addr')) for x in addresses if x.get('type')=='Aircraft'}-{''}
            hx=next(iter(hexes)) if len(hexes)==1 else ''
            direction='downlink' if addresses[0].get('type')=='Aircraft' else 'uplink' if addresses[1].get('type')=='Aircraft' else ''
        else:
            link=_dict(root.get('lpdu'));a=_dict(_dict(link.get('hfnpdu')).get('acars'))
            # HFDL endpoint IDs are dynamic, not ICAO hex addresses.
            hx='';direction=''
        if not a or a.get('err') is True or a.get('crc_ok') is False:return None
        reg=_reg(a.get('reg'));seq=_str(a.get('msg_num'))+_str(a.get('msg_num_seq'))
    if stamp is None or not a or not _str(a.get('label')):return None
    if protocol=='acars' and not _str(a.get('text')).strip():return None
    if protocol!='acars' and not _str(a.get('msg_text')).strip():return None
    return {'timestamp':stamp,'tail':reg,'icaoHex':hx,'flightNumber':_str(a.get('flight')),
            'label':_str(a.get('label')),'sourceType':protocol.upper(),'direction':direction,
            'msgNum':seq,'text':'','metadata_only':True}

def _unique(row):
    # Deterministic metadata identifier; never hash or persist unclassified raw text.
    value=json.dumps([row.get(k) for k in ('timestamp','tail','icaoHex','flightNumber','label','sourceType','msgNum','text')],default=str)
    row['id']=hashlib.sha256(value.encode()).hexdigest()
    return row

def _overlap(name,since,until):
    m=FILENAME.fullmatch(name)
    if not m:return None
    try:
        a,b=(datetime.strptime(x,'%Y%m%d-%H%M%S').replace(tzinfo=timezone.utc).timestamp() for x in m.groups()[1:])
    except ValueError:return None
    return m[1] if a<=until and b>=since and a<=b else None

def search(source,since,until,identity,now=None,get=_download,parquet=_parquet_rows,zstd=_zstd_lines):
    """Return matched rows, explanatory diagnostics, and completion status."""
    now=time.time() if now is None else now
    if source not in SOURCES or not 0<since<until<=since+36*3600 or until>now:
        return [],'Waiting for completed flight window',False
    assets=[];missing=0;today=datetime.fromtimestamp(now,timezone.utc).date()
    days=_days(since,until)
    if source=='vdliq_open':
        for day in days:
            if day>=today:
                missing+=1;continue
            name='vdl2_messages_'+day.isoformat()+'.parquet'
            index=_asset_rows('Sky-Power-Services/vdliq-data',day.strftime('%Y-%m'),get)
            asset=next((a for a in index if a['name']==name),None)
            if asset:assets.append((asset,'parquet'))
            else:missing+=1
    else:
        seen=set()
        for day in sorted(set(days+[x+timedelta(days=1) for x in days])):
            if day>today:continue
            repo='adsblol/aircraft-data-links-'+str(day.year)
            tag='adsblol-adl-'+day.isoformat()
            for a in _asset_rows(repo,tag,get):
                protocol=_overlap(a['name'],since,until)
                if protocol and a['name'] not in seen:
                    assets.append((a,protocol));seen.add(a['name'])
    if not assets:return [],'No published files found for flight window',False
    matches={};scanned=0;recognized=0;total=0;skipped=0;errors=0;limit=False
    deadline=time.monotonic()+MAX_SECONDS
    for asset,protocol in assets:
        if scanned>=MAX_ASSETS or total+asset['size']>MAX_COMPRESSED or time.monotonic()>deadline:
            limit=True;break
        if asset['size']>MAX_ASSET:skipped+=1;continue
        try:
            raw=_asset_blob(asset,get);total+=len(raw);scanned+=1
            records=parquet(raw) if protocol=='parquet' else zstd(raw)
            for record in records:
                if time.monotonic()>deadline:limit=True;break
                if not isinstance(record,dict):continue
                if protocol=='parquet':
                    if record.get('public_category') not in PUBLIC_CATEGORIES:continue
                    stamp=_stamp(record.get('timestamp'))
                    if stamp is None:continue
                    row={k:record.get(k) for k in ('icaoHex','fromHex','toHex','tail','flightNumber','label','sourceType','public_category','text')}
                    row['timestamp']=stamp;row['tail']=_reg(row.get('tail'))
                    row['text']=_str(row.get('text'))[:4000]
                    if not row['text'].strip():continue
                else:
                    row=_metadata(record,protocol)
                    if not row:continue
                recognized+=1
                if _matches(row,identity,since,until):
                    if len(matches)>=MAX_MATCHES:limit=True;break
                    m=_unique(row);matches[m['id']]=m
            if limit:break
        except (HTTPError,URLError,OSError,ValueError,TypeError,RuntimeError) as e:
            if isinstance(e,ValueError) and 'reader unavailable' in str(e):
                return list(matches.values()),str(e),False
            errors+=1
    partial=bool(missing or skipped or errors or limit or recognized==0)
    note=str(scanned)+'/'+str(len(assets))+' files searched · '+str(len(matches))+' matching records'
    if source=='adsblol_archive':note+=' · metadata only'
    if missing:note+=' · '+str(missing)+' daily files not published'
    if recognized==0:note+=' · no recognized application records'
    if partial:note+=' · incomplete coverage'
    return list(matches.values()),note,not partial
