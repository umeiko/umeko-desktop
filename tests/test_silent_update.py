"""Tests for Issue #532: silent background update downloads, auto-delete default, and 1-click restart."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QObject, Signal
from app.app_about import AppAbout
from app.pi_sessions import SessionState
from app.storage import Store

APP = QCoreApplication.instance() or QCoreApplication([])


class FakeHost(QObject):
    jobDone = Signal(str, object)
    toast = Signal(str)

    def __init__(self, directory: Path):
        super().__init__()
        self.root = directory
        self._closing = False
        self.store = Store(directory)
        self.language = "zh"
        self.running = False
        self.busy = False
        self.runningCount = 0
        self._kernel_busy = False
        self._management_jobs = set()
        self._pool = SimpleNamespace(records={})
        self.jobs = []
        self.toasts = []
        self.toast.connect(self.toasts.append)

    def _job(self, name, work):
        self.jobs.append((name, work))


def make_release(version="v99.0.0", name="Umeko-99.0.0-windows-x64-abcdef1.zip", sha="a" * 64):
    return {
        "state": "available",
        "version": version,
        "message": f"发现新版本 {version}",
        "url": f"https://github.com/umeiko/umeko-desktop/releases/tag/{version}",
        "notes": f"Notes for {version}",
        "asset": {
            "name": name,
            "url": f"https://github.com/umeiko/umeko-desktop/releases/download/{version}/{name}",
            "sha256": sha,
            "size": 123456,
        },
    }


class UpdateSettingsDefaultsTests(unittest.TestCase):
    def test_fresh_profile_defaults_to_auto_download_and_delete_package(self):
        with tempfile.TemporaryDirectory() as temp:
            store = Store(Path(temp))
            self.assertTrue(store.data["update"]["autoDownload"])
            self.assertTrue(store.data["update"]["deletePackageAfterInstall"])
            self.assertEqual(store.data["update"]["deletePackageDefaultVersion"], 1)
            saved = json.loads((Path(temp) / "settings.json").read_text(encoding="utf-8"))
            self.assertTrue(saved["update"]["autoDownload"])
            self.assertTrue(saved["update"]["deletePackageAfterInstall"])
            self.assertEqual(saved["update"]["deletePackageDefaultVersion"], 1)

    def test_legacy_profile_missing_keys_inherits_true_defaults(self):
        with tempfile.TemporaryDirectory() as temp:
            settings_path = Path(temp) / "settings.json"
            settings_path.write_text(
                json.dumps({"update": {"channel": "release", "customUrl": ""}}),
                encoding="utf-8",
            )
            store = Store(Path(temp))
            self.assertTrue(store.data["update"]["autoDownload"])
            self.assertTrue(store.data["update"]["deletePackageAfterInstall"])
            self.assertEqual(store.data["update"]["deletePackageDefaultVersion"], 1)

    def test_pre_532_profile_with_legacy_false_migrates_once_to_true_and_persists(self):
        with tempfile.TemporaryDirectory() as temp:
            settings_path = Path(temp) / "settings.json"
            # Pre-#532 profiles had deletePackageAfterInstall=False written by old DEFAULTS without version stamp.
            settings_path.write_text(
                json.dumps({
                    "update": {
                        "channel": "release",
                        "customUrl": "",
                        "deletePackageAfterInstall": False,
                    }
                }),
                encoding="utf-8",
            )
            store = Store(Path(temp))
            self.assertTrue(store.data["update"]["autoDownload"])
            self.assertTrue(store.data["update"]["deletePackageAfterInstall"])
            self.assertEqual(store.data["update"]["deletePackageDefaultVersion"], 1)
            # Persisted immediately so startup cleanup sees the migrated default.
            disk = json.loads(settings_path.read_text(encoding="utf-8"))
            self.assertTrue(disk["update"]["deletePackageAfterInstall"])
            self.assertEqual(disk["update"]["deletePackageDefaultVersion"], 1)

    def test_explicit_false_preferences_are_preserved_across_reload(self):
        with tempfile.TemporaryDirectory() as temp:
            settings_path = Path(temp) / "settings.json"
            settings_path.write_text(
                json.dumps({
                    "update": {
                        "channel": "release",
                        "customUrl": "",
                        "autoDownload": False,
                        "deletePackageAfterInstall": False,
                        "deletePackageDefaultVersion": 1,
                    }
                }),
                encoding="utf-8",
            )
            store = Store(Path(temp))
            self.assertFalse(store.data["update"]["autoDownload"])
            self.assertFalse(store.data["update"]["deletePackageAfterInstall"])
            self.assertEqual(store.data["update"]["deletePackageDefaultVersion"], 1)
            store.save()
            reloaded = Store(Path(temp))
            self.assertFalse(reloaded.data["update"]["autoDownload"])
            self.assertFalse(reloaded.data["update"]["deletePackageAfterInstall"])

    def test_pre_532_migration_preserves_explicit_auto_download_false(self):
        with tempfile.TemporaryDirectory() as temp:
            settings_path = Path(temp) / "settings.json"
            settings_path.write_text(
                json.dumps({"update": {"autoDownload": False, "deletePackageAfterInstall": False}}),
                encoding="utf-8",
            )
            store = Store(Path(temp))
            self.assertFalse(store.data["update"]["autoDownload"])
            self.assertTrue(store.data["update"]["deletePackageAfterInstall"])
            self.assertEqual(store.data["update"]["deletePackageDefaultVersion"], 1)

    def test_non_boolean_update_flags_normalize_to_defaults(self):
        with tempfile.TemporaryDirectory() as temp:
            settings_path = Path(temp) / "settings.json"
            settings_path.write_text(
                json.dumps({"update": {"autoDownload": "nope", "deletePackageAfterInstall": None}}),
                encoding="utf-8",
            )
            store = Store(Path(temp))
            self.assertTrue(store.data["update"]["autoDownload"])
            self.assertTrue(store.data["update"]["deletePackageAfterInstall"])


class SilentBackgroundUpdateTests(unittest.TestCase):
    def test_task_started_during_idle_restart_requires_confirmation(self):
        for confirmed in (False, True):
            with self.subTest(confirmed=confirmed), tempfile.TemporaryDirectory() as temp:
                host = FakeHost(Path(temp))
                host.appAbout = about = AppAbout(host)
                host.hideForUpdate = Mock()
                host.persist_shutdown_recovery = Mock()
                about._release = make_release()
                about._download = dict(state='ready', path='update.zip', sha256='a' * 64)
                prompt = Mock()
                about.confirmationRequired.connect(prompt)
                updater = about.updater
                with (patch.object(sys, 'frozen', True, create=True),
                      patch('app.update.is_msi_install', return_value=False),
                      patch('app.update.QStandardPaths.writableLocation', return_value=temp),
                      patch.object(updater, 'run')):
                    if confirmed:
                        about.installUpdate(True)
                    else:
                        self.assertTrue(about.restartToUpdate())
                host.busy = True
                updater.publish(state='starting', busy=True)
                updater.timer = Mock()
                updater._installer = child = Mock(pid=42)
                child.poll.return_value = None
                updater._ready_since = 0
                updater.deadline = float('inf')
                updater.job_file = Path(temp) / 'job'
                Path(temp, 'job.ready').write_text('{"pid":42}')
                with (patch('app.update._installer_alive', return_value=True),
                      patch('app.update.detach_subprocess'),
                      patch('app.task_recovery.close_controller_with_reason') as close,
                      patch('app.update.QGuiApplication.instance') as app):
                    updater.wait_ready()
                    self.assertEqual(close.called, confirmed)
                    self.assertEqual(app.return_value.quit.called, confirmed)
                self.assertEqual(host.hideForUpdate.called, confirmed)
                self.assertEqual(host.persist_shutdown_recovery.called, confirmed)
                self.assertEqual(Path(temp, 'job.commit').exists(), confirmed)
                self.assertEqual(Path(temp, 'job.cancel').exists(), not confirmed)
                child.terminate.assert_not_called()
                self.assertEqual(prompt.call_count, int(not confirmed))
                self.assertFalse(host.toasts)
                if not confirmed:
                    self.assertFalse(about.busy)

    def test_migration_owns_confirmation_even_when_tasks_start_after_update_click(self):
        for abort in (False, True):
            with self.subTest(abort=abort), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                host = FakeHost(root / 'profile')
                host.appAbout = about = AppAbout(host)
                host.hideForUpdate = Mock()
                host.persist_shutdown_recovery = Mock()
                prompt = Mock()
                about.confirmationRequired.connect(prompt)
                about._download = dict(state='preparing')
                updater = about.updater
                from app.pi_runtime import node_executable
                host.root = Path(__file__).resolve().parents[1]
                archive = root / 'update.zip'
                archive.touch()
                with (patch('app.update.node_executable', return_value=node_executable()),
                      patch.object(sys, 'frozen', True, create=True),
                      patch.object(sys, 'platform', 'win32'),
                      patch('app.update.is_msi_install', return_value=False),
                      patch('app.update.QStandardPaths.writableLocation', return_value=temp)):
                    self.assertTrue(updater.prestage(make_release(), dict(path=str(archive), sha256='a' * 64)))
                    self.assertTrue(updater.process.waitForStarted())
                with (patch('app.update.subprocess.Popen') as spawn,
                      patch('app.update.tempfile.mkdtemp', return_value=temp),
                      patch('app.data_location.validate_destination')):
                    spawn.return_value.poll.return_value = None
                    self.assertTrue(updater.migrate(root / 'destination'))
                self.assertTrue(about.busy)
                self.assertEqual(about._download['state'], 'ready')
                self.assertFalse(about.restartToUpdate())
                updater.install({}, {}, confirmed=False)
                host.busy = True
                if abort:
                    spawn.return_value.poll.return_value = 1
                    updater.wait_ready()
                    self.assertFalse(about.busy)
                else:
                    updater._ready_since = 0
                    (root / 'job.json.ready').write_text('{"pid":42}')
                    with (patch('app.update._installer_alive', return_value=True),
                          patch('app.update.detach_subprocess'),
                          patch('app.task_recovery.close_controller_with_reason') as close,
                          patch('app.update.QGuiApplication.instance')):
                        updater.wait_ready()
                        close.assert_called_once()
                    self.assertTrue((root / 'job.json.commit').exists())
                    self.assertFalse((root / 'job.json.cancel').exists())
                prompt.assert_not_called()

    def test_migration_cancels_silent_copy_or_preflight(self):
        from PySide6.QtCore import QProcess
        from PySide6.QtTest import QTest
        for stage in ('process', '_probe'):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                host = FakeHost(root / 'profile')
                host.root = root / 'app'
                about = AppAbout(host)
                about._download = dict(state='preparing')
                updater = about.updater
                updater._silent = True
                updater.job_file = root / 'cache' / 'job.json'

                cache = updater.job_file.parent
                runtime = cache / 'installer-runtime'
                runtime.mkdir(parents=True)
                updater.job_file.write_text('{}')
                ready = runtime / 'ready'
                worker = """import os, time
