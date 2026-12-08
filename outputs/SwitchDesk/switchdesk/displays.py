from __future__ import annotations
import ctypes
import platform
import re
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INPUTS = [{'value':15,'label':'DisplayPort 1'}, {'value':16,'label':'DisplayPort 2'},
          {'value':17,'label':'HDMI 1'}, {'value':18,'label':'HDMI 2'}, {'value':27,'label':'USB-C / Type-C'}]


class Displays:
    def __init__(self):
        self.system = platform.system()
        self.tool = ROOT / 'bin/m1ddc'

    def list(self):
        if self.system == 'Darwin':
            if not self.tool.exists():
                return {'items': [], 'message':'缺少 m1ddc，请先运行构建脚本。'}
            p = subprocess.run([str(self.tool), 'display', 'list'], capture_output=True, text=True, timeout=12)
            items=[]
            for line in p.stdout.splitlines():
                match = re.match(r'\s*\[(\d+)\]\s+(.+)', line)
                if match:
                    items.append({'id':match[1], 'name':match[2].strip()})
            return {'items':items, 'message': '已检测到显示器；请配置输入并实测。' if items else '未检测到可控制的外接显示器。请检查连接和 DDC/CI 设置。', 'detail':p.stderr.strip()[:500]}
        if self.system == 'Windows':
            items=[]
            def collect(handle, description):
                items.append({'id':str(len(items)+1),'name':description})
            self._windows_each(collect)
            return {'items':items,'message':'检测到设备不代表支持输入切换，请实测。' if items else '未发现支持物理显示器接口的设备。'}
        return {'items':[], 'message':'首版支持 macOS 与 Windows。'}

    def read_input(self, display: str, alternate=False):
        if not re.fullmatch(r'\d+', str(display)):
            raise ValueError('请先选择显示器')
        if self.system == 'Darwin':
            p = subprocess.run([str(self.tool), 'display', str(display), 'get', 'input-alt' if alternate else 'input'],
                               capture_output=True, text=True, timeout=12)
            value = p.stdout.strip()
            if p.returncode or not value.isdecimal():
                raise ValueError('显示器不支持当前输入读取；仍可手动配置输入码')
            return {'value':int(value),'message':'已读到当前输入，请确认当前画面属于本机后保存。'}
        if self.system == 'Windows':
            index=0;result=[]
            def read(handle,description):
                nonlocal index
                index+=1
                if index == int(display):
                    current=ctypes.c_ulong();maximum=ctypes.c_ulong();typ=ctypes.c_int()
                    if not self._get_vcp(handle,0x60,ctypes.byref(typ),ctypes.byref(current),ctypes.byref(maximum)):
                        raise ValueError('显示器不支持读取当前输入，请手动配置')
                    result.append(current.value)
            self._windows_each(read)
            if not result:raise ValueError('目标显示器已断开')
            return {'value':result[0],'reliable':1<=result[0]<=255,'message':'已读到接口，请在当前显示本机画面时确认。' if 1<=result[0]<=255 else '显示器返回非标准输入值，不能自动匹配，请手动选择实际视频接口。'}
        raise ValueError('此平台不支持')

    @staticmethod
    def parse_input_capabilities(text):
        # MCCS capability values are hexadecimal, unlike the decimal UI codes.
        match=re.search(r'(?:^|[\s(])60\s*\(([^()]*)\)',text,re.I)
        if not match:return []
        values=[]
        for word in match.group(1).split():
            if re.fullmatch(r'[0-9a-fA-F]{1,2}',word):
                value=int(word,16)
                if value and value not in values:values.append(value)
        return values

    def input_capabilities(self,display):
        if self.system!='Windows':return []
        codes=[];index=0
        def inspect(handle,description):
            nonlocal index
            index+=1
            if index!=int(display):return
            from ctypes import wintypes as w
            api=ctypes.WinDLL('dxva2',use_last_error=True)
            api.GetCapabilitiesStringLength.argtypes=[w.HANDLE,ctypes.POINTER(w.DWORD)]
            api.CapabilitiesRequestAndCapabilitiesReply.argtypes=[w.HANDLE,ctypes.c_void_p,w.DWORD]
            length=w.DWORD()
            if not api.GetCapabilitiesStringLength(handle,ctypes.byref(length)) or not 1<length.value<=65536:return
            buffer=ctypes.create_string_buffer(length.value)
            if api.CapabilitiesRequestAndCapabilitiesReply(handle,buffer,length):
                codes.extend(self.parse_input_capabilities(buffer.value.decode('ascii','ignore')))
        self._windows_each(inspect)
        return codes

    def switch(self, display: str, value: int, alternate=False):
        if not re.fullmatch(r'\d+', str(display)) or not 1 <= int(value) <= 65535:
            raise ValueError('请先选择显示器和正确的输入码')
        if self.system == 'Darwin':
            if not self.tool.exists():
                raise ValueError('m1ddc 尚未构建')
            p = subprocess.run([str(self.tool), 'display', str(display), 'set', 'input-alt' if alternate else 'input', str(value)],
                               capture_output=True, text=True, timeout=12)
            if p.returncode:
                raise ValueError((p.stderr or p.stdout or '显示器未接受指令')[:500])
        elif self.system == 'Windows':
            if not 1<=int(value)<=255:raise ValueError('保存的接口值异常（如 768）。请在本机显示画面时重新匹配，或手动选择实际 HDMI / DP 接口。')
            if alternate:
                raise ValueError('Windows 首版暂不支持厂商特殊输入码')
            index = 0
            found = False
            def write(handle, description):
                nonlocal index, found
                index += 1
                if index == int(display):
                    found = True
                    if not self._vcp(handle, 0x60, int(value)):
                        raise ValueError(f'DDC 切换失败：Windows 错误 {ctypes.get_last_error()}')
            self._windows_each(write)
            if not found:
                raise ValueError('目标显示器已断开，请重新检测')
        else:
            raise ValueError('此平台尚未支持切屏')
        result={'sent':True,'verified':False,'message':'切屏指令已发送，输入状态尚未回读确认。'}
        try:
            time.sleep(.2)
            result['observed_input']=self.read_input(display,alternate)['value']
            result['verified']=1<=result['observed_input']<=255 and result['observed_input']==int(value)
            if result['verified']:result['message']='已回读确认显示器目标输入。'
            else:result['message']='指令已发送，但回读输入不匹配，请核对保存的接口。'
        except Exception:pass
        return result

    def _windows_each(self, action):
        from ctypes import wintypes as w
        class Physical(ctypes.Structure):
            _fields_=[('handle',w.HANDLE),('description',w.WCHAR*128)]
        callback_type=ctypes.WINFUNCTYPE(w.BOOL,w.HMONITOR,w.HDC,ctypes.POINTER(w.RECT),w.LPARAM)
        api=ctypes.WinDLL('dxva2',use_last_error=True)
        api.GetNumberOfPhysicalMonitorsFromHMONITOR.argtypes=[w.HMONITOR,ctypes.POINTER(w.DWORD)]
        api.GetPhysicalMonitorsFromHMONITOR.argtypes=[w.HMONITOR,w.DWORD,ctypes.POINTER(Physical)]
        api.DestroyPhysicalMonitors.argtypes=[w.DWORD,ctypes.POINTER(Physical)]
        api.SetVCPFeature.argtypes=[w.HANDLE,w.BYTE,w.DWORD]
        self._vcp=api.SetVCPFeature
        api.GetVCPFeatureAndVCPFeatureReply.argtypes=[w.HANDLE,w.BYTE,ctypes.POINTER(ctypes.c_int),ctypes.POINTER(w.DWORD),ctypes.POINTER(w.DWORD)]
        self._get_vcp=api.GetVCPFeatureAndVCPFeatureReply
        errors=[]
        def visit(monitor,hdc,rect,data):
            count=w.DWORD()
            if api.GetNumberOfPhysicalMonitorsFromHMONITOR(monitor,ctypes.byref(count)):
                monitors=(Physical*count.value)()
                if api.GetPhysicalMonitorsFromHMONITOR(monitor,count,monitors):
                    try:
                        for monitor in monitors:
                            action(monitor.handle,monitor.description)
                    except Exception as e:
                        errors.append(e)
                    finally:
                        api.DestroyPhysicalMonitors(count,monitors)
            return True
        callback=callback_type(visit)
        ctypes.windll.user32.EnumDisplayMonitors(None,None,callback,0)
        if errors:
            raise errors[0]
