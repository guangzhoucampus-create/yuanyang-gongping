"""Native input capture/injection. All network events pass a bounded schema first."""
from __future__ import annotations
import ctypes as c
import platform
import threading
import time

MAC_KEYS = {
0:'KeyA',1:'KeyS',2:'KeyD',3:'KeyF',4:'KeyH',5:'KeyG',6:'KeyZ',7:'KeyX',8:'KeyC',9:'KeyV',11:'KeyB',
12:'KeyQ',13:'KeyW',14:'KeyE',15:'KeyR',16:'KeyY',17:'KeyT',18:'Digit1',19:'Digit2',20:'Digit3',21:'Digit4',22:'Digit6',23:'Digit5',24:'Equal',25:'Digit9',26:'Digit7',27:'Minus',28:'Digit8',29:'Digit0',30:'BracketRight',31:'KeyO',32:'KeyU',33:'BracketLeft',34:'KeyI',35:'KeyP',36:'Enter',37:'KeyL',38:'KeyJ',39:'Quote',40:'KeyK',41:'Semicolon',42:'Backslash',43:'Comma',44:'Slash',45:'KeyN',46:'KeyM',47:'Period',48:'Tab',49:'Space',50:'Backquote',51:'Backspace',53:'Escape',54:'MetaRight',55:'MetaLeft',56:'ShiftLeft',57:'CapsLock',58:'AltLeft',59:'ControlLeft',60:'ShiftRight',61:'AltRight',62:'ControlRight',
65:'NumpadDecimal',67:'NumpadMultiply',69:'NumpadAdd',75:'NumpadDivide',76:'NumpadEnter',78:'NumpadSubtract',81:'NumpadEqual',82:'Numpad0',83:'Numpad1',84:'Numpad2',85:'Numpad3',86:'Numpad4',87:'Numpad5',88:'Numpad6',89:'Numpad7',91:'Numpad8',92:'Numpad9',
96:'F5',97:'F6',98:'F7',99:'F3',100:'F8',101:'F9',103:'F11',109:'F10',111:'F12',114:'Insert',115:'Home',116:'PageUp',117:'Delete',118:'F4',119:'End',120:'F2',121:'PageDown',122:'F1',123:'ArrowLeft',124:'ArrowRight',125:'ArrowDown',126:'ArrowUp'}
WIN_KEYS={**{i:f'Key{chr(i)}' for i in range(65,91)},**{i:f'Digit{chr(i)}' for i in range(48,58)},
**{111+i:f'F{i}' for i in range(1,13)},**{96+i:f'Numpad{i}' for i in range(10)},
8:'Backspace',9:'Tab',13:'Enter',20:'CapsLock',27:'Escape',32:'Space',33:'PageUp',34:'PageDown',35:'End',36:'Home',37:'ArrowLeft',38:'ArrowUp',39:'ArrowRight',40:'ArrowDown',45:'Insert',46:'Delete',91:'MetaLeft',92:'MetaRight',160:'ShiftLeft',161:'ShiftRight',162:'ControlLeft',163:'ControlRight',164:'AltLeft',165:'AltRight',186:'Semicolon',187:'Equal',188:'Comma',189:'Minus',190:'Period',191:'Slash',192:'Backquote',219:'BracketLeft',220:'Backslash',221:'BracketRight',222:'Quote',106:'NumpadMultiply',107:'NumpadAdd',109:'NumpadSubtract',110:'NumpadDecimal',111:'NumpadDivide'}
KEYS=set(MAC_KEYS.values())|set(WIN_KEYS.values())


def validate_event(e):
    if not isinstance(e,dict):
        raise ValueError('无效输入事件')
    t=e.get('type')
    if t=='move':
        return {'type':t,'dx':max(-2000,min(2000,int(e['dx']))),'dy':max(-2000,min(2000,int(e['dy'])))}
    if t=='wheel':
        return {'type':t,'dy':max(-1200,min(1200,int(e['dy'])))}
    if t=='button' and e.get('button') in (0,1,2) and isinstance(e.get('down'),bool):
        return {'type':t,'button':e['button'],'down':e['down']}
    if t=='key' and e.get('key') in KEYS and isinstance(e.get('down'),bool):
        return {'type':t,'key':e['key'],'down':e['down']}
    raise ValueError('不支持的输入事件')


