"""Offline coverage for desktop-pet directory and Git appearance imports."""
from __future__ import annotations

import json
import os
import stat
import shutil
import tempfile
import time
import unittest
from concurrent.futures import Future
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QColor, QImage

from app.desktop_plugins import DesktopPlugins
from app.pet_packs import _reject_directory_links, import_pack
from tests.test_desktop_plugins import Host


class DesktopPetGitImportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.host = Host(self.root)
        self.manager = DesktopPlugins(self.host)
        self.addCleanup(self.manager.close)
        self.pet = self.manager.pet

    def wait(self, predicate):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.01)
        self.fail("桌宠 Git 导入未在限定时间内完成")

    def image(self, path: Path):
        image = QImage(32, 48, QImage.Format_ARGB32)
        image.fill(QColor("transparent"))
        image.setPixelColor(16, 24, QColor("blue"))
        self.assertTrue(image.save(str(path)))

    def pack_source(self, name="cloud-cat", display_name="Cloud Cat"):
        source = self.root / ("source-" + name)
        source.mkdir()
        self.image(source / "idle.png")
        (source / "pet.json").write_text(json.dumps({
            "format": "umeko-pet",
            "version": 1,
            "id": name,
            "name": display_name,
            "states": {"idle": "idle.png"},
        }), encoding="utf-8")
        return source

    def test_directory_import_uses_data_only_rules_and_never_runs_scripts(self):
        source = self.pack_source("directory-pet")
        marker = self.root / "script-ran"
        (source / "scripts").mkdir()
        (source / "scripts" / "payload.py").write_text(
            f"from pathlib import Path; Path({str(marker)!r}).write_text('executed')\n",
            encoding="utf-8",
        )
        (source / ".git").mkdir()
        (source / ".git" / "config").write_text("metadata", encoding="utf-8")

        result = import_pack(source, self.root / "installed")

        installed = self.root / "installed" / result["id"]
        self.assertEqual(result["id"], "directory-pet")
        self.assertTrue((installed / "idle.png").is_file())
        self.assertFalse((installed / "scripts").exists())
        self.assertFalse(marker.exists())

    def test_directory_import_can_atomically_overwrite_existing_user_pack(self):
        destination = self.root / "installed"
        first = self.pack_source("replaceable", "Before")
        import_pack(first, destination)

        second = self.root / "second"
        shutil.copytree(first, second)
        manifest = json.loads((second / "pet.json").read_text(encoding="utf-8"))
        manifest["name"] = "After"
        (second / "pet.json").write_text(json.dumps(manifest), encoding="utf-8")
        result = import_pack(second, destination, overwrite=True)

        self.assertEqual(result["name"], "After")
        installed_manifest = json.loads((destination / "replaceable" / "pet.json").read_text(encoding="utf-8"))
        self.assertEqual(installed_manifest["name"], "After")

    def test_invalid_directory_import_leaves_existing_pack_and_staging_clean(self):
        destination = self.root / "installed"
        source = self.pack_source("stable", "Stable")
        import_pack(source, destination)
        invalid = self.root / "invalid"
        invalid.mkdir()
        (invalid / "pet.json").write_text(json.dumps({
            "format": "umeko-pet", "version": 1, "id": "stable",
            "name": "Broken", "states": {"idle": "missing.png"},
        }), encoding="utf-8")

        with self.assertRaises((ValueError, OSError)):
            import_pack(invalid, destination, overwrite=True)

        self.assertIn("Stable", (destination / "stable" / "pet.json").read_text(encoding="utf-8"))
        self.assertEqual(list(destination.glob(".import-*")), [])

    def test_git_import_success_overwrites_and_cleans_staging(self):
        source = self.pack_source("git-pet", "Git Pet")
        staging = self.root / "git-staging"

        def fake_clone(parsed, *, cancel=None, progress=None, **_kwargs):
            target = staging / "repo"
            target.mkdir(parents=True)
            shutil.copytree(source, target / "pets" / "git-pet")
            if progress:
                progress("测试获取完成")
            return str(staging), str(target / "pets" / "git-pet"), "a" * 40, parsed.sanitized_url

        with patch("app.desktop_pet.clone_git_source", side_effect=fake_clone):
            started = self.pet.begin_git_import("https://example.invalid/owner/repo.git#main:pets/git-pet")
            self.assertEqual(started["status"], "importing")
            self.wait(lambda: not self.pet.importing)

        self.assertIn("git-pet", {row["id"] for row in self.pet.appearances})
        self.assertFalse(staging.exists())
        self.assertEqual(self.pet.last_error, "")
        self.assertEqual(self.pet.import_result["commit"], "a" * 40)

    def test_git_import_cancel_cleans_staging_and_does_not_install(self):
        source = self.pack_source("cancelled-pet")
        staging = self.root / "cancel-staging"

        def delayed_clone(parsed, *, cancel=None, progress=None, **_kwargs):
            target = staging / "repo" / "pet"
            target.mkdir(parents=True)
            shutil.copytree(source, target, dirs_exist_ok=True)
            while not cancel.is_set():
                time.sleep(0.01)
            return str(staging), str(target), "b" * 40, parsed.sanitized_url

        with patch("app.desktop_pet.clone_git_source", side_effect=delayed_clone):
            started = self.pet.begin_git_import("https://example.invalid/owner/repo.git#main")
            self.pet.cancel_git_import(started["importId"])
            self.wait(lambda: not self.pet.importing)

        self.assertFalse((self.pet.pack_directory / "cancelled-pet").exists())
        self.assertFalse(staging.exists())
        self.assertIsInstance(self.pet.import_result.get("error"), str)

    def test_directory_import_rejects_non_regular_special_file(self):
        source = self.pack_source("special-file")
        special = source / "special.sock"
        special.touch()
        original = Path.lstat
        def special_stat(path):
            if path == special:
                return os.stat_result((stat.S_IFSOCK,) + (0,) * 9)
            return original(path)
        with patch.object(Path, 'lstat', special_stat), self.assertRaisesRegex(ValueError, "非普通文件"):
            _reject_directory_links(source)

    @unittest.skipUnless(os.name == "nt", "Windows junction regression")
    def test_directory_import_rejects_ntfs_junction_root_and_descendant(self):
        import _winapi

        target = self.root / "junction-target"
        target.mkdir()
        root_link = self.root / "junction-root"
        _winapi.CreateJunction(str(target), str(root_link))
        self.addCleanup(lambda: root_link.rmdir() if root_link.exists() else None)
        with self.assertRaisesRegex(ValueError, "链接"):
            import_pack(root_link, self.root / "installed")

        source = self.pack_source("junction-child")
        child_target = self.root / "child-target"
        child_target.mkdir()
        child_link = source / ".git"
        _winapi.CreateJunction(str(child_target), str(child_link))
        self.addCleanup(lambda: child_link.rmdir() if child_link.exists() else None)
        with self.assertRaisesRegex(ValueError, "链接"):
            _reject_directory_links(source)

    def test_atomic_pack_swap_retries_transient_rename(self):
        from app.pet_packs import _rename_with_retry
        calls = []

        class FlakyPath:
            def rename(self, destination):
                calls.append(destination)
                if len(calls) < 3:
                    raise PermissionError("temporarily locked")

        with patch("app.pet_packs._is_transient_rename_error", return_value=True):
            _rename_with_retry(FlakyPath(), self.root / "target")
        self.assertEqual(len(calls), 3)

    def test_locked_backup_cleanup_does_not_rollback_committed_pack(self):
        destination = self.root / "installed"
        first = self.pack_source("locked-backup", "Before")
        import_pack(first, destination)
        second = self.root / "second-locked-backup"
        shutil.copytree(first, second)
        manifest = json.loads((second / "pet.json").read_text(encoding="utf-8"))
        manifest["name"] = "After"
        (second / "pet.json").write_text(json.dumps(manifest), encoding="utf-8")
        real_rmtree = shutil.rmtree

        def locked_backup(path, *args, **kwargs):
            if Path(path).name.startswith(".replace-"):
                raise OSError("backup is still indexed")
            return real_rmtree(path, *args, **kwargs)

        with patch("app.pet_packs.shutil.rmtree", side_effect=locked_backup):
            result = import_pack(second, destination, overwrite=True)
        self.assertEqual(result["name"], "After")
        self.assertEqual(json.loads((destination / "locked-backup" / "pet.json").read_text())["name"], "After")
        self.assertTrue(any(p.name.startswith(".replace-") for p in destination.iterdir()))

    def test_git_staging_startup_and_close_sweep_orphans(self):
        staging = self.root / "sweep-git-staging"
        orphan = staging / "orphan"
        orphan.mkdir(parents=True)
        (orphan / "leftover").write_text("x", encoding="utf-8")
        self.pet._git_staging_parent = staging
        self.pet._sweep_git_staging()
        self.assertFalse(staging.exists())

        staging.mkdir()
        (staging / "during-close").mkdir()
        self.pet._git_staging_parent = staging
        self.pet.close()
        self.assertFalse(staging.exists())

    def test_close_waits_for_import_future(self):
        future = Future()
        future.set_result({})
        future.done = lambda: False
        self.pet._future = future
        with patch.object(future, "result", wraps=future.result) as result, \
                patch.object(self.pet._executor, "shutdown", wraps=self.pet._executor.shutdown) as shutdown:
            self.pet.close()
        result.assert_called_once_with(timeout=5)
        shutdown.assert_called_once_with(wait=False, cancel_futures=True)

    def test_progress_survives_deleted_qt_receiver(self):
        progress_callbacks = []
        def clone(parsed, *, progress, **kwargs):
            progress_callbacks.append(progress)
            raise ValueError('cancelled')
        with patch('app.desktop_pet.clone_git_source', clone):
            self.pet.begin_git_import('https://example.invalid/owner/repo.git')
            self.wait(lambda: not self.pet.importing)
        with patch.object(self.pet, 'gitProgress') as signal:
            signal.emit.side_effect = RuntimeError('deleted')
            progress_callbacks[0]('late')
            signal.emit.assert_called_once()

    def test_git_import_uses_returned_token_for_progress_after_worker_starts(self):
        source = self.pack_source("token-pet")
        seen = []
        self.pet.gitProgress.connect(lambda token, stage: seen.append((token, stage)))

        staging = self.root / "token-staging"

        def fake_clone(parsed, *, cancel=None, progress=None, **_kwargs):
            self.assertEqual(_kwargs["parent"], self.pet.directory / "git-staging")
            target = staging / "repo"
            target.mkdir(parents=True)
            shutil.copytree(source, target / "token-pet")
            progress("token-stage")
            return str(staging), str(target / "token-pet"), "c" * 40, parsed.sanitized_url

        with patch("app.desktop_pet.clone_git_source", side_effect=fake_clone):
            started = self.pet.begin_git_import("https://example.invalid/owner/repo.git#main")
            self.wait(lambda: not self.pet.importing)
        self.assertTrue(seen)
        self.assertTrue(all(token == started["importId"] for token, _ in seen))


if __name__ == "__main__":
    unittest.main()
