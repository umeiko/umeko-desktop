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
            if sys.platform != 'win32':
                raise
            # Windows often restricts symlinks but permits directory junctions.
            import _winapi
            outside = self.base / 'external'
            outside.mkdir()
            _winapi.CreateJunction(str(outside), str(link))
        with self.assertRaisesRegex(PluginError, '符号链接|链接|重解析'):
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

    def preview(self):
        with patch('app.git_install.clone_git_source', side_effect=self.clone_fixture(self.fixture)):
            token = self.manager.inspectGitPlugin('https://example.invalid/org/repo.git')
            self.wait(lambda: token in self.manager._git_previews)
        return token

    def test_changed_code_after_preview_never_installs(self):
        token = self.preview()
        target = Path(self.manager._git_previews[token]['target'])
        (target / 'extra.py').write_text('raise RuntimeError')
        self.assertTrue(self.manager.confirmGitPlugin(token))
        self.wait(lambda: not self.manager.busy)
        self.assertNotIn('git-fixture', self.manager.entries)
        self.assertIn('变化', self.manager.status)

    def test_replacement_stops_worker_before_install(self):
        from PySide6.QtCore import QProcess
        self.manager.entries['git-fixture'] = {'builtin': False}
        token = self.preview()
        worker = self.manager.process()
        worker.start(sys.executable, ['-c', 'import sys; sys.stdin.read()'])
        self.assertTrue(worker.waitForStarted())
        self.manager.workers['git-fixture'] = {'process': worker, 'pending': set()}
        with patch.object(self.manager, 'manage', return_value='request') as start:
            self.assertTrue(self.manager.confirmGitPlugin(token))
            self.assertEqual(worker.state(), QProcess.NotRunning)
            self.assertTrue(start.called)

    def test_inspection_dispatch_refused(self):
        events = []
        self.manager.gitPluginFinished.connect(lambda *args: events.append(args))
        with patch.object(self.manager, 'manage', return_value='') as manage, \
                patch('app.git_install.clone_git_source', side_effect=self.clone_fixture(self.fixture)):
            token = self.manager.inspectGitPlugin('https://example.invalid/org/repo.git')
            self.wait(lambda: manage.called)
        self.assertNotIn(token, self.manager._git_jobs)
        self.assertFalse((self.manager._git_staging_root / token).exists())
        self.assertEqual(events[0][:2], (token, False))

    def test_cancel_inspection_reaps_before_next_operation(self):
        from PySide6.QtCore import QProcess
        process = self.manager.process()
        events = []
        self.manager.managed.connect(lambda *args: events.append(args))
        with patch.object(self.manager, 'process', return_value=process), \
                patch.object(self.manager, 'command', return_value=(sys.executable, ['-c', 'import time; time.sleep(10)'])), \
                patch('app.git_install.clone_git_source', side_effect=self.clone_fixture(self.fixture)):
            token = self.manager.inspectGitPlugin('https://example.invalid/org/repo.git')
            self.wait(lambda: process.state() == QProcess.Running)
            try:
                self.assertTrue(self.manager.cancelGitPlugin(token))
                self.assertEqual(process.state(), QProcess.NotRunning)
            finally:
                if process.state() != QProcess.NotRunning:
                    process.kill()
                    process.waitForFinished()
        self.assertFalse(events)
        self.assertFalse(self.manager.busy)
        self.preview()
        self.assertEqual(len(events), 1)

    def test_qt_shutdown_during_clone_does_not_escape_thread(self):
        errors = []
        with patch('app.git_install.clone_git_source', side_effect=self.clone_fixture(self.fixture)), \
                patch('app.desktop_plugins.QTimer.singleShot', side_effect=RuntimeError('deleted')), \
                patch('threading.excepthook', side_effect=errors.append):
            token = self.manager.inspectGitPlugin('https://example.invalid/org/repo.git')
            thread = self.manager._git_jobs[token]['thread']
            thread.join(3)
            self.assertFalse(thread.is_alive())
        self.assertFalse(errors)
        self.assertFalse((self.manager._git_staging_root / token).exists())

    def test_close_reaps_management(self):
        from PySide6.QtCore import QProcess
        process = self.manager.process()
        with patch.object(self.manager, 'process', return_value=process), \
                patch.object(self.manager, 'command', return_value=(sys.executable, ['-c', 'import time; time.sleep(10)'])):
            self.manager.manage({}, self.fail)
            self.assertTrue(process.waitForStarted())
            self.manager.close()
            try:
                self.assertEqual(process.state(), QProcess.NotRunning)
            finally:
                if process.state() != QProcess.NotRunning:
                    process.kill()
                    process.waitForFinished()

    def test_retiring_worker_error_releases_reference(self):
        from PySide6.QtCore import QProcess
        p = self.manager.process()
        p.start(sys.executable, ['-c', 'import sys; sys.stdin.read()'])
        self.assertTrue(p.waitForStarted())
        self.manager.workers['git-fixture'] = {'process': p, 'pending': set()}
        self.manager.stop('git-fixture')
        p.errorOccurred.emit(QProcess.Crashed)
        self.assertNotIn(p, self.manager._retiring_workers)
        p.waitForFinished(2000)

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
