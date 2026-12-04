import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from unittest.mock import patch
from backend.server import App
from backend import skylink_cache as c

class SkyLinkSettingsHTTPTests(unittest.TestCase):
    def test_key_lifecycle_and_origin(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)
            with patch.multiple(c,DIRECT_KEY=root/'direct.key',KEY=root/'rapid.key',DB=root/'data.sqlite'),patch.dict('os.environ',{'SKYLINK_API_KEY':'','SKYLINK_RAPIDAPI_KEY':''}):
                http=ThreadingHTTPServer(('127.0.0.1',0),App)
                thread=threading.Thread(target=http.serve_forever,daemon=True);thread.start()
                base='http://127.0.0.1:'+str(http.server_address[1])
                secret='test-private-key-123'
                def call(payload=None,origin=base,header='1'):
                    if payload is None:req=Request(base+'/api/aircraft/skylink/status')
                    else:req=Request(base+'/api/aircraft/skylink/key',data=json.dumps(payload).encode(),headers={'Content-Type':'application/json','Origin':origin,'X-Airspace-SkyLink':header},method='POST')
                    with urlopen(req,timeout=5) as res:return json.load(res)
                try:
                    self.assertFalse(call()['enabled'])
                    for origin,header in [('https://evil.example','1'),(base,'0')]:
                        with self.assertRaises(HTTPError) as e:call({'key':secret},origin,header)
                        self.assertEqual(e.exception.code,403)
                    self.assertFalse(c.DIRECT_KEY.exists())
                    self.assertTrue(call({'key':secret})['enabled'])
                    self.assertEqual(c.DIRECT_KEY.read_text().strip(),secret)
                    self.assertEqual(c.DIRECT_KEY.stat().st_mode & 0o777,0o600)
                    self.assertNotIn(secret,json.dumps(call()))
                    with self.assertRaises(HTTPError) as e:call({'key':'bad'})
                    self.assertEqual(e.exception.code,400)
                    self.assertEqual(c.DIRECT_KEY.read_text().strip(),secret)
                    with c.connect() as db:
                        c.store(db,'400dae','G-EZAJ',{'aircraft':{'icao24':'400dae','registration':'G-EZAJ','year_built':2006}},100)
                    self.assertEqual(call()['stored_aircraft'],1)
                    self.assertFalse(call({'clear':True})['enabled'])
                    self.assertFalse(c.DIRECT_KEY.exists())
                    self.assertEqual(call()['stored_aircraft'],1)
                finally:
                    http.shutdown();http.server_close();thread.join(timeout=3)
