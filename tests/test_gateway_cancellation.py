"""Cancel real loopback HTTP reads from the downstream disconnect watcher."""
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from app.gateway import Gateway, LocalServer
from app.model_groups import GROUP_MODEL
from umeko_provider_sdk import ProviderError, request_scope
from umeko_provider_sdk.http import HttpSession
from umeko_provider_sdk.network import RequestCancellation, RequestCancelled, network_scope
from umeko_provider_sdk.streaming import response_events


class GatewayCancellationTests(unittest.TestCase):
    def cancel_request(self, api, phase, *, group=False, stream=True):
        ready, disconnected = threading.Event(), threading.Event()
        calls, plugin_retries = [], []
        events = {
            "openai": [{"choices": [{"delta": {"content": "started"}}]}],
            "responses": [{"type": "response.output_text.delta", "delta": "started"}],
            "anthropic": [{"type": "message_start", "message": {"usage": {"input_tokens": 3}}},
                          {"type": "content_block_delta", "index": 0,
                           "delta": {"type": "text_delta", "text": "started"}}],
        }
        protocol = "openai" if api == "plugin" else api

        class Upstream(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append(body["model"])
                if phase == "body":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    for event in events[protocol]:
                        self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                ready.set()
                self.connection.settimeout(5)
                try:
                    if not self.connection.recv(1):
                        disconnected.set()
                except ConnectionError:
                    disconnected.set()
                except TimeoutError:
                    pass

        with tempfile.TemporaryDirectory() as directory, ThreadingHTTPServer(("127.0.0.1", 0), Upstream) as upstream:
            thread = threading.Thread(target=upstream.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{upstream.server_port}/v1"
            providers = [{"id": name, "api": "openai" if api == "responses" else api,
                          "name": name, "baseUrl": base, "key": "", "proxy": {"mode": "direct"},
                          "models": [{"alias": name, "upstream": name}]}
                         for name in ("primary", "backup")]
            if api == "responses":
                providers[0]["wireApi"] = "responses"
            settings = {"providers": providers, "modelGroup": {"enabled": group,
                        "members": [{"provider": name, "model": name} for name in ("primary", "backup")]}}
            session = HttpSession([base], environment_proxy=False)

            def plugin_events(_, model, messages, tools, max_tokens, parameters):
                def open_response():
                    return session.request(base + "/chat/completions", method="POST",
                                           data={"model": model, "messages": messages})

                try:
                    response = open_response()
                except ProviderError:
                    plugin_retries.append(model)
                    response = open_response()
                with response:
                    yield from response_events(response)

            gateway = Gateway(SimpleNamespace(directory=Path(directory), data=settings), None,
                              plugins=SimpleNamespace(events=plugin_events))
            server = LocalServer(gateway, 0, "fixture-token", private=True)
            try:
                with patch.object(gateway.diagnostics, "failure", wraps=gateway.diagnostics.failure) as failure:
                    with socket.create_connection(("127.0.0.1", server.port), timeout=3) as client:
                        payload = json.dumps({"model": GROUP_MODEL if group else "primary",
                                              "messages": [{"role": "user", "content": "fixture"}],
                                              "stream": stream}).encode()
                        headers = ("POST /v1/chat/completions HTTP/1.1\r\nHost: localhost\r\n"
                                   "Authorization: Bearer fixture-token\r\n"
                                   f"Content-Length: {len(payload)}\r\n\r\n").encode()
                        client.sendall(headers + payload)
                        self.assertTrue(ready.wait(3))
                        if phase == "body":
                            response = b""
                            while b"started" not in response:
                                block = client.recv(4096)
                                self.assertTrue(block, response)
                                response += block
                        client.shutdown(socket.SHUT_RDWR)
                    self.assertTrue(disconnected.wait(2), "upstream did not observe downstream disconnect")
                    server.close()
                    failure.assert_not_called()
                    self.assertEqual(calls, ["primary"])
                    self.assertEqual(plugin_retries, [])
            finally:
                server.close()
                upstream.shutdown()
                thread.join()

    def test_cancels_both_http_phases(self):
        for api in ("openai", "anthropic", "responses", "plugin"):
            for phase in ("headers", "body"):
                with self.subTest(api=api, phase=phase):
                    self.cancel_request(api, phase)

    def test_group_and_nonstream_cancel(self):
        self.cancel_request("openai", "body", group=True)
        self.cancel_request("openai", "headers", stream=False)

    def test_nonstream_completion_closes_suspended_events_on_error(self):
        closed = []

        def events():
            try:
                yield {"error": {"message": "fixture failure"}}
                self.fail("Collection must stop at the error event")
            finally:
                closed.append(True)

        iterator = events()
        self.addCleanup(iterator.close)
        with self.assertRaisesRegex(ValueError, "fixture failure"):
            Gateway._completion(iterator)
        self.assertEqual(closed, [True])


class PluginHttpCancellationTests(unittest.TestCase):
    def run_custom_request(self, phase, *, peer_closes=False):
        ready, disconnected = threading.Event(), threading.Event()
        finish_response = threading.Event()
        cancelled = RequestCancellation()
        calls, records, responses, retries, errors = [], [], [], [], []
        prefix, body = b"fixture ", b"fixture failure"

        class Upstream(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                calls.append(self.path)
                if phase == "headers":
                    ready.set()
                else:
                    self.send_response(500)
                    if phase in ("fixed_length", "complete"):
                        self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body if phase == "complete" else prefix)
                    if phase == "complete":
                        return
                    if peer_closes and finish_response.wait(5):
                        self.connection.shutdown(socket.SHUT_WR)
                self.connection.settimeout(5)
                try:
                    if not self.connection.recv(1):
                        disconnected.set()
                except ConnectionError:
                    disconnected.set()
                except TimeoutError:
                    pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Upstream) as upstream:
            server = threading.Thread(target=upstream.serve_forever, daemon=True)
            server.start()
            base = f"http://127.0.0.1:{upstream.server_port}"
            session = HttpSession([base], environment_proxy=False)
            open_request = session.opener.open

            def observe_error_response(*args, **kwargs):
                try:
                    return open_request(*args, **kwargs)
                except HTTPError as error:
                    responses.append(error.fp)
                    if phase != "complete":
                        read = error.read

                        def read_body():
                            first = read(len(prefix))
                            ready.set()
                            return first + read()

                        error.read = read_body
                    raise

            def send():
                with session.request(base + "/api/stream", timeout=60) as response:
                    return response.read()

            def plugin():
                try:
                    return send()
                except ProviderError as error:
                    retries.append(error)
                    return send()

            def request():
                with request_scope(cancelled), network_scope(records=records):
                    try:
                        if phase == "complete":
                            send()
                        else:
                            plugin()
                    except Exception as error:
                        errors.append(error)

            worker = threading.Thread(target=request, daemon=True)
            try:
                with patch.object(session.opener, "open", side_effect=observe_error_response):
                    worker.start()
                    try:
                        if phase != "complete":
                            self.assertTrue(ready.wait(3), "request did not reach its cancellation point")
                            if peer_closes:
                                # A peer FIN can unblock the read before the local socket shutdown.
                                threading.Event.set(cancelled)
                                finish_response.set()
                            else:
                                cancelled.set()
                            self.assertTrue(disconnected.wait(2), "upstream did not observe cancellation")
                        worker.join(5)
                        self.assertFalse(worker.is_alive(), "plugin request did not exit")
                    finally:
                        if worker.is_alive():
                            cancelled.set()
                            worker.join(5)
            finally:
                upstream.shutdown()
                server.join()

        self.assertEqual(calls, ["/api/stream"])
        self.assertEqual([response.isclosed() for response in responses], [] if phase == "headers" else [True])
        return errors, retries, records

    def assert_custom_request_cancelled(self, phase, *, peer_closes=False):
        errors, retries, records = self.run_custom_request(phase, peer_closes=peer_closes)
        self.assertEqual({
            "exception_types": [type(error).__name__ for error in errors],
            "provider_error_retries": [str(error) for error in retries],
            "recorded_exceptions": [record["exception"].splitlines()[-1] for record in records if "exception" in record],
        }, {"exception_types": [RequestCancelled.__name__], "provider_error_retries": [], "recorded_exceptions": []})
        self.assertEqual(len(records), 1)

    def test_custom_plugin_route_cancels_before_headers(self):
        self.assert_custom_request_cancelled("headers")

    def test_custom_plugin_route_cancels_reading_close_delimited_http_error(self):
        for peer_closes in (False, True):
            with self.subTest(peer_closes=peer_closes):
                self.assert_custom_request_cancelled("close_delimited", peer_closes=peer_closes)

    def test_custom_plugin_route_cancels_reading_fixed_length_http_error(self):
        for peer_closes in (False, True):
            with self.subTest(peer_closes=peer_closes):
                self.assert_custom_request_cancelled("fixed_length", peer_closes=peer_closes)

    def test_custom_plugin_route_preserves_uncancelled_http_error(self):
        errors, retries, records = self.run_custom_request("complete")
        self.assertEqual([type(error) for error in errors], [ProviderError])
        self.assertEqual(str(errors[0]), "供应商返回 HTTP 500：fixture failure（提示：供应商服务端错误）")
        self.assertEqual(retries, [])
        self.assertEqual([record["response"]["status"] for record in records], [500])

    def test_custom_plugin_route_converts_http_exception_only_when_cancelled(self):
        base = "http://127.0.0.1"
        session = HttpSession([base], environment_proxy=False)
        for stopped in (False, True):
            with self.subTest(stopped=stopped):
                cancelled = RequestCancellation()
                records = []
                bad_status = http.client.BadStatusLine("bad")
                self.assertNotIsInstance(bad_status, OSError)
                if stopped:
                    cancelled.set()
                expected = RequestCancelled if stopped else http.client.BadStatusLine
                with request_scope(cancelled), network_scope(records=records):
                    with patch.object(session.opener, "open", side_effect=bad_status) as opener:
                        with self.assertRaises(expected) as raised:
                            session.request(base + "/api/stream")
                opener.assert_called_once()
                if not stopped:
                    self.assertIs(raised.exception, bad_status)
                self.assertEqual(len(records), 1)
                self.assertNotIn("exception", records[0])
