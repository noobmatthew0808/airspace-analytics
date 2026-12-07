"""The updater reports completion only after the web process has restarted."""
from pathlib import Path
import json
import tempfile
import unittest
import sys
from unittest.mock import patch

class UpdateStatusLifecycleTests(unittest.TestCase):
    def setUp(self):
        if sys.platform == 'win32':
            self.skipTest('The backend server requires Linux fcntl.')
        from backend import server
        self.server = server

    def test_success_is_pending_until_a_later_web_process_starts(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / 'update-status.json').write_text(json.dumps({
                'state': 'success',
                'detail': 'Update installed. Restarting the website…',
                'at': 200,
            }))
            with patch.object(self.server, 'STATE', state), patch.object(self.server, 'APP_STARTED_AT', 199.5):
                self.assertEqual(self.server.update_status()['state'], 'success')
            with patch.object(self.server, 'STATE', state), patch.object(self.server, 'APP_STARTED_AT', 200.5):
                status = self.server.update_status()
            self.assertEqual(status['state'], 'complete')
            self.assertEqual(status['detail'], 'Update installed and the website restarted.')

    def test_rollback_completion_keeps_the_action_clear(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / 'update-status.json').write_text(json.dumps({
                'state': 'success',
                'detail': 'Previous version restored. Restarting the website…',
                'at': 300,
            }))
            with patch.object(self.server, 'STATE', state), patch.object(self.server, 'APP_STARTED_AT', 301.0):
                status = self.server.update_status()
            self.assertEqual(status['state'], 'complete')
            self.assertEqual(status['detail'], 'Previous version restored and the website restarted.')

    def test_malformed_completion_timestamp_does_not_claim_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            (state / 'update-status.json').write_text(json.dumps({'state': 'success', 'at': 'invalid'}))
            with patch.object(self.server, 'STATE', state), patch.object(self.server, 'APP_STARTED_AT', 400.0):
                self.assertEqual(self.server.update_status()['state'], 'success')


if __name__ == '__main__':
    unittest.main()
