"""Children left running by a killed process read as stopped with their own calls.

Live children are view state: their start or stop re-reads only the indexed
rows that store them, never the whole conversation list.
"""
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from collections import OrderedDict
from concurrent.futures import Future
from contextlib import closing, nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal

import app.transcripts as transcripts
from app import transcript_worker
from app.chat_model import ChatModel
from app.controller import Controller
from app.controller_runtime import PiControllerMixin
from app.pi_sessions import SessionState
from app.subagents import Subagents
from app.transcript_history import RecentHistory
from app.transcript_index import SCHEMA, LARGE_FILE, PAGE_ROWS, TranscriptRepository
from app.transcripts import child_tool_uses, preview
from tests.test_transcript_worker import repository_worker


def write_jsonl(file, entries, tail=""):
    file.write_text("".join(json.dumps(entry) + "\n" for entry in entries) + tail, encoding="utf-8")


def child_entries(calls):
    """A child with an automatic compaction and two results on an abandoned branch."""
    entries = [{"type": "session", "version": 3, "id": "child-session", "cwd": "."}]
    parent = None

    def add(entry, source=None):
        nonlocal parent
        entry = {**entry, "id": "e" + str(len(entries)), "parentId": parent if source is None else source}
        entries.append(entry)
        parent = entry["id"]

    add({"type": "message", "message": {"role": "user", "content": "Inspect"}})
    for index in range(calls):
        add({"type": "message", "message": {"role": "assistant", "content": [
            {"type": "toolCall", "id": "call-" + str(index), "name": "read", "arguments": {}}]}})
        add({"type": "message", "message": {"role": "toolResult", "toolCallId": "call-" + str(index), "content": []}})
        if index == 5:
            fork = parent
            add({"type": "message", "message": {"role": "toolResult", "toolCallId": "abandoned-1", "content": []}})
            add({"type": "message", "message": {"role": "toolResult", "toolCallId": "abandoned-2", "content": []}})
            add({"type": "compaction", "summary": "Earlier reads", "firstKeptEntryId": fork}, fork)
    return entries


def snapshot_entry(child, tool_uses, parent="launch", identifier="snapshot"):
    return {"type": "custom", "customType": "umeko-subagent", "id": identifier, "parentId": parent, "data": {
        "version": 1, "toolCallId": "call", "ownerEntryId": "launch", "tool": {
            "id": "subagent:a", "name": "subagent", "arguments": {"type": "Explore", "task": "Inspect", "mode": "background"},
            "state": "running", "result": "",
            "subagent": {"id": "a", "type": "Explore", "status": "running", "toolUses": tool_uses, "outputFile": str(child)}}}}


def parent_entries(child, tool_uses=0, padding=0):
    entries = [{"type": "session", "version": 3, "id": "parent", "cwd": "."}]
    parent = None
    for index in range(padding):
        for role in ("user", "assistant"):
            entries.append({"type": "message", "id": f"pad-{role}-{index}", "parentId": parent,
                            "message": {"role": role, "content": [{"type": "text", "text": f"{role} {index} " + "x" * 2000}]}})
            parent = entries[-1]["id"]
    entries.append({"type": "message", "id": "ask", "parentId": parent,
                    "message": {"role": "user", "content": [{"type": "text", "text": "Delegate"}]}})
    entries.append({"type": "message", "id": "launch", "parentId": "ask", "message": {"role": "assistant", "content": [
        {"type": "toolCall", "id": "call", "name": "subagent", "arguments": {"prompt": "Inspect"}}]}})
    entries.append(snapshot_entry(child, tool_uses))
    return entries


def resume_entries(child, tool_uses):
    """The parent after a resume of child a whose run was cut off again."""
    entries = parent_entries(child, tool_uses)
    entries.append({"type": "message", "id": "again", "parentId": "snapshot",
                    "message": {"role": "user", "content": [{"type": "text", "text": "Continue"}]}})
    entries.append({"type": "message", "id": "resume", "parentId": "again", "message": {"role": "assistant", "content": [
        {"type": "toolCall", "id": "resume-call", "name": "subagent",
         "arguments": {"prompt": "Read one more file", "subagent_id": "a"}}]}})
    entries.append({"type": "custom", "customType": "umeko-subagent-link", "id": "link", "parentId": "resume",
                    "data": {"version": 1, "toolCallId": "resume-call", "subagentId": "subagent:a"}})
    return entries


def tool_children(rows):
    return [(tool["subagent"]["status"], tool["subagent"]["toolUses"]) for row in rows
            for tool in row.get("tools", ()) if tool.get("subagent") and not tool["subagent"].get("resumeCall")]


def children(rows):
    """What the child cards read: projected activity steps."""
    return [(agent["status"], agent["toolUses"]) for row in rows for step in row.get("activity", ())
            if step.get("kind") == "subagents" for agent in step["agents"]]


def opened_children(test, files):
    """Counts the child transcripts opened while the context is active."""
    opened, original = [], Path.open

    def tracked(path, *args, **kwargs):
        if str(path) in files:
            opened.append(str(path))
        return original(path, *args, **kwargs)
    return opened, patch.object(Path, "open", tracked)


