"""End-to-end and controller tests for live read-only snapshot forking (Issue #556)."""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ.setdefault("UMEKO_PET_TEST_MUTE", "1")

from PySide6.QtCore import QCoreApplication, QObject

from app.auxiliary_vision import VisionSetup
from app.chat_model import ChatModel, fork_entry_id
from app.controller import Controller
from app.gateway import Gateway, LocalServer
from app.integration import Completion
from app.pi_runtime import RELEASE_NAME, node_executable, verify_runtime
from app.pi_sessions import SessionState
from app.storage import Store
from app.task_recovery import TaskRecoveryStore
from app.transcripts import preview
from app.umeko_control import UmekoControl


class _BridgeProcess:
    """Thin harness for driving a single real bridge.mjs child process."""

    def __init__(self, release_bridge: Path):
        self.process = subprocess.Popen(
            [node_executable(), str(release_bridge)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            creationflags=0x08000000 if os.name == "nt" else 0,
        )
        self.events: queue.Queue = queue.Queue()
        self.errors: list[str] = []
        self._reader = threading.Thread(
            target=lambda: [self.events.put(json.loads(line)) for line in self.process.stdout if line.startswith("{")],
            daemon=True,
        )
        self._stderr = threading.Thread(
            target=lambda: self.errors.extend(self.process.stderr.readlines()),
            daemon=True,
        )
        self._reader.start()
        self._stderr.start()

    def send(self, payload: dict) -> None:
        self.process.stdin.write(json.dumps(payload) + "\n")
        self.process.stdin.flush()

    def collect_until(self, predicate, timeout: float = 25.0) -> list[dict]:
        collected = []
        while True:
            try:
                event = self.events.get(timeout=timeout)
            except queue.Empty:
                raise AssertionError("Bridge timeout. stderr=" + "".join(self.errors) + f" seen={collected[-5:]}")
            collected.append(event)
            if event.get("type") == "ui_request":
                self.send({"type": "ui_response", "id": event["id"], "value": True})
            if predicate(event):
                return collected

    def command(self, payload: dict, timeout: float = 25.0) -> list[dict]:
        self.send(payload)
        events = self.collect_until(lambda e: e.get("type") == "done", timeout=timeout)
        errors = [e for e in events if e.get("type") == "error"]
        if errors:
            raise AssertionError(f"Bridge emitted error: {errors}")
        return events

    def stop(self) -> None:
        try:
            if self.process.poll() is None:
                self.send({"type": "shutdown"})
                self.process.wait(timeout=10)
        except Exception:
            try:
                self.process.kill()
            except Exception:
                pass
        self._reader.join(timeout=2)
        self._stderr.join(timeout=2)
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            try:
                stream.close()
            except Exception:
                pass


class LiveConcurrentBridgeForkTests(unittest.TestCase):
    """Real dual-process bridge tests: fork while original session is actively mid-tool-call."""

    @classmethod
    def setUpClass(cls):
        verify_runtime(ROOT / "runtime/releases" / RELEASE_NAME, ROOT / "runtime/bridge.mjs")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="umeko-live-fork-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.workspace = self.root / "workspace"
        self.agent = self.root / "agent"
        self.sessions = self.root / "sessions"
        self.data = self.root / "data"
        for folder in (self.workspace, self.agent, self.sessions, self.data):
            folder.mkdir(parents=True, exist_ok=True)
        self.store = Store(self.data)
        self.store.data.update(
            selectedProvider="internal",
            selectedModel="umeko-default",
            providers=[{
                "id": "internal", "name": "Fixture", "api": "internal", "baseUrl": "", "key": "",
                "models": [
                    {"upstream": "default", "alias": "umeko-default"},
                    {"upstream": "alt", "alias": "umeko-alt"},
                ],
            }],
        )
        self.gateway = Gateway(self.store, self)
        self.server = LocalServer(self.gateway, 0, "live-fork-key", private=True)
        self.addCleanup(self.server.close)
        self.response_fn = None
        self.bridge_path = ROOT / "runtime/releases" / RELEASE_NAME / "bridge.mjs"
        self.procs: list[_BridgeProcess] = []

    def tearDown(self):
        for proc in self.procs:
            proc.stop()

    def spawn_bridge(self) -> _BridgeProcess:
        proc = _BridgeProcess(self.bridge_path)
        self.procs.append(proc)
        return proc

    def complete(self, model, messages, tools, max_tokens):
        if self.response_fn is not None:
            return self.response_fn(model, messages, tools, max_tokens)
        return Completion("default reply", input_tokens=10, output_tokens=5)

    def base_payload(self, **extra) -> dict:
        return {
            "gateway": f"http://127.0.0.1:{self.server.port}/",
            "token": "live-fork-key",
            "model": "umeko-default",
            "models": self.gateway.models(),
            "workspace": str(self.workspace),
            "defaultCwd": str(self.workspace),
            "agentDir": str(self.agent),
            "sessionDir": str(self.sessions),
            "dataDir": str(self.data),
            "agent": {},
            **extra,
        }

    def test_concurrent_whole_session_and_message_fork_while_source_mid_tool_call(self):
        # Create a large workspace file so Turn 1's `read` tool creates a real .spills/ archive file.
        big_file = self.workspace / "big.txt"
        big_file.write_text(
            "SPILL_NEEDLE_TURN1\n" + ("alpha beta gamma delta epsilon\n" * 3500),
            encoding="utf-8",
        )
        # Gate file for Turn 2's bash tool: write a marker when running, wait until release file appears.
        started_marker = self.workspace / "tool_started.flag"
        release_marker = self.workspace / "tool_release.flag"
        wait_script = self.workspace / "slow_tool.py"
        wait_script.write_text(
            "import sys, time\n"
            "from pathlib import Path\n"
            "Path(sys.argv[1]).write_text('started', encoding='utf-8')\n"
            "deadline = time.time() + 20\n"
            "while time.time() < deadline and not Path(sys.argv[2]).exists():\n"
            "    time.sleep(0.05)\n"
            "print('SLOW_TOOL_FINISHED')\n",
            encoding="utf-8",
        )

        # Register a tiny custom extension with a deterministic slow tool (cross-platform, no bash dependency).
        ext_dir = self.agent / "extensions"
        ext_dir.mkdir(parents=True, exist_ok=True)
        (ext_dir / "slow-fixture.js").write_text(
            f"""import fs from "node:fs";
export default function(pi) {{
  pi.registerTool({{
    name: "big_fixture",
    label: "Big fixture",
    description: "Returns large text to exercise archive spilling",
    parameters: {{ type: "object", properties: {{}} }},
    async execute() {{
      const payload = "SPILL_NEEDLE_TURN1\\n" + "archived line data 0123456789\\n".repeat(3000);
      return {{ content: [{{ type: "text", text: payload }}] }};
    }},
  }});
  pi.registerTool({{
    name: "slow_gate_tool",
    label: "Slow gate tool",
    description: "Waits for release file",
    parameters: {{ type: "object", properties: {{}} }},
    async execute() {{
      fs.writeFileSync({json.dumps(str(started_marker))}, "started", "utf8");
      const deadline = Date.now() + 20000;
      while (Date.now() < deadline && !fs.existsSync({json.dumps(str(release_marker))})) {{
        await new Promise(r => setTimeout(r, 40));
      }}
      return {{ content: [{{ type: "text", text: "SLOW_TOOL_FINISHED" }}] }};
    }},
  }});
}}
""",
            encoding="utf-8",
        )

        def responder(model, messages, tools, _max_tokens):
            user_texts = [m["content"] for m in messages if m["role"] == "user"]
            last = messages[-1]
            # Turn 1: call big_fixture -> finish Turn 1 cleanly.
            if any("Run Turn 1" in str(t) for t in user_texts) and not any("Run Turn 2" in str(t) for t in user_texts) and not any("Fork follow-up" in str(t) for t in user_texts):
                if last["role"] != "tool":
                    return Completion(tool_calls=[{"id": "call-t1", "name": "big_fixture", "arguments": {}}])
                return Completion("Turn 1 complete", input_tokens=20, output_tokens=5)
            # Turn 2: call slow_gate_tool -> blocks until release_marker exists!
            if any("Run Turn 2" in str(t) for t in user_texts) and not any("Fork follow-up" in str(t) for t in user_texts):
                if last["role"] != "tool":
                    return Completion(tool_calls=[{"id": "call-t2-slow", "name": "slow_gate_tool", "arguments": {}}])
                return Completion("Turn 2 finished cleanly", input_tokens=20, output_tokens=5)
            # Independent prompt on forked session:
            if any("Fork follow-up" in str(t) for t in user_texts):
                return Completion("Independent fork reply on " + model, input_tokens=15, output_tokens=5)
            return Completion("fallback", input_tokens=10, output_tokens=3)

        self.response_fn = responder

        # 1. Start Source Process (Process 1) and finish Turn 1 (creating a real spill file).
        src_proc = self.spawn_bridge()
        turn1_events = src_proc.command(self.base_payload(type="prompt", text="Run Turn 1"))
        turn1_state = next(e for e in turn1_events if e["type"] == "state")
        source_id = turn1_state["session"]["id"]
        source_file = Path(turn1_state["session"]["file"])
        self.assertTrue(source_file.is_file())
        spills_dir = Path(str(source_file) + ".spills")
        self.assertTrue(spills_dir.is_dir(), "Turn 1 big_fixture should have created a spill file")
        turn1_spills = sorted(p.name for p in spills_dir.iterdir() if p.is_file())
        self.assertEqual(len(turn1_spills), 1)
        turn1_user_entry_id = turn1_state["messages"][0]["entryId"]
        self.assertTrue(turn1_user_entry_id)

        # Also plant an active in-flight spill file simulating a live tool that just spilled to disk
        # before its toolResult entry is appended to JSONL.
        live_active_spill = spills_dir / ("sp_" + "b" * 32 + ".txt")
        live_active_spill.write_text("ACTIVE_INFLIGHT_SPILL", encoding="utf-8")

        # 2. Start Turn 2 on Process 1 — it will persist user2 + assistant2(toolUse: slow_gate_tool)
        #    and block inside slow_gate_tool!
        src_proc.send({"type": "prompt", "text": "Run Turn 2"})
        turn2_live_events = src_proc.collect_until(
            lambda e: e.get("type") == "tool" and e.get("name") == "slow_gate_tool" and e.get("state") == "running",
            timeout=20.0,
        )
        # Wait briefly until the tool script writes started_marker (guaranteeing Pi already persisted
        # assistant2 toolUse to source_file and is blocked inside tool execution).
        deadline = threading.Event()
        for _ in range(200):
            if started_marker.exists():
                break
            deadline.wait(0.02)
        self.assertTrue(started_marker.exists(), "slow_gate_tool did not start")

        # Verify source_file currently contains Turn 2's unresolved toolUse without toolResult!
        source_bytes_mid_turn = source_file.read_bytes()
        source_mtime_mid_turn = source_file.stat().st_mtime_ns
        mid_entries = [json.loads(line) for line in source_bytes_mid_turn.decode("utf-8").splitlines() if line.strip()]
        self.assertEqual(mid_entries[-1]["type"], "message")
        self.assertEqual(mid_entries[-1]["message"]["role"], "assistant")
        self.assertEqual(mid_entries[-1]["message"]["stopReason"], "toolUse")

        # Capture Turn 2's persisted user entryId from native_entry emitted during streaming!
        turn2_user_native = next(
            (e for e in turn2_live_events if e.get("type") == "native_entry" and e.get("role") == "user"),
            None,
        )
        self.assertIsNotNone(turn2_user_native, f"Expected native_entry for user during streaming: {turn2_live_events}")
        turn2_user_entry_id = turn2_user_native["entryId"]

        # 3. WHILE Process 1 is actively mid-tool-call, launch Process 2 for a WHOLE-SESSION fork
        #    with a DIFFERENT model ("umeko-alt") to prove selectModel() never mutates source_file!
        fork_whole_proc = self.spawn_bridge()
        whole_events = fork_whole_proc.command(
            self.base_payload(type="fork", targetFile=str(source_file), model="umeko-alt")
        )
        whole_ready = next(e for e in whole_events if e["type"] == "ready")
        whole_state = next(e for e in whole_events if e["type"] == "state")

        # Invariant (c): ready MUST emit brand-new fork_id & fork_file, NEVER source_id or source_file!
        self.assertNotEqual(whole_ready["session"]["id"], source_id)
        self.assertEqual(whole_ready["session"]["id"], whole_state["session"]["id"])
        self.assertNotEqual(Path(whole_ready["session"]["file"]).resolve(), source_file.resolve())

        # Invariant (d): whole-session fork walked back cleanly past unresolved slow_gate_tool to user2!
        # Turn 1 has [user1, assistant(big_fixture toolCall), assistant("Turn 1 complete")], plus user2 ("Run Turn 2").
        # Zero interrupted tool cards in forked messages!
        self.assertEqual([m["role"] for m in whole_state["messages"]], ["user", "assistant", "assistant", "user"])
        self.assertEqual(whole_state["messages"][-2]["text"], "Turn 1 complete")
        self.assertEqual(whole_state["messages"][-1]["text"], "Run Turn 2")
        self.assertFalse(
            any(t.get("state") == "interrupted" for m in whole_state["messages"] for t in m.get("tools", ())),
            whole_state["messages"],
        )
        # Verify forked session copied Turn 1's spill and did NOT copy live_active_spill!
        whole_spills_dir = Path(str(whole_state["session"]["file"]) + ".spills")
        self.assertEqual(sorted(p.name for p in whole_spills_dir.iterdir() if p.is_file()), turn1_spills)

        # 4. ALSO launch Process 3 for a MESSAGE-LEVEL fork at Turn 1's user message while Process 1 is STILL blocked!
        fork_msg_proc = self.spawn_bridge()
        msg_events = fork_msg_proc.command(
            self.base_payload(type="fork", targetFile=str(source_file), entryId=turn1_user_entry_id)
        )
        msg_ready = next(e for e in msg_events if e["type"] == "ready")
        msg_state = next(e for e in msg_events if e["type"] == "state")
        self.assertNotEqual(msg_ready["session"]["id"], source_id)
        self.assertEqual(msg_ready["session"]["id"], msg_state["session"]["id"])
        self.assertEqual(len(msg_state["messages"]), 1)
        self.assertEqual(msg_state["messages"][0]["entryId"], turn1_user_entry_id)
        self.assertEqual(msg_state["messages"][0]["text"], "Run Turn 1")
        self.assertEqual(preview(msg_state["session"]["file"])[0], msg_state["messages"])

        # Invariant (a): source_file exact bytes & mtime MUST be 100% UNCHANGED by BOTH forks!
        self.assertEqual(source_file.read_bytes(), source_bytes_mid_turn)
        self.assertEqual(source_file.stat().st_mtime_ns, source_mtime_mid_turn)

        # Invariant (b): source_file.spills/ MUST still retain BOTH Turn 1 spill AND live_active_spill!
        self.assertTrue(live_active_spill.is_file(), "Active in-flight spill on source was deleted!")
        self.assertEqual(live_active_spill.read_text(encoding="utf-8"), "ACTIVE_INFLIGHT_SPILL")
        for name in turn1_spills:
            self.assertTrue((spills_dir / name).is_file())

        # 5. Send an independent follow-up prompt on Process 2 (forked branch) BEFORE Process 1 even finishes!
        fork_reply_events = fork_whole_proc.command({"type": "prompt", "text": "Fork follow-up"})
        fork_reply_state = next(e for e in fork_reply_events if e["type"] == "state")
        self.assertEqual(fork_reply_state["messages"][-1]["text"], "Independent fork reply on alt")
        self.assertEqual(source_file.read_bytes(), source_bytes_mid_turn)

        # 6. Now release Process 1's blocked tool and verify source session completes Turn 2 cleanly!
        release_marker.write_text("go", encoding="utf-8")
        finish_events = src_proc.collect_until(lambda e: e.get("type") == "done", timeout=20.0)
        self.assertFalse([e for e in finish_events if e.get("type") == "error"], finish_events)
        final_src_state = next(e for e in finish_events if e["type"] == "state")
        self.assertEqual(final_src_state["session"]["id"], source_id)
        self.assertEqual(final_src_state["messages"][-1]["text"], "Turn 2 finished cleanly")
        self.assertIn(turn2_user_entry_id, [m.get("entryId") for m in final_src_state["messages"]])

    def test_warm_runtime_snapshot_fork_preserves_source_file_and_unreferenced_spills(self):
        # Register a fixture tool that produces an archive spill on Turn 1.
        ext_dir = self.agent / "extensions"
        ext_dir.mkdir(parents=True, exist_ok=True)
        (ext_dir / "warm-spill.js").write_text(
            """export default function(pi) {
  pi.registerTool({
    name: "warm_big_tool",
    label: "Warm big tool",
    description: "Returns large text for spill test",
    parameters: { type: "object", properties: {} },
    async execute() {
      return { content: [{ type: "text", text: "WARM_SPILL_MARKER\\n" + "0123456789abcdef\\n".repeat(4000) }] };
    },
  });
}
""",
            encoding="utf-8",
        )

        def responder(model, messages, tools, _max_tokens):
            if messages[-1]["role"] != "tool" and any("Warm Turn 1" in str(m.get("content", "")) for m in messages if m["role"] == "user") and not any("Warm follow-up" in str(m.get("content", "")) for m in messages if m["role"] == "user"):
                return Completion(tool_calls=[{"id": "warm-c1", "name": "warm_big_tool", "arguments": {}}])
            if any("Warm follow-up" in str(m.get("content", "")) for m in messages if m["role"] == "user"):
                return Completion("Warm fork reply on " + model, input_tokens=10, output_tokens=5)
            return Completion("Warm Turn 1 done", input_tokens=10, output_tokens=5)

        self.response_fn = responder

        # 1. Create a persisted session with a spill, then close it cleanly.
        creator = self.spawn_bridge()
        turn1 = creator.command(self.base_payload(type="prompt", text="Warm Turn 1"))
        turn1_state = next(e for e in turn1 if e["type"] == "state")
        source_id = turn1_state["session"]["id"]
        source_file = Path(turn1_state["session"]["file"])
        creator.stop()

        spills_dir = Path(str(source_file) + ".spills")
        self.assertTrue(spills_dir.is_dir())
        turn1_spills = sorted(p.name for p in spills_dir.iterdir() if p.is_file())
        self.assertEqual(len(turn1_spills), 1)
        # Plant an active unreferenced spill on source_file.spills/.
        active_spill = spills_dir / ("sp_" + "c" * 32 + ".txt")
        active_spill.write_text("WARM_ACTIVE_UNREFERENCED", encoding="utf-8")

        # 2. Boot a warm bridge on source_file (type="warm"), wait for warm ready.
        warm_proc = self.spawn_bridge()
        warm_proc.send(self.base_payload(type="warm", sessionFile=str(source_file)))
        warm_events = warm_proc.collect_until(lambda e: e.get("type") == "ready" and e.get("warm") is True, timeout=20.0)
        self.assertTrue(any(e.get("type") == "ready" and e.get("warm") is True for e in warm_events))

        source_bytes_after_warm = source_file.read_bytes()
        source_mtime_after_warm = source_file.stat().st_mtime_ns

        # 3. Execute snapshot fork on the warm runtime (with different model "umeko-alt").
        fork_events = warm_proc.command({"type": "fork", "targetFile": str(source_file), "model": "umeko-alt"})
        fork_state = next(e for e in fork_events if e["type"] == "state")
        self.assertNotEqual(fork_state["session"]["id"], source_id)
        self.assertNotEqual(Path(fork_state["session"]["file"]).resolve(), source_file.resolve())

        # Source file bytes/mtime AND active unreferenced spill MUST NOT be touched or pruned!
        self.assertEqual(source_file.read_bytes(), source_bytes_after_warm)
        self.assertEqual(source_file.stat().st_mtime_ns, source_mtime_after_warm)
        self.assertTrue(active_spill.is_file(), "Warm runtime fork teardown pruned source active spill!")
        self.assertEqual(active_spill.read_text(encoding="utf-8"), "WARM_ACTIVE_UNREFERENCED")

        # Forked session copied only branch spill and works independently on umeko-alt ("alt").
        fork_spills_dir = Path(str(fork_state["session"]["file"]) + ".spills")
        self.assertEqual(sorted(p.name for p in fork_spills_dir.iterdir() if p.is_file()), turn1_spills)
        followup = warm_proc.command({"type": "prompt", "text": "Warm follow-up"})
        followup_state = next(e for e in followup if e["type"] == "state")
        self.assertEqual(followup_state["messages"][-1]["text"], "Warm fork reply on alt")


class LiveForkControllerAndDefenseTests(unittest.TestCase):
    """Controller-level tests: _record_info defense-in-depth, native_entry -> ChatModel, canFork, guards, umeko_control."""

    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="umeko-live-fork-ctrl-")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.store = Store(self.base)
        self.backend = self._make_backend()

    def _make_backend(self):
        backend = Controller.__new__(Controller)
        QObject.__init__(backend)
        backend.store = self.store
        backend._view = SessionState(key="src-key", id="src-1", file=str(self.base / "pi/sessions/src-1.jsonl"), workspace=str(self.base))
        backend._view.process = object()
        backend._view.ready = True
        backend._pool = SimpleNamespace(
            records={"src-key": backend._view},
            write=Mock(),
            find=lambda identifier: next((r for r in backend._pool.records.values() if r.id == identifier), None),
            protected=lambda record: bool(record.busy),
            _clear_body=Mock(),
            retire=Mock(),
            trim=Mock(),
        )
        backend._sessions = [{
            "id": "src-1",
            "title": "Source Chat",
            "file": backend._view.file,
            "workspace": str(self.base),
            "model": "m1",
            "provider": "p1",
        }]
        backend._management_jobs = set()
        backend._session_files = SimpleNamespace(busy=False, pending=set(), deleted=set(), deleteSession=Mock())
        backend._closing = False
        backend._vision_setup = SimpleNamespace(waiting={})
        backend._stream_projection = False
        backend._streaming_timer = SimpleNamespace(isActive=lambda: False, start=Mock(), stop=Mock())
        backend._subagents = SimpleNamespace(process_ready=Mock(), sync=Mock(), handle=Mock())
        backend._side_chat = SimpleNamespace(process_ready=Mock(), process_exit=Mock(), handle=Mock())
        backend._vision_setup = VisionSetup(backend)
        backend._titles = SimpleNamespace(discard_unstarted=Mock(), cancel=Mock(), accept=Mock(), bind=Mock())
        backend._task_recovery = TaskRecoveryStore(self.base)
        backend._chat_model = ChatModel()
        self.addCleanup(backend._chat_model.close)
        # Mirror production Controller.__init__ wiring: ONLY chatChanged connects to _update_chat_model.
        backend.chatChanged.connect(backend._update_chat_model)
        backend._conversation_views = SimpleNamespace(discard=Mock())
        backend._chat_visible = True
        return backend

    def test_native_entry_updates_chat_model_fork_entry_id_while_streaming(self):
        b = self.backend
        view = b._view
        view.phase = "running"
        view.action = "prompt"
        view.messages = [
            {"role": "user", "text": "Current streaming prompt", "timestamp": 1700000001000, "error": False},
            {"role": "assistant", "text": "Streaming partial...", "timestamp": 1700000002000, "error": False},
        ]
        b._update_chat_model()
        # Before native_entry arrives, user row has no forkEntryId yet.
        idx0 = b._chat_model.index(0)
        self.assertEqual(b._chat_model.data(idx0, ChatModel.MessageRole)["forkEntryId"], "")

        # Bridge emits native_entry for the persisted user message while assistant is still streaming.
        b._handle_pi_event(view, {
            "type": "native_entry",
            "entryId": "user-persisted-1",
            "role": "user",
            "timestamp": 1700000001000,
        })
        self.assertEqual(b._chat_model.data(idx0, ChatModel.MessageRole)["forkEntryId"], "user-persisted-1")
        self.assertEqual(fork_entry_id(b._chat_model.message(0)), "user-persisted-1")

        # Streaming delta afterwards must NOT lose user row's forkEntryId!
        b._handle_pi_event(view, {"type": "delta", "text": " more text"})
        b._publish_stream()
        self.assertEqual(b._chat_model.data(idx0, ChatModel.MessageRole)["forkEntryId"], "user-persisted-1")

        # forkAtMessage on the live user message while phase == "running" succeeds!
        b._new_view = Mock(return_value=SessionState(key="fork-key"))
        b._activate = Mock()
        b._command_pi = Mock(return_value=True)
        b.forkAtMessage(view.key, 0, "user-persisted-1")
        b._command_pi.assert_called_once_with("fork", targetFile=view.file, entryId="user-persisted-1")

    def test_record_info_defense_in_depth_protects_live_source_metadata_grants_and_recovery(self):
        b = self.backend
        src = b._view
        src.phase = "running"
        src.action = "prompt"
        b.store.data["sessionMeta"]["src-1"] = {"pinned": True, "dangerousAllowed": True}
        b._task_recovery.record_turn_started(
            "src-1",
            session_key=src.key,
            session_file=src.file,
            workspace=src.workspace,
            provider="p1",
            model="m1",
            title="Source Chat",
            user_prompt="Active task",
        )

        # Create a fork record belonging to the same pool.
        fork_rec = SessionState(key="fork-key", workspace=src.workspace, action="fork", phase="loading")
        fork_rec.fork_source_id = "src-1"
        b._pool.records["fork-key"] = fork_rec

        # Defense check 1: even if a rogue/legacy ready event sent source.id ("src-1"),
        # _record_info MUST ignore it and NEVER bind fork_rec.id or touch source's state!
        b._handle_pi_event(fork_rec, {
            "type": "ready",
            "session": {"id": "src-1", "file": src.file, "title": "Source Chat", "workspace": src.workspace},
        })
        self.assertEqual(fork_rec.id, "")
        self.assertIs(b.store.data["sessionMeta"]["src-1"]["dangerousAllowed"], True)
        self.assertIs(b.store.data["sessionMeta"]["src-1"]["pinned"], True)
        rec_entry = b._task_recovery.get("src-1")
        self.assertIsNotNone(rec_entry)
        self.assertEqual(rec_entry["sessionKey"], src.key)

        # Defense check 2: legitimate fork binds to new ID ("fork-new-1") and finishes cleanly
        # without touching src-1's sessionMeta, dangerousAllowed, _sessions, or task_recovery!
        b._handle_pi_event(fork_rec, {
            "type": "ready",
            "session": {"id": "fork-new-1", "file": str(self.base / "pi/sessions/fork-new-1.jsonl"), "title": "(Fork1) Source Chat", "workspace": src.workspace},
        })
        self.assertEqual(fork_rec.id, "fork-new-1")
        b._handle_pi_event(fork_rec, {"type": "done", "action": "fork"})

        self.assertIs(b.store.data["sessionMeta"]["src-1"]["dangerousAllowed"], True)
        self.assertIs(b.store.data["sessionMeta"]["src-1"]["pinned"], True)
        self.assertNotIn("dangerousAllowed", b.store.data["sessionMeta"].get("fork-new-1", {}))
        self.assertTrue(any(s["id"] == "src-1" for s in b._sessions))
        self.assertTrue(any(s["id"] == "fork-new-1" for s in b._sessions))
        rec_after = b._task_recovery.get("src-1")
        self.assertIsNotNone(rec_after)
        self.assertEqual(rec_after["sessionId"], "src-1")
        self.assertEqual(rec_after["sessionKey"], src.key)

    def test_session_flags_can_fork_and_controller_edge_guards(self):
        b = self.backend
        toasts: list[str] = []
        b.toast.connect(toasts.append)
        b._new_view = Mock(side_effect=lambda *_: SessionState(key="fork-k"))
        b._activate = Mock()
        b._command_pi = Mock(return_value=True)

        # 1. Running session with flushed file -> canFork=True, forkSession() & forkSessionById() work.
        b._view.phase = "running"
        self.assertTrue(b._session_flags("src-1")["busy"])
        self.assertTrue(b._session_flags("src-1")["canFork"])
        b.forkSession()
        b._command_pi.assert_called_once_with("fork", targetFile=b._view.file)

        # 2. Pending first-turn without file -> canFork=False, toast & no fork.
        b._command_pi.reset_mock(); toasts.clear()
        pending_rec = SessionState(key="p-key", id="pending-abc", file="", phase="running")
        b._pool.records["p-key"] = pending_rec
        b._sessions.append({"id": "pending-abc", "title": "Pending", "file": "", "workspace": str(self.base)})
        self.assertFalse(b._session_flags("pending-abc")["canFork"])
        self.assertFalse(b.forkSessionById("pending-abc"))
        self.assertTrue(toasts and "落盘" in toasts[-1])
        b._command_pi.assert_not_called()

        # 3. Deleting / transferring (_session_files.pending) -> canFork=False, toast & no fork.
        toasts.clear()
        b._session_files.pending.add("src-1")
        self.assertFalse(b._session_flags("src-1")["canFork"])
        self.assertFalse(b.forkSessionById("src-1"))
        self.assertTrue(toasts)
        b._session_files.pending.remove("src-1")

        # 4. Active management job -> canFork=False, toast & no fork.
        toasts.clear()
        b._management_jobs.add("src-1")
        self.assertFalse(b._session_flags("src-1")["canFork"])
        self.assertFalse(b.forkSessionById("src-1"))
        self.assertTrue(toasts)
        b._management_jobs.remove("src-1")

        # 5. History-only -> canFork=False, no fork.
        b._sessions.append({"id": "dsh-old1", "backend": "dsh", "title": "Old", "file": ""})
        self.assertFalse(b._session_flags("dsh-old1")["canFork"])
        self.assertFalse(b.forkSessionById("dsh-old1"))

        # 6. External Pi -> canFork=False, clear toast & no fork.
        toasts.clear()
        b._sessions.append({"id": "ext-1", "title": "Ext", "file": str(self.base / "ext.jsonl"), "runtime": "external-pi"})
        self.assertFalse(b._session_flags("ext-1")["canFork"])
        self.assertFalse(b.forkSessionById("ext-1"))
        self.assertTrue(toasts and "外部 Pi" in toasts[-1])

        # 7. Idle session with neither file nor legacy history -> canFork=False, rejected cleanly.
        toasts.clear()
        b._sessions.append({"id": "empty-idle-1", "title": "Empty Idle", "file": "", "workspace": str(self.base)})
        self.assertFalse(b._session_flags("empty-idle-1")["canFork"])
        self.assertFalse(b.forkSessionById("empty-idle-1"))
        self.assertTrue(toasts and "落盘" in toasts[-1])
        b._command_pi.assert_not_called()

        # 8. Legacy idle session["history"] without file -> canFork=True, works when idle.
        b._sessions.append({"id": "legacy-1", "title": "Legacy", "file": "", "workspace": str(self.base), "history": [{"role": "user", "content": "hi"}]})
        self.assertTrue(b._session_flags("legacy-1")["canFork"])
        self.assertTrue(b.forkSessionById("legacy-1"))
        b._command_pi.assert_called_once_with("fork", targetFile="")

        # 9. If _command_pi("fork", ...) fails to start, fork_source_id is cleared on the record.
        b._command_pi.reset_mock()
        b._command_pi.return_value = False
        created = []
        b._new_view = Mock(side_effect=lambda *_: (created.append(SessionState(key="failed-fork")) or created[-1]))
        self.assertFalse(b.forkSessionById("legacy-1"))
        self.assertEqual(created[-1].fork_source_id, "")

    def test_umeko_control_sessions_fork_does_not_queue_when_running(self):
        base = self.base / "ctrl"
        profile, workspace, agent = (base / name for name in ("profile", "workspace", "agent"))
        for folder in (profile, workspace, agent):
            folder.mkdir(parents=True)
        (profile / "settings.json").write_text(json.dumps({
            "workspace": str(workspace), "server": {"keys": []},
            "agent": {"agentDir": str(agent), "outputLimitDefaultVersion": 1},
            "ui": {"language": "zh", "lineSpacing": "standard"},
        }), encoding="utf-8")
        patches = [
            patch.dict(os.environ, {"UMEKO_DATA_DIR": str(profile)}),
            patch("app.controller.Controller.loadNativeIndex", lambda self: None),
            patch("app.provider_plugins.BundledProviders.sync", return_value=[]),
            patch("app.controller.ReasoningDiscovery.sync_active"),
            patch("app.controller.ReasoningDiscovery.refresh"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        ctrl = Controller(ROOT)
        self.addCleanup(ctrl.close)
        source_file = str(profile / "pi/sessions/running-chat.jsonl")
        ctrl._view.id = "running-chat"
        ctrl._view.file = source_file
        ctrl._view.phase = "running"
        ctrl._pool.records[ctrl._view.key] = ctrl._view
        ctrl._sessions = [{
            "id": "running-chat", "title": "Running", "file": source_file,
            "workspace": str(workspace), "model": "", "provider": "",
        }]

        # sessions.fork must NOT be blocked when target session is busy streaming!
        spec = ctrl._umeko_control.operations["sessions.fork"]
        self.assertNotIn("idle", spec)
        self.assertFalse(ctrl._umeko_control._blocked(spec, {"id": "running-chat"}, ctrl._view))

        # Still blocks when target session is under a management job or pending file deletion.
        ctrl._management_jobs.add("running-chat")
        self.assertTrue(ctrl._umeko_control._blocked(spec, {"id": "running-chat"}, ctrl._view))
        ctrl._management_jobs.remove("running-chat")
        ctrl._session_files.pending.add("running-chat")
        self.assertTrue(ctrl._umeko_control._blocked(spec, {"id": "running-chat"}, ctrl._view))
        ctrl._session_files.pending.remove("running-chat")

        # Dispatching sessions.fork while target is running immediately invokes _command_pi("fork", ...).
        with patch.object(ctrl, "_command_pi", return_value=True) as cmd:
            result = ctrl._umeko_control.execute(
                {"operation": "sessions.fork", "arguments": {"id": "running-chat"}},
                caller=ctrl._view,
            )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["status"], "accepted", result)
        cmd.assert_called_once_with("fork", targetFile=source_file)


if __name__ == "__main__":
    unittest.main()
