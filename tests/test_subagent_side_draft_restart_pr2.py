"""Controller-level restart coverage for side and subagent composer scopes."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication

from app.controller import Controller


ROOT = Path(__file__).resolve().parents[1]


class SubagentSideDraftRestartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def controller(self, folder):
        return Controller(ROOT)

    @staticmethod
    def setup_record(controller):
        record = controller._view
        record.id = "session-root"
        record.subagents = {
            "agent-a": {"id": "agent-a", "status": "completed", "type": "Explore"},
            "agent-b": {"id": "agent-b", "status": "completed", "type": "Explore"},
        }
        return record

    def test_side_and_subagent_round_trip_with_metadata_and_missing_files(self):
        with tempfile.TemporaryDirectory(prefix="umeko-draft-restart-") as folder, patch.dict(os.environ, {
                "UMEKO_DATA_DIR": folder, "PI_OFFLINE": "1", "UMEKO_PET_TEST_MUTE": "1"}), \
                patch("app.provider_plugins.BundledProviders.sync", return_value=[]):
            attachment = Path(folder) / "kept.txt"
            attachment.write_text("kept", encoding="utf-8")
            missing = Path(folder) / "gone.txt"
            controller = self.controller(folder)
            try:
                record = self.setup_record(controller)
                side_scope = controller._draft_scope(record, kind="side")
                controller.sideChat.setDraftSnapshot({
                    "scopeKey": side_scope.encode(),
                    "text": "旁问草稿 甲🙂乙𠮷",
                    "attachments": [{"id": "side-kept", "kind": "file", "path": str(attachment)},
                                    {"id": "side-gone", "kind": "file", "path": str(missing)}],
                    "cursorPosition": 6, "selectionStart": 6, "selectionEnd": 1,
                    "composerScrollY": 27.5,
                })
                child_scope = controller._draft_scope(record, kind="subagent", child="agent-a")
                controller.subagents.open("agent-a")
                controller.subagents.setDraftSnapshot({
                    "scopeKey": child_scope.encode(),
                    "text": "子代理 A 草稿",
                    "attachments": [{"id": "child-kept", "kind": "file", "path": str(attachment)}],
                    "cursorPosition": 4, "selectionStart": 4, "selectionEnd": 1,
                    "composerScrollY": 11.25,
                })
                controller._draft_cache.flush()
            finally:
                controller.close()

            restarted = self.controller(folder)
            try:
                record = self.setup_record(restarted)
                notices = []
                restarted.toast.connect(notices.append)
                side = restarted.sideChat
                state = side._state(record)
                self.assertEqual(state.draft, "旁问草稿 甲🙂乙𠮷")
                self.assertEqual(state.cursorPosition, 6)
                self.assertEqual(state.selectionStart, 6)
                self.assertEqual(state.selectionEnd, 1)
                self.assertEqual(state.composerScrollY, 27.5)
                self.assertEqual([item["path"] for item in state.attachments], [str(attachment)])
                QCoreApplication.processEvents()
                self.assertTrue(any("gone.txt" in message for message in notices), notices)
                restarted._draft_cache.repository.flush()
                saved = restarted._draft_cache.repository.get_draft(side_scope)
                self.assertEqual([item["id"] for item in saved["attachments"]], ["side-kept"])

                restarted.subagents.open("agent-a")
                snapshot = restarted.subagents.context
                self.assertEqual(snapshot["draft"], "子代理 A 草稿")
                self.assertEqual(snapshot["cursorPosition"], 4)
                self.assertEqual(snapshot["selectionStart"], 4)
                self.assertEqual(snapshot["selectionEnd"], 1)
                self.assertEqual(snapshot["composerScrollY"], 11.25)
                self.assertEqual(snapshot["attachments"][0]["path"], str(attachment))
            finally:
                restarted.close()


if __name__ == "__main__":
    unittest.main()
