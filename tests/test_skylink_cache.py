import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
from backend import skylink_cache as c
class SkyLinkCacheTests(unittest.TestCase):
    def test_mapping(self):
        p={'found':True,'aircraft':{'icao24':'400dae','registration':'G-EZAJ','year_built':2006,'serial_number':'1234','owner_operator':'easyJet','icao_type':'A319'}}
        self.assertEqual(c.parse(p,'400dae','G-EZAJ')['built'],'2006')
        self.assertEqual(c.parse(p,'400dae','G-OTHER'),{})
    def test_quota_and_expiry(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'test.sqlite'
            with closing(c.connect(path)) as db:
                for i in range(c.DAY_LIMIT):self.assertTrue(c.reserve(db,100))
                self.assertFalse(c.reserve(db,100))
                db.execute('INSERT INTO identity VALUES(?,?,?,?)',('400dae','G-EZAJ','{"built":"2006"}',200));db.commit()
            with patch.object(c,'key',return_value='test'):
                self.assertEqual(c.lookup('400dae','G-EZAJ',path,150),{'built':'2006'})
                self.assertEqual(c.lookup('400dae','G-EZAJ',path,200),{})
                self.assertEqual(c.lookup('400dae','G-NEW',path,150),{})
