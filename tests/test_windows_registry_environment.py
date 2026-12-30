import os
import sys
import unittest
from contextlib import nullcontext
from unittest.mock import patch

from app.pi_sessions import windows_environment, windows_registry_environment


@unittest.skipUnless(sys.platform == 'win32', 'Windows environment')
class RegistryEnvironmentTests(unittest.TestCase):
    def test_invalid_inherited_folder_uses_drive_and_keeps_literal_secret(self):
        with patch.dict(os.environ, {'ProgramData': '%missing%'}):
            env = windows_environment({'ProgramData': '%missing%', 'PASSWORD': '%SystemDrive%'})
        self.assertEqual(env['ProgramData'], os.environ['SystemDrive'] + r'\ProgramData')
        self.assertEqual(env['PASSWORD'], '%SystemDrive%')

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

    def test_registry_uses_final_overlay_and_recovers_from_cycles(self):
        import winreg
        hives = {
            winreg.HKEY_LOCAL_MACHINE: [
                ('PROGRAMDATA', 'old', winreg.REG_SZ),
                ('Path', r'%SystemRoot%\System32', winreg.REG_SZ),
                ('LOCALAPPDATA', r'%userprofile%\AppData\Local', winreg.REG_EXPAND_SZ),
                ('TEMP', '%A%', winreg.REG_SZ), ('A', '%B%', winreg.REG_SZ),
                ('B', '%a%', winreg.REG_EXPAND_SZ)],
            winreg.HKEY_CURRENT_USER: [
                ('ProgramData', r'%systemdrive%\ProgramData', winreg.REG_SZ),
                ('UserProfile', r'%SYSTEMDRIVE%\Example', winreg.REG_SZ),
                ('TMP', '%UNKNOWN_FOLDER%', winreg.REG_EXPAND_SZ),
                ('Label', '50% off %UNKNOWN_FOLDER%', winreg.REG_SZ)],
        }
        with (patch.object(winreg, 'OpenKey', side_effect=lambda hive, _: nullcontext(hives[hive])),
              patch.object(winreg, 'QueryInfoKey', side_effect=lambda rows: (0, len(rows), 0)),
              patch.object(winreg, 'EnumValue', side_effect=lambda rows, i: rows[i])):
            env = windows_registry_environment()
        self.assertNotIn('PROGRAMDATA', env)
        self.assertEqual(env['ProgramData'], os.environ['SystemDrive'] + r'\ProgramData')
        self.assertEqual(env['LOCALAPPDATA'], os.environ['SystemDrive'] + r'\Example\AppData\Local')
        self.assertEqual(env['Path'], os.environ['SystemRoot'] + r'\System32')
        self.assertEqual(env['TEMP'], os.environ['TEMP'])
        self.assertEqual(env['TMP'], os.environ['TMP'])
        self.assertEqual(env['Label'], '50% off %UNKNOWN_FOLDER%')
