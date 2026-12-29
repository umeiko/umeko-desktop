"""Regression coverage for persisted draft scalar and attachment validation."""

from pathlib import Path
import unittest

from app.chat_state_store import _decode_draft
from app.draft_attachments import persistable_attachment


def _payload(*, scroll, attachments=None):
    return {
        "version": 1,
        "text": "keep this draft",
        "attachments": attachments or [],
        "cursorPosition": 4,
        "selectionStart": 2,
        "selectionEnd": 4,
        "composerScrollY": scroll,
        "updatedAt": 1,
        "revision": 2,
    }


class DraftValidationTests(unittest.TestCase):
    def test_bad_web_ports_and_controls(self):
        from types import SimpleNamespace
        from app.draft_attachments import remote_dispatch_ready
        controller = SimpleNamespace(_remote_project_for_workspace=lambda _: {"environment": "server"})
        record = SimpleNamespace(workspace="remote")
        good = dict(id="good", kind="web", path="https://example.org:65535/a")
        for suffix in (":bad/a", ":65536/a", ":0/a", ":/a", "/a\x7f", "/a\x80", "/a\x9f", "/a\t"):
            with self.subTest(suffix=suffix):
                bad = dict(good, id="bad", path="https://example.org" + suffix)
                row = _decode_draft(_payload(scroll=0, attachments=[bad, good]))
                self.assertEqual([ref["id"] for ref in row["attachments"]], ["good"])
                self.assertFalse(remote_dispatch_ready(controller, record, [bad, good]))
                self.assertTrue(remote_dispatch_ready(controller, record, [good]))

    def test_reject_conflicting_sources_and_invalid_auxiliary_fields(self):
        local = dict(id="file", kind="file", localFile=True, path=str(Path.cwd() / "note.txt"))
        remote = dict(local, source="remote", environment="server", platform="linux",
                      path=r"C:\tmp\note.txt")
        web = dict(id="link", kind="web", path="https://example.org")
        for ref in (remote, dict(remote, localFile=False), dict(remote, path="/srv/file"),
                    dict(local, localPath="../outside"), dict(local, remotePath="a/../outside"),
                    dict(local, localPath=str(Path.cwd() / "other.txt")),
                    dict(remote, localFile=False, path="/srv/file", remotePath="/srv/other"),
                    dict(web, url="../outside"), dict(local, url="https://example.org"),
                    *(dict(local, path=local["path"] + char) for char in "\t\r\n\x00")):
            with self.subTest(ref=ref):
                self.assertEqual(_decode_draft(_payload(scroll=0, attachments=[ref]))["attachments"], [])

    def test_valid_sibling_survives_twenty_corrupt_attachments(self):
        good = dict(id="file", kind="file", path=str(Path.cwd() / "note.txt"))
        with self.assertLogs("app.chat_state_store", level="WARNING"):
            row = _decode_draft(_payload(scroll=0, attachments=[good] + [{}] * 20))
        self.assertEqual(row["text"], "keep this draft")
        self.assertEqual([ref["id"] for ref in row["attachments"]], ["file"])
        self.assertIsNone(_decode_draft(_payload(scroll=0, attachments=[good] * 21)))

    def test_invalid_scroll_falls_back_without_dropping_draft(self):
        attachment = {"id": "good", "kind": "file", "path": str(Path.cwd() / "note.txt"),
                      "localFile": True}
        for value in (True, False, "3", float("nan"), float("inf"), -1):
            decoded = _decode_draft(_payload(scroll=value, attachments=[attachment]))
            self.assertIsNotNone(decoded, value)
            self.assertEqual(decoded["text"], "keep this draft")
            self.assertEqual(decoded["attachments"][0]["id"], "good")
            self.assertEqual(decoded["composerScrollY"], 0.0)

    def test_malformed_attachment_is_dropped_but_valid_sibling_survives(self):
        valid = {"id": "good", "kind": "file", "path": str(Path.cwd() / "note.txt"),
                 "localFile": True}
        malformed = [
            {}, dict(valid, id=""), dict(valid, path="../outside"),
            dict(valid, path="relative"), dict(valid, path=""),
            dict(valid, source="remote", path="  "),
            dict(valid, source="remote", path="relative"),
            dict(valid, kind="web", path="not a link"),
            dict(valid, kind="terminal", path="invalid"),
            {"id": "traversal", "kind": "file", "path": r"C:\tmp\..\outside", "localFile": True},
            {"id": "nul", "kind": "file", "path": "a\x00b", "localFile": True},
            {"kind": "file", "path": valid["path"]},
            {"id": "missing-kind", "path": r"C:\tmp\missing-kind"},
        ]
        with self.assertLogs("app.chat_state_store", level="WARNING"):
            decoded = _decode_draft(_payload(scroll=3, attachments=[valid, *malformed]))
        self.assertEqual(decoded["text"], "keep this draft")
        self.assertEqual([item["id"] for item in decoded["attachments"]], ["good"])

    def test_attachment_helper_rejects_path_traversal_and_null_bytes(self):
        self.assertIsNone(persistable_attachment(
            {"id": "x", "kind": "file", "path": "../outside"}))
        self.assertIsNone(persistable_attachment(
            {"id": "x", "kind": "file", "path": "a\x00b"}))


if __name__ == "__main__":
    unittest.main()
