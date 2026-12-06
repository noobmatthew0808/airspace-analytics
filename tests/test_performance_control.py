import json, tempfile, unittest
from pathlib import Path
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
 def test_apply_writes_allowlisted_request_and_waits_for_result(self):
  with tempfile.TemporaryDirectory() as tmp:
   request=Path(tmp)/'request';result=Path(tmp)/'result.json'
   fake_uuid=type('U',(),{'hex':'a'*32})()
   with patch.object(p,'_helpers_current',return_value=True),patch.object(p,'REQUEST',request),patch.object(p,'RESULT',result),patch.object(p.uuid,'uuid4',return_value=fake_uuid):
    result.write_text(json.dumps({'request_id':'a'*32,'ok':True}))
    p._apply('maximum')
   self.assertEqual(request.read_text(),'maximum\n0\n'+'a'*32+'\n')
   self.assertEqual(p._active,'maximum')
 def test_invalid_mode_rejected(self):
  with self.assertRaises(ValueError):p.update({'mode':'turbo'})

 def test_helper_mismatch_fails_before_writing_request(self):
  with tempfile.TemporaryDirectory() as tmp:
   request=Path(tmp)/'request'
   with patch.object(p,'_helpers_current',return_value=False),patch.object(p,'REQUEST',request):
    with self.assertRaisesRegex(RuntimeError,'helper needs updating'):
     p._apply('maximum')
   self.assertFalse(request.exists())

 def test_next_switch_across_midnight(self):
  now=datetime.fromisoformat('2026-12-05T23:30:00+00:00').astimezone(p.ZONE)
  self.assertEqual(p._next_switch(now).strftime('%Y-%m-%d %H:%M'),'2026-12-06 02:00')

 def test_seconds_until_maximum_rolls_to_tomorrow(self):
  now=datetime.fromisoformat('2026-12-06T03:00:00+00:00').astimezone(p.ZONE)
  self.assertEqual(p._seconds_until_maximum(now),23*3600)

 def test_scheduler_start_is_idempotent(self):
  p._started=False
  with patch.object(p,'_read'),patch.object(p.threading,'Thread') as thread:
   p.start()
   p.start()
  thread.assert_called_once()
  thread.return_value.start.assert_called_once()
  p._started=False

if __name__=='__main__':unittest.main()
