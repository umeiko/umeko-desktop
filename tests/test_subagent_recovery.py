"""Children left running by a killed process read as stopped with their own calls.

Live children are view state: their start or stop re-reads only the indexed
rows that store them, never the whole conversation list.
"""
import json
import os
import tempfile
import threading
import unittest
from collections import OrderedDict
from concurrent.futures import Future
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QCoreApplication, QObject, Signal

import app.transcripts as transcripts
from app.chat_model import ChatModel
from app.controller import Controller
from app.controller_runtime import PiControllerMixin
from app.pi_sessions import SessionState
from app.transcript_history import RecentHistory
from app.transcript_index import LARGE_FILE, TranscriptRepository
from app.transcripts import child_tool_uses, preview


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
    chatChanged = Signal()
    update_chat_model = Controller._update_chat_model

    def __init__(self, record):
        super().__init__()
        self._view, self._closing, self._view_open_generation = record, False, 1
        self._stream_projection = False
        self._chat_model = ChatModel(reader=SyncReader())
        self._session_preview = SimpleNamespace(busy_until=0)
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

    def test_small_session_counts_children_off_the_ui_thread(self):
        write_jsonl(self.child, child_entries(12))
        write_jsonl(self.parent, parent_entries(self.child))
        main = threading.get_ident()
        readers = []
        original = transcripts.child_tool_uses

        def counted(file, **options):
            if not options.get("cached_only"):
                readers.append(threading.get_ident())
            return original(file, **options)
        record = SimpleNamespace(projection_dirty_from=None, messages=[])
        controller = MagicMock()
        controller._view, controller._child_counts = record, None
        applied = threading.Event()

        def children_counted(job):
            Controller._children_counted(controller, job)
            applied.set()
        controller._children_counted = children_counted
        raw, _ = preview(self.parent, live_subagents=None)
        with patch.object(transcripts, "child_tool_uses", counted), \
                patch("app.child_counts.child_tool_uses", counted):
            from app.child_counts import ChildCounts
            owner = QObject()
            controller._child_counts = ChildCounts(owner, children_counted)
            record.messages = Controller._resolve_children(
                controller, record, raw, lambda row, counts: transcripts.subagent_status(row, (), counts))
            # The UI thread shows the saved count until the child is read.
            self.assertEqual(tool_children(record.messages), [("stopped", 0)])
            for _ in range(200):
                self.app.processEvents()
                if applied.wait(0.01):
                    break
        self.assertTrue(applied.is_set())
        self.assertNotIn(main, readers)
        self.assertEqual(tool_children(record.messages), [("stopped", 12)])
        self.assertIsNotNone(record.projection_dirty_from)


if __name__ == "__main__":
    unittest.main()