class Temporary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="umeko-subagent-recovery-")
        self.root = Path(self.temp.name)
        self.child = self.root / "child.jsonl"
        self.parent = self.root / "parent.jsonl"
        with getattr(transcripts, "_child_tool_counts_lock", nullcontext()):
            transcripts._child_tool_counts.clear()

    def tearDown(self):
        self.temp.cleanup()


class SubagentRecoveryTests(Temporary):
    def read(self, **options):
        rows, _ = preview(self.parent, **options)
        return tool_children(rows) + children(ChatModel.project(rows))

    def test_killed_running_snapshot_reads_as_stopped_with_child_calls(self):
        write_jsonl(self.child, child_entries(12))
        write_jsonl(self.parent, parent_entries(self.child))
        self.assertEqual(self.read(), [("stopped", 12), ("stopped", 12)])

    def test_resumed_child_counts_on_from_the_recovered_value(self):
        write_jsonl(self.child, child_entries(13))
        write_jsonl(self.parent, resume_entries(self.child, 12))
        rows, _ = preview(self.parent)
        self.assertEqual(tool_children(rows), [("stopped", 13)])
        resumed = [tool["subagent"] for row in rows for tool in row.get("tools", ())
                   if tool.get("subagent", {}).get("resumeCall")]
        self.assertEqual(len(resumed), 1)
        self.assertNotIn("toolUses", resumed[0])
        self.assertEqual(resumed[0]["status"], "stopped")

    def test_incomplete_final_child_line_is_skipped(self):
        write_jsonl(self.child, child_entries(12), tail='{"type":"message","id":"partial","parentId":"e30","message":{"role":"toolRes')
        write_jsonl(self.parent, parent_entries(self.child))
        self.assertEqual(self.read(), [("stopped", 12), ("stopped", 12)])

    def test_missing_child_file_keeps_the_saved_count(self):
        write_jsonl(self.parent, parent_entries(self.root / "missing.jsonl", tool_uses=5))
        self.assertEqual(self.read(), [("stopped", 5), ("stopped", 5)])

    def test_empty_child_path_reads_as_stopped_with_the_saved_count(self):
        write_jsonl(self.parent, parent_entries("", tool_uses=5))
        self.assertEqual(self.read(), [("stopped", 5), ("stopped", 5)])

    def test_empty_child_file_keeps_the_saved_count(self):
        self.child.write_bytes(b"")
        write_jsonl(self.parent, parent_entries(self.child, tool_uses=5))
        self.assertEqual(self.read(), [("stopped", 5), ("stopped", 5)])

    def test_saved_count_above_the_child_transcript_is_kept(self):
        write_jsonl(self.child, child_entries(12))
        write_jsonl(self.parent, parent_entries(self.child, tool_uses=20))
        self.assertEqual(self.read(), [("stopped", 20), ("stopped", 20)])

    def test_live_child_stays_running(self):
        write_jsonl(self.child, child_entries(12))
        write_jsonl(self.parent, parent_entries(self.child))
        self.assertEqual(self.read(live_subagents=frozenset({"a"})), [("running", 0), ("running", 0)])

    def test_large_parent_indexed_while_running_resolves_when_read(self):
        write_jsonl(self.child, child_entries(3))
        write_jsonl(self.parent, parent_entries(self.child, padding=80))
        self.assertGreater(self.parent.stat().st_size, LARGE_FILE)
        cache = self.root / "cache"
        # Indexed while the child runs: the stored rows keep the running snapshot.
        indexed = TranscriptRepository(cache).open(self.parent)
        last = indexed.count - 1
        # The process is killed; the child had finished nine more calls.
        write_jsonl(self.child, child_entries(12))
        reopened = TranscriptRepository(cache).open(self.parent)
        self.assertEqual(reopened.revision, indexed.revision)
        self.assertEqual(children([reopened.cached(last)]), [("stopped", 12)])
        self.assertEqual(children([reopened.row(last)]), [("stopped", 12)])
        self.assertEqual(children([reopened.cached(last, frozenset({"a"}))]), [("running", 0)])
        self.assertEqual(children([reopened.row(last, frozenset({"a"}))]), [("running", 0)])


