import sys
import unittest
from contextlib import nullcontext
from unittest.mock import patch

from app.pi_sessions import windows_registry_environment


@unittest.skipUnless(sys.platform == 'win32', 'Windows environment')
class RegistryEnvironmentTests(unittest.TestCase):
    def test_machine_then_user_and_expansion(self):
        import winreg
        hives = {
            winreg.HKEY_LOCAL_MACHINE: [('PATH', r'C:\Tools', winreg.REG_SZ),
                                       ('Item', 'machine', winreg.REG_SZ)],
            winreg.HKEY_CURRENT_USER: [('Path', r'%TEMP%\工具', winreg.REG_EXPAND_SZ),
                                       ('ITEM', '用户', winreg.REG_SZ),
                                       ('TEST_ACCESS_TOKEN', 'blocked', winreg.REG_SZ)],
        }
        with (patch.object(winreg, 'OpenKey', side_effect=lambda hive, _: nullcontext(hives[hive])),
              patch.object(winreg, 'QueryInfoKey', side_effect=lambda rows: (0, len(rows), 0)),
              patch.object(winreg, 'EnumValue', side_effect=lambda rows, i: rows[i])):
            self.assertEqual(windows_registry_environment(), {
                'ITEM': '用户', 'Path': winreg.ExpandEnvironmentStrings(r'C:\Tools;%TEMP%\工具')})

    def test_registry_unavailable_requests_fallback(self):
        with patch('winreg.OpenKey', side_effect=PermissionError):
            self.assertIsNone(windows_registry_environment())
