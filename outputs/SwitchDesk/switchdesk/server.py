from __future__ import annotations
import hashlib
import hmac
import json
import os
import platform
import re
import secrets
import socket
import ssl
import threading
import time
import urllib.parse
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from .core import MAX_FILE
from .storage import safe_name, unique_destination

STATIC=Path(__file__).parent/'static'


class Server(ThreadingHTTPServer):
    daemon_threads=True
    allow_reuse_address=True
    def __init__(self,address,app,peer=False):
        self.app=app;self.peer=peer;self.slots=threading.BoundedSemaphore(32)
        self.receivers=threading.BoundedSemaphore(2)
        super().__init__(address,Handler)
        if peer:
            context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version=ssl.TLSVersion.TLSv1_2
            context.load_cert_chain(str(app.cert),str(app.key))
            self.tls=context

    def process_request(self,request,client_address):
        if not self.slots.acquire(False):request.close();return
        try:super().process_request(request,client_address)
        except Exception:self.slots.release();raise

    def process_request_thread(self,request,client_address):
        try:
            request.settimeout(30)
            if self.peer:
                request=self.tls.wrap_socket(request,server_side=True,do_handshake_on_connect=False)
                request.settimeout(5);request.do_handshake();request.settimeout(30)
            super().process_request_thread(request,client_address)
        except (OSError,ssl.SSLError):request.close()
        finally:self.slots.release()

    def handle_error(self,request,client_address):
        # Peer disconnects, cancelled uploads and expired TLS handshakes are expected.
        pass


