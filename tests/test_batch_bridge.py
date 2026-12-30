"""Local streaming fixture driving the packaged Pi bridge and the real desktop pool."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer
from app.agent_worktrees import GitWorktrees
from app.pi_runtime import RELEASE_NAME, node_executable
from app.pi_sessions import PiSessionPool, SessionState

APP = QCoreApplication.instance() or QCoreApplication([])
BRIDGE = Path(__file__).resolve().parents[1] / "runtime/releases" / RELEASE_NAME / "bridge.mjs"


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages = body["messages"]
        prompt = json.dumps([m for m in messages if m["role"] == "user"])
        tools = [t["function"]["name"] for t in body.get("tools", [])]
        self.server.requests.append((prompt, tools))
        name = args = None
        if not any(m["role"] == "tool" for m in messages):
            if "/batch" in prompt:
                name = "batch_plan"
                args = {"slices": [dict(name=f, goal="Prepare " + f, paths=[f], readOnly=f == "notes",
                                        check=[] if f == "notes" else ["git", "ls-files", "--error-unmatch", f])
                                   for f in ("one.txt", "two.txt", "notes")]}
            elif "notes" not in prompt:
                name = "write"
                args = {"path": "one.txt" if "one.txt" in prompt else "two.txt", "content": "ready"}
        delta = {"content": "finished"} if not name else {"tool_calls": [
            {"index": 0, "id": "call-" + name, "type": "function",
             "function": {"name": name, "arguments": json.dumps(args)}}]}
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for part, finish in [({"role": "assistant"}, None), (delta, None), ({}, "tool_calls" if name else "stop")]:
            chunk = dict(id="fixture", object="chat.completion.chunk", created=1, model="test-model",
                         choices=[dict(index=0, delta=part, finish_reason=finish)])
            self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")


@unittest.skipUnless(BRIDGE.exists(), "prepare the runtime first")
class BatchBridgeTest(unittest.TestCase):
    def test_automatic_worktrees(self):
        self.run_batch(True)

    def test_isolation_even_when_automatic_worktrees_are_disabled(self):
        self.run_batch(False)

    def test_reject_in_auto_mode_does_not_launch_or_merge(self):
        self.run_batch(False, approve=False)

    def run_batch(self, automatic, approve=True):
        with TemporaryDirectory() as directory, ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
            server.requests = []
            Thread(target=server.serve_forever, daemon=True).start()
            base = Path(directory)
            repo = base / "repo"
            repo.mkdir()
            GitWorktrees.git(repo, "init", "-b", "main")
            GitWorktrees.git(repo, "-c", "user.name=Test", "-c", "user.email=test@example.org",
                             "commit", "--allow-empty", "-m", "base")
            pool = PiSessionPool()
            pool.subagent_admission.set_limit(2)
            other = (object(), str(uuid4()))
            pool.subagent_admission.active.add(other)
            grants = []
            record = SessionState(workspace=str(repo))
            events, confirmations = [], []
            loop = QEventLoop()
            timer = QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(loop.quit)

            def receive(owner, event):
                events.append(event)
                grants.append(len(pool.subagent_admission.active))
                if event["type"] == "ui_request":
                    if event.get("batchLimit"):
                        confirmations.append((len(server.requests), (base / "batch-worktrees").exists()))
                    pool.write(owner, dict(type="ui_response", id=event["id"],
                                           value=("2" if event.get("batchLimit") else True) if approve else False))
                if event["type"] in ("done", "exit", "error"):
                    loop.quit()
            pool.event.connect(receive)
            try:
                pool.start(record, node_executable(), BRIDGE, dict(
                    type="prompt", desktopComposer=True, text="/batch prepare files", workspace=str(repo), defaultCwd=str(repo),
                    dataDir=str(base), agentDir=str(base / "agent"), sessionDir=str(base / "sessions"),
                    gateway=f"http://127.0.0.1:{server.server_port}/", token="fixture", permissionMode="auto",
                    model="test-model", models=[dict(id="test-model", contextWindow=128000)],
                    agent=dict(safeMode=True, automaticWorktrees=automatic)))
                timer.start(60000)
                loop.exec()
            finally:
                pool.close()
                server.shutdown()
            results = [e["text"] for e in events if e["type"] == "batch_result"]
            if not approve:
                self.assertEqual(confirmations, [(1, False)])
                self.assertTrue(any(e["type"] == "done" for e in events))
                self.assertFalse(results)
                self.assertEqual(max(grants), 1)
                self.assertFalse((base / "batch-worktrees").exists())
                self.assertEqual(GitWorktrees.git(repo, "branch", "--format=%(refname:short)").stdout.strip(), "main")
                return
            self.assertTrue(results, [(e["type"], e.get("message", e.get("result", ""))) for e in events][-20:])
            self.assertEqual(confirmations, [(1, False)])
            self.assertEqual(max(grants), 2)
            self.assertEqual(results[0].count("merged"), 2, results)
            self.assertIn("read |", results[0])
            self.assertFalse(any((base / "batch-worktrees").iterdir()))
            self.assertEqual(len({e["id"] for e in events if e.get("subagent") and e["type"] == "tool"}), 3)
            self.assertNotIn("write", server.requests[0][1])
            research = next(tools for prompt, tools in server.requests if "Prepare notes" in prompt)
            self.assertCountEqual(research, ["ls", "find", "read", "grep", "symbol_outline", "find_references"])
            for tool in ("symbol_outline", "find_references"):
                self.assertIn(tool, server.requests[0][1])
            for name in ("one.txt", "two.txt"):
                self.assertEqual((repo / name).read_text(), "ready")
