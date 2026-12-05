"""FlightDeck App Store release monitor using the existing Airspace ntfy configuration."""
from __future__ import annotations

import json
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from . import alerts

APP_ID = "6759628645"
COUNTRY = "gb"
APP_STORE_URL = f"https://apps.apple.com/gb/app/flightdeck-flight-tracker/id{APP_ID}"
LOOKUP_URL = "https://itunes.apple.com/lookup?" + urlencode({"id": APP_ID, "country": COUNTRY})
CHECK_SECONDS = 600
_STATE_KEY = "app_store_flightdeck_version"
_lock = threading.RLock()
_started = False
_status = {
    "app": "FlightDeck – Flight Tracker",
    "app_id": APP_ID,
    "url": APP_STORE_URL,
    "version": None,
    "release_date": None,
    "release_notes": "",
    "checked_at": None,
    "last_notified_version": None,
    "error": "Waiting for first App Store check",
}


def _lookup(opener=urlopen):
    request = Request(LOOKUP_URL, headers={
        "User-Agent": "AirspaceAnalytics/1.10",
        "Accept": "application/json",
    })
    with opener(request, timeout=10) as response:
        if response.status < 200 or response.status >= 300:
            raise OSError(f"Apple Lookup API returned HTTP {response.status}")
        payload = json.loads(response.read(1024 * 1024).decode("utf-8"))
    if payload.get("resultCount") != 1 or not payload.get("results"):
        raise ValueError("FlightDeck was not returned by the UK App Store")
    item = payload["results"][0]
    version = str(item.get("version") or "").strip()
    if not version:
        raise ValueError("Apple did not return a FlightDeck version")
    return {
        "app": str(item.get("trackName") or "FlightDeck – Flight Tracker"),
        "app_id": APP_ID,
        "url": str(item.get("trackViewUrl") or APP_STORE_URL),
        "version": version,
        "release_date": str(item.get("currentVersionReleaseDate") or ""),
        "release_notes": str(item.get("releaseNotes") or "")[:4000],
    }


def _stored_version():
    with alerts._lock, alerts.connect() as conn:
        row = conn.execute("SELECT value FROM config WHERE key=?", (_STATE_KEY,)).fetchone()
        return row["value"] if row else ""


def _store_version(version):
    with alerts._lock, alerts.connect() as conn:
        conn.execute("INSERT OR REPLACE INTO config(key,value) VALUES(?,?)", (_STATE_KEY, version))


def _notify(release, opener=urlopen):
    with alerts._lock, alerts.connect() as conn:
        public, token = alerts.notifier(conn)
    if not public["topic"]:
        raise RuntimeError("Existing ntfy topic is not configured in Alerts settings")
    notes = " ".join(release["release_notes"].split())
    body = f"FlightDeck {release['version']} is now available."
    if notes:
        body += "\n\n" + notes[:1200]
    body += "\n\nTap to open the UK App Store listing."
    headers = {
        "Title": "FlightDeck update available",
        "Priority": "4",
        "Click": release["url"],
        "Content-Type": "text/plain; charset=utf-8",
    }
    if token:
        headers["Authorization"] = "Bearer " + token
    request = Request(public["server"] + "/" + public["topic"], body.encode("utf-8"),
                      headers=headers, method="POST")
    with opener(request, timeout=8) as response:
        if response.status < 200 or response.status >= 300:
            raise OSError(f"ntfy returned HTTP {response.status}")


def check_once(opener=urlopen):
    """Check Apple's UK listing; notify only after a previously recorded version changes."""
    with _lock:
        try:
            release = _lookup(opener)
            previous = _stored_version()
            notified = _status.get("last_notified_version")
            if not previous:
                # First run establishes a baseline; it must not generate a false update alert.
                _store_version(release["version"])
            elif previous != release["version"]:
                _notify(release, opener)
                _store_version(release["version"])
                notified = release["version"]
            _status.update(release)
            _status.update({
                "checked_at": int(time.time()),
                "last_notified_version": notified,
                "error": None,
            })
        except (OSError, HTTPError, URLError, ValueError, RuntimeError, json.JSONDecodeError) as exc:
            _status["checked_at"] = int(time.time())
            _status["error"] = str(exc)[:240]
        return snapshot()


def snapshot():
    with _lock:
        return dict(_status)


def start():
    global _started
    if _started:
        return
    _started = True

    def worker():
        while True:
            check_once()
            time.sleep(CHECK_SECONDS)

    threading.Thread(target=worker, name="flightdeck-app-store-monitor", daemon=True).start()