class Handler(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    server_version='SwitchDesk/0.3'
    def log_message(self,*args):pass

    def reply(self,data,status=200):
        content=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8')
        self.send_header('Content-Length',str(len(content)));self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff');self.end_headers();self.wfile.write(content)

    def read_json(self):
        length=int(self.headers.get('Content-Length','0'))
        if length>1024*1024 or length<0:raise ValueError('请求过大')
        value=json.loads(self.rfile.read(length) or b'{}')
        if not isinstance(value,dict):raise ValueError('请求必须为对象')
        return value

    def local_auth(self):
        expected=f'127.0.0.1:{self.server.server_port}'
        if self.headers.get('Host')!=expected:raise PermissionError('Host 不受信任')
        origin=self.headers.get('Origin')
        if origin and origin!='http://'+expected:raise PermissionError('跨站请求已拒绝')
        if not hmac.compare_digest(self.headers.get('X-SwitchDesk-UI',''),self.server.app.ui_secret):
            raise PermissionError('请使用启动时打开的控制台链接')

    def peer_auth(self):
        if not self.server.app.authorize(self.headers.get('X-SwitchDesk-Token')):
            raise PermissionError('设备尚未通过两端安全码确认，或连接凭据无效')

    def do_GET(self):
        try:
            path=urllib.parse.urlsplit(self.path).path
            if self.server.peer:
                self.close_connection=True;self.reply({'error':'未找到接口'},404);return
            if path=='/api/state':
                self.local_auth();self.reply(self.server.app.state());return
            files={'/':'index.html','/app.js':'app.js','/style.css':'style.css','/terms.html':'terms.html','/third-party.html':'third-party.html','/privacy.html':'privacy.html','/legal.css':'legal.css'}
            if path not in files:self.reply({'error':'页面不存在'},404);return
            data=(STATIC/files[path]).read_bytes()
            self.send_response(200)
            self.send_header('Content-Type',('text/javascript; charset=utf-8' if path.endswith('.js') else 'text/css; charset=utf-8' if path.endswith('.css') else 'text/html; charset=utf-8'))
            self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','no-store')
            self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
            self.send_header('X-Content-Type-Options','nosniff');self.end_headers();self.wfile.write(data)
        except PermissionError as e:self.reply({'error':str(e)},403)
        except Exception as e:self.reply({'error':str(e)},400)

    def do_POST(self):
        try:
            url=urllib.parse.urlsplit(self.path);path=url.path;app=self.server.app
            if self.server.peer:
                if path=='/v1/pair-request':
                    result=app.easy_pair.receive(self.read_json(),self.client_address[0])
                elif path=='/v1/pair-status':
                    result=app.easy_pair.poll(self.read_json(),self.client_address[0])
                elif path=='/v1/pair':
                    result=app.accept_pair(self.read_json(),self.client_address[0])
                else:
                    self.peer_auth()
                    if path=='/v1/file':
                        self.receive_file(urllib.parse.parse_qs(url.query));return
                    data=self.read_json()
                    if path=='/v1/ping':result={'identity':app.store.identity(),'input':app.store.data['input'],'display_configured':bool(app.store.data['display'] and app.store.data['input']),'native':app.native.status(),'mode':app.mode}
                    elif path=='/v1/switch':result=app.switch_local()
                    elif path=='/v1/prepare':result=app.prepare(data)
                    elif path=='/v1/control-confirm':result=app.confirm_control(data)
                    elif path=='/v1/capture':result=app.capture(data)
                    elif path=='/v1/stop':result=app.stop(False)
                    elif path=='/v1/input':result=app.receive_events(data)
                    elif path=='/v1/text':result=app.receive_text(data.get('text'))
                    elif path=='/v1/clipboard':result=app.clipboard_write(data.get('text'))
                    else:raise ValueError('未知接口')
            else:
                self.local_auth()
                app.last_error=''
                if path=='/api/upload':
                    self.stage_upload(urllib.parse.parse_qs(url.query));return
                data=self.read_json()
                if path=='/api/pair-code':result=app.new_code()
                elif path=='/api/discover':
                    app.discovery.announce('probe');result=app.discovery.snapshot()
                elif path=='/api/pair-request':result=app.easy_pair.begin(str(data.get('id','')))
                elif path=='/api/pair-accept':result=app.easy_pair.accept(data.get('request_id'),data.get('safety_code'))
                elif path=='/api/pair-reject':result=app.easy_pair.reject(data.get('request_id'))
                elif path=='/api/pair':result=app.pair(data)
                elif path=='/api/confirm':
                    p=app.peer(False)
                    if not hmac.compare_digest(str(data.get('safety_code','')),app.safety_code()):raise ValueError('安全码发生变化，请重新核对')
                    p['verified']=True;app.store.update(peer=p);result={'ok':True}
                elif path=='/api/unpair':
                    result=app.unpair()
                elif path=='/api/settings':result=app.save_settings(data)
                elif path=='/api/displays':result=app.scan()
                elif path=='/api/identify-input':result=app.identify_input(data)
                elif path=='/api/confirm-input':result=app.confirm_input(data)
                elif path=='/api/match-input':result=app.match_input(data)
                elif path=='/api/read-input':result=app.displays.read_input(str(data.get('display','')),bool(data.get('alternate_input')))
                elif path=='/api/switch':result=app.switch_peer()
                elif path=='/api/switch-local':result=app.switch_local()
                elif path=='/api/control':result=app.start_control(data.get('source'),bool(data.get('switch')))
                elif path=='/api/control-confirm':result=app.accept_control()
                elif path=='/api/stop':result=app.stop(True)
                elif path=='/api/quit':
                    result={'ok':True}
                    threading.Timer(.3,app.shutdown_event.set).start()
                elif path=='/api/diagnostics':
                    from .wincheck import diagnostic_report, save_report
                    report=diagnostic_report(app)
                    target=save_report(app.store.home/'Diagnostics',report)
                    result={'ok':True,'path':str(target)}
                elif path=='/api/open-received':result=app.open_received()
                elif path=='/api/text':result=app.send_text(data.get('text'))
                elif path=='/api/clipboard':result=app.request('/v1/clipboard',{'text':app.clipboard_read()})
                elif path=='/api/retry':result=app.retry_file(data.get('id'))
                elif path=='/api/cancel':
                    task=app.tasks.get(data.get('id'))
                    if task and task['status'] in ('queued','hashing','sending'):task['status']='cancelled'
                    result={'ok':True}
                elif path=='/api/send-folder':result=self.stage_folder(data)
                else:raise ValueError('未知接口')
            self.reply(result)
        except PermissionError as e:
            self.close_connection=True;self.reply({'error':str(e)},403)
        except Exception as e:
            # A failed remote DDC attempt may be followed by a successful local fallback.
            # The initiating computer owns the final result and attempt history.
            if not (self.server.peer and path=='/v1/switch'):
                self.server.app.last_error=str(e)
            self.close_connection=True;self.reply({'error':str(e)},400)

    def content_size(self):
        length=int(self.headers.get('Content-Length','-1'))
        if length<0 or length>MAX_FILE:raise ValueError('文件大小需在 0–10 GB 之间')
        return length

    def stream_to(self,target,length,task=None):
        digest=hashlib.sha256();remaining=length
        with target.open('wb') as f:
            while remaining:
                chunk=self.rfile.read(min(256*1024,remaining))
                if not chunk:raise ValueError('文件接收中断')
                f.write(chunk);digest.update(chunk);remaining-=len(chunk)
                if task:task['done']=length-remaining
        return digest.hexdigest()

    def receive_file(self,query):
        app=self.server.app
        if not self.server.receivers.acquire(False):raise ValueError('接收任务较多，请稍后重试')
        temp=None;destination=None;committed=False
        ident=uuid.uuid4().hex
        try:
            name=safe_name(query.get('name',[''])[0]);length=self.content_size()
            expected=self.headers.get('X-File-SHA256','')
            if not re.fullmatch('[a-f0-9]{64}',expected):raise ValueError('缺少正确的完整性校验值')
            directory=Path(app.store.data['receive_dir']);directory.mkdir(parents=True,exist_ok=True)
            temp=directory/('.switchdesk-'+secrets.token_hex(16)+'.part')
            task={'id':ident,'name':name,'size':length,'done':0,'status':'receiving','direction':'receive','created':time.time(),'started':time.time()}
            app.tasks[ident]=task
            actual=self.stream_to(temp,length,task)
            # Unpairing while a transfer is in progress revokes the commit as well.
            self.peer_auth()
            if not hmac.compare_digest(actual,expected):raise ValueError('文件校验失败，未保存为完成文件')
            destination=unique_destination(directory,name)
            os.replace(temp,destination);committed=True
            task.update(status='complete',name=destination.name,sha256=actual,completed=time.time())
            app.store.record(dict(task));self.reply({'ok':True,'name':destination.name,'sha256':actual})
        except Exception as e:
            if not committed:
                if ident in app.tasks:app.tasks[ident].update(status='failed',error=str(e))
                if destination:destination.unlink(missing_ok=True)
            raise
        finally:
            if temp:temp.unlink(missing_ok=True)
            self.server.receivers.release()

    def stage_upload(self,query):
        app=self.server.app;app.peer()
        name=safe_name(query.get('name',[''])[0]);length=self.content_size()
        staging=app.store.home/'Outgoing';staging.mkdir(exist_ok=True)
        target=staging/uuid.uuid4().hex
        try:
            self.stream_to(target,length)
            self.reply(app.enqueue_file(target,name,length))
        except Exception:
            target.unlink(missing_ok=True);raise

    def stage_folder(self,data):
        app=self.server.app;app.peer()
        folder=Path(str(data.get('path',''))).expanduser()
        if not folder.is_absolute() or not folder.is_dir() or folder.is_symlink():raise ValueError('请输入本机文件夹的绝对路径，不支持符号链接')
        # Folder transfer v0.1 intentionally remains a ZIP: no untrusted automatic extraction.
        staging=app.store.home/'Outgoing';staging.mkdir(exist_ok=True)
        target=staging/uuid.uuid4().hex
        count=0;size=0
        try:
            with zipfile.ZipFile(target,'w',compression=zipfile.ZIP_STORED,allowZip64=True) as archive:
                for root,dirs,files in os.walk(folder,followlinks=False):
                    root=Path(root);dirs[:]=[x for x in dirs if not (root/x).is_symlink()]
                    if not dirs and not files:archive.writestr(str(root.relative_to(folder.parent)).replace(os.sep,'/')+'/',b'')
                    for name in files:
                        path=root/name
                        if path.is_symlink() or not path.is_file():continue
                        size+=path.stat().st_size;count+=1
                        if size>MAX_FILE or count>50000:raise ValueError('文件夹过大（上限 10 GB / 50000 个文件）')
                        archive.write(path,str(path.relative_to(folder.parent)).replace(os.sep,'/'))
            if target.stat().st_size>MAX_FILE:raise ValueError('打包后超过 10 GB')
            return app.enqueue_file(target,safe_name(folder.name+'.zip'),target.stat().st_size)
        except Exception:
            target.unlink(missing_ok=True);raise
