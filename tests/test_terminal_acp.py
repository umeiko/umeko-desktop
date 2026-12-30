from collections import deque
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from app.terminal_acp import ACP, _redact_error
from app.provider_errors import safe_text
from app.terminal_client import TerminalClient, main, parser


class TerminalACPTests(unittest.TestCase):
    def test_gateway_and_acp_redaction_is_idempotent(self):
        message = ("Invalid token: 401 Unauthorized via https://api.example.test/v1?key=SECRET_QUERY_999 "
                   "using sk-proj-secret.part_987654")
        masked = safe_text(message)
        self.assertEqual(_redact_error(masked), masked)
        self.assertEqual(_redact_error(_redact_error(message)), _redact_error(message))
        for marker in ("[REDACTED]", "[redacted]"):
            text = f"Invalid token: {marker} Unauthorized ?key={marker}&token={marker} Bearer {marker}"
            self.assertEqual(safe_text(text), text)
            self.assertEqual(_redact_error(text), text)

    def test_error_redaction_preserves_http_diagnostics(self):
        self.assertEqual(_redact_error(
            "400 invalid request https://user:pass@example.org/v1?key=first&mode=chat&key=second&SECRET=third "
            "500 upstream failure sk-abc.def.123456 Bearer abc.def"),
            "400 invalid request https://[redacted]@example.org/v1?key=[redacted]&mode=chat&key=[redacted]&SECRET=[redacted] "
            "500 upstream failure [redacted] Bearer [redacted]")

    def test_error_redaction_preserves_colon_diagnostics(self):
        for message in (
            "Invalid token: 401 Unauthorized",
            "Failed to refresh access token: 503 Service Unavailable",
            "Invalid API key: 403 Forbidden",
            "token: expired", "token: missing", "token: invalid", "token: required",
        ):
            with self.subTest(message=message):
                self.assertEqual(_redact_error(message), message)

    def test_error_redaction_masks_credentials(self):
        for prefix, secret in (
            ("token: ", "my-secret-value"),
            ("access_token: ", "ghp_abcdefgh"),
            ("token: ", "eyJabc.def.ghi"),
            ("token: ", "401.abc.def"),
            ("token: ", "expired-but-secret"),
            ("api_key=", "tok_live_12345"),
            ("api-key: ", "my-secret-value"),
            ("token=", "401"),
            ("?key=", "my-secret-value"),
            ("&token=", "tok_live_12345"),
            ("&api_key=", "ghp_abcdefgh"),
            ("Authorization: Bearer ", "eyJabc.def.ghi"),
            ("Bearer ", "tok_live_12345"),
            ("", "sk-abcdefgh"),
            ("", "sk-proj-abc.def_123"),
        ):
            with self.subTest(prefix=prefix, secret=secret):
                self.assertEqual(_redact_error(prefix + secret), prefix + "[redacted]")

    def test_only_owning_acp_peer_can_see_and_answer_approval(self):
        from app.pi_sessions import SessionState
        from app.terminal_host import TerminalHost

        owner, other, cli = object(), object(), object()
        approval = {"id": "choice", "method": "select", "detail": "Pick", "options": ["one", "two"]}
        record = SessionState(id="s", model="demo", terminal_clients=3, terminal_acp_owner=owner,
                              phase="running", approval=approval, messages=[{"role": "user", "text": "Pick"}])
        host = TerminalHost.__new__(TerminalHost)
        host.controller = Mock()
        host.controller._pool.records = {record.key: record}
        host.controller._session_files.pending = host.controller._session_files.deleted = set()
        host.peers = dict.fromkeys((owner, other, cli), record)
        host.protocol_peers, host.tui_peers = {owner, other}, set()
        host.dirty, host.loading, host.stop_pending = {record.key}, set(), set()
        host.pending, host.waiting, host.history_error, host.index_views = {}, {}, {}, {}
        host._write, host._dirty = Mock(), Mock()
        host._publish()
        states = {peer: event["state"] for (peer, event), _ in host._write.call_args_list}
        self.assertEqual(states[owner]["approval"], approval)
        self.assertEqual(states[cli], states[owner])
        with self.subTest("broadcast"):
            self.assertNotIn(other, states)
        with self.subTest("snapshot"):
            snapshot = host._handle(other, {"op": "state"})
            self.assertEqual(snapshot["approval"], {})
            self.assertEqual(snapshot["messages"], [])
        answer = {"op": "answer", "approval": "choice", "value": "one"}
        with self.assertRaisesRegex(ValueError, "already active"):
            host._handle(other, answer)
        host.controller._write_pi.assert_not_called()
        self.assertEqual(record.approval, approval)
        host._handle(owner, answer)
        host.controller._write_pi.assert_called_once_with(
            {"type": "ui_response", "id": "choice", "value": "one"}, record)
        self.assertFalse(record.approval)

    def test_state_call_preserves_earlier_send_rejection(self):
        from PySide6.QtNetwork import QLocalSocket
        from app.terminal_ipc import encode

        adapter = ACP()
        adapter.write = Mock()
        client = adapter.sessions["s"] = TerminalClient.__new__(TerminalClient)
        client.app, client.socket = Mock(), Mock()
        client.socket.state.return_value = QLocalSocket.ConnectedState
        client.sequence, client.inbox = 0, deque()
        adapter._start_prompt("s", "prompt", "hello")
        rejection = {"id": 1, "error": "This Umeko session is already active"}
        incoming = deque(map(encode, [rejection, {"id": 2, "result": {"busy": True}}]))
        client.socket.canReadLine.side_effect = lambda: bool(incoming)
        client.socket.readLine.side_effect = lambda size: incoming.popleft()
        client.socket.bytesAvailable.return_value = 0
        self.assertEqual(client.call("state"), {"busy": True})
        self.assertEqual(list(client.inbox), [rejection])
        adapter.poll()
        self.assertNotIn("s", adapter.turns)
        adapter.write.assert_called_once_with(id="prompt", error={"code": -32602, "message": rejection["error"]})

    def test_disconnect_with_pending_select_stops_before_next_owner(self):
        from app.controller_runtime import PiControllerMixin
        from app.pi_sessions import SessionState
        from app.terminal_host import TerminalHost

        a, b = Mock(), Mock()
        record = SessionState(id="s", model="demo", terminal_owned=True, terminal_clients=2,
                              phase="running", action="prompt", process=Mock(), terminal_acp_owner=a,
                              approval={"method": "select", "id": "choice", "options": ["one", "two"]})
        host = Mock(peers={a: record, b: record}, protocol_peers={a, b}, tui_peers=set(), hook_peers=set(),
                    transcripts={}, pending={}, waiting={}, history_error={}, loading=set(), stop_pending=set())
        host._abandon_turn = lambda *args: TerminalHost._abandon_turn(host, *args)
        host._input = lambda *args, **kw: TerminalHost._input(host, *args, **kw)
        controller = host.controller
        controller._session_files.pending = controller._session_files.deleted = set()
        controller._pending_pi_starts = []
        controller._stop = lambda rec: PiControllerMixin._stop(controller, rec)
        with patch("app.controller_runtime.QTimer"):
            TerminalHost._disconnect(host, a)
        controller._pool.write.assert_called_once_with(record, {"type": "abort"})
        self.assertFalse(record.approval)
        self.assertIs(record.terminal_acp_owner, a)
        TerminalHost._event(host, record, {"type": "delta", "text": "late"})
        host._write.assert_not_called()
        record.phase, record.stop_token, record.stop_state = "idle", "", "stopped"
        TerminalHost._event(host, record, {"type": "done", "action": "prompt"})
        host._write.assert_called_once_with(b, {"event": "settled", "completion": 1})
        self.assertIsNone(record.terminal_acp_owner)
        TerminalHost._handle(host, b, {"op": "send", "text": "next"})
        self.assertIs(record.terminal_acp_owner, b)
        controller._send.assert_called_once_with("next", terminal_record=record, hold=False, acp=True)

    def test_shared_session_rejects_racing_prompt_and_isolates_completion(self):
        from app.pi_sessions import SessionState
        from app.terminal_host import TerminalHost

        record = SessionState(id="s", model="demo", terminal_owned=True, terminal_clients=2)
        host = Mock(peers={"a": record, "b": record}, protocol_peers={"a", "b"}, tui_peers=set(), hook_peers={"a"},
                    pending={}, waiting={}, history_error={}, loading=set(), stop_pending=set())
        host.controller._session_files.pending = host.controller._session_files.deleted = set()
        host._input = lambda *args, **kw: TerminalHost._input(host, *args, **kw)
        host.controller._send.return_value = True
        adapters = {}
        for peer in host.peers:
            adapter = adapters[peer] = ACP()
            adapter.initialized = True
            adapter.write = Mock()
            client = adapter.sessions["s"] = Mock()
            client.call.return_value = TerminalHost._state(host, record, include_messages=False)
            client.send.return_value = 1  # Request IDs are local to each connection.
            adapter.handle({"id": peer, "method": "session/prompt", "params": {
                "sessionId": "s", "prompt": [{"type": "text", "text": peer}]}})
            client.send.assert_called_once_with("send", text=peer)

        def submit(peer):
            TerminalHost._handle(host, peer, {"id": 1, "op": "send", "text": peer})

        submit("a")
        with self.assertRaisesRegex(ValueError, "already active") as rejected:
            submit("b")
        self.assertTrue(record.terminal_hooks)
        record.phase = "running"
        with self.assertRaisesRegex(ValueError, "already active"):
            TerminalHost._handle(host, "b", {"op": "abort"})
        host.controller._stop.assert_not_called()
        self.assertFalse(host.pending)
        host.controller._send.assert_called_once()
        TerminalHost._event(host, record, {"type": "message", "role": "assistant",
                                           "stopReason": "error", "error": "A failed"})
        record.phase = "idle"
        TerminalHost._event(host, record, {"type": "done", "action": "prompt"})
        for peer, adapter in adapters.items():
            client = adapter.sessions["s"]
            client.read.return_value = [c.args[1] for c in host._write.call_args_list if c.args[0] == peer]
            if peer == "b":
                self.assertEqual(client.read.return_value, [{"event": "settled", "completion": 1}])
            adapter.poll()
        adapters["a"].write.assert_called_once_with(id="a", error={"code": -32603, "message": "A failed"})
        b = adapters["b"]
        b.write.assert_not_called()
        self.assertEqual(b.turns["s"]["id"], "b")
        b.sessions["s"].read.return_value = [{"id": 1, "error": str(rejected.exception)}]
        b.poll()
        b.write.assert_called_once_with(id="b", error={"code": -32602, "message": str(rejected.exception)})
        submit("b")
        self.assertEqual(host.controller._send.call_count, 2)
        self.assertFalse(record.terminal_hooks)

    def test_cancel_removes_all_prompts_waiting_for_stop(self):
        adapter = ACP()
        adapter.initialized = True
        adapter.write = Mock()
        client = adapter.sessions["s"] = Mock()
        client.call.return_value = {"busy": True, "stopping": True, "completion": 3}
        for identifier in (1, 2):
            adapter.handle({"id": identifier, "method": "session/prompt", "params": {
                "sessionId": "s", "prompt": [{"type": "text", "text": "later"}]}})
        self.assertEqual(adapter.waiting["s"], [(1, "later"), (2, "later")])
        adapter.handle({"method": "session/cancel", "params": {"sessionId": "s"}})
        self.assertEqual([c.kwargs for c in adapter.write.call_args_list], [
            {"id": i, "result": {"stopReason": "cancelled"}} for i in (1, 2)])
        self.assertNotIn("s", adapter.waiting)
        self.assertNotIn("s", adapter.stop_barriers)
        client.read.return_value = [{"event": "runtime", "value": {"type": "done", "completion": 4}}]
        adapter.poll()
        client.send.assert_not_called()
        self.assertEqual(adapter.write.call_count, 2)

    def test_assistant_outcomes_through_host(self):
        from app.pi_sessions import SessionState
        from app.terminal_host import TerminalHost

        failure = {"type": "message", "role": "assistant", "stopReason": "error", "error": "500 unavailable"}
        success = {"type": "message", "role": "assistant", "stopReason": "stop", "error": ""}
        end = {"result": {"stopReason": "end_turn"}}
        cases = [
            ([failure], False, {"error": {"code": -32603, "message": "500 unavailable"}}),
            ([{**failure, "error": ""}], False, {"error": {"code": -32603, "message": "Umeko assistant failed"}}),
            ([failure, success], False, end),
            ([{**failure, "error": "aborted"}], True, {"result": {"stopReason": "cancelled"}}),
            ([success], False, end),
        ]
        adapter = ACP()
        adapter.initialized = True
        adapter.write = Mock()
        client = adapter.sessions["s"] = Mock()
        record = SessionState(action="prompt")
        host = Mock(stop_pending=set(), waiting={}, peers={"peer": record}, protocol_peers={"peer"})
        for identifier, (events, cancel, expected) in enumerate(cases, 1):
            with self.subTest(identifier=identifier):
                adapter._start_prompt("s", identifier, "prompt")
                if cancel:
                    adapter.handle({"method": "session/cancel", "params": {"sessionId": "s"}})
                    client.send.assert_called_with("abort")
                record.failed = False
                for event in events:
                    if event["stopReason"] == "error":
                        record.failed = True
                    TerminalHost._event(host, record, event)
                TerminalHost._event(host, record, {"type": "done", "action": "prompt"})
                client.read.return_value = [call.args[1] for call in host._write.call_args_list]
                adapter.poll()
                adapter.write.assert_called_once_with(id=identifier, **expected)
                adapter.write.reset_mock()
                host._write.reset_mock()

    def test_terminal_and_acp_preserve_only_inputs_sent_during_stop(self):
        from app.pi_sessions import SessionState
        from app.terminal_host import TerminalHost
        for acp in (True, False):
            for warm in (True, False):
                host = Mock(history_error={}, stop_pending=set(), loading=set(), waiting={}, pending={}, peers={}, protocol_peers=set())
                host._return_pending = lambda record, **kw: TerminalHost._return_pending(host, record, **kw)
                host.controller._send.return_value = True
                record = SessionState(model='demo', phase='running', action='prompt', cancelled=True,
                                      ready=warm, process=Mock() if warm else None, stop_token='stop')
                host.pending[record.key] = [{'mode':'followUp', 'text':'old'}]
                TerminalHost._input(host, record, 'steer', 'new', False, acp=acp)
                TerminalHost._drain(host, record)
                host.controller._send.assert_not_called()
                record.phase, record.stop_token = 'idle', ''
                TerminalHost._event(host, record, {'type':'done' if warm else 'exit'})
                TerminalHost._drain(host, record)
                host.controller._send.assert_called_once_with('new', terminal_record=record, hold=False, acp=acp)
                self.assertFalse(host.pending)
                TerminalHost._input(host, record, 'send', 'later', False, acp=acp)
                host.controller._send.assert_called_with('later', terminal_record=record, hold=False, acp=acp)

    def test_startup_failure_reaches_prompt_caller(self):
        adapter = ACP()
        adapter.write = Mock()
        turn = adapter.turns["s"] = {"id": 42}
        message = "Pi startup timeout: Bearer secret_tok_12345 https://example.org/?key=[redacted]&mode=chat"
        adapter._runtime("s", {"type": "exit", "message": message}, turn)
        self.assertNotIn("s", adapter.turns)
        adapter.write.assert_called_once_with(id=42, error={
            "code": -32603,
            "message": "Pi startup timeout: Bearer [redacted] https://example.org/?key=[redacted]&mode=chat",
        })

    def test_consumed_loading_exit_does_not_block_next_prompt(self):
        from app.pi_sessions import SessionState
        from app.terminal_host import TerminalHost
        rec = SessionState(model="demo", phase="idle", cancelled=True)
        host = Mock(stop_pending={rec.key}, waiting={}, loading=set(), history_error={}, pending={},
                    peers={"peer": rec}, protocol_peers={"peer"})
        adapter = ACP()
        adapter.initialized = True
        client = adapter.sessions["s"] = Mock()
        TerminalHost._event(host, rec, {"type":"exit"})
        client.read.return_value = [host._write.call_args.args[1]]
        adapter.poll()
        client.call.return_value = TerminalHost._state(host, rec, include_messages=False)
        adapter.handle({"id":2, "method":"session/prompt", "params":{
            "sessionId":"s", "prompt":[{"type":"text", "text":"next"}]}})
        client.send.assert_called_once_with("send", text="next")
        self.assertFalse(adapter.waiting)
        self.assertNotIn(rec.key, host.stop_pending)

    def test_only_newer_idle_completion_releases_stop_barrier(self):
        adapter = ACP()
        adapter.initialized = True
        client = adapter.sessions["s"] = Mock()
        client.call.return_value = {"busy":True, "stopping":True, "completion":3}
        adapter.handle({"id":1, "method":"session/prompt", "params":{
            "sessionId":"s", "prompt":[{"type":"text", "text":"next"}]}})
        for generation in (3, 4):
            client.read.return_value = [{"event":"state", "state":{"busy":False, "completion":generation}}]
            adapter.poll()
            if generation == 3:
                client.send.assert_not_called()
        client.send.assert_called_once_with("send", text="next")

    def test_background_result_does_not_complete_or_advance_acp(self):
        from app.pi_sessions import SessionState
        from app.terminal_host import TerminalHost
        rec = SessionState(model="demo", phase="running", action="prompt")
        host = Mock(stop_pending=set(), waiting={}, peers={"peer": rec}, protocol_peers={"peer"})
        adapter = ACP()
        adapter.write = Mock()
        client = adapter.sessions["s"] = Mock()
        adapter._start_prompt("s", 1, "first")
        adapter.waiting["s"] = [(2, "next")]
        for action in ("background-job-results", "prompt"):
            TerminalHost._event(host, rec, {"type":"done", "action":action})
            client.read.return_value = [call.args[1] for call in host._write.call_args_list]
            adapter.poll()
            if action == "background-job-results":
                adapter.write.assert_not_called()
                client.send.assert_called_once_with("send", text="first")
        adapter.write.assert_called_once_with(id=1, result={"stopReason":"end_turn"})
        client.send.assert_called_with("send", text="next")

    def test_prompt_during_cancel_keeps_rpc_ids_and_dispatches_in_order(self):
        adapter = ACP()
        adapter.initialized = True
        adapter.write = Mock()
        client = adapter.sessions["s"] = Mock()
        client.call.return_value = {"busy": False}
        def prompt(identifier):
            adapter.handle({"id": identifier, "method": "session/prompt", "params": {
                "sessionId": "s", "prompt": [{"type": "text", "text": str(identifier)}]}})
        prompt(1)
        adapter.handle({"method": "session/cancel", "params": {"sessionId": "s"}})
        prompt("two")
        prompt(3)
        adapter.write.assert_not_called()
        self.assertEqual(client.send.call_count, 2)
        for identifier, reason in [(1, "cancelled"), ("two", "end_turn"), (3, "end_turn")]:
            self.assertEqual(adapter.turns["s"]["id"], identifier)
            client.send.assert_any_call("send", text=str(identifier))
            client.read.return_value = [{"event": "runtime", "value": {"type": "done"}}]
            adapter.poll()
            adapter.write.assert_called_with(id=identifier, result={"stopReason": reason})
        self.assertFalse(adapter.waiting)

    def test_completion_buffered_by_state_query_precedes_new_prompt(self):
        from app.terminal_client import TerminalClient
        adapter = ACP()
        adapter.initialized = True
        adapter.write = Mock()
        client = adapter.sessions["s"] = Mock()
        client.inbox = [{"event":"runtime", "value":{"type":"done"}}]
        client.completion_pending = TerminalClient.completion_pending.fget(client)
        client.call.return_value = {"busy":False}
        adapter.handle({"id":1, "method":"session/prompt", "params":{
            "sessionId":"s", "prompt":[{"type":"text", "text":"new"}]}})
        client.send.assert_not_called()
        client.read.return_value = client.inbox
        adapter.poll()
        adapter.write.assert_not_called()
        client.send.assert_called_once_with("send", text="new")

    def test_external_stop_idle_before_done_preserves_fifo(self):
        adapter = ACP()
        adapter.initialized = True
        adapter.write = Mock()
        client = adapter.sessions["s"] = Mock()
        for identifier in ("first", 2):
            client.call.return_value = {"busy": identifier == "first", "stopping": identifier == "first"}
            adapter.handle({"id":identifier, "method":"session/prompt", "params":{
                "sessionId":"s", "prompt":[{"type":"text", "text":str(identifier)}]}})
        client.send.assert_not_called()
        client.read.return_value = [{"event":"runtime", "value":{"type":"done"}}]
        adapter.poll()
        adapter.write.assert_not_called()
        client.send.assert_called_once_with("send", text="first")
        adapter.poll()
        adapter.write.assert_called_once_with(id="first", result={"stopReason":"end_turn"})
        client.send.assert_called_with("send", text="2")
        adapter.poll()
        adapter.write.assert_called_with(id=2, result={"stopReason":"end_turn"})

    def test_external_stop_defers_prompt_but_ordinary_busy_rejects(self):
        adapter = ACP()
        adapter.initialized = True
        adapter.write = Mock()
        client = adapter.sessions["s"] = Mock()
        request = {"method":"session/prompt", "params":{"sessionId":"s", "prompt":[{"type":"text","text":"later"}]}}
        client.call.return_value = {"busy": True}
        adapter.handle(dict(request, id=1))
        self.assertEqual(adapter.write.call_args.kwargs["error"]["code"], -32602)
        client.call.return_value = {"busy": True, "stopping": True}
        adapter.handle(dict(request, id=2))
        client.send.assert_not_called()
        client.read.return_value = [{"event":"runtime", "value":{"type":"exit"}}]
        adapter.poll()
        client.send.assert_called_once_with("send", text="later")
        self.assertEqual(adapter.turns["s"]["id"], 2)

    def test_loading_stop_pending_separates_old_and_new_input(self):
        from app.pi_sessions import SessionState
        from app.terminal_host import TerminalHost
        rec = SessionState(model="demo", phase="loading", action="prompt")
        host = Mock(history_error={}, loading=set(), waiting={}, pending={}, peers={"peer": rec},
                    stop_pending={rec.key}, protocol_peers=set())
        host._return_pending = lambda record, **kw: TerminalHost._return_pending(host, record, **kw)
        host.pending[rec.key] = [{"mode": "followUp", "text": "old"}]
        TerminalHost._input(host, rec, "send", "new", False)
        rec.phase = "running"
        TerminalHost._drain(host, rec)
        host.controller._send.assert_not_called()
        host.stop_pending.clear()
        rec.phase, rec.cancelled = "idle", True
        TerminalHost._event(host, rec, {"type": "done"})
        host._write.assert_called_with("peer", {"event": "queue_returned", "followUp": ["old"]})
        TerminalHost._drain(host, rec)
        host.controller._send.assert_called_once_with("new", terminal_record=rec, hold=False, acp=False)

    def test_acp_forwards_computer_control_approval_and_cancellation(self):
        for outcome, expected in (({'outcome':'selected', 'optionId':'allow'}, True),
                                  ({'outcome':'selected', 'optionId':'reject'}, False),
                                  ({'outcome':'cancelled'}, None)):
            adapter = ACP()
            adapter.sessions['qa'] = client = Mock()
            adapter.turns['qa'] = {}
            output = io.StringIO()
            with redirect_stdout(output):
                adapter._permission('qa', {'method':'confirm', 'id':'ask', 'acpComputerUse':True,
                                           'title':'Computer control', 'detail':'Screen contents'})
            message = json.loads(output.getvalue())
            self.assertEqual(message['method'], 'session/request_permission')
            self.assertEqual(message['params']['options'][0]['name'], 'Allow for this session')
            self.assertEqual(message['params']['toolCall']['rawInput'], 'Screen contents')
            adapter.handle({'id':message['id'], 'result':{'outcome':outcome}})
            client.send.assert_called_once_with('answer', approval='ask', value=expected)

    def test_connect_only_is_opt_in(self):
        self.assertFalse(parser().parse_args(["acp"]).connect_only)
        self.assertTrue(parser().parse_args(["acp", "--connect-only"]).connect_only)

    def test_all_host_requests_respect_connect_only(self):
        methods = ("session/list", "session/new", "session/load")
        params = {"cwd": str(Path.cwd()), "sessionId": "sample", "mcpServers": []}
        for connect_only in (False, True):
            for method in methods:
                with self.subTest(connect_only=connect_only, method=method):
                    adapter = ACP(connect_only=connect_only)
                    output = io.StringIO()
                    with redirect_stdout(output), patch(
                        "app.terminal_acp.TerminalClient", side_effect=OSError("Host unavailable")
                    ) as client:
                        adapter.handle({"id": 1, "method": "initialize"})
                        client.assert_not_called()
                        adapter.handle({"id": 2, "method": method, "params": params})
                        client.assert_called_once_with(start=not connect_only)
                    handshake, response = map(json.loads, output.getvalue().splitlines())
                    self.assertEqual(handshake["result"]["protocolVersion"], 1)
                    self.assertEqual(response["error"]["message"], "Host unavailable")

    def test_model_catalog_queries_running_host_without_attaching_a_session(self):
        output = io.StringIO()
        with redirect_stdout(output), patch("app.terminal_client.TerminalClient") as client:
            connection = client.return_value
            connection.call.return_value = [
                {"model": "local-model", "name": "Local Provider"},
                {"model": "中文模型", "name": "Other Provider"},
            ]
            self.assertEqual(main(["models"]), 0)
        client.assert_called_once_with(start=False)
        connection.call.assert_called_once_with("models")
        connection.close.assert_called_once_with()
        self.assertEqual(json.loads(output.getvalue()), ["local-model", "中文模型"])

    def test_model_catalog_reports_unavailable_host_without_spawning_it(self):
        output, diagnostics = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(diagnostics), patch(
            "app.terminal_client.TerminalClient", side_effect=OSError("Open Umeko Desktop")
        ) as client:
            self.assertEqual(main(["models"]), 1)
        client.assert_called_once_with(start=False)
        self.assertEqual(output.getvalue(), "")
        self.assertIn("Open Umeko Desktop", diagnostics.getvalue())

    def test_delete_responds_only_when_the_desktop_confirms(self):
        adapter = ACP(connect_only=True)
        attached = adapter.sessions["target"] = Mock()
        attached.read.return_value = ()
        output = io.StringIO()
        with redirect_stdout(output), patch("app.terminal_acp.TerminalClient") as host:
            client = host.return_value
            client.send.return_value = 7
            client.read.return_value = iter(())
            adapter.handle({"id": 1, "method": "initialize"})
            adapter.handle({"id": 2, "method": "session/delete", "params": {"sessionId": "target"}})
            adapter.poll()
            self.assertEqual(len(output.getvalue().splitlines()), 1)
            attached.close.assert_not_called()
            client.read.return_value = iter([{"id": 7, "result": {}}])
            adapter.poll()
        host.assert_called_once_with(start=False)
        client.send.assert_called_once_with("delete-session", session="target")
        client.close.assert_called_once_with()
        attached.close.assert_called_once_with()
        self.assertNotIn("target", adapter.sessions)
        initialization, reply = map(json.loads, output.getvalue().splitlines())
        self.assertEqual(initialization["result"]["agentCapabilities"]["sessionCapabilities"]["delete"], {})
        self.assertEqual(reply, {"jsonrpc": "2.0", "id": 2, "result": {}})
