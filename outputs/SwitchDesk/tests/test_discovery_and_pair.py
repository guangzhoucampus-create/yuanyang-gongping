import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from switchdesk.core import App
from switchdesk.discovery import Discovery
from switchdesk.server import Server
from test_switchdesk import FakeInput


class DiscoveryTests(unittest.TestCase):
    def make(self,ident='a'):
        return Discovery(lambda:{'id':ident*32,'name':f'{ident} computer','platform':'Darwin'},ident*64,lambda:45871,lambda:[])

    def test_advertisement_never_includes_pairing_secrets(self):
        packet=json.loads(self.make().packet())
        self.assertNotIn('token',packet);self.assertNotIn('code',packet)
        self.assertIn('fingerprint',packet)

    def test_rejects_spoofed_host_field_and_public_sources(self):
        a,b=self.make('a'),self.make('b');packet=json.loads(b.packet());packet['host']='8.8.8.8'
        a.ingest(json.dumps(packet).encode(),'192.168.1.10')
        self.assertEqual(a.find('b'*32)['host'],'192.168.1.10')
        a.devices.clear();a.ingest(b.packet(),'8.8.8.8');self.assertEqual(a.snapshot()['devices'],[])

    def test_self_invalid_and_expired_entries_are_ignored(self):
        a,b=self.make('a'),self.make('b')
        a.ingest(a.packet(),'127.0.0.1');a.ingest(b'not json','127.0.0.1');a.ingest(b'x'*1401,'127.0.0.1')
        self.assertEqual(a.snapshot()['devices'],[])
        a.ingest(b.packet(),'127.0.0.1');a.devices['b'*32]['seen']=time.time()-30
        self.assertEqual(a.snapshot()['devices'],[])

    def test_udp_loopback_discovery_roundtrip(self):
        a,b=self.make('a'),self.make('b')
        try:
            a.start('127.0.0.1',0);b.start('127.0.0.1',0)
            self.assertTrue(a.running,a.error);self.assertTrue(b.running,b.error)
            a.announce('probe',[('127.0.0.1',b.port)])
            deadline=time.monotonic()+2
            while not a.snapshot()['devices'] and time.monotonic()<deadline:time.sleep(.02)
            self.assertEqual(a.snapshot()['devices'][0]['id'],'b'*32)
        finally:a.close();b.close()


class ClickPairTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.mock=patch('switchdesk.core.NativeInput',FakeInput);self.mock.start()
        self.a=App(Path(self.tmp.name)/'a',0);self.b=App(Path(self.tmp.name)/'b',0);self.servers=[]
        for app in (self.a,self.b):
            server=Server(('127.0.0.1',0),app,True);app.peer_port=server.server_port
            threading.Thread(target=server.serve_forever,daemon=True).start();self.servers.append(server)
        self.a.discovery.ingest(self.b.discovery.packet(),'127.0.0.1')
    def tearDown(self):
        self.a.close();self.b.close()
        for server in self.servers:server.shutdown();server.server_close()
        self.mock.stop();self.tmp.cleanup()
    def begin(self):
        self.a.easy_pair.begin(self.b.store.data['id'])
        return self.b.easy_pair.incoming

    def test_click_pair_requires_recipient_acceptance_and_sender_confirmation(self):
        offer=self.begin()
        self.assertIsNone(self.a.store.data['peer']);self.assertIsNone(self.b.store.data['peer'])
        self.assertEqual(self.a.easy_pair.outgoing['safety_code'],offer['safety_code'])
        with self.assertRaises(ValueError):self.b.easy_pair.accept(offer['request_id'],'wrong code')
        self.b.easy_pair.accept(offer['request_id'],offer['safety_code'])
        self.a.easy_pair.tick()
        self.assertTrue(self.b.store.data['peer']['verified']);self.assertFalse(self.a.store.data['peer']['verified'])
        with self.assertRaises(ValueError):self.a.request('/v1/ping')
        peer=self.a.peer(False);peer['verified']=True;self.a.store.update(peer=peer)
        self.assertEqual(self.a.request('/v1/ping')['identity']['id'],self.b.store.data['id'])
        self.assertEqual(self.a.safety_code(),self.b.safety_code())

    def test_request_rejected_and_secrets_not_in_state(self):
        offer=self.begin();self.b.easy_pair.reject(offer['request_id']);self.a.easy_pair.tick()
        self.assertEqual(self.a.easy_pair.outgoing['status'],'rejected')
        self.assertIsNone(self.a.store.data['peer'])
        self.assertNotIn('token',json.dumps(self.b.easy_pair.snapshot()))

    def test_status_request_requires_secret_and_source_host(self):
        offer=self.begin()
        with self.assertRaises(ValueError):self.b.easy_pair.poll({'request_id':'wrong'},'127.0.0.1')
        with self.assertRaises(ValueError):self.b.easy_pair.poll({'request_id':offer['request_id']},'192.168.1.9')

    def test_expired_request_cannot_be_accepted(self):
        offer=self.begin();offer['expires']=time.time()-1
        with self.assertRaises(ValueError):self.b.easy_pair.accept(offer['request_id'],offer['safety_code'])
        self.assertIsNone(self.b.store.data['peer'])

    def test_unpair_revokes_bootstrap_token_delivery(self):
        offer=self.begin();self.b.easy_pair.accept(offer['request_id'],offer['safety_code'])
        self.b.store.update(peer=None)
        result=self.b.easy_pair.poll({'request_id':offer['request_id']},'127.0.0.1')
        self.assertEqual(result,{'status':'cancelled'})

    def test_unpair_offline_clears_local_state_and_pending_pair(self):
        offer=self.begin()
        self.b.easy_pair.accept(offer['request_id'],offer['safety_code'])
        self.a.easy_pair.tick()
        self.a.remote={'old':'cached'};self.a.remote_at=123
        self.a.pair_code='123456';self.a.pair_expires=time.time()+120
        self.a.mode='sending';self.a.session='old-session'
        with patch.object(self.a,'request',side_effect=OSError('old router unreachable')) as request:
            self.assertEqual(self.a.unpair(),{'ok':True})
            request.assert_not_called()
        self.assertIsNone(self.a.store.data['peer'])
        self.assertIsNone(self.a.remote)
        self.assertEqual(self.a.remote_at,0)
        self.assertEqual(self.a.mode,'local')
        self.assertEqual(self.a.session,'')
        self.assertIsNone(self.a.easy_pair.outgoing)
        self.assertEqual(self.a.pair_code,'')
        self.assertIsNone(json.loads(self.a.store.path.read_text())['peer'])
        self.b.unpair()
        self.assertIsNotNone(self.begin())
