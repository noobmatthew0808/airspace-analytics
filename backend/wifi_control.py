"""Unprivileged client for the separately installed fixed Wi-Fi helper."""
import json
import socket
import stat
from pathlib import Path

SOCKET = Path('/run/airspace-wifi/control.sock')
STATUS = SOCKET.parent / 'status.json'
PREF = Path('/etc/airspace-wifi/preferred')


def snapshot():
    try:
        enabled = stat.S_ISSOCK(SOCKET.stat().st_mode)
    except OSError:
        enabled = False
    try:
        preferred = PREF.read_text().strip()
        if preferred not in ('2.4','5'):
            preferred = None
    except OSError:
        preferred = None
    try:
        last = json.loads(STATUS.read_text())
        if not isinstance(last,dict):
            last = None
    except (OSError,ValueError):
        last = None
    return {'enabled':enabled,'preferred':preferred,'last':last}


def request(target):
    if target not in ('2.4','5'):
        raise ValueError('Choose 2.4 or 5 GHz')
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as conn:
        conn.settimeout(4)
        conn.connect(str(SOCKET))
        conn.sendall((target+'\n').encode('ascii'))
        result = conn.recv(64).strip()
    if result == b'accepted':
        return {'ok':True,'state':'switching'}
    if result == b'busy':
        raise RuntimeError('Another Wi-Fi switch is in progress')
    raise RuntimeError('Wi-Fi helper did not accept request')
