"""Cold worker startup with real child and grandchild processes."""
import ctypes
import json
import os
import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEventLoop, QProcess, QTimer

from app.pi_runtime import node_executable
from app.pi_sessions import PiSessionPool, SessionState


WORKER = """
import {appendFileSync, existsSync} from "node:fs";
import {spawn} from "node:child_process";
import {createInterface} from "node:readline";
const file = new URL("workers", import.meta.url);
const retry = existsSync(file);
let descendant;
for await (const line of createInterface({input: process.stdin})) {
  const input = JSON.parse(line);
  if (input.type === "shutdown") { descendant?.kill(); process.exit(0); }
  const ready = input.mode === "healthy" || (retry && input.mode === "recover");
  const child = ready ? null : spawn(process.execPath, ["-e", "setInterval(()=>{}, 60000)"],
    {windowsHide:true, stdio:"ignore"});
  descendant = child;
  appendFileSync(file, JSON.stringify([process.pid, child?.pid, input.text]) + "\\n");
  if (ready) console.log(JSON.stringify({type:"ready"}));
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
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class WatchdogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.script = Path(temp.name) / "worker.mjs"
        self.script.write_text(WORKER, encoding="utf-8")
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

    def run_worker(self, mode):
        self.pool.start(self.record, node_executable(), self.script,
                        {"type": "prompt", "text": "first prompt", "mode": mode},
                        spool_events=mode in ("hang", "exit"))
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

    def test_timeout_twice(self):
        self.run_worker("hang")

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
