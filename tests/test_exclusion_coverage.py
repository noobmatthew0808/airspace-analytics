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
                db.executescript('CREATE TABLE concurrent_minute(minute_bucket INTEGER PRIMARY KEY,count INTEGER); CREATE TABLE sightings_hourly(hour_bucket INTEGER,sighting_count INTEGER,icao TEXT DEFAULT \'abc123\',first_seen_at INTEGER,last_seen_at INTEGER,callsign TEXT);')
                for weeks in (4,3,2,1,0):
                    day=target-timedelta(days=7*weeks)
                    begin,end=epoch(day),epoch(day+timedelta(days=1))
                    stop=end-14400 if weeks==0 else end
                    db.executemany('INSERT INTO concurrent_minute VALUES (?,1)',((t,) for t in range(begin,stop,60)))
                    db.execute('INSERT INTO sightings_hourly(hour_bucket,sighting_count) VALUES (?,?)',(begin,100 if weeks else 70))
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

    def test_daytime_weight_and_later_weekday(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'weighted.db'
            # Use a fixed November date away from DST; patch clock for determinism.
            from datetime import timezone
            from unittest.mock import Mock
            target = datetime(2026,11,17).date()
            clock = Mock(wraps=datetime)
            clock.now.side_effect = lambda tz: datetime(2026,11,30,12,tzinfo=timezone.utc).astimezone(tz)
            def epoch(d):
                return int(datetime.combine(d, datetime.min.time(), data.UK).timestamp())
            with sqlite3.connect(path) as db:
                db.executescript('CREATE TABLE concurrent_minute(minute_bucket INTEGER PRIMARY KEY,count INTEGER); CREATE TABLE sightings_hourly(hour_bucket INTEGER,sighting_count INTEGER,icao TEXT DEFAULT \'abc123\',first_seen_at INTEGER,last_seen_at INTEGER,callsign TEXT);')
                for weeks in (-2,-1,0,1):
                    day = target+timedelta(days=7*weeks)
                    begin=epoch(day)
                    for hour in range(24):
                        busy=12<=hour<15
                        if weeks==0 and busy:
                            continue
                        db.executemany('INSERT INTO concurrent_minute VALUES (?,1)',((t,) for t in range(begin+hour*3600,begin+(hour+1)*3600,60)))
                        db.execute('INSERT INTO sightings_hourly(hour_bucket,sighting_count) VALUES (?,?)',(begin+hour*3600,100 if busy else 10))
            with patch.dict(os.environ,{'AIRSPACE_DB':str(path)}), patch.object(data,'datetime',clock):
                result=data.exclusion_coverage({'date':target.isoformat()})['days'][0]
                self.assertEqual(result['coverage'],87.5)
                self.assertEqual(result['traffic_weighted_missing'],58.82)
                self.assertEqual(result['hours'][12]['typical'],100)
                self.assertEqual(result['hours'][12]['metric_typical']['aircraft'],1)
                self.assertEqual(result['aircraft'],1)
                self.assertEqual(result['flights'],21)
                self.assertEqual(result['combined_weighted_missing'],12.5)
                self.assertIn('2026-11-24',[p['date'] for p in result['peers']])
                self.assertEqual(result['typical'],510)
                self.assertEqual(result['hourly_peer_count'],2)
                excluded=data.exclusion_coverage({'date':target.isoformat(),'exclude_days':'2026-11-24'})['days'][0]
                self.assertIsNone(excluded['traffic_weighted_missing'])
