#!/usr/bin/python3
"""Fixed, root-installed Wi-Fi operations. No arbitrary command or profile input."""
import fcntl
import json
import os
import re
import stat
import subprocess
import sys
import time
from pathlib import Path

IFACE = 'wlp2s0'
NAMES = {'2.4':'LightningFibre_F360_2.4GHz', '5':'LightningFibre_F360_5GHz'}
RECOVERY = Path('/usr/local/sbin/wifi-recovery.sh')
UNIT = 'wifi-recovery.service'
RUN = Path('/run/airspace-wifi')
PREF = Path('/etc/airspace-wifi/preferred')
STATUS = RUN / 'status.json'


def cmd(*args, timeout=5):
    return subprocess.run(args, capture_output=True, text=True, errors='replace',
                          timeout=timeout, env={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LC_ALL':'C'})


def nm(*args, timeout=5):
    r = cmd('/usr/bin/nmcli', *args, timeout=timeout)
    if r.returncode:
        # Only fixed commands and non-secret properties are used by this helper.
        detail = ' '.join((r.stderr or r.stdout or 'No error detail').split())[:350]
        message = 'nmcli '+ ' '.join(args) + ': ' + detail
        print(message, file=sys.stderr, flush=True)
        raise RuntimeError(message)
    return r.stdout.strip()


def atomic(path, text, mode=0o644):
    import tempfile
    fd, name = tempfile.mkstemp(prefix='.airspace-', dir=path.parent)
    try:
        with os.fdopen(fd,'w') as handle:
            handle.write(text)
            os.fchmod(handle.fileno(), mode)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def status(state, message, target):
    atomic(STATUS,json.dumps(dict(state=state,message=message,target=target,at=int(time.time()))))


def preferred():
    try:
        value = PREF.read_text().strip()
        return value if value in NAMES else None
    except OSError:
        return None


def profile(band):
    name = NAMES[band]
    uuid = nm('-g','connection.uuid','connection','show','id',name)
    if not re.fullmatch(r'[0-9a-fA-F-]{36}',uuid):
        raise RuntimeError('Saved Wi-Fi profile missing or ambiguous: '+name)
    if nm('-g','connection.type','connection','show','uuid',uuid) not in ('802-11-wireless','wifi'):
        raise RuntimeError('Saved profile is not Wi-Fi')
    return uuid


def prop(uuid, field):
    val = nm('-g',field,'connection','show','uuid',uuid)
    return '' if val == '--' else val


def modify(uuid, *args):
    nm('connection','modify','uuid',uuid,*args)


def activate(uuid):
    nm('--wait','60','connection','up','uuid',uuid,'ifname',IFACE,timeout=65)


def active_uuid():
    return nm('-g','GENERAL.CON-UUID','device','show',IFACE)


def band_for(freq):
    if 2400 <= freq < 2500:
        return '2.4'
    if 4900 <= freq < 5925:
        return '5'
    return None


def actual_band():
    for line in nm('-t','-f','IN-USE,FREQ','device','wifi','list','ifname',IFACE,'--rescan','no').splitlines():
        match = re.fullmatch(r'\*:(\d+)(?: MHz)?',line)
        if match:
            return band_for(int(match.group(1)))
    return None


def ping(host):
    try:
        return cmd('/usr/bin/ping','-4','-n','-I',IFACE,'-c','1','-W','2',host,timeout=4).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def internet():
    return ping('1.1.1.1') or ping('8.8.8.8')


def verified(uuid,target):
    if active_uuid() != uuid or actual_band() != target:
        return False
    ip = nm('-g','IP4.ADDRESS','device','show',IFACE)
    return bool(ip and ip != '--' and internet())


def wait_verified(uuid, target):
    """Allow DHCP, AP information and routing to settle after activation."""
    for attempt in range(3):
        if verified(uuid, target):
            return True
        if attempt < 2:
            time.sleep(2)
    return False


def recovery_text(original, target):
    """Modify only the known literal assignments, not the recovery algorithm."""
    other = '2.4' if target == '5' else '5'
    names = '|'.join(re.escape(n) for n in NAMES.values())
    def replace(key,name,text):
        return re.subn(r'^'+key+r'="(?:'+names+r')"[ \t]*$',key+'="'+name+'"',text,flags=re.M)
    text,p = replace('PRIMARY',NAMES[target],original)
    text,b = replace('BACKUP',NAMES[other],text)
    if p == b == 1:
        return text
    if p or b:
        raise RuntimeError('Unrecognized recovery configuration')
    text,count = replace('DEFAULT_PROFILE',NAMES[target],original)
    if count == 1:
        return text
    raise RuntimeError('Unrecognized recovery configuration')


def recovery_plan(target):
    service_state = cmd('/usr/bin/systemctl','is-active',UNIT).stdout.strip()
    running = service_state in ('active','activating','reloading')
    if RECOVERY.exists():
        info = RECOVERY.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise RuntimeError('Recovery script ownership or permissions unsafe')
        original = RECOVERY.read_text()
        return running, original, recovery_text(original,target), stat.S_IMODE(info.st_mode)
    if running:
        raise RuntimeError('Recovery service configuration not recognized')
    return False,None,None,None


def switch(target):
    other = '2.4' if target == '5' else '5'
    saved = {}
    previous = None
    original = None
    changed_recovery = False
    stopped = False
    activation_attempted = False
    priority_attempted = []
    success = False
    result = 'failed'
    message = 'Switch not attempted; existing connection retained.'
    try:
        uuid, other_uuid = profile(target), profile(other)
        previous = active_uuid()
        if previous not in (uuid,other_uuid):
            raise RuntimeError('Current connection is not one of the two saved Wi-Fi profiles')
        for u in (uuid,other_uuid):
            saved[u] = {f:prop(u,f) for f in ('connection.autoconnect-priority','connection.autoconnect')}
        running,original,new_recovery,mode = recovery_plan(target)
        if running:
            stopped = True
            if cmd('/usr/bin/systemctl','stop',UNIT,timeout=20).returncode:
                raise RuntimeError('Could not pause existing recovery service')
        # Activate the existing saved profile just as the desktop does.
        # Never rewrite its wireless band, channel, security or IP settings.
        if previous != uuid or not verified(uuid,target):
            activation_attempted = True
            activate(uuid)
            if not wait_verified(uuid,target):
                raise RuntimeError('Requested band or IPv4 internet connectivity not verified')
        for u, priority in ((uuid,'100'),(other_uuid,'50')):
            desired = {'connection.autoconnect':'yes','connection.autoconnect-priority':priority}
            if any(saved[u][key] != value for key,value in desired.items()):
                priority_attempted.append(u)
                modify(u,*[part for key,val in desired.items() for part in (key,val)])
        if new_recovery is not None and new_recovery != original:
            atomic(RECOVERY,new_recovery,mode)
            changed_recovery = True
        atomic(PREF,target+'\n')
        success = True
        result = 'success'
        message = 'Connected to '+target+' GHz; internet ping verified. Preference saved.'
    except (OSError,RuntimeError,subprocess.SubprocessError) as exc:
        message = str(exc) if isinstance(exc,RuntimeError) else 'Wi-Fi operation timed out or failed: '+str(exc)[:350]
        print(message,file=sys.stderr,flush=True)
        if activation_attempted or priority_attempted or changed_recovery:
            restored = True
            for u in priority_attempted:
                values = saved[u]
                try:
                    modify(u,*[part for key,val in values.items() for part in (key,val)])
                except Exception:
                    restored = False
            if changed_recovery:
                try:
                    atomic(RECOVERY,original,mode)
                except Exception:
                    restored = False
            try:
                previous_band = target if previous == uuid else other
                # Avoid interrupting a healthy fallback unnecessarily.
                if not verified(previous,previous_band):
                    if activation_attempted:
                        activate(previous)
                    connection_restored = wait_verified(previous,previous_band)
                else:
                    connection_restored = True
                restored = restored and connection_restored
            except Exception as rollback_error:
                print('Wi-Fi rollback: '+str(rollback_error),file=sys.stderr,flush=True)
                restored = False
            result = 'reverted' if restored else 'rollback_failed'
            message += '; previous Wi-Fi profile restored.' if restored else '; rollback could not be verified. Check laptop locally.'
    finally:
        if stopped:
            try:
                if cmd('/usr/bin/systemctl','start',UNIT,timeout=20).returncode:
                    raise RuntimeError()
            except Exception:
                message += ' Existing Wi-Fi recovery service could not be restarted.'
                if success:
                    result = 'warning'
        status(result,message,target)


def target_visible(target):
    ssid = prop(profile(target),'802-11-wireless.ssid')
    for line in nm('-t','-e','no','-f','SSID,FREQ,SIGNAL','device','wifi','list','ifname',IFACE,'--rescan','no').splitlines():
        parts = line.rsplit(':',2)
        if len(parts) != 3 or parts[0] != ssid:
            continue
        try:
            if band_for(int(parts[1].split()[0])) == target and int(parts[2]) >= 45:
                return True
        except (ValueError,IndexError):
            continue
    return False


def retry_target():
    target = preferred()
    if target is None:
        return None
    try:
        other = '2.4' if target == '5' else '5'
        if active_uuid() != profile(other) or actual_band() != other:
            return None
        if not target_visible(target) or not internet():
            return None
        if STATUS.exists() and time.time()-STATUS.stat().st_mtime < 1800:
            return None
        return target
    except (RuntimeError,OSError,subprocess.SubprocessError):
        return None


def main():
    retry = sys.argv[1:] == ['--retry']
    if not retry:
        # The only accepted commands are literal band choices, via a private Unix socket.
        target = {b'2.4\n':'2.4',b'5\n':'5'}.get(sys.stdin.buffer.readline(16))
        if target is None:
            print('invalid',flush=True)
            return
    with (RUN/'lock').open('a') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            if not retry:
                print('busy',flush=True)
            return
        if retry:
            target = retry_target()
            if target is None:
                return
        status('switching','Switch requested; connection may briefly drop.',target)
        if not retry:
            try:
                print('accepted',flush=True)
            except BrokenPipeError:
                pass
            time.sleep(1)
        switch(target)


if __name__ == '__main__':
    main()
