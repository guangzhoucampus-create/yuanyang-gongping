"""Small LAN advertisements. Discovery never carries pairing secrets or grants trust."""
from __future__ import annotations
import ipaddress
import json
import re
import socket
import struct
import threading
import time

PORT=45872
GROUP='239.255.43.21'
MAGIC='switchdesk.lan.v1'


def validated_identity(value):
    if not isinstance(value,dict):raise ValueError('无效设备信息')
    if not re.fullmatch('[a-f0-9]{32}',str(value.get('id',''))):raise ValueError('无效设备标识')
    name=value.get('name')
    if not isinstance(name,str) or not 1<=len(name)<=100 or any(ord(ch)<32 for ch in name):raise ValueError('无效设备名称')
    if value.get('platform') not in ('Darwin','Windows','Linux'):raise ValueError('不支持的系统')
    return {key:value[key] for key in ('id','name','platform')}


def validated_fingerprint(value):
    if not isinstance(value,str) or not re.fullmatch('[a-f0-9]{64}',value):raise ValueError('无效设备证书')
    return value


def lan_address(value):
    address=ipaddress.ip_address(value)
    return address.version==4 and not(address.is_multicast or address.is_unspecified) and (address.is_private or address.is_link_local or address.is_loopback)


class Discovery:
    def __init__(self,identity,fingerprint,peer_port,addresses,available=lambda:True):
        self.identity=identity;self.fingerprint=fingerprint;self.peer_port=peer_port;self.addresses=addresses;self.available=available
        self.lock=threading.RLock();self.devices={};self.sock=None;self.thread=None;self.running=False
        self.error='';self.last_announce=0;self.port=PORT;self.bind='0.0.0.0'

    def packet(self,kind='hello'):
        return json.dumps({'service':MAGIC,'kind':kind,'identity':self.identity(),
                           'fingerprint':self.fingerprint,'port':self.peer_port(),
                           'available':self.available(),'version':'0.3.0'},ensure_ascii=False).encode('utf-8')

    def ingest(self,data,host):
        if len(data)>1400 or not lan_address(host):return False
        try:
            value=json.loads(data)
            if not isinstance(value,dict) or value.get('service')!=MAGIC or value.get('kind') not in ('hello','probe'):return False
            identity=validated_identity(value.get('identity'))
            if identity['id']==self.identity()['id']:return False
            fingerprint=validated_fingerprint(value.get('fingerprint'));port=value.get('port')
            if not isinstance(port,int) or isinstance(port,bool) or not 1<=port<=65535:return False
            key=identity['id']
            with self.lock:
                if key not in self.devices and len(self.devices)>=128:return False
                self.devices[key]={**identity,'host':host,'port':port,'fingerprint':fingerprint,
                                   'available':value.get('available') is True,'version':str(value.get('version',''))[:20],
                                   'seen':time.time()}
            return value.get('kind')=='probe'
        except (ValueError,TypeError,UnicodeError):return False

    def snapshot(self):
        now=time.time()
        with self.lock:
            self.devices={key:value for key,value in self.devices.items() if now-value['seen']<18}
            items=[{key:value for key,value in device.items() if key!='fingerprint'} for device in self.devices.values()]
        return {'running':self.running,'error':self.error,'devices':sorted(items,key=lambda item:(not item['available'],item['name']))}

    def find(self,ident):
        self.snapshot()
        with self.lock:
            device=self.devices.get(ident)
            if not device:raise ValueError('设备已离线，请重新搜索')
            if not device['available']:raise ValueError('对方已有连接或正在配对，请先在对端解除旧连接')
            return dict(device)

    def start(self,bind='0.0.0.0',port=PORT):
        if self.running:return
        self.bind=bind;self.port=port
        try:
            sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
            # A single process per computer owns discovery. Do not enable Windows
            # SO_REUSEADDR, which permits another process to hijack unicast traffic.
            if hasattr(socket,'SO_EXCLUSIVEADDRUSE'):
                sock.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            else:sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            sock.setsockopt(socket.SOL_SOCKET,socket.SO_BROADCAST,1)
            sock.bind((bind,port));self.port=sock.getsockname()[1]
            if bind=='0.0.0.0':
                sock.setsockopt(socket.IPPROTO_IP,socket.IP_MULTICAST_TTL,1)
                joined=False
                for ip in ['0.0.0.0']+self.addresses():
                    try:
                        sock.setsockopt(socket.IPPROTO_IP,socket.IP_ADD_MEMBERSHIP,socket.inet_aton(GROUP)+socket.inet_aton(ip));joined=True
                    except OSError:pass
                if not joined:self.error='组播不可用，正在尝试局域网广播；仍可手动连接。'
            sock.settimeout(.4);self.sock=sock;self.running=True
            self.thread=threading.Thread(target=self._loop,daemon=True);self.thread.start();self.announce('probe')
        except OSError as error:
            self.error=f'自动发现未启动：{error}。可使用手动连接。'
            if 'sock' in locals():sock.close()

    def announce(self,kind='probe',targets=None):
        if not self.sock:return
        packet=self.packet(kind)
        targets=targets or ([(GROUP,self.port),('255.255.255.255',self.port)] if self.bind=='0.0.0.0' else [])
        for target in targets:
            try:self.sock.sendto(packet,target)
            except OSError:pass
        self.last_announce=time.monotonic()

    def _loop(self):
        while self.running:
            try:
                data,source=self.sock.recvfrom(1401)
                if self.ingest(data,source[0]):self.announce('hello',[source])
            except socket.timeout:pass
            except OSError:
                if not self.running:break
            if time.monotonic()-self.last_announce>3:self.announce('hello')

    def close(self):
        self.running=False
        if self.sock:self.sock.close()
