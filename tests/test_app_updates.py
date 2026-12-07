"""FlightDeck App Store monitor tests; all HTTP and ntfy calls are mocked."""
import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from backend import alerts, app_updates


class FakeResponse:
    status = 200
    def __init__(self, payload=b""):
        self.payload = payload
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def read(self, limit=-1):
        return self.payload[:limit]


class TestFlightDeckUpdates(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "alerts.sqlite3"
        self.db_patch = patch.object(alerts, "DB_PATH", self.db)
        self.db_patch.start()
        self.status_patch = patch.dict(app_updates._status, {
            "version": None, "release_date": None, "release_notes": "",
            "checked_at": None, "last_notified_version": None,
            "error": "Waiting",
        })
        self.status_patch.start()
        self.addCleanup(self.status_patch.stop)
        self.addCleanup(self.db_patch.stop)
        self.addCleanup(self.tmp.cleanup)
        self.calls = []
        def opener(request, timeout=0):
            self.calls.append(request)
            if request.full_url.startswith("https://itunes.apple.com/"):
                return FakeResponse(json.dumps({"resultCount": 1, "results": [{
                    "trackName": "FlightDeck – Flight Tracker",
                    "trackViewUrl": app_updates.APP_STORE_URL,
                    "version": self.version,
                    "currentVersionReleaseDate": "2026-12-05T10:00:00Z",
                    "releaseNotes": "Quality improvements",
                }]}).encode())
            return FakeResponse()
        self.opener = opener
        self.version = "2.3"

    def test_first_check_sets_baseline_without_notification(self):
        result = app_updates.check_once(self.opener)
        self.assertEqual(result["version"], "2.3")
        self.assertIsNone(result["error"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(app_updates._stored_version(), "2.3")

    def test_version_change_notifies_using_existing_ntfy_credentials(self):
        alerts.save_notifier({"server": "https://ntfy.sh", "topic": "existing_topic", "token": "secret"})
        app_updates._store_version("2.2.1")
        result = app_updates.check_once(self.opener)
        self.assertEqual(result["version"], "2.3")
        self.assertEqual(result["last_notified_version"], "2.3")
        self.assertEqual(app_updates._stored_version(), "2.3")
        push = self.calls[-1]
        self.assertEqual(push.full_url, "https://ntfy.sh/existing_topic")
        self.assertEqual(push.get_header("Authorization"), "Bearer secret")
        self.assertEqual(push.get_header("Click"), app_updates.APP_STORE_URL)
        self.assertIn(b"FlightDeck 2.3 is now available", push.data)

    def test_failed_notification_does_not_advance_saved_version(self):
        alerts.save_notifier({"topic": ""})
        app_updates._store_version("2.2.1")
        result = app_updates.check_once(self.opener)
        self.assertIn("ntfy topic", result["error"])
        self.assertEqual(app_updates._stored_version(), "2.2.1")


class TestMultipleAppStoreLinks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "alerts.sqlite3"
        self.db_patch = patch.object(alerts, "DB_PATH", self.db)
        self.db_patch.start()
        self.addCleanup(self.db_patch.stop)
        self.addCleanup(self.tmp.cleanup)
        self.status_patch = patch.dict(app_updates._status, {
            "version": None, "release_date": None, "release_notes": "",
            "checked_at": None, "last_notified_version": None,
            "error": "Waiting",
        })
        self.status_patch.start()
        self.addCleanup(self.status_patch.stop)

    def test_app_store_links_are_validated_and_normalized(self):
        app = app_updates._parse_store_link("https://apps.apple.com/us/app/example-tool/id123456789?platform=iphone")
        self.assertEqual(app["app_id"], "123456789")
        self.assertEqual(app["country"], "us")
        self.assertEqual(app["url"], "https://apps.apple.com/us/app/id123456789")
        with self.assertRaisesRegex(ValueError, "apps.apple.com"):
            app_updates._parse_store_link("https://example.com/app/id123456789")
        with self.assertRaisesRegex(ValueError, "numeric app ID"):
            app_updates._parse_store_link("https://apps.apple.com/gb/app/example-tool")

    def test_lookup_uses_validated_listing_url_for_notifications(self):
        app = app_updates._parse_store_link("https://apps.apple.com/us/app/example-tool/id123456789")
        payload = {"resultCount": 1, "results": [{
            "trackId": 123456789, "trackName": "Example Tool", "version": "1.0",
            "trackViewUrl": "https://unexpected.example/redirect",
        }]}
        release = app_updates._lookup(
            lambda request, timeout=0: FakeResponse(json.dumps(payload).encode()), app)
        self.assertEqual(release["url"], app["url"])

    def test_each_link_tracks_independently_and_uses_existing_ntfy(self):
        new_url = "https://apps.apple.com/us/app/example-tool/id123456789"
        configured = app_updates.save_apps({"apps": [app_updates.APP_STORE_URL, new_url, new_url]})
        self.assertEqual(len(configured["apps"]), 2)
        self.assertEqual(configured["apps"][1]["country"], "us")
        versions = {app_updates.APP_ID: "2.3", "123456789": "1.0"}
        names = {app_updates.APP_ID: "FlightDeck – Flight Tracker", "123456789": "Example Tool"}
        requests = []

        def opener(request, timeout=0):
            requests.append(request)
            if request.full_url.startswith("https://itunes.apple.com/"):
                query = parse_qs(urlsplit(request.full_url).query)
                app_id = query["id"][0]
                return FakeResponse(json.dumps({"resultCount": 1, "results": [{
                    "trackId": int(app_id), "trackName": names[app_id],
                    "trackViewUrl": f"https://apps.apple.com/{query['country'][0]}/app/id{app_id}",
                    "version": versions[app_id], "releaseNotes": "Small improvements",
                }]}).encode())
            return FakeResponse()

        first = app_updates.check_once(opener)
        self.assertEqual([app["version"] for app in first["apps"]], ["2.3", "1.0"])
        self.assertEqual(len(requests), 2)  # First checks establish two independent baselines.
        alerts.save_notifier({"server": "https://ntfy.sh", "topic": "existing_topic"})
        us_app = {"app_id": "123456789", "country": "us"}
        app_updates._store_version("0.9", us_app)
        versions["123456789"] = "1.1"
        updated = app_updates.check_once(opener, app_id="123456789", country="us")
        self.assertEqual(updated["apps"][1]["version"], "1.1")
        self.assertEqual(updated["apps"][1]["last_notified_version"], "1.1")
        notification = requests[-1]
        self.assertEqual(notification.full_url, "https://ntfy.sh/existing_topic")
        self.assertEqual(notification.get_header("Click"), "https://apps.apple.com/us/app/id123456789")
        self.assertIn(b"Example Tool 1.1 is now available", notification.data)

    def test_an_empty_list_can_disable_app_store_monitoring(self):
        result = app_updates.save_apps({"apps": []})
        self.assertEqual(result["apps"], [])


class TestAppStoreRouteContract(unittest.TestCase):
    def test_app_registry_and_checks_use_trusted_lan_post_routes(self):
        server = (Path(__file__).resolve().parents[1] / "backend" / "server.py").read_text()
        self.assertIn("'/api/app-updates/apps'", server)
        self.assertIn("path=='/api/app-updates/apps'", server)
        self.assertIn("app_updates.save_apps(payload)", server)
        self.assertIn("app_updates.check_once(", server)


if __name__ == "__main__":
    unittest.main()
