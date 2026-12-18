"""Inert directory inspection and staged Git plugin install coverage."""
import json
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'plugin-runtime'))
from umeko_plugin_sdk import PluginError
from umeko_plugin_sdk.packages import install_directory, inspect_directory

try:
    from PySide6.QtCore import QCoreApplication
    from tests.test_desktop_plugins import Host
    from app.desktop_plugins import DesktopPlugins
    from app.git_install import GitInstallCancelled
except ImportError:  # dependency-free package tests still run without Qt
    QCoreApplication = Host = DesktopPlugins = GitInstallCancelled = None


class GitPluginDirectoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='umeko-git-plugin-test-')
        self.base = Path(self.temp.name)
        self.source = self.base / 'source'
        shutil.copytree(ROOT / 'umeko-plugins' / 'file-tree', self.source)

    def tearDown(self):
        self.temp.cleanup()

    def test_inspection_is_inert_and_install_is_atomic(self):
        manifest = inspect_directory(self.source)
        self.assertEqual(manifest['id'], 'file-tree')
        destination = self.base / 'packages'
        result = install_directory(self.source, destination)
        self.assertEqual(result['manifest']['id'], 'file-tree')
        self.assertTrue((destination / 'file-tree' / manifest['version'] / 'manifest.json').is_file())
        self.assertFalse(any(p.name.startswith('.staging-') for p in destination.rglob('*')))

    def test_builtin_id_is_rejected_before_copy(self):
        destination = self.base / 'packages'
        with self.assertRaisesRegex(PluginError, '内置'):
            install_directory(self.source, destination, ['file-tree'])
        self.assertFalse((destination / 'file-tree').exists())

    def test_symlink_is_rejected_before_manifest_validation(self):
        link = self.source / 'linked.py'
        try:
            link.symlink_to(self.source / 'entry.py')
        except (OSError, NotImplementedError):
            self.skipTest('symlink creation is unavailable on this runner')
        with self.assertRaisesRegex(PluginError, '符号链接'):
            inspect_directory(self.source)

    def test_invalid_manifest_is_rejected(self):
        manifest_path = self.source / 'manifest.json'
        value = json.loads(manifest_path.read_text(encoding='utf-8'))
        value['id'] = 'Builtin'
        manifest_path.write_text(json.dumps(value), encoding='utf-8')
        with self.assertRaises(PluginError):
            inspect_directory(self.source)

    def test_expected_metadata_is_checked_before_replace(self):
        manifest = inspect_directory(self.source)
        destination = self.base / 'packages'
        install_directory(self.source, destination)
        changed = json.loads((self.source / 'manifest.json').read_text(encoding='utf-8'))
        changed['name'] = 'changed after preview'
        (self.source / 'manifest.json').write_text(json.dumps(changed), encoding='utf-8')
        with self.assertRaisesRegex(PluginError, '确认前发生变化'):
            install_directory(self.source, destination,
                              expected={k: manifest.get(k) for k in ('id','version','name','permissions')},
                              replace=True)
        self.assertEqual(json.loads((destination / manifest['id'] / manifest['version'] / 'manifest.json').read_text())['name'], manifest['name'])


@unittest.skipIf(DesktopPlugins is None, 'PySide6 is not installed')
class DesktopPluginsGitFlowTests(unittest.TestCase):
    """Exercise the actual DesktopPlugins two-step staging contract."""

    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='umeko-git-plugin-flow-')
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.host = Host(self.base)
        self.fixture = self.base / 'fixture'
        shutil.copytree(ROOT / 'umeko-plugins' / 'file-tree', self.fixture)
        manifest_path = self.fixture / 'manifest.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        manifest['id'] = 'git-fixture'
        manifest['name'] = 'Git fixture'
        manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
        self.manager = DesktopPlugins(self.host)
        self.addCleanup(self.manager.close)

    def wait(self, predicate, timeout=8):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(.01)
        self.fail('Git plugin operation timed out: ' + self.manager.status)

    def clone_fixture(self, source, commit='0123456789abcdef0123456789abcdef01234567'):
        def clone(parsed, *, parent, cancel, progress=None, **_):
            if cancel.is_set():
                raise GitInstallCancelled('cancelled')
            target = Path(parent) / 'checkout'
            shutil.copytree(source, target)
            if progress:
                progress('已获取 Git 内容')
            return Path(parent), target, commit, 'https://example.invalid/org/repo.git'
        return clone

    def test_inspect_then_reject_never_installs_and_deletes_staging(self):
        with patch('app.git_install.clone_git_source', side_effect=self.clone_fixture(self.fixture)):
            token = self.manager.inspectGitPlugin('https://example.invalid/org/repo.git#main')
            self.wait(lambda: self.manager.gitPreview.get('token') == token)
            self.assertEqual(self.manager.gitPreview['id'], 'git-fixture')
            self.assertTrue(self.manager.cancelGitPlugin(token))
            self.wait(lambda: not self.manager.busy)
        self.assertNotIn('git-fixture', self.manager.entries)
        self.assertEqual(list((self.manager.root / 'git-staging').iterdir()), [])

    def test_inspect_then_confirm_installs_disabled_and_cleans_staging(self):
        with patch('app.git_install.clone_git_source', side_effect=self.clone_fixture(self.fixture)):
            token = self.manager.inspectGitPlugin('https://example.invalid/org/repo.git#main:widgets')
            self.wait(lambda: self.manager.gitPreview.get('token') == token)
            self.assertTrue(self.manager.confirmGitPlugin(token))
            self.wait(lambda: not self.manager.busy and 'git-fixture' in self.manager.entries)
        self.assertFalse(self.manager.enabled('git-fixture'))
        self.assertTrue((self.manager.root / 'packages' / 'git-fixture').is_dir())
        self.assertEqual(list((self.manager.root / 'git-staging').iterdir()), [])

    def test_startup_cleans_orphan_staging(self):
        staging = self.host.store.directory / 'desktop-plugins' / 'git-staging' / 'orphan'
        staging.mkdir(parents=True)
        (staging / 'leftover').write_text('orphan', encoding='utf-8')
        self.manager.close()
        restarted = DesktopPlugins(self.host)
        try:
            self.assertEqual(list((restarted.root / 'git-staging').iterdir()), [])
        finally:
            restarted.close()

    def test_cancel_inflight_clone_removes_staging(self):
        started = threading.Event()

        def delayed(parsed, *, parent, cancel, **_):
            started.set()
            while not cancel.is_set():
                time.sleep(.01)
            raise GitInstallCancelled('cancelled')

        with patch('app.git_install.clone_git_source', side_effect=delayed):
            token = self.manager.inspectGitPlugin('https://example.invalid/org/repo.git#main')
            self.assertTrue(started.wait(2))
            self.assertTrue(self.manager.cancelGitPlugin(token))
            self.wait(lambda: not self.manager.busy)
        self.assertEqual(list((self.manager.root / 'git-staging').iterdir()), [])

    def test_inert_inspection_failure_cleans_staging(self):
        bad = self.base / 'bad'
        bad.mkdir()
        with patch('app.git_install.clone_git_source', side_effect=self.clone_fixture(bad)):
            token = self.manager.inspectGitPlugin('https://example.invalid/org/repo.git#main')
            self.wait(lambda: not self.manager.busy and not self.manager.gitPreview)
        self.assertNotIn('git-fixture', self.manager.entries)
        self.assertEqual(list((self.manager.root / 'git-staging').iterdir()), [])


if __name__ == '__main__':
    unittest.main()