class ChildCountCacheTests(Temporary):
    def files(self, count):
        result = []
        for index in range(count):
            file = self.root / f"child-{index}.jsonl"
            write_jsonl(file, child_entries(index % 5))
            result.append(file)
        return result

    def test_recounting_recent_children_reads_no_file(self):
        files = self.files(100)
        for file in files:
            self.assertEqual(child_tool_uses(file), files.index(file) % 5)
        opened, tracking = opened_children(self, {str(file) for file in files})
        with tracking:
            counts = [child_tool_uses(file) for file in files]
        self.assertEqual(counts, [index % 5 for index in range(100)])
        self.assertEqual(opened, [])

    def test_a_lookup_racing_a_concurrent_eviction_still_counts(self):
        file = self.files(1)[0]

        class Racing(OrderedDict):
            def __contains__(self, key):
                found = super().__contains__(key)
                self.clear()  # Another thread evicts between a check and a read.
                return found
        with patch.object(transcripts, "_child_tool_counts", Racing()):
            self.assertEqual(child_tool_uses(file), 0)
            self.assertEqual(child_tool_uses(file), 0)

    def test_threads_counting_the_same_children_agree(self):
        files = self.files(300)
        errors, results = [], []

        def work(offset):
            try:
                for step in range(300):
                    index = (offset * 37 + step) % len(files)
                    results.append(child_tool_uses(files[index]) == index % 5)
            except Exception as error:
                errors.append(error)
        threads = [threading.Thread(target=work, args=(offset,)) for offset in range(12)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertTrue(all(results))
        self.assertLessEqual(len(transcripts._child_tool_counts), getattr(transcripts, "CHILD_COUNT_CACHE", 256))


class WarmupTests(Temporary):
    def test_open_and_open_recent_warm_without_reading_child_transcripts(self):
        write_jsonl(self.child, child_entries(12))
        write_jsonl(self.parent, parent_entries(self.child, padding=80))
        repository = TranscriptRepository(self.root / "cache")
        opened, tracking = opened_children(self, {str(self.child)})
        with tracking:
            recent = repository.open_recent(self.parent, messages=24, chunk=4096)
            complete = repository.open(self.parent)
        self.assertTrue(recent.partial)
        self.assertGreater(complete.count, recent.count)
        self.assertEqual(opened, [])
        # Readers still resolve the stored running child when they ask.
        self.assertEqual(children([complete.row(complete.count - 1)]), [("stopped", 12)])


class IndexedRecoveryChecks:
    def setUp(self):
        super().setUp()
        self.worker = self.enterContext(repository_worker(self.use_worker))
        self.calls = {}
        if self.use_worker:
            self.assertIsNotNone(self.worker, "Build the transcript worker before running these tests")
            for name in ("scan_entries", "scan_tail", "read_compact"):
                self.enterContext(patch.object(self.worker, name, side_effect=self.observe(name)))
        else:
            self.assertIsNone(self.worker)
        self.repo = TranscriptRepository(self.root / "index")

    def observe(self, name):
        method = getattr(self.worker, name)

        def call(*args, **kwargs):
            result = method(*args, **kwargs)
            if result is not None:
                self.calls.setdefault(name, []).append(result)
            return result

        return call

    def assert_path(self, *operations):
        if self.use_worker:
            self.assertIs(transcript_worker.shared_worker(), self.worker)
            for operation in operations:
                self.assertIn(operation, self.calls)
        else:
            self.assertIsNone(transcript_worker.shared_worker())

    def write_parent(self, size=80):
        write_jsonl(self.child, child_entries(12))
        write_jsonl(self.parent, parent_entries(self.child, padding=size))

    def test_warm_open_and_recent(self):
        WarmupTests.test_open_and_open_recent_warm_without_reading_child_transcripts(self)
        self.assert_path("scan_entries", "scan_tail", "read_compact")

    def test_force_quit_reopen_large_and_small(self):
        for padding, status in ((80, "running"), (0, "queued")):
            with self.subTest(padding=padding, status=status):
                write_jsonl(self.child, child_entries(3))
                entries = parent_entries(self.child, padding=padding)
                tool = entries[-1]["data"]["tool"]
                tool["state"] = status
                tool["subagent"]["status"] = status
                write_jsonl(self.parent, entries)
                self.assertEqual(self.parent.stat().st_size > LARGE_FILE, bool(padding))
                indexed = self.repo.open(self.parent)
                row = indexed.subagent_rows[-1][0]
                self.assertEqual(children([indexed.row(row, None)]), [(status, 0)])
                write_jsonl(self.child, child_entries(12))
                reopened = TranscriptRepository(self.repo.directory).open(self.parent)
                self.assertEqual(reopened.subagent_rows, indexed.subagent_rows)
                self.assertEqual(children([reopened.row(row)]), [("stopped", 12)])
                if not padding:
                    rows, _ = preview(self.parent)
                    self.assertEqual(tool_children(rows), [("stopped", 12)])
        self.assert_path("scan_entries", "read_compact")

    def test_switch_warms_without_reading_children_or_rewriting_parent(self):
        self.write_parent()
        original = self.parent.read_bytes()
        other = self.root / "other.jsonl"
        write_jsonl(other, parent_entries(self.child, padding=80))
        opened, tracking = opened_children(self, {str(self.child)})
        with tracking:
            self.repo.open(self.parent)
            self.repo.open(other)
            recent = self.repo.open_recent(self.parent, messages=24, chunk=4096)
            returned = self.repo.open(self.parent)
        self.assertIsNotNone(recent)
        self.assertEqual(opened, [])
        last = returned.count - 1
        self.assertEqual(children([returned.row(last, frozenset({"a"}))]), [("running", 0)])
        self.assertEqual(children([returned.row(last)]), [("stopped", 12)])
        self.assertEqual(self.parent.read_bytes(), original)
        self.assert_path("scan_entries", "scan_tail", "read_compact")

    def test_schema_9_upgrade(self):
        IndexUpgradeTests.test_a_schema_9_index_is_rebuilt_with_its_children(self)
        self.assert_path("scan_entries", "read_compact")

    def test_rewrite_removes_existing_child_index_rows(self):
        self.write_parent()
        previous = self.repo.open(self.parent)
        self.assertTrue(previous.subagent_rows)
        with closing(sqlite3.connect(previous.database)) as db:
            self.assertEqual(db.execute("SELECT value FROM meta WHERE key='schema'").fetchone(), (str(SCHEMA),))
            self.assertTrue(db.execute("SELECT seq,id FROM subagents").fetchall())
        written = parent_entries(self.child)
        write_jsonl(self.parent, [written[0], written[1]])
        refreshed = self.repo.open(self.parent)
        self.assertEqual(refreshed.subagent_rows, ())
        with closing(sqlite3.connect(previous.database)) as db:
            self.assertEqual(db.execute("SELECT seq,id FROM subagents").fetchall(), [])
        self.assert_path("scan_entries", "read_compact")

    def test_appended_completion_rebuilds_the_original_owner(self):
        self.write_parent(0)
        entries = parent_entries(self.child)
        later = parent_entries(self.child, padding=80)[1:-3]
        later[0]["parentId"] = "snapshot"
        write_jsonl(self.parent, entries + later)
        before = self.repo.open(self.parent)
        (row, child_id), = before.subagent_rows
        self.assertEqual(child_id, "a")
        self.assertLess(row, before.count - PAGE_ROWS)
        self.assertEqual(children([before.row(row, None)]), [("running", 0)])
        completion = snapshot_entry(self.child, 12, parent=later[-1]["id"], identifier="completed")
        tool = completion["data"]["tool"]
        tool["state"] = tool["subagent"]["status"] = "completed"
        with self.parent.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(completion) + "\n")
        self.calls.clear()
        after = self.repo.open(self.parent)
        self.assertEqual(after.parsed_entries, 1)
        self.assertEqual(after.subagent_rows, ())
        self.assertEqual(children([after.row(row)]), [("completed", 12)])
        self.assert_path("scan_entries", "read_compact")
        if self.use_worker:
            self.assertEqual(self.calls["scan_entries"][-1]["subagent_owners"], ["launch"])


