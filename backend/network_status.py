"""Passive Wi-Fi readings and bounded connectivity probes; no network changes."""
import json
import os
import subprocess
import threading
import time
from pathlib import Path

INTERFACE = 'wlp2s0'
STATE = Path(__file__).resolve().parents[1] / '.airspace-state' / 'network-history.json'
INTERVAL = 10
_lock = threading.Lock()
_current = None
_history = []
_started = False
_last_saved = 0


def _command(*args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, errors='replace',
                                timeout=3, env={**os.environ, 'LC_ALL': 'C'})
        return result.returncode, result.stdout
    except (OSError, subprocess.SubprocessError):
        return None, ''


def _split(line):
    parts, value, escaped = [], '', False
    for ch in line:
        if escaped:
            value += ch
            escaped = False
        elif ch == '\\':
            escaped = True
        elif ch == ':':
            parts.append(value)
            value = ''
        else:
            value += ch
    parts.append(value)
    return parts


def _number(value):
    try:
        return int(value.split()[0])
    except (ValueError, IndexError, AttributeError):
        return None


def band(freq):
    if freq is None:
        return None
    if 2400 <= freq < 2500:
        return '2.4 GHz'
    if 4900 <= freq < 5925:
        return '5 GHz'
    if 5925 <= freq <= 7125:
        return '6 GHz'
    return None


def _signal_dbm():
    try:
        for line in Path('/proc/net/wireless').read_text().splitlines():
            if line.strip().startswith(INTERFACE + ':'):
                return int(float(line.split(':', 1)[1].split()[2]))
    except (OSError, ValueError, IndexError):
        pass
    return None


def _ping(target):
    if not target:
        return 'unknown'
    code, _ = _command('ping', '-4', '-n', '-I', INTERFACE, '-c', '1', '-W', '1', target)
    return 'reachable' if code == 0 else 'no_reply' if code == 1 else 'unknown'


def sample():
    row = dict(at=int(time.time()), interface=INTERFACE, wifi='unknown', ssid=None,
               frequency_mhz=None, band=None, channel=None, signal_percent=None,
               signal_dbm=None, ip=None, gateway=None, gateway_status='unknown',
               internet='unknown')
    code, output = _command('nmcli', '-t', '-f', 'GENERAL.STATE,IP4.ADDRESS,IP4.GATEWAY',
                            'device', 'show', INTERFACE)
    if code != 0:
        return row
    fields = {}
    for line in output.splitlines():
        key, sep, value = line.partition(':')
        if sep:
            fields[key] = value
    state = _number(fields.get('GENERAL.STATE'))
    if state != 100:
        if state is not None:
            row['wifi'] = 'disconnected' if state <= 30 or state >= 110 else 'connecting'
        return row
    row['wifi'] = 'connected'
    ip = fields.get('IP4.ADDRESS[1]', '').split('/')[0]
    gw = fields.get('IP4.GATEWAY', '')
    row['ip'] = ip if ip and ip != '--' else None
    row['gateway'] = gw if gw and gw != '--' else None
    code, output = _command('nmcli', '-t', '-f', 'IN-USE,SSID,FREQ,CHAN,SIGNAL',
                            'device', 'wifi', 'list', 'ifname', INTERFACE, '--rescan', 'no')
    if code == 0:
        for line in output.splitlines():
            parts = _split(line)
            if len(parts) == 5 and parts[0] == '*':
                freq = _number(parts[2])
                row.update(ssid=parts[1] or None, frequency_mhz=freq, band=band(freq),
                           channel=_number(parts[3]), signal_percent=_number(parts[4]))
                break
    row['signal_dbm'] = _signal_dbm()
    if row['ip']:
        row['gateway_status'] = _ping(row['gateway'])
        first = _ping('1.1.1.1')
        second = _ping('8.8.8.8') if first != 'reachable' else first
        row['internet'] = ('reachable' if 'reachable' in (first, second) else
                           'no_reply' if first == second == 'no_reply' else 'unknown')
    return row


def _signature(row):
    return tuple(row.get(k) for k in ('wifi', 'ssid', 'band', 'gateway_status', 'internet'))


def record(history, row, new_session=False):
    """Keep observed segments only; never bridge a monitoring gap or reboot."""
    at = row['at']
    if (history and not new_session and 0 <= at-history[-1]['last_seen'] <= 35
            and _signature(history[-1]) == _signature(row)):
        history[-1]['last_seen'] = at
    else:
        history.append({**row, 'started_at': at, 'last_seen': at})
    del history[:-500]


def _read():
    try:
        rows = json.loads(STATE.read_text())
        if isinstance(rows, list):
            return [r for r in rows[-500:] if isinstance(r, dict)
                    and isinstance(r.get('started_at'), int)
                    and isinstance(r.get('last_seen'), int)]
    except (OSError, ValueError):
        pass
    return []


def _save(rows):
    STATE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = STATE.with_suffix('.tmp')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as stream:
        json.dump(rows, stream, ensure_ascii=False)
    os.replace(tmp, STATE)


def _worker():
    global _current, _history, _last_saved
    first = True
    while True:
        before = time.monotonic()
        try:
            row = sample()
            with _lock:
                changed = first or not _history or _signature(_history[-1]) != _signature(row)
                record(_history, row, new_session=first)
                first = False
                _current = row
                if changed or before - _last_saved >= 60:
                    _save(_history)
                    _last_saved = before
        except Exception as exc:
            print('[network] monitor error:', type(exc).__name__, flush=True)
        time.sleep(max(1, INTERVAL - (time.monotonic() - before)))


def start():
    global _started, _history
    with _lock:
        if _started:
            return
        _started = True
        _history = _read()
    threading.Thread(target=_worker, name='network-monitor', daemon=True).start()


def snapshot():
    with _lock:
        now = int(time.time())
        row = dict(_current) if _current else None
        return {'current': row, 'stale': not row or now-row['at'] > 35,
                'history': [dict(r) for r in reversed(_history[-30:])],
                'interval_seconds': INTERVAL}
