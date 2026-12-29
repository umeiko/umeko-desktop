"""Cleanup runs in a background worker only after a packaged application's startup."""
import json
import platform
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QProcess, QStandardPaths
from PySide6.QtTest import QTest
from app.update import start_update_cleanup

APP = QCoreApplication.instance() or QCoreApplication([])


class StartupCleanupTests(unittest.TestCase):
    def wait(self, process):
        for _ in range(500):
            QTest.qWait(10)
            if process not in getattr(APP, '_update_cleanup_workers', []): return
        self.fail('cleanup worker did not exit')

    def test_source_start_does_not_clean(self):
        with patch('app.update.sys.frozen', False, create=True):
            self.assertIsNone(start_update_cleanup(Path('.'), Path('.')))

    def test_msi_start_leaves_portable_downloads_and_backups_alone(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'umeko-msi.txt').write_text('Managed by Windows Installer')
            with patch('app.update.sys.frozen', True, create=True), \
                    patch('app.update.sys.platform', 'win32'), \
                    patch('app.update.sys.executable', str(root / 'Umeko.exe')), \
                    patch('app.update.QStandardPaths.writableLocation') as location:
                self.assertIsNone(start_update_cleanup(root, root / 'profile'))
                location.assert_not_called()

    def _run_cleanup_case(self, settings_payload):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            install, profile, cache = base / 'Umeko', base / 'profile', base / 'cache'
            downloads = base / 'downloads' / 'Umeko'
            backup = base / 'Umeko.previous-12345678-1234-1234-1234-123456789abc'
            for directory in (install, profile, cache, downloads, backup): directory.mkdir(parents=True)
            metadata = dict(version='1.2.3', system=platform.system(), architecture=platform.machine())
            executable = Path('Contents/MacOS/Umeko') if sys.platform == 'darwin' else Path('Umeko.exe')
            for directory in (install, backup):
                (directory / 'build-info.json').write_text(json.dumps(metadata))
                (directory / executable).parent.mkdir(parents=True, exist_ok=True)
                (directory / executable).write_text('program')
            settings_text = json.dumps(settings_payload) if isinstance(settings_payload, dict) else settings_payload
            (profile / 'settings.json').write_text(settings_text, encoding='utf-8')
            target = {'win32': 'windows', 'darwin': 'macos', 'linux': 'linux'}[sys.platform]
            architecture = 'arm64' if platform.machine().lower() in ('arm64', 'aarch64') else 'x64'
            package = downloads / f'Umeko-1.2.3-{target}-{architecture}-123abcd.zip'
            package.write_text('download')
            runtime = install / 'runtime'; runtime.mkdir()
            source = Path(__file__).resolve().parents[1] / 'runtime'
            for name in ('update-engine.mjs', 'update-cleanup.mjs'): shutil.copyfile(source / name, runtime / name)
            resources = install
            if sys.platform != 'win32':
                # Exercise the same resolved-executable/aliased-resource boundary
                # that Windows temporary 8.3 paths expose on native runners.
                resources = base / 'install-alias'
                resources.symlink_to(install, target_is_directory=True)
            locations = {QStandardPaths.CacheLocation: str(cache), QStandardPaths.DownloadLocation: str(base / 'downloads')}
            with patch('app.update.sys.frozen', True, create=True), \
                    patch('app.update.sys.executable', str(install / executable)), \
                    patch('app.update.QStandardPaths.writableLocation', side_effect=locations.__getitem__), \
                    patch('app.update.node_executable', return_value=shutil.which('node')):
                worker = start_update_cleanup(resources, profile)
                self.assertIsNotNone(worker)
                self.wait(worker)
            log = cache / 'update-cleanup.log'
            diagnostic = log.read_text(encoding='utf-8', errors='replace') if log.exists() else 'No cleanup worker log'
            self.assertFalse(backup.exists(), diagnostic)
            self.assertEqual((profile / 'settings.json').read_text(encoding='utf-8'), settings_text)
            self.assertTrue((install / executable).exists())
            self.assertFalse(list(cache.glob('cleanup-*.json')))
            return package.exists(), diagnostic

    def test_packaged_start_deletes_download_by_default_and_respects_false_preference(self):
        # Default (missing key) and explicit True both delete the downloaded installer archive
        for payload in ({'update': {'channel': 'release'}}, {'update': {'deletePackageAfterInstall': True}}):
            with self.subTest(payload=payload):
                exists, diagnostic = self._run_cleanup_case(payload)
                self.assertFalse(exists, diagnostic)
        # Explicit False retains the downloaded installer archive
        exists, diagnostic = self._run_cleanup_case({'update': {'deletePackageAfterInstall': False}})
        self.assertTrue(exists, diagnostic)

    def test_missing_runtime_is_logged_without_a_startup_exception(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            with patch('app.update.sys.frozen', True, create=True), self.assertLogs(level='ERROR'):
                self.assertIsNone(start_update_cleanup(base, base / 'profile'))


if __name__ == '__main__': unittest.main()
