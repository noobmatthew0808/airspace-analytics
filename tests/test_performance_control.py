import unittest
from unittest.mock import patch
from datetime import datetime
from backend import performance_control as p

class PerformanceControlTests(unittest.TestCase):
 def setUp(self):
  p._config={'enabled':True,'quiet_start':'23:00','maximum_start':'02:00'}
  p._active=None;p._manual_until=None;p._error=None
 def test_midnight_schedule(self):
  cases=[('2026-12-05T22:59:00+00:00','maximum'),('2026-12-05T23:00:00+00:00','silent'),('2026-12-06T01:59:00+00:00','silent'),('2026-12-06T02:00:00+00:00','maximum')]
  for stamp,expected in cases:self.assertEqual(p._scheduled_mode(datetime.fromisoformat(stamp).astimezone(p.ZONE)),expected)
 def test_disabled_schedule(self):
  p._config['enabled']=False;self.assertIsNone(p._scheduled_mode())
 def test_invalid_time(self):
  for value in ('24:00','2:00','noon','12:60'):
   with self.assertRaises(ValueError):p._valid_time(value)
 def test_equal_times_rejected(self):
  with self.assertRaises(ValueError):p._validate({'enabled':True,'quiet_start':'23:00','maximum_start':'23:00'})
 def test_manual_mode_calls_fixed_helper(self):
  with patch.object(p.subprocess,'run') as run:
   run.return_value.returncode=0;p.update({'mode':'maximum'})
   self.assertEqual(run.call_args.args[0],['/usr/bin/sudo','-n',p.HELPER,'maximum'])
 def test_invalid_mode_rejected(self):
  with self.assertRaises(ValueError):p.update({'mode':'turbo'})

if __name__=='__main__':unittest.main()
