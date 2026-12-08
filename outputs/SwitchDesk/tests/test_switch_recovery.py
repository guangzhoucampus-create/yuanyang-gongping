import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from switchdesk.core import App
from test_switchdesk import FakeInput


class SwitchRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.mock=patch('switchdesk.core.NativeInput',FakeInput);self.mock.start()
        self.app=App(Path(self.tmp.name));self.app.store.update(display='1',input=17,platform='Windows')
        self.remote={'identity':{'platform':'Darwin'},'input':21,'display_configured':True}
    def tearDown(self):self.app.close();self.mock.stop();self.tmp.cleanup()

    def test_windows_to_mac_uses_mac_transport_first(self):
        calls=[]
        def request(path,**kw):
            calls.append(path)
            return self.remote if path=='/v1/ping' else {'sent':True,'verified':True,'observed_input':21}
        with patch.object(self.app,'request',side_effect=request),patch.object(self.app.displays,'switch') as switch:
            result=self.app._switch_to_peer()
        self.assertTrue(result['verified']);self.assertEqual(calls,['/v1/ping','/v1/switch']);switch.assert_not_called()

    def test_inactive_mac_missing_display_falls_back_to_windows(self):
        def request(path,**kw):
            if path=='/v1/ping':return self.remote
            raise ValueError('No external display found')
        with patch.object(self.app,'request',side_effect=request),patch.object(self.app.displays,'switch',return_value={'sent':True,'verified':True,'observed_input':21}) as switch:
            result=self.app._switch_to_peer()
        switch.assert_called_once_with('1',21,False)
        self.assertTrue(result['verified']);self.assertEqual(len(self.app.switch_trace),2)

    def test_mac_to_windows_local_failure_tries_peer(self):
        self.app.store.update(platform='Darwin',input=21)
        self.remote['identity']['platform']='Windows';self.remote['input']=17
        def request(path,**kw):return self.remote if path=='/v1/ping' else {'sent':True,'verified':False}
        with patch.object(self.app,'request',side_effect=request),patch.object(self.app.displays,'switch',side_effect=ValueError('DDC failure')):
            result=self.app._switch_to_peer()
        self.assertEqual(result['route'],'对端控制');self.assertFalse(result['verified'])

    def test_unconfigured_target_stops_before_hardware_commands(self):
        self.remote['display_configured']=False
        with patch.object(self.app,'request',return_value=self.remote),patch.object(self.app.displays,'switch') as switch:
            with self.assertRaisesRegex(ValueError,'首页'):self.app._switch_to_peer()
        switch.assert_not_called()

    def test_mismatched_readback_is_never_claimed_verified(self):
        def request(path,**kw):return self.remote if path=='/v1/ping' else {'sent':True,'verified':False,'observed_input':17}
        with patch.object(self.app,'request',side_effect=request),patch.object(self.app.displays,'switch',side_effect=ValueError('failed')):
            result=self.app._switch_to_peer()
        self.assertFalse(result['verified']);self.assertIn('不匹配',self.app.last_error)

    def test_partial_file_settings_do_not_erase_home_display(self):
        self.app.save_settings({'clipboard':True})
        self.assertEqual(self.app.store.data['display'],'1');self.assertEqual(self.app.store.data['input'],17)
        self.assertTrue(self.app.store.data['clipboard'])

    def test_match_single_display_reads_and_saves_without_switching(self):
        with patch.object(self.app.displays,'list',return_value={'items':[{'id':'1'}],'message':'ok'}),patch.object(self.app.displays,'read_input',return_value={'value':21}),patch.object(self.app.displays,'switch') as switch:
            self.app.match_input({})
        self.assertEqual(self.app.store.data['input'],21);switch.assert_not_called()

    def test_match_ambiguous_display_requires_selection(self):
        with patch.object(self.app.displays,'list',return_value={'items':[{'id':'1'},{'id':'2'}]}),patch.object(self.app.displays,'read_input') as read:
            with self.assertRaisesRegex(ValueError,'选择'):self.app.match_input({})
        read.assert_not_called();self.assertEqual(self.app.store.data['input'],17)

    def test_match_read_failure_preserves_saved_input(self):
        with patch.object(self.app.displays,'list',return_value={'items':[{'id':'1'}]}),patch.object(self.app.displays,'read_input',side_effect=ValueError('unsupported')):
            with self.assertRaises(ValueError):self.app.match_input({})
        self.assertEqual(self.app.store.data['input'],17)

    def test_successful_local_switch_clears_previous_error(self):
        self.app.last_error='DDC old error'
        with patch.object(self.app.displays,'switch',return_value={'message':'sent','verified':True}):self.app.switch_local()
        self.assertEqual(self.app.last_error,'')

    def test_text_received_without_clipboard_permission_and_bounded(self):
        self.app.store.update(clipboard=False)
        self.app.receive_text('中文\n<hello>')
        self.assertEqual(self.app.state()['texts'][0]['text'],'中文\n<hello>')
        for _ in range(12):self.app.receive_text('message')
        self.assertEqual(len(self.app.text_messages),10)
        for value in ('','  ','x'*20001,None):
            with self.assertRaises(ValueError):self.app.receive_text(value)

    def test_all_system_combinations_switch_both_routes(self):
        for source in ('Windows','Darwin'):
            for target in ('Windows','Darwin'):
                with self.subTest(source=source,target=target):
                    self.app.store.update(platform=source)
                    self.remote['identity']['platform']=target
                    def request(path,**kwargs):
                        if path=='/v1/ping':return self.remote
                        return {'verified':True,'observed_input':21}
                    with patch.object(self.app,'request',side_effect=request),patch.object(self.app.displays,'switch',return_value={'verified':True,'observed_input':21}) as local:
                        result=self.app._switch_to_peer()
                    self.assertTrue(result['verified'])
                    self.assertEqual(result['route'],'对端控制' if source=='Windows' and target=='Darwin' else '本机控制')
                    if local.called:self.assertEqual(local.call_args.args,('1',21,False))

    def test_same_system_pairs_fall_back_to_target(self):
        for system in ('Windows','Darwin'):
            with self.subTest(system=system):
                self.app.store.update(platform=system);self.remote['identity']['platform']=system
                def request(path,**kwargs):return self.remote if path=='/v1/ping' else {'verified':True,'observed_input':21}
                with patch.object(self.app,'request',side_effect=request),patch.object(self.app.displays,'switch',side_effect=ValueError('local DDC unavailable')):
                    self.assertEqual(self.app._switch_to_peer()['route'],'对端控制')

    def test_unreliable_input_never_overwrites_settings(self):
        with patch.object(self.app.displays,'list',return_value={'items':[{'id':'1'}]}),patch.object(self.app.displays,'read_input',return_value={'value':768,'reliable':False}):
            with self.assertRaisesRegex(ValueError,'768'):self.app.match_input({})
        self.assertEqual(self.app.store.data['input'],17)

    def test_uncertain_switch_never_captures_keys(self):
        with patch.object(self.app,'peer',return_value={}),patch.object(self.app,'request',return_value={}),patch.object(self.app,'_switch_to_peer',return_value={'verified':False}),patch.object(self.app.native,'start') as start:
            with self.assertRaisesRegex(ValueError,'键鼠保持本机'):self.app.start_control('local',True)
        start.assert_not_called();self.assertEqual(self.app.mode,'local')

    def test_switch_finishes_before_receiver_session_is_prepared(self):
        calls=[]
        def request(path,*args,**kwargs):
            calls.append(path)
            return {'ready':True}
        def switch():calls.append('switch');return {'verified':True}
        with patch.object(self.app,'peer',return_value={}),patch.object(self.app,'request',side_effect=request),patch.object(self.app,'_switch_to_peer',side_effect=switch):
            self.app.start_control('local',True)
        self.assertLess(calls.index('switch'),calls.index('/v1/prepare'))
        self.assertGreater(self.app.control_deadline,0)

    def test_receiver_confirmation_requires_active_matching_session(self):
        self.app.mode='sending';self.app.session='secret';self.app.control_deadline=100
        with self.assertRaises(ValueError):self.app.confirm_control({'session':'wrong'})
        self.assertEqual(self.app.control_deadline,100)
        self.app.confirm_control({'session':'secret'})
        self.assertEqual(self.app.control_deadline,0)

    def test_same_saved_input_cannot_claim_success(self):
        self.remote['input']=17
        with patch.object(self.app,'request',return_value=self.remote),patch.object(self.app.displays,'switch') as switch:
            with self.assertRaisesRegex(ValueError,'相同接口'):self.app._switch_to_peer()
        switch.assert_not_called()

    def test_expired_trial_releases_both_ends(self):
        self.app.mode='sending';self.app.control_deadline=1
        with patch('switchdesk.core.time.monotonic',return_value=2),patch('switchdesk.core.time.sleep',side_effect=lambda _:setattr(self.app,'running',False)),patch.object(self.app,'stop',wraps=self.app.stop) as stop:
            self.app._heartbeat()
        self.assertEqual(self.app.mode,'local');self.assertEqual(self.app.control_deadline,0)
        stop.assert_called_with(True)
