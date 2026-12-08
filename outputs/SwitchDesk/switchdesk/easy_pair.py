"""Click-to-pair requests, explicit approvals and certificate pinning."""
from __future__ import annotations
import hashlib
import hmac
import json
import secrets
import threading
import time
from .discovery import validated_identity,validated_fingerprint,lan_address


def safety_code(a,b):
    code=hashlib.sha256(''.join(sorted([a,b])).encode()).hexdigest()[:16].upper()
    return ' '.join(code[i:i+4] for i in range(0,len(code),4))


class EasyPair:
    def __init__(self,app):
        self.app=app;self.lock=threading.RLock();self.incoming=None;self.outgoing=None;self.attempts=[]

    def snapshot(self):
        now=time.time()
        with self.lock:
            for offer in (self.incoming,self.outgoing):
                if offer and offer['expires']<now and offer['status']=='pending':offer['status']='expired'
            def public(offer):
                if not offer:return None
                return {key:offer[key] for key in ('identity','request_id','status','expires','safety_code','error') if key in offer}
            return {'incoming':public(self.incoming),'outgoing':public(self.outgoing)}

    def check_available(self):
        self.app.peer_must_be_local()
        if self.app.store.data['peer']:raise ValueError('本机已有配对，请先解除旧配对')

    def receive(self,data,host):
        with self.lock:
            self.check_available();self.snapshot()
            now=time.time();self.attempts=[t for t in self.attempts if now-t<60]
            if len(self.attempts)>=5:raise ValueError('配对请求过多，请稍后重试')
            self.attempts.append(now)
            if not lan_address(host):raise ValueError('仅接受局域网配对')
            identity=validated_identity(data.get('identity'));fingerprint=validated_fingerprint(data.get('fingerprint'))
            request_id=str(data.get('request_id',''))
            if len(request_id)!=43 or any(ch not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_' for ch in request_id):raise ValueError('无效配对请求')
            port=data.get('port')
            if not isinstance(port,int) or isinstance(port,bool) or not 1<=port<=65535:raise ValueError('无效端口')
            if identity['id']==self.app.store.data['id']:raise ValueError('不能与自己配对')
            if self.incoming and self.incoming['status']=='pending':raise ValueError('已有配对请求等待确认')
            if self.outgoing and self.outgoing['status']=='pending':raise ValueError('本机正在请求配对，请稍后重试')
            self.incoming={'identity':identity,'fingerprint':fingerprint,'host':host,'port':port,
                           'request_id':request_id,'expires':now+120,'status':'pending',
                           'safety_code':safety_code(self.app.fingerprint,fingerprint)}
            return {'ok':True,'status':'pending'}

    def begin(self,ident):
        from .core import connect
        with self.lock:
            self.check_available();self.snapshot()
            if self.outgoing and self.outgoing['status']=='pending':raise ValueError('已有配对请求等待确认')
            if self.incoming and self.incoming['status']=='pending':raise ValueError('请先处理收到的配对请求')
            device=self.app.discovery.find(ident)
            offer={'identity':{key:device[key] for key in ('id','name','platform')},
                   'host':device['host'],'port':device['port'],'fingerprint':device['fingerprint'],
                   'request_id':secrets.token_urlsafe(32),'expires':time.time()+120,'status':'pending',
                   'safety_code':safety_code(self.app.fingerprint,device['fingerprint'])}
            self.outgoing=offer
        conn=None
        try:
            conn,_=connect(offer['host'],offer['port'],offer['fingerprint'])
            body={'identity':self.app.store.identity(),'fingerprint':self.app.fingerprint,'port':self.app.peer_port,'request_id':offer['request_id']}
            conn.request('POST','/v1/pair-request',json.dumps(body).encode(),{'Content-Type':'application/json'})
            response=conn.getresponse();result=json.loads(response.read(65536))
            if response.status!=200:raise ValueError(result.get('error','对端未接受配对请求'))
        except Exception as error:
            offer.update(status='failed',error=str(error));raise
        finally:
            if conn:conn.close()
        return {'ok':True,'status':'pending'}

    def accept(self,request_id,code):
        with self.lock:
            self.check_available();self.snapshot();offer=self.incoming
            if not offer or offer['status']!='pending' or not hmac.compare_digest(str(request_id),offer['request_id']):raise ValueError('配对请求已失效')
            if not hmac.compare_digest(str(code),offer['safety_code']):raise ValueError('安全码不一致')
            token=secrets.token_urlsafe(32)
            self.app.store.update(peer={**offer['identity'],'host':offer['host'],'port':offer['port'],
                                        'fingerprint':offer['fingerprint'],'token':token,'verified':True})
            offer.update(status='accepted',token=token)
            return {'ok':True}

    def reject(self,request_id):
        with self.lock:
            offer=self.incoming
            if offer and hmac.compare_digest(str(request_id),offer['request_id']) and offer['status']=='pending':offer['status']='rejected'
        return {'ok':True}

    def poll(self,data,host):
        with self.lock:
            self.snapshot();offer=self.incoming
            # The high-entropy request ID is only sent over the pinned TLS bootstrap.
            if not offer or offer['host']!=host or not hmac.compare_digest(str(data.get('request_id','')),offer['request_id']):raise ValueError('无效的配对会话')
            if offer['expires']<time.time():return {'status':'expired'}
            result={'status':offer['status']}
            peer=self.app.store.data['peer']
            if offer['status']=='accepted':
                if not peer or peer['id']!=offer['identity']['id'] or peer.get('token')!=offer.get('token'):return {'status':'cancelled'}
                result.update(identity=self.app.store.identity(),fingerprint=self.app.fingerprint,token=offer['token'])
            return result

    def tick(self):
        from .core import connect
        with self.lock:
            self.snapshot();offer=self.outgoing
            if not offer or offer['status']!='pending':return
        conn=None
        try:
            conn,_=connect(offer['host'],offer['port'],offer['fingerprint'],timeout=2)
            conn.request('POST','/v1/pair-status',json.dumps({'request_id':offer['request_id']}).encode(),{'Content-Type':'application/json'})
            response=conn.getresponse();result=json.loads(response.read(65536))
            if response.status!=200:raise ValueError(result.get('error','查询配对状态失败'))
            with self.lock:
                if self.outgoing is not offer or offer['status']!='pending':return
                if result.get('status')=='accepted':
                    if result.get('fingerprint')!=offer['fingerprint'] or validated_identity(result.get('identity'))['id']!=offer['identity']['id']:raise ValueError('对端身份发生变化')
                    token=result.get('token')
                    if not isinstance(token,str) or len(token)!=43:raise ValueError('无效配对凭据')
                    if self.app.store.data['peer']:raise ValueError('本机已经建立其他配对')
                    self.app.store.update(peer={**offer['identity'],'host':offer['host'],'port':offer['port'],
                                               'fingerprint':offer['fingerprint'],'token':token,'verified':False})
                    offer['status']='accepted'
                elif result.get('status') in ('rejected','expired','cancelled'):offer['status']=result['status']
        except Exception as error:
            # A brief network interruption may recover before expiry.
            offer['error']=str(error)
        finally:
            if conn:conn.close()
