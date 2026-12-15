import tempfile
import hashlib
import json
import os
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from app.platform_support import (
    _windows_workspace_roots, configure_input_method, configure_qml_gc, conversation_workspace,
    data_directory, legacy_data_directory, migrate_profile,
)
from app.storage import Store, keyring_protect


class ConversationWorkspaceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.profile_workspace = self.base / 'profile' / 'workspace'
        self.home_workspace = self.base / 'umeko_workspace'
        home = patch.object(Path, 'home', return_value=self.base)
        home.start()
        self.addCleanup(home.stop)

    def test_windows_checks_only_mounted_fixed_drives_and_skips_c(self):
        with patch('ctypes.windll', create=True) as dll:
            kernel = dll.kernel32
            kernel.GetLogicalDrives.return_value = sum(1 << (ord(c) - ord('A')) for c in 'ACDEFGZ')
            kernel.GetDriveTypeW.side_effect = lambda path: {'E': 2, 'F': 4, 'G': 5}.get(path[0], 3)
            self.assertEqual(list(_windows_workspace_roots()), [Path(c + ':\\') for c in 'DZA'])

    def test_windows_prefers_d_and_preserves_existing_files(self):
        d, e = self.base / 'D', self.base / 'E'
        d.mkdir()
        e.mkdir()
        with patch('app.platform_support._windows_workspace_roots', return_value=[d, e]):
            path = conversation_workspace(self.profile_workspace, 'win32')
            self.assertEqual(path, d / 'umeko_workspace')
            (path / 'keep').write_bytes(b'keep')
            self.assertEqual(conversation_workspace(self.profile_workspace, 'win32'), path)
            self.assertEqual(list(path.iterdir()), [path / 'keep'])
            self.assertEqual((path / 'keep').read_bytes(), b'keep')
        self.assertFalse(any(e.iterdir()))
        self.assertFalse(self.home_workspace.exists())

    def test_windows_skips_read_only_directory_and_file_collision(self):
        d, e, f = [self.base / letter for letter in 'DEF']
        for drive in (d, e, f):
            drive.mkdir()
        (d / 'umeko_workspace').mkdir()
        (e / 'umeko_workspace').write_bytes(b'existing')
        probe = tempfile.NamedTemporaryFile

        def deny_d(**kwargs):
            if kwargs['dir'].parent == d:
                raise PermissionError()
            return probe(**kwargs)

        with patch('app.platform_support._windows_workspace_roots', return_value=[d, e, f]), \
                patch('tempfile.NamedTemporaryFile', side_effect=deny_d):
            self.assertEqual(conversation_workspace(self.profile_workspace, 'win32'), f / 'umeko_workspace')
        self.assertEqual((e / 'umeko_workspace').read_bytes(), b'existing')
        self.assertFalse(any((f / 'umeko_workspace').iterdir()))

    def test_windows_only_c_and_macos_use_home_and_never_offer_home_itself(self):
        with patch('app.platform_support._windows_workspace_roots', return_value=[]) as drives:
            for platform in ('darwin', 'win32'):
                self.assertEqual(conversation_workspace(self.profile_workspace, platform), self.home_workspace)
                self.assertTrue(self.home_workspace.is_dir())
            drives.assert_called_once()
            self.home_workspace.rmdir()
            self.home_workspace.touch()
            self.assertIsNone(conversation_workspace(self.profile_workspace, 'win32'))
        self.assertFalse(self.profile_workspace.exists())

    def test_linux_keeps_profile_workspace(self):
        self.assertEqual(conversation_workspace(self.profile_workspace, 'linux'), self.profile_workspace)
        self.assertTrue(self.profile_workspace.is_dir())


