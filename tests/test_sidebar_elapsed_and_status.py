"""Unit tests for sidebar elapsed time, last-run extraction, and timer status details (issue #538)."""
from __future__ import annotations

from datetime import datetime, timezone
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "plugin-runtime"))

from app.controller import Controller
from app.desktop_plugins import DesktopPlugins
from app.session_timestamps import (
    extract_jsonl_last_run_ms,
    extract_messages_last_run_ms,
    format_elapsed_compact,
    normalize_epoch_ms,
)
from app.storage import Store

APP = QCoreApplication.instance() or QCoreApplication([])

_sched_pkg = types.ModuleType("_sidebar_sched_unit")
_sched_pkg.__path__ = [str(ROOT / "umeko-plugins/scheduled-tasks/scripts")]
sys.modules[_sched_pkg.__name__] = _sched_pkg
_sched_mod = importlib.import_module(_sched_pkg.__name__ + ".scheduled_tasks")
Schedule = _sched_mod.Schedule
ScheduledTasks = _sched_mod.ScheduledTasks


def wait_events(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        APP.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    APP.processEvents()
    return predicate()


class SessionTimestampTests(unittest.TestCase):
    def test_normalize_epoch_ms_handles_seconds_ms_iso_and_invalid(self):
        self.assertEqual(normalize_epoch_ms(1700000000), 1700000000000)
        self.assertEqual(normalize_epoch_ms(1700000000.5), 1700000000500)
        self.assertEqual(normalize_epoch_ms(1700000000123), 1700000000123)
        self.assertEqual(normalize_epoch_ms("1700000000"), 1700000000000)
        expected = int(datetime(2026, 12, 25, 6, 30, tzinfo=timezone.utc).timestamp() * 1000)
        self.assertEqual(normalize_epoch_ms("2026-12-25T06:30:00Z"), expected)
        self.assertEqual(normalize_epoch_ms("2026-12-25T14:30:00+08:00"), expected)
        for bad in (None, False, True, 0, -10, float("nan"), float("inf"), "", "not-a-date", {}):
            with self.subTest(bad=bad):
                self.assertEqual(normalize_epoch_ms(bad), 0)

    def test_format_elapsed_compact_boundaries_and_future_skew(self):
        now = 1_766_660_000_000
        self.assertEqual(format_elapsed_compact(0, now), "")
        self.assertEqual(format_elapsed_compact(-100, now), "")
        self.assertEqual(format_elapsed_compact(now + 60_000, now), "<1m")
        self.assertEqual(format_elapsed_compact(now, now), "<1m")
        self.assertEqual(format_elapsed_compact(now - 59_000, now), "<1m")
        self.assertEqual(format_elapsed_compact(now - 60_000, now), "1m")
        self.assertEqual(format_elapsed_compact(now - 59 * 60_000, now), "59m")
        self.assertEqual(format_elapsed_compact(now - 60 * 60_000, now), "1h")
        self.assertEqual(format_elapsed_compact(now - 23 * 3600_000, now), "23h")
        self.assertEqual(format_elapsed_compact(now - 24 * 3600_000, now), "1d")
        self.assertEqual(format_elapsed_compact(now - 6 * 86400_000, now), "6d")
        self.assertEqual(format_elapsed_compact(now - 7 * 86400_000, now), "1w")
        self.assertEqual(format_elapsed_compact(now - 28 * 86400_000, now), "4w")
        self.assertEqual(format_elapsed_compact(now - 30 * 86400_000, now), "1mo")
        self.assertEqual(format_elapsed_compact(now - 360 * 86400_000, now), "11mo")
        self.assertEqual(format_elapsed_compact(now - 364 * 86400_000, now), "11mo")
        self.assertEqual(format_elapsed_compact(now - 365 * 86400_000, now), "1y")
        self.assertEqual(format_elapsed_compact(now - 800 * 86400_000, now), "2y")

    def test_extract_jsonl_last_run_ms_reads_activity_and_ignores_blank_headers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. Header-only never-run transcript returns 0.
            blank = root / "blank.jsonl"
            blank.write_text(
                json.dumps({"type": "session", "id": "s0", "cwd": tmp, "timestamp": "2026-12-20T00:00:00Z"}) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(extract_jsonl_last_run_ms(str(blank)), 0)

            # 2. Multi-turn transcript uses last activity timestamp, ignoring trailing rename.
            multi = root / "multi.jsonl"
            t_user = "2026-12-20T08:00:00Z"
            t_asst = "2026-12-20T08:05:30Z"
            t_rename = "2026-12-25T10:00:00Z"
            lines = [
                {"type": "session", "id": "s1", "cwd": tmp, "timestamp": "2026-12-20T07:59:00Z"},
                {"type": "message", "id": "m1", "timestamp": t_user, "message": {"role": "user", "content": "hi"}},
                {"type": "message", "id": "m2", "timestamp": t_asst, "message": {"role": "assistant", "content": "ok"}},
                {"type": "session_info", "id": "i1", "timestamp": t_rename, "name": "Renamed"},
            ]
            multi.write_text("\n".join(json.dumps(row) for row in lines) + "\n", encoding="utf-8")
            self.assertEqual(extract_jsonl_last_run_ms(str(multi)), normalize_epoch_ms(t_asst))

            # 3. Synthetic timestamp-less message file falls back to mtime.
            synthetic = root / "synthetic.jsonl"
            synthetic.write_text(
                json.dumps({"type": "session", "id": "s2", "cwd": tmp}) + "\n"
                + json.dumps({"type": "message", "id": "m1", "message": {"role": "user", "content": "hello"}}) + "\n",
                encoding="utf-8",
            )
            expected_mtime = int(synthetic.stat().st_mtime_ns // 1_000_000)
            self.assertEqual(extract_jsonl_last_run_ms(str(synthetic)), expected_mtime)

            # 4. Missing / invalid paths return 0 cleanly.
            self.assertEqual(extract_jsonl_last_run_ms(str(root / "missing.jsonl")), 0)
            self.assertEqual(extract_jsonl_last_run_ms(""), 0)
            self.assertEqual(extract_jsonl_last_run_ms("bad\x00path"), 0)

    def test_extract_jsonl_oversized_final_lines_and_corrupt_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            t_old = "2026-11-01T08:00:00Z"
            t_new = "2026-12-24T19:45:00Z"

            # 1. >16 KiB final message line MUST return final line timestamp, NOT Line 2's old timestamp.
            large_24k = root / "large-24k.jsonl"
            large_24k.write_text(
                json.dumps({"type": "session", "id": "s1", "cwd": tmp, "timestamp": t_old}) + "\n"
                + json.dumps({"type": "message", "id": "m1", "timestamp": t_old, "message": {"role": "user", "content": "old"}}) + "\n"
                + json.dumps({"type": "message", "id": "m2", "timestamp": t_new, "message": {"role": "assistant", "content": "a" * 24000}}) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(extract_jsonl_last_run_ms(str(large_24k)), normalize_epoch_ms(t_new))

            # 2. >1 MiB final message line MUST inspect that last line's prefix, NOT Line 2!
            t_mega = "2026-12-25T05:12:00Z"
            huge_1m = root / "huge-1m.jsonl"
            huge_1m.write_text(
                json.dumps({"type": "session", "id": "s2", "cwd": tmp, "timestamp": t_old}) + "\n"
                + json.dumps({"type": "message", "id": "m1", "timestamp": t_old, "message": {"role": "user", "content": "old"}}) + "\n"
                + json.dumps({"type": "message", "id": "m2", "timestamp": t_mega, "message": {"role": "assistant", "content": "b" * 1_150_000}}) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(extract_jsonl_last_run_ms(str(huge_1m)), normalize_epoch_ms(t_mega))

            # 3. >16 KiB corrupt / non-JSON garbage MUST return 0 (never mtime_ms).
            corrupt = root / "corrupt.jsonl"
            corrupt.write_text("not valid json at all!\n" * 1500, encoding="utf-8")
            self.assertEqual(extract_jsonl_last_run_ms(str(corrupt)), 0)

            # 4. >16 KiB non-activity file (only header + giant rename metadata) MUST return 0.
            rename_only = root / "rename-only.jsonl"
            rename_only.write_text(
                json.dumps({"type": "session", "id": "s3", "cwd": tmp, "timestamp": t_old}) + "\n"
                + json.dumps({"type": "session_info", "id": "r1", "timestamp": t_new, "name": "n" * 24000}) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(extract_jsonl_last_run_ms(str(rename_only)), 0)

    def test_extract_messages_last_run_ms(self):
        self.assertEqual(extract_messages_last_run_ms([]), 0)
        self.assertEqual(extract_messages_last_run_ms([{"role": "assistant", "text": "no stamp"}]), 0)
        msgs = [
            {"role": "user", "text": "q", "timestamp": 1700000010000},
            {"role": "assistant", "text": "a", "timestamp": 1700000025000},
        ]
        self.assertEqual(extract_messages_last_run_ms(msgs), 1700000025000)


class ControllerSidebarActivityTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="umeko-sidebar-538-")
        self.root = Path(self._tmp.name).resolve()
        self.env = patch.dict(os.environ, {"UMEKO_DATA_DIR": str(self.root / "profile"), "UMEKO_LANGUAGE": "zh"})
        self.env.start()
        self.controller = Controller(ROOT)

    def tearDown(self):
        self.controller.close()
        self.env.stop()
        self._tmp.cleanup()

    def test_live_turn_finishes_persists_last_run_at_and_keeps_stable_started_at(self):
        c = self.controller
        ws = self.root / "proj"
        ws.mkdir()
        c._ensure_project(str(ws), reopen=True)
        record = c._view
        record.id = "live-run-1"
        record.workspace = str(ws)
        record.title = "Live task"
        record.action, record.phase, record.ready = "prompt", "running", True
        record.prompt_started = 100.0
        record.prompt_started_at = 1_766_650_000_000
        record.messages = [{"role": "user", "text": "go"}, {"role": "assistant", "text": ""}]
        c._pool.touch(record, current=True)
        c._index_record(record)

        with patch("app.controller_runtime.time.monotonic", return_value=110.0):
            first_flags = c._session_flags(record.id)
        with patch("app.controller_runtime.time.monotonic", return_value=115.0):
            second_flags = c._session_flags(record.id)
        self.assertEqual(first_flags["startedAt"], 1_766_650_000_000)
        self.assertEqual(second_flags["startedAt"], 1_766_650_000_000)
        self.assertTrue(first_flags["running"])

        record.approval = {"id": "req-1", "method": "confirm", "title": "Confirm command"}
        self.assertTrue(c._session_flags(record.id)["waiting"])
        record.approval = {}

        finished_epoch = 1_766_650_042.0
        with patch("app.controller_runtime.time.monotonic", return_value=142.0), \
             patch("app.controller_runtime.time.time", return_value=finished_epoch):
            c._handle_pi_event(record, {"type": "done"})
        meta = c.store.data["sessionMeta"][record.id]
        self.assertEqual(meta["lastTurn"], {"state": "finished", "elapsed": 42.0})
        self.assertEqual(meta["lastRunAt"], 1_766_650_042_000)
        flags = c._session_flags(record.id)
        self.assertEqual(flags["lastRunAt"], 1_766_650_042_000)
        self.assertEqual(flags["lastElapsed"], 42)
        self.assertEqual(flags["outcome"], "finished")

        reloaded = Store(c.store.directory)
        self.assertEqual(reloaded.data["sessionMeta"][record.id]["lastRunAt"], 1_766_650_042_000)

    def test_historical_jsonl_backfills_off_ui_thread_and_refreshes_on_external_write(self):
        c = self.controller
        ws = self.root / "hist"
        ws.mkdir()
        c._ensure_project(str(ws), reopen=True)
        hist_file = self.root / "hist-session.jsonl"
        hist_ts = "2026-12-24T12:00:00Z"
        hist_file.write_text(
            json.dumps({"type": "session", "id": "hist-1", "cwd": str(ws), "timestamp": "2026-12-24T11:55:00Z"}) + "\n"
            + json.dumps({"type": "message", "id": "m1", "timestamp": hist_ts, "message": {"role": "assistant", "content": "done"}}) + "\n",
            encoding="utf-8",
        )
        c._sessions = [
            {"id": "hist-1", "title": "Historical from disk", "workspace": str(ws), "file": str(hist_file)},
            {"id": "blank-1", "title": "Never ran", "workspace": str(ws), "file": ""},
        ]
        c._last_sidebar_rows = None
        main_tid = threading.get_ident()
        call_threads = []
        real_extract = extract_jsonl_last_run_ms

        def spy_extract(path, **kwargs):
            call_threads.append(threading.get_ident())
            return real_extract(path, **kwargs)

        with patch("app.controller.extract_jsonl_last_run_ms", side_effect=spy_extract):
            # Initial GUI-thread read does NOT touch disk synchronously.
            initial_rows = {row["id"]: row for row in c.projectRows if row["kind"] == "session"}
            self.assertEqual(call_threads, [])
            self.assertEqual(initial_rows["hist-1"]["lastRunAt"], 0)
            self.assertEqual(initial_rows["blank-1"]["lastRunAt"], 0)

            # Background worker fills cache off the UI thread and refreshes sidebar.
            self.assertTrue(wait_events(lambda: "hist-1" in c._session_run_times))
            self.assertEqual(len(call_threads), 1)
            self.assertNotEqual(call_threads[0], main_tid)
            rows = {row["id"]: row for row in c.projectRows if row["kind"] == "session"}
            self.assertEqual(rows["hist-1"]["lastRunAt"], normalize_epoch_ms(hist_ts))
            self.assertEqual(rows["blank-1"]["lastRunAt"], 0)
            self.assertEqual(rows["blank-1"]["outcome"], "")

        # Subsequent reads hit cache with zero disk I/O.
        with patch("app.controller.extract_jsonl_last_run_ms", side_effect=AssertionError("should use cache")):
            c._last_sidebar_rows = None
            rows2 = {row["id"]: row for row in c.projectRows if row["kind"] == "session"}
            self.assertEqual(rows2["hist-1"]["lastRunAt"], normalize_epoch_ms(hist_ts))

        # External write appending a newer turn invalidates cache via (mtime_ns, size).
        newer_ts = "2026-12-25T03:30:00Z"
        with hist_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "message", "id": "m2", "timestamp": newer_ts, "message": {"role": "assistant", "content": "external turn"}}) + "\n")
        c._merge_native_sessions([
            {"id": "hist-1", "title": "Historical from disk", "workspace": str(ws), "file": str(hist_file), "fileModifiedAt": int(time.time() * 1000)}
        ])
        self.assertTrue(wait_events(lambda: c._session_run_times.get("hist-1", (None, 0, 0, 0))[3] == normalize_epoch_ms(newer_ts)))
        c._last_sidebar_rows = None
        rows3 = {row["id"]: row for row in c.projectRows if row["kind"] == "session"}
        self.assertEqual(rows3["hist-1"]["lastRunAt"], normalize_epoch_ms(newer_ts))

    def test_backfilled_file_times_are_displayed_without_reordering_undated_chats(self):
        c = self.controller
        ws = self.root / "undated"
        ws.mkdir()
        c._ensure_project(str(ws), reopen=True)
        # The last file was touched most recently, but only the first chat has
        # a real time. Its timestamp deliberately matches its file mtime.
        base = 1_766_650_000_000
        c._sessions = []
        for index, sid in enumerate(("dated", "first", "second")):
            path = ws / (sid + ".jsonl")
            message = {"role": "assistant", "content": "done"}
            if sid == "dated":
                message["timestamp"] = base
            path.write_text(json.dumps({"type": "message", "message": message}) + "\n", encoding="utf-8")
            modified = base // 1000 + index * 60
            os.utime(path, (modified, modified))
            c._sessions.append(dict(id=sid, title=sid, workspace=str(ws), file=str(path)))

        def rows():
            return [row for row in c.projectRows if row["kind"] == "session"]

        c.chatChanged.emit()
        expected = ["dated", "first", "second"]
        self.assertEqual([r["id"] for r in rows()], expected)
        self.assertTrue(wait_events(lambda: all(sid in c._session_run_times for sid in expected)))
        self.assertEqual([r["id"] for r in rows()], expected)
        self.assertEqual([r["lastRunAt"] for r in rows()], [base, base + 60_000, base + 120_000])
        recent = c._sidebar_picker_rows("")
        self.assertEqual([r["id"] for r in recent], expected)
        self.assertEqual([r["lastRunAt"] for r in recent], [base, base + 60_000, base + 120_000])
        c.store.data["sessionMeta"]["second"] = {"lastRunAt": base + 180_000}
        c.chatChanged.emit()
        self.assertEqual([r["id"] for r in rows()], ["second", "dated", "first"])

    def test_rename_and_move_preserve_original_last_run_timestamp(self):
        c = self.controller
        ws = self.root / "rename-ws"
        ws.mkdir()
        c._ensure_project(str(ws), reopen=True)
        orig_ts = "2026-12-18T09:15:00Z"
        orig_ms = normalize_epoch_ms(orig_ts)
        transcript = self.root / "old-session.jsonl"
        transcript.write_text(
            json.dumps({"type": "session", "id": "ren-1", "cwd": str(ws), "timestamp": "2026-12-18T09:00:00Z"}) + "\n"
            + json.dumps({"type": "message", "id": "m1", "timestamp": orig_ts, "message": {"role": "assistant", "content": "reply"}}) + "\n",
            encoding="utf-8",
        )
        now_ms = int(time.time() * 1000)
        # Native listing provides fileModifiedAt = now (after rename/move), NOT lastRunAt.
        c._merge_native_sessions([
            {"id": "ren-1", "title": "Old title", "workspace": str(ws), "file": str(transcript), "fileModifiedAt": now_ms}
        ])
        _ = c.projectRows
        self.assertTrue(wait_events(lambda: c._session_run_times.get("ren-1", (None, 0, 0, 0))[3] == orig_ms))

        # Rename appends session_info with today's timestamp and touches file mtime.
        with transcript.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "session_info", "id": "r1", "timestamp": "2026-12-25T12:00:00Z", "name": "New title"}) + "\n")
        c._merge_native_sessions([
            {"id": "ren-1", "title": "New title", "workspace": str(ws), "file": str(transcript), "fileModifiedAt": now_ms + 5000}
        ])
        self.assertTrue(wait_events(lambda: not c._session_run_time_running and not c._session_run_time_queue))
        c._last_sidebar_rows = None
        row = next(r for r in c.projectRows if r.get("id") == "ren-1")
        self.assertEqual(row["lastRunAt"], orig_ms)

        # Move to a new file path (rewriting header with current mtime) also keeps orig_ms.
        moved = self.root / "moved-session.jsonl"
        moved.write_text(transcript.read_text(encoding="utf-8"), encoding="utf-8")
        c._invalidate_session_run_time("ren-1", str(moved))
        c._sessions[0]["file"] = str(moved)
        self.assertTrue(wait_events(lambda: c._session_run_times.get("ren-1", (None, 0, 0, 0))[0] == str(moved)))
        c._last_sidebar_rows = None
        row_after_move = next(r for r in c.projectRows if r.get("id") == "ren-1")
        self.assertEqual(row_after_move["lastRunAt"], orig_ms)

    def test_record_info_promotion_cleans_pending_run_time_cache(self):
        c = self.controller
        ws = self.root / "promo-ws"
        ws.mkdir()
        record = c._view
        record.id = "pending-abc"
        record.workspace = str(ws)
        c._session_run_times["pending-abc"] = ("/tmp/a.jsonl", 1, 2, 123456)
        c._record_info(record, {"id": "real-uuid-1", "title": "Promoted", "workspace": str(ws)})
        self.assertNotIn("pending-abc", c._session_run_times)

    def test_controller_and_desktop_plugins_new_stubs_do_not_raise(self):
        stub_c = Controller.__new__(Controller)
        self.assertEqual(stub_c._session_last_run_at("s1", session={"id": "s1", "fileModifiedAt": 1700000000000}), 1700000000000)
        self.assertEqual(stub_c._session_last_run_at("s2", session={"id": "s2", "file": "/nonexistent.jsonl"}), 0)
        flags = stub_c._session_flags("s2")
        self.assertEqual(flags["lastRunAt"], 0)
        self.assertFalse(flags["running"])
        stub_c._invalidate_session_run_time("s2", drop_cached=True)

        stub_dp = DesktopPlugins.__new__(DesktopPlugins)
        self.assertEqual(DesktopPlugins.scheduledSessions.fget(stub_dp), {})
        self.assertEqual(DesktopPlugins.scheduledSessionDetails.fget(stub_dp), {})
        stub_dp.scheduledSessionsChanged = types.SimpleNamespace(emit=lambda: None)
        stub_dp._set_scheduled_sessions({"s1"})
        self.assertEqual(DesktopPlugins.scheduledSessions.fget(stub_dp), {"s1": True})
        stub_dp._update_scheduled_session_details({"s1": {"state": "active", "activeCount": 1, "pausedCount": 0, "nextAt": float("nan")}}, [])
        self.assertEqual(DesktopPlugins.scheduledSessionDetails.fget(stub_dp), {})
        stub_dp._set_scheduled_sessions(set(), clear_details=True)
        self.assertEqual(DesktopPlugins.scheduledSessions.fget(stub_dp), {})


