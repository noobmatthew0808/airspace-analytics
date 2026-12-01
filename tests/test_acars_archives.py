"""Offline tests of the keyless public archive adapters."""
import json
import unittest
from datetime import datetime, timezone
from urllib.error import HTTPError
from unittest.mock import patch
from backend import acars_archives as a, acars

class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.since=datetime(2026,11,28,18,55,tzinfo=timezone.utc).timestamp()
        self.until=self.since+3600
        self.now=self.until+86400*2
        self.identity={'reg':'G-TEST','hex':'abcdef','aliases':['AB12']}
        self.calls=[]
        self.filename='adsblol-adl-acars_20261128-180000_20261128-200000.jsonl.zst'
    def index(self,filename):
        return json.dumps({'assets':[{'name':filename,'size':3}]}).encode()
    def get(self,url,limit):
        self.calls.append(url)
        if '/tags/' in url:return self.index(self.filename)
        return b'abc'
    def test_adsblol_exact_aircraft_and_window_metadata(self):
        row={'timestamp':self.since+10,'tail':'.G-TEST','flight':'AB0012','label':'H1','text':'fixture message'}
        records=[row,dict(row,tail='G-OTHER'),dict(row,timestamp=self.since-10)]
        rows,note,complete=a.search('adsblol_archive',self.since,self.until,self.identity,self.now,get=self.get,zstd=lambda b:iter(records))
        self.assertTrue(complete,note)
        self.assertEqual(len(rows),1)
        self.assertTrue(rows[0]['metadata_only'])
        self.assertEqual(rows[0]['text'],'')
        self.assertEqual(sum('/download/' in u for u in self.calls),1)
    def test_vdliq_public_categories_and_identity(self):
        self.filename='vdl2_messages_2026-11-28.parquet'
        row={'timestamp':self.since+10,'tail':'G-TEST','icaoHex':'abcdef','label':'H1','sourceType':'VDL2','text':'weather fixture','public_category':'weather'}
        records=[row,dict(row,public_category='other'),dict(row,icaoHex='111111')]
        rows,note,complete=a.search('vdliq_open',self.since,self.until,self.identity,self.now,get=self.get,parquet=lambda b:iter(records))
        self.assertTrue(complete,note)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['text'],'weather fixture')
    def test_missing_release_and_asset_limit(self):
        def missing(url,limit):raise HTTPError(url,404,'missing',{},None)
        rows,note,complete=a.search('adsblol_archive',self.since,self.until,self.identity,self.now,get=missing)
        self.assertFalse(complete)
        self.assertIn('No published files',note)
        with patch.object(a,'MAX_ASSET',2):
            rows,note,complete=a.search('adsblol_archive',self.since,self.until,self.identity,self.now,get=self.get)
        self.assertFalse(complete)
        self.assertIn('incomplete coverage',note)
        self.assertFalse(any('/download/' in u for u in self.calls))
    def test_vdl2_icao_and_checksum(self):
        row={'vdl2':{'t':{'sec':self.since+10,'usec':0},'avlc':{'src':{'type':'Aircraft','addr':'abcdef'},'dst':{'type':'Ground station','addr':'123456'},'acars':{'reg':'.G-TEST','label':'H1','msg_text':'fixture'}}}}
        result=a._metadata(row,'vdl2')
        self.assertEqual(result['icaoHex'],'abcdef')
        self.assertTrue(a._matches(result,self.identity,self.since,self.until))
        with self.assertRaisesRegex(ValueError,'checksum'):
            a._asset_blob({'url':'https://github.com/a/b','size':3,'digest':'sha256:invalid'},lambda *args:b'abc')
    def test_trip_worker_and_new_identity_reopen(self):
        row={'timestamp':self.since+10,'tail':'G-TEST','icaoHex':'abcdef','sourceType':'ACARS','label':'H1','id':'fixture','text':'','metadata_only':True}
        with patch.object(acars,'_sessions',{}),patch.object(acars,'_busy',set()),patch.object(acars.acars_archives,'search',return_value=([row],'one match',True)):
            public=acars.search_trip('fixture','AB12','G-TEST','',self.since,self.until,now=self.now)
            s=acars._sessions[public['id']]
            self.assertIn('vdliq_open',s['providers'])
            acars._archive_work('adsblol_archive',s)
            self.assertEqual(s['messages'][0]['text'],'')
            self.assertEqual(s['messages'][0]['sources'],['adsblol_archive'])
            self.assertTrue(s['providers']['adsblol_archive']['finished'])
            acars._apply_trip_hex(s,'abcdef')
            self.assertFalse(s['providers']['adsblol_archive'].get('finished',False))
    def test_airframes_keyless_and_denial_backoff(self):
        self.assertTrue(acars._available('airframes',''))
        self.assertFalse(acars._available('drama',''))
        def denied(req,timeout=12):raise HTTPError(req.full_url,403,'forbidden',{},None)
        with patch.object(acars,'_airframes_anon_denied_until',0):
            with self.assertRaisesRegex(ValueError,'HTTP 403'):
                acars._request('airframes','/messages',key='',opener=denied)
            self.assertGreater(acars._airframes_anon_denied_until,0)
