import importlib.util
import unittest
from unittest.mock import patch
from pathlib import Path
from backend import wifi_control

spec = importlib.util.spec_from_file_location('wifi_worker',Path(__file__).resolve().parents[1]/'scripts/wifi_switch_worker.py')
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)


class WifiSwitchTests(unittest.TestCase):
    def test_fixed_bands(self):
        self.assertEqual(w.band_for(2437),'2.4')
        self.assertEqual(w.band_for(5520),'5')
        self.assertIsNone(w.band_for(6100))
        with self.assertRaises(ValueError):
            wifi_control.request('5; reboot')

    def test_recovery_assignments_only(self):
        old = 'PRIMARY="LightningFibre_F360_5GHz"\nBACKUP="LightningFibre_F360_2.4GHz"\nother command\n'
        self.assertEqual(w.recovery_text(old,'2.4'),
                         'PRIMARY="LightningFibre_F360_2.4GHz"\nBACKUP="LightningFibre_F360_5GHz"\nother command\n')
        with self.assertRaises(RuntimeError):
            w.recovery_text('PRIMARY="unknown"\n','5')

    def test_retry_does_not_interrupt_preferred(self):
        with patch.object(w,'preferred',return_value='5'), patch.object(w,'profile',return_value='fallback'), patch.object(w,'active_uuid',return_value='preferred'):
            self.assertIsNone(w.retry_target())

    def test_retry_requires_visible_network(self):
        with patch.object(w,'preferred',return_value='5'), patch.object(w,'profile',return_value='fallback'), patch.object(w,'active_uuid',return_value='fallback'), patch.object(w,'actual_band',return_value='2.4'), patch.object(w,'target_visible',return_value=False):
            self.assertIsNone(w.retry_target())

    def test_failed_verification_restores_previous(self):
        with patch.object(w,'profile',side_effect=lambda target:target), patch.object(w,'active_uuid',return_value='2.4'), patch.object(w,'prop',return_value=''), patch.object(w,'recovery_plan',return_value=(False,None,None,None)), patch.object(w,'modify') as modify, patch.object(w,'activate') as activate, patch.object(w,'verified',return_value=False), patch.object(w,'wait_verified',side_effect=[False,True]), patch.object(w,'status') as status, patch.object(w,'atomic') as atomic:
            w.switch('5')
            self.assertEqual([call.args[0] for call in activate.call_args_list],['5','2.4'])
            self.assertEqual(status.call_args.args[0],'reverted')
            atomic.assert_not_called()
            modify.assert_not_called()

    def test_direct_activation_without_wireless_profile_changes(self):
        def prop(uuid, field):
            return 'yes' if field == 'connection.autoconnect' else ('100' if uuid == '5' else '50')
        with patch.object(w,'profile',side_effect=lambda band:band), patch.object(w,'active_uuid',return_value='2.4'), patch.object(w,'prop',side_effect=prop), patch.object(w,'recovery_plan',return_value=(False,None,None,None)), patch.object(w,'modify') as modify, patch.object(w,'activate') as activate, patch.object(w,'wait_verified',return_value=True), patch.object(w,'status') as status, patch.object(w,'atomic'):
            w.switch('5')
            activate.assert_called_once_with('5')
            modify.assert_not_called()
            self.assertEqual(status.call_args.args[0],'success')

    def test_wait_for_dhcp_and_routing(self):
        with patch.object(w,'verified',side_effect=[False,False,True]), patch.object(w.time,'sleep') as sleep:
            self.assertTrue(w.wait_verified('5','5'))
            self.assertEqual(sleep.call_count,2)

    def test_networkmanager_error_is_preserved(self):
        from subprocess import CompletedProcess
        with patch.object(w,'cmd',return_value=CompletedProcess([],10,'','Error: activation failed: IP configuration could not be reserved')), patch('sys.stderr'):
            with self.assertRaisesRegex(RuntimeError,'IP configuration could not be reserved'):
                w.activate('5')

    def test_activation_allows_dhcp_timeout(self):
        with patch.object(w,'nm') as nm:
            w.activate('5')
            nm.assert_called_once_with('--wait','60','connection','up','uuid','5','ifname',w.IFACE,timeout=65)

    def test_healthy_fallback_is_not_reactivated(self):
        with patch.object(w,'profile',side_effect=lambda band:band), patch.object(w,'active_uuid',return_value='2.4'), patch.object(w,'prop',return_value='yes'), patch.object(w,'recovery_plan',return_value=(False,None,None,None)), patch.object(w,'modify') as modify, patch.object(w,'activate',side_effect=RuntimeError('activation failed')) as activate, patch.object(w,'verified',return_value=True), patch.object(w,'status') as status:
            w.switch('5')
            activate.assert_called_once_with('5')
            modify.assert_not_called()
            self.assertEqual(status.call_args.args[0],'reverted')

    def test_network_panel_only_in_settings(self):
        app = (Path(__file__).resolve().parents[1]/'frontend/app.js').read_text()
        home = app.split('async function renderHome(){',1)[1].split('function queryArgs',1)[0]
        settings = app.split('function settingsMarkup(){',1)[1]
        self.assertNotIn('networkStatusMarkup()',home)
        self.assertIn("settingsTabPanel('network',networkStatusMarkup(),'server')",settings)
        self.assertIn("settingsTabsMarkup(serverStatusTabs,'server')",settings)

    def test_network_ui_summarizes_wifi_switch_failure(self):
        app = (Path(__file__).resolve().parents[1]/'frontend/app.js').read_text()
        self.assertIn("if(last?.state==='reverted')return 'Could not connect to that Wi-Fi network. The previous connection was restored.'",app)
        self.assertIn("if(/nmcli|journalctl/i.test(message))return 'The Wi-Fi switch did not complete. Check the server network and try again.'",app)
        self.assertIn('esc(wifiControlMessage(last))',app)
