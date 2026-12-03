import codecs
from pathlib import Path
import tempfile
import unittest

from app.document_editor import EDIT_LIMIT, EditError, read_snapshot, save_snapshot


class DocumentEditorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.path = self.folder / "result.txt"

    def test_repeated_saves_preserve_utf16_bom_and_crlf(self):
        self.path.write_bytes(codecs.BOM_UTF16_LE + "合计\r\n".encode("utf-16-le"))
        snapshot = read_snapshot(self.path)
        self.assertEqual(snapshot.text, "合计\n")

        saved = save_snapshot(snapshot, "合计 2714 元\n")
        save_snapshot(saved, "合计 2718 元\n")

        self.assertEqual(self.path.read_bytes(), codecs.BOM_UTF16_LE + "合计 2718 元\r\n".encode("utf-16-le"))

    def test_external_change_leaves_the_file_intact(self):
        self.path.write_bytes(b"original")
        snapshot = read_snapshot(self.path)
        self.path.write_bytes(b"external")

        with self.assertRaisesRegex(EditError, "conflict"):
            save_snapshot(snapshot, "sidebar draft")

        self.assertEqual(self.path.read_bytes(), b"external")
        self.assertEqual(list(self.folder.iterdir()), [self.path])

    def test_bounded_editor_does_not_replace_large_or_binary_files(self):
        original = b"original\n"
        self.path.write_bytes(original)

        with self.assertRaisesRegex(EditError, "size"):
            save_snapshot(read_snapshot(self.path), "x" * (EDIT_LIMIT + 1))
        self.assertEqual(self.path.read_bytes(), original)

        self.path.write_bytes(b"input\0binary")
        with self.assertRaisesRegex(EditError, "format"):
            read_snapshot(self.path)
