from __future__ import annotations
import hashlib
import hmac
import http.client
import json
import os
import platform
import queue
import re
import secrets
import socket
import ssl
import subprocess
import threading
import time
import urllib.parse
import uuid
from pathlib import Path
from .storage import Store, ensure_certificate, safe_name
from .displays import Displays
from .input import NativeInput, validate_event
from .discovery import Discovery
from .easy_pair import EasyPair

MAX_FILE=10*1024**3


def address(value):
    if not isinstance(value,str) or not value.strip(): raise ValueError('请输入对端 IP 和端口')
    raw=value.strip()
    parsed=urllib.parse.urlsplit(raw if '://' in raw else 'https://'+raw)
    if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.path not in ('','/') or parsed.query or parsed.fragment:
        raise ValueError('地址格式应为 IP:端口，例如 192.168.1.10:45871')
    port=45871 if parsed.port is None else parsed.port
    if not 1<=port<=65535:raise ValueError('无效端口')
    return parsed.hostname,port


def connect(host,port,fingerprint=None,timeout=5):
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname=False;context.verify_mode=ssl.CERT_NONE
    context.minimum_version=ssl.TLSVersion.TLSv1_2
    conn=http.client.HTTPSConnection(host,port,context=context,timeout=timeout)
    conn.connect()
    actual=hashlib.sha256(conn.sock.getpeercert(binary_form=True)).hexdigest()
    if fingerprint and not hmac.compare_digest(actual,fingerprint):
        conn.close();raise ValueError('对端证书已变化，请在两端解除配对后重新核验')
    return conn,actual


