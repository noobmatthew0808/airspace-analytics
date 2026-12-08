import tempfile
import unittest
from datetime import date,timedelta,datetime,timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit
from backend import tracker as t

class TrackerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.p=patch.object(t,'PATH',Path(self.tmp.name)/'tracker.sqlite3');self.p.start()
        self.day=date.today().isoformat()
        self.s=t.clean(dict(flight='BA 123',date=self.day,origin='LGW',destination='BTS',notify=True))
    def tearDown(self):
        self.p.stop();self.tmp.cleanup()
    def test_suggestions_are_dated_read_only_and_deduplicated(self):
        row=dict(flight_code='BA123',date=self.day,from_airport='LGW',to_airport='BTS')
        old=dict(row,date=(date.today()-timedelta(days=2)).isoformat())
        self.assertEqual(len(t.suggestions([row,row,old],[],self.day)),1)
        self.assertEqual(t.suggestions([row], [self.s],self.day),[])
        self.assertEqual(row['flight_code'],'BA123')
    def test_trip_crud_and_keys_do_not_escape(self):
        t.mutate({'action':'add',**self.s})
        with self.assertRaises(ValueError):t.mutate({'action':'add',**self.s})
        t.save_key({'provider':'flightbyte','key':'test_key_12345'})
        self.assertTrue(t.settings()['flightbyte']['key_set'])
        self.assertNotIn('test_key_12345',str(t.settings()))
        with self.assertRaises(ValueError):t.save_key({'provider':'aerodatabox','key':'test_key_12345'})
        with patch.object(t.flights_log,'_CACHE',{'rows':[]}):
            snapshot=t.snapshot()
        self.assertNotIn('test_key_12345',str(snapshot))
        id=snapshot['trips'][0]['id']
        t.mutate({'action':'pause','id':id})
        self.assertFalse(t.snapshot()['trips'][0]['active'])
        t.mutate({'action':'delete','id':id})
        self.assertEqual(t.snapshot()['trips'],[])
    def test_flightbyte_exact_date_and_route(self):
        p={'carrierCode':'BA','flightNumber':'123','date':self.day,
           'departure':{'airport':{'iata':'LGW'},'gate':'12','times':{'scheduledGate':{'local':self.day+'T10:00:00'}}},
           'arrival':{'airport':{'iata':'BTS'},'baggage':'3','times':{'scheduledGate':{'local':self.day+'T13:00:00'}}},
           'equipment':{'tailNumber':'G-TEST'},'status':{'label':'Boarding'}}
        d=t.parse_flightbyte(p,self.s)
        self.assertEqual(d['dep_gate'],'12');self.assertEqual(d['belt'],'3')
        self.assertEqual(d['arrival_date'],self.day)
        self.assertFalse(t.parse_flightbyte(dict(p,date='2020-01-01'),self.s))
        self.assertFalse(t.parse_flightbyte(dict(p,arrival={'airport':{'iata':'LHR'}}),self.s))
    def test_flightbyte_gate_and_runway_times_are_separate(self):
        s=dict(self.s,flight='U2883',origin='LGW',destination='JER',date='2026-11-28')
        def stamp(clock):return {'local':'2026-11-28T'+clock+':00'}
        p={'carrierCode':'U2','flightNumber':'883','date':s['date'],
           'departure':{'airport':{'iata':'LGW'},'times':{'scheduledGate':stamp('19:00'),'actualGate':stamp('18:55'),'actualRunway':stamp('19:04')}},
           'arrival':{'airport':{'iata':'JER'},'times':{'scheduledGate':stamp('20:00'),'actualGate':stamp('19:46'),'actualRunway':stamp('19:42')}}}
        d=t.parse_flightbyte(p,s)
        for k,clock in [('dep_gate_actual','18:55'),('dep_runway_actual','19:04'),('arr_runway_actual','19:42'),('arr_gate_actual','19:46')]:
            self.assertEqual(d[k],stamp(clock)['local'])
        self.assertNotIn('dep_actual',d)
        self.assertNotIn('arr_actual',d)
        del p['arrival']['times']['actualRunway']
        self.assertNotIn('arr_runway_actual',t.parse_flightbyte(p,s))
    def test_flightbyte_utc_only_runway_uses_airport_zone(self):
        p={'carrierCode':'BA','flightNumber':'123','date':self.day,
           'departure':{'airport':{'iata':'LGW'},'times':{}},
           'arrival':{'airport':{'iata':'BTS','timezone':'Europe/Bratislava'},'times':{'actualRunway':{'utc':'2026-11-28T19:42:00Z'}}}}
        self.assertEqual(t.parse_flightbyte(p,self.s)['arr_runway_actual'],'2026-11-28T20:42:00+01:00')
    def test_confirmed_times_do_not_get_overwritten_by_lower_priority(self):
        f={}
        self.assertEqual(t._merge(f,{'dep_runway_actual':'19:04'},'flightbyte',100),[('dep_runway_actual','19:04')])
        self.assertEqual(t._merge(f,{'dep_runway_actual':'19:05'},'airlabs',4000),[])
        self.assertEqual(f['dep_runway_actual']['value'],'19:04')
        self.assertEqual(t._merge(f,{'dep_runway_actual':'19:06'},'flightbyte',4001),[('dep_runway_actual','19:06')])
    def test_historical_timing_recheck_preserves_paused_trip_and_does_not_notify(self):
        spec=dict(self.s,date=(date.today()-timedelta(days=3)).isoformat())
        t.mutate({'action':'add',**spec})
        t.save_key({'provider':'flightbyte','key':'test_key_12345'})
        id=t.snapshot()['trips'][0]['id']
        t.mutate({'action':'pause','id':id})
        with patch.object(t.threading,'Thread') as thread:
            try:
                t.mutate({'action':'refresh_timing','id':id})
                thread.assert_called_once()
                self.assertTrue(thread.call_args.kwargs['kwargs']['historical'])
                with self.assertRaises(ValueError):t.mutate({'action':'refresh_timing','id':id})
            finally:t._busy.discard('flightbyte')
        with patch.object(t,'_request',return_value={'dep_runway_actual':spec['date']+'T19:04:00','status':'Arrived'}):
            t._work(id,spec,'flightbyte','test_key_12345',{},historical=True)
        trip=t.snapshot()['trips'][0]
        self.assertFalse(trip['active'])
        # The recheck still excludes provider status; runway evidence now derives
        # Departed, rather than accepting the fixture's unrelated Arrived status.
        self.assertEqual(trip['fields']['status']['value'],'Departed')
        self.assertEqual(trip['events'][0]['field'],'dep_runway_actual')
        self.assertEqual(trip['events'][0]['delivery'],'none')
    def test_aviationstack_and_airlabs_never_select_ambiguous_leg(self):
        r={'flight':{'iata':'BA123'},'flight_date':self.day,'departure':{'iata':'LGW','gate':'8'},'arrival':{'iata':'BTS','baggage':'4'}}
        self.assertEqual(t.parse_aviationstack({'data':[r]},self.s)['belt'],'4')
        self.assertFalse(t.parse_aviationstack({'data':[r,r]},self.s))
        a={'flight_iata':'BA123','dep_iata':'LGW','arr_iata':'BTS','dep_time':self.day+' 10:00','arr_baggage':'5'}
        self.assertEqual(t.parse_airlabs({'response':[a]},self.s)['belt'],'5')
        self.assertFalse(t.parse_airlabs({'response':[dict(a,dep_time='2020-01-01 10:00')]},self.s))
    def test_aerodatabox_date_and_registration(self):
        r={'number':'BA 123','departure':{'airport':{'iata':'LGW'},'scheduledTime':{'local':self.day+'T10:00:00'}},
           'arrival':{'airport':{'iata':'BTS'},'baggageBelt':'7'},'aircraft':{'reg':'G-TEST'}}
        self.assertEqual(t.parse_aerodatabox([r],self.s)['registration'],'G-TEST')
        self.assertFalse(t.parse_aerodatabox([r,r],self.s))
    def test_aerodatabox_live_contract_fields_and_quality(self):
        s=dict(self.s,flight='EY66',origin='LHR',destination='AUH')
        r={'number':'EY66','status':'EnRoute','callSign':'ETD66',
           'departure':{'airport':{'iata':'LHR'},'scheduledTime':{'local':self.day+'T19:20:00+00:00'},
                        'revisedTime':{'local':self.day+'T19:32:00+00:00'},'runwayTime':{'local':self.day+'T19:45:00+00:00'},'runway':'27L',
                        'gate':'10','terminal':'4','checkInDesk':'D','quality':['Live']},
           'arrival':{'airport':{'iata':'AUH'},'scheduledTime':{'local':self.day+'T06:30:00+04:00'},
                      'revisedTime':{'local':self.day+'T05:52:00+04:00'},'predictedTime':{'local':self.day+'T05:47:00+04:00'},'baggageBelt':'6','quality':['Basic']},
           'aircraft':{'reg':'A6-XWG','modeS':'8966ce','model':'Airbus A350-1000'},
           'lastUpdatedUtc':self.day+'T20:01:00Z',
           'location':{'lat':25.25,'lon':54.65,'altitude':{'feet':37000},'groundSpeed':{'kt':451},
                       'trueTrack':{'deg':112},'vsiFpm':-300,'reportedAtUtc':self.day+'T20:00:00Z'}}
        out=t.parse_aerodatabox([r],s)
        self.assertEqual(out['dep_gate_actual'],self.day+'T19:32:00+00:00')
        self.assertEqual(out['dep_runway_actual'],self.day+'T19:45:00+00:00')
        self.assertEqual(out['arr_est'],self.day+'T05:52:00+04:00')
        self.assertEqual(out['arr_data_quality'],'Basic')
        self.assertEqual(out['dep_runway'],'27L')
        self.assertEqual(out['api_updated_at'],self.day+'T20:01:00+00:00')
        self.assertEqual((out['aircraft_hex'],out['aircraft_type'],out['callsign']),('8966ce','Airbus A350-1000','ETD66'))
        self.assertEqual((out['live_latitude'],out['live_longitude'],out['live_altitude_ft'],out['live_speed_kt'],out['live_track_deg']),('25.25000','54.65000','37000','451','112'))
        self.assertNotIn('live_latitude',t.parse_aerodatabox([dict(r,location={'lat':91,'lon':54})],s))
        self.assertFalse(t.parse_aerodatabox([dict(r,number='EY67')],s))
        estimated=dict(r,status='Expected',arrival={**r['arrival'],'revisedTime':None})
        self.assertEqual(t.parse_aerodatabox([estimated],s)['arr_est'],self.day+'T05:47:00+04:00')
        self.assertEqual(t._status('CanceledUncertain'),('Status uncertain',0))
    def test_aerodatabox_uses_current_single_day_endpoint_and_live_position(self):
        with patch.object(t,'_json',return_value=[]) as get:
            t._request('aerodatabox',self.s,'test_api_key',{})
        url=get.call_args.args[0]
        self.assertEqual(urlsplit(url).path,'/flights/number/BA123')
        query=parse_qs(urlsplit(url).query)
        self.assertEqual(query,{'dateLocal':[self.day],'dateLocalRole':['Departure'],'withLocation':['true']})
        self.assertNotIn('withFlightPlan',query)
    def test_board_requires_current_feed_for_gate(self):
        stamp=datetime.fromisoformat(self.day+'T12:00:00+00:00').timestamp()
        d={'iata':'LGW','dir':'dep','date':self.day,'tz':'Europe/London','source':'feed','boardFetched':stamp,
           'rows':[{'flightNumber':'BA123','counterpart':{'iata':'BTS'},'basis':'board','planTime':self.day+'T12:00:00Z','gate':'14','callsign':'BAW123'}]}
        self.assertEqual(t.parse_board(d,self.s,'dep',self.day,stamp)['dep_gate'],'14')
        self.assertNotIn('dep_gate',t.parse_board(d,self.s,'dep',self.day,stamp+1000))
        self.assertFalse(t.parse_board(dict(d,truncated=True),self.s,'dep',self.day,stamp))
    def test_dedup_and_priority(self):
        f={}
        self.assertEqual(t._merge(f,{'dep_gate':'7'},'mapflights',100),[('dep_gate','7')])
        self.assertFalse(t._merge(f,{'dep_gate':'7'},'mapflights',101))
        self.assertFalse(t._merge(f,{'dep_gate':'8'},'flightbyte',102))
        self.assertFalse(t._merge(f,{'dep_gate':None},'mapflights',103))
        self.assertEqual(f['dep_gate']['value'],'7')
        self.assertEqual(t._merge(f,{'dep_gate':'9'},'mapflights',104),[('dep_gate','9')])
    def test_persistent_quota_and_cooldown(self):
        now=int(datetime.now(timezone.utc).timestamp())
        with t.db() as c:
            self.assertTrue(t._claim(c,'x','flightbyte',self.s,now))
            self.assertFalse(t._claim(c,'x','flightbyte',self.s,now+1))
        with t.db() as c:
            self.assertEqual(t._usage(c,'flightbyte',now),1)
            c.executemany('INSERT INTO attempts VALUES(?,?)',[('flightbyte',now)]*109)
            self.assertFalse(t._claim(c,'y','flightbyte',self.s,now))

    def test_airlabs_single_flight_exact_date_and_route(self):
        r={'flight_iata':'BA123','dep_iata':'LGW','arr_iata':'BTS','dep_time':self.day+' 10:00','dep_gate':'12','arr_baggage':'4','arr_gate':'A2','dep_actual':self.day+' 10:03','status':'landed'}
        d=t.parse_airlabs_flight({'response':r},self.s)
        self.assertEqual(d['dep_gate'],'12');self.assertEqual(d['belt'],'4');self.assertEqual(d['arr_gate'],'A2')
        self.assertEqual(d['dep_actual'],self.day+'T10:03:00');self.assertEqual(d['status'],'landed')
        self.assertFalse(t.parse_airlabs_flight({'response':dict(r,dep_time='2020-01-01 10:00')},self.s))
        self.assertFalse(t.parse_airlabs_flight({'response':dict(r,arr_iata='TAT')},self.s))
    def test_airport_windows_use_absolute_times(self):
        now=int(datetime.now(timezone.utc).timestamp())
        stamp=lambda n:datetime.fromtimestamp(n,timezone.utc).isoformat()
        f={'dep_window_scheduled':{'value':stamp(now+3600)},'arr_window_scheduled':{'value':stamp(now+10800)}}
        self.assertEqual(t._airport_window(f,now),'departure')
        self.assertEqual(t._poll_delay('flightbyte',self.s,now,f),900)
        self.assertEqual(t._airport_window(f,now+10200),'arrival')
        self.assertEqual(t._poll_delay('flightbyte',self.s,now+10200,f),600)
        self.assertEqual(t._poll_delay('airlabs',self.s,now+10200,f,'flight'),300)
        f['arr_window_actual']={'value':stamp(now-7200)}
        self.assertEqual(t._airport_window(f,now),'finished')
        self.assertEqual(t._poll_delay('flightbyte',self.s,now,f),21600)
    def test_airlabs_slots_share_quota(self):
        now=int(datetime.now(timezone.utc).timestamp())
        with t.db() as c:
            self.assertTrue(t._claim(c,'x','airlabs',self.s,now,{},'flight'))
            self.assertTrue(t._claim(c,'x','airlabs',self.s,now))
            self.assertFalse(t._claim(c,'x','airlabs',self.s,now+1,{},'flight'))
            self.assertEqual(t._usage(c,'airlabs',now),2)
            c.executemany('INSERT INTO attempts VALUES(?,?)',[('airlabs',now)]*898)
            self.assertFalse(t._claim(c,'y','airlabs',self.s,now,{},'flight'))
            self.assertFalse(t._claim(c,'y','airlabs',self.s,now))
    def test_missing_airport_values_do_not_erase_assignments(self):
        f={}
        t._merge(f,{'dep_gate':'14','belt':'4'},'flightbyte',100)
        self.assertEqual(t._merge(f,{'dep_gate':None,'belt':''},'flightbyte',200),[])
        self.assertEqual(f['dep_gate']['value'],'14')
        self.assertEqual(f['belt']['value'],'4')
        self.assertEqual(t._merge(f,{'belt':'5'},'flightbyte',300),[('belt','5')])

    def test_acars_window_overnight_and_legacy_airport_zones(self):
        fields={'dep_scheduled':{'value':'2026-12-15T23:30:00'},'arr_scheduled':{'value':'2026-12-16T03:00:00'}}
        s=dict(self.s,origin='LTN',destination='TAT')
        start,end=t._acars_window(s,fields)
        self.assertEqual(datetime.fromtimestamp(start,timezone.utc).isoformat(),'2026-12-15T22:30:00+00:00')
        self.assertEqual(datetime.fromtimestamp(end,timezone.utc).isoformat(),'2026-12-16T02:30:00+00:00')
        self.assertIsNone(t._acars_window(s,{}))
    def test_tracker_passes_registration_and_published_flight(self):
        fields={'registration':{'value':'G-EZDL'},'callsign':{'value':'EZY883'}}
        with patch.object(t.acars,'search_trip',return_value={'id':'session'}) as search,patch.object(t,'_sessions',{}):
            t._start_acars('trip',self.s,fields,(100,200))
            search.assert_called_once_with('trip','BA123','G-EZDL','EZY883',100,200)

    def test_acars_history_retains_only_eligible_public_text(self):
        now=int(datetime.now(timezone.utc).timestamp())
        msgs=[{'timestamp':now-20,'reg':'G-EZDL','flight':'U20883','label':'WX','protocol':'VDL2','text':'TEST WX','public_category':'weather','sources':['vdliq']},
              {'timestamp':now-10,'reg':'G-EZDL','flight':'U20883','label':'XX','text':'PRIVATE TEST','sources':['vdliq']},
              {'timestamp':now-5,'reg':'G-EZDL','flight':'U20883','label':'XX','text':'AVIO TEST','sources':['avio']}]
        with patch.object(t,'_sessions',{'x':('G-EZDL','session')}),patch.object(t.acars,'peek_trip',return_value={'messages':msgs}):
            with t.db() as c:
                t._capture_acars(c,'x');t._capture_acars(c,'x')
                saved=t._saved_acars(c,'x',[])
                self.assertEqual(len(saved),2)
                self.assertEqual(saved[0]['text'],'')
                self.assertEqual(saved[1]['text'],'TEST WX')
                self.assertEqual(len(t._saved_acars(c,'x',msgs)),3)

    def test_status_cannot_regress_and_actuals_repair_stale_status(self):
        f={}
        t._merge(f,{'status':'Departed','arr_est':'2026-12-02T12:22:00'},'flightbyte',100)
        self.assertFalse(t._merge(f,{'status':'Expected','arr_est':'2026-12-02T12:15:00'},'aerodatabox',3700))
        self.assertEqual(f['status']['value'],'Departed')
        self.assertEqual(f['arr_est']['value'],'2026-12-02T12:22:00')
        t._merge(f,{'arr_runway_actual':'2026-12-02T12:09:00','arr_gate_actual':'2026-12-02T12:14:00'},'flightbyte',4000)
        self.assertEqual(f['status']['value'],'Arrived')
        self.assertFalse(t._merge(f,{'status':'Expected','arr_est':'2026-12-02T12:12:00'},'aerodatabox',8000))
        self.assertEqual(f['status']['value'],'Arrived')
        f['status']={'value':'Expected','source':'aerodatabox','at':9000}
        t._repair_status(f)
        self.assertEqual(f['status']['value'],'Arrived')

    def test_status_and_eta_are_silent_and_old_assignments_expire(self):
        now=int(datetime.now(timezone.utc).timestamp())
        s=dict(self.s,notify=True)
        f={'status':{'value':'Arrived'},'belt':{'value':'B3'}}
        with patch.object(t,'_acars_window',return_value=(now-3600,now-7200)):
            self.assertFalse(t._assignment_push(s,f,'belt',now))
        with patch.object(t,'_acars_window',return_value=(now-3600,now+3600)):
            for k in ('status','arr_est','arr_runway_actual','dep_gate','registration'):
                self.assertFalse(t._assignment_push(s,f,k,now))
            self.assertTrue(t._assignment_push(s,f,'belt',now))
        with t.db() as c:
            c.execute('INSERT INTO trips(id,spec,fields) VALUES(?,?,?)',('x',__import__('json').dumps(s),__import__('json').dumps(f)))
            c.executemany("INSERT INTO timeline(trip,field,value,source,at,delivery) VALUES('x',?,?, 'flightbyte',?,'pending')",[('status','Expected',now),('arr_est','12:22',now),('belt','B3',now-3600)])
        with patch.object(t,'_open') as send:
            t.deliver();send.assert_not_called()
        with t.db() as c:
            self.assertEqual([r['delivery'] for r in c.execute('SELECT delivery FROM timeline ORDER BY id')],['suppressed','suppressed','expired'])

    def test_live_tracker_accepts_operational_callsign_only_with_matching_route(self):
        now=datetime(2026,12,2,18,15,tzinfo=timezone.utc).timestamp()
        spec=dict(self.s,flight='U28625',date='2026-12-02',destination='BER')
        fields={k:{'value':v} for k,v in {'registration':'G-UJEB','callsign':'EZY8625','dep_scheduled':'2026-12-02T18:00:00','arr_scheduled':'2026-12-02T20:55:00','status':'Scheduled'}.items()}
        obs=dict(status='Flying LGW–BER',callsign='EZY98TR',route='LGW–BER',route_confidence='plausible',last_observed_at=now-3,source='Your antenna',hex='abcdef')
        self.assertEqual(t._acars_window(spec,fields),(now-4500,now+7800))
        with patch.object(t.flights_cache,'_started',True),patch.object(t.flights_cache,'read',return_value={'aircraft':{'G-UJEB':obs}}):
            self.assertEqual(t._matched_live(spec,fields,now)['callsign'],'EZY98TR')
            self.assertEqual(t._matched_live(spec,fields,now)['status'],'Airborne')
            obs['route']='BER–LGW'
            self.assertFalse(t._matched_live(spec,fields,now))
            obs['route']='LGW–BER';obs['route_confidence']='usual'
            self.assertFalse(t._matched_live(spec,fields,now))
            obs['route_confidence']='reported';obs['last_observed_at']=now-121
            self.assertFalse(t._matched_live(spec,fields,now))
            obs['last_observed_at']=now-3;fields['status']['value']='Arrived'
            self.assertFalse(t._matched_live(spec,fields,now))

    def test_gate_polling_near_departure_and_inflight(self):
        spec=dict(self.s,destination='BER')
        now=datetime(2026,12,2,17,45,tzinfo=timezone.utc).timestamp()
        f={'dep_scheduled':{'value':'2026-12-02T18:00:00'},'arr_scheduled':{'value':'2026-12-02T20:55:00'}}
        self.assertEqual(t._airport_window(f,now,spec),'departure')
        self.assertEqual(t._poll_delay('flightbyte',spec,now,f),300)
        self.assertEqual(t._poll_delay('flightbyte',spec,now+30*60,f),300)
        self.assertEqual(t._airport_window(f,now+60*60,spec),'inflight')
        self.assertEqual(t._poll_delay('airlabs',spec,now+60*60,f,'flight'),300)

    def test_flightbyte_prefers_documented_phase(self):
        p={'carrierCode':'BA','flightNumber':'123','date':self.day,'departure':{'airport':{'iata':'LGW'}},'arrival':{'airport':{'iata':'BTS'}},'status':{'label':'Scheduled','phase':'en_route'}}
        f={};t._merge(f,t.parse_flightbyte(p,self.s),'flightbyte',100)
        self.assertEqual(f['status']['value'],'Departed')
