"""Tests for Issue #532: silent background update downloads, auto-delete default, and 1-click restart."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QObject, Signal
from app.app_about import AppAbout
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
            saved = json.loads((Path(temp) / "settings.json").read_text(encoding="utf-8"))
            self.assertTrue(saved["update"]["autoDownload"])
            self.assertTrue(saved["update"]["deletePackageAfterInstall"])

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
                    }
                }),
                encoding="utf-8",
            )
            store = Store(Path(temp))
            self.assertFalse(store.data["update"]["autoDownload"])
            self.assertFalse(store.data["update"]["deletePackageAfterInstall"])
            store.save()
            reloaded = Store(Path(temp))
            self.assertFalse(reloaded.data["update"]["autoDownload"])
            self.assertFalse(reloaded.data["update"]["deletePackageAfterInstall"])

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
            ]
            for label, enable, reset in busy_mutations:
                with self.subTest(busy_case=label):
                    enable()
                    try:
                        with patch.object(about.updater, "install") as install:
                            self.assertFalse(about.restartToUpdate())
                            install.assert_not_called()
                    finally:
                        reset()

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