from pathlib import Path
with open('held', 'w'):
    Path('pid').write_text(str(os.getpid()))
    Path('ready').touch()
    time.sleep(15)
"""
                parent = """import subprocess, sys
subprocess.run([sys.executable, '-c', sys.argv[1]],
               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
"""

                class SlowChild(QProcess):
                    def start(self, program, args):
                        self.setWorkingDirectory(str(runtime))
                        super().start(sys.executable, ['-c', parent, worker] if stage == '_probe'
                                      else ['-c', worker])

                with (patch('app.update.manage_qprocess', side_effect=lambda p: p),
                      patch('app.update.QProcess', SlowChild)):
                    if stage == 'process':
                        updater.run('prepare')
                    else:
                        updater._preflight_installer()
                child = getattr(updater, stage)
                self.assertTrue(child.waitForStarted())
                deadline = time.monotonic() + 5
                while not ready.exists() and time.monotonic() < deadline:
                    QTest.qWait(10)
                self.assertTrue(ready.exists())
                pids = {child.processId(), int((runtime / 'pid').read_text())}
                self.assertEqual(len(pids), 2 if stage == '_probe' else 1)
                if os.name == 'nt':
                    import _winapi
                    handles = [_winapi.OpenProcess(0x100000, False, pid) for pid in pids]
                    for handle in handles:
                        self.addCleanup(_winapi.CloseHandle, handle)
                with (patch.object(updater, 'launch_installer', return_value=True),
                      patch('app.update.tempfile.mkdtemp', return_value=temp),
                      patch('app.data_location.validate_destination')):
                    self.assertTrue(updater.migrate(root / 'destination'))
                self.assertIsNone(getattr(updater, stage))
                self.assertFalse(updater._silent)
                deadline = time.monotonic() + 5
                while cache.exists() and time.monotonic() < deadline:
                    QTest.qWait(10)
                self.assertFalse(cache.exists())
                if os.name == 'nt':
                    for handle in handles:
                        self.assertEqual(_winapi.WaitForSingleObject(handle, 0), 0)
                else:
                    for pid in pids:
                        with self.assertRaises(ProcessLookupError):
                            os.kill(pid, 0)
                self.assertEqual(about._download['state'], 'ready')
                self.assertEqual(updater.job['operation'], 'data-migration')


    def test_msi_checks_for_updates_but_never_downloads_the_portable_zip(self):
        with tempfile.TemporaryDirectory() as temp, patch('app.app_about.is_msi_install', return_value=True):
            host = FakeHost(Path(temp))
            about = AppAbout(host)
            about.checkUpdates()
            release = make_release()
            host.jobDone.emit('app-update-check', {'ok': True, 'value': release})
            self.assertTrue(about.msiManaged)
            self.assertEqual(about.release['state'], 'available')
            self.assertIn('asset', release)
            self.assertNotIn('asset', about.release)
            with patch.object(about, 'openReleases') as show:
                about.downloadUpdate()
                show.assert_called_once()
            self.assertEqual([name for name, _ in host.jobs], ['app-update-check'])
            self.assertTrue(host.store.data['update']['autoDownload'])
            self.assertFalse(about.restartToUpdate())

    def test_release_discovery_auto_downloads_silently_and_toasts_when_ready(self):
        with tempfile.TemporaryDirectory() as temp:
            host = FakeHost(Path(temp))
            about = AppAbout(host)
            self.assertTrue(about.autoDownload)
            self.assertTrue(about.deletePackageAfterInstall)

            about.checkUpdates()
            self.assertEqual([name for name, _ in host.jobs], ["app-update-check"])
            release = make_release()
            host.jobDone.emit("app-update-check", {"ok": True, "value": release})

            # Background download automatically starts without toast spam or modal interruption.
            self.assertEqual([name for name, _ in host.jobs], ["app-update-check", "app-update-download"])
            self.assertEqual(about.download["state"], "downloading")
            self.assertTrue(about.download.get("background"))
            self.assertEqual(host.toasts, [])

            archive_path = str(Path(temp) / release["asset"]["name"])
            host.jobDone.emit("app-update-download", {"ok": True, "value": archive_path})
            self.assertEqual(about.download["state"], "ready")
            self.assertEqual(about.download["path"], archive_path)
            self.assertEqual(host.toasts, ["新版本 v99.0.0 已就绪，重启即可更新"])

            # A subsequent check returning the same release must not re-download or re-toast.
            host.toasts.clear()
            about.checkUpdates()
            host.jobDone.emit("app-update-check", {"ok": True, "value": release})
            self.assertEqual(len(host.jobs), 3)  # check, download, check (no 2nd download)
            self.assertEqual(host.toasts, [])

            # A newer release replaces the previous state and starts downloading automatically.
            newer = make_release("v99.1.0", "Umeko-99.1.0-windows-x64-1234567.zip", "b" * 64)
            about.checkUpdates()
            host.jobDone.emit("app-update-check", {"ok": True, "value": newer})
            self.assertEqual(host.jobs[-1][0], "app-update-download")
            self.assertEqual(about.download["version"], "v99.1.0")

    def test_republished_same_filename_with_new_sha256_invalidates_ready_download(self):
        with tempfile.TemporaryDirectory() as temp:
            host = FakeHost(Path(temp))
            about = AppAbout(host)
            first = make_release("v99.0.0", "Umeko-99.0.0-windows-x64.zip", "a" * 64)
            about.checkUpdates()
            host.jobDone.emit("app-update-check", {"ok": True, "value": first})
            host.jobDone.emit("app-update-download", {"ok": True, "value": str(Path(temp) / "first.zip")})
            self.assertEqual(about.download["state"], "ready")
            self.assertEqual(about.download["sha256"], "a" * 64)

            republished = make_release("v99.0.0", "Umeko-99.0.0-windows-x64.zip", "e" * 64)
            jobs_before = len(host.jobs)
            about.checkUpdates()
            host.jobDone.emit("app-update-check", {"ok": True, "value": republished})
            self.assertEqual(len(host.jobs), jobs_before + 2)  # check + new auto-download
            self.assertEqual(host.jobs[-1][0], "app-update-download")
            self.assertEqual(about.download["state"], "downloading")

    def test_configured_preview_channel_blocks_auto_download_before_lazy_init(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / "preview-channel.json").write_text(json.dumps({"channel": "preview"}), encoding="utf-8")
            host = FakeHost(Path(temp))
            about = AppAbout(host)
            self.assertIsNone(about._preview)
            about._release = make_release()
            self.assertFalse(about._maybe_auto_download())
            self.assertEqual(host.jobs, [])

    def test_auto_download_off_paused_dismissed_blocked_and_failed_guards(self):
        with tempfile.TemporaryDirectory() as temp:
            host = FakeHost(Path(temp))
            about = AppAbout(host)

            # 1. autoDownload disabled prevents auto-start; enabling starts download for available release.
            about.setAutoDownload(False)
            self.assertFalse(about.autoDownload)
            self.assertFalse(Store(Path(temp)).data["update"]["autoDownload"])
            release = make_release()
            about.checkUpdates()
            host.jobDone.emit("app-update-check", {"ok": True, "value": release})
            self.assertEqual([name for name, _ in host.jobs], ["app-update-check"])
            self.assertEqual(about.download, {})

            about.setAutoDownload(True)
            self.assertEqual([name for name, _ in host.jobs], ["app-update-check", "app-update-download"])

            # 2. User pause prevents periodic re-checks from restarting that version automatically.
            about.cancelUpdate()
            host.jobDone.emit("app-update-download", {"ok": False, "value": "paused"})
            self.assertEqual(about.download["state"], "paused")
            count_before = len(host.jobs)
            about.checkUpdates()
            host.jobDone.emit("app-update-check", {"ok": True, "value": release})
            self.assertEqual(len(host.jobs), count_before + 1)  # only the check, no auto download

            # Manual resume still works.
            about.downloadUpdate()
            self.assertEqual(host.jobs[-1][0], "app-update-download")
            host.jobDone.emit("app-update-download", {"ok": False, "value": "network down"})
            self.assertEqual(about.download["state"], "error")

        with tempfile.TemporaryDirectory() as temp:
            host = FakeHost(Path(temp))
            about = AppAbout(host)
            release = make_release("v99.2.0", "Umeko-99.2.0-windows-x64-2222222.zip", "c" * 64)
            about.checkUpdates()
            host.jobDone.emit("app-update-check", {"ok": True, "value": release})
            # Silent background failure must not spam toast and must not loop on re-check.
            host.jobDone.emit("app-update-download", {"ok": False, "value": "offline"})
            self.assertEqual(about.download["state"], "error")
            self.assertEqual(host.toasts, [])
            jobs_after_error = len(host.jobs)
            about.checkUpdates()
            host.jobDone.emit("app-update-check", {"ok": True, "value": release})
            self.assertEqual(len(host.jobs), jobs_after_error + 1)

        with tempfile.TemporaryDirectory() as temp:
            host = FakeHost(Path(temp))
            about = AppAbout(host)
            release = make_release("v99.3.0", "Umeko-99.3.0-windows-x64-3333333.zip", "d" * 64)
            # Blocked installation state prevents auto-download.
            about._installation = {"state": "blocked"}
            about.checkUpdates()
            host.jobDone.emit("app-update-check", {"ok": True, "value": release})
            self.assertEqual([name for name, _ in host.jobs], ["app-update-check"])

            # Dismissed version prevents auto-download.
            about._installation = {}
            about.dismissUpdate()
            self.assertTrue(about.notificationDismissed)
            about.checkUpdates()
            host.jobDone.emit("app-update-check", {"ok": True, "value": release})
            self.assertEqual(len(host.jobs), 2)

    def test_automatic_login_without_optional_provider_helpers(self):
        from app.provider_plugins import ProviderPlugins

        class Host(FakeHost):
            changed = Signal()

        with tempfile.TemporaryDirectory() as temp:
            host = Host(Path(temp))
            plugins = ProviderPlugins(host)
            host.store.data['providers'] = [dict(api='plugin', id='asr')]
            plugins.busy.add('asr')
            plugins._login_cancels['asr'] = object()
            plugins.leases['asr'] = 1
            for cloning in (None, SimpleNamespace()):
                with self.subTest(cloning=cloning):
                    host.voiceCloning = cloning
                    self.assertFalse(plugins.blocks_update('asr'))
            plugins.leases['asr'] += 1
            self.assertTrue(plugins.blocks_update('asr'))

    def test_partial_local_capabilities_preserve_user_work(self):
        from app.local_capabilities import LocalCapabilities

        class Assets:
            blocks_update = LocalCapabilities.blocks_update
            automatic_login_account = LocalCapabilities.automatic_login_account

        with tempfile.TemporaryDirectory() as temp:
            host = FakeHost(Path(temp))
            about = AppAbout(host)
            host._provider_plugins = SimpleNamespace()
            partial = LocalCapabilities.__new__(LocalCapabilities)
            QObject.__init__(partial, host)
            for assets in (Assets(), partial):
                with self.subTest(kind=type(assets).__name__):
                    host._local_capabilities = assets
                    self.assertFalse(assets.blocks_update())
                    self.assertFalse(about.hasActiveTasks)
                    if assets is partial:
                        self.assertEqual(assets.activeAsset, '')
                        self.assertEqual(assets.activeOperation, '')
                        assets._pending = ('job', 'ocr', 'download')
                    else:
                        assets.busy = True
                    self.assertTrue(assets.blocks_update())
                    self.assertTrue(about.hasActiveTasks)

    def test_startup_asset_scan_and_speculative_download_are_not_user_work(self):
        from app.local_capabilities import LocalCapabilities

        class Assets:
            busy = True
            migration = {}
            blocks_update = LocalCapabilities.blocks_update
            _pending_login = False
            _download_queue = {}
            _pending_automatic = False
            activeOperation = 'refresh'
            activeAsset = ''

        with tempfile.TemporaryDirectory() as temp:
            host = FakeHost(Path(temp))
            about = AppAbout(host)
            about._download = {'state': 'ready'}
            assets = host._local_capabilities = Assets()
            with patch.object(about.updater, 'install') as install:
                self.assertFalse(about.hasActiveTasks)
                assets.activeOperation = 'download'
                assets.activeAsset = 'remote-engine-linux-x64'
                assets._pending_automatic = True
                self.assertFalse(about.hasActiveTasks)
                self.assertTrue(about.restartToUpdate())
                install.assert_called_once()
                assets._download_queue = {'ocr': 'download'}
                self.assertTrue(about.hasActiveTasks)
                assets._download_queue = {}
                assets._pending_automatic = False
                for operation in ('download', 'installProvider', 'moveRoot', 'update'):
                    assets.activeOperation = operation
                    self.assertTrue(about.hasActiveTasks)
                    self.assertFalse(about.restartToUpdate())
                install.assert_called_once()

    def test_startup_deployment_and_maintenance_preserve_user_work(self):
        from app.local_capabilities import LocalCapabilities
        from app.provider_plugins import ProviderPlugins

        class Host(FakeHost):
            changed = Signal()

            def _models_busy(self, provider_id):
                return provider_id in self.model_tasks

        with tempfile.TemporaryDirectory() as temp:
            host = Host(Path(temp))
            host.model_tasks = set()
            assets = host._local_capabilities = LocalCapabilities(host)
            plugins = host._provider_plugins = ProviderPlugins(host)
            about = AppAbout(host)
            about._download = {'state': 'ready'}

            def check(blocked):
                self.assertEqual(about.hasActiveTasks, blocked)
                with patch.object(about.updater, 'install') as install:
                    self.assertEqual(about.restartToUpdate(), not blocked)
                    self.assertEqual(install.call_count, int(not blocked))

            for operation, asset in [('refresh', ''), ('checkQuoteMem', ''), ('cleanupQuoteMem', ''),
                                     ('update', 'quotemem'), ('download', 'remote-engine-linux-x64'),
                                     ('installProvider', 'speech-input')]:
                with self.subTest(operation=operation):
                    assets._pending = ('job', asset, operation)
                    assets._pending_automatic = operation != 'refresh'
                    self.assertTrue(assets.busy)
                    self.assertFalse(assets.blocks_update())
                    check(False)

            assets._pending_login = ('job', 'asr', {'capability': 'speech-input'})
            account = dict(api='plugin', pluginId='haidass-asr', pluginVersion='0.1.2')
            host.store.data['providers'] = [dict(account, id='asr'), dict(account, id='other')]
            plugins.busy.add('asr')
            plugins._login_cancels['asr'] = object()
            plugins.leases['asr'] = 1
            self.assertEqual(plugins.busyPackages, ['haidass-asr/0.1.2'])
            self.assertFalse(assets.blocks_update())
            check(False)
            for work, key in ((plugins.busy, 'other'), (host.model_tasks, 'asr')):
                work.add(key)
                check(True)
                work.remove(key)
            plugins.leases['asr'] = 2
            check(True)
            plugins.leases['asr'] = 1
            for action in ('download', 'remove'):
                assets._download_queue = {'ocr': action}
                self.assertTrue(assets.blocks_update())
                check(True)
            assets._download_queue.clear()
            assets._migration = {'state': 'waiting'}
            self.assertTrue(assets.blocks_update())
            check(True)
            assets._migration.clear()
            assets._pending_automatic = False
            self.assertTrue(assets.blocks_update())
            check(True)
            assets._pending_login = None
            plugins.busy.clear()
            plugins.leases.clear()
            assets._pending = None
            assets._migration = {'state': 'waiting-cleanup'}
            self.assertFalse(assets.busy)
            check(True)
            assets._migration.clear()
            for action in ('download', 'import', 'installProvider', 'uninstallProvider', 'deploy',
                           'update', 'remove', 'moveRoot', 'checkQuoteMem'):
                with self.subTest(manual=action):
                    assets._pending = ('job', 'speech-input', action)
                    self.assertTrue(assets.blocks_update())
                    check(True)

    def test_restart_to_update_skips_confirmation_when_idle_and_requires_confirm_when_busy(self):
        with tempfile.TemporaryDirectory() as temp:
            host = FakeHost(Path(temp))
            about = AppAbout(host)
            about._release = make_release()
            about._download = {
                "state": "ready",
                "path": str(Path(temp) / "update.zip"),
                "sha256": "a" * 64,
                "name": "update.zip",
                "version": "v99.0.0",
            }

            # Idle -> 1-click immediate install without confirmation modal.
            with patch.object(about.updater, "install") as install:
                self.assertTrue(about.restartToUpdate())
                install.assert_called_once()

            # Busy scenarios -> restartToUpdate returns False so UI shows confirmation dialog.
            busy_mutations = [
                ("running", lambda: setattr(host, "running", True), lambda: setattr(host, "running", False)),
                ("busy", lambda: setattr(host, "busy", True), lambda: setattr(host, "busy", False)),
                ("runningCount", lambda: setattr(host, "runningCount", 1), lambda: setattr(host, "runningCount", 0)),
                ("kernel_busy", lambda: setattr(host, "_kernel_busy", True), lambda: setattr(host, "_kernel_busy", False)),
                ("management_jobs", lambda: host._management_jobs.add("s1"), lambda: host._management_jobs.clear()),
                (
                    "pool_subagent",
                    lambda: host._pool.records.__setitem__(
                        "s2",
                        SimpleNamespace(busy=False, phase="idle", subagents_active=True, async_compaction_running=False, approval=None),
                    ),
                    lambda: host._pool.records.clear(),
                ),
                (
                    "pool_compaction",
                    lambda: host._pool.records.__setitem__(
                        "s3",
                        SimpleNamespace(busy=False, phase="idle", subagents_active=False, async_compaction_running=True, approval=None),
                    ),
                    lambda: host._pool.records.clear(),
                ),
                (
                    "pool_approval",
                    lambda: host._pool.records.__setitem__(
                        "s4",
                        SimpleNamespace(busy=False, phase="idle", subagents_active=False, async_compaction_running=False, approval={"id": "a1"}),
                    ),
                    lambda: host._pool.records.clear(),
                ),
                (
                    "pool_session_background_jobs",
                    lambda: host._pool.records.__setitem__("s5", SessionState(background_jobs=[{"id": "job-1"}])),
                    lambda: host._pool.records.clear(),
                ),
                (
                    "pool_session_side_running",
                    lambda: host._pool.records.__setitem__("s6", SessionState(side_running=True)),
                    lambda: host._pool.records.clear(),
                ),
                (
                    "pool_data_learning",
                    lambda: host._pool.records.__setitem__(
                        "s7",
                        SimpleNamespace(busy=False, phase="idle", data_learning={"src-1"}),
                    ),
                    lambda: host._pool.records.clear(),
                ),
                (
                    "database_building",
                    lambda: setattr(host, "_database", SimpleNamespace(building=True)),
                    lambda: delattr(host, "_database"),
                ),
                (
                    "local_capabilities_busy",
                    lambda: setattr(host, "_local_capabilities", SimpleNamespace(busy=True, migration={})),
                    lambda: delattr(host, "_local_capabilities"),
                ),
                (
                    "local_capabilities_migrating",
                    lambda: setattr(host, "_local_capabilities", SimpleNamespace(busy=False, migration={"state": "copying"})),
                    lambda: delattr(host, "_local_capabilities"),
                ),
                (
                    "voice_cloning_busy",
                    lambda: setattr(host, "_voice_cloning", SimpleNamespace(state={"busy": True, "recording": False})),
                    lambda: delattr(host, "_voice_cloning"),
                ),
                (
                    "voice_cloning_recording",
                    lambda: setattr(host, "_voice_cloning", SimpleNamespace(state={"busy": False, "recording": True})),
                    lambda: delattr(host, "_voice_cloning"),
                ),
                (
                    "voice_input_active",
                    lambda: setattr(host, "_voice_input", SimpleNamespace(active=True)),
                    lambda: delattr(host, "_voice_input"),
                ),
                (
                    "pi_management_busy",
                    lambda: setattr(host, "_pi_management", SimpleNamespace(busy=True)),
                    lambda: delattr(host, "_pi_management"),
                ),
                (
                    "desktop_plugins_busy",
                    lambda: setattr(host, "_desktop_plugins", SimpleNamespace(busy=True, hostServices=None)),
                    lambda: delattr(host, "_desktop_plugins"),
                ),
                (
                    "widget_host_pending_approval",
                    lambda: setattr(host, "_desktop_plugins", SimpleNamespace(busy=False, hostServices=SimpleNamespace(pendingApproval={"id": "w1"}, panelApproval={}))),
                    lambda: delattr(host, "_desktop_plugins"),
                ),
                (
                    "session_files_busy",
                    lambda: setattr(host, "_session_files", SimpleNamespace(busy=True, pending=set())),
                    lambda: delattr(host, "_session_files"),
                ),
                (
                    "provider_plugins_busy",
                    lambda: setattr(host, "_provider_plugins", SimpleNamespace(busyPackages=["pkg-1"])),
                    lambda: delattr(host, "_provider_plugins"),
                ),
                (
                    "subagents_active_count",
                    lambda: setattr(host, "_subagents", SimpleNamespace(activeCount=2)),
                    lambda: delattr(host, "_subagents"),
                ),
                (
                    "side_chat_running",
                    lambda: setattr(host, "_side_chat", SimpleNamespace(state={"running": True, "queued": 0}, pendingApproval={}, states={})),
                    lambda: delattr(host, "_side_chat"),
                ),
                (
                    "side_chat_pending_approval",
                    lambda: setattr(host, "_side_chat", SimpleNamespace(state={"running": False, "queued": 0}, pendingApproval={"id": "sc1"}, states={})),
                    lambda: delattr(host, "_side_chat"),
                ),
                (
                    "side_chat_background_session_item",
                    lambda: setattr(host, "_side_chat", SimpleNamespace(state={"running": False, "queued": 0}, pendingApproval={}, states={"other": SimpleNamespace(approval={}, items=[{"state": "running"}])})),
                    lambda: delattr(host, "_side_chat"),
                ),
            ]
            for label, enable, reset in busy_mutations:
                with self.subTest(busy_case=label):
                    enable()
                    try:
                        with patch.object(about.updater, "install") as install:
                            self.assertTrue(about.hasActiveTasks)
                            self.assertFalse(about.restartToUpdate())
                            install.assert_not_called()
                    finally:
                        reset()

            # Terminal migration states and idle subsystems must NOT block 1-click restart.
            host._local_capabilities = SimpleNamespace(busy=False, migration={"state": "done"})
            host._database = SimpleNamespace(building=False)
            host._voice_cloning = SimpleNamespace(state={"busy": False, "recording": False})
            host._voice_input = SimpleNamespace(active=False)
            host._pi_management = SimpleNamespace(busy=False)
            host._desktop_plugins = SimpleNamespace(busy=False, hostServices=SimpleNamespace(pendingApproval={}, panelApproval={}))
            host._session_files = SimpleNamespace(busy=False, pending=set())
            host._provider_plugins = SimpleNamespace(busyPackages=[])
            host._subagents = SimpleNamespace(activeCount=0)
            host._side_chat = SimpleNamespace(state={"running": False, "queued": 0}, pendingApproval={}, states={})
            self.assertFalse(about.hasActiveTasks)
            with patch.object(about.updater, "install") as install:
                self.assertTrue(about.restartToUpdate())
                install.assert_called_once()

    def test_delete_package_toggle_persists_and_flows_into_updater_job(self):
        with tempfile.TemporaryDirectory() as temp:
            host = FakeHost(Path(temp))
            about = AppAbout(host)
            self.assertTrue(about.deletePackageAfterInstall)
            about.setDeletePackageAfterInstall(False)
            self.assertFalse(about.deletePackageAfterInstall)
            self.assertFalse(Store(Path(temp)).data["update"]["deletePackageAfterInstall"])
            about.setDeletePackageAfterInstall(True)
            self.assertTrue(about.deletePackageAfterInstall)
            self.assertTrue(Store(Path(temp)).data["update"]["deletePackageAfterInstall"])

            # Verify AppUpdater.install writes autoLaunch=True and respects deletePackageAfterInstall.
            release = make_release()
            archive = Path(temp) / "update.zip"
            archive.write_bytes(b"zip")
            download = {
                "state": "ready",
                "path": str(archive),
                "name": "update.zip",
                "sha256": "a" * 64,
                "version": "v99.0.0",
            }
            for delete_pref in (True, False):
                with self.subTest(delete_pref=delete_pref):
                    about.setDeletePackageAfterInstall(delete_pref)
                    with patch("app.update.sys.frozen", True, create=True), \
                            patch("app.update.sys.executable", str(Path(temp) / "Umeko.exe")), \
                            patch("app.update.QStandardPaths.writableLocation", return_value=str(Path(temp) / "cache")), \
                            patch.object(about.updater, "run") as run_mode:
                        about.updater.install(release, download)
                        run_mode.assert_called_once_with("prepare")
                        self.assertEqual(about.updater.job["deleteArchiveOnExit"], delete_pref)
                        self.assertTrue(about.updater.job["autoLaunch"])


if __name__ == "__main__":
    unittest.main()
