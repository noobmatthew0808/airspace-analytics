"""Offline checks of ACARS summary and notification integration; synthetic data only."""
import io
import json
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch, MagicMock
from urllib.error import HTTPError
from backend import tracker as t, tracker_ai as ai

class Reply(io.BytesIO):
    status=200
    headers={}

class TrackerAI(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p=patch.object(t,'PATH',Path(self.tmp.name)/'tracker.sqlite3')
        p.start();self.addCleanup(p.stop)
        self.now=time.time()
        self.spec=dict(flight='BA123',date=date.today().isoformat(),origin='LGW',destination='BTS',notify=True,acars=True,acars_notify=True,acars_since=self.now-100)
        self.trip={'active':1,'spec':json.dumps(self.spec),'fields':'{}'}
        self.msg=dict(timestamp=self.now-20,reg='G-TEST',flight='BA0123',protocol='VDL2',label='WX',text='METAR EGLL 011200Z 24010KT 9999 FEW020 10/05 Q1015',sources=['airframes'],match='exact')
    def queue(self,c,m,trip=None):
        with patch.object(t,'_acars_window',return_value=(self.now-3600,self.now+3600)):
            t._queue_acars(c,'trip',m,trip or self.trip,self.now)
    def test_public_weather_extract_and_encoded_fallback(self):
        msg=dict(self.msg,text=self.msg['text']+' SECRET PERSON NAME')
        self.assertNotIn('SECRET',ai.public_text(msg))
        self.assertIn('Q1015',ai.public_text(msg))
        opaque=dict(self.msg,text='81,222222222222111/08043,082,00061,222222222222111/000000000')
        self.assertEqual(ai.public_text(opaque),'')
        self.assertIn('Encoded technical',ai.fallback(opaque))
        self.assertEqual(ai.public_text(dict(self.msg,text='Unclassified private content')),'')
    def test_request_auth_batch_and_output_validation(self):
        calls=[]
        def opener(req,timeout=15):
            calls.append(req)
            return Reply(json.dumps({'choices':[{'message':{'content':json.dumps({'summaries':{'0':'Weather report received.','1':'https://untrusted.example'}})}}]}).encode())
        self.assertEqual(ai.summarize('gsk_fixture_key',[self.msg['text'],'fixture'],opener),{0:'Weather report received.'})
        self.assertEqual(calls[0].get_header('Authorization'),'Bearer gsk_fixture_key')
        payload=json.loads(calls[0].data)
        self.assertEqual(payload['model'],ai.MODEL)
        self.assertNotIn('gsk_fixture_key',str(payload))
    def test_queue_exactly_once_and_no_history_push(self):
        with t.db() as c:
            self.queue(c,self.msg);self.queue(c,dict(self.msg,sources=['vdliq','airframes']))
            self.queue(c,dict(self.msg,timestamp=self.now-200))
            self.queue(c,dict(self.msg,timestamp=self.now-10,sources=['adsblol_archive']))
            rows=c.execute('SELECT delivery FROM acars_summaries').fetchall()
            self.assertEqual(len(rows),3)
            self.assertEqual(sum(r['delivery']=='pending' for r in rows),1)
    def test_summary_cache_and_notification_click(self):
        t.save_key({'provider':'groq','key':'gsk_fixture_key','click_base':'http://192.168.1.20'})
        with t.db() as c:
            c.execute('INSERT INTO trips(id,spec,fields) VALUES(?,?,?)',('trip',json.dumps(self.spec),'{}'))
            self.queue(c,self.msg)
        with patch.object(ai,'summarize',return_value={0:'Wind 240 degrees at 10 knots.'}) as api:
            t._summarize_pending()
            t._summarize_pending()
            api.assert_called_once()
        with t.db() as c:
            items=t._saved_acars(c,'trip',[dict(self.msg)])
            t._attach_summaries(c,'trip',items)
            self.assertEqual(len(items),1)
            self.assertEqual(items[0]['summary_kind'],'AI')
            self.assertEqual(items[0]['text'],self.msg['text'])
            self.assertEqual(items[0]['summary'],'Wind 240 degrees at 10 knots.')
        calls=[]
        def send(req):
            calls.append(req);return Reply()
        with patch.object(t.alerts,'connect',return_value=MagicMock()),patch.object(t.alerts,'notifier',return_value=({'server':'https://ntfy.sh','topic':'fixture'},'')),patch.object(t,'_open',side_effect=send):
            t._deliver_acars()
            t._deliver_acars()
        self.assertEqual(len(calls),1)
        self.assertEqual(calls[0].data,b'Wind 240 degrees at 10 knots.')
        self.assertEqual(calls[0].get_header('Cache'),'yes')
        self.assertEqual(calls[0].get_header('Click'),'http://192.168.1.20/analytics#tracker?trip=trip&message='+ai.key_for(self.msg))
        self.assertNotIn('gsk_fixture_key',str(t.settings()))
        with t.db() as c:
            rows=t._saved_acars(c,'trip',[])
            t._attach_summaries(c,'trip',rows)
            self.assertEqual(rows[0]['text'],self.msg['text'])
            self.assertEqual(rows[0]['notification'],'sent')
    def test_free_limit_fallback_and_connection_test(self):
        t.save_key({'provider':'groq','key':'gsk_fixture_key'})
        with patch.object(ai,'summarize',return_value={0:'Weather report.'}):
            self.assertTrue(t.mutate({'action':'test_ai'})['ok'])
        with t.db() as c:
            self.queue(c,self.msg)
            c.execute('INSERT INTO ai_attempts VALUES(?,?)',(time.time(),ai.DAILY_TOKENS))
        with patch.object(ai,'summarize') as api:
            t._summarize_pending()
            api.assert_not_called()
        with t.db() as c:
            r=c.execute('SELECT ai_state,delivery FROM acars_summaries').fetchone()
            self.assertEqual((r['ai_state'],r['delivery']),('local','pending'))
    def test_ntfy_429_requeues_without_duplicate_delivery(self):
        with t.db() as c:
            c.execute('INSERT INTO trips(id,spec,fields) VALUES(?,?,?)',('trip',json.dumps(self.spec),'{}'))
            self.queue(c,dict(self.msg,text='opaque fixture'))
        err=HTTPError('https://ntfy.sh/fixture',429,'limit',{'Retry-After':'60'},None)
        with patch.object(t.alerts,'connect',return_value=MagicMock()),patch.object(t.alerts,'notifier',return_value=({'server':'https://ntfy.sh','topic':'fixture'},'')),patch.object(t.alerts,'_tar1090_local_click_url',return_value=None),patch.object(t,'_open',side_effect=err) as api:
            t._deliver_acars();t._deliver_acars();api.assert_called_once()
        with t.db() as c:
            self.assertEqual(c.execute('SELECT delivery FROM acars_summaries').fetchone()[0],'pending')
            self.assertGreater(float(t._ai_config(c)['push_next']),time.time())

    def test_groq_http_errors_are_specific_and_redacted(self):
        for body,hint in [(b'error code: 1010','Client rejected by Cloudflare (1010)'),(json.dumps({'error':{'code':'model_permission_blocked_project','message':'gsk_secret'}}).encode(),'Model blocked by project permissions'),(b'unknown secret','Access forbidden; check Groq project/model permissions')]:
            def denied(req,timeout=15):
                self.assertEqual(req.get_header('User-agent'),ai.USER_AGENT)
                raise HTTPError(req.full_url,403,'Forbidden',{},io.BytesIO(body))
            with self.assertRaises(ValueError) as cm:ai.summarize('gsk_fixture_key',[self.msg['text']],denied)
            self.assertEqual(ai.safe_error(cm.exception),'HTTP 403 · '+hint)
            self.assertNotIn('secret',str(cm.exception))
        self.assertEqual(ai.safe_error(ValueError('arbitrary private text')),'AI unavailable')

    def test_connection_test_preserves_safe_provider_error(self):
        t.save_key({'provider':'groq','key':'gsk_fixture_key'})
        with patch.object(ai,'summarize',side_effect=ValueError('HTTP 403 · Model blocked by project permissions')):
            r=t.mutate({'action':'test_ai'})
        self.assertFalse(r['ok'])
        self.assertIn('project permissions',r['message'])
        self.assertEqual(t.settings()['groq']['status'],r['message'])

    def test_raw_retention_and_expiration(self):
        m=dict(self.msg,text='Unclassified aircraft message')
        with t.db() as c:
            self.queue(c,m)
            result=t._saved_acars(c,'trip',[])
            self.assertEqual(result[0]['text'],m['text'])
            r=c.execute('SELECT public_text,metadata FROM acars_summaries').fetchone()
            self.assertEqual(r['public_text'],'')
            self.assertAlmostEqual(json.loads(r['metadata'])['raw_until'],m['timestamp']+86400)
        with patch.object(t.time,'time',return_value=self.now+90000):
            with t.db() as c:self.assertEqual(t._saved_acars(c,'trip',[])[0]['text'],'')

    def test_old_acars_queue_does_not_send_and_archive_only_not_push(self):
        with t.db() as c:
            c.execute('INSERT INTO trips(id,spec,fields) VALUES(?,?,?)',('trip',json.dumps(self.spec),'{}'))
            self.queue(c,self.msg)
            self.queue(c,dict(self.msg,timestamp=self.now-10,text='',sources=['adsblol_archive']))
            c.execute("UPDATE acars_summaries SET observed=? WHERE delivery='pending'",(self.now-3600,))
        with patch.object(t,'_open') as send:
            t._deliver_acars();send.assert_not_called()
        with t.db() as c:
            self.assertEqual({r['delivery'] for r in c.execute('SELECT delivery FROM acars_summaries')},{'none','expired'})

    def test_metadata_duplicate_hidden_without_losing_raw(self):
        m=dict(self.msg,label='H1',hex='abcdef')
        a=dict(m,text='',sources=['adsblol_archive'],id='meta')
        with t.db() as c:
            self.queue(c,m);self.queue(c,a)
            self.assertEqual(len(t._saved_acars(c,'trip',[m,a])),1)
            self.assertEqual(t._saved_acars(c,'trip',[m,a])[0]['text'],m['text'])

    def test_local_weather_and_label_summary(self):
        self.assertIn('visibility 10 km or more',ai.fallback(self.msg))
        self.assertIn('QNH 1015',ai.fallback(self.msg))
        self.assertIn('link-test',ai.fallback(dict(self.msg,text='TEST',label='Q0')))

    def test_late_provider_message_is_counted_not_sent(self):
        self.spec['acars_since']=self.now-3600
        self.trip['spec']=json.dumps(self.spec)
        late=dict(self.msg,timestamp=self.now-1500)
        with t.db() as c:
            self.queue(c,late)
            row=c.execute('SELECT delivery FROM acars_summaries').fetchone()
            self.assertEqual(row['delivery'],'expired')
            self.assertEqual(t._saved_acars(c,'trip',[])[0]['text'],late['text'])
