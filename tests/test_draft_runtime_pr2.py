"""Controller-level composer send and pending-identity regressions."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.chat_state import ScopeKey
from app.controller import Controller


ROOT = Path(__file__).resolve().parents[1]


class DraftRuntimeControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtCore import QCoreApplication
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def _controller(self, directory):
        return Controller(ROOT)

    def test_send_switch_ack_does_not_clear_other_session_draft(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                "UMEKO_DATA_DIR": directory, "UMEKO_PET_TEST_MUTE": "1"}):
            first_path = Path(directory) / "first"
            second_path = Path(directory) / "second"
            first_path.mkdir()
            second_path.mkdir()
            controller = self._controller(directory)
            try:
                with patch.object(controller, "_command_pi", return_value=True):
                    self.assertTrue(controller.openWorkspaceConversation(str(first_path), "builtin", False))
                    first = controller._view
                    controller.setDraft("message A")
                    first.attachments = [{"id": "a", "kind": "file", "path": "a.txt"}]
                    self.assertTrue(controller._send("message A"))

                    self.assertTrue(controller.openWorkspaceConversation(str(second_path), "builtin", False))
                    second = controller._view
                    controller.setDraft("message B")

                    first.action = "prompt"
                    controller._record_info(first, {
                        "id": "session-a", "file": "", "title": "message A",
                        "workspace": str(first_path),
                    })
                    self.assertIs(controller._view, second)
                    self.assertEqual(second.draft, "message B")
                    self.assertEqual(first.draft, "")
                    self.assertEqual(first.attachments, [])

                    controller.openSession("session-a")
                    self.assertIs(controller._view, first)
                    self.assertEqual(controller._view.draft, "")
            finally:
                controller.close()

    def test_pending_uuid_migrates_newer_draft_and_restart_restores_it(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                "UMEKO_DATA_DIR": directory, "UMEKO_PET_TEST_MUTE": "1"}):
            controller = self._controller(directory)
            try:
                with patch.object(controller, "_command_pi", return_value=True):
                    controller.setDraft("first turn")
                    record = controller._view
                    self.assertTrue(controller._send("first turn"))
                    self.assertTrue(record.id.startswith("pending-"))

                    controller.setDraft("next turn")
                    old_scope = record.draft_scope
                    record.action = "prompt"
                    controller._record_info(record, {
                        "id": "session-real", "file": "", "title": "first turn",
                        "workspace": "",
                    })
                    controller._draft_cache.flush()
                    state = controller._draft_cache.get(ScopeKey("session", "session-real"))
                    self.assertEqual(state["text"], "next turn")
                    self.assertFalse(controller._draft_cache.get(old_scope).get("text"))
            finally:
                controller.close()

            restarted = self._controller(directory)
            try:
                record = restarted._new_view()
                record.id = "session-real"
                restarted._load_draft(record)
                self.assertEqual(record.draft, "next turn")
            finally:
                restarted.close()

    def test_newer_same_text_is_not_lost_and_rejected_send_keeps_draft(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                "UMEKO_DATA_DIR": directory, "UMEKO_PET_TEST_MUTE": "1"}):
            controller = self._controller(directory)
            try:
                with patch.object(controller, "_command_pi", return_value=True):
                    controller.setDraft("repeat")
                    record = controller._view
                    self.assertTrue(controller._send("repeat"))
                    controller.setDraft("repeat")
                    record.action = "prompt"
                    controller._record_info(record, {
                        "id": "same-text-session", "file": "", "title": "repeat",
                        "workspace": "",
                    })
                    self.assertEqual(record.draft, "repeat")

                controller.setDraft("keep after failure")
                with patch.object(controller, "_command_pi", return_value=False):
                    self.assertFalse(controller._send("keep after failure"))
                self.assertEqual(record.draft, "keep after failure")
                controller._draft_cache.flush()
                state = controller._draft_cache.get(ScopeKey("session", "same-text-session"))
                self.assertEqual(state["text"], "keep after failure")
            finally:
                controller.close()


if __name__ == "__main__":
    unittest.main()
