"""Datalink adapters and session lifecycle; no external traffic or credentials."""
import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs
from urllib.error import HTTPError
from backend import acars, alerts

class Response(io.BytesIO):
    status=200
    headers={}
    def __init__(self,payload):
        super().__init__(json.dumps(payload).encode())

class AcarsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for obj,name,value in [(alerts,'DB_PATH',Path(self.tmp.name)/'alerts.sqlite3'),(acars,'_sessions',{}),(acars,'_next',{}),(acars,'_busy',set()),(acars,'_test_busy',set())]:
            p=patch.object(obj,name,value);p.start();self.addCleanup(p.stop)
        self.now=time.time()
        self.ident={'reg':'G-TEST','hex':'abcdef','aliases':[]}
        self.calls=[]
    def opener(self,*payloads):
        it=iter(payloads)
        def open(req,timeout=12):
            self.calls.append(req)
            return Response(next(it))
        return open
    def msg(self,**kwargs):
        return dict(timestamp=self.now-10,tail='G-TEST',flight='AB0012',text='TEST WEATHER',id='msg1',**kwargs)
    def test_avio(self):
        rows,note=acars.fetch('avio','G-TEST','reg',self.now-43200,self.now,'avio_testkey',dict(self.ident),opener=self.opener({'messages':[self.msg(),dict(self.msg(),tail='G-OTHER')]}))
        self.assertEqual(len(rows),1)
        self.assertIn('latest hour',note)
        self.assertEqual(parse_qs(urlsplit(self.calls[0].full_url).query)['tail'],['G-TEST'])
        self.assertEqual(self.calls[0].get_header('X-api-key'),'avio_testkey')
    def test_vdliq_archive_and_exact_matching(self):
        row={'timestamp':self.now-36000,'icaoHex':'abcdef','tail':'G-TEST','flightNumber':'AB0012','uuid':'vd1','sourceType':'VDL2','text':'TEST'}
        result,_=acars.fetch('vdliq','G-TEST','reg',self.now-43200,self.now,'iq_testkey',dict(self.ident),opener=self.opener({'messages':[row],'truncated':True}))
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]['protocol'],'VDL2')
        self.assertEqual(parse_qs(urlsplit(self.calls[0].full_url).query)['history'],['1'])
        self.assertEqual(self.calls[0].get_header('Authorization'),'Bearer iq_testkey')
    def test_airframes_resolves_registration_and_uses_icao(self):
        identity={'reg':'G-TEST','hex':'','aliases':[]}
        row={'id':1,'timestamp':acars._iso(self.now-60),'airframe':{'tail':'G-TEST','icao':'abcdef'},'sourceType':'ACARS','text':'TEST'}
        rows,_=acars.fetch('airframes','G-TEST','reg',self.now-43200,self.now,'key',identity,opener=self.opener({'tail':'G-TEST','icao':'abcdef'},[row]))
        self.assertEqual(len(rows),1)
        self.assertEqual(identity['hex'],'abcdef')
        self.assertEqual(parse_qs(urlsplit(self.calls[1].full_url).query)['icao'],['abcdef'])
    def test_drama(self):
        row={'id':'d1','timestamp':acars._iso(self.now-10),'registration':'G-TEST','flightNumber':'AB0012','cleanedText':'TEST','protocol':'ACARS'}
        rows,_=acars.fetch('drama','AB12','flight',self.now-43200,self.now,'key',{'reg':'','hex':''},opener=self.opener({'items':[row]}))
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['match'],'exact')
        self.assertEqual(parse_qs(urlsplit(self.calls[0].full_url).query)['flightNumber'],['AB12'])
    def test_callsign_and_linked_airframe(self):
        rows,_=acars.fetch('avio','TEST12','flight',self.now-3600,self.now,'key',dict(self.ident),opener=self.opener({'messages':[dict(self.msg(),adsb={'flight':'TEST12'}),dict(self.msg(),id='msg2',flight='AB15')]}))
        self.assertEqual([r['match'] for r in rows],['exact','linked airframe'])
    def test_normalization_and_dedup(self):
        a=acars._normal('avio',self.msg());b=acars._normal('vdliq',dict(self.msg(),id='msg2'))
        s={'messages':[],'since':self.now-3600}
        self.assertEqual(len(acars._merge(s,[a,b],self.now)),1)
        self.assertEqual(s['messages'][0]['sources'],['avio','vdliq'])
        self.assertEqual(acars._merge(s,[acars._normal('vdliq',dict(self.msg(),id='msg2'))],self.now),[])
        self.assertIsNone(acars._normal('avio',{'timestamp':'not a date','text':'x'}))
    def test_settings_reuse_and_redaction(self):
        alerts.save_avio({'key':'avio_testkey123'})
        alerts.save_adsbiq({'key':'iq_testkey123'})
        acars.save_key('airframes',{'key':'secret-airframes'})
        state=acars.settings()
        self.assertTrue(state['providers']['avio']['reused_key'])
        self.assertTrue(state['providers']['vdliq']['reused_key'])
        self.assertTrue(state['providers']['airframes']['key_set'])
        for key in ('avio_testkey123','iq_testkey123','secret-airframes'):
            self.assertNotIn(key,json.dumps(state))
        with patch.object(acars,'_request',return_value={'messages':[]}):
            self.assertTrue(acars.test('vdliq')['ok'])
        acars.save_key('vdliq',{'key':'other-test-key'})
        self.assertFalse(acars.settings()['providers']['vdliq']['test'])
    def test_session_tracking_notification_and_stop(self):
        alerts.save_notifier({'topic':'test-private'})
        s=acars.search({'query':'G-TEST','hours':12})
        self.assertEqual(s['kind'],'reg')
        acars.track({'id':s['id'],'duration':3})
        internal=acars._sessions[s['id']]
        msg=acars._normal('avio',self.msg())
        msg['timestamp']=internal['tracking_start']-1
        opener=self.opener({})
        acars._notify(internal,[msg],opener)
        self.assertEqual(len(self.calls),0)
        msg['timestamp']=internal['tracking_start']
        acars._notify(internal,[msg],opener)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(acars.read(s['id'])['notify_count'],1)
        self.assertNotIn('messages',acars.read()['tracking'][0])
        acars.stop({'id':s['id']})
        self.assertRaises(ValueError,acars.read,s['id'])
    def test_invalid_inputs_and_rate_limit(self):
        for q in ('../secret','<script>',''):
            self.assertRaises(ValueError,acars.search,{'query':q})
        self.assertRaises(ValueError,acars.search,{'query':'G-TEST','hours':99})
        def limited(req,timeout=12):
            raise HTTPError(req.full_url,429,'limited',{'Retry-After':'30'},None)
        with self.assertRaisesRegex(ValueError,'HTTP 429'):
            acars._request('drama',opener=limited)
        self.assertGreater(acars._next['drama'],time.monotonic())

    def test_resolve_baw14k_before_history(self):
        empty={'reg':'','hex':'','aliases':[]}
        payload={'now':self.now*1000,'ac':[{'r':'G-ZBLD','hex':'abcdef','flight':'BAW14K ','seen':1}]}
        with patch.object(acars,'_identity',return_value=empty):
            identity=acars._resolve_callsign('BAW14K',self.opener(payload))
        self.assertEqual(identity['reg'],'G-ZBLD')
        row={'timestamp':self.now-4*3600,'icaoHex':'abcdef','tail':'G-ZBLD','flightNumber':'BA0114','uuid':'fixture','sourceType':'VDL2','text':'Synthetic test message'}
        result,_=acars.fetch('vdliq','BAW14K','flight',self.now-6*3600,self.now,'key',identity,opener=self.opener({'messages':[row]}))
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]['match'],'linked airframe')
        self.assertTrue(urlsplit(self.calls[-1].full_url).path.endswith('/tail/G-ZBLD'))
        self.assertEqual(parse_qs(urlsplit(self.calls[-1].full_url).query)['history'],['1'])

    def test_cooldown_not_failure_and_ip_auth_is_separate(self):
        alerts.save_adsbiq({'key':'iq_testkey123'})
        acars._next['vdliq']=time.monotonic()+120
        with patch.object(acars,'_request') as request:
            result=acars.test('vdliq')
            request.assert_not_called()
        self.assertTrue(result['pending'])
        self.assertGreater(result['retry_seconds'],0)
        self.assertFalse(acars.settings()['providers']['vdliq']['test'])
        acars.save_key('vdliq',{'mode':'ip'})
        self.assertTrue(acars.settings()['providers']['vdliq']['ip_only'])
        with alerts.connect() as c:
            self.assertEqual(acars._key(c,'vdliq'),'')
            self.assertEqual(alerts._adsbiq_key(c),'iq_testkey123')
        acars.save_key('vdliq',{'mode':'existing'})
        with alerts.connect() as c:self.assertEqual(acars._key(c,'vdliq'),'iq_testkey123')

    def test_unresolved_callsign_text_match_is_labelled(self):
        row=dict(self.msg(),tail='G-TEST',text='TEST BAW14K')
        rows,note=acars.fetch('avio','BAW14K','flight',self.now-3600,self.now,'key',{'reg':'','hex':''},opener=self.opener({'messages':[row]}))
        self.assertEqual(rows[0]['match'],'text match')
        self.assertEqual(parse_qs(urlsplit(self.calls[0].full_url).query)['q'],['BAW14K'])
        self.assertIn('Callsign unresolved',note)

    def test_trip_search_isolated_and_bounded(self):
        now=self.now
        a=acars.search_trip('trip1','U2883','G-EZDL','EZY883',now-3600,now+3600,now)
        b=acars.search_trip('trip2','U2883','G-EZDL','EZY883',now-3600,now+3600,now)
        self.assertNotEqual(a['id'],b['id'])
        self.assertEqual(a['kind'],'reg')
        self.assertEqual(acars.search_trip('trip1','U2883','G-EZDL','EZY883',now-3600,now+3600,now)['id'],a['id'])
        self.assertIn('airframes',a['providers'])
    def test_trip_published_flight_filter_not_text(self):
        s=acars.search_trip('trip','U2883','','',self.now-3600,self.now+3600,self.now)
        self.assertEqual(s['identity']['trip_flight'],'U20883')
        row=dict(self.msg(),flight='U20883')
        rows,_=acars.fetch('avio','U2883','flight',self.now-3600,self.now,'key',s['identity'],opener=self.opener({'messages':[row]}))
        self.assertEqual(len(rows),1)
        self.assertEqual(parse_qs(urlsplit(self.calls[0].full_url).query)['flight'],['U20883'])
    def test_historical_trip_uses_absolute_archive_window(self):
        a=acars.search_trip('trip','U2883','G-EZDL','EZY883',self.now-3*86400,self.now-3*86400+7200,self.now)
        session=acars._sessions[a['id']]
        with patch.object(acars,'fetch',return_value=([],'')) as fetch,patch.object(acars,'_save_test'):
            acars._work('vdliq',session,'key')
            self.assertEqual(fetch.call_args.args[3:5],(session['since'],session['until']))
            self.assertTrue(fetch.call_args.args[7])
            self.assertTrue(session['providers']['vdliq']['finished'])
        with patch.object(acars,'fetch') as fetch:
            acars._work('avio',session,'key')
            fetch.assert_not_called()
            self.assertEqual(session['providers']['avio']['state'],'Limited')

    def test_trip_airframes_flight_filter(self):
        s=acars.search_trip('trip','U2883','','',self.now-3600,self.now+3600,self.now)
        row=dict(self.msg(),tail='',flight='U20883')
        result,_=acars.fetch('airframes','U2883','flight',self.now-3600,self.now,'key',s['identity'],opener=self.opener([row]))
        self.assertEqual(len(result),1)
        self.assertEqual(parse_qs(urlsplit(self.calls[0].full_url).query)['flight'],['U20883'])
    def test_historical_tail_miss_preserves_hex_fallback(self):
        a=acars.search_trip('trip','U2883','G-EZDL','EZY883',self.now-3*86400,self.now-3*86400+7200,self.now,hexcode='abcdef')
        session=acars._sessions[a['id']]
        with patch.object(acars,'fetch',return_value=([],'')),patch.object(acars,'_save_test'):
            acars._work('vdliq',session,'key')
            self.assertTrue(session['providers']['vdliq']['alternate_history'])
            self.assertFalse(session['providers']['vdliq'].get('finished',False))

    def test_registration_lookup_checks_returned_registration(self):
        a={'response':{'aircraft':{'registration':'G-EZDL','mode_s':'405B65'}}}
        self.assertEqual(acars._registration_hex('G-EZDL',self.opener(a)),'405b65')
        self.assertTrue(self.calls[-1].full_url.endswith('/aircraft/G-EZDL'))
        a['response']['aircraft']['registration']='G-OTHER'
        self.assertEqual(acars._registration_hex('G-EZDL',self.opener(a)),'')
    def test_dual_archive_queries_both_even_when_tail_has_matches(self):
        a=acars.search_trip('trip','U2883','G-EZDL','EZY883',self.now-3*86400,self.now-3*86400+7200,self.now,hexcode='405b65')
        session=acars._sessions[a['id']]
        msg=acars._normal('vdliq',dict(self.msg(),tail='G-EZDL',icaoHex='405b65',timestamp=session['since']+60))
        with patch.object(acars,'fetch',return_value=([msg],'')) as fetch,patch.object(acars,'_save_test'):
            acars._work('vdliq',session,'key')
            self.assertEqual(fetch.call_args.args[6]['lookup_by'],'tail')
            self.assertFalse(session['providers']['vdliq'].get('finished',False))
            acars._work('vdliq',session,'key')
            self.assertEqual(fetch.call_args.args[6]['lookup_by'],'hex')
            self.assertTrue(session['providers']['vdliq']['finished'])
        self.assertEqual(len(session['messages']),1)
    def test_new_hex_reopens_finished_tail_lookup(self):
        a=acars.search_trip('trip','U2883','G-EZDL','EZY883',self.now-3*86400,self.now-3*86400+7200,self.now)
        session=acars._sessions[a['id']]
        session['providers']['vdliq'].update(finished=True,last=self.now)
        acars._apply_trip_hex(session,'405b65')
        self.assertFalse(session['providers']['vdliq'].get('finished',False))
        self.assertTrue(session['providers']['vdliq']['alternate_history'])
    def test_hex_only_rows_match_and_conflicting_registration_rejected(self):
        identity={'reg':'G-EZDL','hex':'405b65','trip_flight':'U20883','lookup_by':'hex'}
        row=dict(self.msg(),tail='',icaoHex='405b65')
        other=dict(row,tail='G-OTHER')
        result,_=acars.fetch('vdliq','G-EZDL','reg',self.now-3600,self.now,'key',identity,opener=self.opener({'messages':[row,other]}))
        self.assertEqual(len(result),1)
        self.assertTrue(urlsplit(self.calls[-1].full_url).path.endswith('/hex/405b65'))
