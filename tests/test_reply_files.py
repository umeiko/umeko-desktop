"""Filesystem checks for assistant replies, including links replaced after scanning."""
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.reply_files import local_stat, workspace_file
from app.text_links import _MAX_SCAN_STATS, resolve_spans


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

    def test_bare_files_require_a_known_suffix_and_a_regular_workspace_file(self):
        names = ["README.md", "notes.py", "说明文档.md", "sample.bat", "report.pdf",
                 "data.xlsx", "photo.png", "index.html", "app.test.TS"]
        for name in names + ["unknown.xyz", "user@host.py", "example.com", "github.io", "v1.2.3"]:
            (self.root / name).touch()
        (self.root / "folder.md").mkdir()
        text = ("请查看 README.md 和 notes.py:1，" + "、".join(names[1:]) +
                "。missing.py folder.md unknown.xyz user@host.py example.com github.io v1.2.3")
        spans = self.scan(text)
        self.assertEqual([text[a:b] for a, b, _ in spans], ["README.md", "notes.py:1", *names[1:]])
        self.assertEqual(self.scan("missing.py"), [])
        (self.root / "missing.py").touch()
        self.assertEqual(self.scan("missing.py")[0][2]["target"], "missing.py")

    def test_bare_stat_budget_is_shared_across_fragments_and_source_locations(self):
        (self.root / "notes.py").touch()
        first = "notes.py notes.py:1 notes.py#L2 missing.py missing.py:4 "
        rest = " ".join(f"miss{i}.md" for i in range(_MAX_SCAN_STATS * 2)) + " notes.py"
        fragments = [(0, len(first), first, "", False, False),
                     (len(first), len(first + rest), rest, "", False, False)]
        with patch("app.text_links.local_stat", wraps=local_stat) as lookup:
            spans = resolve_spans(first + rest, fragments, {}, lambda: False, str(self.root))
            self.assertEqual(lookup.call_count, _MAX_SCAN_STATS)
            self.assertEqual(len({call.args[0] for call in lookup.call_args_list}), _MAX_SCAN_STATS)
        self.assertEqual([info["target"] for _, _, info in spans],
                         ["notes.py", "notes.py:1", "notes.py#L2", "notes.py"])

    def test_scan_caches_hits_and_misses_only_for_one_document(self):
        with patch("app.text_links.local_stat", wraps=local_stat) as lookup:
            spans = self.scan("src/a.py:4:2 src/b.py " * 900)
            self.assertEqual(len(spans), 900)
            self.assertEqual(lookup.call_count, 4)  # root, src, a.py and b.py
        (self.folder / "b.py").touch()
        self.assertEqual(len(self.scan("src/b.py")), 1)

    def test_prose_and_invalid_paths_do_not_touch_disk(self):
        with patch("app.text_links.local_stat") as lookup:
            spans = self.scan(r"v1.2.3 Python 3.12 example.com github.io user@example.com user@host.md "
                              r"https://a.com/README.md /etc/passwd //server/share/x.py "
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
        self.assertEqual(self.scan("link.py link.py:1 ./link.py"), [])
        self.assertIsNone(workspace_file(self.root, "link.py"))

    def test_redirected_workspace_root_stops_before_bare_file(self):
        self.root.rename(self.root.with_name("old"))
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(self.outside), str(self.root))
        else:
            self.root.symlink_to(self.outside, target_is_directory=True)
        with patch("app.text_links.local_stat", wraps=local_stat) as lookup:
            self.assertEqual(self.scan("a.py a.py:1"), [])
            lookup.assert_called_once_with(self.root)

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