class PythonIndexedRecoveryTests(IndexedRecoveryChecks, Temporary):
    use_worker = False


class WorkerIndexedRecoveryTests(IndexedRecoveryChecks, Temporary):
    use_worker = True

    def test_compact_rows_match_python_including_child_index(self):
        self.write_parent()
        rust = self.repo.open(self.parent)
        self.assert_path("scan_entries", "read_compact")
        with repository_worker(False) as worker:
            self.assertIsNone(worker)
            python = TranscriptRepository(self.root / "python-index").open(self.parent)
        self.assertEqual(rust.count, python.count)
        self.assertEqual(rust.subagent_rows, ((rust.count - 1, "a"),))
        self.assertEqual(rust.subagent_rows, python.subagent_rows)
        for row in range(rust.count):
            self.assertEqual(rust.row(row), python.row(row))


class SyncReader:
    """Runs page reads at once, so the model's behaviour is deterministic."""

    def submit(self, function, *args):
        future = Future()
        try:
            future.set_result(function(*args))
        except Exception as error:
            future.set_exception(error)
        return future

    def shutdown(self, **_):
        pass


class View(QObject):
    """The parts of Controller that the chat list update reads."""
    messageCountChanged = Signal()
    viewChanged = Signal()
    historyResumed = Signal()
    chatChanged = Signal()
    update_chat_model = Controller._update_chat_model

    def __init__(self, record):
        super().__init__()
        self._view, self._closing, self._view_open_generation = record, False, 1
        self._stream_projection = False
        self._chat_model = ChatModel(reader=SyncReader())
        self._session_preview = SimpleNamespace(busy_until=0, historyResumed=self.historyResumed,
                                                history_blocked=False, epoch=0, speculation_epoch=0)
        self.resets, self.changed = 0, []
        self._chat_model.modelAboutToBeReset.connect(self.count_reset)
        self._chat_model.dataChanged.connect(lambda first, last, *_: self.changed.extend(range(first.row(), last.row() + 1)))

    def count_reset(self):
        self.resets += 1