class App:
    def __init__(self,home,peer_port=45871):
        self.store=Store(Path(home));self.cert,self.key,self.fingerprint=ensure_certificate(self.store.home)
        self.peer_port=peer_port;self.displays=Displays();self.ui_secret=secrets.token_urlsafe(32)
        self.lock=threading.RLock();self.pair_code='';self.pair_expires=0;self.pair_attempts=0
        self.control_deadline=0
        self.mode='local';self.session='';self.last_input=time.monotonic();self.remote=None;self.remote_at=0
        self.last_error='';self.last_action='';self.display_cache={'items':[],'message':'尚未检测'}
        self.input_identification=None
        self.text_messages=[]
        self.tasks={};self.jobs=queue.Queue();self.events=queue.Queue(maxsize=2000)
        self.shutdown_event=threading.Event()
        self.native=NativeInput(self.emit,self.panic);self.running=True
        self.discovery=Discovery(self.store.identity,self.fingerprint,lambda:self.peer_port,self.addresses,
                                 lambda:not bool(self.store.data['peer']))
        self.easy_pair=EasyPair(self);self.switch_trace=[]
        try:self.switch_trace=json.loads((self.store.home/'latest-switch.json').read_text('utf-8'))
        except (OSError,ValueError):pass
        for target in (self._input_sender,self._heartbeat,self._file_worker,self._pair_loop):
            threading.Thread(target=target,daemon=True).start()

    def close(self):
        self.running=False;self.discovery.close();self.native.stop()

    def _pair_loop(self):
        while self.running:
            self.easy_pair.tick();time.sleep(1)

    def peer(self,verified=True):
        p=self.store.data['peer']
        if not p or (verified and not p.get('verified')):raise ValueError('请先连接并核对两端安全码')
        return dict(p)

    def request(self,path,data=None,timeout=5,verified=True):
        p=self.peer(verified);conn,_=connect(p['host'],p['port'],p['fingerprint'],timeout)
        try:
            body=json.dumps(data or {},ensure_ascii=False).encode()
            conn.request('POST',path,body,{'Content-Type':'application/json','X-SwitchDesk-Token':p['token']})
            r=conn.getresponse();result=json.loads(r.read(1024*1024))
            if r.status>=400:raise ValueError(result.get('error',f'对端错误 {r.status}'))
            return result
        finally:conn.close()

    def authorize(self,token):
        try:p=self.peer()
        except ValueError:return False
        return isinstance(token,str) and hmac.compare_digest(token,p['token'])

    def new_code(self):
        self.peer_must_be_local()
        self.pair_code=f'{secrets.randbelow(1000000):06d}';self.pair_expires=time.time()+120;self.pair_attempts=0
        return {'code':self.pair_code,'expires':self.pair_expires}

    def peer_must_be_local(self):
        if self.mode!='local':raise ValueError('请先停止键鼠共享')

    def accept_pair(self,data,host):
        with self.lock:
            self.peer_must_be_local()
            if self.store.data['peer']:raise ValueError('本机已有配对，请先解除配对')
            if time.time()>self.pair_expires or self.pair_attempts>=5 or not self.pair_code:
                raise ValueError('请在本机生成新的配对码')
            self.pair_attempts+=1
            if not hmac.compare_digest(str(data.get('code','')),self.pair_code):raise ValueError('配对码不正确')
            ident=data.get('identity',{});fingerprint=str(data.get('fingerprint',''))
            if len(fingerprint)!=64 or any(x not in '0123456789abcdef' for x in fingerprint):raise ValueError('无效证书')
            if not isinstance(ident,dict) or not re.fullmatch('[a-f0-9]{32}',str(ident.get('id',''))) or not isinstance(ident.get('name'),str) or not 1<=len(ident['name'])<=100 or ident.get('platform') not in ('Darwin','Windows','Linux'):
                raise ValueError('无效设备信息')
            if ident.get('id')==self.store.data['id']:raise ValueError('不能与自己配对')
            token=secrets.token_urlsafe(32);port=int(data.get('port',45871))
            if not 1<=port<=65535:raise ValueError('无效端口')
            self.store.update(peer={**ident,'host':host,'port':port,'fingerprint':fingerprint,'token':token,'verified':False})
            self.pair_code='';self.pair_expires=0
            return {'identity':self.store.identity(),'fingerprint':self.fingerprint,'token':token}

    def pair(self,data):
        self.peer_must_be_local()
        if self.store.data['peer']:raise ValueError('请先解除现有配对')
        host,port=address(data['address'])
        if port==self.peer_port and host in self.addresses()+['127.0.0.1','localhost']:
            raise ValueError('这里填入了本机地址。请复制另一台电脑手动连接区域的地址。')
        conn,fingerprint=connect(host,port)
        try:
            body={'code':str(data['code']),'identity':self.store.identity(),'fingerprint':self.fingerprint,'port':self.peer_port}
            conn.request('POST','/v1/pair',json.dumps(body).encode(),{'Content-Type':'application/json'})
            r=conn.getresponse();result=json.loads(r.read(65536))
            if r.status>=400:raise ValueError(result.get('error','配对失败'))
            if result.get('fingerprint')!=fingerprint:raise ValueError('证书核验失败')
            self.store.update(peer={**result['identity'],'host':host,'port':port,'fingerprint':fingerprint,'token':result['token'],'verified':False})
        finally:conn.close()
        return {'ok':True}

    def safety_code(self):
        p=self.store.data['peer']
        if not p:return ''
        code=hashlib.sha256(''.join(sorted([self.fingerprint,p['fingerprint']])).encode()).hexdigest()[:16].upper()
        return ' '.join(code[i:i+4] for i in range(0,len(code),4))

    def state(self):
        p=self.store.data['peer'];now=time.time()
        return {'version':'0.5.4','identity':self.store.identity(),'addresses':self.addresses(),'peer_port':self.peer_port,
                'peer':{k:v for k,v in p.items() if k not in ('token','fingerprint')} if p else None,
                'online':bool(p and now-self.remote_at<7),'remote':self.remote,'mode':self.mode,
                'input':self.native.status(),'pairing':{'code':self.pair_code if now<self.pair_expires else '', 'expires':self.pair_expires},
                'safety_code':self.safety_code(),'display':self.display_cache,
                'discovery':self.discovery.snapshot(),'easy_pair':self.easy_pair.snapshot(),'switch_trace':self.switch_trace,
                'settings':{k:self.store.data[k] for k in ('display','input','alternate_input','receive_dir','clipboard')},
                'tasks':list(self.tasks.values())[-30:][::-1], 'history':self.store.data['history'],
                'control_remaining':max(0,int(self.control_deadline-time.monotonic()+1)) if self.control_deadline else 0,'control_confirmation':bool(self.mode=='receiving' and self.control_deadline),'texts':list(self.text_messages),'error':self.last_error,'action':self.last_action}

    def addresses(self):
        found=set()
        try:
            for entry in socket.getaddrinfo(socket.gethostname(),None,socket.AF_INET):
                ip=entry[4][0]
                if not ip.startswith('127.'):found.add(ip)
            sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
            try:sock.connect(('192.0.2.1',9));found.add(sock.getsockname()[0])
            finally:sock.close()
        except OSError:pass
        return sorted(found)

    def scan(self):
        self.display_cache=self.displays.list()
        selected=self.store.data['display']
        if not selected and len(self.display_cache['items'])==1:selected=self.display_cache['items'][0]['id']
        if selected:
            try:self.display_cache['current_input']=self.displays.read_input(selected,self.store.data['alternate_input'])['value']
            except Exception:pass
        return self.display_cache

    def match_input(self,data):
        self.peer_must_be_local()
        listing=self.displays.list()
        items=listing['items'];selected=str(data.get('display',''))
        if not selected:
            if len(items)!=1:raise ValueError('请先选择要共享的显示器，再自动匹配。')
            selected=str(items[0]['id'])
        if selected not in [str(item['id']) for item in items]:raise ValueError('未找到所选显示器，请重新检测。')
        alternate=bool(data.get('alternate_input',False))
        result=self.displays.read_input(selected,alternate)
        value=int(result['value'])
        if result.get('reliable') is False or value>255:raise ValueError(f'读到非标准接口值 {value}，未保存。请手动选择实际 HDMI / DP 接口；不会把它猜成其他接口。')
        if not 1<=value<=65535:raise ValueError('显示器未返回有效接口，请手动设置。')
        self.save_settings({'display':selected,'input':value,'alternate_input':alternate})
        self.display_cache={**listing,'current_input':value}
        return {'ok':True,'display':selected,'value':value,'message':f'已自动匹配并保存本机接口 {value}。配对电脑会自动读取此配置。'}

    def identify_input(self,data):
        self.peer_must_be_local()
        self.input_identification=None
        listing=self.displays.list();items=listing['items']
        selected=str(data.get('display',''))
        if not selected and len(items)==1:selected=str(items[0]['id'])
        if not selected or selected not in [str(item['id']) for item in items]:
            raise ValueError('请先连接显示器；有多个显示器时，展开高级设置选择共用的那一台。')
        alternate=bool(data.get('alternate_input',False))
        try:supported=self.displays.input_capabilities(selected)
        except Exception:supported=[]
        readings=[]
        for _ in range(2):
            try:
                result=self.displays.read_input(selected,alternate)
                value=int(result['value'])
                if result.get('reliable',True) and 1<=value<=255 and (value not in (1,2) or value in supported) and (not supported or value in supported):readings.append(value)
            except Exception:pass
        if len(readings)==2 and readings[0]==readings[1]:
            value=readings[0]
            self.save_settings({'display':selected,'input':value,'alternate_input':alternate})
            self.display_cache={**listing,'current_input':value}
            return {'ok':True,'identified':True,'message':'本机接口已自动识别并保存，可以切换了。'}
        names={1:'VGA 1',2:'VGA 2',3:'DVI 1',4:'DVI 2',15:'DisplayPort 1',16:'DisplayPort 2',17:'HDMI 1',18:'HDMI 2',21:'USB-C（部分型号）',27:'USB-C / Type-C'}
        candidates=[{'value':value,'label':names.get(value,'厂商接口 '+str(value))} for value in (supported or [17,18,15,16,27,21])]
        token=secrets.token_urlsafe(24)
        self.input_identification={'token':token,'expires':time.monotonic()+180,'display':selected,'alternate_input':alternate,'values':[item['value'] for item in candidates]}
        return {'identified':False,'token':token,'candidates':candidates,'reported':bool(supported),
                'message':'显示器没有提供可靠的当前接口。请按显示器插口旁的名称点选一次，无需填写编号。'}

    def confirm_input(self,data):
        self.peer_must_be_local()
        offer=self.input_identification
        if not offer or time.monotonic()>offer['expires'] or not hmac.compare_digest(str(data.get('token','')),offer['token']):
            raise ValueError('本次识别已过期，请重新点击自动识别。')
        value=int(data.get('value',0))
        if value not in offer['values']:raise ValueError('请选择本次提供的接口')
        self.save_settings({'display':offer['display'],'input':value,'alternate_input':offer['alternate_input']})
        self.input_identification=None
        self.display_cache.pop('current_input',None)
        return {'ok':True,'message':'已保存接口，请先测试双向切屏，再开启键鼠共享。'}

    def _save_switch_trace(self):
        try:
            path=self.store.home/'latest-switch.json'
            path.write_text(json.dumps(self.switch_trace,ensure_ascii=False,indent=2),'utf-8')
        except OSError:pass

    def save_settings(self,data):
        self.peer_must_be_local()
        display=str(data.get('display',self.store.data['display']));value=int(data.get('input',self.store.data['input']))
        if display and not display.isdecimal():raise ValueError('无效显示器')
        if not 0<=value<=65535:raise ValueError('输入码超出范围')
        directory=Path(data.get('receive_dir',self.store.data['receive_dir'])).expanduser()
        if not directory.is_absolute():raise ValueError('接收目录必须为绝对路径')
        directory.mkdir(parents=True,exist_ok=True)
        self.store.update(display=display,input=value,alternate_input=bool(data.get('alternate_input',self.store.data['alternate_input'])),receive_dir=str(directory),clipboard=bool(data.get('clipboard',self.store.data['clipboard'])))
        return {'ok':True}

    def switch_local(self):
        d=self.store.data
        result=self.displays.switch(d['display'],d['input'],d['alternate_input'])
        self.last_error='';self.last_action=result['message'];return result

    def _switch_to_peer(self):
        self.last_error='';self.switch_trace=[]
        remote=self.request('/v1/ping')
        if not remote.get('input') or not remote.get('display_configured'):
            raise ValueError('对端尚未设置显示器和本机接口。请在对端首页读取当前接口并保存。')
        if remote['input']==self.store.data['input']:
            raise ValueError('两台电脑保存了相同接口。共用屏幕需连接不同视频输入，请分别在各自显示画面时校准。')
        target_platform=remote.get('identity',{}).get('platform')
        self.switch_trace=[]
        def local():
            if not self.store.data['display']:raise ValueError('本机尚未选择显示器')
            return self.displays.switch(self.store.data['display'],remote['input'],self.store.data['alternate_input'])
        def peer():return self.request('/v1/switch',timeout=18)
        # Same-system pairs use the currently active computer first. Keep the
        # proven Windows-to-Mac transport preference for vendor USB-C inputs.
        prefer_peer=self.store.data['platform']=='Windows' and target_platform=='Darwin'
        routes=[('对端控制',peer),('本机控制',local)] if prefer_peer else [('本机控制',local),('对端控制',peer)]
        uncertain=None
        for name,attempt in routes:
            try:
                result=attempt()
                trace={'route':name,'sent':True,'verified':bool(result.get('verified'))}
                if 'observed_input' in result:trace['observed_input']=result['observed_input']
                self.switch_trace.append(trace)
                if result.get('verified') or result.get('observed_input') is None:
                    result['route']=name;return result
                uncertain={**result,'route':name}
            except Exception as error:self.switch_trace.append({'route':name,'sent':False,'error':str(error)})
        if uncertain:
            self.last_error='切屏指令已发送，但读到的输入仍不匹配。请让目标电脑显示画面后，在它的首页重新匹配并保存接口。'
            return uncertain
        raise ValueError('两种切屏方式均未成功：'+'；'.join(item['route']+'：'+item.get('error','输入不匹配') for item in self.switch_trace))

    def switch_peer(self):
        self.stop(notify=True)
        try:result=self._switch_to_peer()
        finally:self._save_switch_trace()
        self.last_action='已读取确认目标输入。' if result.get('verified') else '切屏指令已发送，尚未确认实际画面。'
        return result

    def start_control(self,source,switch=False):
        if source not in ('local','peer'):raise ValueError('无效共享方向')
        self.peer();self.request('/v1/ping');self.stop(notify=True)
        if source=='local':
            session=secrets.token_urlsafe(24)
            try:
                if switch:
                    result=self._switch_to_peer()
                    self._save_switch_trace()
                    if not result.get('verified'):raise ValueError('未能确认目标接口，键鼠保持本机。请先校准接口并测试切屏。')
                remote=self.request('/v1/prepare',{'session':session})
                if not remote['ready']:raise ValueError('对端输入权限尚未就绪')
                self.native.start();self.session=session;self.mode='sending';self.control_deadline=time.monotonic()+20
            except Exception:
                self.stop(notify=True);raise
        else:
            # Target starts capture only after this machine commits its receiver session.
            session=secrets.token_urlsafe(24)
            s=self.native.status()
            if not s['accessibility']:raise ValueError('本机尚未授权辅助功能权限')
            try:
                if switch:
                    if not self.switch_local().get('verified'):raise ValueError('未确认本机画面，未启用共享。请先校准接口。')
                self.session=session;self.mode='receiving';self.last_input=time.monotonic();self.control_deadline=time.monotonic()+20
                self.request('/v1/capture',{'session':session})
            except Exception:
                self.stop(notify=True);raise
        return {'ok':True,'mode':self.mode}

    def prepare(self,data):
        self.stop(False)
        if not self.native.status()['accessibility']:raise ValueError('对端缺少辅助功能权限')
        session=str(data.get('session',''))
        if len(session)<20:raise ValueError('无效会话')
        self.mode='receiving';self.session=session;self.last_input=time.monotonic();self.control_deadline=time.monotonic()+20
        return {'ready':True}

    def capture(self,data):
        self.stop(False);self.native.start();self.session=str(data['session']);self.mode='sending';self.control_deadline=time.monotonic()+20;return {'ok':True}

    def confirm_control(self,data):
        if self.mode!='sending' or not hmac.compare_digest(str(data.get('session','')),self.session):
            raise ValueError('共享试用已结束，请重新开始')
        self.control_deadline=0
        return {'ok':True}

    def accept_control(self):
        if self.mode!='receiving':raise ValueError('当前没有正在接收的共享')
        self.request('/v1/control-confirm',{'session':self.session})
        self.control_deadline=0
        return {'ok':True}

    def emit(self,e):
        if self.mode!='sending':return
        try:self.events.put_nowait(e)
        except queue.Full:self.panic()

    def panic(self):
        threading.Thread(target=self.stop,kwargs={'notify':True},daemon=True).start()

    def stop(self,notify=True):
        with self.lock:
            self.mode='local';self.session='';self.control_deadline=0;self.native.stop()
            while True:
                try:self.events.get_nowait()
                except queue.Empty:break
        if notify and self.store.data['peer'] and self.store.data['peer'].get('verified'):
            try:self.request('/v1/stop',timeout=2)
            except Exception:pass
        return {'ok':True}

    def unpair(self):
        # Never depend on an old IP address to revoke local credentials.
        # Serialize with pairing completion so an in-flight poll cannot restore them.
        with self.easy_pair.lock:
            self.stop(False)
            with self.lock:
                self.store.update(peer=None)
                self.remote=None;self.remote_at=0
                self.pair_code='';self.pair_expires=0;self.pair_attempts=0
                self.easy_pair.incoming=None;self.easy_pair.outgoing=None
        return {'ok':True}

    def receive_events(self,data):
        with self.lock:
            if self.mode!='receiving' or not self.session or not hmac.compare_digest(str(data.get('session','')),self.session):
                raise ValueError('输入会话已结束')
            events=data.get('events',[])
            if not isinstance(events,list) or len(events)>256:raise ValueError('输入批次过大')
            events=[validate_event(e) for e in events]
            for e in events:self.native.inject(e)
            self.last_input=time.monotonic()
        return {'ok':True}

    def _input_sender(self):
        conn=None
        while self.running:
            try:
                if self.mode!='sending':
                    if conn:conn.close();conn=None
                    time.sleep(.02);continue
                p=self.peer()
                if not conn:conn,_=connect(p['host'],p['port'],p['fingerprint'],2)
                batch=[]
                try:batch.append(self.events.get(timeout=.015))
                except queue.Empty:pass
                while len(batch)<128:
                    try:batch.append(self.events.get_nowait())
                    except queue.Empty:break
                session=self.session
                if self.mode!='sending':continue
                conn.request('POST','/v1/input',json.dumps({'session':session,'events':batch}).encode(),{'Content-Type':'application/json','X-SwitchDesk-Token':p['token']})
                r=conn.getresponse();r.read()
                if r.status!=200:raise ValueError('对端拒绝输入会话')
            except Exception as e:
                self.last_error=f'键鼠共享已停止：{e}'
                if conn:conn.close();conn=None
                self.stop(False)

    def _heartbeat(self):
        while self.running:
            if self.control_deadline and time.monotonic()>self.control_deadline:
                self.stop(True);self.last_error='20 秒内未在目标电脑确认共享，已恢复本机键鼠。'
            if self.mode=='receiving' and time.monotonic()-self.last_input>3:
                self.stop(False);self.last_error='输入连接超时，已释放所有按键'
            if self.store.data['peer'] and self.store.data['peer'].get('verified'):
                try:
                    self.remote=self.request('/v1/ping',timeout=2);self.remote_at=time.time()
                except Exception:
                    if time.time()-self.remote_at>6 and self.mode!='local':self.stop(False)
            time.sleep(1)

    def enqueue_file(self,path,name,size):
        self.peer();ident=uuid.uuid4().hex
        task={'id':ident,'name':safe_name(name),'size':size,'done':0,'status':'queued','direction':'send','created':time.time()}
        self.tasks[ident]=task;self.jobs.put((task,path));return task

    def _file_worker(self):
        while self.running:
            try:task,path=self.jobs.get(timeout=.5)
            except queue.Empty:continue
            conn=None
            try:
                if task['status']=='cancelled':continue
                task['status']='hashing';digest=hashlib.sha256()
                with path.open('rb') as f:
                    for chunk in iter(lambda:f.read(1024*1024),b''):
                        if task['status']=='cancelled':raise ValueError('已取消')
                        digest.update(chunk)
                if task['status']=='cancelled':raise ValueError('已取消')
                p=self.peer();conn,_=connect(p['host'],p['port'],p['fingerprint'],30)
                if task['status']=='cancelled':raise ValueError('已取消')
                task['status']='sending';task['started']=time.time()
                conn.putrequest('POST','/v1/file?name='+urllib.parse.quote(task['name'],safe=''))
                for k,v in {'Content-Length':str(task['size']),'X-File-SHA256':digest.hexdigest(),'X-SwitchDesk-Token':p['token']}.items():conn.putheader(k,v)
                conn.endheaders()
                with path.open('rb') as f:
                    for chunk in iter(lambda:f.read(256*1024),b''):
                        if task['status']=='cancelled':raise ValueError('已取消')
                        conn.send(chunk);task['done']+=len(chunk)
                r=conn.getresponse();result=json.loads(r.read(65536))
                if r.status!=200:raise ValueError(result.get('error','文件接收失败'))
                task.update(status='complete',sha256=digest.hexdigest(),completed=time.time());self.store.record(dict(task))
            except Exception as e:
                if task['status']!='cancelled':task.update(status='failed',error=str(e))
            finally:
                if conn:conn.close()
                # Keep failed uploads for explicit retry, remove completed/cancelled staging data.
                if task['status'] in ('complete','cancelled'):path.unlink(missing_ok=True)
                else:task['_staged']=str(path)

    def retry_file(self,ident):
        task=self.tasks.get(ident)
        if not task or task['status']!='failed' or not task.get('_staged'):raise ValueError('此任务无法重试')
        path=Path(task['_staged'])
        if not path.exists():raise ValueError('暂存文件已不存在，请重新选择文件')
        result=self.enqueue_file(path,task['name'],task['size'])
        task['status']='retried';task.pop('_staged',None)
        return result

    def receive_text(self,text):
        if not isinstance(text,str) or not text.strip() or len(text)>20000:
            raise ValueError('请输入 1 至 20000 字的文字')
        with self.lock:
            self.text_messages.insert(0,{'id':uuid.uuid4().hex,'text':text,'time':time.time()})
            del self.text_messages[10:]
        return {'ok':True,'message':'文字已送达对端，可在对端首页查看和复制。'}

    def send_text(self,text):
        if not isinstance(text,str) or not text.strip() or len(text)>20000:
            raise ValueError('请输入 1 至 20000 字的文字')
        return self.request('/v1/text',{'text':text})

    def clipboard_read(self):
        if not self.store.data['clipboard']:raise ValueError('请先在设置中启用文本剪贴板')
        if platform.system()=='Darwin':
            return subprocess.run(['/usr/bin/pbpaste'],capture_output=True,timeout=3,check=True).stdout.decode('utf-8')[:200000]
        if platform.system()=='Windows':
            result=subprocess.run(['powershell','-NoProfile','-NonInteractive','-Command','[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); [Console]::Write((Get-Clipboard -Raw))'],capture_output=True,timeout=5,check=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            return result.stdout.decode('utf-8-sig')[:200000]
        raise ValueError('不支持此平台')

    def clipboard_write(self,text):
        if not self.store.data['clipboard']:raise ValueError('对端未启用文本剪贴板')
        if not isinstance(text,str) or len(text)>200000:raise ValueError('剪贴板内容过大')
        if platform.system()=='Darwin':
            subprocess.run(['/usr/bin/pbcopy'],input=text.encode(),timeout=3,check=True)
        elif platform.system()=='Windows':
            subprocess.run(['powershell','-NoProfile','-NonInteractive','-Command','[Console]::InputEncoding=[Text.UTF8Encoding]::new(); $t=[Console]::In.ReadToEnd(); Set-Clipboard -Value $t'],input=text.encode(),capture_output=True,timeout=5,check=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        else:raise ValueError('不支持此平台')
        return {'ok':True}

    def open_received(self):
        directory=Path(self.store.data['receive_dir']);directory.mkdir(parents=True,exist_ok=True)
        if platform.system()=='Darwin':subprocess.Popen(['/usr/bin/open',str(directory)])
        elif platform.system()=='Windows':os.startfile(str(directory))
        return {'ok':True}
