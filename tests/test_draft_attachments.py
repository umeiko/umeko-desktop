"""Unit coverage for restart-safe attachment references and send preparation."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from app.draft_attachments import (
    capture_attachment_metadata,
    persistable_attachment,
    prepare_attachments_for_send,
    restore_attachments,
)


class DraftAttachmentTests(unittest.TestCase):
    def test_persistable_reference_drops_ephemeral_payload(self):
        item = {
            "id": "one", "kind": "image", "path": "picture.png", "name": "picture.png",
            "data": "large-base64-value", "mime": "image/png", "preview": "qt://image",
            "uploading": True,
        }
        saved = persistable_attachment(item)
        self.assertEqual(saved["path"], "picture.png")
        self.assertNotIn("data", saved)
        self.assertNotIn("mime", saved)
        self.assertNotIn("preview", saved)
        self.assertNotIn("uploading", saved)

    def test_restore_marks_missing_local_file_and_keeps_remote_reference(self):
        valid, missing = restore_attachments([
            {"id": "local", "kind": "file", "path": "deleted.txt", "localFile": True},
            {"id": "remote", "kind": "file", "path": "/srv/file.txt", "source": "remote",
             "environment": "lab"},
        ])
        self.assertEqual([item["id"] for item in valid], ["remote"])
        self.assertEqual([item["id"] for item in missing], ["local"])
        self.assertTrue(missing[0]["unavailable"])

    def test_local_file_metadata_is_size_and_mtime_only(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "note.txt"
            path.write_text("hello", encoding="utf-8")
            item = capture_attachment_metadata({"kind": "file", "path": str(path), "localFile": True})
            self.assertEqual(item["size"], 5)
            self.assertTrue(item["mtimeNs"].isdigit())
            self.assertNotIn("digest", item)

    def test_removed_names_are_localized(self):
        from PySide6.QtCore import QObject, Signal
        from PySide6.QtWidgets import QApplication
        from app.draft_attachments import report_removed

        class Host(QObject):
            toast = Signal(str)

        # Later clipboard tests need a GUI-capable application in this process.
        app = QApplication.instance() or QApplication([])
        host = Host()
        notices = []
        host.toast.connect(notices.append)
        for language in ("zh", "en"):
            host.language = language
            report_removed(host, [{"path": "临时草稿.txt"}, {"path": "old.txt"}])
        app.processEvents()
        self.assertEqual(notices, ["已移除不存在的草稿附件：临时草稿.txt、old.txt",
                                   "Removed missing draft attachments: 临时草稿.txt, old.txt"])

    def test_send_rejects_unavailable_reference(self):
        items, images, error = prepare_attachments_for_send([
            {"kind": "file", "path": "deleted.txt", "unavailable": True}
        ])
        self.assertEqual((items, images), ([], []))
        self.assertTrue(error)

    def test_remote_image_is_sent_as_path_reference(self):
        items, images, error = prepare_attachments_for_send([
            {"kind": "image", "path": "/srv/picture.png", "source": "remote", "environment": "lab"}
        ])
        self.assertFalse(error)
        self.assertEqual(images, [])
        self.assertEqual(items[0]["kind"], "file")


if __name__ == "__main__":
    unittest.main()
