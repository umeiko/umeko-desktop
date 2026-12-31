import os
import sys
import unittest
from contextlib import nullcontext
from unittest.mock import patch

from app.pi_sessions import windows_environment, windows_registry_environment


@unittest.skipUnless(sys.platform == 'win32', 'Windows environment')
class RegistryEnvironmentTests(unittest.TestCase):
    def test_expand_inherited_path_before_self_reference(self):
        parent = {'Path': r'%SystemRoot%\System32', 'SystemRoot': r'C:\Windows'}
        env = windows_environment({'PATH': r'%PATH%;C:\Tools'}, parent=parent)
        self.assertEqual(env['PATH'], r'C:\Windows\System32;C:\Tools')

    def test_redirected_profile_paths(self):
        paths = {'APPDATA': r'\\fileserver\profiles\roaming', 'USERPROFILE': r'\\fileserver\users\alice'}
        env = windows_environment(paths, parent={})
        for key, value in paths.items():
            self.assertEqual(env[key], value)

    def test_profile_too_long_for_derived_paths(self):
        parent = {'USERPROFILE': 'C:\\' + 'a' * 32764}
        for values in ({'APPDATA': '%MISSING%'}, {}):
            env = windows_environment(values, parent=parent)
            self.assertEqual(env['APPDATA'], r'C:\Users\Default\AppData\Roaming')
            self.assertNotIn('%MISSING%', env.values())

    def test_user_self_reference_preserves_machine_literal(self):
        import winreg
        hives = {
            winreg.HKEY_LOCAL_MACHINE: [('REVIEW_VAR', r'%SystemDrive%\Literal', winreg.REG_SZ)],
            winreg.HKEY_CURRENT_USER: [('REVIEW_VAR', r'%REVIEW_VAR%\Extra', winreg.REG_EXPAND_SZ)],
        }
        with (patch.object(winreg, 'OpenKey', side_effect=lambda hive, _: nullcontext(hives[hive])),
              patch.object(winreg, 'QueryInfoKey', side_effect=lambda rows: (0, len(rows), 0)),
              patch.object(winreg, 'EnumValue', side_effect=lambda rows, i: rows[i])):
            self.assertEqual(windows_registry_environment()['REVIEW_VAR'], r'%SystemDrive%\Literal\Extra')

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

    def test_self_reference_and_cycles_are_bounded(self):
        values = {'Path': r'%PATH%;C:\Tools', 'A': '%B%', 'B': '%A%', 'SELF': '%SELF%;x'}
        env = windows_environment(values, {'A', 'B', 'SELF'}, parent={'PATH': r'D:\Base'})
        self.assertEqual(env['Path'], r'D:\Base;C:\Tools')
        for name in ('A', 'B', 'SELF'):
            self.assertEqual(env[name], values[name])
        for raw in ('%PATH%;x', '%PATH%' * 10000):
            self.assertEqual(windows_environment({'Path': raw}, parent={})['Path'], raw)

    def test_core_fallback_order_and_missing_keys(self):
        env = windows_environment({'USERPROFILE': '%bad%', 'APPDATA': r'%USERPROFILE%\Roaming',
                                   'LOCALAPPDATA': r'%USERPROFILE%\Local'},
                                  parent={'SystemDrive': 'D:', 'SystemRoot': 'relative', 'ComSpec': 'invalid'})
        self.assertEqual(env['ComSpec'], r'D:\Windows\System32\cmd.exe')
        self.assertEqual(env['LOCALAPPDATA'], env['USERPROFILE'] + r'\Local')
        self.assertEqual(env['APPDATA'], env['USERPROFILE'] + r'\Roaming')
        self.assertEqual(len(env), 10)
        for key, value in env.items():
            self.assertRegex(value, r'^D:$' if key == 'SystemDrive' else r'^D:\\')
            self.assertNotIn('%', value)

    def test_typed_machine_and_user_overrides(self):
        import winreg
        literals = {'TEMPLATE': '%USERNAME%', 'DISPLAY_PATTERN': '%TEMP%/report',
                    'PASSPHRASE': '%SystemDrive%', 'CUSTOMPATH': '%TEMP%', 'FMT': '%s', 'RATE': '100%'}
        hives = {
            winreg.HKEY_LOCAL_MACHINE: [('Path', r'%SystemDrive%\Base', winreg.REG_EXPAND_SZ),
                                       ('TEMPLATE', '%TEMP%', winreg.REG_EXPAND_SZ)],
            winreg.HKEY_CURRENT_USER: [('PATH', r'%Path%;C:\Tools', winreg.REG_EXPAND_SZ),
                                      ('Expanded', '%TEMP%/report', winreg.REG_EXPAND_SZ),
                                      *((k, v, winreg.REG_SZ) for k, v in literals.items())],
        }
        with (patch.object(winreg, 'OpenKey', side_effect=lambda hive, _: nullcontext(hives[hive])),
              patch.object(winreg, 'QueryInfoKey', side_effect=lambda rows: (0, len(rows), 0)),
              patch.object(winreg, 'EnumValue', side_effect=lambda rows, i: rows[i])):
            env = windows_registry_environment()
        self.assertEqual(env, {**literals, 'Expanded': os.environ['TEMP'] + '/report',
                               'Path': os.environ['SystemDrive'] + r'\Base;C:\Tools'})
