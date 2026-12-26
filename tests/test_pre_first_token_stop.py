"""Unit tests for Issue #555: pre-first-token stop, loading-phase stop, OSError resilience, escalation, and plugin stop."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ.setdefault("UMEKO_PET_TEST_MUTE", "1")

from PySide6.QtCore import QCoreApplication, QTimer
from app.controller import Controller
from app.controller_runtime import FORCE_STOP_ESCALATION_GRACE_S


def _make_controller(profile: Path, workspace: Path, agent: Path) -> Controller:
    for folder in (profile, workspace, agent):
        folder.mkdir(parents=True, exist_ok=True)
    (profile / "settings.json").write_text(json.dumps({
        "agent": {"agentDir": str(agent), "outputLimitDefaultVersion": 1},
        "server": {"keys": []},
        "workspace": str(workspace),
        "ui": {"language": "zh", "lineSpacing": "standard"},
    }), encoding="utf-8")
    with patch("app.controller.Controller.loadNativeIndex", lambda self: None), \
            patch("app.provider_plugins.BundledProviders.sync", return_value=[]):
        ctrl = Controller(ROOT)
    ctrl.store.data.update(
        providers=[{
            "id": "fixture-provider",
            "name": "Fixture",
            "api": "openai",
            "baseUrl": "http://127.0.0.1:1/v1",
            "key": "offline-fixture",
            "models": [{"upstream": "fixture-model", "alias": "fixture-model"}],
        }],
        selectedProvider="fixture-provider",
        selectedModel="fixture-model",
    )
    return ctrl


class PreFirstTokenStopControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="umeko-stop-555-")
        self.base = Path(self.temp.name).resolve()
        self.profile = self.base / "profile"
        self.workspace = self.base / "workspace"
        self.agent = self.base / "agent"
        self.env = patch.dict(os.environ, {
            "UMEKO_DATA_DIR": str(self.profile),
            "PI_CODING_AGENT_DIR": str(self.agent),
        })
        self.env.start()
        self.b = _make_controller(self.profile, self.workspace, self.agent)
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        self.b.close()
        self.app.processEvents()
        self.env.stop()
        self.temp.cleanup()

    def _setup_running_record(self, *, phase="running", ready=True, optimistic_user=False, optimistic_composer_prompt=False):
        record = self.b._view
        record.id = "sess-" + uuid.uuid4().hex[:8]
        record.action = "prompt"
        record.phase = phase
        record.ready = ready
        record.tool_status = "正在加载 Pi" if phase == "loading" else "正在生成"
        record.failed = False
        record.cancelled = False
        record.stop_token = ""
        record.stop_state = ""
        record.stop_detail = ""
        record.stop_requested_at = 0.0
        record.prompt_started = time.monotonic() - 3
        record.optimistic_user = optimistic_user
        record.optimistic_composer_prompt = optimistic_composer_prompt
        record.messages = [
            {"role": "user", "text": "帮我分析这段代码", "error": False},
            {"role": "assistant", "text": "", "error": False},
        ]
        self.b._pool.touch(record, current=True)
        return record

    def test_stop_immediately_updates_tool_status_and_blocks_stale_overrides(self):
        record = self._setup_running_record(phase="running")
        with patch.object(self.b._pool, "write") as write:
            self.b._stop(record)
            write.assert_called_once_with(record, {"type": "abort"})

        self.assertTrue(record.cancelled)
        self.assertEqual(record.stop_state, "stop_requested")
        self.assertEqual(record.tool_status, "正在停止")
        self.assertTrue(record.stop_token)
        self.assertEqual(self.b._turn_status(record)["state"], "stopping")

        # Stale pre-first-token events arriving after stop must NOT revert tool_status or phase.
        self.b._handle_pi_event(record, {"type": "status", "text": "正在准备本地 OCR 组件…"})
        self.assertEqual(record.tool_status, "正在停止")
        self.b._handle_pi_event(record, {"type": "ready"})
        self.assertEqual(record.tool_status, "正在停止")
        self.b._handle_pi_event(record, {"type": "stop_state", "state": "cleaning"})
        self.assertEqual(record.stop_state, "stopping")
        self.assertEqual(record.tool_status, "正在清理进程")

        self.b._handle_pi_event(record, {"type": "done"})
        self.assertEqual(record.phase, "idle")
        self.assertEqual(record.tool_status, "")
        self.assertEqual(record.stop_token, "")
        self.assertFalse(record.busy)

    def test_stop_during_loading_cold_start_retires_restores_prompt_and_emits_exit(self):
        record = self._setup_running_record(
            phase="loading", ready=False, optimistic_user=True, optimistic_composer_prompt=True
        )
        record.warm_command = {"type": "prompt", "text": "帮我分析这段代码"}
        fake_proc = SimpleNamespace(state=lambda: 2, kill=lambda: None, write=lambda data: len(data))
        record.process = fake_proc
        self.addCleanup(setattr, record, "process", None)
        observed = []
        self.b._pool.event.connect(lambda rec, evt: observed.append((rec, evt)))

        def fake_retire(rec):
            rec.process = None
            rec.ready = False

        with patch.object(self.b._pool, "retire", side_effect=fake_retire) as retire:
            self.b._stop(record)
            retire.assert_called_once_with(record)

        self.assertEqual(record.phase, "idle")
        self.assertFalse(record.busy)
        self.assertEqual(record.tool_status, "")
        self.assertIsNone(record.warm_command)
        self.assertFalse(record.failed)
        self.assertEqual(record.draft, "帮我分析这段代码")
        self.assertEqual(record.messages, [])
        self.assertTrue(any(rec is record and evt.get("type") == "exit" and evt.get("stopped") is True for rec, evt in observed))
        self.assertEqual(self.b.store.data["sessionMeta"][record.id]["lastTurn"]["state"], "stopped")

    def test_stop_during_loading_non_composer_prompt_never_dumps_into_draft(self):
        record = self._setup_running_record(
            phase="loading", ready=False, optimistic_user=True, optimistic_composer_prompt=False
        )
        record.draft = ""
        record.messages[0]["text"] = "[internal auto-resume prompt]"
        self.b._stop(record)
        self.assertEqual(record.phase, "idle")
        self.assertFalse(record.busy)
        self.assertEqual(record.messages, [])
        self.assertEqual(record.draft, "", "Non-composer/auto-resume prompt must never be dumped into composer draft")

    def test_stop_while_waiting_in_pending_pi_starts_emits_bus_exit_and_restores_composer_prompt(self):
        record = self._setup_running_record(
            phase="loading", ready=False, optimistic_user=True, optimistic_composer_prompt=True
        )
        record.process = None
        self.b._pending_pi_starts = [(record, {"type": "prompt", "text": "帮我分析这段代码"}, None)]
        observed = []
        self.b._pool.event.connect(lambda rec, evt: observed.append((rec, evt)))

        with patch.object(self.b._pool, "retire") as retire:
            self.b._stop(record)
            retire.assert_not_called()

        self.assertEqual(self.b._pending_pi_starts, [])
        self.assertEqual(record.phase, "idle")
        self.assertFalse(record.busy)
        self.assertFalse(record.failed)
        self.assertEqual(record.draft, "帮我分析这段代码")
        self.assertEqual(record.messages, [])
        self.assertTrue(any(rec is record and evt.get("type") == "exit" and evt.get("stopped") is True for rec, evt in observed))
        self.assertEqual(self.b.store.data["sessionMeta"][record.id]["lastTurn"]["state"], "stopped")

    def test_plugin_session_cancel_while_waiting_in_pending_pi_starts_finishes_run_cleanly(self):
        from app.plugin_sessions import PluginSessions
        host = self.b.desktopPlugins._host_services
        if host._sessions is None:
            host._sessions = PluginSessions(host)
        service = host._sessions
        record = self._setup_running_record(phase="loading", ready=False, optimistic_user=False)
        record.process = None
        self.b._pending_pi_starts = [(record, {"type": "prompt", "text": "plugin prompt"}, {"model": "fixture-model"})]
        run_id = uuid.uuid4().hex
        run = {
            "runId": run_id,
            "requestId": "req-wait-1",
            "record": record,
            "content": "plugin prompt",
            "disposition": "started",
            "status": "running",
            "assistantMessages": [],
            "waiters": [],
            "error": "",
        }
        service.runs[run_id] = run
        service.active[record.key] = run_id

        service.cancel(record, run_id)

        self.assertEqual(self.b._pending_pi_starts, [])
        self.assertEqual(record.phase, "idle")
        self.assertEqual(run["status"], "cancelled")
        self.assertNotIn(record.key, service.active)

    def test_stop_survives_oserror_in_recovery_and_restore_queued_and_still_arms_watchdog(self):
        record = self._setup_running_record(phase="running")
        record.resume_queued_inputs = [{"text": "queued follow-up", "mode": "followUp"}]
        scheduled = []

        def fake_single_shot(ms, *args):
            scheduled.append((ms, args))

        with patch.object(self.b._pool, "write") as write, \
                patch.object(self.b._task_recovery, "clear_session", side_effect=OSError("disk locked")), \
                patch.object(self.b, "_restore_queued", side_effect=OSError("path locked")), \
                patch("app.controller_runtime.QTimer.singleShot", side_effect=fake_single_shot):
            self.b._stop(record)

        write.assert_called_once_with(record, {"type": "abort"})
        self.assertTrue(record.stop_token)
        self.assertEqual(record.stop_state, "stop_requested")
        self.assertEqual(record.tool_status, "正在停止")
        self.assertTrue(scheduled, "Stop watchdog must still be armed even if recovery/queue cleanup raises OSError")

    def test_restore_queued_handles_path_resolve_oserror_without_crashing(self):
        record = self._setup_running_record(phase="running")
        raw_text = "请看附件\n\n附件（用户提供的路径；按需使用原生工具读取）：\n- file: Z:\\nonexistent\\broken.pdf"
        with patch.object(Path, "resolve", side_effect=OSError("broken path")):
            self.b._restore_queued(record, [{"text": raw_text, "databaseOrdinaryFiles": ["Z:\\nonexistent\\broken.pdf"]}])
        self.assertIn("请看附件", record.draft)
        self.assertEqual(len(record.attachments), 1)
        self.assertEqual(record.attachments[0]["databaseUsage"], "ordinary")

    def test_done_and_exit_transition_to_idle_even_when_persistence_raises_oserror(self):
        for terminal_kind in ("done", "exit"):
            with self.subTest(kind=terminal_kind):
                record = self._setup_running_record(phase="running")
                record.queue = [{"text": "queued item", "mode": "followUp"}]
                record.database_turn_daemon = object()
                with patch.object(self.b.store, "save", side_effect=OSError("store locked")), \
                        patch.object(self.b.database, "cleanup_documents", side_effect=OSError("db locked")), \
                        patch.object(self.b._task_recovery, "clear_session", side_effect=OSError("rec locked")), \
                        patch.object(self.b, "_restore_queued", side_effect=OSError("restore locked")):
                    self.b._handle_pi_event(record, {"type": terminal_kind})
                self.assertEqual(record.phase, "idle")
                self.assertEqual(record.tool_status, "")
                self.assertEqual(record.stop_token, "")
                self.assertIsNone(record.prompt_started)
                self.assertFalse(record.busy)

    def test_force_stop_emits_via_pool_event_so_session_requests_cleans_up(self):
        record = self._setup_running_record(phase="running")
        record.action = "widget-notify"
        from app.session_requests import Request
        requests_mgr = self.b._umeko_control.session_requests
        req = Request("src-1", "src-key", "Source", record.id, "Please check status", status="running")
        requests_mgr.requests[req.id] = req
        requests_mgr.running[record.key] = req

        with patch.object(self.b._pool, "write"), \
                patch.object(self.b._pool, "retire") as retire, \
                patch("app.controller_runtime.QTimer.singleShot"):
            self.b._stop(record)
            token = record.stop_token
            self.assertTrue(token)
            self.b._force_stop(record, token)

        retire.assert_called_once_with(record)
        self.assertEqual(record.phase, "idle")
        self.assertFalse(record.busy)
        self.assertNotIn(record.key, requests_mgr.running)
        self.assertEqual(req.status, "cancelled")

    def test_force_stop_preserves_stop_timed_out_without_crash_bubble_or_double_toast(self):
        record = self._setup_running_record(phase="running")
        toasts = []
        self.b.toast.connect(toasts.append)

        with patch.object(self.b._pool, "write"), \
                patch.object(self.b._pool, "retire") as retire, \
                patch("app.controller_runtime.QTimer.singleShot"):
            self.b._stop(record)
            self.b._force_stop(record, record.stop_token)

        retire.assert_called_once_with(record)
        self.assertEqual(record.phase, "idle")
        self.assertFalse(record.failed, "Explicit/escalated force-stop must not mark turn as unexpected crash failure")
        self.assertEqual(self.b.store.data["sessionMeta"][record.id]["lastTurn"]["state"], "stop_timed_out")
        self.assertEqual(record.messages[-1]["text"], "", "Empty assistant bubble must not turn into red crash error text")
        self.assertFalse(record.messages[-1]["error"])
        self.assertEqual(toasts, ["未能确认剩余进程"], f"Expected single stop detail toast without crash toast, got {toasts}")

    def test_second_stop_click_respects_grace_window_then_escalates_to_force_stop(self):
        record = self._setup_running_record(phase="running")
        with patch.object(self.b._pool, "write") as write, \
                patch.object(self.b._pool, "retire") as retire, \
                patch("app.controller_runtime.QTimer.singleShot"):
            self.b._stop(record)
            self.assertEqual(record.phase, "running")
            self.assertEqual(write.call_count, 1)

            # Immediate accidental double-click within grace window does NOT force-stop.
            self.b._stop(record)
            retire.assert_not_called()
            self.assertEqual(record.phase, "running")
            self.assertTrue(record.stop_token)

            # Second deliberate click after grace window escalates cleanly to force-stop.
            record.stop_requested_at = time.monotonic() - (FORCE_STOP_ESCALATION_GRACE_S + 0.2)
            self.b._stop(record)
            retire.assert_called_once_with(record)
            self.assertEqual(record.phase, "idle")
            self.assertFalse(record.busy)
            self.assertEqual(record.stop_token, "")
            self.assertEqual(record.stop_state, "stop_timed_out")

    def test_compact_turn_status_reports_stopping_when_cancelled(self):
        record = self._setup_running_record(phase="running")
        record.action = "compact"
        record.prompt_started = None
        record.cancelled = True
        record.stop_state = "stop_requested"
        status = self.b._turn_status(record)
        self.assertEqual(status["state"], "stopping")
        self.assertEqual(status["stopStage"], "stop_requested")

    def test_plugin_session_cancel_uses_stop_watchdog_and_recovers_on_unresponsive_bridge(self):
        from app.plugin_sessions import PluginSessions
        host = self.b.desktopPlugins._host_services
        if host._sessions is None:
            host._sessions = PluginSessions(host)
        service = host._sessions
        record = self._setup_running_record(phase="running")
        run_id = uuid.uuid4().hex
        run = {
            "runId": run_id,
            "requestId": "req-1",
            "record": record,
            "content": "hello",
            "disposition": "started",
            "status": "running",
            "assistantMessages": [],
            "waiters": [],
            "error": "",
        }
        service.runs[run_id] = run
        service.active[record.key] = run_id

        callbacks = []
        with patch.object(self.b._pool, "write") as write, \
                patch.object(self.b._pool, "retire") as retire, \
                patch("app.controller_runtime.QTimer.singleShot", side_effect=lambda ms, *a: callbacks.append((ms, a[-1]))):
            service.cancel(record, run_id)

        write.assert_called_once_with(record, {"type": "abort"})
        self.assertTrue(record.stop_token)
        self.assertEqual(record.tool_status, "正在停止")
        self.assertTrue(callbacks, "PluginSessions.cancel must arm the controller stop watchdog")

        # Fire the watchdog callback to simulate an unresponsive bridge.
        with patch.object(self.b._pool, "retire") as retire:
            callbacks[-1][1]()
            retire.assert_called_once_with(record)

        self.assertEqual(record.phase, "idle")
        self.assertEqual(run["status"], "cancelled")
        self.assertNotIn(record.key, service.active)


if __name__ == "__main__":
    unittest.main()