class PlatformTests(unittest.TestCase):
    def test_moving_profile_rekeys_projects_and_preserves_chat_history(self):
        with tempfile.TemporaryDirectory() as temp:
            previous, target = Path(temp)/'old', Path(temp)/'new'
            (previous/'workspace').mkdir(parents=True)
            (previous/'pi/sessions').mkdir(parents=True)
            (previous/'settings.json').write_text(json.dumps({'workspace':str(previous/'workspace'),
                'activeProject':'old-id','projects':[{'id':'old-id','path':str(previous/'workspace'),'name':'My project','pinned':True}]}))
            log = previous/'pi/sessions/one.jsonl'
            body = b'{"type":"message","text":"preserved history"}\n'
            log.write_bytes(json.dumps({'type':'session','cwd':str(previous/'workspace')}).encode()+b'\n'+body)
            migrate_profile(previous, target)
            data = json.loads((target/'settings.json').read_text())
            expected = hashlib.sha256(os.path.normcase(str((target/'workspace').resolve())).encode()).hexdigest()[:16]
            self.assertEqual(data['activeProject'], expected)
            self.assertEqual(data['projects'], [{'id':expected,'path':str((target/'workspace').resolve()),'name':'My project','pinned':True}])
            self.assertEqual((target/'pi/sessions/one.jsonl').read_bytes().split(b'\n',1)[1], body)
            self.assertTrue(log.exists())

    def test_existing_duplicate_projects_are_repaired_once_on_startup(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'workspace'; path.mkdir()
            (Path(temp)/'settings.json').write_text(json.dumps({'activeProject':'duplicate-id','projects':[
                {'id':'old-id','path':str(path),'name':'My project'},
                {'id':'duplicate-id','path':str(path)+os.sep+'.','name':'workspace','pinned':True}]}))
            repaired = Store(Path(temp))
            projects = repaired.data['projects']
            self.assertEqual(len(projects), 1)
            self.assertEqual(projects[0]['name'], 'My project')
            self.assertTrue(projects[0]['pinned'])
            self.assertEqual(repaired.data['activeProject'], projects[0]['id'])
            self.assertEqual(Store(Path(temp)).data['projects'], projects)

    def test_profile_migration_remaps_stored_paths_through_parent_alias(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            actual = root/'actual'; actual.mkdir()
            alias = root/'alias'
            try:
                alias.symlink_to(actual, target_is_directory=True)
            except OSError as error:
                self.skipTest(f'Directory symlinks unavailable: {error}')
            previous, target = alias/'old', alias/'new'
            workspace = previous/'workspace'; workspace.mkdir(parents=True)
            (previous/'pi/sessions').mkdir(parents=True)
            settings = {'workspace':str(workspace), 'agent':{'agentDir':str(previous/'pi')},
                'activeProject':'old-id', 'projects':[{'id':'old-id','path':str(workspace)}]}
            (previous/'settings.json').write_text(json.dumps(settings))
            session_file = previous/'pi/sessions/one.jsonl'
            session_file.write_text(json.dumps({'type':'session','cwd':str(workspace)})+'\n')
            (previous/'sessions.json').write_text(json.dumps([{'file':str(session_file),'workspace':str(workspace)}]))

            migrate_profile(previous, target)

            data = json.loads((target/'settings.json').read_text())
            expected_workspace = str((target/'workspace').resolve())
            expected_id = hashlib.sha256(os.path.normcase(expected_workspace).encode()).hexdigest()[:16]
            self.assertEqual(data['workspace'], expected_workspace)
            self.assertEqual(data['agent']['agentDir'], str((target/'pi').resolve()))
            self.assertEqual(data['activeProject'], expected_id)
            self.assertEqual(data['projects'], [{'id':expected_id,'path':expected_workspace}])
            self.assertEqual(json.loads((target/'sessions.json').read_text()),
                [{'file':str((target/'pi/sessions/one.jsonl').resolve()),'workspace':expected_workspace}])
            self.assertEqual(json.loads((target/'pi/sessions/one.jsonl').read_text())['cwd'], expected_workspace)
            self.assertEqual(json.loads((previous/'settings.json').read_text()), settings)

    def test_platform_data_locations(self):
        home = Path("/users/example")
        for system in ('win32', 'darwin', 'linux'):
            self.assertEqual(data_directory(system, {}, home), home / '.umeko/desktop')
        self.assertEqual(legacy_data_directory("darwin", {}, home), home / "Library/Application Support/Umeko")
        self.assertEqual(legacy_data_directory("linux", {}, home), home / ".local/share/umeko")
        self.assertEqual(legacy_data_directory("linux", {"XDG_DATA_HOME": "/custom"}, home), Path("/custom/umeko"))
        self.assertEqual(legacy_data_directory("win32", {"LOCALAPPDATA": "/local"}, home), Path("/local/Umeko"))

    def test_fcitx_uses_only_compatible_bundled_plugins_and_preserves_overrides(self):
        with tempfile.TemporaryDirectory() as temp:
            plugins = Path(temp)
            (plugins / "libibusplatforminputcontextplugin.so").touch()
            env = {"QT_IM_MODULE": "fcitx", "XMODIFIERS": "@im=fcitx"}
            configure_input_method("linux", env, plugins)
            self.assertEqual(env["QT_IM_MODULE"], "fcitx")
            (plugins / "libfcitx5platforminputcontextplugin.so").touch()
            env = {"XMODIFIERS": "@im=fcitx"}
            configure_input_method("linux", env, plugins)
            self.assertEqual(env["QT_IM_MODULE"], "fcitx")
            for module in ("ibus", "", "wayland"):
                env = {"QT_IM_MODULE": "fcitx", "UMEKO_QT_IM_MODULE": module}
                configure_input_method("linux", env, plugins)
                self.assertEqual(env["QT_IM_MODULE"], module)
            env = {"WAYLAND_DISPLAY": "wayland-0"}
            configure_input_method("linux", env, plugins)
            self.assertNotIn("QT_IM_MODULE", env)
            env = {"QT_IM_MODULE": "other"}
            configure_input_method("linux", env, plugins)
            self.assertEqual(env["QT_IM_MODULE"], "other")

    def test_keyring_reuses_field_account_and_never_serializes_secret(self):
        class Backend:
            priority = 1
            def __init__(self): self.values = {}
            def set_password(self, service, account, secret): self.values[(service, account)] = secret
            def get_password(self, service, account): return self.values.get((service, account))
        Backend.__module__ = "keyring.backends.SecretService"
        backend = Backend()
        with patch.dict("sys.modules", {"keyring": types.SimpleNamespace(get_keyring=lambda: backend)}):
            first = keyring_protect("first-secret", account="fixture:provider")
            second = keyring_protect("second-secret", account="fixture:provider")
            self.assertEqual(first, second)
            self.assertNotIn("secret", second)
            self.assertEqual(keyring_protect(second, True), "second-secret")
            self.assertEqual(len(backend.values), 1)
            with self.assertRaises(RuntimeError): keyring_protect("copied-windows-blob", True)
            with self.assertRaises(RuntimeError): keyring_protect("keyring:missing", True)
            Backend.__module__ = "keyrings.alt.file"
            with self.assertRaises(RuntimeError): keyring_protect("secret", account="fixture")

    def test_qml_gc_defaults_to_non_incremental_and_preserves_overrides(self):
        env = {}
        configure_qml_gc(env)
        self.assertEqual(env["QV4_GC_TIMELIMIT"], "0")
        custom = {"QV4_GC_TIMELIMIT": "5"}
        configure_qml_gc(custom)
        self.assertEqual(custom["QV4_GC_TIMELIMIT"], "5")
