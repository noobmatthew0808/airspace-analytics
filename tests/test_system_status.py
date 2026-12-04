import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from backend import system_status as s


class SystemStatusTests(unittest.TestCase):
    def test_cpu_package_not_acpi(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for i, (kind, value) in enumerate([('acpitz', '27800'), ('x86_pkg_temp', '76000')]):
                zone = root / f'thermal_zone{i}'
                zone.mkdir()
                (zone / 'type').write_text(kind)
                (zone / 'temp').write_text(value)
            self.assertEqual(s.cpu_temperature(root), 76)
            (root / 'thermal_zone1' / 'temp').write_text('bad')
            self.assertIsNone(s.cpu_temperature(root))

    def test_cpu_delta(self):
        self.assertEqual(s.cpu_percent((100, 90), (200, 180)), 10)
        self.assertIsNone(s.cpu_percent(None, (200, 180)))
        self.assertIsNone(s.cpu_percent((200, 180), (100, 90)))

    def test_memory_and_counters(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'meminfo').write_text('MemTotal: 8000 kB\nMemAvailable: 6000 kB\n')
            (root / 'stat').write_text('cpu 10 0 10 70 10 0 0 0 2 0\n')
            self.assertEqual(s.memory(root)['percent'], 25)
            self.assertEqual(s.cpu_counters(root), (100, 80))

    def test_missing_fan_is_not_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(s.fan_speeds(root), [])
            hw = root / 'hwmon0'
            hw.mkdir()
            (hw / 'fan1_input').write_text('0')
            self.assertEqual(s.fan_speeds(root), [0])

    def test_history_retention_and_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = 100000
            rows = [{'at': 1, 'temperature_c': 50}, {'at': now-60, 'temperature_c': 76}, {'at': now, 'temperature_c': None}]
            expected = [rows[1]]
            self.assertEqual(s.trim_history(rows, now), expected)
            with patch.object(s, 'STATE', Path(tmp) / 'history.json'), patch.object(s.time, 'time', return_value=now):
                s._save(expected)
                self.assertEqual(s._load(), expected)

    def test_unavailable_power_profile(self):
        with patch.object(s.subprocess, 'run', side_effect=FileNotFoundError):
            self.assertIsNone(s.power_profile())
