"""Read-only diagnostics. Never capture keys, inject input, or switch a monitor."""
from __future__ import annotations
import argparse
import ctypes
import json
import os
import platform
import struct
import sys
import time
from pathlib import Path
from . import __version__


def diagnostic_report(app=None):
    report={'version':__version__,'time':time.strftime('%Y-%m-%d %H:%M:%S'),
            'os':platform.system(),'os_release':platform.release(),
            'architecture':platform.machine(),'python':platform.python_version(),
            'pointer_bits':struct.calcsize('P')*8,'checks':[]}
    def check(name,fn):
        try:
            detail=fn()
            report['checks'].append({'name':name,'ok':True,'detail':detail})
        except Exception as error:
            report['checks'].append({'name':name,'ok':False,'error':str(error)})
    def tls():
        import ssl
        ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        return ssl.OPENSSL_VERSION
    check('TLS runtime',tls)
    if platform.system()=='Windows':
        def native():
            from .input import NativeInput
            driver=NativeInput(lambda _:None,lambda:None)
            # Inspect ABI only. No event hooks or SendInput are started.
            sizes={'INPUT':ctypes.sizeof(driver.WInput),'MOUSEINPUT':ctypes.sizeof(driver.WMouse),'KEYBDINPUT':ctypes.sizeof(driver.WKeyboard)}
            expected={'INPUT':40,'MOUSEINPUT':32,'KEYBDINPUT':24} if struct.calcsize('P')==8 else {'INPUT':28,'MOUSEINPUT':24,'KEYBDINPUT':16}
            if sizes!=expected:raise ValueError(f'Win32 ABI mismatch: {sizes}; expected {expected}')
            return sizes
        check('Windows input ABI',native)
        def displays():
            from .displays import Displays
            result=Displays().list()
            # Omit hardware identifiers and descriptive serial-like strings.
            return {'count':len(result['items']),'message':result['message']}
        check('Physical display enumeration',displays)
    if app:
        report['session']={'mode':app.mode,'paired':bool(app.store.data['peer']),
                           'verified':bool((app.store.data['peer'] or {}).get('verified')),
                           'display_configured':bool(app.store.data['display'] and app.store.data['input']),
                           'input_code':app.store.data['input'],'native':app.native.status()}
    if app:
        report['switch_attempts']=[{k:v for k,v in attempt.items() if k in ('route','sent','verified','observed_input')} | {'failed':bool(attempt.get('error'))} for attempt in getattr(app,'switch_trace',[])]
    report['ok']=all(x['ok'] for x in report['checks'])
    report['privacy']='No pairing tokens, private keys, clipboard contents, filenames, hostnames or IP addresses included.'
    return report


def save_report(directory,report):
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    path=directory/f'diagnostics-{time.strftime("%Y%m%d-%H%M%S")}.json'
    path.write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf-8')
    return path


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--directory',type=Path,required=True)
    args=parser.parse_args()
    report=diagnostic_report();path=save_report(args.directory,report)
    print(str(path),flush=True)
    sys.exit(0 if report['ok'] else 2)
