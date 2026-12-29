"""Unit tests for Issue #558: completion reliability, background subagent send unblocking,
always-sendable pending prompt queueing, prompt_queued reconciliation, and status sync."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ.setdefault("UMEKO_PET_TEST_MUTE", "1")

from PySide6.QtCore import QProcess, QUrl
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtTest import QSignalSpy

from tests.test_preview_channel import isolated_test_module, qt_application
from app.controller import Controller
from app.pi_sessions import SessionState
from app.storage import Store


def _live_process():
    proc = Mock()
    proc.state.return_value = QProcess.Running
    return proc


class CompletionAndAlwaysSendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_application()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="umeko-558-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.environment = patch.dict(os.environ, {
            "UMEKO_DATA_DIR": str(self.root / "profile"),
            "PI_CODING_AGENT_DIR": str(self.root / "agent"),
            "UMEKO_LANGUAGE": "zh",
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)
        seed = Store()
        seed.data["agent"]["agentDir"] = str(self.root / "agent")
        seed.data["ui"]["language"] = "zh"
        seed.data["desktop"]["composerSuggestions"] = False
        seed.data["providers"] = [{
            "id": "demo", "name": "Demo", "api": "openai", "baseUrl": "https://example.invalid",
            "key": "", "models": [{"alias": "demo-model", "upstream": "demo-model"}],
        }]
        seed.data.update(selectedProvider="demo", selectedModel="demo-model")
        seed.save()
        self.enterContext(patch("app.local_capabilities.LocalCapabilities.refresh", lambda _: None))
        self.controller = Controller(ROOT)
        self.addCleanup(self.controller.close)
        self.writes = []
        self.enterContext(patch.object(self.controller._pool, "write", side_effect=lambda rec, payload: self.writes.append((rec, payload))))
        self.record = SessionState(
            id="s-558", title="558", workspace=str(self.root),
            provider="demo", model="demo-model", ready=True, process=_live_process(),
        )
        self.controller._sessions.append({"id": "s-558", "title": "558", "file": "", "workspace": str(self.root)})
        self.controller.store.data["sessionMeta"]["s-558"] = {"unread": False}
        self.controller._pool.touch(self.record, current=True)
        self.controller.openSession("s-558")

    def test_stopped_widget_and_composer_start_clean_turns(self):
        c, rec = self.controller, self.record
        for warm in (True, False):
            for action in ("widget-notify", "prompt"):
                with self.subTest(warm=warm, action=action), patch.object(c, "_start_pi") as cold:
                    rec.process = _live_process() if warm else None
                    rec.ready, rec.stale, rec.subagents_active = warm, not warm, not warm
                    rec.phase, rec.cancelled, rec.stop_state = "idle", True, "stopped"
                    rec.stop_token = "pending"
                    self.assertFalse(c._command_pi("widget-notify", rec, notification={}))
                    self.assertTrue(rec.cancelled)
                    rec.stop_token = ""
                    ok = c.send("new input") if action == "prompt" else c._command_pi(
                        action, rec, notification={"id":"a"*32, "message":"hello", "data":{}, "widgetId":"inbox"})
                    self.assertTrue(ok)
                    self.assertFalse(rec.cancelled)
                    self.assertEqual(rec.stop_state, "")
                    payload = self.writes[-1][1] if warm else cold.call_args.args[1]
                    self.assertEqual(payload["type"], action)
                    rec.phase = "idle"

    def test_late_background_receipt_cannot_finish_new_turn(self):
        c, rec = self.controller, self.record
        self.assertTrue(c.send("second"))
        with patch.object(c._task_recovery, "clear_session") as clear:
            c._handle_pi_event(rec, {"type":"done", "action":"background-job-results"})
            self.assertEqual(rec.phase, "running")
            self.assertIsNotNone(rec.prompt_started)
            clear.assert_not_called()

    def test_passive_widget_preserves_terminal_status_and_recovery(self):
        c, rec = self.controller, self.record
        meta = c.store.data["sessionMeta"][rec.id]
        with patch.object(c._task_recovery, "clear_session") as clear, patch.object(c, "_start_pi"):
            for state in ("stop_failed", "stop_timed_out", "stopped"):
                for warm in (True, False):
                    rec.process, rec.ready = _live_process() if warm else None, warm
                    rec.stop_state, rec.cancelled = state, True
                    meta["lastTurn"] = {"state": state, "detail": "prior"}
                    self.assertTrue(c._command_pi("widget-notify", rec, notification={
                        "id":"b"*32, "widgetId":"test", "message":"silent", "data":{}, "wake":False}))
                    self.assertIsNone(rec.prompt_started)
                    c._handle_pi_event(rec, {"type":"done", "action":"widget-notify"})
                    self.assertEqual(rec.phase, "idle")
                    self.assertEqual(rec.stop_state, state)
                    self.assertEqual(meta["lastTurn"], {"state":state, "detail":"prior"})
                    clear.assert_not_called()

    def test_workspace_dispatch_error_is_reported_on_expiry(self):
        c, rec = self.controller, self.record
        group = c.sessionGroup
        group.aliases[rec.id] = "member"
        with patch.object(group, "sessions", return_value={rec.id: {"id":rec.id}}), patch.object(
                c, "_command_pi", side_effect=OSError("offline")):
            group.enqueue(rec.id, {"author":"user", "id":2, "text":"hello", "files":[]}, "chain")
            group.drain()
            item = next(iter(group.outbox.values()))
            self.assertEqual(item["failures"], 1)
            item["expires"] = 0
            group.drain()
            self.assertEqual(group.failed_deliveries[-1]["sequence"], 2)
            self.assertFalse(group.outbox)

    def test_removed_member_reports_inflight_delivery(self):
        c, rec = self.controller, self.record
        group = c.sessionGroup
        notices = []
        c.toast.connect(notices.append)
        group.aliases[rec.id] = "member"
        with patch.object(group, "sessions", return_value={rec.id: {"id":rec.id}}), patch.object(
                c, "_command_pi", return_value=True), patch.object(group, "reload_member"):
            group.enqueue(rec.id, {"author":"user", "id":3, "text":"hello", "files":[]}, "chain")
            key = next(iter(group.outbox))
            group.drain()
            self.assertFalse(group.outbox)
            self.assertIn(key, group.inflight)
            group.set_member(rec.id, remove=True)
            self.assertFalse(group.inflight)
            self.assertEqual(group.failed_deliveries[-1]["id"], key)
            self.assertIn("移除", notices[-1])
            self.assertFalse(group.timer.isActive())

    def test_removed_member_reports_pending_retry(self):
        c, rec = self.controller, self.record
        group = c.sessionGroup
        notices = []
        c.toast.connect(notices.append)
        group.aliases[rec.id] = "member"
        with patch.object(group, "sessions", return_value={rec.id: {"id":rec.id}}), patch.object(
                c, "_command_pi", return_value=False), patch.object(group, "reload_member"):
            group.enqueue(rec.id, {"author":"user", "id":3, "text":"hello", "files":[]}, "chain")
            group.drain()
            key = next(iter(group.outbox))
            self.assertIn("retryAt", group.outbox[key])
            group.set_member(rec.id, remove=True)
            self.assertFalse(group.outbox)
            self.assertEqual(group.failed_deliveries[-1]["id"], key)
            self.assertIn("移除", group.failed_deliveries[-1]["error"])
            self.assertIn("移除", notices[-1])
            self.assertFalse(group.timer.isActive())

    def test_workspace_cancelled_receipts_back_off_then_report(self):
        self.check_workspace_backoff("cancelled")

    def test_workspace_failed_receipts_back_off_then_report(self):
        self.check_workspace_backoff("failed")

    def check_workspace_backoff(self, status):
        c, rec = self.controller, self.record
        group = c.sessionGroup
        group.aliases[rec.id] = "member"
        notices = []
        c.toast.connect(notices.append)
        with patch.object(group, "sessions", return_value={rec.id: {"id":rec.id}}), patch.object(
                c, "_command_pi", return_value=True) as command, patch("app.session_group.time") as clock:
            clock.monotonic.return_value = 10
            group.enqueue(rec.id, {"author":"user", "id":1, "text":"hello", "files":[]}, "chain")
            key = next(iter(group.outbox))
            for attempt, delay in enumerate((1, 2, 4, 0), 1):
                group.drain()
                group.observe(rec, {"type":"widget_delivery", "id":key, "status":status, "error":"offline"})
                clock.monotonic.return_value += delay - 0.1
                group.drain()
                self.assertEqual(command.call_count, attempt)
                clock.monotonic.return_value += 0.1
            self.assertFalse(group.outbox)
            self.assertEqual(group.failed_deliveries[-1]["status"], "failed")
            self.assertIn("offline", notices[-1])
            self.assertFalse(group.timer.isActive())

    def test_workspace_messages_wait_for_delivery_after_stop(self):
        c, rec = self.controller, self.record
        group = c.sessionGroup
        group.aliases[rec.id] = "member"
        with patch.object(group, "sessions", return_value={rec.id: {"id": rec.id}}), patch.object(
                c, "_command_pi", return_value=True) as command:
            for warm in (True, False):
                for author in ("user", "agent:sender"):
                    rec.process, rec.ready = _live_process() if warm else None, warm
                    rec.phase, rec.cancelled = "running", True
                    group.enqueue(rec.id, {"author":author, "id":1, "text":"hello", "files":[]}, "chain")
                    key = next(iter(group.outbox))
                    group.drain()
                    command.assert_not_called()
                    rec.phase = "idle"
                    for attempt, status in enumerate(("cancelled", "failed", "delivered"), 1):
                        if attempt > 1:
                            self.assertIn("retryAt", group.outbox[key])
                            group.outbox[key]["retryAt"] = 0
                        group.drain()
                        group.drain()
                        self.assertEqual(command.call_count, attempt)
                        data = command.call_args.kwargs["notification"]["data"]
                        self.assertEqual(data["source"], author.split(":")[0])
                        group.observe(rec, {"type":"widget_delivery", "id":key, "status":status})
                        self.assertEqual(key in group.outbox, status != "delivered")
                    command.reset_mock()

    def test_stale_ready_session_with_active_subagents_still_accepts_prompts_and_defers_retire(self):
        c = self.controller
        rec = self.record
        rec.stale = True
        rec.subagents_active = True
        rec.draft = "keep working while subagent runs"

        with patch.object(c._pool, "retire") as retire:
            ok = c.send("keep working while subagent runs")
            self.assertTrue(ok)
            retire.assert_not_called()

        self.assertTrue(rec.stale, "stale must stay set until subagents finish")
        self.assertEqual(rec.phase, "running")
        self.assertEqual(rec.draft, "")
        self.assertEqual(len(rec.messages), 2)
        self.assertEqual(self.writes[-1][1]["type"], "prompt")
        self.assertEqual(self.writes[-1][1]["text"], "keep working while subagent runs")

    def test_subagent_approval_does_not_block_main_send_while_main_approval_blocks_and_rolls_back(self):
        c = self.controller
        rec = self.record
        toasts = []
        c.toast.connect(toasts.append)

        # 1. Background subagent pending approval MUST NOT block main chat prompt!
        rec.approval = {"id": "sub-req-1", "method": "confirm", "title": "Child write?", "subagent": True}
        self.assertTrue(c.send("main chat works during subagent approval"))
        self.assertEqual(rec.phase, "running")
        self.assertEqual(self.writes[-1][1]["type"], "prompt")
        self.assertEqual(rec.approval.get("id"), "sub-req-1", "subagent approval must remain pending")

        # Finish turn back to idle.
        c._handle_pi_event(rec, {"type": "done", "action": "prompt"})
        self.assertEqual(rec.phase, "idle")
        self.assertEqual(rec.approval.get("id"), "sub-req-1")

        # 2. Main-session approval MUST block main chat prompt, roll back optimistic bubbles, and toast!
        before_count = len(rec.messages)
        rec.approval = {"id": "main-req-1", "method": "confirm", "title": "Main write?"}
        rec.draft = "blocked by main approval"
        self.assertFalse(c.send("blocked by main approval"))
        self.assertEqual(len(rec.messages), before_count, "no orphaned optimistic bubbles allowed")
        self.assertFalse(rec.optimistic_user)
        self.assertEqual(rec.draft, "blocked by main approval")
        self.assertTrue(any("确认" in msg for msg in toasts), toasts)

    def test_command_pi_failure_rolls_back_optimistic_bubbles_cleanly(self):
        c = self.controller
        rec = self.record
        rec.draft = "will fail to start"
        toasts = []
        c.toast.connect(toasts.append)
        with patch.object(c, "_command_pi", return_value=False):
            self.assertFalse(c.send("will fail to start"))
        self.assertEqual(rec.messages, [], "optimistic user + empty assistant bubbles must be rolled back")
        self.assertFalse(rec.optimistic_user)
        self.assertEqual(rec.draft, "will fail to start")
        self.assertTrue(toasts, "user must see a clear toast when send fails")

    def test_prompt_queued_reconciles_optimistic_bubbles_before_and_after_report_delta(self):
        c = self.controller
        rec = self.record

        # Case A: prompt_queued arrives BEFORE any subagent report delta.
        rec.messages = [
            {"role": "user", "text": "crossed msg", "error": False},
            {"role": "assistant", "text": "", "error": False},
        ]
        rec.optimistic_user = True
        rec.phase = "running"
        c._handle_pi_event(rec, {"type": "prompt_queued", "text": "crossed msg", "messageId": "m1"})
        self.assertEqual(rec.messages, [])
        self.assertFalse(rec.optimistic_user)

        # Case B: subagent report delta ALREADY wrote into the optimistic assistant bubble before prompt_queued!
        rec.messages = [
            {"role": "user", "text": "crossed msg 2", "error": False},
            {"role": "assistant", "text": "Subagent report content", "error": False},
        ]
        rec.optimistic_user = True
        c._handle_pi_event(rec, {"type": "prompt_queued", "text": "crossed msg 2", "messageId": "m2"})
        # Premature user bubble removed, subagent report assistant message preserved!
        self.assertEqual(rec.messages, [{"role": "assistant", "text": "Subagent report content", "error": False}])
        self.assertFalse(rec.optimistic_user)
        # Later user_start renders cleanly AFTER the report!
        c._handle_pi_event(rec, {"type": "user_start", "text": "crossed msg 2", "timestamp": 12345})
        self.assertEqual([m["role"] for m in rec.messages], ["assistant", "user", "assistant"])
        self.assertEqual(rec.messages[1]["text"], "crossed msg 2")

    def test_messages_submitted_during_loading_working_operation_and_stop_queue_and_auto_dispatch(self):
        c = self.controller
        rec = self.record
        editor_events = []
        c.editorText.connect(editor_events.append)

        # 1. Queue two messages while phase == "working" (e.g. inspect/open).
        rec.phase = "working"
        rec.action = "inspect"
        rec.draft = "first queued"
        self.assertTrue(c.send("first queued"))
        self.assertEqual(rec.draft, "")
        self.assertEqual(editor_events[-1], "")

        rec.draft = "second queued"
        self.assertTrue(c.send("second queued"))
        self.assertEqual([item["text"] for item in c.queuedMessages], ["first queued", "second queued"])

        # Edit and remove work on locally queued pending prompts.
        first_id, second_id = c.queuedMessages[0]["id"], c.queuedMessages[1]["id"]
        c.removeQueued(second_id)
        self.assertEqual([item["text"] for item in c.queuedMessages], ["first queued"])
        c.editQueued(first_id)
        self.assertEqual(c.queuedMessages, [])
        self.assertEqual(rec.draft, "first queued")

        # Re-queue two messages and complete working -> auto-dispatches first, flushes second into running Pi!
        self.assertTrue(c.send("auto-1"))
        self.assertTrue(c.send("auto-2"))
        self.assertEqual(len(c.queuedMessages), 2)
        self.writes.clear()
        c._handle_pi_event(rec, {"type": "done", "action": "inspect"})
        self.app.processEvents()
        self.assertEqual(rec.phase, "running")
        sent_types_and_texts = [(p["type"], p["text"]) for _, p in self.writes]
        self.assertEqual(sent_types_and_texts, [("prompt", "auto-1"), ("follow-up", "auto-2")])
        self.assertEqual(rec.pending_prompts, [])

        # 2. Queue during cold loading (action == "prompt", ready == False) -> flushes immediately on ready!
        c._handle_pi_event(rec, {"type": "done", "action": "prompt"})
        self.writes.clear()
        rec.ready = False
        rec.phase = "loading"
        rec.action = "prompt"
        self.assertTrue(c.send("during-cold-load"))
        self.assertEqual([item["text"] for item in c.queuedMessages], ["during-cold-load"])
        c._handle_pi_event(rec, {"type": "ready"})
        self.assertEqual(rec.phase, "running")
        self.assertEqual([(p["type"], p["text"]) for _, p in self.writes], [("follow-up", "during-cold-load")])
        self.assertEqual(rec.pending_prompts, [])

        # 3. Queue during stop_token -> auto-dispatches after done!
        self.writes.clear()
        rec.stop_token = "tok-1"
        rec.cancelled = True
        self.assertTrue(c.send("after-stop-1"))
        self.assertTrue(c.send("after-stop-2"))
        self.assertEqual(rec.draft, "")
        self.assertEqual(rec.prompt_after_stop, ("after-stop-1", False))
        self.assertEqual(len(c.queuedMessages), 2)
        c._handle_pi_event(rec, {"type": "done", "action": "prompt"})
        self.app.processEvents()
        self.assertEqual([(p["type"], p["text"]) for _, p in self.writes], [("prompt", "after-stop-1"), ("follow-up", "after-stop-2")])

        # 4. Queue during record.operation (e.g. MCP save) -> dispatches when operation finishes!
        c._handle_pi_event(rec, {"type": "done", "action": "prompt"})
        self.writes.clear()
        rec.operation = True
        self.assertTrue(c.send("during-mcp-save"))
        self.assertEqual(len(c.queuedMessages), 1)
        rec.operation = False
        c._schedule_pending_prompts(rec)
        self.app.processEvents()
        self.assertEqual([(p["type"], p["text"]) for _, p in self.writes], [("prompt", "during-mcp-save")])

    def test_minor_sync_gaps_agent_run_approvals_and_running_actions(self):
        c = self.controller
        rec = self.record

        # 1. Background session receiving agent_run MUST emit chatChanged!
        bg = SessionState(id="bg-1", title="Background", workspace=str(self.root), ready=True, process=_live_process())
        c._pool.touch(bg)
        spy = QSignalSpy(c.chatChanged)
        c._handle_pi_event(bg, {"type": "agent_run"})
        self.assertEqual(bg.phase, "running")
        self.assertGreaterEqual(spy.count(), 1, "background agent_run must notify sidebar via chatChanged")

        # 2. agent_run must transition phase to running even when record.operation is active!
        op_rec = SessionState(id="op-1", title="Op", workspace=str(self.root), ready=True, process=_live_process())
        op_rec.operation = True
        c._pool.touch(op_rec)
        c._handle_pi_event(op_rec, {"type": "agent_run"})
        self.assertEqual(op_rec.phase, "running")

        # 3. respondApproval and respondPiDialog must emit chatChanged!
        rec.approval = {"id": "ap-1", "method": "confirm", "title": "Confirm?"}
        spy_ap = QSignalSpy(c.chatChanged)
        c.respondApproval(True)
        self.assertGreaterEqual(spy_ap.count(), 1)
        self.assertEqual(rec.approval, {})

        rec.approval = {"id": "ap-2", "method": "input", "title": "Enter value"}
        spy_dlg = QSignalSpy(c.chatChanged)
        c.respondPiDialog("ok")
        self.assertGreaterEqual(spy_dlg.count(), 1)
        self.assertEqual(rec.approval, {})

        # 4. Controller.running includes resume-model and staged-continue!
        for action in ("resume-model", "staged-continue"):
            rec.phase = "loading"
            rec.action = action
            rec.prompt_started = time.monotonic()
            self.assertTrue(c.running, f"Controller.running must be True for {action}")

    def test_task_status_compact_waiting_subagent_and_english_dictionary(self):
        # Verify english.js remains valid JSON and maps the new compact label.
        raw = (ROOT / "app/qml/english.js").read_text(encoding="utf-8")
        dictionary = json.loads(raw[raw.index("{"):])
        self.assertEqual(dictionary["等待子代理"], "Waiting for subagent")

        engine = QQmlEngine()
        engine.addImportPath(str(ROOT / "app/qml"))
        engine.rootContext().setContextProperty("backend", self.controller)
        component = QQmlComponent(engine, QUrl.fromLocalFile(str(ROOT / "app/qml/TaskStatus.qml")))
        item = component.createWithInitialProperties({
            "compact": True,
            "status": {"state": "running", "waitingSubagent": True, "elapsed": 5},
        })
        self.assertIsNotNone(item, "\n".join(e.toString() for e in component.errors()))
        self.assertEqual(item.property("label"), "等待子代理")
        self.controller.store.data["ui"]["language"] = "en"
        self.controller.appearanceChanged.emit()
        self.app.processEvents()
        self.assertEqual(item.property("label"), "Waiting for subagent")
        item.deleteLater()
        engine.deleteLater()

    def test_multi_item_pending_prompts_under_send_now_do_not_abort_first_item(self):
        c = self.controller
        rec = self.record
        c.store.data["desktop"]["runningInputDelivery"] = "sendNow"

        # Warm case: 2 messages queued during working under sendNow -> prompt + follow-up (NEVER steer!).
        rec.phase = "working"
        rec.action = "inspect"
        self.assertTrue(c.send("first under sendNow"))
        self.assertTrue(c.send("second under sendNow"))
        self.writes.clear()
        c._handle_pi_event(rec, {"type": "done", "action": "inspect"})
        self.app.processEvents()
        self.assertEqual(
            [(p["type"], p["text"]) for _, p in self.writes],
            [("prompt", "first under sendNow"), ("follow-up", "second under sendNow")],
        )

        # Cold case: item 1 dispatches via fresh start (ready==False) -> item 2 flushes on ready as follow-up, NOT steer!
        c._handle_pi_event(rec, {"type": "done", "action": "prompt"})
        rec.process = None
        rec.ready = False
        rec.phase = "working"
        rec.action = "inspect"
        self.assertTrue(c.send("cold-1"))
        self.assertTrue(c.send("cold-2"))
        self.writes.clear()
        started = []
        def fake_start(record, payload, plugin_policy=None):
            started.append(payload)
            record.process = _live_process()
        with patch.object(c, "_start_pi", side_effect=fake_start):
            c._handle_pi_event(rec, {"type": "done", "action": "inspect"})
            self.app.processEvents()
        self.assertEqual([(p["type"], p["text"]) for p in started], [("prompt", "cold-1")])
        self.assertEqual(rec.phase, "loading")
        c._handle_pi_event(rec, {"type": "ready"})
        self.assertEqual(
            [(p["type"], p["text"]) for _, p in self.writes],
            [("follow-up", "cold-2")],
        )

        # Loading prompt case: 2 messages queued while an existing cold prompt is still loading under sendNow
        # -> at most the first steers, the second follows without aborting the first!
        c._handle_pi_event(rec, {"type": "done", "action": "prompt"})
        rec.ready = False
        rec.phase = "loading"
        rec.action = "prompt"
        self.assertTrue(c.send("loading-steer-1"))
        self.assertTrue(c.send("loading-follow-2"))
        self.writes.clear()
        c._handle_pi_event(rec, {"type": "ready"})
        self.assertEqual(
            [(p["type"], p["text"]) for _, p in self.writes],
            [("steer", "loading-steer-1"), ("follow-up", "loading-follow-2")],
        )

    def test_done_with_inflight_followup_defers_stale_retire_avoids_failed_duplication_and_guards_user_start(self):
        c = self.controller
        rec = self.record

        # 1. stale + done + unacked in-flight follow-up defers retire until resolved!
        rec.phase = "running"
        rec.action = "prompt"
        rec.stale = True
        self.assertTrue(c.send("inflight-stale-msg"))
        self.assertTrue(rec.inflight_sends)
        with patch.object(c._pool, "retire") as retire:
            c._handle_pi_event(rec, {"type": "done", "action": "prompt"})
            retire.assert_not_called()
        # When Node rejects it (or once cleared), stale retirement proceeds cleanly.
        mid = next(iter(rec.inflight_sends))
        with patch.object(c._pool, "retire") as retire:
            c._handle_pi_event(rec, {"type": "queue_rejected", "messageId": mid, "text": "inflight-stale-msg", "message": "stopped"})
            retire.assert_called_once_with(rec)
        rec.stale = False
        rec.draft = ""

        # 2. failed + done (non-cancelled, live ready process) + unacked in-flight follow-up must NOT duplicate into draft!
        rec.phase = "running"
        rec.action = "prompt"
        rec.failed = True
        rec.cancelled = False
        self.assertTrue(c.send("inflight-after-fail"))
        self.assertEqual(rec.draft, "")
        c._handle_pi_event(rec, {"type": "done", "action": "prompt"})
        self.assertEqual(rec.draft, "", "in-flight follow-up must not be duplicated into composer while bridge may promote it")
        # Promoted agent_run + user_start clears inflight_sends cleanly.
        c._handle_pi_event(rec, {"type": "agent_run"})
        c._handle_pi_event(rec, {"type": "user_start", "text": "inflight-after-fail"})
        self.assertEqual(rec.inflight_sends, {})
        c._handle_pi_event(rec, {"type": "done", "action": "prompt"})

        # 3. user_start("msg 2") arriving while "msg 3" optimistic bubble is active must NOT hijack "msg 3"!
        rec.messages = [
            {"role": "user", "text": "msg 3", "error": False},
            {"role": "assistant", "text": "", "error": False},
        ]
        rec.optimistic_user = True
        rec.phase = "running"
        c._handle_pi_event(rec, {"type": "user_start", "text": "msg 2", "timestamp": 111})
        self.assertTrue(rec.optimistic_user, "optimistic_user must remain True until msg 3 is rolled back")
        self.assertEqual([m["text"] for m in rec.messages if m["role"] == "user"], ["msg 2", "msg 3"])
        c._handle_pi_event(rec, {"type": "delta", "text": "reply to msg 2"})
        c._handle_pi_event(rec, {"type": "prompt_queued", "text": "msg 3"})
        self.assertFalse(rec.optimistic_user)
        self.assertEqual(
            [(m["role"], m["text"]) for m in rec.messages],
            [("user", "msg 2"), ("assistant", "reply to msg 2")],
        )

    def test_start_failure_restores_pending_prompts_rollback_cleans_pending_session_and_attachments_preserve_metadata(self):
        c = self.controller
        rec = self.record

        # I5: _restore_pending_prompts preserves remote attachment metadata and exact image payloads.
        remote_att = {"id": "r1", "name": "doc.pdf", "path": "/remote/doc.pdf", "kind": "file", "remotePath": "/srv/doc.pdf", "source": "remote"}
        img_no_data = {"id": "i1", "name": "a.png", "path": str(self.root / "a.png"), "kind": "image"}
        img_with_data = {"id": "i2", "name": "b.png", "path": str(self.root / "b.png"), "kind": "image", "data": "YmFzZTY0", "mime": "image/png"}
        rec.phase = "working"
        rec.attachments = [remote_att, img_no_data, img_with_data]
        self.assertTrue(c.send("keep metadata"))
        self.assertEqual(rec.attachments, [])
        # M1: pending_prompts is included in _recovery_queued_snapshot!
        snap = c._recovery_queued_snapshot(rec)
        self.assertTrue(any(item["text"] == "keep metadata" for item in snap))

        # I2: _pi_start_failed restores pending_prompts back to composer draft + attachments cleanly.
        c._pi_start_failed(rec, RuntimeError("boom"), None)
        self.assertEqual(rec.pending_prompts, [])
        self.assertIsNone(rec.prompt_after_stop)
        self.assertEqual(rec.draft, "keep metadata")
        by_name = {item["name"]: item for item in rec.attachments}
        self.assertEqual(by_name["doc.pdf"].get("remotePath"), "/srv/doc.pdf")
        self.assertNotIn("data", by_name["a.png"])
        self.assertEqual(by_name["b.png"].get("data"), "YmFzZTY0")

        # I4: rollback on a fresh unsaved draft removes temporary pending-* from _sessions and sessionMeta.
        fresh = c._new_view(str(self.root))
        c._activate(fresh)
        fresh.draft = "unsaved fail"
        pending_id = "pending-" + fresh.key
        with patch.object(c, "_command_pi", return_value=False):
            self.assertFalse(c.send("unsaved fail"))
        self.assertEqual(fresh.id, "")
        self.assertFalse(any(row.get("id") == pending_id for row in c._sessions))
        self.assertNotIn(pending_id, c.store.data["sessionMeta"])

        # B1: flushed pending_prompts retains quoteMem payload!
        c.openSession("s-558")
        rec.draft = ""
        rec.attachments = []
        rec.phase = "working"
        rec.action = "inspect"
        with patch.object(c.quoteMem, "client", return_value={"url": "http://127.0.0.1:8181", "data": "/d", "hooks": "/h", "instance": "i1"}):
            self.assertTrue(c.send("remember this"))
            self.writes.clear()
            c._handle_pi_event(rec, {"type": "done", "action": "inspect"})
            self.app.processEvents()
        self.assertEqual(self.writes[-1][1]["type"], "prompt")
        self.assertEqual(self.writes[-1][1].get("quoteMem", {}).get("text"), "remember this")


def load_tests(loader, tests, pattern):
    if __name__ == "__main__":
        return tests

    class Isolated(unittest.TestCase):
        def runTest(self):
            isolated_test_module(self, Path(__file__))

    return unittest.TestSuite([Isolated()])


if __name__ == "__main__":
    unittest.main()
