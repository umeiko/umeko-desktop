"""Filesystem checks for assistant replies, including links replaced after scanning."""
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.reply_files import local_stat, workspace_file
from app.text_links import resolve_spans


class ReplyFileTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name).resolve()
        self.root = base / "workspace"
        self.folder = self.root / "src"
        self.folder.mkdir(parents=True)
        self.outside = base / "outside"
        self.outside.mkdir()
        (self.outside / "a.py").write_text("outside")
        (self.folder / "a.py").write_text("inside")

    def scan(self, text):
        return resolve_spans(text, [(0, len(text), text, "", False, False)], {},
                             lambda: False, str(self.root))

    def test_scan_caches_hits_and_misses_only_for_one_document(self):
        with patch("app.text_links.local_stat", wraps=local_stat) as lookup:
            spans = self.scan("src/a.py:4:2 src/b.py " * 900)
            self.assertEqual(len(spans), 900)
            self.assertEqual(lookup.call_count, 4)  # root, src, a.py and b.py
        (self.folder / "b.py").touch()
        self.assertEqual(len(self.scan("src/b.py")), 1)

    def test_prose_and_invalid_paths_do_not_touch_disk(self):
        with patch("app.text_links.local_stat") as lookup:
            spans = self.scan(r"v1.2.3 https://example.org/a.py /etc/passwd //server/share/x.py "
                              r"C:a.py ..\outside\a.py \\?\C:\a.py file://server/x.py")
            self.assertEqual([info["kind"] for _, _, info in spans], ["url"])
            lookup.assert_not_called()

    def test_symlink_component_stops_before_leaf(self):
        visited = []

        def lookup(path):
            visited.append(path)
            if path == self.folder:
                return SimpleNamespace(st_mode=stat.S_IFLNK)
            return local_stat(path)

        self.assertIsNone(workspace_file(self.root, "src/a.py", lookup=lookup))
        self.assertEqual(visited, [self.root, self.folder])

    def test_outside_file_symlink(self):
        try:
            (self.root / "link.py").symlink_to(self.outside / "a.py")
        except OSError as error:
            if getattr(error, "winerror", None) == 1314:
                self.skipTest("Windows account lacks symlink privilege")
            raise
        self.assertEqual(self.scan("./link.py"), [])
        self.assertIsNone(workspace_file(self.root, "link.py"))

    def test_replaced_directory_rejected_on_click_and_reload(self):
        from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer
        from app.document_preview import DocumentPreview
        app = QCoreApplication.instance() or QCoreApplication([])
        reader = DocumentPreview()
        self.addCleanup(reader.close)
        path = self.folder / "a.py"
        self.assertEqual(len(self.scan("src/a.py")), 1)
        self.folder.rename(self.root / "old")
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(self.outside), str(self.folder))
        else:
            self.folder.symlink_to(self.outside, target_is_directory=True)
        self.assertIsNone(workspace_file(self.root, "src/a.py"))
        self.assertEqual(self.scan("src/a.py"), [])
        loop = QEventLoop()
        reader.completed.connect(loop.quit)
        with patch("app.document_preview.read_preview") as read:
            reader.load(str(path), "code", str(self.root))
            QTimer.singleShot(3000, loop.quit)
            loop.exec()
            self.assertTrue(reader.state.get("error"), reader.state)
            read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