class ScheduledSessionDetailsTests(unittest.TestCase):
    def test_scheduled_session_details_distinguishes_active_paused_and_expired_oneshots(self):
        now = int(datetime(2026, 12, 25, 10, 0, tzinfo=timezone.utc).timestamp())
        with tempfile.TemporaryDirectory() as tmp:
            store = ScheduledTasks(Path(tmp) / "schedules.sqlite3")
            # Active recurring timer + paused recurring timer on session A.
            store.save(
                name="Active hourly", message="ping",
                schedule=Schedule("interval", interval_value="1", interval_unit="hours", anchor_at=now),
                enabled=True, now=now, owner="session:sess-a",
            )
            store.save(
                name="Paused daily", message="digest",
                schedule=Schedule.from_dict({"frequency": "daily", "local_time": "09:00", "zone": "UTC"}, now=now),
                enabled=False, now=now, owner="session:sess-a",
            )
            # Only paused timer on session B.
            store.save(
                name="Paused interval", message="check",
                schedule=Schedule("interval", interval_value="30", interval_unit="minutes", anchor_at=now),
                enabled=False, now=now, owner="session:sess-b",
            )
            # Expired model one-shot timer on session C (must NOT appear as paused).
            store.save(
                name="One shot", message="once",
                schedule=Schedule.from_dict({"frequency": "once", "delay_value": 1, "delay_unit": "minutes"}, now=now),
                enabled=True, now=now, owner="session:sess-c", model_oneshot=True,
            )
            runs = store.claim_due(now + 60, eligible_since=now)
            self.assertEqual(len(runs), 1)
            store.finish(runs[0]["id"], "delivered", now + 61)
            # Manual paused future one-shot on session D: paused before due, disappears after due!
            store.save(
                name="Paused future oneshot", message="later",
                schedule=Schedule.from_dict({"frequency": "once", "delay_value": 5, "delay_unit": "minutes"}, now=now),
                enabled=False, now=now, owner="session:sess-d",
            )
            self.assertEqual(store.scheduled_sessions(), {"sess-a"})

            details, expiry = store.scheduled_session_details(now + 65, include_paused_expiry=True)
            self.assertEqual(set(details), {"sess-a", "sess-b", "sess-d"})
            self.assertEqual(expiry, now + 300)
            self.assertEqual(details["sess-a"], {"state": "active", "activeCount": 1, "pausedCount": 1, "nextAt": (now + 3600) * 1000})
            self.assertEqual(details["sess-b"], {"state": "paused", "activeCount": 0, "pausedCount": 1, "nextAt": 0})
            self.assertEqual(details["sess-d"]["state"], "paused")
            self.assertNotIn("sess-c", details)

            # Once now passes the paused one-shot's scheduled time, sess-d disappears cleanly!
            details_after, expiry_after = store.scheduled_session_details(now + 305, include_paused_expiry=True)
            self.assertEqual(set(details_after), {"sess-a", "sess-b"})
            self.assertIsNone(expiry_after)

    def test_desktop_plugins_scheduled_session_details_validates_nan_inf_and_clears_on_stop(self):
        with tempfile.TemporaryDirectory(prefix="umeko-dp-538-") as tmp, \
             patch.dict(os.environ, {"UMEKO_DATA_DIR": tmp, "UMEKO_LANGUAGE": "zh"}):
            c = Controller(ROOT)
            try:
                plugins = c.desktopPlugins
                signals = []
                plugins.scheduledSessionsChanged.connect(lambda: signals.append(True))
                plugins.host_event("scheduled-tasks", {
                    "event": "widget.event",
                    "arguments": {
                        "topic": "scheduledTasks.sessions",
                        "data": {"enabled": True, "ids": ["s1"]},
                    },
                })
                plugins.host_event("scheduled-tasks", {
                    "event": "widget.event",
                    "arguments": {
                        "topic": "scheduledTasks.sessionDetails",
                        "data": {
                            "updated": {
                                "s1": {"state": "active", "activeCount": 2, "pausedCount": 0, "nextAt": 1766660000000},
                                "s2": {"state": "paused", "activeCount": 0, "pausedCount": 1, "nextAt": 0},
                                "bad-state": {"state": "unknown", "activeCount": 1},
                                "bad-nan": {"state": "active", "activeCount": 1, "pausedCount": 0, "nextAt": float("nan")},
                                "bad-inf": {"state": "active", "activeCount": 1, "pausedCount": 0, "nextAt": float("inf")},
                                "bad-ninf": {"state": "active", "activeCount": 1, "pausedCount": 0, "nextAt": float("-inf")},
                                "bad-bool": {"state": "active", "activeCount": True, "pausedCount": 0, "nextAt": 0},
                            },
                            "removed": [],
                        },
                    },
                })
                self.assertEqual(set(plugins.scheduledSessionDetails), {"s1", "s2"})
                self.assertEqual(plugins.scheduledSessionDetails["s1"]["activeCount"], 2)
                self.assertEqual(plugins.scheduledSessionDetails["s2"]["state"], "paused")
                self.assertTrue(signals)

                plugins.host_event("scheduled-tasks", {
                    "event": "widget.event",
                    "arguments": {
                        "topic": "scheduledTasks.sessionDetails",
                        "data": {"updated": {}, "removed": ["s2"]},
                    },
                })
                self.assertEqual(set(plugins.scheduledSessionDetails), {"s1"})

                # Stopping the scheduled-tasks worker clears BOTH scheduledSessions and scheduledSessionDetails!
                plugins.stop("scheduled-tasks")
                self.assertEqual(plugins.scheduledSessions, {})
                self.assertEqual(plugins.scheduledSessionDetails, {})
            finally:
                c.close()


if __name__ == "__main__":
    unittest.main()
