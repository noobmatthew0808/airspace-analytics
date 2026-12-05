"""FlightDeck App Store monitor tests; all HTTP and ntfy calls are mocked."""
import json
import tempfile
import unittest
from pathlib import Path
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


if __name__ == "__main__":
    unittest.main()
