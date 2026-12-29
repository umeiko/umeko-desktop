"""Unit tests for experimental async auto-compaction state, settings, and transcript projection."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from app.chat_model import ChatModel
from app.controller import Controller
from app.storage import Store
from app.transcript_index import TranscriptRepository
from app.transcripts import compaction_view, present

ROOT = Path(__file__).resolve().parents[1]
EVENT_ID = "8a2f7e44-1f90-4a8e-b3c1-445210a3f902"


class AsyncCompactionUnitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_default_setting_is_opt_in_false(self):
        with tempfile.TemporaryDirectory(prefix="umeko-async-store-") as temp:
            store = Store(Path(temp))
            self.assertIs(store.data["agent"]["asyncAutoCompaction"], False)

    def test_async_compaction_receipt_projects_and_reopens_cleanly(self):
        entry = {
            "type": "custom",
            "customType": "umeko-compaction",
            "id": "async-done-1",
            "parentId": "m2",
            "timestamp": "2026-11-30T10:00:00Z",
            "data": {
                "version": 2,
                "eventId": EVENT_ID,
                "state": "success",
                "mode": "auto",
                "async": True,
                "before": 92000,
                "after": 18000,
                "afterEstimated": True,
                "summary": "## Summary\nKept latest context.",
                "error": "",
            },
        }
        row = compaction_view(entry)
        self.assertIsNotNone(row)
        self.assertIs(row["compaction"]["async"], True)
        self.assertEqual(row["compaction"]["state"], "success")

        # Malformed async field is rejected
        bad = json.loads(json.dumps(entry))
        bad["data"]["async"] = "yes"
        self.assertIsNone(compaction_view(bad))

        # Reopen from JSONL via TranscriptRepository produces no interrupted error
        with tempfile.TemporaryDirectory(prefix="umeko-async-index-") as temp:
            root = Path(temp)
            session_file = root / "session.jsonl"
            lines = [
                {"type": "session", "id": "s1", "cwd": str(root)},
                {"type": "message", "id": "m1", "parentId": None,
                 "message": {"role": "user", "content": [{"type": "text", "text": "hello"}]}},
                {"type": "message", "id": "m2", "parentId": "m1",
                 "message": {"role": "assistant", "content": [{"type": "text", "text": "world"}]}},
                entry,
            ]
            session_file.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
            snapshot = TranscriptRepository(root / "cache").open(session_file)
            self.assertEqual(snapshot.count, 3)
            last = snapshot.row(2)
            self.assertEqual(last["customType"], "umeko-compaction")
            self.assertIs(last["compaction"]["async"], True)
            self.assertEqual(last["compaction"]["state"], "success")
            self.assertEqual(last["compaction"]["error"], "")
            projected = ChatModel.project(present(lines[1:], str(root))[0])
            self.assertEqual(projected[-1]["compaction"]["async"], True)

    def test_controller_live_toggle_and_non_blocking_async_events(self):
        with tempfile.TemporaryDirectory(prefix="umeko-async-ctrl-") as temp:
            root = Path(temp)
            with patch.dict(os.environ, {"UMEKO_DATA_DIR": str(root / "data")}):
                controller = Controller(ROOT)
                try:
                    record = controller._view
                    writes = []
                    record.process = object()  # Dummy live process sentinel
                    with patch.object(controller._pool, "write", lambda r, payload: writes.append((r, payload))):
                        self.assertIs(controller.store.data["agent"]["asyncAutoCompaction"], False)
                        self.assertTrue(controller.setAsyncAutoCompaction(True))
                        self.assertIs(controller.store.data["agent"]["asyncAutoCompaction"], True)
                        self.assertEqual(writes[-1], (record, {"type": "async_auto_compaction", "enabled": True}))

                    # Start background async compaction: non-blocking!
                    record.messages = [
                        {"role": "user", "text": "q1", "entryId": "e1", "error": False},
                        {"role": "assistant", "text": "a1", "entryId": "e2", "error": False},
                    ]
                    controller._handle_pi_event(record, {
                        "type": "async_compaction",
                        "eventId": EVENT_ID,
                        "state": "running",
                        "before": 88000,
                        "threshold": 87040,
                        "contextWindow": 128000,
                        "anchorEntryId": "e2",
                        "timestamp": "2026-11-30T10:00:00Z",
                    })
                    self.assertTrue(controller.asyncCompacting)
                    self.assertFalse(controller.busy)
                    self.assertFalse(controller.compacting)
                    self.assertEqual(record.messages[-1]["customType"], "umeko-async-compaction")

                    # A normal turn finishes with state + done while async compaction is still running:
                    # asyncCompacting and the running gray tag MUST remain intact!
                    controller._handle_pi_event(record, {
                        "type": "state",
                        "session": {"id": "s1", "title": "test", "workspace": str(root)},
                        "messages": [
                            {"role": "user", "text": "q1", "entryId": "e1", "error": False},
                            {"role": "assistant", "text": "a1", "entryId": "e2", "error": False},
                            {"role": "user", "text": "q2", "entryId": "e3", "error": False},
                            {"role": "assistant", "text": "a2", "entryId": "e4", "error": False},
                        ],
                        "tree": [],
                        "sessions": [],
                        "resources": {"tools": [], "skills": [], "extensions": [], "diagnostics": []},
                        "contextUsage": {},
                        "leafId": "e4",
                    })
                    controller._handle_pi_event(record, {"type": "done", "action": "prompt"})
                    self.assertTrue(controller.asyncCompacting)
                    notice_indices = [i for i, m in enumerate(record.messages) if m.get("customType") == "umeko-async-compaction"]
                    self.assertEqual(notice_indices, [2])  # Anchored right after e2!

                    # Background compaction completes and appends persisted completion tag at the bottom!
                    controller._handle_pi_event(record, {
                        "type": "compaction_event",
                        "entryId": "e5",
                        "timestamp": "2026-11-30T10:00:15Z",
                        "version": 2,
                        "eventId": EVENT_ID,
                        "state": "success",
                        "mode": "auto",
                        "async": True,
                        "before": 88000,
                        "after": 19000,
                        "afterEstimated": True,
                        "summary": "## Summary\nDone.",
                        "error": "",
                    })
                    self.assertFalse(controller.asyncCompacting)
                    self.assertFalse(any(m.get("customType") == "umeko-async-compaction" for m in record.messages))
                    self.assertEqual(record.messages[-1]["customType"], "umeko-compaction")
                    self.assertIs(record.messages[-1]["compaction"]["async"], True)
                    self.assertEqual(record.messages[-1]["compaction"]["state"], "success")

                    # Process exit cleans up any in-progress async compaction state
                    controller._handle_pi_event(record, {
                        "type": "async_compaction",
                        "eventId": "00000000-0000-0000-0000-000000000001",
                        "state": "running",
                        "before": 90000,
                        "timestamp": "2026-11-30T10:01:00Z",
                    })
                    self.assertTrue(controller.asyncCompacting)
                    record.process = None
                    controller._handle_pi_event(record, {"type": "exit"})
                    self.assertFalse(controller.asyncCompacting)
                    self.assertFalse(any(m.get("customType") == "umeko-async-compaction" for m in record.messages))
                finally:
                    record.process = None
                    controller.close()


if __name__ == "__main__":
    unittest.main()
