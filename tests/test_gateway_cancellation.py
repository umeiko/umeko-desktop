"""Cancel real loopback HTTP reads from the downstream disconnect watcher."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.gateway import Gateway, LocalServer
from app.model_groups import GROUP_MODEL
from umeko_provider_sdk import ProviderError
from umeko_provider_sdk.http import HttpSession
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