class LiveChildrenTests(Temporary):
    def record(self, transcript):
        return SimpleNamespace(id="session", transcript=transcript, process=object(), compaction_running=False,
                               compaction_event_id="", subagents={"a": {"status": "running"}}, messages=[],
                               projection_dirty_from=None, preparing_tools=[], follow_tail=True, scroll_index=-1,
                               history_pending=None, history_wanted=False, body_dirty=False)

    def large_session(self):
        write_jsonl(self.child, child_entries(12))
        write_jsonl(self.parent, parent_entries(self.child, padding=80))
        return TranscriptRepository(self.root / "cache").open(self.parent)

    def stored_row(self, snapshot):
        # The launch and its running snapshot are the last row of the session.
        return snapshot.count - 1

    def message(self, view, row):
        return children([view._chat_model.message(row)])

    def test_children_starting_and_stopping_in_the_tail_never_reset_the_list(self):
        snapshot = self.large_session()
        record = self.record(snapshot)
        view = View(record)
        view.update_chat_model()
        view.resets = 0
        for index in range(10):
            record.subagents[f"s{index}"] = {"status": "running"}
            view.update_chat_model()
        for index in range(10):
            record.subagents[f"s{index}"]["status"] = "completed"
            view.update_chat_model()
        self.assertEqual(view.resets, 0)
        self.assertIs(record.transcript, snapshot)
        self.assertIs(view._chat_model.snapshot, snapshot)

    def test_process_exit_rereads_only_the_rows_storing_its_children(self):
        snapshot = self.large_session()
        record = self.record(snapshot)
        view = View(record)
        view.update_chat_model()
        row = self.stored_row(snapshot)
        view._chat_model.requestRange(row, row)
        self.assertEqual(self.message(view, row), [("running", 0)])
        view.resets, view.changed = 0, []
        record.process = None
        view.update_chat_model()
        self.assertEqual(view.resets, 0)
        self.assertEqual(set(view.changed), {row})
        self.assertEqual(self.message(view, row), [("stopped", 12)])

    def test_first_open_completes_while_children_start_and_stop(self):
        write_jsonl(self.child, child_entries(12))
        write_jsonl(self.parent, parent_entries(self.child, padding=80))
        repository = TranscriptRepository(self.root / "cache")
        recent = repository.open_recent(self.parent, messages=24, chunk=4096)
        record = self.record(recent)
        view = View(record)
        view.transcripts = repository
        view.update_chat_model()
        view.resets = 0
        for index in range(4):
            record.subagents[f"s{index}"] = {"status": "running"}
            view.update_chat_model()
        record.subagents["a"]["status"] = "completed"
        view.update_chat_model()
        history = RecentHistory(view)
        try:
            complete = repository.open(self.parent)
            record.history_wanted = True
            history._finished({"id": "session", "recent": recent, "generation": 1, "snapshot": complete,
                               "epoch": 0, "speculation_epoch": 0,
                               "same": repository.same_tail(recent, complete)})
            view.update_chat_model()
        finally:
            history.close()
        self.assertEqual(record.transcript.count, complete.count)
        self.assertIs(record.transcript.extends, recent)
        self.assertEqual(view._chat_model.base_count, complete.count)
        self.assertEqual(view.resets, 0)


class StateEventTests(Temporary):
    def test_state_without_a_process_reads_children_as_stopped(self):
        write_jsonl(self.child, child_entries(12))
        write_jsonl(self.parent, parent_entries(self.child))
        raw, _ = preview(self.parent, live_subagents=None)
        child_tool_uses(self.child)  # Counted earlier, as after the first open.
        record = SessionState()
        record.process, record.subagents = None, {"a": {"id": "a", "status": "running"}}
        controller = MagicMock()
        controller._closing, controller._view = False, record
        controller.store.data = {"projects": [], "sessionMeta": {}}
        controller._pool.records = {}
        controller._resolve_children = lambda *args: Controller._resolve_children(controller, *args)
        PiControllerMixin._handle_pi_event(controller, record, {
            "type": "state", "session": {}, "messages": raw, "tree": [], "resources": {}, "sessions": []})
        self.assertEqual(tool_children(record.messages), [("stopped", 12)])


def child_snapshot(identifier, call, child, tool_uses, entry_id, parent):
    return {"type": "custom", "customType": "umeko-subagent", "id": entry_id, "parentId": parent, "data": {
        "version": 1, "toolCallId": call, "ownerEntryId": "launch", "tool": {
            "id": "subagent:" + identifier, "name": "subagent",
            "arguments": {"type": "Explore", "task": "Inspect " + identifier, "mode": "background"},
            "state": "running", "result": "",
            "subagent": {"id": identifier, "type": "Explore", "status": "running", "toolUses": tool_uses,
                         "outputFile": str(child)}}}}


def shared_row_entries(children_saved, resumed=True):
    """One assistant row launching several children and, optionally, resuming an earlier child c."""
    calls = [{"type": "toolCall", "id": "call-" + identifier, "name": "subagent", "arguments": {"prompt": "Inspect"}}
             for identifier in children_saved]
    if resumed:
        calls.append({"type": "toolCall", "id": "resume-c", "name": "subagent",
                      "arguments": {"prompt": "Continue", "subagent_id": "c"}})
    entries = [{"type": "session", "version": 3, "id": "parent", "cwd": "."},
               {"type": "message", "id": "ask", "parentId": None,
                "message": {"role": "user", "content": [{"type": "text", "text": "Delegate"}]}},
               {"type": "message", "id": "launch", "parentId": "ask", "message": {"role": "assistant", "content": [
                   {"type": "thinking", "thinking": "Plan"}, {"type": "text", "text": "Starting"}, *calls]}}]
    parent = "launch"
    if resumed:
        entries.append({"type": "custom", "customType": "umeko-subagent-link", "id": "link", "parentId": parent,
                        "data": {"version": 1, "toolCallId": "resume-c", "subagentId": "subagent:c"}})
        parent = "link"
    for identifier, (child, saved) in children_saved.items():
        entries.append(child_snapshot(identifier, "call-" + identifier, child, saved, "snapshot-" + identifier, parent))
        parent = "snapshot-" + identifier
    return entries


def subagents_by_id(rows):
    return {tool["subagent"]["id"] + ("+resume" if tool["subagent"].get("resumeCall") else ""): tool["subagent"]
            for row in rows for tool in row.get("tools", ()) if isinstance(tool.get("subagent"), dict)}


class BlockedCounts:
    """Holds the child-count worker in front of each file until the test releases it.

    The counts themselves come from the real child_tool_uses().
    """

    def __init__(self):
        self.started, self.release = threading.Event(), threading.Event()
        self.original = transcripts.child_tool_uses

    def __call__(self, file, **options):
        if not options.get("cached_only"):
            self.started.set()
            self.release.wait(30)
        return self.original(file, **options)


