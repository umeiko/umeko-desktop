"""Unit, real-Pi integration, and QML tests for interrupted task persistence and auto-resume."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ.setdefault("QSG_RHI_BACKEND", "software")
os.environ.setdefault("UMEKO_PET_TEST_MUTE", "1")

from PySide6.QtCore import QMetaObject, Qt, QUrl
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem, QQuickWindow  # noqa: F401
from PySide6.QtTest import QTest
import shiboken6

from tests.test_preview_channel import qt_application
from app.controller import Controller
from app.integration import Completion
from app.storage import Store
from app.task_recovery import (
    FILENAME,
    MAX_AGE_SECONDS,
    MAX_FILE_BYTES,
    MAX_FUTURE_SKEW_SECONDS,
    MAX_STORED_TASKS,
    SAFE_FIELDS,
    TaskRecoveryStore,
    build_resume_prompt,
    close_controller_with_reason,
    is_valid_session_file,
)
from app.model_groups import GROUP_SELECTION
from app.pi_sessions import SessionState


def _write_minimal_jsonl(path: Path, session_id: str, workspace: str, user_text: str, assistant_text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        {"type": "session", "version": 3, "id": session_id, "cwd": str(workspace)},
        {
            "type": "message",
            "id": "m1",
            "parentId": None,
            "message": {"role": "user", "content": [{"type": "text", "text": user_text}]},
        },
    ]
    if assistant_text:
        rows.append(
            {
                "type": "message",
                "id": "m2",
                "parentId": "m1",
                "message": {"role": "assistant", "content": [{"type": "text", "text": assistant_text}]},
            }
        )
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8", newline="\n")
    return path


class TaskRecoveryStoreUnitTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="umeko-recovery-unit-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.profile = self.base / "profile"
        self.profile.mkdir()

    def test_batch_never_auto_resumes_after_crash_or_shutdown(self):
        store = TaskRecoveryStore(self.profile)
        for sid, prompt in (("batch", "/batch change files"), ("ordinary", "/batching")):
            path = _write_minimal_jsonl(self.profile / f"pi/sessions/{sid}.jsonl", sid, str(self.base), prompt)
            store.record_turn_started(sid, session_file=str(path), user_prompt=prompt, tool_running=True)
        self.assertEqual([row["sessionId"] for row in store.load_actionable(prune=False)], ["ordinary"])
        store.mark_shutdown([{"sessionId": "batch", "userPrompt": "queued follow-up"}], reason="update_restart")
        self.assertEqual([row["sessionId"] for row in store.load_actionable()], ["ordinary"])
        self.assertTrue((self.profile / "pi/sessions/batch.jsonl").is_file())

    def test_atomic_lf_persistence_allowlists_safe_fields_only(self):
        now = 1_750_000_000.0
        store = TaskRecoveryStore(self.profile, clock=lambda: now)
        session_file = _write_minimal_jsonl(self.profile / "pi/sessions/s1.jsonl", "s1", str(self.base), "Build feature")
        store.record_turn_started(
            "s1",
            session_key="k1",
            session_file=str(session_file),
            workspace=str(self.base),
            provider="internal",
            model="umeko-default",
            title="Build feature",
            user_prompt="Build feature",
            queued_inputs=[{"text": "Run tests", "mode": "followUp", "images": [{"data": "SECRET_IMAGE"}], "token": "SECRET_TOK"}],
            awaiting_approval=False,
            tool_running=True,
        )
        raw_bytes = (self.profile / FILENAME).read_bytes()
        self.assertNotIn(b"\r\n", raw_bytes)
        raw_text = raw_bytes.decode("utf-8")
        self.assertNotIn("SECRET_IMAGE", raw_text)
        self.assertNotIn("SECRET_TOK", raw_text)
        data = json.loads(raw_text)
        self.assertEqual(data["version"], 1)
        self.assertEqual(len(data["tasks"]), 1)
        task = data["tasks"][0]
        self.assertEqual(set(task.keys()), set(SAFE_FIELDS))
        self.assertEqual(task["queuedInputs"], [{"text": "Run tests", "mode": "followUp"}])
        self.assertTrue(task["toolRunning"])
        self.assertFalse(task["awaitingApproval"])
        self.assertEqual(task["resumeAttempts"], 0)

    def test_prunes_stale_missing_outside_profile_symlink_and_loop_guarded_entries(self):
        now = 1_750_100_000.0
        store = TaskRecoveryStore(self.profile, clock=lambda: now)
        valid_file = _write_minimal_jsonl(self.profile / "pi/sessions/valid.jsonl", "valid", str(self.base), "Valid")
        stale_file = _write_minimal_jsonl(self.profile / "pi/sessions/stale.jsonl", "stale", str(self.base), "Stale")
        loop_file = _write_minimal_jsonl(self.profile / "pi/sessions/loop.jsonl", "loop", str(self.base), "Loop")
        outside_file = _write_minimal_jsonl(self.base / "outside.jsonl", "outside", str(self.base), "Outside")
        non_jsonl = self.profile / "pi/sessions/notes.txt"
        non_jsonl.write_text("not jsonl", encoding="utf-8")

        raw_tasks = [
            {
                "sessionId": "valid",
                "sessionFile": str(valid_file),
                "updatedAt": now - 60,
                "resumeAttempts": 0,
                "apiKey": "sk-must-be-stripped",
                "authorization": "Bearer must-not-persist",
            },
            {
                "sessionId": "stale",
                "sessionFile": str(stale_file),
                "updatedAt": now - (MAX_AGE_SECONDS + 10),
                "resumeAttempts": 0,
            },
            {
                "sessionId": "missing",
                "sessionFile": str(self.profile / "pi/sessions/does-not-exist.jsonl"),
                "updatedAt": now - 10,
                "resumeAttempts": 0,
            },
            {
                "sessionId": "outside",
                "sessionFile": str(outside_file),
                "updatedAt": now - 10,
                "resumeAttempts": 0,
            },
            {
                "sessionId": "non-jsonl",
                "sessionFile": str(non_jsonl),
                "updatedAt": now - 10,
                "resumeAttempts": 0,
            },
            {
                "sessionId": "loop",
                "sessionFile": str(loop_file),
                "updatedAt": now - 5,
                "resumeAttempts": 1,
            },
            {
                "sessionId": "pending-abc",
                "sessionFile": str(valid_file),
                "updatedAt": now - 5,
                "resumeAttempts": 0,
            },
        ]
        symlink_path = self.profile / "pi/sessions/linked.jsonl"
        symlink_created = False
        try:
            symlink_path.symlink_to(outside_file)
            symlink_created = True
            raw_tasks.append(
                {
                    "sessionId": "linked",
                    "sessionFile": str(symlink_path),
                    "updatedAt": now - 5,
                    "resumeAttempts": 0,
                }
            )
        except OSError:
            pass

        (self.profile / FILENAME).write_text(json.dumps({"version": 1, "tasks": raw_tasks}), encoding="utf-8", newline="\n")
        actionable = store.load_actionable(prune=True)
        self.assertEqual([row["sessionId"] for row in actionable], ["valid"])
        persisted_text = (self.profile / FILENAME).read_text(encoding="utf-8")
        self.assertNotIn("sk-must-be-stripped", persisted_text)
        self.assertNotIn("Bearer must-not-persist", persisted_text)
        if symlink_created:
            self.assertFalse(is_valid_session_file(self.profile, str(symlink_path)))

    def test_resume_prompt_mentions_tool_inspection_and_uncommitted_prompt(self):
        entry = {
            "interruptReason": "update_restart",
            "toolRunning": True,
            "userPrompt": "Finish migrating table schema",
        }
        zh_committed = build_resume_prompt(entry, prompt_committed=True, language="zh")
        self.assertIn("应用更新重启", zh_committed)
        self.assertIn("工具调用", zh_committed)
        self.assertIn("工具权限与审批策略", zh_committed)
        self.assertNotIn("Finish migrating table schema", zh_committed)

        zh_uncommitted = build_resume_prompt(entry, prompt_committed=False, language="zh")
        self.assertIn("Finish migrating table schema", zh_uncommitted)

        en_uncommitted = build_resume_prompt(entry, prompt_committed=False, language="en")
        self.assertIn("update restart", en_uncommitted)
        self.assertIn("tool call was in flight", en_uncommitted)
        self.assertIn("Finish migrating table schema", en_uncommitted)

    def test_close_controller_with_reason_handles_stubs_and_does_not_swallow_type_errors(self):
        calls = []

        class StubNoReason:
            def close(self):
                calls.append(("no_reason",))

        class StubWithReason:
            def close(self, *, reason="app_exit"):
                calls.append(("with_reason", reason))

        class StubInternalTypeError:
            def close(self, *, reason="app_exit"):
                raise TypeError("internal close bug")

        close_controller_with_reason(StubNoReason(), reason="update_restart")
        close_controller_with_reason(StubWithReason(), reason="update_restart")
        self.assertEqual(calls, [("no_reason",), ("with_reason", "update_restart")])
        with self.assertRaisesRegex(TypeError, "internal close bug"):
            close_controller_with_reason(StubInternalTypeError(), reason="update_restart")


class TaskRecoveryControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_application()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="umeko-recovery-ctrl-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.profile = self.base / "profile"
        self.workspace = self.base / "workspace"
        self.agent = self.base / "agent"
        for folder in (self.profile, self.workspace, self.agent):
            folder.mkdir(parents=True, exist_ok=True)
        self.env = patch.dict(
            os.environ,
            {
                "UMEKO_DATA_DIR": str(self.profile),
                "PI_CODING_AGENT_DIR": str(self.agent),
            },
        )
        self.env.start()
        self.addCleanup(self.env.stop)
        self.controllers = []
        self.seed_profile()

    def tearDown(self):
        for ctrl in reversed(self.controllers):
            try:
                ctrl.close()
            except Exception:
                pass
        self.controllers.clear()
        QTest.qWait(50)

    def seed_profile(self, *, auto_resume=True, language="zh", extra_models=()):
        models = [{"upstream": "default", "alias": "umeko-default"}]
        for alias in extra_models:
            models.append({"upstream": alias, "alias": alias})
        seed = Store(self.profile)
        seed.data.update(
            selectedProvider="internal",
            selectedModel="umeko-default",
            password="super-secret-user-password",
            workspace=str(self.workspace),
            requestHeaders=[{"id": "h1", "name": "X-Auth", "value": "secret-header-value", "enabled": True}],
            providers=[
                {
                    "id": "internal",
                    "name": "Fixture",
                    "api": "internal",
                    "baseUrl": "",
                    "key": "sk-secret-provider-key-99999",
                    "models": models,
                }
            ],
        )
        seed.data["agent"]["agentDir"] = str(self.agent)
        seed.data["ui"]["language"] = language
        seed.data["desktop"]["composerSuggestions"] = False
        seed.data["desktop"]["autoResumeInterruptedTasks"] = auto_resume
        seed.save()

    def make_controller(self, adapter=None):
        ctrl = Controller(ROOT)
        ctrl.store.data["agent"]["agentDir"] = str(self.agent)
        if adapter is not None:
            ctrl.gateway.adapter = adapter
        self.controllers.append(ctrl)
        return ctrl

    def wait_for(self, predicate, message="condition", timeout=15000):
        for _ in range(timeout // 25):
            QTest.qWait(25)
            if predicate():
                return
        self.fail("Timed out: " + message)

    def read_recovery(self):
        path = self.profile / FILENAME
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def assert_no_secrets_persisted(self, ctrl=None):
        path = self.profile / FILENAME
        if not path.is_file():
            return
        text = path.read_text(encoding="utf-8")
        for forbidden in (
            "sk-secret-provider-key-99999",
            "super-secret-user-password",
            "secret-header-value",
        ):
            self.assertNotIn(forbidden, text)
        if ctrl is not None and getattr(ctrl, "private_token", ""):
            self.assertNotIn(ctrl.private_token, text)

    def test_1_active_turn_persisted_and_normal_completion_clears_record_zero_false_resumes(self):
        started = threading.Event()
        gate = threading.Event()
        calls = []

        class Fixture:
            def complete(self, model, messages, tools, max_tokens):
                calls.append(messages)
                started.set()
                gate.wait(15)
                return Completion("DONE_NORMALLY")

        c1 = self.make_controller(Fixture())
        c1.setWorkspace(QUrl.fromLocalFile(str(self.workspace)).toString())
        try:
            self.assertTrue(c1.send("Complete normal task"))
            self.wait_for(started.is_set, "first turn model request")
            self.wait_for(
                lambda: bool((self.read_recovery() or {}).get("tasks"))
                and bool(self.read_recovery()["tasks"][0].get("sessionFile")),
                "recovery entry with bound sessionFile",
            )
            saved = self.read_recovery()["tasks"][0]
            self.assertEqual(saved["interruptReason"], "running")
            self.assertEqual(saved["resumeAttempts"], 0)
            self.assertTrue(Path(saved["sessionFile"]).is_file())
            self.assert_no_secrets_persisted(c1)

            gate.set()
            self.wait_for(lambda: not c1._view.busy, "normal turn completion")
            self.assertEqual(self.read_recovery()["tasks"], [])
        finally:
            gate.set()
            c1.close()

        reopen_calls = []

        class ReopenFixture:
            def complete(self, model, messages, tools, max_tokens):
                reopen_calls.append(messages)
                return Completion("SHOULD_NOT_RUN")

        c2 = self.make_controller(ReopenFixture())
        toasts = []
        c2.toast.connect(toasts.append)
        QTest.qWait(200)
        self.assertEqual(c2._view.id, "")
        self.assertEqual(reopen_calls, [])
        self.assertEqual(toasts, [])

    def test_2_explicit_user_stop_clears_record_immediately_zero_false_resumes(self):
        started = threading.Event()
        gate = threading.Event()

        class Fixture:
            def complete(self, model, messages, tools, max_tokens):
                started.set()
                gate.wait(15)
                return Completion("LATE")

        c1 = self.make_controller(Fixture())
        c1.setWorkspace(QUrl.fromLocalFile(str(self.workspace)).toString())
        try:
            self.assertTrue(c1.send("Long running task to stop"))
            self.wait_for(started.is_set, "turn running before stop")
            self.wait_for(lambda: bool((self.read_recovery() or {}).get("tasks")), "recovery entry persisted")
            c1.stop()
            # Must be cleared immediately on explicit user stop, not waiting for Pi exit.
            self.assertEqual(self.read_recovery()["tasks"], [])
            gate.set()
            self.wait_for(lambda: not c1._view.busy, "stopped turn settled")
            self.assertEqual(self.read_recovery()["tasks"], [])
        finally:
            gate.set()
            c1.close()

        c2 = self.make_controller()
        with patch.object(c2, "_command_pi", side_effect=AssertionError("Stopped task must never auto-resume")):
            QTest.qWait(200)
        self.assertEqual(c2._view.id, "")

    def test_deferred_start_stop_or_failure_clears_recovery_and_sidebar_clock(self):
        ctrl = self.make_controller()
        ctrl.setWorkspace(QUrl.fromLocalFile(str(self.workspace)).toString())
        with patch.object(ctrl, "_begin_startup_kernel_verification"):
            for stop in (True, False):
                with self.subTest(stop=stop):
                    ctrl._pending_kernel_candidate = self.profile / "candidate"
                    self.assertTrue(ctrl.send("Task pending verification"))
                    self.assertTrue(self.read_recovery()["tasks"])
                    self.assertGreater(ctrl._view.prompt_started_at, 0)
                    self.assertEqual(len(ctrl._pending_pi_starts), 1)
                    if stop:
                        ctrl.stop()
                    with patch.object(ctrl, "_start_pi", side_effect=OSError("missing bridge")) as start:
                        ctrl._finish_startup_kernel_verification({"ok": False})
                        self.assertEqual(start.call_count, 0 if stop else 1)
                    self.assertFalse(ctrl._view.busy)
                    self.assertEqual(ctrl._view.prompt_started_at, 0)
                    self.assertEqual(self.read_recovery()["tasks"], [])

    def test_3_update_restart_reopens_session_increments_attempts_resumes_and_runs_queued_inputs(self):
        started = threading.Event()
        gate = threading.Event()

        class FirstFixture:
            def complete(self, model, messages, tools, max_tokens):
                started.set()
                gate.wait(15)
                return Completion("INTERRUPTED_BEFORE_FINISH")

        c1 = self.make_controller(FirstFixture())
        c1.setWorkspace(QUrl.fromLocalFile(str(self.workspace)).toString())
        try:
            self.assertTrue(c1.send("Initial task before update restart"))
            self.wait_for(started.is_set, "initial turn started")
            self.wait_for(
                lambda: bool(c1._view.file) and Path(c1._view.file).is_file(),
                "native session jsonl persisted",
            )
            # Queue a follow-up while the task is actively running.
            self.assertTrue(c1.send("Queued followup step"))
            self.wait_for(
                lambda: any(
                    item.get("text") == "Queued followup step"
                    for item in ((self.read_recovery() or {}).get("tasks") or [{}])[0].get("queuedInputs", [])
                ),
                "queued follow-up persisted in recovery store",
            )
            session_id = c1._view.id
            session_file = c1._view.file
            # Simulate update restart closing the app while the turn is active.
            c1.close(reason="update_restart")
        finally:
            gate.set()

        saved_after_close = self.read_recovery()["tasks"]
        self.assertEqual(len(saved_after_close), 1)
        self.assertEqual(saved_after_close[0]["sessionId"], session_id)
        self.assertEqual(saved_after_close[0]["sessionFile"], session_file)
        self.assertEqual(saved_after_close[0]["interruptReason"], "update_restart")
        self.assertEqual(saved_after_close[0]["resumeAttempts"], 0)
        self.assertEqual(saved_after_close[0]["queuedInputs"], [{"text": "Queued followup step", "mode": "followUp"}])
        self.assert_no_secrets_persisted(c1)

        resume_prompts = []
        observed_attempts_during_resume = []
        first_resume_started = threading.Event()
        first_resume_gate = threading.Event()

        class ResumeFixture:
            def complete(self, model, messages, tools, max_tokens):
                user_texts = [
                    m["content"] if isinstance(m["content"], str) else " ".join(b.get("text", "") for b in m["content"])
                    for m in messages
                    if m["role"] == "user"
                ]
                latest = user_texts[-1] if user_texts else ""
                resume_prompts.append(latest)
                if len(resume_prompts) == 1:
                    snap = json.loads((self.profile / FILENAME).read_text(encoding="utf-8"))
                    if snap["tasks"]:
                        observed_attempts_during_resume.append(snap["tasks"][0]["resumeAttempts"])
                    first_resume_started.set()
                    first_resume_gate.wait(15)
                    return Completion("RESUMED_STEP_DONE")
                return Completion("QUEUED_FOLLOWUP_DONE")

        ResumeFixture.profile = self.profile

        c2 = self.make_controller(ResumeFixture())
        toasts = []
        c2.toast.connect(toasts.append)
        try:
            self.wait_for(first_resume_started.is_set, "auto-resume turn launched on reopen")
            self.assertEqual(c2._view.id, session_id)
            self.assertEqual(observed_attempts_during_resume, [1])
            self.assertIn("已自动续接上次中断的任务", toasts)
            self.assertTrue(any("自动续接" in text and "应用更新重启" in text for text in resume_prompts))
            first_resume_gate.set()
            self.wait_for(
                lambda: len(resume_prompts) >= 2 and not c2._view.busy,
                "resumed turn and restored queued follow-up completed",
            )
            self.assertTrue(any("Queued followup step" in text for text in resume_prompts))
            self.assertEqual(self.read_recovery()["tasks"], [])
        finally:
            first_resume_gate.set()
            c2.close()

        # Third startup after resumed task succeeded must NOT resume again.
        c3 = self.make_controller()
        with patch.object(c3, "_command_pi", side_effect=AssertionError("Completed resumed task must not re-run")):
            QTest.qWait(200)
        self.assertEqual(c3._view.id, "")

    def test_4_crash_loop_guard_blocks_second_auto_resume(self):
        sid = "crash-loop-session"
        sfile = _write_minimal_jsonl(self.profile / "pi/sessions/crash-loop.jsonl", sid, str(self.workspace), "Original task")
        store = TaskRecoveryStore(self.profile)
        store.record_turn_started(
            sid,
            session_key="k-loop",
            session_file=str(sfile),
            workspace=str(self.workspace),
            provider="internal",
            model="umeko-default",
            title="Crash loop task",
            user_prompt="Original task",
        )
        # Already attempted once -> must NOT auto-resume again.
        updated = store.mark_resume_attempt(sid)
        self.assertEqual(updated["resumeAttempts"], 1)

        c = self.make_controller()
        toasts = []
        c.toast.connect(toasts.append)
        with patch.object(c, "_command_pi", side_effect=AssertionError("Crash-loop guard failed")):
            QTest.qWait(200)
        self.assertEqual(c._view.id, "")
        self.assertEqual(toasts, [])
        self.assertEqual(self.read_recovery()["tasks"], [])

    def test_4b_crash_mid_resume_preserves_attempt_counter_and_stops_loop(self):
        sid = "mid-resume-crash"
        sfile = _write_minimal_jsonl(self.profile / "pi/sessions/mid-resume.jsonl", sid, str(self.workspace), "Fragile task")
        store = TaskRecoveryStore(self.profile)
        store.record_turn_started(
            sid,
            session_key="k-fragile",
            session_file=str(sfile),
            workspace=str(self.workspace),
            provider="internal",
            model="umeko-default",
            title="Fragile task",
            user_prompt="Fragile task",
        )
        started = threading.Event()
        gate = threading.Event()

        class HangingResumeFixture:
            def complete(self, model, messages, tools, max_tokens):
                started.set()
                gate.wait(15)
                return Completion("NEVER_REACHED")

        c1 = self.make_controller(HangingResumeFixture())
        try:
            self.wait_for(started.is_set, "first auto-resume started")
            self.assertEqual(self.read_recovery()["tasks"][0]["resumeAttempts"], 1)
            # App closes / crashes mid-resume!
            c1.close(reason="app_exit")
        finally:
            gate.set()

        # On disk, resumeAttempts MUST stay 1 so the next launch will NOT loop.
        after_crash = self.read_recovery()["tasks"]
        self.assertEqual(len(after_crash), 1)
        self.assertEqual(after_crash[0]["resumeAttempts"], 1)

        c2 = self.make_controller()
        with patch.object(c2, "_command_pi", side_effect=AssertionError("Second restart must not loop")):
            QTest.qWait(200)
        self.assertEqual(c2._view.id, "")
        self.assertEqual(self.read_recovery()["tasks"], [])

    def test_5_awaiting_approval_opens_session_with_notice_without_auto_executing(self):
        sid = "approval-interrupted"
        sfile = _write_minimal_jsonl(self.profile / "pi/sessions/approval.jsonl", sid, str(self.workspace), "Run destructive shell command")
        c1 = self.make_controller()
        record = c1._view
        record.id, record.file, record.title = sid, str(sfile), "Approval session"
        record.workspace, record.provider, record.model = str(self.workspace), "internal", "umeko-default"
        record.action, record.phase, record.ready = "prompt", "running", True
        c1._pool.touch(record, current=True)
        c1._index_record(record)
        c1._task_recovery.record_turn_started(
            record.id,
            session_key=record.key,
            session_file=record.file,
            workspace=record.workspace,
            provider=record.provider,
            model=record.model,
            title=record.title,
            user_prompt="Run destructive shell command",
        )
        c1._handle_pi_event(
            record,
            {"type": "queue", "items": [{"id": "q-approval", "text": "Saved draft after approval", "mode": "followUp"}]},
        )
        # Simulate Pi emitting ui_request (tool approval modal) and tool running.
        c1._handle_pi_event(record, {"type": "tool", "id": "tc-1", "name": "bash", "state": "running", "args": {"command": "rm -rf build"}})
        c1._handle_pi_event(record, {"type": "ui_request", "id": "req-1", "method": "confirm", "title": "Allow bash?"})
        persisted = self.read_recovery()["tasks"][0]
        self.assertTrue(persisted["awaitingApproval"])
        self.assertTrue(persisted["toolRunning"])
        c1.close(reason="app_exit")

        c2 = self.make_controller()
        toasts = []
        c2.toast.connect(toasts.append)
        with patch.object(c2, "_command_pi", side_effect=AssertionError("Must NEVER auto-resume or auto-approve pending approval")), \
                patch.object(c2, "_send", side_effect=AssertionError("Must NEVER call _send when awaitingApproval=True")):
            self.wait_for(lambda: c2._view.id == sid, "approval session opened on startup")
        self.assertIn("上次任务在等待工具确认时中断，已为你打开原会话，可确认后继续。", toasts)
        self.assertFalse(c2._view.busy)
        self.assertEqual(c2._view.draft, "Saved draft after approval")
        self.assertEqual(self.read_recovery()["tasks"], [])

    def test_6_setting_disabled_leaves_interrupted_tasks_untouched(self):
        self.seed_profile(auto_resume=False)
        sid = "disabled-resume-session"
        sfile = _write_minimal_jsonl(self.profile / "pi/sessions/disabled.jsonl", sid, str(self.workspace), "Paused task")
        store = TaskRecoveryStore(self.profile)
        store.record_turn_started(
            sid,
            session_key="k-disabled",
            session_file=str(sfile),
            workspace=str(self.workspace),
            provider="internal",
            model="umeko-default",
            title="Paused task",
            user_prompt="Paused task",
        )
        before_raw = (self.profile / FILENAME).read_text(encoding="utf-8")

        c = self.make_controller()
        toasts = []
        c.toast.connect(toasts.append)
        with patch.object(c, "_command_pi", side_effect=AssertionError("Must not auto-resume when disabled")):
            QTest.qWait(200)
        self.assertEqual(c._view.id, "")
        self.assertEqual(toasts, [])
        self.assertEqual((self.profile / FILENAME).read_text(encoding="utf-8"), before_raw)

    def test_7_multi_session_isolation_and_delete_cleanup(self):
        self.seed_profile(auto_resume=True, extra_models=("model-b",))
        ws_a = self.base / "ws-a"
        ws_b = self.base / "ws-b"
        ws_a.mkdir()
        ws_b.mkdir()
        file_a = _write_minimal_jsonl(self.profile / "pi/sessions/session-a.jsonl", "session-a", str(ws_a), "Work in A")
        file_b = _write_minimal_jsonl(self.profile / "pi/sessions/session-b.jsonl", "session-b", str(ws_b), "Work in B")
        now = time.time()
        tasks = [
            {
                "sessionId": "session-b",
                "sessionKey": "kb",
                "sessionFile": str(file_b),
                "workspace": str(ws_b),
                "provider": "internal",
                "model": "model-b",
                "title": "Task B",
                "userPrompt": "Work in B",
                "queuedInputs": [{"text": "Only for B", "mode": "followUp"}],
                "awaitingApproval": False,
                "toolRunning": False,
                "startedAt": now - 120,
                "updatedAt": now - 60,
                "interruptReason": "app_exit",
                "resumeAttempts": 0,
            },
            {
                "sessionId": "session-a",
                "sessionKey": "ka",
                "sessionFile": str(file_a),
                "workspace": str(ws_a),
                "provider": "internal",
                "model": "umeko-default",
                "title": "Task A",
                "userPrompt": "Work in A",
                "queuedInputs": [{"text": "Only for A", "mode": "followUp"}],
                "awaitingApproval": False,
                "toolRunning": False,
                "startedAt": now - 90,
                "updatedAt": now - 10,
                "interruptReason": "app_exit",
                "resumeAttempts": 0,
            },
        ]
        (self.profile / FILENAME).write_text(json.dumps({"version": 1, "tasks": tasks}), encoding="utf-8", newline="\n")

        captured = []

        class StubAdapter:
            ready = True

        c = self.make_controller(StubAdapter())
        toasts = []
        c.toast.connect(toasts.append)

        def fake_command(action, record=None, *, _auto_resume=False, **values):
            captured.append(
                {
                    "action": action,
                    "sessionId": record.id,
                    "workspace": record.workspace,
                    "model": record.model,
                    "text": values.get("text", ""),
                    "queued": list(record.resume_queued_inputs),
                    "auto_resume": _auto_resume,
                }
            )
            record.action = action
            record.phase = "running"
            return True

        with patch.object(c, "_command_pi", side_effect=fake_command):
            self.wait_for(lambda: len(captured) == 2, "both primary and secondary sessions resumed")

        # Primary (most recently updated = session-a) is opened in foreground; session-b runs in background.
        self.assertEqual(c._view.id, "session-a")
        self.assertEqual([item["sessionId"] for item in captured], ["session-a", "session-b"])
        by_id = {item["sessionId"]: item for item in captured}
        self.assertEqual(by_id["session-a"]["workspace"], str(ws_a))
        self.assertEqual(by_id["session-a"]["model"], "umeko-default")
        self.assertEqual(by_id["session-a"]["queued"], [{"text": "Only for A", "mode": "followUp"}])
        self.assertNotIn("Only for B", by_id["session-a"]["text"])
        self.assertEqual(by_id["session-b"]["workspace"], str(ws_b))
        self.assertEqual(by_id["session-b"]["model"], "model-b")
        self.assertEqual(by_id["session-b"]["queued"], [{"text": "Only for B", "mode": "followUp"}])
        self.assertNotIn("Only for A", by_id["session-b"]["text"])
        self.assertEqual(toasts, ["已自动续接上次中断的任务"])
        self.assert_no_secrets_persisted(c)

    def test_8_desktop_settings_toggle_umeko_control_and_install_dialog_qml(self):
        c = self.make_controller()
        self.assertTrue(c.desktopSettings["autoResumeInterruptedTasks"])
        result = c._umeko_control.execute(
            {"operation": "desktop.configure", "arguments": {"config": {"autoResumeInterruptedTasks": False}}}
        )
        self.assertTrue(result["ok"], result)
        self.assertFalse(c.desktopSettings["autoResumeInterruptedTasks"])
        self.assertFalse(Store(self.profile).data["desktop"]["autoResumeInterruptedTasks"])
        bad = c._umeko_control.execute(
            {"operation": "desktop.configure", "arguments": {"config": {"autoResumeInterruptedTasks": "yes"}}}
        )
        self.assertFalse(bad["ok"])
        self.assertTrue(c.saveDesktopSettings(json.dumps({"autoResumeInterruptedTasks": True})))

        engine = QQmlApplicationEngine()
        self.addCleanup(lambda: shiboken6.delete(engine))
        warnings = []
        engine.warnings.connect(lambda errors: warnings.extend(err.toString() for err in errors))
        engine.rootContext().setContextProperty("backend", c)
        source = """import QtQuick
