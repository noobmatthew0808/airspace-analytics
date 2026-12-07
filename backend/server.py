"""Airspace Analytics, local-only API and static website (stdlib-only)."""
from __future__ import annotations

from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock, Thread
from urllib.parse import parse_qs, unquote, urlsplit
import csv
import hmac
import ipaddress
import io
import json
import mimetypes
import os
import re
import secrets
import subprocess
import sys
import time
import traceback

from . import data, alerts, healthchecks, live_terminal, live_details, flights_log, flights_live, flights_cache, shared_settings, acars, tracker, network_status, wifi_control, live_route_cache, aircraft_profile, system_status, performance_control, app_updates

BASE = Path(__file__).resolve().parents[1]
STATIC = BASE / 'frontend'
STATE = BASE / '.airspace-state'
VERSION = (BASE / 'VERSION').read_text().strip()
MAX_POST = 16 * 1024
_CHECK_LOCK = Lock()
_CHECK_CACHE = {'time':0, 'data':None}
APP_STARTED_AT = time.time()


def version_info(refresh=False):
    now=time.time()
    with _CHECK_LOCK:
        if not refresh and _CHECK_CACHE['data'] is not None and now-_CHECK_CACHE['time'] < 3*3600:
            return _CHECK_CACHE['data']
        info={'version':VERSION,'available':False,'configured':False,'local_sha':None,'remote_sha':None,
              'repository':None,'error':None,'checked_at':int(now)}
        try:
            def git(*args):
                return subprocess.run(['git','-C',str(BASE),*args],check=True,stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,text=True,timeout=14,
                    env={**os.environ,'GIT_TERMINAL_PROMPT':'0','GIT_SSH_COMMAND':'ssh -o BatchMode=yes'}).stdout.strip()
            remote=git('remote','get-url','origin')
            branch=git('branch','--show-current')
            if not branch:
                raise RuntimeError('Detached Git branch; checkout the normal branch')
            local=git('rev-parse','HEAD')
            line=git('ls-remote','origin',f'refs/heads/{branch}')
            if not line: raise RuntimeError('Could not find the remote branch')
            remote_sha=line.split()[0]
            info.update({'configured':True,'repository':remote,'branch':branch,
                         'local_sha':local[:10], 'remote_sha':remote_sha[:10],
                         'available':remote_sha!=local})
        except (subprocess.SubprocessError,RuntimeError,FileNotFoundError) as exc:
            info['error']=str(exc)[:220]
        _CHECK_CACHE.update(time=now,data=info)
        return info


def update_status():
    path=STATE/'update-status.json'
    if not path.exists(): return {'state':'idle','detail':'No updates installed through the UI yet.'}
    try:
        status=json.loads(path.read_text())
    except (OSError, ValueError):
        return {'state':'unknown','detail':'Update status file could not be read.'}
    try:
        restarted=APP_STARTED_AT>float(status.get('at') or 0)
    except (TypeError,ValueError):
        restarted=False
    if status.get('state')=='success' and restarted:
        detail='Previous version restored and the website restarted.' if str(status.get('detail','')).startswith('Previous version restored') else 'Update installed and the website restarted.'
        return {**status,'state':'complete','detail':detail,'restarted_at':APP_STARTED_AT}
    return status


def write_status(state, detail):
    STATE.mkdir(parents=True,exist_ok=True)
    temp=STATE/'update-status.tmp'
    temp.write_text(json.dumps({'state':state,'detail':detail,'at':int(time.time())}))
    os.replace(temp,STATE/'update-status.json')


