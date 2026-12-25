"""Unit tests for sidebar elapsed time, last-run extraction, and timer status details (issue #538)."""
from __future__ import annotations

from datetime import datetime, timezone
import importlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "plugin-runtime"))

from app.controller import Controller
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

            # 4. Oversized >16 KiB single message falls back to mtime instead of returning 0.
            huge = root / "huge.jsonl"
            huge.write_text(
                json.dumps({"type": "session", "id": "s3", "cwd": tmp, "timestamp": "2026-12-20T00:00:00Z"}) + "\n"
                + json.dumps({"type": "message", "id": "m1", "message": {"role": "assistant", "content": "x" * 24000}}) + "\n",
                encoding="utf-8",
            )
            self.assertGreater(extract_jsonl_last_run_ms(str(huge)), 0)

            # 5. Missing / invalid paths return 0 cleanly.
            self.assertEqual(extract_jsonl_last_run_ms(str(root / "missing.jsonl")), 0)
            self.assertEqual(extract_jsonl_last_run_ms(""), 0)
            self.assertEqual(extract_jsonl_last_run_ms("bad\x00path"), 0)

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

        # Repeated sidebar refreshes during a live turn keep startedAt constant (zero churn).
        with patch("app.controller_runtime.time.monotonic", return_value=110.0):
            first_flags = c._session_flags(record.id)
        with patch("app.controller_runtime.time.monotonic", return_value=115.0):
            second_flags = c._session_flags(record.id)
        self.assertEqual(first_flags["startedAt"], 1_766_650_000_000)
        self.assertEqual(second_flags["startedAt"], 1_766_650_000_000)
        self.assertTrue(first_flags["running"])

        # Waiting approval flag surfaces cleanly while turn is active.
        record.approval = {"id": "req-1", "method": "confirm", "title": "Confirm command"}
        self.assertTrue(c._session_flags(record.id)["waiting"])
        record.approval = {}

        # Finishing records lastRunAt alongside exact lastTurn and survives reload.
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

        # Reload store from disk and verify lastRunAt persists.
        reloaded = Store(c.store.directory)
        self.assertEqual(reloaded.data["sessionMeta"][record.id]["lastRunAt"], 1_766_650_042_000)

    def test_historical_jsonl_and_never_run_sessions_populate_rows_accurately(self):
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
        rows = {row["id"]: row for row in c.projectRows if row["kind"] == "session"}
        self.assertEqual(rows["hist-1"]["lastRunAt"], normalize_epoch_ms(hist_ts))
        self.assertEqual(rows["blank-1"]["lastRunAt"], 0)
        self.assertEqual(rows["blank-1"]["outcome"], "")

        # Subsequent refresh hits cache without re-reading disk.
        with patch("app.controller.extract_jsonl_last_run_ms", side_effect=AssertionError("should use cache")):
            c._last_sidebar_rows = None
            rows2 = {row["id"]: row for row in c.projectRows if row["kind"] == "session"}
            self.assertEqual(rows2["hist-1"]["lastRunAt"], normalize_epoch_ms(hist_ts))


class ScheduledSessionDetailsTests(unittest.TestCase):
    def test_scheduled_session_details_distinguishes_active_paused_and_expired(self):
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
            # Expired one-shot timer on session C (must NOT appear as paused).
            oneshot = store.save(
                name="One shot", message="once",
                schedule=Schedule.from_dict({"frequency": "once", "delay_value": 1, "delay_unit": "minutes"}, now=now),
                enabled=True, now=now, owner="session:sess-c", model_oneshot=True,
            )
            runs = store.claim_due(now + 60, eligible_since=now)
            self.assertEqual(len(runs), 1)
            store.finish(runs[0]["id"], "delivered", now + 61)
            self.assertEqual(store.scheduled_sessions(), {"sess-a"})

            details = store.scheduled_session_details(now + 65)
            self.assertEqual(set(details), {"sess-a", "sess-b"})
            self.assertEqual(details["sess-a"]["state"], "active")
            self.assertEqual(details["sess-a"]["activeCount"], 1)
            self.assertEqual(details["sess-a"]["pausedCount"], 1)
            self.assertEqual(details["sess-a"]["nextAt"], (now + 3600) * 1000)
            self.assertEqual(details["sess-b"]["state"], "paused")
            self.assertEqual(details["sess-b"]["activeCount"], 0)
            self.assertEqual(details["sess-b"]["pausedCount"], 1)
            self.assertEqual(details["sess-b"]["nextAt"], 0)
            self.assertNotIn("sess-c", details)
            self.assertTrue(oneshot)

    def test_desktop_plugins_scheduled_session_details_event_updates_and_clears(self):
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
                        "topic": "scheduledTasks.sessionDetails",
                        "data": {
                            "updated": {
                                "s1": {"state": "active", "activeCount": 2, "pausedCount": 0, "nextAt": 1766660000000, "delivering": False},
                                "s2": {"state": "paused", "activeCount": 0, "pausedCount": 1, "nextAt": 0, "delivering": False},
                                "bad": {"state": "unknown", "activeCount": 1},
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

                plugins._set_scheduled_sessions(set(), clear_details=True)
                self.assertEqual(plugins.scheduledSessionDetails, {})
            finally:
                c.close()


if __name__ == "__main__":
    unittest.main()
