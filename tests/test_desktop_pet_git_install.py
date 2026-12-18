"""Offline coverage for desktop-pet directory and Git appearance imports."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QColor, QImage

from app.desktop_plugins import DesktopPlugins
from app.pet_packs import import_pack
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


if __name__ == "__main__":
    unittest.main()
