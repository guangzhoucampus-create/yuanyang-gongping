import unittest
from unittest.mock import patch
from switchdesk.displays import Displays

class WindowsReadbackTests(unittest.TestCase):
    def test_nonstandard_raw_value_is_retained_but_not_trusted(self):
        displays=Displays();displays.system='Windows'
        def get(handle,code,kind,current,maximum):current._obj.value=768;return True
        displays._get_vcp=get
        with patch.object(displays,'_windows_each',side_effect=lambda action:action(1,'monitor')):
            result=displays.read_input('1')
        self.assertEqual(result['value'],768);self.assertFalse(result['reliable'])

    def test_invalid_saved_raw_value_never_sends_ddc(self):
        displays=Displays();displays.system='Windows'
        with patch.object(displays,'_windows_each') as hardware:
            with self.assertRaisesRegex(ValueError,'768'):displays.switch('1',768)
        hardware.assert_not_called()
