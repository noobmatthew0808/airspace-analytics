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
