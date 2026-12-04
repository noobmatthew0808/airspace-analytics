"""Read-only host monitoring; no fan, power, network or feeder controls."""
import json
import os
from pathlib import Path
import subprocess
import threading
import time

THERMAL = Path('/sys/class/thermal')
HWMON = Path('/sys/class/hwmon')
PROC = Path('/proc')
STATE = Path(__file__).resolve().parents[1] / '.airspace-state' / 'system-history.json'
INTERVAL = 10
HISTORY_INTERVAL = 60
RETENTION = 24 * 3600
_lock = threading.Lock()
_current = None
_history = []
_started = False


def _read(path):
    try:
        return path.read_text().strip()
    except OSError:
        return ''


def cpu_temperature(root=None):
    root = THERMAL if root is None else root
    values = []
    for zone in root.glob('thermal_zone*'):
        if _read(zone / 'type') != 'x86_pkg_temp':
            continue
        try:
            value = int(_read(zone / 'temp')) / 1000
            if -20 <= value <= 125:
                values.append(value)
        except ValueError:
            pass
    return max(values) if values else None


def cpu_counters(root=None):
    root = PROC if root is None else root
    try:
        fields = _read(root / 'stat').splitlines()[0].split()
        if fields[0] != 'cpu' or len(fields) < 5:
            return None
        counts = [int(x) for x in fields[1:9]]
        return sum(counts), counts[3] + (counts[4] if len(counts) > 4 else 0)
    except (ValueError, IndexError):
        return None


def cpu_percent(previous, current):
    if previous is None or current is None:
        return None
    total = current[0] - previous[0]
    idle = current[1] - previous[1]
    if total <= 0 or not 0 <= idle <= total:
        return None
    return round(100 * (total - idle) / total, 1)


def memory(root=None):
    root = PROC if root is None else root
    fields = {}
    for line in _read(root / 'meminfo').splitlines():
        key, _, value = line.partition(':')
        if key in ('MemTotal', 'MemAvailable'):
            try:
                fields[key] = int(value.split()[0]) * 1024
            except (ValueError, IndexError):
                pass
    total, available = fields.get('MemTotal'), fields.get('MemAvailable')
    if total and available is not None and 0 <= available <= total:
        return {'used_bytes': total - available, 'total_bytes': total,
                'percent': round(100 * (total - available) / total, 1)}
    return None


def fan_speeds(root=None):
    root = HWMON if root is None else root
    result = []
    for path in sorted(root.glob('hwmon*/fan*_input')):
        try:
            rpm = int(_read(path))
            if rpm >= 0:
                result.append(rpm)
        except ValueError:
            pass
    return result


def power_profile():
    try:
        p = subprocess.run(['powerprofilesctl', 'get'], capture_output=True,
                           text=True, timeout=2, check=True)
        value = p.stdout.strip()
        return value if value in ('performance', 'balanced', 'power-saver') else None
    except (OSError, subprocess.SubprocessError):
        return None


def trim_history(rows, now):
    return [r for r in rows if isinstance(r, dict)
            and type(r.get('at')) is int and now - RETENTION <= r['at'] <= now
            and type(r.get('temperature_c')) in (int, float)
            and -20 <= r['temperature_c'] <= 125][-1441:]


def _load():
    try:
        rows = json.loads(STATE.read_text())
        if isinstance(rows, list):
            return trim_history(rows, int(time.time()))
    except (OSError, ValueError):
        pass
    return []


def _save(rows):
    STATE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = STATE.with_suffix('.tmp')
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as out:
        json.dump(rows, out, separators=(',', ':'))
    os.replace(tmp, STATE)


def _worker():
    global _current, _history
    previous = cpu_counters()
    profile, last_profile, last_saved = None, None, None
    while True:
        before = time.monotonic()
        try:
            counters = cpu_counters()
            if last_profile is None or before - last_profile >= 60:
                profile = power_profile()
                last_profile = before
            row = {'at': int(time.time()), 'temperature_c': cpu_temperature(),
                   'cpu_percent': cpu_percent(previous, counters),
                   'memory': memory(), 'power_profile': profile, 'fan_rpm': fan_speeds()}
            previous = counters
            to_save = None
            with _lock:
                _current = row
                if last_saved is None or before - last_saved >= HISTORY_INTERVAL:
                    if row['temperature_c'] is not None:
                        _history.append({'at': row['at'], 'temperature_c': row['temperature_c']})
                    _history = trim_history(_history, row['at'])
                    to_save = list(_history)
                    last_saved = before
            if to_save is not None:
                _save(to_save)
        except Exception as exc:
            print('[system] monitor error:', type(exc).__name__, flush=True)
        time.sleep(max(1, INTERVAL - (time.monotonic() - before)))


def start():
    global _started, _history
    with _lock:
        if _started:
            return
        _started = True
        _history = _load()
    threading.Thread(target=_worker, name='system-monitor', daemon=True).start()


def snapshot():
    now = int(time.time())
    with _lock:
        row = dict(_current) if _current else None
        return {'current': row, 'stale': row is None or not 0 <= now-row['at'] <= 35,
                'history': trim_history(_history, now), 'interval_seconds': INTERVAL}
