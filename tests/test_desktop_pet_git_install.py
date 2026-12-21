"""Offline coverage for desktop-pet directory imports and Git skin repository switching."""
from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import shutil
import tempfile
import time
import unittest
import zipfile
from concurrent.futures import Future
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QColor, QImage

from app import pet_catalog as pc
from app.desktop_plugins import DesktopPlugins
from app.pet_packs import _reject_directory_links, import_pack
from tests.test_desktop_plugins import Host


class DesktopPetGitRepoTests(unittest.TestCase):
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
        self.fail("桌宠皮肤仓库操作未在限定时间内完成")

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

    def test_skin_repository_add_and_install_from_git_repo(self):
        png = self.root / "preview.png"
        self.image(png)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.write(png, "idle.png")
            zf.writestr("pet.json", json.dumps({
                "format": "umeko-pet", "version": 1, "id": "intranet-cat",
                "name": "内网猫猫", "packVersion": "1.0.0", "states": {"idle": "idle.png"},
            }))
        zip_bytes = buf.getvalue()
        catalog_v2 = {
            "format": "umeko-desktop-pets-catalog",
            "version": 2,
            "repository": {"name": "内网统一皮肤仓库"},
            "categories": [{"id": "animals", "name": "萌宠动物"}],
            "collections": [{"id": "cats", "category": "animals", "name": "猫猫"}],
            "pets": [{
                "id": "intranet-cat", "kind": "pet", "name": "内网猫猫",
                "category": "animals", "collection": "cats", "skinFormat": "v1",
                "version": "1.0.0", "description": "内网自定义桌宠",
                "preview": "preview/intranet-cat.png", "download": "dist/intranet-cat.zip",
                "bytes": len(zip_bytes), "sha256": hashlib.sha256(zip_bytes).hexdigest(),
            }],
            "mainCharacters": [],
        }

        def fake_git_fetch(source, requests, **_kwargs):
            fetched = set()
            for rel, (dest, _limit) in requests.items():
                dest.parent.mkdir(parents=True, exist_ok=True)
                if rel == "catalog.json":
                    dest.write_text(json.dumps(catalog_v2), encoding="utf-8")
                elif rel.endswith(".png"):
                    dest.write_bytes(png.read_bytes())
                else:
                    dest.write_bytes(zip_bytes)
                fetched.add(rel)
            return "a" * 40, fetched

        with patch.object(pc, "fetch_skin_repo_files", side_effect=fake_git_fetch):
            self.pet.addSkinRepository("", "https://git.corp.internal/team/umeko-skins.git#main")
            self.wait(lambda: not self.pet.skinCatalogState["repoBusy"] and len(self.pet.skinCatalogState["pets"]) == 1)
            state = self.pet.skinCatalogState
            self.assertEqual(state["activeRepo"]["name"], "内网统一皮肤仓库")
            self.assertEqual(state["pets"][0]["id"], "intranet-cat")
            self.wait(lambda: "pet:intranet-cat" in self.pet.skinCatalogState["previews"])
            previous = self.pet.config["appearance"]
            self.pet.installSkin("pet", "intranet-cat")
            self.wait(lambda: not self.pet.importing)
            self.assertEqual(self.pet.config["appearance"], previous)
            self.assertIn("intranet-cat", {row["id"] for row in self.pet.appearances})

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


if __name__ == "__main__":
    unittest.main()
