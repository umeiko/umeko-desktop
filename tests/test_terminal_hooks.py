"""Exercise ACP stdio, local IPC, Pi and the native hook host together."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEventLoop, QTimer
from app.controller import Controller
from app.pi_runtime import CREATE_NO_WINDOW
from app.storage import Store
from app.terminal_client import TerminalClient, parser
from app.terminal_host import TerminalHost
from tests.test_preview_channel import qt_application

ROOT = Path(__file__).resolve().parents[1]
FEEDBACK = "Verify tests before finishing"
PRIVATE = "Owner only Bearer secret_tok_123 https://example.org/?key=SECRET_999 api_key=abc123 sk-abcdefgh token: 401"
SAFE = "Owner only Bearer [redacted] https://example.org/?key=[redacted] api_key=[redacted] [redacted] token: 401"


class TerminalHooks(unittest.TestCase):
    def test_cli_opt_in(self):
        for args in (["chat"], ["session", "resume", "id"], ["acp"]):
            with patch.dict(os.environ, UMEKO_ENABLE_HOOKS="0"):
                self.assertFalse(parser().parse_args(args).enable_hooks)
                self.assertTrue(parser().parse_args([*args, "--enable-hooks"]).enable_hooks)
            with patch.dict(os.environ, UMEKO_ENABLE_HOOKS="1"):
                self.assertTrue(parser().parse_args(args).enable_hooks)

    def test_acp_verification(self):
        self.run_scenario("verify")

    def test_post_tool_feedback_is_private(self):
        self.run_scenario("peers")

    def peer_turn(self, workspace):
        owner = TerminalClient(start=False)
        peer = None
        try:
            session = owner.call("attach", cwd=str(workspace), protocol="acp", enableHooks=True)
            peer = TerminalClient(start=False)
            peer.call("attach", session=session["id"])
            owner.call("send", text="Inspect the project")
            notices, broadcasts = [], []
            deadline = time.monotonic() + 40
            while time.monotonic() < deadline:
                for frame in owner.read():
                    if frame.get("source") == "user_hook":
                        notices.append(frame["message"])
                broadcasts.extend(peer.read())
                previews = [tool["result"] for frame in broadcasts if frame.get("event") == "state"
                            for row in frame["state"]["messages"] for tool in row["tools"]
                            if tool["name"] == "update_plan" and tool["state"] == "done"]
                if previews and any(frame.get("state", {}).get("completion", 0) > session["completion"]
                                    for frame in broadcasts):
                    break
                peer.socket.waitForReadyRead(100)
            self.assertTrue(previews, broadcasts)
            self.assertIn("Inspect", previews[-1])
            self.assertNotIn("Owner only", json.dumps(broadcasts))
            self.assertIn(SAFE, "\n".join(notices))
            return notices, broadcasts
        finally:
            if peer:
                peer.close()
            owner.close()

    def test_cancel_initial_skips_stop(self):
        self.run_scenario("cancel_initial")

    def test_assistant_error_skips_stop(self):
        self.run_scenario("error")

    def test_cancel_stop_continuation(self):
        self.run_scenario("cancel_continuation")

    def run_scenario(self, scenario):
        # Native CI can already have a QCoreApplication in the discovery process.
        subprocess.run([sys.executable, "-m", "tests.test_terminal_hooks", scenario], cwd=ROOT,
                       env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software",
                            "UMEKO_PET_TEST_MUTE": "1"}, check=True, timeout=120, creationflags=CREATE_NO_WINDOW)

    def run_host(self, scenario):
        calls = []
        desktop_calls = []
        desktop_text = "Inspect again from desktop"
        release = threading.Event()

        class Provider(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests = desktop_calls if desktop_text in json.dumps(body["messages"]) else calls
                requests.append(body)
                if scenario == "error":
                    self.send_error(400, "Assistant request rejected")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                delta = {"role": "assistant"}
                hold = (scenario == "cancel_initial" or
                        (scenario == "cancel_continuation" and len(calls) == 3))
                if hold:
                    delta["content"] = "Waiting for cancellation"
                elif len(requests) == 1:
                    delta["tool_calls"] = [{"index": 0, "id": "plan1", "type": "function", "function": {
                        "name": "update_plan", "arguments": json.dumps({"plan": [
                            {"step": "Inspect", "status": "completed"}]})}}]
                else:
                    delta["content"] = "Verified" if FEEDBACK in json.dumps(body["messages"]) else "Finished"
                reason = "tool_calls" if "tool_calls" in delta else "stop"
                for data, finish in ((delta, None), ({}, reason)):
                    chunk = {"id": "response", "object": "chat.completion.chunk", "model": body["model"],
                             "choices": [{"index": 0, "delta": data, "finish_reason": finish}]}
                    self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
                    if hold:
                        self.wfile.flush()
                        release.wait(50)
                        return
                self.wfile.write(b"data: [DONE]\n\n")

        app = qt_application()
        with tempfile.TemporaryDirectory() as folder, ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
            root = Path(folder)
            workspace = root / "project"
            scripts = workspace / ".umeko"
            scripts.mkdir(parents=True)
            profile = root / "profile"
            threading.Thread(target=server.serve_forever, daemon=True).start()
            with patch.dict(os.environ, UMEKO_DATA_DIR=str(profile), PI_CODING_AGENT_DIR=str(root / "agent")):
                os.environ.pop("UMEKO_ENABLE_HOOKS", None)
                # A timer-driven pet greeting would share the test provider.
                plugins = profile / "desktop-plugins/settings.json"
                plugins.parent.mkdir(parents=True, exist_ok=True)
                plugins.write_text(json.dumps({"enabled": {"desktop-pet": False}}), encoding="utf-8")
                seed = Store()
                seed.data["desktop"].update(autoTitleEnabled=False, composerSuggestions=False)
                seed.data["agent"].update(agentDir=str(root / "agent"), toolPermissionMode="auto")
                seed.data["providers"] = [{"id": "local", "name": "Local", "api": "openai",
                    "baseUrl": f"http://127.0.0.1:{server.server_port}/v1", "key": "test",
                    "models": [{"alias": "local-model", "upstream": "local-model"}]}]
                seed.data.update(selectedProvider="local", selectedModel="local-model")
                seed.save()
                # Always request continuation, so a second Stop would repeat indefinitely.
                (scripts / "verify.sh").write_text(
                    'echo "$UMEKO_HOOK_EVENT" >> events\n'
                    'echo \'{"continue":true,"feedback":"' + FEEDBACK + '"}\'\n', encoding="utf-8", newline="\n")
                for path, hooks in (
                    (profile, [("PostToolUse", "echo user >> events" +
                               (" && echo '" + json.dumps({"feedback": PRIVATE}) + "'" if scenario == "peers" else ""))]),
                    (scripts, [("PostToolUse", "cat > tool.json && echo workspace >> events"), ("Stop", "bash .umeko/verify.sh"),
                               ("SessionStart", "echo unexpected >> events")]),
                ):
                    rows = [{"id": name, "event": name, "type": "command", "command": command,
                             **({"scripts": ["verify.sh"]} if name == "Stop" else {})} for name, command in hooks]
                    (path / "hooks.json").write_text(json.dumps({"version": 1, "hooks": rows}), encoding="utf-8")
                controller = Controller(ROOT)
                host = TerminalHost(controller)
                try:
                    engine = controller.user_hooks
                    approved = engine.inspect(workspace)["hooks"]
                    self.assertEqual(len(approved), 4)
                    for row in approved:
                        self.assertEqual(engine.manage("enable", row["source"], row["id"], row["digest"], workspace), "")
                    events = workspace / "events"
                    if scenario == "peers":
                        notices, broadcasts = self.peer_turn(workspace)
                        tool = calls[1]["messages"][-1]
                        self.assertEqual(tool["role"], "tool")
                        self.assertIn(SAFE, tool["content"])
                        self.assertNotRegex(json.dumps([notices, broadcasts, calls]),
                                            r"secret_tok_123|SECRET_999|abc123|sk-abcdefgh|\[redacted\]\]")
                        return
                    if scenario != "verify":
                        replies = self.prompt(workspace, True, cancel=scenario.startswith("cancel_"))
                        self.assertEqual(replies[-1].get("id"), 3, replies)
                        if scenario == "error":
                            self.assertEqual(replies[-1]["error"]["code"], -32603, replies)
                        else:
                            self.assertEqual(replies[-1].get("result"), {"stopReason": "cancelled"}, replies)
                        if scenario == "cancel_continuation":
                            self.assertEqual(len(calls), 3)
                            self.assertIn(FEEDBACK, json.dumps(calls[2]["messages"]))
                            self.assertCountEqual(events.read_text().splitlines(), ["user", "workspace", "Stop"])
                        else:
                            self.assertEqual(len(calls), 1)
                            self.assertFalse(events.exists())
                        return

                    def desktop_follow_up():
                        record = next(iter(host.peers.values()))
                        self.assertEqual(record.terminal_clients, 1)
                        self.assertTrue(record.terminal_hooks)
                        self.assertFalse(record.busy)
                        controller._activate(record)
                        loop = QEventLoop()
                        timer = QTimer(singleShot=True)
                        timer.timeout.connect(loop.quit)

                        def completed(current, event):
                            if current is record and event.get("type") == "done" and event.get("action") == "prompt":
                                loop.quit()

                        controller._pool.event.connect(completed)
                        try:
                            self.assertTrue(controller._send(desktop_text))
                            timer.start(45000)
                            loop.exec()
                            self.assertTrue(timer.isActive(), "Desktop prompt timed out")
                        finally:
                            controller._pool.event.disconnect(completed)
                        self.assertEqual(record.terminal_clients, 1)
                        self.assertFalse(record.terminal_hooks)
                        self.assertIsNone(record.active_hook_owner)
                        self.assertEqual(len(desktop_calls), 2)
                        result = desktop_calls[1]["messages"][-1]
                        self.assertEqual(result["role"], "tool")
                        self.assertIn("Inspect", result["content"])
                        self.assertCountEqual(events.read_text().splitlines(), ["user", "workspace", "Stop"])

                    for enabled in (False, True):
                        calls.clear()
                        replies = self.prompt(workspace, enabled, follow_up=desktop_follow_up if enabled else None)
                        self.assertEqual(replies[-1].get("result"), {"stopReason": "end_turn"}, replies)
                        self.assertEqual(len(calls), 3 if enabled else 2, replies)
                        self.assertIn("Inspect", json.dumps(calls[1]["messages"]))
                        if enabled:
                            self.assertCountEqual(events.read_text().splitlines(), ["user", "workspace", "Stop"])
                            event = json.loads((workspace / "tool.json").read_text(encoding="utf-8"))
                            self.assertEqual(event["toolName"], "update_plan")
                            self.assertFalse(event["isError"])
                            self.assertIn(FEEDBACK, json.dumps(calls[2]["messages"]))
                            self.assertIn("Verified", json.dumps(replies[:-1]))
                        else:
                            self.assertFalse(events.exists())
                finally:
                    release.set()
                    host.close()
                    controller.close()
                    server.shutdown()
                    app.processEvents()

    def prompt(self, workspace, enabled, *, cancel=False, follow_up=None):
        loop = QEventLoop()
        replies = []
        command = [sys.executable, "main.py", "--umeko-cli", "acp", "--connect-only"]
        if enabled:
            command.append("--enable-hooks")
        with subprocess.Popen(command, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, encoding="utf-8", creationflags=CREATE_NO_WINDOW) as child:
            def exchange():
                try:
                    for index, method in enumerate(("initialize", "session/new", "session/prompt"), 1):
                        params = {"cwd": str(workspace)} if index == 2 else {}
                        if index == 3:
                            params = {"sessionId": replies[-1]["result"]["sessionId"],
                                      "prompt": [{"type": "text", "text": "Inspect the project"}]}
                        child.stdin.write(json.dumps({"jsonrpc": "2.0", "id": index, "method": method,
                                                      "params": params}) + "\n")
                        child.stdin.flush()
                        for line in child.stdout:
                            replies.append(json.loads(line))
                            update = replies[-1].get("params", {}).get("update", {})
                            if cancel and update.get("content", {}).get("text") == "Waiting for cancellation":
                                child.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "session/cancel",
                                                             "params": {"sessionId": params["sessionId"]}}) + "\n")
                                child.stdin.flush()
                            if "error" in replies[-1]:
                                return
                            if replies[-1].get("id") == index:
                                break
                finally:
                    loop.quit()

            worker = threading.Thread(target=exchange)
            timer = QTimer(singleShot=True)
            timer.timeout.connect(loop.quit)
            timer.start(45000)
            worker.start()
            loop.exec()
            if not timer.isActive():
                child.kill()
                self.fail(f"ACP timeout: {replies}")
            worker.join()
            try:
                if follow_up:
                    follow_up()
            finally:
                child.stdin.close()
            self.assertEqual(child.wait(timeout=10), 0)
        return replies


if __name__ == "__main__":
    TerminalHooks().run_host(sys.argv[1] if len(sys.argv) > 1 else "verify")
