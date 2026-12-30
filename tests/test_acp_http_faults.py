"""Run with python -m unittest tests.test_acp_http_faults after preparing the Pi runtime."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from queue import Queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Upstream(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        status = self.server.status
        prompt = body["messages"][-1]["content"]
        if self.server.recover and self.server.prompt in str(prompt):
            self.server.status = 200
        self.server.requests.append((self.path, body["model"], status, prompt))
        time.sleep(0.15)
        if status == 200:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for delta, reason in [({"role": "assistant", "content": "Recovered"}, None), ({}, "stop")]:
                chunk = {"id": "chatcmpl-recovered", "object": "chat.completion.chunk",
                         "model": body["model"], "created": int(time.time()),
                         "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]}
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                self.wfile.flush()
                time.sleep(0.05)
            self.wfile.write(b"data: [DONE]\n\n")
            return
        message = (f"upstream fault {status} Authorization: Bearer secret_tok_12345 "
                   "sk-test1234567890abcdef api_key=mysecret x-api-key: headersecret "
                   "https://user:pass@example.org/?token=querysecret")
        message = getattr(self.server, "fault_message", message)
        payload = json.dumps({"error": {"message": message,
                                       "type": "server_error" if status >= 500 else "invalid_request_error"}}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def serve(url):
    from PySide6.QtCore import QMetaObject, Qt
    from PySide6.QtWidgets import QApplication
    from app.controller import Controller
    from app.storage import Store
    from app.terminal_host import TerminalHost

    app = QApplication([])
    store = Store()
    store.data["agent"]["agentDir"] = os.environ["PI_CODING_AGENT_DIR"]
    store.data["providers"] = [{
        "id": "loopback", "name": "Loopback", "api": "openai", "key": "fixture",
        "baseUrl": url, "requestMaxRetries": 1, "streamMaxRetries": 1,
        "models": [{"alias": "fault-test", "upstream": "fault-test",
                    "reasoningLevels": [], "reasoningLevelsAuto": False,
                    "reasoningFormat": "openai", "reasoningFormatAuto": False}],
    }]
    store.data.update(selectedProvider="loopback", selectedModel="fault-test")
    store.save()
    controller = Controller(ROOT)
    host = TerminalHost(controller)

    def shutdown():
        sys.stdin.readline()
        QMetaObject.invokeMethod(app, "quit", Qt.QueuedConnection)

    threading.Thread(target=shutdown, daemon=True).start()
    print("ready", flush=True)
    try:
        app.exec()
    finally:
        host.close()
        controller.close()


class ACPFaultTests(unittest.TestCase):
    def start(self, *args):
        child = subprocess.Popen([sys.executable, *args], cwd=ROOT, env=self.env,
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 text=True, encoding="utf-8",
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

        def close():
            if child.poll() is None and args[0] == "-m":
                print(file=child.stdin, flush=True)
            child.stdin.close()
            try:
                child.wait(timeout=20)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
                raise
            finally:
                child.stdout.close()
            self.assertEqual(child.returncode, 0)

        self.addCleanup(close)
        lines = Queue()

        def read():
            for line in child.stdout:
                lines.put(line)
            lines.put(None)

        threading.Thread(target=read, daemon=True).start()
        return child, lines

    def rpc(self, identifier, method, **params):
        request = {"jsonrpc": "2.0", "id": identifier, "method": method, "params": params}
        print(json.dumps(request), file=self.client.stdin, flush=True)
        deadline = time.monotonic() + 120
        while True:
            line = self.lines.get(timeout=max(0, deadline - time.monotonic()))
            self.assertIsNotNone(line, "ACP exited")
            reply = json.loads(line)
            if reply.get("id") == identifier:
                return reply
            if reply.get("method") == "session/update":
                self.updates.append(reply["params"]["update"])

    def setUp(self):
        self.updates = []
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.env = dict(os.environ, UMEKO_DATA_DIR=str(directory / "profile"),
                        PI_CODING_AGENT_DIR=str(directory / "agent"), QT_QPA_PLATFORM="offscreen",
                        QT_QUICK_BACKEND="software", UMEKO_PET_TEST_MUTE="1", PYTHONUTF8="1")
        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Upstream))
        server.requests = []
        server.recover = False
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        _, ready = self.start("-m", "tests.test_acp_http_faults", f"http://127.0.0.1:{server.server_port}/v1")
        self.assertEqual(ready.get(timeout=60), "ready\n")
        self.client, self.lines = self.start("main.py", "--umeko-cli", "acp", "--connect-only")
        self.assertIn("result", self.rpc(1, "initialize", protocolVersion=1))
        session = self.rpc(2, "session/new", cwd=str(directory), mcpServers=[])
        self.assertIn("result", session)
        self.directory, self.server, self.session = directory, server, session

    def test_redaction_before_session_persistence(self):
        server = self.server
        server.status = 400
        server.fault_message = ("Invalid token: 401 Unauthorized via https://api.example.test/v1?key=SECRET_QUERY_999 "
                                "using sk-proj-secret.part_987654")
        server.prompt = "Check provider diagnostics"
        reply = self.rpc(3, "session/prompt", sessionId=self.session["result"]["sessionId"],
                         prompt=[{"type": "text", "text": server.prompt}])
        self.assertEqual([row[2] for row in server.requests], [400], reply)
        self.assertEqual(reply["error"]["code"], -32603)
        message = reply["error"]["message"]
        sessions = list(self.directory.rglob("*.jsonl"))
        self.assertTrue(sessions)
        persisted = "\n".join(path.read_text(encoding="utf-8") for path in sessions)
        self.assertIn(server.prompt, persisted)
        for target, text in (("ACP", message), ("session", persisted)):
            with self.subTest(target=target):
                self.assertNotIn("SECRET_QUERY_999", text)
                self.assertNotIn(".part_987654", text)
                self.assertNotIn("[redacted]]", text.lower())
                self.assertIn("400", text)
                self.assertIn("401 Unauthorized", text)

    def test_upstream_errors_and_recovery(self):
        server, session = self.server, self.session
        for status in (400, 500):
            with self.subTest(status=status):
                server.status = status
                server.requests.clear()
                server.prompt = f"Check HTTP {status}"
                reply = self.rpc(status, "session/prompt", sessionId=session["result"]["sessionId"],
                                 prompt=[{"type": "text", "text": server.prompt}])
                attempts = [code for path, model, code, prompt in server.requests
                            if path == "/v1/chat/completions" and model == "fault-test"
                            and server.prompt in str(prompt)]
                if status == 400:
                    self.assertEqual(attempts, [400], reply)
                else:
                    self.assertGreaterEqual(len(attempts), 2, reply)
                self.assertEqual(attempts, [status] * len(attempts))
                self.assertNotIn("result", reply)
                self.assertEqual(reply["error"]["code"], -32603)
                self.assertIn(f"upstream fault {status}", reply["error"]["message"])
                for secret in ("secret_tok_12345", "sk-test1234567890abcdef", "mysecret",
                               "headersecret", "user:pass", "querysecret"):
                    self.assertNotIn(secret, reply["error"]["message"])
        self.updates.clear()
        server.requests.clear()
        server.status, server.recover = 500, True
        server.prompt = "Retry and stream a reply"
        reply = self.rpc(3, "session/prompt", sessionId=session["result"]["sessionId"],
                         prompt=[{"type": "text", "text": server.prompt}])
        self.assertEqual([status for _, _, status, prompt in server.requests
                          if server.prompt in str(prompt)], [500, 200])
        self.assertEqual(reply["result"], {"stopReason": "end_turn"})
        self.assertEqual("".join(update["content"]["text"] for update in self.updates
                                 if update["sessionUpdate"] == "agent_message_chunk"), "Recovered")


if __name__ == "__main__":
    if len(sys.argv) == 2 and sys.argv[1].startswith("http://127.0.0.1:"):
        serve(sys.argv[1])
    else:
        unittest.main()
