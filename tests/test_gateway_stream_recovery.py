"""Real TCP interruptions through the private gateway and prepared Pi bridge."""
import json
import queue
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from app.gateway import Gateway, LocalServer
from app.integration import UnconfiguredAdapter
from app.pi_runtime import RELEASE_NAME, node_executable
from app.storage import Store


class StreamRecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        calls = self.calls = []

        class Upstream(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                calls.append(body)
                messages = json.dumps(body["messages"])
                if "before-headers" in messages:
                    self.close_connection = True
                    return
                if "reject-task" in messages:
                    self.send_error(400, "Invalid request token=history-secret")
                    return
                success = "resume-task" in messages and len(calls) == 3
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                if "before-body" in messages:
                    self.wfile.flush()
                    self.close_connection = True
                    return
                choice = {"index": 0, "delta": {"role": "assistant",
                          "content": "finished stage" if success else "unfinished draft"},
                          "finish_reason": "stop" if success else None}
                chunk = {"id": "stream", "model": "test-model", "object": "chat.completion.chunk",
                         "created": 1, "choices": [choice]}
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                if success:
                    self.wfile.write(b"data: [DONE]\n\n")
                elif "resume-task" in messages or len(calls) % 2:
                    self.wfile.flush()
                    time.sleep(0.1)
                    fmt = "HH" if sys.platform == "win32" else "ii"
                    self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack(fmt, 1, 0))
                    self.connection.close()
                # Persistent failures alternate TCP resets and premature EOF.

        upstream = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        threading.Thread(target=upstream.serve_forever, daemon=True).start()
        self.addCleanup(upstream.server_close)
        self.addCleanup(upstream.shutdown)
        store = Store(root / "data")
        store.data["providers"] = [{"id": "fixture", "name": "fixture", "api": "openai",
            "baseUrl": f"http://127.0.0.1:{upstream.server_port}/v1", "key": "fixture-key",
            "requestMaxRetries": 0, "streamMaxRetries": 1, "models": [{"upstream": "test-model", "alias": "test-model"}]}]
        gateway = LocalServer(Gateway(store, UnconfiguredAdapter()), 0, "fixture", private=True)
        self.addCleanup(gateway.close)
        bridge = Path(__file__).resolve().parents[1] / "runtime/releases" / RELEASE_NAME / "bridge.mjs"
        self.child = subprocess.Popen([node_executable(), str(bridge)], cwd=root, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.addCleanup(self.stop)
        self.lines = queue.Queue()
        threading.Thread(target=self.read, daemon=True).start()
        self.command(type="inspect", gateway=f"http://127.0.0.1:{gateway.port}/", token="fixture",
                     workspace=str(root), defaultCwd=str(root), agentDir=str(root / "agent"),
                     sessionDir=str(root / "sessions"), model="test-model",
                     models=[{"id": "test-model", "contextWindow": 128000, "streamMaxRetries": 1}],
                     agent={"autoCompaction": False, "safeMode": True})

    def read(self):
        for line in self.child.stdout:
            self.lines.put(json.loads(line))

    def stop(self):
        with self.child:
            if self.child.poll() is None:
                self.child.stdin.write('{"type":"shutdown"}\n')
                self.child.stdin.flush()
                try:
                    self.child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.child.kill()

    def command(self, **payload):
        self.child.stdin.write(json.dumps(payload) + "\n")
        self.child.stdin.flush()
        events = []
        deadline = time.monotonic() + 90
        while not events or events[-1]["type"] != "done":
            events.append(self.lines.get(timeout=max(0, deadline - time.monotonic())))
        return events

    def prompt(self, task, attempts, stages):
        events = self.command(type="prompt", text=task)
        self.assertEqual(len(self.calls), attempts)
        self.assertEqual(sum(e["type"] == "gateway_continuation" for e in events), stages)
        errors = [e["error"] for e in events if e["type"] == "message" and e.get("error")]
        self.assertEqual(len(errors), 0 if task == "resume-task" else 1)
        for error in errors:
            self.assertNotIn("fixture-key", error)
            self.assertNotIn("[Umeko:stream_disconnect]", error)
        final = next(e for e in reversed(events) if e["type"] == "state")["messages"][-1]
        for value in [*errors, json.dumps(final)]:
            self.assertNotRegex(value, r"fixture-key|history-secret|\[Umeko:(?:stream_disconnect|gateway_timeout|model_quota)\]")
        if errors:
            self.assertEqual(final["errorMessage"], errors[-1])
        return final

    def test_disconnect_before_headers(self):
        self.assertTrue(self.prompt("before-headers", 2, 0)["error"])

    def test_disconnect_after_headers_before_first_byte(self):
        self.assertTrue(self.prompt("before-body", 2, 0)["error"])

    def test_resume(self):
        message = self.prompt("resume-task", 3, 1)
        self.assertEqual(message["text"], "finished stage")
        self.assertNotIn("last confirmed milestone", json.dumps(self.calls[1]))
        self.assertIn("unfinished draft", json.dumps(self.calls[2]))
        self.assertIn("last confirmed milestone", json.dumps(self.calls[2]))

    def test_persistent_disconnect(self):
        self.assertTrue(self.prompt("persistent-task", 5, 3)["error"])

    def test_invalid_request(self):
        self.assertTrue(self.prompt("reject-task", 1, 0)["error"])
