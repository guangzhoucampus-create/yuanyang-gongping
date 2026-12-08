import builtins
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from switchdesk import __version__
from switchdesk.storage import ensure_certificate
from switchdesk.input import NativeInput
from switchdesk.wincheck import diagnostic_report, save_report


class WindowsPackagingTests(unittest.TestCase):
    def test_existing_certificate_needs_no_third_party_packages(self):
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp)
            original=ensure_certificate(home)
            real_import=builtins.__import__
            def standard_only(name,*args,**kwargs):
                if name.startswith('cryptography'):raise ImportError('not bundled')
                return real_import(name,*args,**kwargs)
            with patch('builtins.__import__',side_effect=standard_only):
                reused=ensure_certificate(home)
            self.assertEqual(original[2],reused[2])

    def test_diagnostics_omit_credentials_and_user_content(self):
        app=SimpleNamespace(mode='local',store=SimpleNamespace(data={
            'peer':{'verified':True,'token':'SECRET_TOKEN','host':'PRIVATE_IP','name':'PRIVATE_NAME'},
            'display':'1','input':21,'receive_dir':'PRIVATE_PATH','history':['PRIVATE_FILE']}),
            native=SimpleNamespace(status=lambda:{'accessibility':True,'listen':True}))
        report=diagnostic_report(app);encoded=json.dumps(report)
        for value in ('SECRET_TOKEN','PRIVATE_IP','PRIVATE_NAME','PRIVATE_PATH','PRIVATE_FILE'):
            self.assertNotIn(value,encoded)
        with tempfile.TemporaryDirectory() as tmp:
            saved=save_report(tmp,report)
            self.assertEqual(json.loads(saved.read_text('utf-8'))['version'],__version__)

    def test_stop_releases_remaining_keys_even_if_os_rejects_one(self):
        driver=NativeInput.__new__(NativeInput)
        driver.lock=threading.RLock();driver.held={'ControlLeft','KeyA'};driver.buttons={0};driver.error=''
        calls=[]
        def reject(event):
            calls.append(event)
            raise ValueError('simulated higher integrity target')
        driver.inject=reject
        driver.release()
        self.assertEqual(len(calls),3)
        self.assertEqual(driver.held,set());self.assertEqual(driver.buttons,set())
        self.assertIn('simulated',driver.error)

if __name__=='__main__':unittest.main()
