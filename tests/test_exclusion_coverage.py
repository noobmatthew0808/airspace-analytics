import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta
from unittest.mock import patch
from backend import data

class TestExclusionCoverage(unittest.TestCase):
    def test_gaps_and_matching_weekdays(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'coverage.db'
            target = datetime.now(data.UK).date()-timedelta(days=2)
            def epoch(d):
                return int(datetime.combine(d, datetime.min.time(), data.UK).timestamp())
            with sqlite3.connect(path) as db:
                db.executescript('CREATE TABLE concurrent_minute(minute_bucket INTEGER PRIMARY KEY,count INTEGER); CREATE TABLE sightings_hourly(hour_bucket INTEGER,sighting_count INTEGER);')
                for weeks in (4,3,2,1,0):
                    day=target-timedelta(days=7*weeks)
                    begin,end=epoch(day),epoch(day+timedelta(days=1))
                    stop=end-14400 if weeks==0 else end
                    db.executemany('INSERT INTO concurrent_minute VALUES (?,1)',((t,) for t in range(begin,stop,60)))
                    db.execute('INSERT INTO sightings_hourly VALUES (?,?)',(begin,100 if weeks else 70))
            with patch.dict(os.environ,{'AIRSPACE_DB':str(path)}):
                result=data.exclusion_coverage({'date':target.isoformat(),'exclude_days':(target-timedelta(days=7)).isoformat()})['days'][0]
                self.assertEqual(result['expected']-result['recorded'],240)
                self.assertEqual(result['longest_gap'],240)
                self.assertEqual(result['typical'],100)
                self.assertEqual(len(result['peers']),2)
                missing=data.exclusion_coverage({'date':(target-timedelta(days=1)).isoformat()})['days'][0]
                self.assertEqual(missing['coverage'],0)
                self.assertEqual(missing['longest_gap'],missing['expected'])
                with self.assertRaises(data.DataError):
                    data.exclusion_coverage({'date':'bad'})
