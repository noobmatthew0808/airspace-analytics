import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from backend import live_route_cache as cache

class TestLiveRouteCache(unittest.TestCase):
    def test_persistence_expiry_and_identity(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'routes.sqlite3'
            cache.initialize(path)
            cache.save({('896622','UAE69'):'DXB – LGW'},path=path,now=100)
            self.assertEqual(cache.read([('896622','UAE69')],path=path,now=110),{('896622','UAE69'):'DXB – LGW'})
            self.assertEqual(cache.read([('896622','UAE70')],path=path,now=110),{})
            self.assertEqual(cache.read([('896622','UAE69')],path=path,now=100+cache.TTL),{})
    def test_worker_without_client(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'routes.sqlite3'
            cache.initialize(path)
            cache._attempted.clear()
            feed={'aircraft':[{'hex':'896622','flight':'UAE69','lat':51,'lon':0}]}
            with patch.object(cache.live_details,'_readsb',return_value=feed), patch.object(cache.data,'connection',side_effect=OSError), patch.object(cache.live_details,'_batch_tar_routes',return_value={'UAE69':'DXB – LGW'}), patch.object(cache.live_details,'_lookup_from_aerodrome') as slow:
                self.assertEqual(cache.warm_once(path),1)
                slow.assert_not_called()
            self.assertEqual(cache.read([('896622','UAE69')],path=path),{('896622','UAE69'):'DXB – LGW'})
            cache._attempted.clear()

    def test_active_retention_and_no_resurrection(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'routes.sqlite3'
            cache.initialize(path)
            k=('896622','UAE69')
            cache.save({k:'DXB – LGW'},path=path,now=100)
            for t in range(100,100+7*3600,60):
                cache.touch({k:({},t)},path=path,now=t)
            self.assertEqual(cache.read([k],path=path,now=t+cache.TTL-1),{k:'DXB – LGW'})
            cache.touch({k:({},t+cache.TTL+1)},path=path,now=t+cache.TTL+1)
            self.assertEqual(cache.read([k],path=path,now=t+cache.TTL+1),{})
    def test_new_callsign_and_fresh_aircraft(self):
        now=1000
        feed={'now':now,'aircraft':[{'hex':'896622','flight':'UAE69','seen':0.5},
                                  {'hex':'400001','flight':'BAW12','seen':31},
                                  {'hex':'400002','flight':'','seen':0}]}
        self.assertEqual(list(cache.observations(feed,now)),[('896622','UAE69')])
        self.assertEqual(cache.observations(feed,now+31),{})
    def test_migrates_existing_database(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'routes.sqlite3'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE routes(hex TEXT,callsign TEXT,route TEXT,resolved REAL,PRIMARY KEY(hex,callsign))')
                db.execute("INSERT INTO routes VALUES ('896622','UAE69','DXB – LGW',100)")
            cache.initialize(path)
            self.assertEqual(cache.read([('896622','UAE69')],path=path,now=101),{('896622','UAE69'):'DXB – LGW'})
    def test_new_arrival_prioritised_over_retry(self):
        import time
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'routes.sqlite3'
            cache.initialize(path)
            a=('896622','UAE69'); b=('400001','BAW12')
            cache._attempted.clear();cache._fallback_attempted.clear()
            cache._attempted[a]=time.monotonic()-20
            with patch.object(cache.data,'connection',side_effect=OSError), patch.object(cache.live_details,'_batch_tar_routes',return_value={}) as lookup, patch.object(cache.live_details,'_lookup_from_aerodrome',return_value=''):
                cache.resolve({a:({},time.time()),b:({},time.time())},path=path)
                self.assertEqual(lookup.call_args.args[0],[b,a])
            cache._attempted.clear();cache._fallback_attempted.clear()

    def test_contact_track_retains_full_duration(self):
        from backend import contact_tracks
        from contextlib import closing
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'routes.sqlite3';cache.initialize(path)
            with closing(cache.connect(path)) as db:
                for now in range(100,100+3600,5):
                    contact_tracks.capture(db,{'now':now,'aircraft':[{'hex':'AA104E','lat':51,'lon':now/10000,'seen':0,'seen_pos':0,'alt_baro':32000}]},now)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM contact_points').fetchone()[0],720)
                contact_tracks.capture(db,{'now':now+601,'aircraft':[{'hex':'AA104E','lat':51,'lon':0,'seen':0,'seen_pos':0}]},now+601)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM contact_points').fetchone()[0],1)
