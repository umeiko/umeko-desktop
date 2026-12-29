import copy
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEvent, QObject, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest

from app.chat_model import ChatModel
from app.pi_sessions import SessionState
from app.subagent_roster import ENTRY_ROLE, SubagentRoster
from app.subagents import Subagents
from app.transcript_index import TranscriptRepository


class Host(QObject):
    viewChanged = Signal()
    changed = Signal()
    toast = Signal(str)
    characterNames = ['烧盐柠檬', '小鞠知花', '温水佳树', '志喜屋梦子']

    def __init__(self, directory):
        super().__init__()
        self._view = SessionState(id="parent", ready=True, process=object())
        self.store = SimpleNamespace(data={"sessionMeta": {}}, save=Mock())
        self.transcripts = TranscriptRepository(Path(directory) / "index")
        self._closing = False
        self._write_pi = Mock()
        self._command_pi = Mock(return_value=True)


class SubagentPaneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.host = Host(self.directory.name)
        self.hub = Subagents(self.host)

    def tearDown(self):
        self.hub.close()
        self.directory.cleanup()

    def test_continuous_progress_does_not_restart_notification_timer(self):
        record = self.host._view
        self.hub.merge(record, {"id": "child", "status": "running"})
        updates = []
        self.hub.changed.connect(lambda: updates.append(self.hub.agents[0]["activity"]))
        events = 48
        for start in range(0, events, 4):
            for index in range(start, start + 4):
                self.hub.merge(record, {"id": "child", "activity": index})
            QTest.qWait(5)
        self.assertGreaterEqual(len(updates), 2)
        self.assertEqual(self.hub._change_timer.interval(), 16)
        QTest.qWait(35)
        self.assertGreaterEqual(events, 10)
        self.assertLess(len(updates), events // 2)
        self.assertEqual(updates[-1], events - 1)

    def test_status_flushes_pending_progress_synchronously(self):
        record = self.host._view
        self.hub.merge(record, {"id": "child", "status": "running"})
        updates = []
        self.hub.changed.connect(lambda: updates.append(self.hub.agents[0].copy()))
        self.hub.merge(record, {"id": "child", "activity": "最新进度"})
        self.host.changed.emit()
        self.assertEqual(updates, [])
        self.hub.merge(record, {"id": "child", "status": "completed"})
        self.assertEqual([(row["status"], row["activity"]) for row in updates], [("completed", "最新进度")])
        QTest.qWait(35)
        self.assertEqual(len(updates), 1)

    def test_snapshot_is_atomic_and_status_only_updates_the_changed_row(self):
        record = self.host._view
        updates = []
        self.hub.changed.connect(lambda: updates.append(self.hub.activeCount))
        rows = [{"id": str(i), "status": "queued"} for i in range(10)]
        self.hub.handle(record, {"type": "subagents", "agents": rows})
        self.assertEqual(updates, [10])
        roster = self.hub.activeModel.sourceModel()
        roster.sync = Mock(wraps=roster.sync)
        changed_rows = []
        roster.dataChanged.connect(lambda first, last, _: changed_rows.append((first.row(), last.row())))
        for i, status in enumerate(("completed", "error", "aborted", "stopped")):
            self.hub.merge(record, {"id": str(i), "status": "running"})
            self.assertEqual(self.hub.rowForId(str(i)).fields["status"], "running")
            for step in range(50):
                self.hub.merge(record, {"id": str(i), "activity": step})
            self.hub.merge(record, {"id": str(i), "status": status})
            fields = self.hub.rowForId(str(i)).fields
            self.assertEqual((fields["status"], fields["activity"]), (status, 49))
            self.assertFalse(self.hub._change_timer.isActive())
        self.assertEqual(updates, [10, 10, 9, 9, 8, 8, 7, 7, 6])
        self.assertEqual(changed_rows, [(i, i) for i in range(4) for _ in range(2)])
        roster.sync.assert_not_called()

    def test_terminal_status_publishes_selected_transcript_before_roster_signal(self):
        record = self.host._view
        self.hub.merge(record, {"id": "child", "status": "running"})
        self.hub.open("child")
        observed = []
        self.hub.changed.connect(lambda: observed.append(self.hub.messageCount))
        self.hub.handle(record, {"type": "subagent_event", "id": "child",
                                 "event": {"type": "delta", "text": "final"}})
        self.hub.merge(record, {"id": "child", "status": "completed", "pendingQuestion": "continue?"})
        self.assertEqual(observed, [1])
        self.assertFalse(self.hub._stream.isActive())
        self.hub.merge(record, {"id": "child", "status": "running"})
        self.assertNotIn("pendingQuestion", self.hub.selected)

    def test_switch_discards_pending_frame_even_when_child_ids_match(self):
        old = self.host._view
        self.hub.merge(old, {"id": "same", "status": "running"})
        self.hub.open("same")
        self.hub.merge(old, {"id": "same", "activity": "old"})
        self.host._view = SessionState(id="other", subagents={
            "same": {"id": "same", "status": "completed", "activity": "new"}})
        self.host.viewChanged.emit()
        self.assertEqual(self.hub.selected, {})
        self.assertEqual(self.hub.rowForId("same").fields["activity"], "new")
        self.assertFalse(self.hub._change_timer.isActive())
        self.host._view = old
        self.host.viewChanged.emit()
        self.assertEqual(self.hub.rowForId("same").fields["activity"], "old")

    def test_file_watermark_replays_live_prefix_and_deltas_once(self):
        import json
        record = self.host._view
        self.hub.merge(record, {"id":"child", "status":"running"})
        self.hub.open("child")
        path=Path(self.directory.name)/"live.jsonl"
        entries=[{"type":"session","id":"s"},
                 {"type":"message","id":"u","message":{"role":"user","content":"task"}},
                 {"type":"message","id":"a","parentId":"u","message":{"role":"assistant","content":"prefix suffix"}}]
        path.write_text(''.join(json.dumps(e)+'\n' for e in entries))
        self.hub.handle(record,{"type":"subagent_context","id":"child","file":str(path),"leafId":"u","live":[{"role":"assistant","text":"prefix ","timestamp":12}]})
        self.hub.handle(record,{"type":"subagent_event","id":"child","event":{"type":"delta","text":"suffix"}})
        self.hub.handle(record,{"type":"subagent_event","id":"child","event":{"type":"message","text":"prefix suffix","timestamp":12}})
        # Let the real worker finish without a QTest wait that holds the GIL.
        import time
        deadline=time.monotonic()+5
        while self.hub._history_read and time.monotonic()<deadline:
            self.app.processEvents();time.sleep(.005)
        self.assertFalse(self.hub._history_read)
        self.assertEqual([m['text'] for m in self.hub.messages],['task','prefix suffix'])
        self.assertEqual(self.hub.messageCount,2)
        self.assertFalse(record.messages)

    def test_roster_updates_existing_name_when_avatar_is_reused(self):
        from PySide6.QtCore import QPersistentModelIndex

        record = self.host._view
        self.hub.merge(record, {"id": "one", "status": "running", "avatarSlot": 0})
        roster = self.hub.activeModel.sourceModel()
        old_index = QPersistentModelIndex(roster.index(0, 0))
        entry = self.hub.rowForId("one")
        updated = []
        counts = []
        roster.dataChanged.connect(lambda first, last, _: updated.append((first.row(), last.row())))
        self.hub.activeCountChanged.connect(lambda: counts.append(self.hub.activeCount))
        self.hub.merge(record, {"id": "two", "status": "running", "avatarSlot": 0})
        self.assertEqual(updated, [(0, 0)])
        self.assertIs(entry, self.hub.rowForId("one"))
        self.assertTrue(old_index.isValid())
        self.assertEqual(entry.fields["name"], self.host.characterNames[0] + " · 1")
        self.assertEqual(self.hub.rowForId("two").fields["name"], self.host.characterNames[0] + " · 2")
        self.assertEqual(counts, [2])

        updated.clear()
        self.hub.merge(record, {"id": "two", "activity": "继续读文件"})
        QTest.qWait(35)
        self.assertEqual(updated, [(1, 1)])
        self.assertEqual(counts, [2])
        self.hub.merge(record, {"id": "one", "status": "completed"})
        self.assertEqual(counts, [2, 1])
        self.assertIs(self.hub.firstActive, self.hub.rowForId("two"))

        self.host._view = SessionState(id="other")
        self.host.viewChanged.emit()
        self.assertFalse(old_index.isValid())
        self.assertIsNone(self.hub.rowForId("one"))
        self.assertEqual(counts, [2, 1, 0])

    def test_roster_reorders_inserts_and_removes_without_replacing_existing_entries(self):
        roster = SubagentRoster(self.hub)
        def rows(*identifiers):
            return {identifier: {"id": identifier, "active": True} for identifier in identifiers}
        roster.sync(rows("one", "two", "three"))
        one, three = roster.entry("one"), roster.entry("three")
        moves, inserts, removals = [], [], []
        roster.rowsMoved.connect(lambda *_: moves.append(True))
        roster.rowsInserted.connect(lambda *_: inserts.append(True))
        roster.rowsRemoved.connect(lambda *_: removals.append(True))
        roster.sync(rows("three", "new", "one"))
        entries = [roster.data(roster.index(row), ENTRY_ROLE) for row in range(roster.rowCount())]
        self.assertEqual([entry.fields["id"] for entry in entries], ["three", "new", "one"])
        self.assertIs(entries[0], three)
        self.assertIs(entries[2], one)
        self.assertIsNone(roster.entry("two"))
        self.assertEqual((len(moves), len(inserts), len(removals)), (1, 1, 1))

    def test_roster_is_ready_when_the_first_view_already_has_children(self):
        record = self.host._view
        record.subagents["active"] = {"id": "active", "status": "running"}
        second_hub = Subagents(self.host)
        self.addCleanup(second_hub.close)
        self.assertEqual(second_hub.activeCount, 1)
        self.assertIs(second_hub.firstActive, second_hub.rowForId("active"))

    def test_forget_hides_current_roster_before_the_session_data_is_removed(self):
        record = self.host._view
        self.hub.merge(record, {"id": "child", "status": "running"})
        counts, first = [], []
        self.hub.activeCountChanged.connect(lambda: counts.append(self.hub.activeCount))
        self.hub.firstActiveChanged.connect(lambda: first.append(self.hub.firstActive))
        self.hub.forget([record])
        self.assertTrue(record.subagents)
        self.assertTrue(self.host.store.data["sessionMeta"][record.id]["subagents"])
        self.assertEqual(self.hub.activeCount, 0)
        self.assertIsNone(self.hub.rowForId("child"))
        self.assertEqual(self.hub.agents, [])
        self.assertEqual(counts, [0])
        self.assertEqual(first, [None])
        self.hub.merge(record, {"id": "child", "activity": "最新进度"})
        QTest.qWait(35)
        self.assertEqual(self.hub.activeCount, 0)
        self.hub.restore_forgotten_view([record])
        self.assertEqual(self.hub.activeCount, 1)
        self.assertEqual(self.hub.rowForId("child").fields["activity"], "最新进度")

    def test_deleting_parent_cancels_pending_progress(self):
        host = Host(self.directory.name)
        hub = Subagents(host)
        hub.merge(host._view, {"id": "child", "status": "running"})
        updates = []
        hub.changed.connect(lambda: updates.append(True))
        hub.merge(host._view, {"id": "child", "activity": "pending"})
        self.assertTrue(hub._change_timer.isActive())
        host.deleteLater()
        self.app.sendPostedEvents(host, QEvent.DeferredDelete)
        hub.flush_progress()
        hub.merge(host._view, {"id": "child", "status": "completed"})
        hub.close()
        QTest.qWait(35)
        self.assertEqual(updates, [])

    def test_closed_hub_leaves_the_notification_timer_inactive(self):
        record = self.host._view
        self.hub.merge(record, {"id": "child", "status": "running"})
        self.hub.merge(record, {"id": "child", "activity": "待发布"})
        self.assertTrue(self.hub._change_timer.isActive())
        self.hub.close()
        updates = []
        self.hub.changed.connect(lambda: updates.append(True))
        self.host.characterNames = ["甲", "乙", "丙", "丁"]
        self.host.changed.emit()
        self.host.viewChanged.emit()
        self.hub._notify_changed()
        self.hub._notify_changed(immediate=True)
        self.hub._emit_changed()
        self.hub.merge(record, {"id": "child", "status": "completed"})
        self.hub.handle(record, {"type": "subagents", "agents": [{"id": "late", "status": "running"}]})
        self.assertFalse(self.hub._save.isActive())
        self.assertNotIn("late", record.subagents)
        self.assertFalse(self.hub._change_timer.isActive())
        QTest.qWait(25)
        self.assertEqual(updates, [])

    def test_roster_recovers_when_a_dirty_entry_or_record_row_disappears(self):
        record = self.host._view
        self.hub.merge(record, {"id": "one", "status": "running"})
        self.hub.merge(record, {"id": "two", "status": "running"})
        self.hub.merge(record, {"id": "one", "activity": "准备结果"})
        self.hub._roster.sync({"two": self.hub.rowForId("two").fields})
        QTest.qWait(35)
        self.assertEqual(self.hub.rowForId("one").fields["activity"], "准备结果")
        self.hub.merge(record, {"id": "one", "activity": "已读文件"})
        del record.subagents["one"]
        QTest.qWait(35)
        self.assertIsNone(self.hub.rowForId("one"))
        self.assertEqual(self.hub.activeCount, 1)
        self.hub.merge(record, {"id": "two", "activity": "继续检查"})
        QTest.qWait(35)
        self.assertEqual(self.hub.rowForId("two").fields["activity"], "继续检查")

    def test_pane_updates_model_and_busy_state_without_refreshing_for_activity(self):
        record = self.host._view
        routes = [{"id": "first", "providerID": "provider"}, {"id": "second", "providerID": "provider"}]
        self.host.gateway = SimpleNamespace(models=lambda **_: routes)
        self.hub.merge(record, {"id": "child", "status": "running", "modelAlias": "first"})
        self.hub.open("child")
        self.assertTrue(self.hub.presentation.busy)
        changes, selections = [], []
        self.hub.presentation.chatChanged.connect(lambda: changes.append(self.hub.presentation.busy))
        self.hub.modelSelectionChanged.connect(lambda: selections.append(self.hub.modelSelection.copy()))
        self.hub.merge(record, {"id": "child", "activity": "读文件"})
        QTest.qWait(35)
        self.assertEqual(changes, [])
        self.assertEqual(selections, [])
        self.hub.merge(record, {"id": "child", "modelAlias": "second"})
        self.assertEqual(self.hub.modelSelection["alias"], "second")
        routes[1]["providerID"] = "updated"
        self.host.changed.emit()
        self.assertEqual(self.hub.modelSelection["provider"], "provider")
        QTest.qWait(35)
        self.assertEqual(self.hub.modelSelection["provider"], "updated")
        self.assertEqual(len(selections), 2)
        self.assertEqual(changes, [])
        self.hub.merge(record, {"id": "child", "status": "completed"})
        self.assertEqual(changes, [False])
        self.hub.presentation.status = "正在压缩上下文"
        self.hub._refresh_presentation_state()
        self.hub.presentation.status = ""
        self.hub._refresh_presentation_state()
        self.assertEqual(changes, [False, True, False])

    def test_live_child_mcp_tool_keeps_only_desktop_metadata(self):
        self.hub.owner = self.host._view
        self.hub._event({'type': 'tool', 'id': 'c', 'name': 'mcp__test__read', 'state': 'done',
                         'mcp': {'_meta': {'ui': {'token': 'hidden'}}, 'structuredContent': ['x\ud800', 10**20]}})
        tool = self.hub.messages[-1]['tools'][0]
        self.assertEqual(tool['mcp'], {'structuredContent': ['x�', str(10**20)]})

    def test_live_child_failure_keeps_request_details_with_partial_or_empty_output(self):
        failure = 'Provider failed [Umeko:12345678-1234-1234-1234-123456789abc]'
        for text in ('partial child response', ''):
            self.hub.messages = []
            self.hub._event({'type':'message','text':text,'error':True,
                             'errorMessage':failure,'stopReason':'error'})
            row = ChatModel.project(self.hub.messages)[-1]
            self.assertEqual(row['diagnosticId'], '12345678-1234-1234-1234-123456789abc')
            self.assertTrue(row['activity'][-1]['error'])
            if text:
                self.assertEqual(row['activity'][0]['text'], text)
                self.assertFalse(row['activity'][0]['error'])

    def test_cards_leave_tool_history_and_preserve_surrounding_tool_order(self):
        rows = ChatModel.project([{"role": "assistant", "text": "Delegating", "tools": [
            {"id": "read", "name": "read"},
            {"id": "subagent:a", "name": "subagent", "subagent": {"id": "a", "task": "Inspect"}},
            {"id": "bash", "name": "bash"}]}])
        self.assertEqual([step["kind"] for step in rows[0]["activity"]], ["text", "tools", "subagents", "tools"])
        self.assertEqual(rows[0]["activity"][2]["agents"][0]["id"], "a")
        self.assertEqual([tool["id"] for step in rows[0]["activity"] if step["kind"] == "tools" for tool in step["tools"]], ["read", "bash"])

    def test_reusable_roles_and_session_isolation_and_stale_status(self):
        record = self.host._view
        for i in range(4):
            self.hub.merge(record, {"id": str(i), "status": "running", "task": "Work"})
        self.assertEqual(self.hub.activeCount, 4)
        self.assertEqual(len({agent["avatarSlot"] for agent in self.hub.activeAgents}), 4)
        record.process = None
        self.hub.open("0")
        self.hub.loading = False
        self.hub.merge(record, {"id": "historical", "status": "completed", "outputFile": "/old.jsonl"})
        self.hub.selected_id = "historical"
        self.assertTrue(self.hub.send("Resume when full"))
        self.host._view = SessionState(id="other")
        self.host.viewChanged.emit()
        self.assertEqual(self.hub.activeCount, 0)
        self.assertEqual(self.hub.selected, {})
        cold = SessionState(id="parent")
        self.host._view = cold
        self.host.viewChanged.emit()
        self.assertEqual(self.hub.activeCount, 0)
        self.assertEqual(len(self.hub.agents), 5)
        self.assertTrue(all(agent["status"] != "running" for agent in self.hub.agents))

    def test_adjacent_launches_share_one_collection_without_reordering_other_work(self):
        child = lambda i: {"id": f"subagent:{i}", "name": "subagent", "subagent": {"id": str(i)}}
        source = [{"role": "assistant", "tools": [child(i) for i in range(6)]},
                  {"role": "assistant", "tools": [child(6), {"id": "read", "name": "read"}, child(7)]}]
        original = copy.deepcopy(source)
        steps = ChatModel.project(source)[0]["activity"]
        self.assertEqual([step["kind"] for step in steps], ["subagents", "tools", "subagents"])
        self.assertEqual([row["id"] for row in steps[0]["agents"]], list(map(str, range(7))))
        self.assertEqual(steps[2]["agents"][0]["id"], "7")
        self.assertEqual(source, original)

    def test_many_agents_have_stable_unique_role_numbers(self):
        record = self.host._view
        for i in range(40): self.hub.merge(record, {"id": str(i), "status": "running", "task": "Work"})
        names = {row["id"]: row["name"] for row in self.hub.agents}
        self.assertEqual(self.hub.activeCount, 40)
        self.assertEqual(len(set(names.values())), 40)
        self.assertEqual(names["1"], "小鞠知花 · 1")
        self.assertEqual(names["5"], "小鞠知花 · 2")
        self.hub.merge(record, {"id": "1", "status": "completed"})
        self.assertEqual({row["id"]: row["name"] for row in self.hub.agents}, names)

    def test_attachments_are_child_scoped_and_acknowledged_transactionally(self):
        import json
        from app.controller import Controller
        self.host._file_attachment = lambda url, **kwargs: Controller._file_attachment(self.host, url, **kwargs)
        record = self.host._view
        for identifier in ("a", "b"): self.hub.merge(record, {"id": identifier, "status": "running"})
        a = Path(self.directory.name)/"a file.txt"; a.write_text("a")
        b = Path(self.directory.name)/"b.txt"; b.write_text("b")
        late = Path(self.directory.name)/"late.txt"; late.write_text("late")
        self.hub.open("a"); self.hub.loading = False
        self.assertTrue(self.hub.addAttachments(json.dumps([a.as_uri()])))
        self.hub.open("b"); self.hub.loading = False
        self.assertEqual(self.hub.context["attachments"], [])
        self.assertTrue(self.hub.addAttachments(json.dumps([b.as_uri()])))
        self.hub.open("a"); self.hub.loading = False
        self.assertTrue(self.hub.send(""))
        payload = self.host._write_pi.call_args.args[0]
        self.assertIn(str(a.resolve()), payload["text"]); self.assertNotIn(str(b.resolve()), payload["text"])
        self.hub.handle(record, {"type":"subagent_command", "requestId":payload["requestId"], "ok":False})
        self.assertEqual(len(self.hub.context["attachments"]), 1)
        self.assertTrue(self.hub.send("inspect")); payload = self.host._write_pi.call_args.args[0]
        self.assertTrue(self.hub.addAttachments(json.dumps([late.as_uri()])))
        self.hub.setDraft("next message")
        self.hub.handle(record, {"type":"subagent_command", "requestId":payload["requestId"], "ok":True})
        self.assertEqual([row["name"] for row in self.hub.context["attachments"]], ["late.txt"])
        self.assertEqual(self.hub.context["draft"], "next message")
        self.assertFalse(record.attachments)

    def test_steering_ack_retains_failed_draft_and_never_enters_parent(self):
        record = self.host._view
        self.hub.merge(record, {"id": "child", "status": "running", "avatarSlot": 2})
        self.hub.open("child")
        self.hub.handle(record, {"type": "subagent_context", "id": "child", "messages": [{"role": "user", "text": "Original task"}]})
        self.assertTrue(self.hub.send("Only inspect alpha"))
        payload, routed = self.host._write_pi.call_args.args
        self.assertIs(routed, record)
        self.assertEqual((payload["type"], payload["action"], payload["id"]), ("subagent-command", "send", "child"))
        self.assertEqual(record.messages, [])
        self.hub.handle(record, {"type": "subagent_command", "id": "child", "requestId": payload["requestId"], "ok": False, "message": "Stopped"})
        self.assertEqual(self.hub.context["draft"], "Only inspect alpha")
        self.assertFalse(self.hub.context["pending"])
        self.assertTrue(self.hub.send("Try again"))
        payload = self.host._write_pi.call_args.args[0]
        self.hub.handle(record, {"type": "subagent_command", "id": "child", "requestId": payload["requestId"], "ok": True})
        self.assertEqual(self.hub.context["draft"], "")

    def test_queue_modes_controls_and_cross_child_editor_recovery(self):
        from app.message_attachments import attachment_prompt
        record = self.host._view
        for identifier in ("a", "b"): self.hub.merge(record, {"id": identifier, "status": "running"})
        self.hub.open("a"); self.hub.loading = False
        self.assertTrue(self.hub.send("after this task"))
        payload = self.host._write_pi.call_args.args[0]
        self.assertEqual(payload["mode"], "followUp")
        self.hub.handle(record, {"type": "subagent_command", "requestId": payload["requestId"], "ok": True})
        self.hub.handle(record, {"type": "subagent_queue", "id": "a", "items": [{"id": "queued-a", "text": "after this task", "mode": "followUp"}]})
        self.assertTrue(self.hub.steer("priority now"))
        priority = self.host._write_pi.call_args.args[0]
        self.assertEqual(priority["mode"], "interrupt")
        self.hub.handle(record, {"type": "subagent_command", "requestId": priority["requestId"], "ok": True})
        for method, action in [(self.hub.editQueued, "edit-queue"), (self.hub.removeQueued, "delete-queue"), (self.hub.steerQueued, "steer-queued")]:
            method("queued-a")
            command = self.host._write_pi.call_args.args[0]
            self.assertEqual((command["id"], command["action"], command["queueId"]), ("a", action, "queued-a"))
        self.assertTrue(self.hub.steer(""))
        self.assertEqual(self.host._write_pi.call_args.args[0]["action"], "promote-queue")
        self.hub.open("b"); self.hub.loading = False
        self.hub.setDraft("B's own draft")
        self.assertEqual(self.hub.queuedMessages, [])
        text = attachment_prompt("edited A", [{"kind": "file", "path": str(Path(self.directory.name)/"a.txt")}])
        self.hub.handle(record, {"type": "subagent_queue_edited", "id": "a", "item": {"id": "queued-a", "text": text}})
        self.assertEqual(self.hub.context["draft"], "B's own draft")
        self.hub.open("a"); self.hub.loading = False
        self.assertEqual(self.hub.context["draft"], "edited A")
        self.assertEqual(len(self.hub.context["attachments"]), 1)
        self.assertFalse(record.queue)

    def test_return_before_ack_keeps_text_and_attachments_once(self):
        import json
        from app.controller import Controller
        self.host._file_attachment = lambda url, **kwargs: Controller._file_attachment(self.host, url, **kwargs)
        record = self.host._view
        self.hub.merge(record, {"id": "child", "status": "running"})
        self.hub.open("child"); self.hub.loading = False
        attachment = Path(self.directory.name)/"queued.txt"; attachment.write_text("fixture")
        self.hub.addAttachments(json.dumps([attachment.as_uri()]))
        self.assertTrue(self.hub.send("restore once"))
        payload = self.host._write_pi.call_args.args[0]
        self.hub.handle(record, {"type": "subagent_queue_returned", "id": "child", "items": [{"id": payload["messageId"], "text": payload["text"]}]})
        self.hub.handle(record, {"type": "subagent_command", "requestId": payload["requestId"], "ok": True})
        self.assertEqual(self.hub.context["draft"], "restore once")
        self.assertEqual(len(self.hub.context["attachments"]), 1)
        notifications = []
        self.hub.queueChanged.connect(lambda: notifications.append(True))
        self.hub._publish()
        self.assertFalse(notifications, "Streaming a transcript must not rebuild queued widgets")

    def test_wrong_child_events_and_late_disk_reads_cannot_replace_selected_chat(self):
        record = self.host._view
        for child in ("a", "b"):
            self.hub.merge(record, {"id": child, "status": "running"})
        self.hub.open("a")
        self.hub.handle(record, {"type": "subagent_context", "id": "a", "messages": [{"role": "assistant", "text": "A"}]})
        generation = self.hub._generation
        self.hub.open("b")
        self.hub.handle(record, {"type": "subagent_context", "id": "b", "messages": [{"role": "assistant", "text": "B"}]})
        self.hub.handle(record, {"type": "subagent_event", "id": "a", "event": {"type": "delta", "text": "wrong"}})
        self.hub._loaded({"generation": generation, "messages": [{"role": "assistant", "text": "Old disk result"}]})
        self.assertEqual(self.hub.messages[-1]["text"], "B")
        self.hub.handle(record, {"type": "subagent_event", "id": "b", "event": {"type": "delta", "text": " updated"}})
        self.assertEqual(self.hub.messages[-1]["text"], "B updated")

    def test_live_message_and_row_limits_bound_ui_memory(self):
        record = self.host._view
        self.hub.merge(record, {"id": "a", "status": "running"})
        self.hub.open("a")
        for i in range(240):
            self.hub.handle(record, {"type": "subagent_event", "id": "a", "event": {"type": "user_start", "text": str(i)}})
        self.hub.handle(record, {"type": "subagent_event", "id": "a", "event": {"type": "delta", "text": "x" * 300000}})
        self.assertLessEqual(len(self.hub.messages), 200)
        self.assertLessEqual(len(self.hub.messages[-1]["text"]), 131072)
        self.assertTrue(self.hub.truncated)

    def test_open_during_kernel_start_defers_latest_watch_until_ready(self):
        record = self.host._view
        record.ready = False
        record.phase = "loading"
        record.action = "open"
        self.hub.merge(record, {"id": "a", "status": "completed"})
        self.hub.merge(record, {"id": "b", "status": "completed"})
        self.assertEqual([row["avatarSlot"] for row in self.hub.agents], [0, 1])
        self.hub.open("a")
        self.assertTrue(self.hub.loading)
        self.assertEqual(self.hub.error, "")
        self.hub.open("b")
        self.host._write_pi.reset_mock()
        record.ready = True
        self.hub.process_ready(record)
        self.assertFalse(self.host._write_pi.called)
        record.phase = "idle"
        self.hub.process_ready(record)
        calls = self.host._write_pi.call_args_list
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].args[0]["id"], "b")

    def test_disk_history_during_start_still_subscribes_before_resume(self):
        record = self.host._view
        record.ready, record.phase, record.action = False, "loading", "open"
        self.hub.merge(record, {"id": "child", "status": "completed", "outputFile": "/old.jsonl"})
        self.hub._load_file = Mock()
        self.hub.open("child")
        self.hub._load_file.assert_called_once_with("/old.jsonl")
        self.hub.loading = False
        self.assertTrue(self.hub.send("Continue here"))
        record.ready, record.phase = True, "idle"
        self.hub.process_ready(record)
        commands = [call.args[0] for call in self.host._write_pi.call_args_list if call.args[0].get("action") != "unwatch"]
        self.assertEqual([command["action"] for command in commands], ["watch", "send"])


if __name__ == "__main__":
    unittest.main()