class Host(QObject):
    """A controller with the real child-count, event and close paths; other services are stubs."""
    chatChanged = Signal()
    transcriptChanged = Signal()
    viewChanged = Signal()
    changed = Signal()
    _publish_stream = PiControllerMixin._publish_stream
    _resolve_children = Controller._resolve_children
    _children_counted = Controller._children_counted
    _handle_pi_event = PiControllerMixin._handle_pi_event
    close = Controller.close

    def __init__(self, record):
        super().__init__()
        self._closing, self._view, self._child_counts = False, record, None
        self._streaming_was_active = self._stream_projection = False
        self._streaming_timer = QTimer(self)
        self.store = SimpleNamespace(data={"projects": [], "sessionMeta": {}}, save=lambda: None)
        self.public_server = None
        self.changes = 0
        self.chatChanged.connect(self._changed)

    def _changed(self):
        self.changes += 1

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        value = MagicMock(name=name)
        setattr(self, name, value)
        return value


class BackgroundCountTests(Temporary):
    """Counts read off the UI thread apply to the rows as they are when the counts arrive."""

    def setUp(self):
        super().setUp()
        self.blocked = BlockedCounts()
        tracking = patch("app.child_counts.child_tool_uses", self.blocked)
        tracking.start()
        self.addCleanup(tracking.stop)
        self.addCleanup(self.blocked.release.set)
        self.errors = []
        hook = patch("sys.excepthook", lambda *error: self.errors.append(error))
        hook.start()
        self.addCleanup(hook.stop)

    def reopen(self, entries, record=None):
        """Reopen a small killed session as _saved_pi_record does."""
        write_jsonl(self.parent, entries)
        record = record or SessionState()
        record.process, record.subagents = None, {}
        host = getattr(self, "host", None) or Host(record)
        self.host = host
        raw, _ = preview(self.parent, live_subagents=None)
        record.messages = host._resolve_children(record, raw, lambda row, counts: transcripts.subagent_status(row, (), counts))
        self.assertTrue(self.blocked.started.wait(10))
        return host, record

    def settle(self, host):
        """Let the worker finish every queued count, then deliver its results."""
        self.blocked.release.set()
        host._child_counts._pool.submit(lambda: None).result(timeout=30)
        QCoreApplication.sendPostedEvents()
        self.app.processEvents()

    def child_file(self, name, calls):
        file = self.root / (name + ".jsonl")
        write_jsonl(file, child_entries(calls))
        return file

    def tool_event(self, identifier, child, state, status, tool_uses):
        return {"type": "tool", "id": "subagent:" + identifier, "name": "subagent", "state": state,
                "args": {"type": "Explore", "task": "Inspect " + identifier, "mode": "background"},
                "subagent": {"id": identifier, "type": "Explore", "status": status, "toolUses": tool_uses,
                             "outputFile": str(child)}}

    def test_small_session_counts_children_off_the_ui_thread(self):
        main = threading.get_ident()
        readers = []
        original = self.blocked.original

        def counted(file, **options):
            readers.append(threading.get_ident())
            return original(file, **options)
        self.blocked.original = counted
        child = self.child_file("a", 12)
        host, record = self.reopen(shared_row_entries({"a": (child, 0)}, resumed=False))
        # The UI thread shows the saved count until the child is read.
        self.assertEqual(tool_children(record.messages), [("stopped", 0)])
        self.settle(host)
        self.assertNotIn(main, readers)
        self.assertEqual(tool_children(record.messages), [("stopped", 12)])
        self.assertEqual(record.projection_dirty_from, len(record.messages) - 1)
        self.assertEqual(host.changes, 1)

    def test_a_child_resumed_while_counting_keeps_its_newer_state(self):
        for state, status, tool_uses in (("running", "running", 13), ("done", "completed", 14)):
            with self.subTest(status=status):
                transcripts._child_tool_counts.clear()
                self.blocked.started.clear()
                self.blocked.release.clear()
                self.host = None
                child = self.child_file("a-" + status, 12)
                host, record = self.reopen(shared_row_entries({"a": (child, 5)}, resumed=False))
                self.assertEqual(subagents_by_id(record.messages)["a"]["status"], "stopped")
                record.process, record.subagents = object(), {"a": {"id": "a", "status": status}}
                host._handle_pi_event(record, self.tool_event("a", child, state, status, tool_uses))
                self.settle(host)
                child_card = subagents_by_id(record.messages)["a"]
                self.assertEqual((child_card["status"], child_card["toolUses"]), (status, tool_uses))
                self.assertEqual(self.errors, [])

    def test_roster_counts_update_even_if_the_chat_rows_already_have_the_count(self):
        statuses = {"a": "stopped", "queued": "queued", "running": "running", "done": "completed"}
        saved = {identifier: (self.child_file(identifier, 12), 0) for identifier in statuses}
        host, record = self.reopen(shared_row_entries(saved, resumed=False))
        host.characterNames = ("A", "B", "C", "D")
        roster = host._subagents = Subagents(host)
        self.addCleanup(roster.close)
        roster.sync(record)
        record.process = object()
        for identifier, status in statuses.items():
            roster.merge(record, {"id": identifier, "status": status})
        self.assertEqual(roster.rowForId("a").fields["toolUses"], 0)

        # Simulate a newer state with the same count in the message list.
        # The roster is already populated, so sync leaves its own counts alone.
        for identifier, card in subagents_by_id(record.messages).items():
            card.update(status=statuses[identifier], toolUses=12 if identifier == "a" else 0)
        roster.sync(record)
        self.settle(host)
        roster._emit_changed()

        self.assertEqual(self.errors, [])
        self.assertEqual(host.changes, 0)
        self.assertEqual(record.subagents["a"]["toolUses"], 12)
        self.assertEqual(roster.rowForId("a").fields["toolUses"], 12)
        for identifier in ("queued", "running", "done"):
            self.assertEqual(record.subagents[identifier]["toolUses"], 0)
            self.assertEqual(roster.rowForId(identifier).fields["toolUses"], 0)

    def test_counts_keep_newer_text_and_other_children_of_the_same_row(self):
        child_a, child_b = self.child_file("a", 12), self.child_file("b", 9)
        host, record = self.reopen(shared_row_entries({"a": (child_a, 5), "b": (child_b, 3)}))
        row = record.messages[-1]
        self.assertEqual(row["text"], "Starting")
        record.process, record.subagents = object(), {"b": {"id": "b", "status": "running"}}
        host._handle_pi_event(record, {"type": "message", "role": "assistant", "text": "Still working",
                                       "thinking": "Newer plan", "stopReason": ""})
        host._handle_pi_event(record, self.tool_event("b", child_b, "running", "running", 7))
        self.settle(host)
        row = record.messages[-1]
        self.assertEqual((row["text"], row["thinking"]), ("Still working", "Newer plan"))
        cards = subagents_by_id(record.messages)
        self.assertEqual((cards["a"]["status"], cards["a"]["toolUses"]), ("stopped", 12))
        self.assertEqual((cards["b"]["status"], cards["b"]["toolUses"]), ("running", 7))
        self.assertNotIn("toolUses", cards["c+resume"])
        self.assertEqual(cards["c+resume"]["status"], "stopped")
        self.assertEqual(self.errors, [])

    def test_counts_for_a_session_left_meanwhile_update_it_quietly(self):
        child = self.child_file("a", 12)
        host, record = self.reopen(shared_row_entries({"a": (child, 5)}, resumed=False))
        other = SessionState()
        host._view = other
        host._handle_pi_event(record, {"type": "message", "role": "assistant", "text": "Updated in background",
                                       "thinking": "", "stopReason": ""})
        dirty_from = record.projection_dirty_from
        self.settle(host)
        self.assertEqual(record.messages[-1]["text"], "Updated in background")
        self.assertEqual(tool_children(record.messages), [("stopped", 12)])
        self.assertEqual(record.projection_dirty_from, min(dirty_from, len(record.messages) - 1))
        self.assertEqual(host.changes, 0)

    def test_a_state_replacing_the_rows_keeps_its_values(self):
        child = self.child_file("a", 12)
        host, record = self.reopen(shared_row_entries({"a": (child, 5)}, resumed=False))
        old = record.messages
        write_jsonl(self.parent, shared_row_entries({"a": (child, 7)}, resumed=False))
        raw, _ = preview(self.parent, live_subagents=None)
        raw[-1]["text"] = "Newer state"
        # This state already marks the child stopped, so it does not start its own count.
        subagents_by_id(raw)["a"]["status"] = "stopped"
        record.process, record.subagents = object(), {}
        host._handle_pi_event(record, {"type": "state", "session": {}, "messages": raw, "tree": [],
                                       "resources": {}, "sessions": []})
        self.assertIsNot(record.messages, old)
        self.assertEqual(tool_children(record.messages), [("stopped", 7)])
        self.settle(host)
        self.assertEqual(record.messages[-1]["text"], "Newer state")
        self.assertEqual(tool_children(record.messages), [("stopped", 12)])
        self.assertTrue(all(row is not stale for row in record.messages for stale in old))
        self.assertEqual(self.errors, [])

    def test_counts_for_more_children_than_the_cache_holds_still_apply(self):
        saved = {f"k{index}": (self.child_file(f"k{index}", index % 5 + 1), 0) for index in range(transcripts.CHILD_COUNT_CACHE + 44)}
        host, record = self.reopen(shared_row_entries(saved, resumed=False))
        self.settle(host)
        cards = subagents_by_id(record.messages)
        self.assertEqual(len(cards), len(saved))
        self.assertEqual({identifier: card["toolUses"] for identifier, card in cards.items()},
                         {f"k{index}": index % 5 + 1 for index in range(len(saved))})

    def test_close_while_counting_applies_and_emits_nothing(self):
        child = self.child_file("a", 12)
        host, record = self.reopen(shared_row_entries({"a": (child, 5)}, resumed=False))
        host.close()
        self.blocked.release.set()
        host._child_counts._pool.shutdown(wait=True)
        QCoreApplication.sendPostedEvents()
        self.app.processEvents()
        self.assertEqual(host.changes, 0)
        self.assertEqual(tool_children(record.messages), [("stopped", 5)])
        host._child_counts.read({str(child)}, record)
        self.assertEqual(self.errors, [])


