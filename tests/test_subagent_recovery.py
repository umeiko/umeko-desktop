"""Children left running by a killed process read as stopped with their own calls."""
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from app.chat_model import ChatModel
from app.transcript_index import LARGE_FILE, TranscriptRepository
from app.transcripts import preview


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
    entries.append({"type": "custom", "customType": "umeko-subagent", "id": "snapshot", "parentId": "launch", "data": {
        "version": 1, "toolCallId": "call", "ownerEntryId": "launch", "tool": {
            "id": "subagent:a", "name": "subagent", "arguments": {"type": "Explore", "task": "Inspect", "mode": "background"},
            "state": "running", "result": "",
            "subagent": {"id": "a", "type": "Explore", "status": "running", "toolUses": tool_uses, "outputFile": str(child)}}}})
    return entries


def tool_children(rows):
    return [(tool["subagent"]["status"], tool["subagent"]["toolUses"]) for row in rows
            for tool in row.get("tools", ()) if tool.get("subagent")]


def children(rows):
    """What the child cards read: projected activity steps."""
    return [(agent["status"], agent["toolUses"]) for row in rows for step in row.get("activity", ())
            if step.get("kind") == "subagents" for agent in step["agents"]]


class SubagentRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="umeko-subagent-recovery-")
        self.root = Path(self.temp.name)
        self.child = self.root / "child.jsonl"
        self.parent = self.root / "parent.jsonl"

    def tearDown(self):
        self.temp.cleanup()

    def read(self, **options):
        rows, _ = preview(self.parent, **options)
        return tool_children(rows) + children(ChatModel.project(rows))

    def test_killed_running_snapshot_reads_as_stopped_with_child_calls(self):
        write_jsonl(self.child, child_entries(12))
        write_jsonl(self.parent, parent_entries(self.child))
        self.assertEqual(self.read(), [("stopped", 12), ("stopped", 12)])

    def test_resumed_child_counts_on_from_the_recovered_value(self):
        write_jsonl(self.child, child_entries(13))
        write_jsonl(self.parent, parent_entries(self.child))
        self.assertEqual(self.read(), [("stopped", 13), ("stopped", 13)])

    def test_incomplete_final_child_line_is_skipped(self):
        write_jsonl(self.child, child_entries(12), tail='{"type":"message","id":"partial","parentId":"e30","message":{"role":"toolRes')
        write_jsonl(self.parent, parent_entries(self.child))
        self.assertEqual(self.read(), [("stopped", 12), ("stopped", 12)])

    def test_missing_child_file_keeps_the_saved_count(self):
        write_jsonl(self.parent, parent_entries(self.root / "missing.jsonl", tool_uses=5))
        self.assertEqual(self.read(), [("stopped", 5), ("stopped", 5)])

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
        live = replace(reopened, live_subagents=frozenset({"a"}))
        self.assertEqual(children([live.cached(last)]), [("running", 0)])
        self.assertEqual(children([live.row(last)]), [("running", 0)])

if __name__ == "__main__":
    unittest.main()
