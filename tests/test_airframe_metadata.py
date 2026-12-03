import io
import tempfile
import unittest
from pathlib import Path
from backend import airframe_metadata as m
class AirframeMetadataTests(unittest.TestCase):
    def test_import_exact_identity(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'a.sqlite'
            self.assertEqual(m.import_csv(io.StringIO("'icao24','registration','serialNumber','built','operator'\n'400dae','G-EZAJ','1234','2006','easyJet'\n"),p),1)
            self.assertEqual(m.lookup('400DAE','G-EZAJ',p)['serial_number'],'1234')
            self.assertEqual(m.lookup('400DAE','G-OTHER',p),{})
    def test_double_quote_csv(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'a.sqlite'
            m.import_csv(io.StringIO('icao24,registration,serialNumber,firstFlightDate\n400dae,G-EZAJ,1234,2006-01-02\n'),p)
            self.assertEqual(m.lookup('400dae','G-EZAJ',p)['first_flight_date'],'2006-01-02')
