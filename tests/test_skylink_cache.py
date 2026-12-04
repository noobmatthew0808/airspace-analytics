import tempfile
import unittest
import json
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
from backend import skylink_cache as c
class SkyLinkCacheTests(unittest.TestCase):
    def payload(self):
        return {'found':True,'aircraft':{'icao24':'400dae','registration':'G-EZAJ','year_built':2006,'serial_number':'1234','owner_operator':'easyJet','icao_type':'A319','extra_field':'retained','photos':[{'image':'https://image.airport-data.com/test.jpg','link':'https://airport-data.com/photo/test','photographer':'Example'}]}}
    def test_mapping(self):
        p=self.payload()
        self.assertEqual(c.parse(p,'400dae','G-EZAJ')['built'],'2006')
        self.assertEqual(c.parse(p,'400dae','G-OTHER'),{})
    def test_permanent_full_response_and_quota(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'test.sqlite'
            with closing(c.connect(path)) as db:
                for i in range(c.DAY_LIMIT):self.assertTrue(c.reserve(db,100))
                self.assertFalse(c.reserve(db,100))
                self.assertTrue(c.store(db,'400dae','G-EZAJ',self.payload(),100))
                self.assertEqual(json.loads(db.execute('SELECT raw_json FROM registry').fetchone()[0]),self.payload())
                self.assertFalse(c.store(db,'400dae','G-OTHER',self.payload(),100))
            with patch.object(c,'key',return_value=''):
                self.assertEqual(c.lookup('400dae','G-EZAJ',path,1000000000)['built'],'2006')
                self.assertEqual(len(c.lookup('400dae','G-EZAJ',path)['skylink_photos']),1)
                self.assertEqual(c.lookup('400dae','G-NEW',path),{})
            with closing(c.connect(path)) as db:
                self.assertIsNotNone(c.find(db,'400dae','G-EZAJ'))
    def test_no_match_not_saved(self):
        with tempfile.TemporaryDirectory() as d:
            with closing(c.connect(Path(d)/'test.sqlite')) as db:
                self.assertFalse(c.store(db,'400dae','G-EZAJ',{'found':False},100))
                self.assertIsNone(c.find(db,'400dae','G-EZAJ'))

    def test_direct_and_rapidapi_credentials_are_isolated(self):
        direct=c.lookup_request('400dae','direct','direct-test')
        self.assertEqual(direct.full_url,'https://data.skylinkapi.com/v3.1/aircraft/icao24/400dae?photos=true')
        self.assertEqual(direct.get_header('X-api-key'),'direct-test')
        self.assertIsNone(direct.get_header('X-rapidapi-key'))
        rapid=c.lookup_request('400dae','rapidapi','rapid-test')
        self.assertEqual(rapid.get_header('X-rapidapi-key'),'rapid-test')
        self.assertIsNone(rapid.get_header('X-api-key'))