class NativeInput:
    def __init__(self,emit,panic):
        self.emit=emit; self.panic=panic
        self.system=platform.system(); self.active=False; self.ready=threading.Event()
        self.thread=None; self.error=''; self.caps=False; self.held=set(); self.buttons=set(); self.lock=threading.RLock()
        if self.system=='Darwin':
            self._mac_load()
        elif self.system=='Windows':
            self._win_load()

    def status(self):
        if self.system=='Darwin':
            trusted=bool(self.cg.AXIsProcessTrusted())
            listen=bool(self.cg.CGPreflightListenEventAccess()) if hasattr(self.cg,'CGPreflightListenEventAccess') else trusted
            return {'supported':True,'accessibility':trusted,'listen':listen,'capturing':self.active,'error':self.error}
        return {'supported':self.system=='Windows','accessibility':self.system=='Windows','listen':self.system=='Windows','capturing':self.active,'error':self.error}

    def start(self):
        s=self.status()
        if not s['accessibility'] or not s['listen']:
            raise ValueError('请先为运行此应用的 Python / Terminal 授予辅助功能与输入监控权限，再重启应用')
        if not self.thread:
            self.thread=threading.Thread(target=self._mac_loop if self.system=='Darwin' else self._win_loop,daemon=True)
            self.thread.start()
        if not self.ready.wait(3) or self.error:
            raise ValueError(self.error or '输入捕获模块没有就绪')
        self.active=True
        if self.system=='Darwin':
            self.cg.CGAssociateMouseAndMouseCursorPosition(False)

    def stop(self):
        self.active=False
        if self.system=='Darwin':
            self.cg.CGAssociateMouseAndMouseCursorPosition(True)
        self.release()

    def inject(self,event):
        event=validate_event(event)
        with self.lock:
            if event['type']=='key':
                if event['down']: self.held.add(event['key'])
                else: self.held.discard(event['key'])
            if event['type']=='button':
                if event['down']: self.buttons.add(event['button'])
                else: self.buttons.discard(event['button'])
            if self.system=='Darwin': self._mac_inject(event)
            elif self.system=='Windows': self._win_inject(event)
            else: raise ValueError('不支持此系统的输入注入')

    def release(self):
        with self.lock:
            events=[{'type':'key','key':key,'down':False} for key in list(self.held)]
            events += [{'type':'button','button':button,'down':False} for button in list(self.buttons)]
            for event in events:
                try:self.inject(event)
                except Exception as error:self.error=f'释放输入未完成：{error}'
            self.held.clear();self.buttons.clear()

    def _mac_load(self):
        class Point(c.Structure): _fields_=[('x',c.c_double),('y',c.c_double)]
        self.Point=Point
        self.cg=c.CDLL('/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices')
        self.cf=c.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
        signatures={
        'AXIsProcessTrusted':(c.c_bool,[]),'CGPreflightListenEventAccess':(c.c_bool,[]),
        'CGEventGetIntegerValueField':(c.c_int64,[c.c_void_p,c.c_uint32]),
        'CGEventGetFlags':(c.c_uint64,[c.c_void_p]),'CGEventSetFlags':(None,[c.c_void_p,c.c_uint64]),'CGEventCreate':(c.c_void_p,[c.c_void_p]),
        'CGEventGetLocation':(Point,[c.c_void_p]),'CGEventCreateKeyboardEvent':(c.c_void_p,[c.c_void_p,c.c_uint16,c.c_bool]),
        'CGEventCreateMouseEvent':(c.c_void_p,[c.c_void_p,c.c_uint32,Point,c.c_uint32]),
        'CGEventSetIntegerValueField':(None,[c.c_void_p,c.c_uint32,c.c_int64]),
        'CGEventPost':(None,[c.c_uint32,c.c_void_p]),'CGEventTapEnable':(None,[c.c_void_p,c.c_bool]),
        'CGAssociateMouseAndMouseCursorPosition':(c.c_int32,[c.c_bool]),
        'CGEventCreateScrollWheelEvent':(c.c_void_p,[c.c_void_p,c.c_uint32,c.c_uint32,c.c_int32])}
        for name,(ret,args) in signatures.items():
            if hasattr(self.cg,name):
                fn=getattr(self.cg,name);fn.restype=ret;fn.argtypes=args
        self.cf.CFRelease.argtypes=[c.c_void_p]
        self.cf.CFMachPortCreateRunLoopSource.argtypes=[c.c_void_p,c.c_void_p,c.c_long];self.cf.CFMachPortCreateRunLoopSource.restype=c.c_void_p
        self.cf.CFRunLoopGetCurrent.restype=c.c_void_p
        self.cf.CFRunLoopAddSource.argtypes=[c.c_void_p,c.c_void_p,c.c_void_p]

    def _mac_loop(self):
        callback_type=c.CFUNCTYPE(c.c_void_p,c.c_void_p,c.c_uint32,c.c_void_p,c.c_void_p)
        modifiers={54:1<<20,55:1<<20,56:1<<17,60:1<<17,58:1<<19,61:1<<19,59:1<<18,62:1<<18,57:1<<16}
        def callback(proxy,kind,event,ref):
            try:
                if kind in (0xFFFFFFFE,0xFFFFFFFF):
                    self.active=False; self.cg.CGAssociateMouseAndMouseCursorPosition(True)
                    self.cg.CGEventTapEnable(self.tap,True)
                    self.panic(); return event
                if not self.active or self.cg.CGEventGetIntegerValueField(event,42)==0x535744:
                    return event
                if kind in (10,11,12):
                    code=self.cg.CGEventGetIntegerValueField(event,9);flags=self.cg.CGEventGetFlags(event)
                    if code==51 and kind==10 and flags & (1<<17) and flags & (1<<18) and flags & (1<<19):
                        self.active=False;self.cg.CGAssociateMouseAndMouseCursorPosition(True);self.panic();return None
                    if code in MAC_KEYS:
                        self.emit({'type':'key','key':MAC_KEYS[code],'down':bool(flags & modifiers.get(code,0)) if kind==12 else kind==10})
                    return None
                if kind in (5,6,7,27):
                    self.emit({'type':'move','dx':self.cg.CGEventGetIntegerValueField(event,4),'dy':self.cg.CGEventGetIntegerValueField(event,5)})
                elif kind in (1,2,3,4,25,26):
                    self.emit({'type':'button','button':0 if kind in (1,2) else 1 if kind in (3,4) else 2,'down':kind in (1,3,25)})
                elif kind==22:
                    self.emit({'type':'wheel','dy':self.cg.CGEventGetIntegerValueField(event,11)*120})
                return None
            except Exception as e:
                self.error=str(e); self.active=False; self.cg.CGAssociateMouseAndMouseCursorPosition(True); self.panic(); return event
        self.callback=callback_type(callback)
        self.cg.CGEventTapCreate.restype=c.c_void_p
        self.cg.CGEventTapCreate.argtypes=[c.c_uint32,c.c_uint32,c.c_uint32,c.c_uint64,callback_type,c.c_void_p]
        mask=sum(1<<t for t in (1,2,3,4,5,6,7,10,11,12,22,25,26,27))
        self.tap=self.cg.CGEventTapCreate(1,0,0,mask,self.callback,None)
        if not self.tap:
            self.error='无法创建系统输入监听，请检查权限';self.ready.set();return
        source=self.cf.CFMachPortCreateRunLoopSource(None,self.tap,0)
        common=c.c_void_p.in_dll(self.cf,'kCFRunLoopCommonModes')
        self.cf.CFRunLoopAddSource(self.cf.CFRunLoopGetCurrent(),source,common)
        self.cg.CGEventTapEnable(self.tap,True);self.ready.set();self.cf.CFRunLoopRun()

    def _mac_inject(self,e):
        kind=e['type']; cg=self.cg
        if kind=='key':
            if e['key']=='CapsLock' and e['down']:self.caps=not self.caps
            code={v:k for k,v in MAC_KEYS.items()}.get(e['key'])
            if code is None:return
            event=cg.CGEventCreateKeyboardEvent(None,code,e['down'])
        elif kind=='wheel':
            event=cg.CGEventCreateScrollWheelEvent(None,0,1,int(e['dy']/120))
        else:
            current=cg.CGEventCreate(None);point=cg.CGEventGetLocation(current);self.cf.CFRelease(current)
            if kind=='move':
                point.x+=e['dx'];point.y+=e['dy']
                button=0 if 0 in self.buttons else 1 if 1 in self.buttons else 2
                typ=(6 if button==0 else 7 if button==1 else 27) if self.buttons else 5
            else:
                button=e['button'];typ=((1,2),(3,4),(25,26))[button][0 if e['down'] else 1]
            event=cg.CGEventCreateMouseEvent(None,typ,point,button)
        if event:
            flags=(1<<16) if self.caps else 0
            for names,bit in (({'ShiftLeft','ShiftRight'},17),({'ControlLeft','ControlRight'},18),({'AltLeft','AltRight'},19),({'MetaLeft','MetaRight'},20)):
                if self.held & names:flags |= 1<<bit
            cg.CGEventSetFlags(event,flags)
            cg.CGEventSetIntegerValueField(event,42,0x535744);cg.CGEventPost(0,event);self.cf.CFRelease(event)

    def _win_load(self):
        from ctypes import wintypes as w
        self.user=c.WinDLL('user32',use_last_error=True)
        # Hook locations and GetCursorPos must use the same physical coordinates,
        # including mixed-DPI monitors.
        try:
            self.user.SetProcessDpiAwarenessContext.argtypes=[c.c_void_p]
            self.user.SetProcessDpiAwarenessContext(c.c_void_p(-4))
        except AttributeError:
            self.user.SetProcessDPIAware()
        if hasattr(self.user,'SetThreadDpiAwarenessContext'):
            self.user.SetThreadDpiAwarenessContext.argtypes=[c.c_void_p]
            self.user.SetThreadDpiAwarenessContext.restype=c.c_void_p
        self.user.GetCursorPos.argtypes=[c.POINTER(w.POINT)]
        self.user.GetSystemMetrics.argtypes=[c.c_int]
        class Mouse(c.Structure): _fields_=[('dx',w.LONG),('dy',w.LONG),('data',w.DWORD),('flags',w.DWORD),('time',w.DWORD),('extra',c.c_size_t)]
        class Keyboard(c.Structure): _fields_=[('vk',w.WORD),('scan',w.WORD),('flags',w.DWORD),('time',w.DWORD),('extra',c.c_size_t)]
        class Union(c.Union):_fields_=[('mouse',Mouse),('key',Keyboard)]
        class Input(c.Structure):_anonymous_=('u',);_fields_=[('type',w.DWORD),('u',Union)]
        self.WInput=Input;self.WMouse=Mouse;self.WKeyboard=Keyboard
        self.user.SendInput.argtypes=[w.UINT,c.POINTER(Input),c.c_int]

    def _win_inject(self,e):
        kind=e['type'];inp=self.WInput()
        if kind=='key':
            key=e['key'];vk={v:k for k,v in WIN_KEYS.items()}.get(key)
            if key=='NumpadEnter':vk=13
            if vk is None:return
            extended=key in {'ControlRight','AltRight','NumpadEnter','NumpadDivide','ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Insert','Delete','Home','End','PageUp','PageDown','MetaLeft','MetaRight'}
            inp.type=1;inp.key=self.WKeyboard(vk,0,(0 if e['down'] else 2)|(1 if extended else 0),0,0x535744)
        else:
            inp.type=0;dx=dy=data=0
            if kind=='move':
                # Absolute virtual-desktop coordinates avoid applying Windows
                # pointer acceleration a second time to an already accelerated
                # movement captured on the source computer.
                from ctypes import wintypes as w
                if hasattr(self.user,'SetThreadDpiAwarenessContext'):
                    self.user.SetThreadDpiAwarenessContext(c.c_void_p(-4))
                point=w.POINT();self.user.GetCursorPos(c.byref(point))
                left=self.user.GetSystemMetrics(76);top=self.user.GetSystemMetrics(77)
                width=max(2,self.user.GetSystemMetrics(78));height=max(2,self.user.GetSystemMetrics(79))
                x=max(0,min(width-1,point.x+e['dx']-left))
                y=max(0,min(height-1,point.y+e['dy']-top))
                dx=round(x*65535/(width-1));dy=round(y*65535/(height-1));flags=0xC001
            elif kind=='wheel':data=e['dy'] & 0xFFFFFFFF;flags=0x800
            else:flags=((2,4),(8,16),(32,64))[e['button']][0 if e['down'] else 1]
            inp.mouse=self.WMouse(dx,dy,data,flags,0,0x535744)
        if self.user.SendInput(1,c.byref(inp),c.sizeof(inp))!=1:
            raise ValueError('Windows 拒绝输入；安全桌面或较高权限窗口可能无法控制')

    def _win_loop(self):
        from ctypes import wintypes as w
        if hasattr(self.user,'SetThreadDpiAwarenessContext'):
            self.user.SetThreadDpiAwarenessContext(c.c_void_p(-4))
        class K(c.Structure): _fields_=[('vk',w.DWORD),('scan',w.DWORD),('flags',w.DWORD),('time',w.DWORD),('extra',c.c_size_t)]
        class M(c.Structure): _fields_=[('point',w.POINT),('data',w.DWORD),('flags',w.DWORD),('time',w.DWORD),('extra',c.c_size_t)]
        cbtype=c.WINFUNCTYPE(c.c_ssize_t,c.c_int,w.WPARAM,w.LPARAM)
        self.user.SetWindowsHookExW.restype=w.HANDLE
        self.user.SetWindowsHookExW.argtypes=[c.c_int,cbtype,w.HINSTANCE,w.DWORD]
        self.user.CallNextHookEx.restype=c.c_ssize_t
        self.user.CallNextHookEx.argtypes=[w.HANDLE,c.c_int,w.WPARAM,w.LPARAM]
        pressed=set();anchor=None
        def keycb(code,msg,data):
            try:
                if code>=0 and self.active:
                    event=c.cast(data,c.POINTER(K)).contents
                    if event.extra==0x535744:return self.user.CallNextHookEx(None,code,msg,data)
                    vk=event.vk;down=msg in (0x100,0x104)
                    if down:pressed.add(vk)
                    else:pressed.discard(vk)
                    if vk==8 and down and pressed & {160,161,16} and pressed & {162,163,17} and pressed & {164,165,18}:
                        self.active=False;pressed.clear();self.panic();return 1
                    key=WIN_KEYS.get(vk,{16:'ShiftLeft',17:'ControlLeft',18:'AltLeft'}.get(vk))
                    if vk==13 and event.flags & 1:key='NumpadEnter'
                    if key:self.emit({'type':'key','key':key,'down':down})
                    return 1
            except Exception as e:
                self.error=str(e);self.active=False;self.panic()
            return self.user.CallNextHookEx(None,code,msg,data)
        def mousecb(code,msg,data):
            nonlocal anchor
            try:
                if code>=0 and self.active:
                    event=c.cast(data,c.POINTER(M)).contents
                    if event.extra==0x535744:return self.user.CallNextHookEx(None,code,msg,data)
                    if anchor is None:
                        point=w.POINT();self.user.GetCursorPos(c.byref(point));anchor=(point.x,point.y)
                    if msg==0x200:self.emit({'type':'move','dx':event.point.x-anchor[0],'dy':event.point.y-anchor[1]})
                    elif msg==0x20A:self.emit({'type':'wheel','dy':c.c_short(event.data>>16).value})
                    elif msg in (0x201,0x202,0x204,0x205,0x207,0x208):
                        self.emit({'type':'button','button':{0x201:0,0x202:0,0x204:1,0x205:1,0x207:2,0x208:2}[msg],'down':msg in (0x201,0x204,0x207)})
                    return 1
                anchor=None
            except Exception as e:
                self.error=str(e);self.active=False;self.panic()
            return self.user.CallNextHookEx(None,code,msg,data)
        self.keycb=cbtype(keycb);self.mousecb=cbtype(mousecb)
        kernel=c.WinDLL('kernel32',use_last_error=True)
        kernel.GetModuleHandleW.restype=w.HMODULE;kernel.GetModuleHandleW.argtypes=[w.LPCWSTR]
        module=kernel.GetModuleHandleW(None)
        hooks=[self.user.SetWindowsHookExW(13,self.keycb,module,0),self.user.SetWindowsHookExW(14,self.mousecb,module,0)]
        if not all(hooks):
            self.user.UnhookWindowsHookEx.argtypes=[w.HANDLE]
            for hook in hooks:
                if hook:self.user.UnhookWindowsHookEx(hook)
            self.error='无法安装 Windows 键鼠监听';self.ready.set();return
        self.ready.set();msg=w.MSG()
        while self.user.GetMessageW(c.byref(msg),None,0,0)>0:
            self.user.TranslateMessage(c.byref(msg));self.user.DispatchMessageW(c.byref(msg))
