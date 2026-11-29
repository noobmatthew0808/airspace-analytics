import unittest
from unittest.mock import patch
from backend import network_status as n


class NetworkStatusTests(unittest.TestCase):
    def test_frequency_not_ssid(self):
        def command(*args):
            if 'show' in args:
                return 0, 'GENERAL.STATE:100 (connected)\nIP4.ADDRESS[1]:192.168.1.2/24\nIP4.GATEWAY:192.168.1.1\n'
            if 'list' in args:
                return 0, r'*:name\:2.4GHz:5180 MHz:36:70'
            return 0, ''
        with patch.object(n, '_command', side_effect=command), patch.object(n, '_signal_dbm', return_value=-62):
            row = n.sample()
        self.assertEqual(row['ssid'], 'name:2.4GHz')
        self.assertEqual(row['band'], '5 GHz')
        self.assertEqual(row['channel'], 36)
        self.assertEqual(row['internet'], 'reachable')

    def test_disconnected_and_unavailable(self):
        with patch.object(n, '_command', return_value=(0, 'GENERAL.STATE:30 (disconnected)')):
            self.assertEqual(n.sample()['wifi'], 'disconnected')
        with patch.object(n, '_command', return_value=(None, '')):
            self.assertEqual(n.sample()['wifi'], 'unknown')

    def test_internet_failure_is_not_wifi_failure(self):
        def command(*args):
            if 'show' in args:
                return 0, 'GENERAL.STATE:100 (connected)\nIP4.ADDRESS[1]:192.168.1.2/24\nIP4.GATEWAY:192.168.1.1'
            if 'list' in args:
                return 0, '*:wifi:2437 MHz:6:80'
            return (0 if args[-1]=='192.168.1.1' else 1), ''
        with patch.object(n, '_command', side_effect=command):
            row = n.sample()
        self.assertEqual(row['band'], '2.4 GHz')
        self.assertEqual(row['wifi'], 'connected')
        self.assertEqual(row['gateway_status'], 'reachable')
        self.assertEqual(row['internet'], 'no_reply')

    def test_history_segments_and_gaps(self):
        rows = []
        for at, wifi, new_session in [(100,'connected',True),(110,'connected',False),
                                      (120,'disconnected',False),(130,'disconnected',False),
                                      (200,'disconnected',False),(210,'disconnected',True)]:
            n.record(rows, {'at':at,'wifi':wifi}, new_session)
        self.assertEqual([(r['started_at'],r['last_seen']) for r in rows],
                         [(100,110),(120,130),(200,200),(210,210)])
