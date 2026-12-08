import hashlib
import http.client
import json
import secrets
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from switchdesk.core import App, address, connect
from switchdesk.server import Server
from switchdesk.storage import safe_name, unique_destination
from switchdesk.input import validate_event
from switchdesk.displays import Displays


class FakeInput:
    def __init__(self,emit,panic):self.active=False;self.events=[];self.releases=0
    def status(self):return {'supported':True,'accessibility':True,'listen':True,'capturing':self.active,'error':''}
    def start(self):self.active=True
    def stop(self):self.active=False;self.releases+=1
    def inject(self,e):self.events.append(validate_event(e))


class StorageTests(unittest.TestCase):
    def test_path_traversal_and_windows_reserved_names(self):
        for name in ['../evil','..','a/b','a\\b','C:evil','a\0b','NUL.txt','COM1','a.','a\n']:
            with self.subTest(name=name),self.assertRaises(ValueError):safe_name(name)
        self.assertEqual(safe_name('中文文件.txt'),'中文文件.txt')

    def test_destination_never_overwrites(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'a.txt').write_text('original')
            self.assertEqual(unique_destination(root,'a.txt').name,'a (1).txt')
            self.assertEqual((root/'a.txt').read_text(),'original')

    def test_address_rejects_url_injection(self):
        self.assertEqual(address('192.168.1.5:45871'),('192.168.1.5',45871))
        for raw in ['http://x','https://u:p@x','https://x/evil','https://x?q=1','https://x:0']:
            with self.assertRaises(ValueError):address(raw)

    def test_input_schema_is_bounded(self):
        self.assertEqual(validate_event({'type':'move','dx':99999,'dy':-99999}),{'type':'move','dx':2000,'dy':-2000})
        for event in [{'type':'shell','cmd':'evil'},{'type':'key','key':'garbage','down':True},{'type':'button','button':5,'down':True}]:
            with self.assertRaises(ValueError):validate_event(event)

    def test_m1ddc_output_parsing(self):
        with patch('switchdesk.displays.platform.system',return_value='Darwin'):
            displays=Displays()
        with patch.object(Path,'exists',return_value=True),patch('switchdesk.displays.subprocess.run') as run:
            run.return_value.stdout='[1] Test Monitor (ABC-123)\n[2] Other Monitor (DEF-456)\n';run.return_value.stderr=''
            self.assertEqual([x['id'] for x in displays.list()['items']],['1','2'])

    def test_read_nonstandard_input(self):
        with patch('switchdesk.displays.platform.system',return_value='Darwin'):
            displays=Displays()
        with patch('switchdesk.displays.subprocess.run') as run:
            run.return_value.stdout='21\n';run.return_value.returncode=0
            self.assertEqual(displays.read_input('1')['value'],21)
            args=run.call_args.args[0]
            self.assertEqual(args[-2:],['get','input'])

    def test_unsupported_input_read_does_not_guess(self):
        with patch('switchdesk.displays.platform.system',return_value='Darwin'):
            displays=Displays()
        with patch('switchdesk.displays.subprocess.run') as run:
            run.return_value.stdout='';run.return_value.returncode=1
            with self.assertRaises(ValueError):displays.read_input('1')


class PairTests(unittest.TestCase):
    def test_pair_code_expires_and_rate_limits(self):
        with tempfile.TemporaryDirectory() as tmp,patch('switchdesk.core.NativeInput',FakeInput):
            app=App(Path(tmp));app.new_code()
            identity={'id':'f'*32,'name':'Other','platform':'Windows'}
            packet={'code':'invalid','identity':identity,'fingerprint':'a'*64,'port':45871}
            for _ in range(5):
                with self.assertRaises(ValueError):app.accept_pair(packet,'127.0.0.1')
            packet['code']=app.pair_code
            with self.assertRaises(ValueError):app.accept_pair(packet,'127.0.0.1')
            app.new_code();packet['code']=app.pair_code;app.pair_expires=time.time()-1
            with self.assertRaises(ValueError):app.accept_pair(packet,'127.0.0.1')
            app.close()


class NetworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.mock=patch('switchdesk.core.NativeInput',FakeInput);cls.mock.start()
        cls.a=App(Path(cls.tmp.name)/'a',0);cls.b=App(Path(cls.tmp.name)/'b',0)
        cls.servers=[]
        for app in (cls.a,cls.b):
            server=Server(('127.0.0.1',0),app,True);app.peer_port=server.server_port
            threading.Thread(target=server.serve_forever,daemon=True).start();cls.servers.append(server)
        cls.ui=Server(('127.0.0.1',0),cls.a)
        threading.Thread(target=cls.ui.serve_forever,daemon=True).start();cls.servers.append(cls.ui)
        cls.b.new_code();cls.a.pair({'address':f'127.0.0.1:{cls.b.peer_port}','code':cls.b.pair_code})

    @classmethod
    def tearDownClass(cls):
        cls.a.close();cls.b.close()
        for s in cls.servers:s.shutdown();s.server_close()
        cls.mock.stop();cls.tmp.cleanup()

    def trust(self):
        for app in (self.a,self.b):p=app.peer(False);p['verified']=True;app.store.update(peer=p)

    def test_01_pair_requires_both_safety_confirmations(self):
        self.assertEqual(self.a.safety_code(),self.b.safety_code())
        self.assertFalse(self.a.store.data['peer']['verified'])
        self.assertFalse(self.b.store.data['peer']['verified'])
        with self.assertRaises(ValueError):self.a.request('/v1/ping')
        self.trust()
        self.assertEqual(self.a.request('/v1/ping')['identity']['id'],self.b.store.data['id'])

    def test_02_tls_rejects_changed_certificate(self):
        with self.assertRaises(ValueError):connect('127.0.0.1',self.b.peer_port,'0'*64)

    def test_03_untrusted_peer_cannot_inject(self):
        conn,_=connect('127.0.0.1',self.b.peer_port)
        conn.request('POST','/v1/input',b'{}',{'X-SwitchDesk-Token':'wrong'})
        r=conn.getresponse();self.assertEqual(r.status,403);r.read();conn.close()

    def test_04_ui_token_and_origin(self):
        conn=http.client.HTTPConnection('127.0.0.1',self.ui.server_port)
        conn.request('GET','/api/state');r=conn.getresponse();self.assertEqual(r.status,403);r.read();conn.close()
        conn=http.client.HTTPConnection('127.0.0.1',self.ui.server_port)
        conn.request('POST','/api/stop',b'{}',{'X-SwitchDesk-UI':self.a.ui_secret,'Origin':'https://evil.example'})
        r=conn.getresponse();self.assertEqual(r.status,403);r.read();conn.close()
        conn=http.client.HTTPConnection('127.0.0.1',self.ui.server_port)
        conn.request('GET','/api/state',headers={'X-SwitchDesk-UI':self.a.ui_secret})
        r=conn.getresponse();self.assertEqual(r.status,200);payload=json.loads(r.read());self.assertNotIn('token',payload['peer']);conn.close()

    def test_third_party_licenses_available_offline(self):
        conn=http.client.HTTPConnection('127.0.0.1',self.ui.server_port)
        conn.request('GET','/third-party.html')
        response=conn.getresponse();body=response.read().decode('utf-8');conn.close()
        self.assertEqual(response.status,200)
        for notice in ('Copyright (c) 2021 waydabber','PYTHON SOFTWARE FOUNDATION LICENSE','The Go Authors','The rsrc Authors','LICENSE.BSD'):
            self.assertIn(notice,body)
        self.assertIn('0.5.3',body)

    def test_05_authenticated_input_session_and_stop(self):
        self.trust();self.a.start_control('local')
        self.a.emit({'type':'key','key':'KeyA','down':True})
        end=time.monotonic()+3
        while not self.b.native.events and time.monotonic()<end:time.sleep(.02)
        self.assertEqual(self.b.native.events[-1],{'type':'key','key':'KeyA','down':True})
        old_session=self.b.session;self.a.stop(True)
        self.assertEqual(self.a.mode,'local');self.assertEqual(self.b.mode,'local')
        with self.assertRaises(ValueError):self.b.receive_events({'session':old_session,'events':[]})
        self.assertGreater(self.b.native.releases,0)

    def test_06_file_roundtrip_hash_and_name_collision(self):
        self.trust();payload=('你好 SwitchDesk\n'*1000).encode()
        source=self.a.store.home/'fixture';source.write_bytes(payload)
        target=Path(self.b.store.data['receive_dir']);target.mkdir(exist_ok=True);(target/'中文.txt').write_text('keep')
        task=self.a.enqueue_file(source,'中文.txt',len(payload))
        end=time.monotonic()+5
        while task['status'] not in ('complete','failed') and time.monotonic()<end:time.sleep(.02)
        self.assertEqual(task['status'],'complete',task)
        self.assertEqual((target/'中文.txt').read_text(),'keep')
        self.assertEqual((target/'中文 (1).txt').read_bytes(),payload)
        self.assertEqual(task['sha256'],hashlib.sha256(payload).hexdigest())
        self.assertFalse(source.exists())

    def test_07_corrupt_file_is_not_committed(self):
        self.trust();peer=self.a.peer();conn,_=connect(peer['host'],peer['port'],peer['fingerprint'])
        conn.request('POST','/v1/file?name=corrupt.txt',b'broken',{'X-SwitchDesk-Token':peer['token'],'X-File-SHA256':'0'*64})
        r=conn.getresponse();self.assertEqual(r.status,400);r.read();conn.close()
        root=Path(self.b.store.data['receive_dir']);self.assertFalse((root/'corrupt.txt').exists());self.assertEqual(list(root.glob('*.part')),[])

    def test_08_receiver_lease_expires(self):
        self.trust();self.b.prepare({'session':secrets.token_hex(24)});self.b.last_input=time.monotonic()-10
        end=time.monotonic()+3
        while self.b.mode!='local' and time.monotonic()<end:time.sleep(.05)
        self.assertEqual(self.b.mode,'local')

    def test_09_folder_zip_transfer(self):
        self.trust()
        folder=self.a.store.home/'项目目录';folder.mkdir(exist_ok=True)
        (folder/'说明.txt').write_text('folder test',encoding='utf-8')
        (folder/'空目录').mkdir(exist_ok=True)
        conn=http.client.HTTPConnection('127.0.0.1',self.ui.server_port)
        conn.request('POST','/api/send-folder',json.dumps({'path':str(folder)}).encode(),{'X-SwitchDesk-UI':self.a.ui_secret,'Content-Type':'application/json'})
        r=conn.getresponse();self.assertEqual(r.status,200);task=json.loads(r.read());conn.close()
        end=time.monotonic()+5
        while self.a.tasks[task['id']]['status'] not in ('complete','failed') and time.monotonic()<end:time.sleep(.02)
        self.assertEqual(self.a.tasks[task['id']]['status'],'complete')
        import zipfile
        with zipfile.ZipFile(Path(self.b.store.data['receive_dir'])/'项目目录.zip') as archive:
            self.assertEqual(archive.read('项目目录/说明.txt').decode(),'folder test')
            self.assertIn('项目目录/空目录/',archive.namelist())

    def test_10_display_failure_does_not_start_capture(self):
        self.trust();self.a.stop(True)
        with patch.object(self.a,'_switch_to_peer',side_effect=ValueError('monitor unavailable')):
            with self.assertRaises(ValueError):self.a.start_control('local',True)
        self.assertEqual(self.a.mode,'local');self.assertEqual(self.b.mode,'local');self.assertFalse(self.a.native.active)

    def test_11_text_roundtrip_without_clipboard_permission(self):
        self.trust()
        self.a.store.update(clipboard=False);self.b.store.update(clipboard=False)
        message='中文、emoji 🖥️\n<literal text>'
        self.a.send_text(message)
        self.assertEqual(self.b.state()['texts'][0]['text'],message)
        self.b.send_text('reply')
        self.assertEqual(self.a.state()['texts'][0]['text'],'reply')

    def test_12_remote_switch_attempt_does_not_leave_sticky_banner(self):
        self.trust();self.b.last_error=''
        with patch.object(self.b.displays,'switch',side_effect=ValueError('DDC failure')):
            with self.assertRaisesRegex(ValueError,'DDC'):self.a.request('/v1/switch')
        self.assertEqual(self.b.last_error,'')

    def test_13_local_legal_pages_are_readable_without_session_navigation(self):
        for name in ('terms.html','privacy.html','legal.css'):
            conn=http.client.HTTPConnection('127.0.0.1',self.ui.server_port)
            conn.request('GET','/'+name)
            response=conn.getresponse();body=response.read().decode('utf-8');conn.close()
            self.assertEqual(response.status,200)
            if name.endswith('.html'):
                self.assertIn('广州万牛教育科技有限公司',body)
                self.assertIn('gzcampus@outlook.com',body)
                self.assertNotIn(self.a.ui_secret,body)
        conn,_=connect('127.0.0.1',self.b.peer_port,self.b.fingerprint)
        conn.request('GET','/terms.html');response=conn.getresponse();response.read();conn.close()
        self.assertEqual(response.status,404)

if __name__=='__main__':unittest.main(verbosity=2)
