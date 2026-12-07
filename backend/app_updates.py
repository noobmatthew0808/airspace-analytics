"""Cached Apple App Store release monitoring for user-configured app links."""
from __future__ import annotations

import json
import re
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from . import alerts

APP_ID = "6759628645"
COUNTRY = "gb"
APP_STORE_URL = f"https://apps.apple.com/gb/app/flightdeck-flight-tracker/id{APP_ID}"
CHECK_SECONDS = 600
_STATE_KEY = "app_store_flightdeck_version"  # Preserve the existing FlightDeck baseline.
_APPS_KEY = "app_store_monitored_apps"
_MAX_APPS = 25
_lock = threading.RLock()
_started = False

_status = {
    "app": "FlightDeck – Flight Tracker",
    "app_id": APP_ID,
    "country": COUNTRY,
    "url": APP_STORE_URL,
    "version": None,
    "release_date": None,
    "release_notes": "",
    "checked_at": None,
    "last_notified_version": None,
    "error": "Waiting for first App Store check",
}
_statuses = {f"{COUNTRY}:{APP_ID}": _status}


def _app_key(app):
    return f"{app['country']}:{app['app_id']}"


def _fallback_name(app_id, url):
    match = re.search(r"/app/([^/]+)/id\d+", url, re.IGNORECASE)
    if match:
        return match.group(1).replace("-", " ").replace("_", " ").title()
    return f"App {app_id}"


def _parse_store_link(value):
    if not isinstance(value, str) or len(value) > 512:
        raise ValueError("Paste a valid Apple App Store link")
    value = value.strip()
    try:
        parsed = urlsplit(value)
    except ValueError as exc:
        raise ValueError("Paste a valid Apple App Store link") from exc
    try:
        has_port = parsed.port is not None
    except ValueError as exc:
        raise ValueError("App Store links must use the standard Apple website address") from exc
    if (parsed.scheme.lower() != "https" or parsed.hostname != "apps.apple.com"
            or parsed.username or parsed.password or has_port):
        raise ValueError("App links must come from https://apps.apple.com")
    match = re.search(r"/id(\d{5,20})(?:$|/)", parsed.path, re.IGNORECASE)
    if not match:
        raise ValueError("The App Store link must include its numeric app ID")
    parts = [part for part in parsed.path.split("/") if part]
    country = parts[0].lower() if parts and re.fullmatch(r"[a-zA-Z]{2}", parts[0]) else COUNTRY
    app_id = match.group(1)
    url = f"https://apps.apple.com/{country}/app/id{app_id}"
    return {"app_id": app_id, "country": country, "url": url,
            "label": _fallback_name(app_id, parsed.path)}


def _normalise_apps(value):
    if not isinstance(value, list) or len(value) > _MAX_APPS:
        raise ValueError(f"Track up to {_MAX_APPS} App Store links")
    apps = []
    seen = set()
    for item in value:
        url = item if isinstance(item, str) else item.get("url") if isinstance(item, dict) else None
        app = _parse_store_link(url)
        key = _app_key(app)
        if key in seen:
            continue
        seen.add(key)
        apps.append(app)
    return apps


def configured_apps():
    """Return configured store links, keeping FlightDeck as the original default."""
    with alerts._lock, alerts.connect() as conn:
        row = conn.execute("SELECT value FROM config WHERE key=?", (_APPS_KEY,)).fetchone()
    if row is None:
        return [{"app_id": APP_ID, "country": COUNTRY, "url": APP_STORE_URL,
                 "label": "FlightDeck"}]
    try:
        return _normalise_apps(json.loads(row["value"]))
    except (TypeError, ValueError, json.JSONDecodeError):
        return [{"app_id": APP_ID, "country": COUNTRY, "url": APP_STORE_URL,
                 "label": "FlightDeck"}]


def save_apps(payload):
    """Save App Store URLs without modifying dashboard links or alert settings."""
    if not isinstance(payload, dict):
        raise ValueError("Invalid App Store settings")
    apps = _normalise_apps(payload.get("apps"))
    with alerts._lock, alerts.connect() as conn:
        conn.execute("INSERT OR REPLACE INTO config(key,value) VALUES(?,?)",
                     (_APPS_KEY, json.dumps(apps, separators=(",", ":"))))
    return snapshot()