import QtQuick.Controls
import "QML_DIRECTORY" as Umeko
ApplicationWindow {
    width: 1100; height: 950; visible: true
    Umeko.DesktopSettings { section: "general"; width: parent.width }
    Umeko.AppInstallDialog { id: dialog }
    Component.onCompleted: dialog.open()
}""".replace("QML_DIRECTORY", QUrl.fromLocalFile(str(ROOT / "app/qml")).toString())
        engine.loadData(source.encode("utf-8"))
        self.assertTrue(engine.rootObjects(), "\n".join(warnings))
        window = engine.rootObjects()[0]
        self.app.processEvents()

        def find(name):
            pending, seen = [window], set()
            while pending:
                item = pending.pop()
                ptr = shiboken6.getCppPointer(item)[0]
                if ptr in seen:
                    continue
                seen.add(ptr)
                if item.objectName() == name:
                    return item
                pending.extend(item.children())
                if hasattr(item, "childItems"):
                    pending.extend(item.childItems())
            self.fail("Missing QML object: " + name)

        toggle = find("desktopAutoResumeInterruptedTasks")
        body = find("appInstallConfirmationBody")
        self.assertTrue(toggle.property("checked"))
        self.assertIn("重新打开后将自动续接中断的任务", body.property("text"))

        QMetaObject.invokeMethod(toggle, "click", Qt.DirectConnection)
        self.app.processEvents()
        self.assertFalse(c.desktopSettings["autoResumeInterruptedTasks"])
        self.assertIn("未完成任务需重新发起", body.property("text"))

        c.setLanguage("en")
        self.app.processEvents()
        self.assertIn("unfinished tasks must be restarted", body.property("text"))

        c.saveDesktopSettings(json.dumps({"autoResumeInterruptedTasks": True}))
        self.app.processEvents()
        self.assertIn("interrupted tasks will automatically resume after reopening", body.property("text"))
        self.assertEqual(warnings, [])

    def test_9_approval_cleared_tool_finished_corrupt_file_and_english_toast(self):
        # Corrupt recovery file must never crash startup.
        (self.profile / FILENAME).write_text("{corrupt json", encoding="utf-8")
        c_corrupt = self.make_controller()
        QTest.qWait(120)
        self.assertEqual(c_corrupt._view.id, "")
        c_corrupt.close()

        # Tool running -> done and approval requested -> responded clear flags accurately.
        sid = "flags-session"
        sfile = _write_minimal_jsonl(self.profile / "pi/sessions/flags.jsonl", sid, str(self.workspace), "Check flags")
        c1 = self.make_controller()
        rec = c1._view
        rec.id, rec.file, rec.title = sid, str(sfile), "Flags"
        rec.workspace, rec.provider, rec.model = str(self.workspace), "internal", "umeko-default"
        rec.action, rec.phase, rec.ready = "prompt", "running", True
        c1._pool.touch(rec, current=True)
        c1._index_record(rec)
        c1._task_recovery.record_turn_started(
            rec.id,
            session_key=rec.key,
            session_file=rec.file,
            workspace=rec.workspace,
            provider=rec.provider,
            model=rec.model,
            title=rec.title,
            user_prompt="Check flags",
        )
        c1._handle_pi_event(rec, {"type": "tool", "id": "t1", "name": "read", "state": "running", "args": {"path": "a.py"}})
        c1._handle_pi_event(rec, {"type": "tool", "id": "t2", "name": "grep", "state": "running", "args": {"pattern": "x"}})
        self.assertTrue(self.read_recovery()["tasks"][0]["toolRunning"])
        c1._handle_pi_event(rec, {"type": "tool", "id": "t1", "name": "read", "state": "done"})
        # Still True while t2 is running!
        self.assertTrue(self.read_recovery()["tasks"][0]["toolRunning"])
        c1._handle_pi_event(rec, {"type": "tool", "id": "t2", "name": "grep", "state": "done"})
        self.assertFalse(self.read_recovery()["tasks"][0]["toolRunning"])

        c1._handle_pi_event(rec, {"type": "ui_request", "id": "a1", "method": "confirm", "title": "Allow?"})
        self.assertTrue(self.read_recovery()["tasks"][0]["awaitingApproval"])
        with patch.object(c1, "_write_pi"):
            c1.respondApproval(True)
        self.assertFalse(self.read_recovery()["tasks"][0]["awaitingApproval"])
        c1.setLanguage("en")
        c1.close(reason="app_exit")

        # Reopen in English mode -> emits English resume toast.
        class StubAdapter:
            ready = True

        c2 = self.make_controller(StubAdapter())
        toasts = []
        c2.toast.connect(toasts.append)
        with patch.object(c2, "_command_pi", return_value=True):
            self.wait_for(lambda: c2._view.id == sid, "english session resumed")
        self.assertIn("Automatically resumed interrupted task", toasts)

        # Deleting a session cleans up its recovery record.
        c2._task_recovery.clear_sessions({sid})
        self.assertEqual(self.read_recovery()["tasks"], [])

    def test_10_pre_timer_user_interaction_race_does_not_hijack_view_or_draft(self):
        sid = "interrupted-primary"
        sfile = _write_minimal_jsonl(self.profile / "pi/sessions/primary.jsonl", sid, str(self.workspace), "Original task")
        other_id = "user-opened-session"
        other_file = _write_minimal_jsonl(self.profile / "pi/sessions/other.jsonl", other_id, str(self.workspace), "Other chat")

        # Case A: User opens another session and starts typing a draft before auto-resume fires.
        TaskRecoveryStore(self.profile).record_turn_started(
            sid,
            session_key="k-primary",
            session_file=str(sfile),
            workspace=str(self.workspace),
            provider="internal",
            model="umeko-default",
            title="Primary task",
            user_prompt="Original task",
        )
        class StubAdapter:
            ready = True

        c = self.make_controller(StubAdapter())
        c._sessions.append({"id": other_id, "file": str(other_file), "workspace": str(self.workspace), "title": "Other"})
        c.openSession(other_id)
        c.setDraft("User is actively typing here")
        captured = []
        with patch.object(c, "_command_pi", side_effect=lambda action, record=None, **kw: captured.append((action, record.id)) or True):
            self.wait_for(lambda: len(captured) == 1, "interrupted primary resumed in background")
        # User's foreground view and draft MUST NOT be hijacked!
        self.assertEqual(c._view.id, other_id)
        self.assertEqual(c._view.draft, "User is actively typing here")
        self.assertEqual(captured, [("prompt", sid)])
        c.close()

        # Case B: User already started a live turn in the SAME session before auto-resume fires -> do not clobber or clear it!
        TaskRecoveryStore(self.profile).clear_session(sid)
        TaskRecoveryStore(self.profile).record_turn_started(
            sid,
            session_key="k-primary-2",
            session_file=str(sfile),
            workspace=str(self.workspace),
            provider="internal",
            model="umeko-default",
            title="Primary task",
            user_prompt="Original task",
            awaiting_approval=True,
            queued_inputs=[{"text": "Stale queued item", "mode": "followUp"}],
        )
        self.assertEqual(self.read_recovery()["tasks"][0]["resumeAttempts"], 0)
        c2 = self.make_controller(StubAdapter())
        c2._sessions.append({"id": sid, "file": str(sfile), "workspace": str(self.workspace), "title": "Primary task"})
        c2.openSession(sid)
        c2._view.action = "prompt"
        c2._view.phase = "running"
        c2._view.draft = "Live draft"
        toasts = []
        c2.toast.connect(toasts.append)
        with patch.object(c2, "_command_pi", side_effect=AssertionError("Must not re-launch already busy session")):
            QTest.qWait(150)
        self.assertEqual(c2._view.draft, "Live draft")
        self.assertEqual(toasts, [])
        # Recovery entry for the live running session was NOT cleared by the skipped approval handler.
        self.assertEqual(len(self.read_recovery()["tasks"]), 1)
        c2._view.phase = "idle"
        c2.close()

        # Case C: User is typing a draft on a fresh chat when awaitingApproval=True fires -> non-intrusive toast, view untouched.
        TaskRecoveryStore(self.profile).clear_session(sid)
        TaskRecoveryStore(self.profile).record_turn_started(
            sid,
            session_key="k-primary-3",
            session_file=str(sfile),
            workspace=str(self.workspace),
            provider="internal",
            model="umeko-default",
            title="Primary task",
            user_prompt="Original task",
            awaiting_approval=True,
        )
        c3 = self.make_controller(StubAdapter())
        c3.setDraft("Fresh draft in progress")
        toasts3 = []
        c3.toast.connect(toasts3.append)
        with patch.object(c3, "_command_pi", side_effect=AssertionError("Must not run awaitingApproval session")):
            self.wait_for(lambda: len(toasts3) == 1, "non-intrusive approval toast emitted")
        self.assertEqual(c3._view.id, "")
        self.assertEqual(c3._view.draft, "Fresh draft in progress")
        self.assertIn("请在侧栏打开原会话确认后继续", toasts3[0])

    def test_11_missing_local_and_disabled_or_removed_remote_workspace_skipped_cleanly(self):
        class StubAdapter:
            ready = True

        # Missing local workspace
        missing_ws = self.base / "deleted-folder"
        sid_missing = "missing-ws-session"
        f_missing = _write_minimal_jsonl(self.profile / "pi/sessions/missing-ws.jsonl", sid_missing, str(missing_ws), "Task")
        TaskRecoveryStore(self.profile).record_turn_started(
            sid_missing,
            session_key="km",
            session_file=str(f_missing),
            workspace=str(missing_ws),
            provider="internal",
            model="umeko-default",
            title="Missing WS",
            user_prompt="Task",
        )
        c1 = self.make_controller(StubAdapter())
        projects_before = list(c1.store.data["projects"])
        toasts1 = []
        c1.toast.connect(toasts1.append)
        with patch.object(c1, "_command_pi", side_effect=AssertionError("Missing workspace must not resume")):
            QTest.qWait(150)
        self.assertEqual(c1._view.id, "")
        self.assertEqual(toasts1, [])
        self.assertEqual(c1.store.data["projects"], projects_before)
        self.assertEqual(self.read_recovery()["tasks"], [])
        c1.close()

        # Disabled remote workspace & removed remote environment
        remote_mirror = self.profile / "remote-workspaces" / "prod" / "app-12345678"
        remote_mirror.mkdir(parents=True)
        sid_remote = "remote-ws-session"
        f_remote = _write_minimal_jsonl(self.profile / "pi/sessions/remote-ws.jsonl", sid_remote, str(remote_mirror), "Remote task")
        seed = Store(self.profile)
        seed.data["desktop"]["remoteWorkspaceEnabled"] = False
        seed.data["remoteEnvironments"] = [{"name": "prod", "host": "prod.example", "platform": "linux"}]
        seed.data["projects"] = [
            {
                "id": "p-remote",
                "name": "app",
                "path": str(remote_mirror),
                "environment": "prod",
                "remotePath": "/srv/app",
                "remoteHost": "prod.example",
                "remotePlatform": "linux",
            }
        ]
        seed.save()
        TaskRecoveryStore(self.profile).record_turn_started(
            sid_remote,
            session_key="kr",
            session_file=str(f_remote),
            workspace=str(remote_mirror),
            provider="internal",
            model="umeko-default",
            title="Remote task",
            user_prompt="Remote task",
        )
        c2 = self.make_controller(StubAdapter())
        toasts2 = []
        c2.toast.connect(toasts2.append)
        with patch.object(c2, "_command_pi", side_effect=AssertionError("Disabled remote workspace must not resume")):
            QTest.qWait(150)
        self.assertEqual(c2._view.id, "")
        self.assertEqual(toasts2, [])
        self.assertEqual(self.read_recovery()["tasks"], [])
        c2.close()

        # Re-enable remote workspace flag, but remove the SSH environment entry
        seed = Store(self.profile)
        seed.data["desktop"]["remoteWorkspaceEnabled"] = True
        seed.data["remoteEnvironments"] = []
        seed.save()
        TaskRecoveryStore(self.profile).record_turn_started(
            sid_remote,
            session_key="kr2",
            session_file=str(f_remote),
            workspace=str(remote_mirror),
            provider="internal",
            model="umeko-default",
            title="Remote task",
            user_prompt="Remote task",
        )
        c3 = self.make_controller(StubAdapter())
        toasts3 = []
        c3.toast.connect(toasts3.append)
        with patch.object(c3, "_command_pi", side_effect=AssertionError("Removed remote environment must not resume")):
            QTest.qWait(150)
        self.assertEqual(c3._view.id, "")
        self.assertEqual(toasts3, [])
        self.assertEqual(self.read_recovery()["tasks"], [])

    def test_12_removed_or_generation_plugin_provider_fallback_and_zero_models_no_hijack(self):
        sid = "model-fallback-session"
        sfile = _write_minimal_jsonl(self.profile / "pi/sessions/model-fallback.jsonl", sid, str(self.workspace), "Keep going")

        # Case A: Entry points to removed provider; profile has a generation-only plugin + a valid chat model + model group.
        seed = Store(self.profile)
        seed.data["providers"] = [
            {
                "id": "gen-plugin",
                "name": "Image Gen Only",
                "api": "plugin",
                "generationOnly": True,
                "generationCapabilities": ["image"],
                "models": [{"upstream": "img-1", "alias": "img-1"}],
            },
            {
                "id": "chat-prov",
                "name": "Chat Provider",
                "api": "openai",
                "baseUrl": "http://127.0.0.1:1/v1",
                "key": "",
                "models": [{"upstream": "chat-1", "alias": "chat-1"}],
            },
        ]
        seed.data["selectedProvider"] = "chat-prov"
        seed.data["selectedModel"] = "chat-1"
        seed.data["selectedModelGroup"] = True
        seed.data["modelGroup"] = {
            "enabled": True,
            "routing": "failover",
            "members": [{"provider": "chat-prov", "model": "chat-1"}],
        }
        seed.save()
        TaskRecoveryStore(self.profile).record_turn_started(
            sid,
            session_key="kmf",
            session_file=str(sfile),
            workspace=str(self.workspace),
            provider="gen-plugin",
            model="img-1",
            title="Fallback test",
            user_prompt="Keep going",
        )
        c1 = self.make_controller()
        self.assertTrue(c1.modelGroupReady)
        picked = []
        with patch.object(c1, "_command_pi", side_effect=lambda action, record=None, **kw: picked.append((record.provider, record.model)) or True):
            self.wait_for(lambda: len(picked) == 1, "fallback model chosen")
        self.assertEqual(picked, [GROUP_SELECTION])
        self.assertTrue(c1.store.data.get("selectedModelGroup"))
        c1.close()

        # Case B: Only a generation-only plugin remains (zero chat models) -> skips cleanly WITHOUT hijacking view!
        TaskRecoveryStore(self.profile).clear_session(sid)
        seed = Store(self.profile)
        seed.data["providers"] = [
            {
                "id": "gen-plugin",
                "name": "Image Gen Only",
                "api": "plugin",
                "generationOnly": True,
                "generationCapabilities": ["image"],
                "models": [{"upstream": "img-1", "alias": "img-1"}],
            }
        ]
        seed.data["selectedProvider"] = ""
        seed.data["selectedModel"] = ""
        seed.data["selectedModelGroup"] = False
        seed.save()
        TaskRecoveryStore(self.profile).record_turn_started(
            sid,
            session_key="kmf2",
            session_file=str(sfile),
            workspace=str(self.workspace),
            provider="gen-plugin",
            model="img-1",
            title="Zero chat models",
            user_prompt="Keep going",
        )
        c2 = self.make_controller()
        toasts2 = []
        c2.toast.connect(toasts2.append)
        with patch.object(c2, "_command_pi", side_effect=AssertionError("Zero chat models must not resume")):
            QTest.qWait(150)
        self.assertEqual(c2._view.id, "")
        self.assertEqual(toasts2, [])
        self.assertEqual(self.read_recovery()["tasks"], [])

    def test_13_external_pi_sessions_never_recorded_or_auto_resumed(self):
        sid = "ext-pi-session"
        sfile = _write_minimal_jsonl(self.profile / "pi/sessions/ext-pi.jsonl", sid, str(self.workspace), "External task")
        c1 = self.make_controller()
        rec = SessionState(
            id=sid,
            file=str(sfile),
            workspace=str(self.workspace),
            provider="anthropic",
            model="claude-external",
            title="External Pi",
            external_pi=True,
        )
        c1._pool.touch(rec, current=True)
        c1._view = rec
        with patch.object(c1, "_start_pi"):
            self.assertTrue(c1._command_pi("prompt", record=rec, text="External task"))
        self.assertIsNone(self.read_recovery())
        rec.phase = "running"
        c1.close(reason="app_exit")
        self.assertIsNone(self.read_recovery())

        # Even if tampered into interrupted-tasks.json, sessionMeta runtime=external-pi blocks auto-resume!
        seed = Store(self.profile)
        seed.data["sessionMeta"][sid] = {"runtime": "external-pi"}
        seed.save()
        TaskRecoveryStore(self.profile).record_turn_started(
            sid,
            session_key="kext",
            session_file=str(sfile),
            workspace=str(self.workspace),
            provider="anthropic",
            model="claude-external",
            title="External Pi",
            user_prompt="External task",
        )
        class StubAdapter:
            ready = True

        c2 = self.make_controller(StubAdapter())
        with patch.object(c2, "_command_pi", side_effect=AssertionError("External Pi must never be auto-resumed")):
            QTest.qWait(150)
        self.assertEqual(c2._view.id, "")
        self.assertEqual(self.read_recovery()["tasks"], [])

    def test_14_non_recoverable_isolation_tampered_headers_oversized_and_future_timestamps(self):
        class StubAdapter:
            ready = True

        # Non-recoverable record types must be excluded by _is_recoverable_record.
        c = self.make_controller(StubAdapter())
        c.store.data["sessionMeta"]["plugin-sess"] = {"pluginSession": {"plugin": "demo", "profile": "default"}}
        for label, kwargs in (
            ("cowork", {"id": "cw-1", "cowork": "role-1"}),
            ("im_channel", {"id": "im-1", "im_channel": "weixin"}),
            ("global_agent", {"id": "ga-1", "global_agent": "pet"}),
            ("pluginSession", {"id": "plugin-sess"}),
            ("terminal_owned", {"id": "term-1", "terminal_owned": True}),
            ("history_only", {"id": "hist-1", "history_only": True}),
            ("cowork_builder", {"id": "cwb-1", "cowork_builder": "builder-1"}),
        ):
            with self.subTest(kind=label):
                rec = SessionState(**kwargs)
                self.assertFalse(c._is_recoverable_record(rec))
        # Side chat / subagent-only actions (not in RECOVERABLE_ACTIONS) never write recovery entries.
        ordinary = c._view
        ordinary.id = "ordinary-side"
        ordinary.side_running = True
        ordinary.subagents_active = True
        ordinary.phase = "idle"
        c.close(reason="app_exit")
        self.assertIsNone(self.read_recovery())

        # Tampered files: cowork/, plugins/, forged sessionId header mismatch, pluginSessions path, future timestamp, newlines in path.
        now = time.time()
        cowork_file = _write_minimal_jsonl(self.profile / "cowork/sessions/cw.jsonl", "cw", str(self.workspace), "Cowork")
        plugin_dir_file = _write_minimal_jsonl(self.profile / "plugins/global-agents/ga.jsonl", "ga", str(self.workspace), "Global")
        real_other = _write_minimal_jsonl(self.profile / "pi/sessions/real-other.jsonl", "real-other-id", str(self.workspace), "Real")
        plugin_bound = _write_minimal_jsonl(self.profile / "pi/sessions/plugin-bound.jsonl", "plugin-bound-id", str(self.workspace), "Plugin")
        future_file = _write_minimal_jsonl(self.profile / "pi/sessions/future.jsonl", "future-id", str(self.workspace), "Future")

        seed = Store(self.profile)
        seed.data["pluginSessions"] = {
            '["demo","default","k"]': {"sessionId": "plugin-bound-id", "file": str(plugin_bound)}
        }
        seed.save()

        tampered = [
            {"sessionId": "cw", "sessionFile": str(cowork_file), "workspace": str(self.workspace), "updatedAt": now - 5},
            {"sessionId": "ga", "sessionFile": str(plugin_dir_file), "workspace": str(self.workspace), "updatedAt": now - 5},
            {"sessionId": "forged-id", "sessionFile": str(real_other), "workspace": str(self.workspace), "updatedAt": now - 5},
            {"sessionId": "plugin-bound-id", "sessionFile": str(plugin_bound), "workspace": str(self.workspace), "updatedAt": now - 5},
            {"sessionId": "future-id", "sessionFile": str(future_file), "workspace": str(self.workspace), "updatedAt": now + MAX_FUTURE_SKEW_SECONDS + 120},
            {"sessionId": "newline-ws", "sessionFile": str(real_other), "workspace": str(self.workspace) + "\nmalicious", "updatedAt": now - 5},
        ]
        (self.profile / FILENAME).write_text(json.dumps({"version": 1, "tasks": tampered}), encoding="utf-8", newline="\n")
        c2 = self.make_controller(StubAdapter())
        with patch.object(c2, "_command_pi", side_effect=AssertionError("Tampered entries must never auto-resume")):
            QTest.qWait(150)
        self.assertEqual(c2._view.id, "")
        self.assertEqual(self.read_recovery()["tasks"], [])
        c2.close()

        # Oversized file (>4 MiB) is rejected safely without crashing or resuming.
        (self.profile / FILENAME).write_bytes(b" " * (MAX_FILE_BYTES + 64))
        store = TaskRecoveryStore(self.profile)
        self.assertFalse(store.has_pending())
        self.assertEqual(store.load_actionable(prune=True), [])
        self.assertLess(os.path.getsize(self.profile / FILENAME), 1024)

        # Stored task cap (MAX_STORED_TASKS = 64)
        many = [
            {"sessionId": f"s-{i}", "sessionKey": f"k-{i}", "updatedAt": now - i}
            for i in range(MAX_STORED_TASKS + 20)
        ]
        (self.profile / FILENAME).write_text(json.dumps({"version": 1, "tasks": many}), encoding="utf-8", newline="\n")
        self.assertEqual(len(store.list_entries()), MAX_STORED_TASKS)

    def test_15_queued_inputs_corner_cases_and_archive_cleanup(self):
        class StubAdapter:
            ready = True

        # (a) stop() / exit while items are in resume_inflight_queue restores them to draft without loss!
        c = self.make_controller(StubAdapter())
        rec = c._view
        rec.id, rec.action, rec.phase, rec.ready = "inflight-stop", "prompt", "running", True
        rec.resume_inflight_queue = {"m1": {"text": "Inflight item A", "mode": "followUp"}}
        rec.resume_queued_inputs = [{"text": "Pending item B", "mode": "followUp"}]
        with patch.object(c._pool, "write"):
            c.stop()
        self.assertIn("Inflight item A", rec.draft)
        self.assertIn("Pending item B", rec.draft)
        self.assertEqual(rec.resume_inflight_queue, {})
        self.assertEqual(rec.resume_queued_inputs, [])

        # Same check on unexpected exit
        rec.draft = ""
        rec.cancelled = False
        rec.phase = "running"
        rec.resume_inflight_queue = {"m2": {"text": "Inflight exit item", "mode": "steering"}}
        c._handle_pi_event(rec, {"type": "exit"})
        self.assertIn("Inflight exit item", rec.draft)
        self.assertEqual(rec.resume_inflight_queue, {})

        # (b) mark_shutdown and record_turn_started with queued_inputs=[] do NOT resurrect old queued inputs!
        sfile = _write_minimal_jsonl(self.profile / "pi/sessions/no-ghost.jsonl", "no-ghost", str(self.workspace), "Task")
        store = TaskRecoveryStore(self.profile)
        store.record_turn_started(
            "no-ghost",
            session_key="kng",
            session_file=str(sfile),
            workspace=str(self.workspace),
            queued_inputs=[{"text": "Old ghost input", "mode": "followUp"}],
        )
        store.record_turn_started(
            "no-ghost",
            session_key="kng",
            session_file=str(sfile),
            workspace=str(self.workspace),
            queued_inputs=[],
        )
        self.assertEqual(store.get("no-ghost")["queuedInputs"], [])
        store.update_state("no-ghost", queued_inputs=[{"text": "Temporary queued", "mode": "followUp"}])
        store.mark_shutdown([{"sessionId": "no-ghost", "sessionKey": "kng", "queuedInputs": []}], reason="app_exit")
        self.assertEqual(store.get("no-ghost")["queuedInputs"], [])

        # (c) Switching away before _schedule_resume_followup fires still sends to original record & skips blank items!
        orig = SessionState(id="orig-sess", title="Original", workspace=str(self.workspace), provider="internal", model="umeko-default")
        other = SessionState(id="other-sess", title="Other", workspace=str(self.workspace), provider="internal", model="umeko-default")
        c._pool.touch(orig)
        c._pool.touch(other)
        c._activate(other)
        orig.resume_followup_after_done = [{"text": "   ", "mode": "followUp"}, {"text": "Followup for orig", "mode": "followUp"}]
        sent = []
        with patch.object(c, "_send", side_effect=lambda text, **kw: sent.append((text, kw.get("workflow_record").id)) or True):
            c._schedule_resume_followup(orig)
            QTest.qWait(50)
        self.assertEqual(sent, [("Followup for orig", "orig-sess")])
        self.assertEqual(c._view.id, "other-sess")

        # Archiving session / project clears recovery entries.
        c._sessions.append({"id": "no-ghost", "file": str(sfile), "workspace": str(self.workspace), "title": "No ghost"})
        c.archiveSession("no-ghost", True)
        self.assertIsNone(store.get("no-ghost"))
        c.close()

        # (d) awaitingApproval=True on a large transcript preserves queuedInputs on the opened record!
        large_sid = "large-approval-sess"
        # Exercise a real asynchronous open below the large-file indexing threshold.
        large_file = _write_minimal_jsonl(
            self.profile / "pi/sessions/large-approval.jsonl", large_sid, str(self.workspace),
            "Large task", assistant_text="x" * (32 * 1024),
        )
        TaskRecoveryStore(self.profile).record_turn_started(
            large_sid,
            session_key="kla",
            session_file=str(large_file),
            workspace=str(self.workspace),
            provider="internal",
            model="umeko-default",
            title="Large Approval",
            user_prompt="Large task",
            awaiting_approval=True,
            queued_inputs=[{"text": "Keep me on large transcript", "mode": "followUp"}],
        )
        c2 = self.make_controller(StubAdapter())
        toasts = []
        c2.toast.connect(toasts.append)
        with patch.object(c2._session_preview, "open_direct") as open_direct, \
                patch.object(c2, "_command_pi", side_effect=AssertionError("Must not auto-run approval session")):
            self.wait_for(lambda: c2._view.id == large_sid, "large approval session activated")
        open_direct.assert_called_once_with(large_sid)
        self.assertEqual(c2._view.draft, "Keep me on large transcript")
        self.assertIn("上次任务在等待工具确认时中断，已为你打开原会话，可确认后继续。", toasts)


if __name__ == "__main__":
    unittest.main()