class IndexUpgradeTests(Temporary):
    def test_a_schema_9_index_is_rebuilt_with_its_children(self):
        IndexUpgradeTests.check_upgrade(self, 9)

    def test_a_schema_13_index_is_rebuilt_with_its_children(self):
        self.check_upgrade(13)

    def check_upgrade(self, version):
        import sqlite3
        write_jsonl(self.child, child_entries(12))
        write_jsonl(self.parent, parent_entries(self.child, padding=80))
        cache = self.root / "cache"
        built = TranscriptRepository(cache).open(self.parent)
        # Both earlier versions predate the subagents table.
        with closing(sqlite3.connect(built.database)) as db, db:
            db.execute("DROP TABLE subagents")
            db.execute("UPDATE meta SET value=? WHERE key='schema'", (str(version),))
        reopened = TranscriptRepository(cache).open(self.parent)
        with closing(sqlite3.connect(reopened.database)) as db:
            schema = db.execute("SELECT value FROM meta WHERE key='schema'").fetchone()[0]
            stored = db.execute("SELECT seq,id FROM subagents").fetchall()
        self.assertEqual(schema, str(SCHEMA))
        self.assertEqual(stored, [(reopened.count - 1, "a")])
        self.assertEqual(reopened.subagent_rows, ((reopened.count - 1, "a"),))
        self.assertEqual(children([reopened.row(reopened.count - 1)]), [("stopped", 12)])