def _lookup(opener=urlopen, app=None):
    app = app or {"app_id": APP_ID, "country": COUNTRY, "url": APP_STORE_URL,
                  "label": "FlightDeck"}
    lookup_url = "https://itunes.apple.com/lookup?" + urlencode({
        "id": app["app_id"], "country": app["country"]})
    request = Request(lookup_url, headers={
        "User-Agent": "AirspaceAnalytics/1.10",
        "Accept": "application/json",
    })
    with opener(request, timeout=10) as response:
        if response.status < 200 or response.status >= 300:
            raise OSError(f"Apple Lookup API returned HTTP {response.status}")
        payload = json.loads(response.read(1024 * 1024).decode("utf-8"))
    if payload.get("resultCount") != 1 or not payload.get("results"):
        raise ValueError(f"{app['country'].upper()} App Store did not return {app.get('label') or 'this app'}")
    item = payload["results"][0]
    version = str(item.get("version") or "").strip()
    if not version:
        raise ValueError("Apple did not return an app version")
    returned_id = str(item.get("trackId") or app["app_id"])
    if returned_id != str(app["app_id"]):
        raise ValueError("Apple returned a different app than the selected link")
    return {
        "app": str(item.get("trackName") or app.get("label") or f"App {app['app_id']}"),
        "app_id": app["app_id"],
        "country": app["country"],
        # Keep notification links on the validated Apple URL the user supplied.
        # The Lookup API's optional display URL is response data and is not
        # needed to open the same listing.
        "url": app["url"],
        "version": version,
        "release_date": str(item.get("currentVersionReleaseDate") or ""),
        "release_notes": str(item.get("releaseNotes") or "")[:4000],
    }


def _version_key(app):
    if app["app_id"] == APP_ID and app["country"] == COUNTRY:
        return _STATE_KEY
    return f"app_store_{app['country']}_{app['app_id']}_version"


def _stored_version(app=None):
    app = app or {"app_id": APP_ID, "country": COUNTRY}
    with alerts._lock, alerts.connect() as conn:
        row = conn.execute("SELECT value FROM config WHERE key=?", (_version_key(app),)).fetchone()
        return row["value"] if row else ""


def _store_version(version, app=None):
    app = app or {"app_id": APP_ID, "country": COUNTRY}
    with alerts._lock, alerts.connect() as conn:
        conn.execute("INSERT OR REPLACE INTO config(key,value) VALUES(?,?)",
                     (_version_key(app), version))


def _notify(release, opener=urlopen):
    with alerts._lock, alerts.connect() as conn:
        public, token = alerts.notifier(conn)
    if not public["topic"]:
        raise RuntimeError("Existing ntfy topic is not configured in Alerts settings")
    notes = " ".join(release["release_notes"].split())
    label = "FlightDeck" if release["app_id"] == APP_ID else release["app"]
    body = f"{label} {release['version']} is now available."
    if notes:
        body += "\n\n" + notes[:1200]
    body += "\n\nTap to open the App Store listing."
    headers = {
        "Title": "FlightDeck update available" if release["app_id"] == APP_ID else "App Store update available",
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


def _initial_status(app):
    return {
        **app,
        "app": app.get("label") or f"App {app['app_id']}",
        "version": None,
        "release_date": None,
        "release_notes": "",
        "checked_at": None,
        "last_notified_version": None,
        "error": "Waiting for first App Store check",
    }


def _status_for(app):
    key = _app_key(app)
    status = _statuses.get(key)
    if status is None:
        status = _initial_status(app)
        _statuses[key] = status
    return status


def _check_app(app, opener):
    status = _status_for(app)
    try:
        release = _lookup(opener, app)
        previous = _stored_version(app)
        notified = status.get("last_notified_version")
        if not previous:
            # First check establishes a baseline; it must not generate a false alert.
            _store_version(release["version"], app)
        elif previous != release["version"]:
            _notify(release, opener)
            _store_version(release["version"], app)
            notified = release["version"]
        status.update(release)
        status.update({
            "checked_at": int(time.time()),
            "last_notified_version": notified,
            "error": None,
        })
    except (OSError, HTTPError, URLError, ValueError, RuntimeError,
            json.JSONDecodeError) as exc:
        status["checked_at"] = int(time.time())
        status["error"] = str(exc)[:240]
    return dict(status)


def check_once(opener=urlopen, app_id=None, country=None):
    """Refresh all monitored apps, or one selected app, and return cached results."""
    with _lock:
        apps = configured_apps()
        if app_id is not None:
            match = next((app for app in apps if app["app_id"] == str(app_id)
                          and app["country"] == str(country or COUNTRY).lower()), None)
            if match is None:
                raise ValueError("This App Store link is not being monitored")
            apps = [match]
        for app in apps:
            _check_app(app, opener)
    return snapshot()


def snapshot():
    with _lock:
        apps = configured_apps()
        values = [dict(_status_for(app)) for app in apps]
        # Keep the original FlightDeck response fields for existing integrations.
        result = dict(_status)
        result["apps"] = values
        return result


def start():
    global _started
    if _started:
        return
    _started = True

    def worker():
        while True:
            check_once()
            time.sleep(CHECK_SECONDS)

    threading.Thread(target=worker, name="app-store-monitor", daemon=True).start()
