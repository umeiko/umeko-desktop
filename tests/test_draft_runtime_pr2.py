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

    def test_conflicting_id_retains_pending_owner(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                "UMEKO_DATA_DIR": directory}), patch("app.provider_plugins.BundledProviders.sync", return_value=[]):
            c = self._controller(directory)
            try:
                a = c._view
                a.id = "taken"
                c.setDraft("existing-A")
                c.newSession()
                b = c._view
                c.setDraft("first")
                with patch.object(c, "_command_pi", return_value=True):
                    self.assertTrue(c._send("first"))
                pending = b.id
                c.setDraft("B-next")
                b.action = "prompt"
                c._record_info(b, {"id": "taken", "file": "", "title": "first", "workspace": ""})
                c.newSession()
                c._draft_cache.flush(wait=True)
                self.assertEqual(c._draft_cache.get(ScopeKey("session", "taken"))["text"], "existing-A")
                self.assertEqual(b.id, pending)
                self.assertEqual(c._draft_cache.get(b.draft_scope)["text"], "B-next")
                self.assertIn(pending, c.store.data["sessionMeta"])
            finally:
                c.close()

    def test_deferred_start_restores_submission(self):
        for newer in ("", "next"):
            with self.subTest(newer=newer), tempfile.TemporaryDirectory() as directory, patch.dict(
                    os.environ, {"UMEKO_DATA_DIR": directory}), patch(
                    "app.provider_plugins.BundledProviders.sync", return_value=[]):
                c = self._controller(directory)
                try:
                    path = Path(directory) / "note.txt"
                    path.write_text("note", encoding="utf8")
                    self.assertTrue(c.openWorkspaceConversation(directory, "builtin", False))
                    record = c._view
                    c.setDraft("keep")
                    record.attachments = [{"kind": "file", "id": "example", "path": str(path),
                                           "name": path.name, "localFile": True}]
                    c._pending_kernel_candidate = object()
                    with patch.object(c, "_begin_startup_kernel_verification"):
                        self.assertTrue(c.send("keep"))
                    self.assertFalse(record.draft)
                    self.assertFalse(record.attachments)
                    if newer:
                        c.setDraft(newer)
                    with patch.object(c, "_start_pi", side_effect=RuntimeError("startup failure")):
                        c._resume_pi_start(*c._pending_pi_starts.pop())
                    self.assertTrue(record.failed)
                    self.assertIn("keep", record.draft)
                    self.assertIn(newer, record.draft)
                    self.assertEqual([item["path"] for item in record.attachments], [str(path)])
                    self.assertTrue(c.workspaceDrafts(record.workspace))
                finally:
                    c.close()

    def test_dispatch_error_only_recovers_before_acknowledgement(self):
        for accepted in (False, True):
            with self.subTest(accepted=accepted), tempfile.TemporaryDirectory() as directory, patch.dict(
                    os.environ, {"UMEKO_DATA_DIR": directory}), patch(
                    "app.provider_plugins.BundledProviders.sync", return_value=[]):
                c = self._controller(directory)
                try:
                    record = c._view
                    original = record.workspace
                    c.setDraft("submitted")
                    with patch.object(c, "_command_pi", return_value=True):
                        self.assertTrue(c.send("submitted"))
                    c.setDraft("newer")
                    if accepted:
                        c._handle_pi_event(record, {"type": "user_start", "text": "submitted"})
                    c._handle_pi_event(record, {"type": "error", "message": "dispatch error"})
                    self.assertEqual(record.draft, "newer" if accepted else "newer\n\nsubmitted")
                    self.assertTrue(c.workspaceDrafts(original))
                finally:
                    c.close()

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