class App(BaseHTTPRequestHandler):
    server_version='AirspaceAnalytics/1.0'

    def log_message(self, format, *args):
        sys.stdout.write('[web] '+format % args+'\n')
        sys.stdout.flush()

    def send_json(self, result, code=200):
        body=json.dumps(result,default=str,allow_nan=False,separators=(',',':')).encode()
        self.send_response(code)
        self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Content-Length',str(len(body)))
        self.safe_headers()
        self.end_headers()
        self.wfile.write(body)

    def safe_headers(self):
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Frame-Options','SAMEORIGIN')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Security-Policy',
            "default-src 'self'; connect-src 'self'; img-src 'self' data: https://www.google.com https://*.gstatic.com https://raw.githubusercontent.com; "
            "style-src 'self' 'unsafe-inline'; script-src 'self'; font-src 'self'; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'self'")

    def _safe_run(self, handler):
        try:
            return handler()
        except (data.DataError, ValueError) as exc:
            self.send_json({'error':str(exc)},400)
        except BrokenPipeError:
            return
        except Exception as exc:
            print('[web] error:',repr(exc),flush=True)
            self.send_json({'error':'Internal website error. Check the airspace-analytics service logs.'},500)

    def get_query(self):
        if len(self.path) > 4096:
            raise ValueError('Request URL too long')
        path=urlsplit(self.path)
        return path.path, {k:v[-1] for k,v in parse_qs(path.query).items()}

    def do_GET(self):
        self._safe_run(self._get)

    def _get(self):
        path, q=self.get_query()
        if not path.startswith('/api/'):
            return self.static(path)
        if path=='/api/config':
            return self.send_json({'version':VERSION,'timezone':'Europe/London',
                'name':'Airspace Analytics','update_token_required':False})
        if path=='/api/live/terminal': return live_terminal.stream(self)
        if path=='/api/live/tracks':
            from . import contact_tracks
            return self.send_json(contact_tracks.read(q))
        if path=='/api/live/routes/cached': return self.send_json(live_route_cache.cached(q))
        if path=='/api/live/details': return self.send_json(live_details.details(q))
        if path=='/api/alerts': return self.send_json(alerts.snapshot())
        if path=='/api/app-updates': return self.send_json(app_updates.snapshot())
        if path.startswith(('/api/acars/','/api/tracker')) or path in ('/api/monitoring/network','/api/monitoring/system'):
            try:
                remote=ipaddress.ip_address(self.client_address[0])
                ranges=('127.0.0.0/8','10.0.0.0/8','172.16.0.0/12','192.168.0.0/16','100.64.0.0/10','::1/128','fc00::/7')
                if not any(remote in ipaddress.ip_network(prefix) for prefix in ranges):
                    return self.send_json({'error':'ACARS is only available on your trusted network'},403)
            except ValueError:
                return self.send_json({'error':'Invalid client address'},403)
        if path=='/api/monitoring/system': return self.send_json(system_status.snapshot())
        if path=='/api/performance': return self.send_json(performance_control.snapshot())
        if path=='/api/monitoring/network': return self.send_json({**network_status.snapshot(),'control':wifi_control.snapshot()})
        if path=='/api/tracker': return self.send_json(tracker.snapshot())
        if path=='/api/tracker/settings': return self.send_json(tracker.settings())
        if path=='/api/acars/settings': return self.send_json(acars.settings())
        if path=='/api/acars/session': return self.send_json(acars.read(q.get('id','')))
        if path=='/api/preferences': return self.send_json(shared_settings.read())
        if path=='/api/flights/records': return self.send_json(flights_log.read_cached(force=q.get('refresh')=='1'))
        if path=='/api/flights/live': return self.send_json(flights_cache.read(q.get('regs','')))
        if path=='/api/health': return self.send_json(data.health())
        if path=='/api/monitoring/healthchecks': return self.send_json(healthchecks.snapshot(refresh=q.get('refresh')=='1'))
        if path=='/api/overview': return self.send_json(data.overview())
        if path=='/api/filters': return self.send_json(data.filter_options())
        if path=='/api/analytics': return self.send_json(data.analyze(q))
        if path=='/api/exclusion-coverage': return self.send_json(data.exclusion_coverage(q))
        if path=='/api/patterns': return self.send_json(data.patterns(q))
        if path=='/api/compare': return self.send_json(data.compare(q))
        if path=='/api/aircraft': return self.send_json({'items':data.aircraft_search(q.get('q',''),int(q.get('limit','40')))})
        if path=='/api/aircraft/track': return self.send_json(aircraft_profile.track(q.get('hex',''),q.get('start',''),q.get('end','')))
        if path=='/api/aircraft/profile': return self.send_json(aircraft_profile.profile(q.get('hex',''),q.get('registration','')))
        if path=='/api/aircraft/reference/status':
            from . import reference_sources
            return self.send_json(reference_sources.status())
        if path=='/api/aircraft/skylink/status':
            from . import skylink_cache
            return self.send_json(skylink_cache.status())
        if path=='/api/aircraft/identity': return self.send_json({'aircraft':aircraft_profile.identity(q.get('hex',''),q.get('registration',''))})
        if path.startswith('/api/aircraft/'):
            return self.send_json(data.aircraft_detail(path.split('/')[-1]))
        if path=='/api/database/tables': return self.send_json({'tables':data.list_tables()})
        if path=='/api/database/rows':
            return self.send_json(data.table_rows(q.get('table','all_sightings'),int(q.get('page','1')),
                                                  int(q.get('limit','30')),q.get('q','')))
        if path=='/api/database/export': return self.export(q)
        if path=='/api/update/check': return self.send_json(version_info(q.get('refresh')=='1'))
        if path=='/api/update/status': return self.send_json(update_status())
        self.send_json({'error':'Unknown API endpoint'},404)

    def export(self,q):
        table=q.get('table','')
        if table not in data.PUBLIC_TABLES: raise data.DataError('Invalid table')
        rows=[]
        cols=[]
        for page in range(1,26):
            result=data.table_rows(table,page,200,q.get('q',''))
            cols=result['columns']
            rows.extend(result['rows'])
            if not result['has_more']:break
        output=io.StringIO()
        writer=csv.DictWriter(output, fieldnames=cols)
        writer.writeheader()
        # Spreadsheet programs can execute formulas inside exported cells.
        # Escape untrusted aircraft text without altering the source data.
        def spreadsheet_safe(value):
            if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@', '\t', '\r')):
                return '\'' + value
            return value
        writer.writerows({key:spreadsheet_safe(val) for key,val in row.items()} for row in rows)
        body=output.getvalue().encode('utf-8-sig')
        self.send_response(200)
        self.send_header('Content-Type','text/csv; charset=utf-8')
        self.send_header('Content-Disposition',f'attachment; filename="{table}-export.csv"')
        self.send_header('Content-Length',str(len(body)))
        self.safe_headers()
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self._safe_run(self._post)

    def alerts_post(self, path):
        """Same-origin, trusted-LAN-only control plane for personal alert rules."""
        if path not in ('/api/preferences','/api/alerts/rule','/api/alerts/delete','/api/alerts/ntfy','/api/alerts/test','/api/alerts/receiver','/api/alerts/receiver/check','/api/alerts/flyitaly','/api/alerts/flyitaly/check','/api/alerts/adsblol','/api/alerts/adsblol/check','/api/alerts/adsbfi/check','/api/alerts/avioadsb','/api/alerts/avioadsb/check','/api/alerts/adsbiq','/api/alerts/adsbiq/check','/api/alerts/opensky','/api/alerts/opensky/check','/api/alerts/planetrack','/api/alerts/planetrack/check','/api/alerts/mapflights','/api/alerts/mapflights/check','/api/alerts/flyoverhead','/api/alerts/flyoverhead/check','/api/alerts/airplaneslive/check','/api/alerts/adsbhub/check','/api/acars/search','/api/acars/track','/api/acars/key','/api/acars/check','/api/acars/stop','/api/tracker/action','/api/tracker/key','/api/aircraft/skylink/key','/api/app-updates/check','/api/app-updates/apps'):
            return self.send_json({'error':'Unknown endpoint'},404)
        origin=self.headers.get('Origin','')
        host=self.headers.get('Host','')
        fetch_site=self.headers.get('Sec-Fetch-Site','')
        if (origin and origin not in ('http://'+host,'https://'+host)) or fetch_site not in ('','same-origin','none'):
            return self.send_json({'error':'Cross-origin alert request blocked'},403)
        try:
            remote=ipaddress.ip_address(self.client_address[0])
            ranges=('127.0.0.0/8','10.0.0.0/8','172.16.0.0/12','192.168.0.0/16',
                    '100.64.0.0/10','::1/128','fc00::/7')
            if not any(remote in ipaddress.ip_network(prefix) for prefix in ranges):
                return self.send_json({'error':'Alert settings are only available on your trusted network'},403)
        except ValueError:
            return self.send_json({'error':'Invalid client address'},403)
        try:
            length=int(self.headers.get('Content-Length','0'))
        except ValueError:raise ValueError('Invalid request length')
        if length<0 or length>(65536 if path=='/api/preferences' else alerts.API_MAX):raise ValueError('Request too large')
        payload=json.loads(self.rfile.read(length)) if length else {}
        if not isinstance(payload,dict):raise ValueError('Expected a JSON object')
        if path=='/api/aircraft/skylink/key':
            if origin not in ('http://'+host,'https://'+host) or self.headers.get('X-Airspace-SkyLink')!='1' or self.headers.get('Content-Type','').split(';')[0]!='application/json':
                return self.send_json({'error':'SkyLink key changes require the local website'},403)
            try:
                hostname=urlsplit('http://'+host).hostname
                if hostname!='localhost' and not any(ipaddress.ip_address(hostname) in ipaddress.ip_network(prefix) for prefix in ranges):
                    raise ValueError()
            except (ValueError,TypeError):
                return self.send_json({'error':'Use the local or Tailscale IP address'},403)
            from . import skylink_cache
            return self.send_json(skylink_cache.save_key(payload))
        if path=='/api/preferences':
            return self.send_json(shared_settings.update(payload))
        if path=='/api/tracker/action': return self.send_json(tracker.mutate(payload))
        if path=='/api/tracker/key': return self.send_json(tracker.save_key(payload))
        if path=='/api/acars/search': return self.send_json(acars.search(payload))
        if path=='/api/acars/track': return self.send_json(acars.track(payload))
        if path=='/api/acars/key': return self.send_json(acars.save_key(payload.get('provider'),payload))
        if path=='/api/acars/check': return self.send_json(acars.test(payload.get('provider')))
        if path=='/api/acars/stop': return self.send_json(acars.stop(payload))
        if path=='/api/alerts/rule':
            return self.send_json({'ok':True,'id':alerts.save_rule(payload)})
        if path=='/api/alerts/delete':
            alerts.delete_rule(payload.get('id'))
            return self.send_json({'ok':True})
        if path=='/api/alerts/ntfy':
            alerts.save_notifier(payload)
            return self.send_json({'ok':True})
        if path=='/api/app-updates/apps':
            return self.send_json(app_updates.save_apps(payload))
        if path=='/api/app-updates/check':
            return self.send_json(app_updates.check_once(
                app_id=payload.get('app_id'),country=payload.get('country')))
        if path=='/api/alerts/adsbfi/check':
            return self.send_json(alerts.run_provider_test('adsbfi'))
        for provider in ('mapflights','flyoverhead'):
            if path=='/api/alerts/'+provider:
                alerts.save_provider_key(provider,payload)
                return self.send_json({'ok':True})
            if path=='/api/alerts/'+provider+'/check':
                return self.send_json(alerts.run_provider_test(provider))
        if path=='/api/alerts/planetrack':
            alerts.save_provider_key('planetrack',payload)
            return self.send_json({'ok':True})
        if path=='/api/alerts/planetrack/check':
            return self.send_json(alerts.run_provider_test('planetrack'))
        if path=='/api/alerts/opensky':
            alerts.save_provider_key('opensky',payload)
            return self.send_json({'ok':True})
        if path=='/api/alerts/opensky/check':
            return self.send_json(alerts.run_provider_test('opensky'))
        if path=='/api/alerts/adsbhub/check':
            return self.send_json(alerts.run_provider_test('adsbhub'))
        if path=='/api/alerts/airplaneslive/check':
            return self.send_json(alerts.run_provider_test('airplaneslive'))
        if path=='/api/alerts/adsbiq':
            alerts.save_provider_key('adsbiq',payload)
            return self.send_json({'ok':True})
        if path=='/api/alerts/adsbiq/check':
            return self.send_json(alerts.run_provider_test('adsbiq'))
        if path=='/api/alerts/avioadsb':
            alerts.save_provider_key('avioadsb',payload)
            return self.send_json({'ok':True})
        if path=='/api/alerts/avioadsb/check':
            return self.send_json(alerts.run_provider_test('avioadsb'))
        if path=='/api/alerts/adsblol':
            alerts.save_provider_key('adsblol',payload)
            return self.send_json({'ok':True})
        if path=='/api/alerts/adsblol/check':
            return self.send_json(alerts.run_provider_test('adsblol'))
        if path=='/api/alerts/flyitaly':
            alerts.save_provider_key('flyitaly',payload)
            return self.send_json({'ok':True})
        if path=='/api/alerts/flyitaly/check':
            return self.send_json(alerts.run_provider_test('flyitaly'))
        if path=='/api/alerts/receiver':
            alerts.save_receiver(payload)
            return self.send_json({'ok':True})
        if path=='/api/alerts/receiver/check':
            return self.send_json(alerts.check_receiver())
        if path=='/api/alerts/test':
            return self.send_json(alerts.send_test())

    def flights_post(self, path):
        """Same-origin, home-network-only mutations of the existing Google Sheet."""
        if path!='/api/flights/records':
            return self.send_json({'error':'Unknown flights endpoint'},404)
        host=self.headers.get('Host','')
        origin=self.headers.get('Origin','')
        fetch_site=self.headers.get('Sec-Fetch-Site','')
        if (origin and origin not in ('http://'+host,'https://'+host)) or fetch_site not in ('','same-origin','none'):
            return self.send_json({'error':'Cross-origin flight edit blocked'},403)
        try:
            remote=ipaddress.ip_address(self.client_address[0])
            ranges=('127.0.0.0/8','10.0.0.0/8','172.16.0.0/12',
                    '192.168.0.0/16','100.64.0.0/10','::1/128','fc00::/7')
            if not any(remote in ipaddress.ip_network(prefix) for prefix in ranges):
                return self.send_json({'error':'Flight editing is only available on your trusted network'},403)
        except ValueError:
            return self.send_json({'error':'Invalid client address'},403)
        try:length=int(self.headers.get('Content-Length','0'))
        except ValueError:raise ValueError('Invalid request length')
        if length<1 or length>MAX_POST:raise ValueError('Flight request too large')
        payload=json.loads(self.rfile.read(length))
        return self.send_json(flights_log.mutate(payload))

    def wifi_post(self):
        host=self.headers.get('Host','')
        origin=self.headers.get('Origin','')
        if origin not in ('http://'+host,'https://'+host) or self.headers.get('Sec-Fetch-Site','') not in ('','same-origin') or self.headers.get('X-Airspace-Wifi')!='1':
            return self.send_json({'error':'Cross-origin Wi-Fi request blocked'},403)
        try:
            remote=ipaddress.ip_address(self.client_address[0])
            hostname=urlsplit('http://'+host).hostname
            ranges=('127.0.0.0/8','10.0.0.0/8','172.16.0.0/12','192.168.0.0/16','100.64.0.0/10','::1/128','fc00::/7')
            if not any(remote in ipaddress.ip_network(p) for p in ranges):
                raise ValueError()
            if hostname!='localhost':
                address=ipaddress.ip_address(hostname)
                if not any(address in ipaddress.ip_network(p) for p in ranges):
                    raise ValueError()
        except (ValueError,TypeError):
            return self.send_json({'error':'Use the local or Tailscale IP address for Wi-Fi switching'},403)
        if self.headers.get('Content-Type','').split(';')[0]!='application/json':
            return self.send_json({'error':'Expected JSON'},415)
        length=int(self.headers.get('Content-Length','0'))
        if not 1<=length<=256:
            raise ValueError('Invalid Wi-Fi request size')
        payload=json.loads(self.rfile.read(length))
        if not isinstance(payload,dict) or payload.get('band') not in ('2.4','5'):
            raise ValueError('Choose 2.4 or 5 GHz')
        try:
            return self.send_json(wifi_control.request(payload['band']),202)
        except (OSError,RuntimeError) as exc:
            return self.send_json({'error':str(exc) if isinstance(exc,RuntimeError) else 'Wi-Fi helper unavailable. Complete the one-time setup.'},503)

    def performance_post(self):
        origin=self.headers.get('Origin',''); host=self.headers.get('Host',''); site=self.headers.get('Sec-Fetch-Site','')
        if (origin and origin not in ('http://'+host,'https://'+host)) or site not in ('','same-origin','none'):
            return self.send_json({'error':'Cross-origin performance request blocked'},403)
        try:
            remote=ipaddress.ip_address(self.client_address[0])
            ranges=('127.0.0.0/8','10.0.0.0/8','172.16.0.0/12','192.168.0.0/16','100.64.0.0/10','::1/128','fc00::/7')
            if not any(remote in ipaddress.ip_network(x) for x in ranges): return self.send_json({'error':'Performance controls are local-network only'},403)
        except ValueError: return self.send_json({'error':'Invalid client address'},403)
        if self.headers.get('Content-Type','').split(';')[0]!='application/json': return self.send_json({'error':'JSON content type required'},415)
        try: length=int(self.headers.get('Content-Length','0'))
        except ValueError: raise ValueError('Invalid request length')
        if length<0 or length>4096: raise ValueError('Request too large')
        payload=json.loads(self.rfile.read(length)) if length else {}
        if not isinstance(payload,dict): raise ValueError('Expected a JSON object')
        try: return self.send_json(performance_control.update(payload))
        except (OSError,RuntimeError) as exc: return self.send_json({'error':str(exc)[:240]},503)

    def _post(self):
        path, _=self.get_query()
        if path=='/api/performance': return self.performance_post()
        if path=='/api/monitoring/wifi': return self.wifi_post()
        if path.startswith('/api/flights/'):
            return self.flights_post(path)
        if path in ('/api/preferences','/api/aircraft/skylink/key','/api/app-updates/check','/api/app-updates/apps') or path.startswith(('/api/alerts/','/api/acars/','/api/tracker/')):
            return self.alerts_post(path)
        if path not in ('/api/update/apply','/api/update/rollback'):
            return self.send_json({'error':'Unknown endpoint'},404)
        # One-click updates are limited to loopback, home-LAN and Tailscale
        # clients. Cross-site requests cannot initiate even the fixed Git update.
        origin=self.headers.get('Origin','')
        host=self.headers.get('Host','')
        fetch_site=self.headers.get('Sec-Fetch-Site','')
        if (origin and origin not in ('http://'+host,'https://'+host)) or fetch_site not in ('','same-origin','none'):
            return self.send_json({'error':'Cross-origin update request blocked'},403)
        try:
            remote=ipaddress.ip_address(self.client_address[0])
            trusted_ranges=(
                '127.0.0.0/8','10.0.0.0/8','172.16.0.0/12',
                '192.168.0.0/16','100.64.0.0/10','::1/128','fc00::/7',
            )
            if not any(remote in ipaddress.ip_network(c) for c in trusted_ranges):
                return self.send_json({'error':'Updates are available from the local network only'},403)
        except ValueError:
            return self.send_json({'error':'Invalid client address'},403)
        if update_status().get('state') in ('running','queued'):
            status=update_status()
            if time.time()-status.get('at',0) < 300:
                return self.send_json({'error':'An update is already in progress'},409)
        if not version_info().get('configured'):
            return self.send_json({'error':'This installation is not linked to a GitHub repository'},400)
        action = 'rollback' if path.endswith('/rollback') else 'update'
        if action == 'rollback' and not (STATE/'previous-commit').exists():
            return self.send_json({'error':'No previous version has been recorded to restore.'},400)
        (STATE/'update-action.json').write_text(json.dumps({'action':action}))
        write_status('queued', 'Restoring previous version…' if action=='rollback' else 'Starting GitHub updater…')
        # A root-owned systemd .path unit observes ONLY this signal file.
        # No sudo/root process is launched by the web server; the updater
        # itself runs as this unprivileged user and restarts only our service.
        try:
            marker=STATE/'update-request'
            marker.write_text(str(time.time())+'\n')
            return self.send_json({'ok':True,'state':'queued'})
        except OSError as exc:
            write_status('failed','Could not request update: '+str(exc))
            return self.send_json({'error':'Updater could not be signalled'},503)

    def static(self, request_path):
        raw=unquote(request_path)
        if raw in ('/','/index.html'):
            dest=STATIC/'index.html'
        else:
            rel=raw.lstrip('/')
            if not rel or '\x00' in rel or '..' in Path(rel).parts:
                return self.send_json({'error':'Invalid path'},400)
            dest=(STATIC/rel).resolve()
            if STATIC.resolve() not in dest.parents:
                return self.send_json({'error':'Invalid path'},400)
        if not dest.is_file():
            # Client-side routing supports /explore etc.
            if re.fullmatch(r'/[a-z-]+',raw): dest=STATIC/'index.html'
            else: return self.send_json({'error':'Not found'},404)
        body=dest.read_bytes()
        mime=mimetypes.guess_type(str(dest))[0] or 'application/octet-stream'
        if dest.suffix=='.js': mime='text/javascript'
        self.send_response(200)
        self.send_header('Content-Type',mime+'; charset=utf-8' if mime.startswith('text/') else mime)
        self.send_header('Content-Length',str(len(body)))
        self.safe_headers()
        self.end_headers()
        self.wfile.write(body)


def run():
    host=os.environ.get('AIRSPACE_HOST','0.0.0.0')
    port=int(os.environ.get('AIRSPACE_PORT','8088'))
    ThreadingHTTPServer.daemon_threads=True
    server=ThreadingHTTPServer((host,port),App)
    alerts.start()
    app_updates.start()
    live_route_cache.start()
    from . import airframe_metadata
    airframe_metadata.start()
    from . import skylink_cache
    skylink_cache.start()
    from . import reference_sources
    reference_sources.start()
    flights_log.start_cache()
    flights_cache.start()
    acars.start()
    tracker.start()
    network_status.start()
    system_status.start()
    performance_control.start()
    data.start_warmup()
    print(f'Airspace Analytics v{VERSION} on http://{host}:{port}; Aerodrome DB {data.db_path()}',flush=True)
    try: server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt: pass
    finally: server.server_close()

if __name__=='__main__':
    run()
