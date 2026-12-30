"""Conversation metadata lifecycle; tool commands and file deletion are stubbed."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject

from app.chat_model import ChatModel
from app.controller import Controller
from app.pi_sessions import SessionState
from app.storage import Store


class SessionDangerGrantTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="umeko-danger-grants-")
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.backend = self.controller()

    def controller(self):
        backend = Controller.__new__(Controller)
        QObject.__init__(backend)
        backend.store = Store(self.path)
        backend._view = SessionState(key="view", id="chat-a")
        backend._view.process = object()
        backend._pool = SimpleNamespace(records={"view": backend._view}, write=Mock(),
            find=lambda identifier: next((r for r in backend._pool.records.values() if r.id == identifier), None),
            protected=lambda record: False, _clear_body=Mock())
        backend._sessions = [{"id": "chat-a", "title": "A", "file": "", "workspace": ""}]
        backend._management_jobs = set()
        backend._conversation_views = SimpleNamespace(discard=Mock())
        backend._session_files = SimpleNamespace(busy=False, pending=set(), deleteSession=Mock())
        backend._closing = False
        backend._clear_current = Mock()
        backend.newSession = Mock()
        return backend

    def approval(self, category=1):
        self.backend._view.approval = {"id": "approval", "method": "confirm", "dangerCategory": category}

    def grant(self, category=1):
        self.approval(category)
        self.backend.grantDangerousApproval()

    def test_explicit_grant_persists_before_one_time_response_and_keeps_mode(self):
        self.backend.store.data["agent"]["toolPermissionMode"] = "ask"
        self.grant()
        self.assertEqual(self.backend._pool.write.call_args_list, [
            unittest.mock.call(self.backend._view, {"type": "dangerous_approval", "allowed": True}),
            unittest.mock.call(self.backend._view, {"type": "ui_response", "id": "approval", "value": True})])
        self.assertIs(Store(self.path).data["sessionMeta"]["chat-a"]["dangerousAllowed"], True)
        self.assertEqual(self.backend.store.data["agent"]["toolPermissionMode"], "ask")
        self.assertEqual(self.backend._view.approval, {})

    def test_any_category_authorizes_current_chat_only(self):
        for category in range(1, 8):
            self.grant(category)
            self.assertTrue(self.backend.dangerousAllowed)
            self.backend.revokeDangerousApproval()
        self.grant()
        for identifier in ("chat-b", ""):
            record = SessionState(key="other", id=identifier)
            self.assertFalse(self.backend._dangerous_allowed(record))

    def test_same_chat_controller_restart_loads_approval_and_revoke_persists(self):
        self.grant()
        restarted = self.controller()
        self.assertTrue(restarted._dangerous_allowed(restarted._view))
        restarted.revokeDangerousApproval()
        self.assertNotIn("dangerousAllowed", Store(self.path).data["sessionMeta"]["chat-a"])
        restarted._pool.write.assert_called_with(restarted._view, {"type": "dangerous_approval", "allowed": False})

    def test_failed_revoke_preserves_saved_and_live_approval(self):
        self.grant()
        self.backend._pool.write.reset_mock()
        with patch.object(self.backend.store, "save", side_effect=OSError("fixture")):
            self.backend.revokeDangerousApproval()
        self.assertTrue(self.backend.dangerousAllowed)
        self.backend._pool.write.assert_not_called()
        self.assertIs(Store(self.path).data["sessionMeta"]["chat-a"]["dangerousAllowed"], True)

    def test_only_boolean_true_restores_approval(self):
        for value in (False, 1, "true", [1, 2, 3, 4, 5, 6, 7], {}):
            self.backend.store.data["sessionMeta"]["chat-a"] = {"dangerousAllowed": value}
            self.assertFalse(self.backend.dangerousAllowed)

    def test_normal_approve_deny_and_generic_dialog_never_grant(self):
        for allowed in (True, False):
            self.approval()
            self.backend.respondApproval(allowed)
            self.assertFalse(self.backend.dangerousAllowed)
        self.backend._view.approval = {"id": "generic", "method": "confirm"}
        self.backend.grantDangerousApproval()
        self.assertFalse(self.backend.dangerousAllowed)

    def test_invalid_categories_and_coordinator_cannot_grant(self):
        for category in (0, 8, True, "1", None):
            self.approval(category)
            self.backend.grantDangerousApproval()
            self.assertFalse(self.backend.dangerousAllowed)
        self.backend._view.global_agent = "coordinator"
        self.grant()
        self.assertFalse(self.backend.dangerousAllowed)

    def test_failed_save_does_not_approve_or_change_live_policy(self):
        self.approval()
        with patch.object(self.backend.store, "save", side_effect=OSError("fixture")):
            self.backend.grantDangerousApproval()
        self.backend._pool.write.assert_not_called()
        self.assertFalse(self.backend.dangerousAllowed)
        self.assertTrue(self.backend.pendingApproval)

    def test_archive_cleans_drafts_only_on_archive(self):
        cache = self.backend._draft_cache = Mock()
        self.backend.archiveSession("chat-a", True)
        self.backend.archiveSession("chat-a", False)
        cache.delete_owner.assert_called_once_with("chat-a", drafts_only=True)

    def test_draft_shutdown_without_and_with_coordinator(self):
        self.backend._finish_drafts()
        cache = self.backend._draft_cache = Mock()
        self.backend._finish_drafts()
        cache.close.assert_called_once_with()

    def test_archive_propagates_draft_cleanup_errors(self):
        cache = self.backend._draft_cache = Mock()
        cache.delete_owner.side_effect = OSError("draft cleanup failed")
        with self.assertRaisesRegex(OSError, "draft cleanup failed"):
            self.backend.archiveSession("chat-a", True)

    def test_archive_and_unarchive_never_restore_grants(self):
        self.grant()
        self.backend.archiveSession("chat-a", True)
        self.assertNotIn("dangerousAllowed", Store(self.path).data["sessionMeta"]["chat-a"])
        self.backend.archiveSession("chat-a", False)
        self.assertFalse(self.backend.dangerousAllowed)

    def test_archive_project_clears_each_chat(self):
        project = self.path / "project"
        project.mkdir()
        self.backend.store.data["projects"] = [{"id": "project", "path": str(project)}]
        self.backend._sessions[0]["workspace"] = str(project)
        self.grant()
        self.backend.archiveProject("project", True)
        self.assertNotIn("dangerousAllowed", Store(self.path).data["sessionMeta"]["chat-a"])

    def test_delete_uses_managed_session_lifecycle(self):
        self.backend.deleteSession("chat-a")
        self.backend._session_files.deleteSession.assert_called_once_with("chat-a")

    def test_native_branch_event_clears_owning_chat_only(self):
        self.grant()
        self.backend.store.data["sessionMeta"]["chat-b"] = {"dangerousAllowed": True}
        self.backend._handle_pi_event(self.backend._view, {"type": "dangerous_approval_cleared"})
        self.assertFalse(self.backend.dangerousAllowed)
        self.assertIs(Store(self.path).data["sessionMeta"]["chat-b"]["dangerousAllowed"], True)

    def test_new_native_identity_keeps_metadata_without_authorization(self):
        self.grant()
        self.backend.store.data["sessionMeta"]["chat-a"]["pinned"] = True
        self.backend._record_info(self.backend._view, {"id": "new-chat"})
        self.assertNotIn("chat-a", self.backend.store.data["sessionMeta"])
        self.assertTrue(self.backend.store.data["sessionMeta"]["new-chat"]["pinned"])
        self.assertFalse(self.backend.dangerousAllowed)

    def test_message_fork_checks_live_view_and_stable_entry_before_creating_branch(self):
        backend = self.backend
        backend._sessions[0].update(file="original.jsonl", model="selected-model", workspace="project")
        backend._new_view = Mock(side_effect=lambda *_: SessionState(key="branch"))
        backend._activate = Mock()
        backend._command_pi = Mock(return_value=True)
        backend._chat_model = Mock()
        message = {"role": "user", "entryId": "selected"}
        backend._chat_model.message.return_value = message
        backend.forkAtMessage("old-view", 2, "selected")
        backend.forkAtMessage("view", 2, "")
        backend.forkAtMessage("view", 2, "recycled")
        for patch in ({"role": "tool"}, {"scheduledWake": True}, {"origin": {"kind": "session"}},
                      {"role": "assistant", "text": "failed", "error": True},
                      {"role": "assistant", "text": "partial", "segmentLast": False},
                      {"role": "assistant", "text": "notice", "customType": "umeko-interruption"}):
            backend._chat_model.message.return_value = {**message, **patch}
            backend.forkAtMessage("view", 2, "selected")
        backend._activate.assert_not_called()
        backend._command_pi.assert_not_called()
        backend._chat_model.message.return_value = message
        # Running session with a flushed native file can fork a stable persisted entry live.
        backend._view.phase = "running"
        backend.forkAtMessage("view", 2, "selected")
        backend._new_view.assert_called_once_with("project")
        forked_live = backend._activate.call_args.args[0]
        self.assertEqual(forked_live.model, "selected-model")
        self.assertEqual(forked_live.fork_source_id, "chat-a")
        backend._command_pi.assert_called_once_with("fork", targetFile="original.jsonl", entryId="selected")
        # Running session without a flushed file cannot fork yet.
        backend._activate.reset_mock()
        backend._command_pi.reset_mock()
        backend._sessions[0]["file"] = ""
        backend._view.file = ""
        backend.forkAtMessage("view", 2, "selected")
        backend._activate.assert_not_called()
        backend._command_pi.assert_not_called()
        # Idle session with a flushed file also forks cleanly.
        backend._sessions[0]["file"] = "original.jsonl"
        backend._view.phase = "idle"
        backend.forkAtMessage("view", 2, "selected")
        backend._command_pi.assert_called_once_with("fork", targetFile="original.jsonl", entryId="selected")

    def test_reply_fork_uses_final_native_entry_after_tools(self):
        backend = self.backend
        backend._fork_session = Mock()
        backend._chat_model = ChatModel()
        self.addCleanup(backend._chat_model.close)
        messages = [
            dict(role="assistant", text="Checking", entryId="first", stopReason="toolUse",
                 tools=[dict(name="read", id="call", state="done")]),
            dict(role="assistant", text="Answer", _searchId="live:temporary"),
        ]
        backend._chat_model.update(messages)
        backend.forkAtMessage("view", 0, "first")
        backend.forkAtMessage("view", 0, "live:temporary")
        backend._fork_session.assert_not_called()
        messages[-1]["entryId"] = "final"
        backend._chat_model.update(messages, dirty_from=1)
        backend.forkAtMessage("view", 0, "first")
        backend.forkAtMessage("view", 0, "final")
        backend._fork_session.assert_called_once_with("chat-a", "final")

    def test_fork_starts_fresh_record_and_does_not_copy_grants(self):
        self.grant()
        backend = self.backend
        backend.store.data["workspace"] = ""
        backend._new_view = Mock(side_effect=lambda *_: SessionState(key="fork"))
        backend._activate = Mock()
        backend._command_pi = Mock(return_value=True)
        # Idle session with neither file nor legacy history cannot fork yet.
        self.assertFalse(backend.forkSessionById("chat-a"))
        backend._activate.assert_not_called()
        backend._command_pi.assert_not_called()
        # Legacy idle session with history forks cleanly without copying grants.
        backend._sessions[0]["history"] = [{"role": "user", "content": "hi"}]
        self.assertTrue(backend.forkSessionById("chat-a"))
        fork = backend._activate.call_args.args[0]
        self.assertEqual(fork.fork_source_id, "chat-a")
        self.assertFalse(backend._dangerous_allowed(fork))
        self.assertTrue(backend._dangerous_allowed(backend._view))
        backend._command_pi.assert_called_once_with("fork", targetFile="")
        # Live fork while running also starts a fresh record without copying grants.
        backend._activate.reset_mock()
        backend._command_pi.reset_mock()
        backend._sessions[0]["file"] = "live.jsonl"
        backend._view.file = "live.jsonl"
        backend._view.phase = "running"
        self.assertTrue(backend.forkSessionById("chat-a"))
        live_fork = backend._activate.call_args.args[0]
        self.assertEqual(live_fork.fork_source_id, "chat-a")
        self.assertFalse(backend._dangerous_allowed(live_fork))
        self.assertTrue(backend._dangerous_allowed(backend._view))
        backend._command_pi.assert_called_once_with("fork", targetFile="live.jsonl")


if __name__ == "__main__":
    unittest.main()
