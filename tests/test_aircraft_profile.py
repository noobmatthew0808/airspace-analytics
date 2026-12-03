import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from backend import aircraft_profile as p

class ProfileTests(unittest.TestCase):
    def test_identity_independent_from_history(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'test.db'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE seen_aircraft(icao TEXT,registration TEXT,operator TEXT)')
                db.execute("INSERT INTO seen_aircraft VALUES ('400DAE','G-EZAJ','EZY')")
            def connect():
                db=sqlite3.connect(path);db.row_factory=sqlite3.Row;return db
            with patch.object(p.data,'connection',side_effect=connect):
                result=p.profile('400dae','G-EZAJ')
                self.assertEqual(result['aircraft']['operator'],'EZY')
                self.assertEqual(result['history_status'],'unavailable')
                with sqlite3.connect(path) as db:
                    db.execute('CREATE TABLE aircraft_track_daily(icao TEXT,day_bucket INTEGER,best_session_duration INTEGER)')
                    db.execute("INSERT INTO aircraft_track_daily VALUES ('400DAE',100,120)")
                result=p.profile('400dae','G-EZAJ')
                self.assertEqual(len(result['days']),1)
                self.assertEqual(result['history_status'],'ok')
                self.assertEqual(p.identity('400dae','G-NEW')['registration'],'G-NEW')
                self.assertNotIn('operator',p.identity('400dae','G-NEW'))
    def test_metadata_matches_registration_and_hex(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'metadata.csv'
            path.write_text('icao24,registration,firstflightdate,serialnumber\n400dae,G-EZAJ,2006-01-01,1234\n')
            with patch.object(p,'METADATA',path):
                self.assertEqual(p._extra('400dae','G-EZAJ')['first_flight_date'],'2006-01-01')
                self.assertEqual(p._extra('400dae','G-NEW'),{})

    def test_track_returns_positions_in_requested_interval(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'test.db'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE all_sightings(icao TEXT,seen_at REAL,lat REAL,lon REAL,altitude REAL)')
                db.executemany('INSERT INTO all_sightings VALUES (?,?,?,?,?)',[('400dae',100,51,0,1000),('400dae',110,51.1,0,2000),('400dae',120,None,None,3000)])
            def connect():
                db=sqlite3.connect(path);db.row_factory=sqlite3.Row;return db
            with patch.object(p.data,'connection',side_effect=connect):
                self.assertEqual(p.track('400DAE',100,120)['trace'],[[0,51,0,1000],[10,51.1,0,2000]])
