"""Exercise actual Node workers with isolated app, agent and session directories."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEventLoop, QProcess, QTimer

from app.controller_runtime import PiControllerMixin
from app.pi_runtime import RELEASE_NAME, node_executable
from app.pi_sessions import PiSessionPool, SessionState


class StandbyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])
        cls.bridge = Path(__file__).resolve().parents[1] / "runtime/releases" / RELEASE_NAME / "bridge.mjs"
        cls.node = node_executable()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.pool = PiSessionPool()
        self.addCleanup(self.pool.close)
        self.events = []
        self.loop = QEventLoop()
        self.pool.event.connect(self.receive)
        self.draft = SessionState(workspace=str(self.root), draft="unsent")
        self.pool.touch(self.draft, current=True)
        self.controller = SimpleNamespace(
            _pool=self.pool, _view=self.draft, _closing=False, _kernel_busy=False,
            _release=self.bridge.parent, _pending_kernel_candidate=None,
            _session_files=SimpleNamespace(pending=set(), deleted=set()),
            desktopPlugins=SimpleNamespace(checkpoint_locked=lambda _: False),
            store=SimpleNamespace(directory=self.root, data={"agent": {}, "sessionMeta": {}}),
            _cancel_pi_warmup=Mock(),
        )

    def receive(self, owner, event):
        self.events.append((owner, event))
        if event["type"] in ("ready", "error", "exit"):
            self.loop.quit()

    def warm(self):
        PiControllerMixin._warm_active_pi(self.controller)
        return self.pool._standby

    def start(self, record, *, agent=None, bridge=None, spool=True):
        payload = dict(type="inspect", workspace=str(self.root), dataDir=str(self.root),
                       agentDir=str(self.root / "agent"), sessionDir=str(self.root / "sessions"),
                       agent=agent or {}, model="fixture", models=[{"id": "fixture"}],
                       gateway="http://127.0.0.1:1/", token="fixture", sessionSkills={}, piCapabilities={})
        self.pool.start(record, self.node, bridge or self.bridge, payload, spool_events=spool)

    def ready(self, record, *, cached=()):
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(self.loop.quit)
        timer.start(30000)
        self.loop.exec()
        self.assertTrue(self.events)
        # Previously warmed sessions can still deliver their own state/done.
        self.assertTrue(all(owner is record or any(owner is prior for prior in cached)
                            for owner, _ in self.events))
        # Multiple events can drain in the same spool tick.
        event = next(event for owner, event in self.events
                     if owner is record and event["type"] in ("ready", "error", "exit"))
        self.assertEqual(event["type"], "ready", event.get("message"))
        return event["startupMetrics"]

    def test_blank_is_global_unbound_and_transfers_its_empty_spool_once(self):
        with patch.dict(os.environ, {"EXAMPLE_API_KEY": "private", "PI_SESSION_ID": "old",
                                     "SHELL_TOKEN": "private", "NODE_OPTIONS": "invalid", "NODE_PATH": "old"}):
            blank = self.warm()
            self.assertIs(self.warm(), blank)
            other = PiSessionPool()
            self.addCleanup(other.close)
            other.warm_blank(self.node, self.bridge, {}, self.root, spool_events=True)
            self.assertIsNone(other._standby)
            self.assertTrue(blank.process.waitForStarted(5000))
            self.assertIsNone(self.draft.process)
            self.assertIsNone(blank.output.record)
            self.assertFalse(self.pool._spools)
            self.assertFalse(blank.output.fill())
            self.assertEqual(blank.process.bytesToWrite(), 0)
            env = blank.process.processEnvironment()
            for name in ("EXAMPLE_API_KEY", "PI_SESSION_ID", "SHELL_TOKEN", "NODE_OPTIONS",
                         "NODE_PATH", "UMEKO_COMMAND_HOST_AUTH"):
                self.assertFalse(env.contains(name))
            self.assertEqual(Path(env.value("NODE_COMPILE_CACHE")), self.root / "cache/node-compile" / RELEASE_NAME)
            actual = SessionState()
            self.pool.touch(actual, current=True)
            self.start(actual)
        self.assertIsNone(self.pool._standby)
        self.assertIs(actual.process, blank.process)
        self.assertIs(self.pool._spools[actual.process], blank.output)
        self.assertIs(blank.output.record, actual)
        self.assertTrue(self.ready(actual)["standbyReused"])
        self.assertTrue(blank.output.notifies)
        self.pool.retire(actual)
        self.pool.close()
        self.assertFalse(blank.output.path.exists())
        self.assertEqual(blank.process.state(), QProcess.NotRunning)

    def assert_cold_fallback(self, blank):
        self.assertFalse(self.ready(self.draft)["standbyReused"])
        self.assertIsNot(self.draft.process, blank.process)
        self.assertFalse(self.draft.crashed)
        self.assertFalse(any(e["type"] in ("delta", "exit", "error", "standbyActivated")
                             for _, e in self.events))
        if blank.output:
            self.assertFalse(blank.output.path.exists())

    def test_spool_write_in_claim_gap(self):
        blank = self.warm()
        self.assertTrue(blank.process.waitForStarted(5000))
        fill = blank.output.fill

        def race():
            self.assertFalse(fill())
            (blank.output.path / "0").write_bytes(b'{"type":"delta","text":"PRE_BIND"}\n')
            return False

        with patch.object(blank.output, "fill", race):
            self.start(self.draft)
        self.assert_cold_fallback(blank)

    def start_worker(self, source, spool):
        bridge = self.root / "worker.mjs"
        bridge.write_text('import {createInterface} from "node:readline";\n'
                          'if (process.argv.includes("--standby")) {\n' + source +
                          '\n} else { await import("' + self.bridge.as_uri() + '"); }\n', encoding="utf-8")
        self.pool.warm_blank(self.node, bridge, {}, self.root, spool_events=spool)
        blank = self.pool._standby
        self.start(self.draft, bridge=bridge, spool=spool)
        return blank

    def test_stdout_before_init_is_quarantined(self):
        blank = self.start_worker('console.log(JSON.stringify({type:"delta", text:"PRE_FRAME"}));'
                                  'process.stdin.resume();', False)
        self.assert_cold_fallback(blank)

    def test_exit_after_claim_frame_cleans_spool(self):
        blank = self.start_worker('createInterface({input:process.stdin}).once("line",()=>process.exit(9));', True)
        self.assert_cold_fallback(blank)

    def test_wrong_token_cannot_activate(self):
        blank = self.start_worker('createInterface({input:process.stdin}).once("line",()=>'
                                  'console.log(JSON.stringify({type:"standbyActivated",claimToken:"wrong"})));', False)
        self.assert_cold_fallback(blank)

    def test_stdout_activation_is_private(self):
        self.pool.warm_blank(self.node, self.bridge, {}, self.root)
        self.start(self.draft, spool=False)
        self.assertTrue(self.ready(self.draft)["standbyReused"])
        self.assertNotIn("standbyActivated", [e["type"] for _, e in self.events])

    def test_draft_shares_three_idle_slots_and_cached_switch_releases_blank(self):
        cached = []
        for _ in range(3):
            record = SessionState()
            self.pool.touch(record, current=True)
            self.events.clear()
            self.start(record)
            self.ready(record, cached=cached)
            record.ready = True
            cached.append(record)
        self.pool.touch(self.draft, current=True)
        self.assertIsNone(self.warm())
        self.assertTrue(all(record.process.state() == QProcess.Running for record in cached))
        evicted = cached.pop()
        process = evicted.process
        self.pool.retire(evicted)
        process.waitForFinished(5000)
        blank = self.warm()
        self.assertTrue(blank.process.waitForStarted(5000))
        self.controller._view = cached[0]
        self.pool.touch(cached[0], current=True)
        self.warm()
        blank.process.waitForFinished(5000)
        self.assertIsNone(self.pool._standby)
        self.assertFalse(blank.output.path.exists())
        self.assertTrue(all(record.ready for record in cached))

    def test_existing_file_discards_standby_before_warmup_is_deferred(self):
        blank = self.warm()
        self.assertTrue(blank.process.waitForStarted(5000))
        self.controller._view = SessionState(file="saved.jsonl")
        self.controller._kernel_busy = True
        self.warm()
        blank.process.waitForFinished(5000)
        self.assertIsNone(self.pool._standby)
        self.assertFalse(blank.output.path.exists())

    def test_retire_during_activation_does_not_restart_worker(self):
        blank = self.start_worker('process.stdin.resume();', True)
        self.assertTrue(blank.process.waitForStarted(5000))
        self.pool.retire(self.draft)
        blank.process.waitForFinished(5000)
        self.assertIsNone(self.draft.process)
        self.assertFalse(self.draft.crashed)
        self.assertFalse(blank.output.path.exists())
        self.assertFalse(self.pool._activations)
        self.assertFalse(self.events)

    def test_verification_closing_external_and_custom_cwd_skip_warmup(self):
        self.controller._pending_kernel_candidate = self.root
        self.assertIsNone(self.warm())
        self.controller._pending_kernel_candidate = None
        self.controller._closing = True
        self.assertIsNone(self.warm())
        self.controller._closing = False
        self.draft.external_pi = True
        self.assertIsNone(self.warm())
        self.draft.external_pi = False
        self.controller.store.data["agent"]["automaticWorktrees"] = True
        self.assertIsNone(self.warm())

    def test_incompatible_launch_never_receives_the_standby(self):
        for name, options in [
            ("npm", {"agent": {"npmRegistry": "https://registry.npmjs.org"}}),
            ("cwd", {"agent": {"automaticWorktrees": True}}),
            ("external", {}), ("kernel", {"bridge": self.root / "other.mjs"}),
            ("stdout", {"spool": False}),
        ]:
            with self.subTest(name=name):
                blank = self.warm()
                self.assertTrue(blank.process.waitForStarted(5000))
                record = SessionState(external_pi=name == "external")
                self.start(record, **options)
                self.assertIsNot(record.process, blank.process)
                if name == "cwd":
                    self.assertEqual(Path(record.process.workingDirectory()), self.root)
                if name == "external":
                    self.assertFalse(record.process.processEnvironment().contains("NODE_COMPILE_CACHE"))
                if self.pool._standby:
                    blank.process.waitForFinished(5000)
                self.assertIsNone(self.pool._standby)
                self.assertFalse(blank.output.path.exists())
                self.pool.retire(record)

    def test_crash_falls_back_silently_even_with_unwritable_cache(self):
        (self.root / "cache").write_text("not a directory")
        blank = self.warm()
        self.assertTrue(blank.process.waitForStarted(5000))
        blank.process.kill()
        blank.process.waitForFinished(5000)
        self.assertIsNone(self.pool._standby)
        self.assertFalse(self.events)
        self.start(self.draft)
        self.assertFalse(self.ready(self.draft)["standbyReused"])

    def test_unexpected_spool_data_is_never_delivered_to_a_new_record(self):
        blank = self.warm()
        self.assertTrue(blank.process.waitForStarted(5000))
        (blank.output.path / "0").write_bytes(b'{"type":"unexpected"}\n')
        self.start(self.draft)
        self.assertIsNot(self.draft.process, blank.process)
        self.assertFalse(self.ready(self.draft)["standbyReused"])
        self.assertNotIn("unexpected", [event["type"] for _, event in self.events])

    @unittest.skipUnless(os.name == "nt", "Windows Job Objects")
    def test_blank_dies_with_its_managed_job(self):
        from app import windows_job
        job = windows_job.DedicatedJob()
        self.addCleanup(job.close)
        with patch.object(windows_job, "_managed_job", job._handle):
            blank = self.warm()
            self.assertTrue(blank.process.waitForStarted(5000))
            job.close()
            self.assertTrue(blank.process.waitForFinished(5000))
        self.assertIsNone(self.pool._standby)
        self.assertFalse(self.events)

    def test_idle_timeout_stop_invalidation_and_close_clean_up_without_events(self):
        self.pool.STANDBY_TIMEOUT_MS = 100
        blank = self.warm()
        blank.process.finished.connect(self.loop.quit)
        guard = QTimer()
        guard.setSingleShot(True)
        guard.timeout.connect(self.loop.quit)
        guard.start(5000)
        self.loop.exec()
        self.assertIsNone(self.pool._standby)
        self.assertFalse(blank.output.path.exists())
        self.pool.STANDBY_TIMEOUT_MS = PiSessionPool.STANDBY_TIMEOUT_MS
        for stop in (lambda: PiControllerMixin._stop(self.controller), self.pool.invalidate, self.pool.close):
            blank = self.warm()
            self.assertTrue(blank.process.waitForStarted(5000))
            stop()
            if self.pool._standby:
                blank.process.waitForFinished(5000)
            self.assertEqual(blank.process.state(), QProcess.NotRunning)
            self.assertIsNone(self.pool._standby)
            self.assertFalse(blank.output.path.exists())
            self.assertFalse(self.events)
