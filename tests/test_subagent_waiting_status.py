"""Verify subagent tool start clears preparing_tools via toolCallId and surfaces waitingSubagent."""
import time
import unittest
from types import SimpleNamespace

from app.controller_runtime import PiControllerMixin


class _FakeSubagents:
    def __init__(self):
        self.merged = []

    def merge(self, record, payload):
        self.merged.append((record, payload))


class _FakeSignal:
    def __init__(self):
        self.count = 0

    def emit(self, *args):
        self.count += 1


class _FakeController(PiControllerMixin):
    def __init__(self, record):
        self._closing = False
        self._view = record
        self._subagents = _FakeSubagents()
        self._streaming_timer = SimpleNamespace(stop=lambda: None, isActive=lambda: False, start=lambda: None)
        self.store = SimpleNamespace(data={"sessionMeta": {}})
        self.chatChanged = _FakeSignal()
        self.transcriptChanged = _FakeSignal()
        self.published = 0

    def _publish_stream(self):
        self.published += 1


class SubagentWaitingStatusTests(unittest.TestCase):
    def _record(self):
        return SimpleNamespace(
            id="s1",
            workspace="/tmp",
            busy=True,
            phase="running",
            action="prompt",
            cancelled=False,
            failed=False,
            prompt_started=time.monotonic() - 10,
            stop_state="",
            preparing_tools=[{"id": "call_sub_1", "name": "subagent"}],
            messages=[{"role": "assistant", "text": "Dispatching subagent", "error": False, "tools": []}],
            pet_activity="thinking",
            tool_status="",
            body_dirty=False,
            projection_dirty_from=None,
        )

    def test_subagent_tool_event_clears_preparing_by_tool_call_id_and_marks_waiting(self):
        record = self._record()
        controller = _FakeController(record)

        self.assertTrue(controller._turn_status(record).get("toolArgsPreparing"))
        self.assertNotIn("waitingSubagent", controller._turn_status(record))

        controller._handle_pi_event(record, {
            "type": "tool",
            "id": "subagent:3",
            "toolCallId": "call_sub_1",
            "name": "subagent",
            "state": "running",
            "args": {"type": "general-purpose", "task": "Explain meta-complexity", "mode": "foreground"},
            "subagent": {"id": "3", "status": "running", "isBackground": False},
        })

        self.assertEqual(record.preparing_tools, [])
        status = controller._turn_status(record)
        self.assertNotIn("toolArgsPreparing", status)
        self.assertTrue(status.get("waitingSubagent"))

    def test_background_subagent_does_not_mark_waiting(self):
        record = self._record()
        controller = _FakeController(record)

        controller._handle_pi_event(record, {
            "type": "tool",
            "id": "subagent:4",
            "toolCallId": "call_sub_1",
            "name": "subagent",
            "state": "running",
            "args": {"type": "general-purpose", "task": "Background task", "mode": "background"},
            "subagent": {"id": "4", "status": "running", "isBackground": True},
        })

        self.assertEqual(record.preparing_tools, [])
        status = controller._turn_status(record)
        self.assertNotIn("waitingSubagent", status)


if __name__ == "__main__":
    unittest.main()
