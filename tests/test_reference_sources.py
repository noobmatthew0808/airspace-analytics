import io,json,tempfile,unittest
from pathlib import Path
from contextlib import closing
from backend import reference_sources as r

class ReferenceTests(unittest.TestCase):
    def test_tar_schema_identity_and_year(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'tar.db'
            self.assertEqual(r.tar_import(io.StringIO('400DAE;G-EZAJ;A319;10;Airbus A319;2006;easyJet;\n'),p),1)
            a=r.tar_lookup('400dae','G-EZAJ',p)
            self.assertEqual(a['built'],'2006')
            self.assertTrue(a['is_military'])
            self.assertEqual(r.tar_lookup('400dae','G-OTHER',p),{})
    def test_adsbdb_exact_identity_and_raw_retention(self):
        payload={'response':{'aircraft':{'mode_s':'400DAE','registration':'G-EZAJ','type':'A319','manufacturer':'Airbus','registered_owner':'easyJet','url_photo':None}}}
        a=r.parse_aircraft(payload,'400DAE','G-EZAJ')
        self.assertEqual(a['manufacturer'],'Airbus')
        self.assertEqual(r.parse_aircraft(payload,'400DAE','G-OTHER'),{})
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'ads.db'
            with closing(r.connect(p)) as db:
                r.save(db,'aircraft','400DAE','G-EZAJ',payload,a,100)
                self.assertEqual(json.loads(db.execute('SELECT raw FROM records').fetchone()[0]),payload)
            self.assertEqual(r.lookup('aircraft','400DAE','G-EZAJ',p,99999999),a)
    def test_route_archive_not_live_forever(self):
        payload={'response':{'flightroute':{'callsign':'EXS88X','origin':{'iata_code':'LGW'},'destination':{'iata_code':'PMI'}}}}
        fields=r.parse_route(payload,'EXS88X')
        self.assertEqual(fields,{'route':'LGW – PMI'})
        self.assertEqual(r.parse_route(payload,'EXS88Y'),{})
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'ads.db'
            with closing(r.connect(p)) as db:r.save(db,'route','EXS88X','',payload,fields,100)
            self.assertEqual(r.lookup('route','EXS88X',path=p,now=101),fields)
            self.assertEqual(r.lookup('route','EXS88X',path=p,now=22000),{})
            with closing(r.connect(p)) as db:self.assertEqual(db.execute('SELECT count(*) FROM records').fetchone()[0],1)
