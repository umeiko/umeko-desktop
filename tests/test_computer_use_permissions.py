"""macOS CUA capability probes and allowlisted settings links."""
from unittest import TestCase
from unittest.mock import MagicMock, call, patch

from app import computer_use_permissions as permissions


@patch.object(permissions, 'QOperatingSystemVersion')
@patch.object(permissions.ctypes, 'CDLL')
@patch.object(permissions.sys, 'platform', 'darwin')
class ComputerUsePermissionsTests(TestCase):
    def test_probes_are_read_only_and_independent(self, load, system):
        system.current.return_value.majorVersion.return_value = 14
        ax, cg = MagicMock(), MagicMock()
        ax.AXIsProcessTrusted.return_value = True
        cg.CGPreflightScreenCaptureAccess.return_value = False
        load.side_effect = [ax, cg]
        self.assertEqual(permissions.check_permissions(),
                         {'accessibility': 'granted', 'screenCapture': 'missing'})
        self.assertEqual(ax.method_calls, [call.AXIsProcessTrusted()])
        self.assertEqual(cg.method_calls, [call.CGPreflightScreenCaptureAccess()])

    def test_unavailable_probe_does_not_report_a_denial(self, load, system):
        system.current.return_value.majorVersion.return_value = 26
        cg = MagicMock()
        cg.CGPreflightScreenCaptureAccess.return_value = True
        load.side_effect = [OSError(), cg]
        self.assertEqual(permissions.check_permissions(),
                         {'accessibility': 'unknown', 'screenCapture': 'granted'})

    def test_older_macos_skips_screen_capture(self, load, system):
        system.current.return_value.majorVersion.return_value = 13
        load.return_value.AXIsProcessTrusted.return_value = False
        self.assertEqual(permissions.check_permissions(),
                         {'accessibility': 'missing', 'screenCapture': 'unsupported'})
        load.assert_called_once()

    def test_open_only_known_panes_and_report_failure(self, load, system):
        with patch.object(permissions, 'QDesktopServices') as service:
            service.openUrl.side_effect = [True, False]
            self.assertFalse(permissions.open_settings('screenCapture&other'))
            self.assertTrue(permissions.open_settings('accessibility'))
            self.assertFalse(permissions.open_settings('screenCapture'))
            self.assertEqual([args.args[0].toString() for args in service.openUrl.call_args_list], [
                'x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility',
                'x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture',
            ])

    def test_non_macos_does_not_probe_or_open(self, load, system):
        with patch.object(permissions.sys, 'platform', 'linux'), patch.object(permissions, 'QDesktopServices') as service:
            self.assertEqual(permissions.check_permissions(), {})
            self.assertFalse(permissions.open_settings('accessibility'))
            load.assert_not_called()
            service.openUrl.assert_not_called()
