import os
import threading
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import closing
from datetime import datetime,timezone
from .make_sample_db import seed
from backend import data

class TestReadOnlyAnalytics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        cls.db=Path(cls.tmp.name)/'fictional.db'
        cls.count=seed(cls.db,60)
        os.environ['AIRSPACE_DB']=str(cls.db)
        cls.cache_patch=patch.object(data,'_TRAFFIC_CACHE_PATH',Path(cls.tmp.name)/'traffic-cache.json')
        cls.cache_patch.start()
        data._TRAFFIC_CACHE_LOADED=False
        data._TRAFFIC_CACHE_ENTRIES={}

    @classmethod
    def tearDownClass(cls):
        os.environ.pop('AIRSPACE_DB',None)
        cls.cache_patch.stop()
        data._TRAFFIC_CACHE_LOADED=False
        data._TRAFFIC_CACHE_ENTRIES={}
        cls.tmp.cleanup()

    def test_identify_extra_real_world_commercial_airlines(self):
        expected={'FDX5201':'FedEx Express', 'RUK68CK':'Ryanair UK',
                  'BCS2665':'European Air Transport (DHL)',
                  'NPT3EA':'West Atlantic UK', 'WMT705':'Wizz Air Malta'}
        for callsign, airline in expected.items():
            self.assertEqual(data.resolved_airline('commercial', None, None, callsign), airline)
        self.assertEqual(data.resolved_airline('commercial', None, None, ''), 'Unknown airline')
        self.assertEqual(data.resolved_airline('general_aviation', None, None, 'FDX5201'), '')

    def test_read_only_connection(self):
        with closing(data.connection()) as c:
            self.assertRaises(Exception,c.execute,"DELETE FROM seen_aircraft")
        self.assertTrue(self.db.exists())

    def test_health_and_overview(self):
        h=data.health()
        self.assertTrue(h['ok'])
        self.assertEqual(h['total_aircraft'],7)
        self.assertGreater(h['raw_observations'],100)
        o=data.overview()
        # At midnight the seeded fixture can legitimately have no recorded
        # aircraft yet; an empty current day is valid and must not be invented.
        self.assertGreaterEqual(o['unique_today'],0)
        self.assertGreaterEqual(o['observations_today'],0)

    def test_grouped_metrics(self):
        for metric in ['flights','aircraft','observations']:
            for bucket in ['hour','day','week','month','year','weekday','hour_of_day','month_of_year']:
                a=data.analyze({'period':'last_7d','metric':metric,'bucket':bucket})
                self.assertGreaterEqual(a['total'],0)
                self.assertGreater(len(a['series']),0)
                self.assertTrue(a['breakdowns']['category'])
        self.assertGreater(data.analyze({'period':'last_7d','metric':'observations'})['total'],
                           data.analyze({'period':'last_7d','metric':'aircraft'})['total'])

    def test_category_and_airline_filter(self):
        base=data.analyze({'period':'last_7d','metric':'observations','category':'all'})
        military=data.analyze({'period':'last_7d','metric':'observations','category':'military'})
        self.assertLess(military['total'],base['total'])
        easy=data.analyze({'period':'last_7d','metric':'observations','airline':'easyJet'})
        self.assertGreater(easy['total'],0)
        only=data.analyze({'period':'last_7d','metric':'aircraft','type':'A320'})
        self.assertEqual(only['total'],1)

    def test_pattern(self):
        x=data.patterns({'period':'last_7d','metric':'flights'})
        self.assertEqual(len(x['heatmap']),168)
        self.assertEqual(len(x['weekday']),7)
        self.assertEqual(len(x['hourly']),24)

    def test_unfiltered_streaming_patterns_match_existing_results(self):
        start,end,_=data.resolve_period({'period':'last_7d'})
        filters=data.validate_filters({})
        for metric in ('flights','aircraft','observations'):
            expected=data._patterns_uncached_filtered(start,end,metric,filters,frozenset())
            actual=data._patterns_uncached_unfiltered(start,end,metric,filters,frozenset())
            self.assertEqual(actual,expected,metric)

    def test_streamed_patterns_keep_session_state_across_chunks(self):
        start,end,_=data.resolve_period({'period':'last_30d'})
        filters=data.validate_filters({})
        expected=data._patterns_uncached_unfiltered(
            start,end,'flights',filters,frozenset())
        with patch.object(data,'_PATTERN_QUERY_CHUNK_SECONDS',3*86400):
            chunked=data._patterns_uncached_unfiltered(
                start,end,'flights',filters,frozenset())
        self.assertEqual(chunked,expected)

    def test_unfiltered_pattern_stream_does_not_use_legacy_row_cap(self):
        start,end,_=data.resolve_period({'period':'last_7d'})
        with patch.object(data,'MAX_ROWS',1):
            result=data._patterns_uncached_unfiltered(
                start,end,'observations',data.validate_filters({}),frozenset())
        self.assertEqual(len(result['weekday']),7)

    def test_unfiltered_pattern_query_uses_time_index_without_metadata_joins(self):
        sql='EXPLAIN QUERY PLAN '+data._PATTERN_UNFILTERED_SQL
        with closing(data.connection()) as db:
            plan=[row[3] for row in db.execute(sql,(0,2**31-1))]
        self.assertTrue(
            any('USING INDEX idx_hourly_bucket_icao' in item for item in plan),
            plan)
        self.assertFalse(any('seen_aircraft' in item or 'route_cache' in item for item in plan),plan)
        self.assertFalse(any('USE TEMP B-TREE FOR ORDER BY' in item for item in plan),plan)

    def test_chunked_minute_coverage_matches_single_window_totals(self):
        start,end,_=data.resolve_period({'period':'last_7d'})
        expected=data.minute_samples_by_utc_hour(start,end)
        with patch.object(data,'_COVERAGE_QUERY_CHUNK_SECONDS',2*86400):
            chunked=data.minute_samples_by_utc_hour(start,end)
        self.assertEqual(chunked,expected)

    def test_route_cache_join_uses_callsign_primary_key(self):
        sql = f'''EXPLAIN QUERY PLAN
            SELECT h.icao, r.airline
            FROM sightings_hourly h
            {data._ROUTE_CACHE_JOIN}
            WHERE h.hour_bucket >= ? AND h.hour_bucket < ?
            ORDER BY h.hour_bucket, h.icao'''
        with closing(data.connection()) as db:
            plan = [row[3] for row in db.execute(sql, (0, 2**31-1))]
        self.assertTrue(
            any('SEARCH r USING' in item and 'callsign=?' in item for item in plan),
            plan)
        self.assertFalse(any('USE TEMP B-TREE FOR GROUP BY' in item for item in plan), plan)

    def test_unfiltered_patterns_skip_route_cache_lookup(self):
        start, end, _ = data.resolve_period({'period':'last_7d'})
        with patch.object(data, '_ROUTE_CACHE_JOIN',
                          'LEFT JOIN missing_route_cache r ON r.callsign=h.callsign'):
            result = data._patterns_uncached(
                start, end, 'observations', data.validate_filters({}), frozenset())
        self.assertEqual(len(result['weekday']), 7)
        self.assertEqual(len(result['hourly']), 24)

    def test_patterns_preserve_airline_filter_with_direct_route_join(self):
        result = data.patterns({'period':'last_7d','metric':'observations','airline':'easyJet'})
        self.assertTrue(any(item['samples'] > 0 and item['value'] > 0 for item in result['weekday']))

    def test_compare_with_numeric_timestamps(self):
        for preset in ['today','this_week','this_month','this_year','last_7d']:
            x=data.compare({'period':preset,'metric':'aircraft','bucket':'day','offset':'2'})
            self.assertIn('difference',x)
            self.assertLess(x['right']['start'],x['left']['start'])
        x=data.compare({'period':'last_7d','comparison':'custom','other_start':str(int(datetime.now(timezone.utc).timestamp())-16*86400),'other_end':str(int(datetime.now(timezone.utc).timestamp())-8*86400),'metric':'flights'})
        self.assertIn('left',x)

    def test_previous_calendar_year_comparison(self):
        x = data.compare({'period':'today','comparison':'year_ago','metric':'aircraft','bucket':'hour'})
        a = datetime.fromtimestamp(x['left']['start'],data.UK)
        b = datetime.fromtimestamp(x['right']['start'],data.UK)
        self.assertEqual(a.month,b.month)
        self.assertEqual(a.day,b.day)
        self.assertEqual(a.hour,b.hour)
        self.assertEqual(a.year,b.year+1)
        self.assertIsNone(x['change_percent'])  # No invented year-old baseline in fixture

    def test_recurring_averages_skip_unrecorded_periods(self):
        all_week = data.analyze({'period':'last_7d','metric':'aircraft','bucket':'weekday'})
        self.assertEqual(len(all_week['series']),7)
        self.assertTrue(any(p['samples'] >= 1 for p in all_week['series']))
        self.assertTrue(all(p['samples'] > 0 for p in all_week['series']))
        monday = data.coverage_eligible('2025-01-06','day',int(datetime(2025,1,1,tzinfo=data.UTC).timestamp()),int(datetime(2025,1,10,tzinfo=data.UTC).timestamp()),{})
        self.assertFalse(monday)

    def test_partial_days_have_weekday_averages(self):
        # All sampled calendar dates in a six-hour window are necessarily
        # incomplete, but observed weekday/hour patterns should remain useful.
        p=data.patterns({'period':'rolling','amount':'6','unit':'hours','metric':'observations'})
        self.assertTrue(any(x['samples']>0 and x['value']>0 for x in p['weekday']))
        self.assertTrue(any(x['samples']==0 and x['value'] is None for x in p['weekday']))
        a=data.analyze({'period':'rolling','amount':'6','unit':'hours',
                        'metric':'observations','bucket':'weekday'})
        self.assertTrue(any(x['samples']>0 and x['value']>0 for x in a['series']))
        self.assertTrue(any(x['samples']==0 and x['value'] is None for x in a['series']))

    def test_commercial_airlines_not_general_aviation(self):
        a=data.analyze({'period':'last_7d','metric':'aircraft'})
        airlines={x['name'] for x in a['breakdowns']['airline']}
        operators={x['name'] for x in a['breakdowns']['operator']}
        self.assertIn('easyJet',airlines)
        self.assertNotIn('Private',airlines)
        self.assertIn('Private',operators)
        self.assertEqual(data.resolved_airline('commercial',None,None,'EZY123'),'easyJet')
        self.assertEqual(data.resolved_airline('general_aviation',None,None,'EZY123'),'')
        self.assertEqual(data.resolved_airline('commercial',None,None,'GABCD'),'Unknown airline')
        self.assertEqual(data.resolved_operator('general_aviation',None,'',None),'Unknown GA operator')

    def test_receiver_unknown_codes_now_identified(self):
        examples={'EWG123':'Eurowings','CFE36Y':'BA Cityflyer',
                  'NSZ5708':'Norwegian Air Sweden','NOZ3PM':'Norwegian Air Shuttle',
                  'EZS68ZC':'easyJet Switzerland','KMM103':'KM Malta Airlines',
                  'HOP32UH':'Air France HOP','ITY224':'ITA Airways'}
        for call,expected in examples.items():
            self.assertEqual(data.resolved_airline('commercial',None,None,call),expected)
        self.assertEqual(data.resolved_airline('commercial','BAW',None,None),'British Airways')
        self.assertEqual(data.resolved_airline('commercial',None,None,None),'Unknown airline')

    def test_new_exported_airline_prefixes_have_grounded_names(self):
        expected={
            'IMX358':'Zimex Aviation', 'TKJ7BX':'AJet',
            'DAH3131':'Air Algérie', 'UBT86F':'Norse Atlantic UK',
            'MEA201':'Middle East Airlines', 'NCR652':'National Airlines',
            'ALK504':'SriLankan Airlines', 'BOX192':'AeroLogic',
            'AZG1970':'Silk Way West Airlines',
        }
        for call,company in expected.items():
            self.assertEqual(data.resolved_airline('commercial',None,None,call),company)
        self.assertEqual(data.resolved_airline('commercial',None,None,None),'Unknown airline')

    def test_empty_calendar_day_marked_without_data(self):
        analysis=data.analyze({'period':'custom','start':'2025-01-01T00:00',
                               'end':'2025-01-05T00:00','bucket':'day',
                               'metric':'flights'})
        self.assertTrue(all('has_data' in x for x in analysis['series']))
        self.assertTrue(all(x['has_data'] is False for x in analysis['series']))

    def test_dynamic_rolling_months(self):
        lo,hi,period=data.resolve_period({'period':'rolling','amount':'1','unit':'months'})
        self.assertGreater(hi-lo,27*86400)
        self.assertLess(hi-lo,32*86400)

    def test_raw_tables_search_and_detail(self):
        self.assertIn('all_sightings',[t['name'] for t in data.list_tables()])
        d=data.table_rows('all_sightings',1,10,'4ca')
        self.assertTrue(d['rows'])
        self.assertTrue(data.aircraft_search('A320'))
        self.assertEqual(data.aircraft_detail('4ca123')['aircraft']['aircraft_type'],'A320')
        self.assertRaises(data.DataError,data.table_rows,'sqlite_master')

    def test_iso_epoch_uk_summer(self):
        self.assertEqual(data.epoch('2026-07-01T12:00'),int(datetime(2026,7,1,11,0,tzinfo=timezone.utc).timestamp()))


    def test_all_time_patterns_are_cached_across_minute_changes(self):
        data._CACHE.clear()
        payload={'weekday':[],'hourly':[]}
        with patch.object(data,'resolve_period',side_effect=[(100,10000,'all'),(100,10100,'all')]), \
             patch.object(data,'_patterns_uncached',return_value=payload) as calculate:
            self.assertIs(data.patterns({'period':'all','metric':'flights'}),payload)
            self.assertIs(data.patterns({'period':'all','metric':'flights'}),payload)
        self.assertEqual(calculate.call_count,1)
        data._CACHE.clear()

    def test_expired_all_time_patterns_serve_last_good_snapshot_and_refresh_async(self):
        data._CACHE.clear()
        args={'period':'all','metric':'flights','exclude_days':'2026-11-09'}
        start,end,_=data.resolve_period(args)
        filters=data.validate_filters(args)
        excluded=data.excluded_dates_from_args(args['exclude_days'])
        key=('patterns',start//60,0,'flights',tuple(sorted(filters.items())),tuple(sorted(excluded)))
        snapshot={'weekday':[{'key':'0','value':12.5}],'hourly':[]}
        data._CACHE[key]=(data.monotonic()-data.ALL_TIME_PATTERN_CACHE_SECONDS-1,snapshot)
        try:
            with patch.object(data,'_read_traffic_snapshot',return_value=None), \
                 patch.object(data,'_schedule_pattern_refresh') as refresh:
                result=data.patterns(args)
            self.assertTrue(result['_cache_stale'])
            self.assertEqual(result['weekday'],snapshot['weekday'])
            refresh.assert_called_once_with(key,start,end,'flights',filters,excluded)
        finally:
            data._CACHE.clear()

    def test_background_pattern_refresh_replaces_snapshot(self):
        data._CACHE.clear()
        args={'period':'all','metric':'flights','exclude_days':'2026-11-09'}
        start,end,_=data.resolve_period(args)
        filters=data.validate_filters(args)
        excluded=data.excluded_dates_from_args(args['exclude_days'])
        key=('patterns',start//60,0,'flights',tuple(sorted(filters.items())),tuple(sorted(excluded)))
        fresh={'weekday':[{'key':'0','value':14.0}],'hourly':[]}
        try:
            with patch.object(data,'_patterns_uncached',return_value=fresh) as calculate:
                self.assertTrue(data._refresh_pattern_cache(key,start,end,'flights',filters,excluded))
            calculate.assert_called_once_with(start,end,'flights',filters,excluded,background=True)
            self.assertIs(data._take_cached(key,data.ALL_TIME_PATTERN_CACHE_SECONDS),fresh)
        finally:
            data._CACHE.clear()

    def test_background_pattern_scan_yields_database_slot_between_chunks(self):
        class TrackingSemaphore:
            def __init__(self):self.held=False;self.acquired=0;self.released=0
            def acquire(self,*,blocking=True):
                self.assert_nonblocking=not blocking
                if self.held:return False
                self.held=True;self.acquired+=1;return True
            def release(self):
                if not self.held:raise AssertionError('database slot released twice')
                self.held=False;self.released+=1
        class Cursor:
            def __init__(self,row):self.row=row
            def __iter__(self):return iter([self.row])
        class ReadOnlyConnection:
            def set_progress_handler(self,*args):pass
            def execute(self,sql,params):return Cursor(tuple(params[:2]))
            def close(self):pass

        slot=TrackingSemaphore()
        db=ReadOnlyConnection()
        with (
            patch.object(data,'connection',return_value=db),
            patch.object(data,'_DB_SEM',slot),
            patch.object(data,'_PATTERN_QUERY_CHUNK_SECONDS',3600),
            patch.object(data,'sleep') as pause,
        ):
            rows=list(data._iter_pattern_rows('SELECT ?',[],0,7200,background=True))
        self.assertEqual(rows,[(0,3600),(3600,7200)])
        self.assertEqual((slot.acquired,slot.released),(2,2))
        self.assertFalse(slot.held)
        self.assertTrue(slot.assert_nonblocking)
        pause.assert_called_once_with(0.01)

    def test_background_filtered_patterns_match_foreground_results(self):
        args={'period':'last_7d','metric':'aircraft','category':'military'}
        start,end,_=data.resolve_period(args)
        filters=data.validate_filters(args)
        excluded=frozenset()
        expected=data._patterns_uncached(start,end,'aircraft',filters,excluded)
        actual=data._patterns_uncached(start,end,'aircraft',filters,excluded,background=True)
        self.assertEqual(actual,expected)

    def test_traffic_warmup_runs_after_startup_delay_and_repeats_every_five_minutes(self):
        data._WARMUP_STARTED=False
        try:
            with patch.object(data,'sleep',side_effect=[None,RuntimeError('stop loop')]) as wait, \
                 patch('threading.Thread') as thread, \
                 patch.object(data,'_warm_default_traffic_snapshots') as warm:
                data.start_warmup()
                worker=thread.call_args.kwargs['target']
                with self.assertRaises(RuntimeError):
                    worker()
            self.assertEqual([call.args[0] for call in wait.call_args_list],[8,300])
            warm.assert_called_once()
            self.assertEqual(data.TRAFFIC_CACHE_SECONDS,300)
        finally:
            data._WARMUP_STARTED=False

    def test_traffic_cache_warmup_is_idempotent_and_nonblocking(self):
        data._WARMUP_STARTED=False
        with patch.object(threading,'Thread') as thread:
            data.start_warmup()
            data.start_warmup()
        thread.assert_called_once()
        thread.return_value.start.assert_called_once()
        data._WARMUP_STARTED=False


    def test_traffic_snapshot_is_persisted_and_reloaded(self):
        with tempfile.TemporaryDirectory() as folder:
            cache_path=Path(folder)/'traffic-cache.json'
            payload={'total':42,'series':[{'key':'2026-12-01','value':42}]}
            try:
                with patch.object(data,'_TRAFFIC_CACHE_PATH',cache_path):
                    data._TRAFFIC_CACHE_LOADED=False
                    data._TRAFFIC_CACHE_ENTRIES={}
                    data._write_traffic_snapshot('normal-view',payload)
                    self.assertTrue(cache_path.is_file())
                    data._TRAFFIC_CACHE_LOADED=False
                    data._TRAFFIC_CACHE_ENTRIES={}
                    saved=data._read_traffic_snapshot('normal-view')
                    self.assertIsNotNone(saved)
                    self.assertEqual(saved[1],payload)
                    self.assertTrue(saved[0]>0)
            finally:
                data._TRAFFIC_CACHE_LOADED=False
                data._TRAFFIC_CACHE_ENTRIES={}

    def test_traffic_snapshot_keys_are_stable_for_rolling_windows_and_skip_filters(self):
        args={'period':'rolling','amount':'7','unit':'days','metric':'flights','bucket':'auto'}
        filters=data.validate_filters({})
        first=data._traffic_snapshot_key('analytics',args,'rolling','flights','day',filters)
        shifted={**args,'start':'2026-12-01T00:00','end':'2026-12-08T00:00'}
        second=data._traffic_snapshot_key('analytics',shifted,'rolling','flights','day',filters)
        self.assertEqual(first,second)
        filtered={**filters,'category':'military'}
        self.assertIsNone(data._traffic_snapshot_key('analytics',args,'rolling','flights','day',filtered))

    def test_all_time_pattern_snapshot_survives_memory_cache_reset(self):
        args={'period':'all','metric':'aircraft'}
        filters=data.validate_filters(args)
        excluded=data.excluded_dates_from_args('')
        key=data._traffic_snapshot_key('patterns',args,'all','aircraft',None,filters,excluded)
        payload={'weekday':[{'key':'0','value':2.5}],'hourly':[],'heatmap':[]}
        data._CACHE.clear()
        with patch.object(data,'resolve_period',return_value=(100,200,'all')), \
             patch.object(data,'_patterns_uncached',return_value=payload) as calculate:
            first=data.patterns(args)
            self.assertEqual(first,payload)
            data._CACHE.clear()
            second=data.patterns(args)
        self.assertEqual(second,payload)
        self.assertEqual(calculate.call_count,1)
        self.assertEqual(data._read_traffic_snapshot(key)[1],payload)

    def test_stale_traffic_snapshot_is_served_and_refresh_is_scheduled(self):
        args={'period':'rolling','amount':'7','unit':'days','metric':'flights','bucket':'auto'}
        filters=data.validate_filters(args)
        key=data._traffic_snapshot_key('analytics',args,'rolling','flights','day',filters)
        snapshot={'total':9,'series':[{'key':'old','value':9}],'breakdowns':{}}
        stale_at=datetime.now(timezone.utc).timestamp()-data.TRAFFIC_CACHE_SECONDS-1
        data._CACHE.clear()
        with patch.object(data,'resolve_period',return_value=(100,100+7*86400,'rolling')), \
             patch.object(data,'_take_cached',return_value=None), \
             patch.object(data,'_read_traffic_snapshot',return_value=(stale_at,snapshot)), \
             patch.object(data,'_schedule_analytics_refresh') as refresh:
            result=data.analyze(args)
        self.assertTrue(result['_cache_stale'])
        self.assertEqual(result['total'],9)
        refresh.assert_called_once_with(key,args)

    def test_background_analytics_refresh_replaces_snapshot_on_success(self):
        args={'period':'rolling','amount':'7','unit':'days','metric':'flights','bucket':'auto'}
        filters=data.validate_filters(args)
        key=data._traffic_snapshot_key('analytics',args,'rolling','flights','day',filters)
        fresh={'total':14,'series':[{'key':'new','value':14}]}
        with tempfile.TemporaryDirectory() as folder:
            cache_path=Path(folder)/'traffic-cache.json'
            try:
                with patch.object(data,'_TRAFFIC_CACHE_PATH',cache_path), \
                     patch.object(data,'resolve_period',return_value=(100,200,'rolling')), \
                     patch.object(data,'_analyze_uncached',return_value=fresh):
                    data._TRAFFIC_CACHE_LOADED=False
                    data._TRAFFIC_CACHE_ENTRIES={}
                    self.assertTrue(data._refresh_analytics_snapshot(key,args))
                    self.assertEqual(data._read_traffic_snapshot(key)[1],fresh)
            finally:
                data._TRAFFIC_CACHE_LOADED=False
                data._TRAFFIC_CACHE_ENTRIES={}

    def test_failed_background_analytics_refresh_preserves_last_good_snapshot(self):
        args={'period':'rolling','amount':'7','unit':'days','metric':'flights','bucket':'auto'}
        filters=data.validate_filters(args)
        key=data._traffic_snapshot_key('analytics',args,'rolling','flights','day',filters)
        old={'total':8,'series':[{'key':'old','value':8}]}
        with tempfile.TemporaryDirectory() as folder:
            cache_path=Path(folder)/'traffic-cache.json'
            try:
                with patch.object(data,'_TRAFFIC_CACHE_PATH',cache_path):
                    data._TRAFFIC_CACHE_LOADED=False
                    data._TRAFFIC_CACHE_ENTRIES={}
                    data._write_traffic_snapshot(key,old)
                    with patch.object(data,'resolve_period',return_value=(100,200,'rolling')), \
                         patch.object(data,'_analyze_uncached',side_effect=data.DataError('temporary timeout')):
                        with self.assertRaises(data.DataError):
                            data._refresh_analytics_snapshot(key,args)
                    self.assertEqual(data._read_traffic_snapshot(key)[1],old)
            finally:
                data._TRAFFIC_CACHE_LOADED=False
                data._TRAFFIC_CACHE_ENTRIES={}

    def test_default_traffic_warmup_includes_chart_and_calendar(self):
        with patch.object(data,'analyze') as analyze, \
             patch.object(data,'_schedule_default_pattern_refresh') as patterns:
            data._warm_default_traffic_snapshots()
        self.assertEqual(analyze.call_count,2)
        self.assertEqual(analyze.call_args_list[0].args[0],
                         {'period':'rolling','amount':'7','unit':'days','metric':'flights','bucket':'auto'})
        self.assertEqual(analyze.call_args_list[1].args[0]['bucket'],'day')
        patterns.assert_called_once()



if __name__=='__main__':unittest.main()
