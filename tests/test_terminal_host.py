import unittest
from unittest.mock import Mock

from app.pi_sessions import SessionState
from app.terminal_host import TerminalHost


class TerminalHostTests(unittest.TestCase):
    def setUp(self):
        self.record = SessionState(action="prompt", failed=True)
        self.host = Mock(stop_pending=set(), waiting={}, peers={"acp": self.record, "tui": self.record},
                         protocol_peers={"acp"})

    def event(self, kind, **fields):
        TerminalHost._event(self.host, self.record, {"type": kind, **fields})

    def test_only_protocol_peer_gets_final_assistant_error(self):
        self.event("message", role="assistant", stopReason="error", error="400 bad request")
        self.event("done", action="background-job-results")
        self.host._write.assert_not_called()
        self.event("done", action="prompt")
        self.host._write.assert_called_once_with("acp", {"event": "runtime", "value": {
            "type": "done", "completion": 1, "failed": True, "error": "400 bad request"}})
        self.record.failed = False
        self.event("done", action="prompt")
        self.host._write.assert_called_with("acp", {"event": "runtime", "value": {
            "type": "done", "completion": 2}})

    def test_failed_without_assistant_message(self):
        self.event("done")
        self.assertTrue(self.host._write.call_args.args[1]["value"]["failed"])

    def test_owner_disconnect_flushes_deferred_stop_without_live_process(self):
        owner = self.record.terminal_acp_owner = object()
        self.record.phase = "loading"
        self.host.stop_pending.add(self.record.key)
        TerminalHost._abandon_turn(self.host, owner, self.record)
        self.host.controller._stop.assert_called_once_with(self.record)
        self.assertFalse(self.host.stop_pending)
        self.assertIsNone(self.record.terminal_acp_owner)
        self.host._return_pending.assert_not_called()

    def test_error_text_without_error_stop_reason(self):
        self.event("message", role="assistant", error="upstream unavailable")
        self.event("done")
        self.assertEqual(self.host._write.call_args.args[1]["value"]["error"], "upstream unavailable")
