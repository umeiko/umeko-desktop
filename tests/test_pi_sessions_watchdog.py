"""Cold worker startup with real child and grandchild processes."""
from contextlib import redirect_stdout
import ctypes
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QBuffer, QCoreApplication, QEventLoop, QIODevice, QObject, QProcess, QTimer, Signal

from app.pi_runtime import node_executable
from app.pi_sessions import PiSessionPool, SessionState
from app.terminal_acp import ACP
from app.terminal_host import TerminalHost
from app.terminal_ipc import frames


WORKER = """
import {appendFileSync, existsSync} from "node:fs";
import {spawn} from "node:child_process";
import {createInterface} from "node:readline";
import {desktopEventWriter} from "OUTPUT_MODULE";
const emit = desktopEventWriter();
const file = new URL("workers", import.meta.url);
const retry = existsSync(file);
let descendant;
for await (const line of createInterface({input: process.stdin})) {
  const input = JSON.parse(line);
  if (input.type === "shutdown") { descendant?.kill(); process.exit(0); }
  if (input.mode === "queued") { emit({type:"notice"}); continue; }
  const ready = input.mode === "healthy" || (retry && input.mode === "recover");
  const child = ready ? null : spawn(process.execPath, ["-e", "setInterval(()=>{}, 60000)"],
    {windowsHide:true, stdio:"ignore"});
  descendant = child;
  appendFileSync(file, JSON.stringify([process.pid, child?.pid, input.text]) + "\\n");
  if (ready) emit({type:"ready"});
  if (input.mode === "closing") console.log("child started");
  if (retry && input.mode === "exit") process.exit(1);
}
"""


def alive(pid):
    if os.name == "nt":
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = ctypes.c_void_p
        handle = kernel.OpenProcess(0x100000, False, pid)
        if not handle:
            if ctypes.get_last_error() != 87:  # ERROR_INVALID_PARAMETER for an expired PID
                raise ctypes.WinError(ctypes.get_last_error())
            return False
        try:
            return kernel.WaitForSingleObject(ctypes.c_void_p(handle), 2000) != 0
        finally:
            kernel.CloseHandle(ctypes.c_void_p(handle))
    deadline = time.monotonic() + 2
    stat = Path(f"/proc/{pid}/stat")
    while True:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        # kill(pid, 0) also succeeds for a dead child awaiting reaping.
        # The parenthesized command name can itself contain ')' or spaces.
        try:
            if stat.read_bytes().rpartition(b") ")[2].startswith(b"Z "):
                return False
        except ProcessLookupError:
            return False  # The child exited after kill(pid, 0) but during the procfs read.
        except (FileNotFoundError, PermissionError):
            pass  # No readable procfs, or the child just disappeared.
        if time.monotonic() >= deadline:
            return True
        time.sleep(0.02)


class WatchdogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.script = Path(temp.name) / "worker.mjs"
        writer = Path(__file__).resolve().parents[1] / "runtime/desktop-output.mjs"
        self.script.write_text(WORKER.replace("OUTPUT_MODULE", writer.as_uri()), encoding="utf-8")
        self.pool = PiSessionPool()
        self.pool.WORKER_READY_TIMEOUT_MS = 1500
        self.addCleanup(self.pool.close)
        self.record = SessionState()
        self.pool.touch(self.record, current=True)
        self.events = []
        self.loop = QEventLoop()
        self.pool.event.connect(self.receive)

    def receive(self, record, event):
        self.events.append(event)
        self.loop.quit()

    def wait(self, ms):
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(self.loop.quit)
        timer.start(ms)
        self.loop.exec()

    def run_worker(self, mode, spool=False):
        self.pool.start(self.record, node_executable(), self.script,
                        {"type": "prompt", "text": "first prompt", "mode": mode},
                        spool_events=spool or mode in ("hang", "exit"))
        if spool:
            self.assertIn(self.record.process, self.pool._spools)
        self.wait(6500)
        self.assertFalse(self.pool._starting)
        rows = [json.loads(line) for line in self.script.with_name("workers").read_text().splitlines()]
        self.assertEqual(len(rows), 1 if mode == "healthy" else 2)
        for pid, child, text in rows:
            self.assertEqual(text, "first prompt")
            if child:
                self.assertFalse(alive(pid))
                self.assertFalse(alive(child))
        if mode in ("healthy", "recover"):
            self.wait(2000)
            self.assertEqual(self.events, [{"type": "ready"}])
            self.assertEqual(self.record.process.state(), QProcess.Running)
            self.assertEqual(self.record.process.processId(), rows[-1][0])
        else:
            self.assertIsNone(self.record.process)
            self.assertTrue(self.record.crashed)
            self.assertEqual([e["type"] for e in self.events], ["exit"])
            self.assertIn("启动", self.events[0]["message"])

    def test_recover(self):
        self.run_worker("recover")

    def test_spool_ready(self):
        self.run_worker("healthy", spool=True)

    def test_spool_recovery(self):
        self.run_worker("recover", spool=True)

    def test_ready_waiting_in_spool_at_deadline(self):
        self.pool._spool_timer.timeout.disconnect(self.pool._pump_spools)
        self.pool.start(self.record, node_executable(), self.script, {"mode": "healthy"}, spool_events=True)
        process = self.record.process
        output = self.pool._spools[process]
        self.assertTrue(process.waitForReadyRead(3000))
        self.assertEqual(output.offset, 0)
        self.assertIn(b'"type":"ready"', (output.path / "0").read_bytes())
        self.assertFalse(self.events)
        self.wait(4000)
        self.assertEqual(self.events, [{"type": "ready"}])
        self.assertNotIn(process, self.pool._starting)
        self.assertIs(self.record.process, process)
        self.assertEqual(process.state(), QProcess.Running)

    def test_ready_appended_behind_queued_output(self):
        self.pool._spool_timer.timeout.disconnect(self.pool._pump_spools)
        self.pool.start(self.record, node_executable(), self.script, {"mode": "queued"}, spool_events=True)
        process = self.record.process
        output = self.pool._spools[process]
        self.assertTrue(process.waitForReadyRead(3000))
        self.assertTrue(output.fill())
        self.assertTrue(output.pending)
        self.pool.write(self.record, {"mode": "healthy"})
        self.assertTrue(process.waitForReadyRead(3000))
        self.wait(4000)
        self.assertEqual(self.events, [{"type": "notice"}, {"type": "ready"}])
        self.assertIs(self.record.process, process)
        self.assertEqual(process.state(), QProcess.Running)

    def test_close_kills_starting_worker_tree(self):
        self.pool.start(self.record, node_executable(), self.script, {"mode": "closing"}, spool_events=True)
        self.assertTrue(self.record.process.waitForReadyRead(3000))
        pid, child, _ = json.loads(self.script.with_name("workers").read_text())
        self.assertTrue(child)
        self.pool.close()
        self.assertFalse(alive(pid))
        self.assertFalse(alive(child))
        self.assertFalse(self.pool._starting)
        self.assertFalse(self.events)

    def test_timeout_twice(self):
        class Controller(QObject):
            jobDone = Signal(object)
            reasoningChanged = Signal()
            changed = Signal()
            modelSelectionChanged = Signal()

        controller = Controller()
        controller._pool = self.pool
        controller.store = SimpleNamespace(directory=self.script.parent)
        host = TerminalHost(controller)
        self.addCleanup(host.server.close)
        peer = QBuffer()
        peer.open(QIODevice.ReadWrite)
        host.peers[peer] = self.record
        host.protocol_peers.add(peer)
        self.run_worker("hang")
        message = self.events[0]["message"]
        self.assertIn("启动超时", message)
        peer.seek(0)
        frame, = frames(peer)
        self.assertEqual(frame["event"], "runtime")
        self.assertEqual(frame["value"]["type"], "exit")
        self.assertEqual(frame["value"]["message"], message)
        adapter = ACP()
        turn = adapter.turns["s"] = {"id": 42}
        with redirect_stdout(io.StringIO()) as reply:
            adapter._runtime("s", frame["value"], turn)
        self.assertEqual(json.loads(reply.getvalue())["error"], {"code": -32603, "message": message})
        self.assertNotIn("s", adapter.turns)

    def test_retry_exits(self):
        self.run_worker("exit")

    def test_ready(self):
        self.run_worker("healthy")

    def test_retire_during_start_does_not_restart_or_kill_replacement(self):
        self.pool.start(self.record, node_executable(), self.script, {"mode": "hang"})
        old = self.record.process
        self.assertTrue(old.waitForStarted(3000))
        self.pool.retire(self.record)
        self.assertNotIn(old, self.pool._starting)
        self.pool.start(self.record, node_executable(), self.script, {"mode": "healthy"})
        self.wait(4000)
        self.wait(2000)
        self.assertEqual(self.events, [{"type": "ready"}])
        self.assertEqual(self.record.process.state(), QProcess.Running)
