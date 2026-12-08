import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from switchdesk.core import App
from switchdesk.displays import Displays
from test_switchdesk import FakeInput

class InputIdentificationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.native=patch('switchdesk.core.NativeInput',FakeInput);self.native.start()
        self.app=App(Path(self.tmp.name));self.app.store.update(input=768,display='1')
        self.listing=patch.object(self.app.displays,'list',return_value={'items':[{'id':'1'}],'message':'ok'});self.listing.start()
    def tearDown(self):self.app.close();self.listing.stop();self.native.stop();self.tmp.cleanup()
    def identify(self,readings,supported):
        with patch.object(self.app.displays,'read_input',side_effect=readings),patch.object(self.app.displays,'input_capabilities',return_value=supported):return self.app.identify_input({})
    def test_single_monitor_and_stable_reading_save_automatically(self):
        result=self.identify([{'value':17},{'value':17}],[15,17,18])
        self.assertTrue(result['identified']);self.assertEqual(self.app.store.data['input'],17)
    def test_abnormal_readings_only_offer_reported_ports(self):
        result=self.identify([{'value':768},{'value':768}],[17,18])
        self.assertFalse(result['identified']);self.assertEqual(self.app.store.data['input'],768)
        self.assertEqual([x['value'] for x in result['candidates']],[17,18])
        self.app.confirm_input({'token':result['token'],'value':18});self.assertEqual(self.app.store.data['input'],18)
    def test_inconsistent_reading_never_auto_saves(self):
        self.assertFalse(self.identify([{'value':17},{'value':18}],[17,18])['identified'])
    def test_vga_one_without_capabilities_is_not_assumed_correct(self):
        self.assertFalse(self.identify([{'value':1},{'value':1}],[])['identified'])
    def test_confirmation_cannot_use_unreported_value_or_expired_token(self):
        result=self.identify([{'value':768},{'value':768}],[17,18])
        with self.assertRaises(ValueError):self.app.confirm_input({'token':result['token'],'value':15})
        self.app.input_identification['expires']=0
        with self.assertRaises(ValueError):self.app.confirm_input({'token':result['token'],'value':17})
    def test_reading_outside_advertised_inputs_is_not_trusted(self):
        self.assertFalse(self.identify([{'value':1},{'value':1}],[17,18])['identified'])
    def test_capability_values_are_hexadecimal(self):
        self.assertEqual(Displays.parse_input_capabilities('(vcp(10 60(0f 11 12) d6(01 04)))'),[15,17,18])
        self.assertEqual(Displays.parse_input_capabilities('(vcp(10 12))'),[])