def compaction(period):
    return {"type": "custom", "customType": "umeko-compaction", "data": {
        "version": 2, "eventId": f"00000000-0000-0000-0000-{period:012d}", "mode": "manual", "afterEstimated": True,
        "error": "", "state": "success", "before": 1000, "after": 100, "summary": f"summary-{period}"}}


class SnapshotViewTests(Temporary):
    record, large_session, message = LiveChildrenTests.record, LiveChildrenTests.large_session, LiveChildrenTests.message

    def interval_session(self):
        """A session whose view starts at its second-to-last compaction (row_offset > 0)."""
        write_jsonl(self.child, child_entries(12))
        entries, parent = parent_entries(self.child, padding=6), None
        head, launch = entries[:-3], entries[-3:]
        for index, entry in enumerate(head[1:]):
            entry["parentId"] = parent
            parent = entry["id"]
            if index % 4 == 3:
                head.insert(head.index(entry) + 1, {**compaction(index), "id": f"compact-{index}", "parentId": parent})
                parent = f"compact-{index}"
        launch[0]["parentId"] = parent
        write_jsonl(self.parent, head + launch)
        complete = TranscriptRepository(self.root / "cache").open(self.parent)
        interval = complete.recent_compaction_interval()
        self.assertGreater(interval.row_offset, 0)
        return complete, interval

    def test_live_children_refresh_the_right_rows_of_an_interval_view(self):
        complete, snapshot = self.interval_session()
        record = self.record(snapshot)
        view = View(record)
        view.update_chat_model()
        row = snapshot.count - 1
        self.assertEqual(row, complete.count - 1 - snapshot.row_offset)
        view._chat_model.requestRange(row, row)
        self.assertEqual(self.message(view, row), [("running", 0)])
        view.resets, view.changed = 0, []
        record.process = None
        view.update_chat_model()
        self.assertEqual(view.resets, 0)
        self.assertEqual(set(view.changed), {row})
        self.assertEqual(self.message(view, row), [("stopped", 12)])

    def test_switching_snapshots_with_a_live_change_refreshes_only_the_new_one(self):
        first = self.large_session()
        record = self.record(first)
        view = View(record)
        view.update_chat_model()
        view._chat_model.requestRange(first.count - 1, first.count - 1)
        other = self.root / "other.jsonl"
        write_jsonl(other, parent_entries(self.child, padding=80))
        second = TranscriptRepository(self.root / "cache").open(other)
        old_rows = []
        view._chat_model.dataChanged.connect(
            lambda *_: old_rows.append(1) if view._chat_model.snapshot is first else None)
        record.transcript, record.process = second, None
        view.update_chat_model()
        self.assertIs(view._chat_model.snapshot, second)
        self.assertEqual(old_rows, [])

    def test_clearing_the_snapshot_drops_its_child_rows(self):
        snapshot = self.large_session()
        view = View(self.record(snapshot))
        view.update_chat_model()
        self.assertTrue(view._chat_model._subagent_rows())
        view._chat_model.set_snapshot(None)
        self.assertEqual(view._chat_model._subagent_index, (None, {}))


class ChildCountLimitTests(Temporary):
    def test_the_cache_keeps_the_256_most_recently_used_counts(self):
        limit = transcripts.CHILD_COUNT_CACHE
        self.assertEqual(limit, 256)
        self.child.write_bytes(b"")

        def count(version):
            # Each modification time is a new version of the file, so a new cache entry.
            os.utime(self.child, ns=(version * 10**9, version * 10**9))
            return child_tool_uses(self.child)
        for version in range(1, limit + 1):
            count(version)
        count(1)  # Used again: now the most recent.
        count(limit + 1)
        versions = [key[2] // 10**9 for key in transcripts._child_tool_counts]
        self.assertEqual(versions, list(range(3, limit + 1)) + [1, limit + 1])


if __name__ == "__main__":
    unittest.main()
