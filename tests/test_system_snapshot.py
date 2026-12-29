import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEventLoop, QObject, QProcess, QTimer, Signal

from app import system_snapshot
from app.pi_sessions import SessionState
from app.umeko_control import UmekoControl


REQUEST = {"operation": "system.get", "arguments": {}}
COUNTS = dict.fromkeys(system_snapshot.STATUS_KEYS, 0)
PRIVATE = "conversation-content-must-never-escape"
SYSTEM_KEYS = {
    "umekoVersion", "piVersion", "umekoUptimeMs", "osUptimeMs", "osVersion",
    "instances", "processes", "memory", "cpu",
}
PROCESS_KEYS = {
    "pid", "role", "sessionId", "sessionKind", "busy", "subagentsByStatus", "subagentsLoadedByStatus",
    "subagentsLoadedInMemory", "subagentsMemoryQueryUnavailable", "executableName",
    "workingSetBytes", "privateBytes", "cpuPercentOfMachine", "cpuTimeMs",
}

FAKE_COLLECTOR = """\
import json, sys, time
request = json.load(sys.stdin)
mode = sys.argv[1]
row = dict(request['processes'][0])
row.pop('mcpConfigs')
row.update(executableName='node.exe', workingSetBytes=512, privateBytes=128, cpuPercentOfMachine=0,
           cpuTimeMs=40, subagentsLoadedInMemory=None if row['subagentsLoadedByStatus'] is None else 1,
           subagentsMemoryQueryUnavailable=row['subagentsLoadedByStatus'] is None)
if mode == 'bad':
    print('invalid output')
    sys.exit()
print(json.dumps(dict(umekoVersion='0.0.0', piVersion='1.0', umekoUptimeMs=12000, osUptimeMs=90000,
                      osVersion='Test', instances={'piProcesses':1}, processes=[row], memory={}, cpu={})), flush=True)
if mode == 'exit':
    sys.exit(4)
if mode == 'timeout':
    time.sleep(3)
print(json.dumps({'storage':{'complete':True,'totalBytes':305}}), flush=True)
"""


class FakePool(QObject):
    event = Signal(object, object)

    def __init__(self, record):
        super().__init__()
        self.records = {record.key: record}
        self.retiring = set()
        self._command_host = None
        self.answer = True

    def write(self, record, payload):
        if self.answer:
            QTimer.singleShot(0, lambda: self.event.emit(record, {
                **payload, "counts": {**COUNTS, "completed": 1},
            }))

    @staticmethod
    def protected(record):
        return record.busy


def running_process():
    return SimpleNamespace(processId=lambda: 200, state=lambda: QProcess.Running)


class SystemSnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.fake = self.root / "collector.py"
        self.fake.write_text(FAKE_COLLECTOR, encoding="utf-8")
        self.record = SessionState(id="test-session", process=running_process(), title=PRIVATE)
        self.record.messages = [{"text": PRIVATE}]
        self.record.subagents = {"a": {"status": "completed", "result": PRIVATE}}
        self.record.background_jobs = [{"command": f"sample --secret {PRIVATE}"}]
        self.pool = FakePool(self.record)
        self.control = UmekoControl.__new__(UmekoControl)
        QObject.__init__(self.control)
        self.control.operations = {}
        self.control.b = SimpleNamespace(_pool=self.pool, kernelVersion="1.0",
            _mcp_path=lambda *_: self.root / "mcp.json",
            store=SimpleNamespace(directory=self.root, data={"agent": {}}),
            desktopPlugins=SimpleNamespace(workers={}))

    def call(self, mode, replace_pi=False):
        loop = QEventLoop()
        failsafe = QTimer()
        failsafe.setSingleShot(True)
        failsafe.timeout.connect(loop.quit)
        replies = []
        observed_inputs = []

        def reply(value):
            replies.append(value)
            loop.quit()

        def start(backend, caller, callback, parent):
            command = (sys.executable, [str(self.fake), mode])
            system_snapshot.SnapshotRequest(backend, caller, command, callback, parent).start()

        actual_collect = system_snapshot.collect

        def observe(executable, payload, parent, callback):
            observed_inputs.append(json.loads(payload))
            if replace_pi:
                self.record.process = running_process()

            def finished(value):
                callback(value)
                loop.quit()

            return actual_collect(executable, payload, parent, finished)

        with patch("app.umeko_control.request_snapshot", start), patch.object(system_snapshot, "collect", observe), \
             patch.object(system_snapshot, "QUERY_TIMEOUT_MS", 40), patch.object(system_snapshot, "COLLECTOR_TIMEOUT_MS", 600):
            self.assertIsNone(self.control.execute(REQUEST, self.record, reply=reply))
            failsafe.start(4500)
            loop.exec()
        self.assertTrue(failsafe.isActive(), "collector never completed")
        self.assertEqual(len(observed_inputs), 1)
        self.assertNotIn(PRIVATE, json.dumps(observed_inputs))
        return replies

    def test_dispatch_is_deferred_and_receipt_contains_only_allowed_fields(self):
        result, = self.call("normal")
        self.assertEqual(set(result), SYSTEM_KEYS | {"operation", "ok", "storage"})
        self.assertEqual(set(result["processes"][0]), PROCESS_KEYS)
        self.assertEqual(result["processes"][0]["subagentsLoadedInMemory"], 1)
        self.assertNotIn(PRIVATE, json.dumps(result))
        self.assertTrue(result["ok"])

    def test_nonzero_exit_preserves_partial_result(self):
        result, = self.call("exit")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "采集程序运行失败")
        self.assertIn("memory", result)

    def test_timeout_preserves_partial_result(self):
        result, = self.call("timeout")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "采集超过 30 秒")
        self.assertIn("processes", result)

    def test_invalid_json(self):
        result, = self.call("bad")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "采集程序返回无效数据")

    def test_missing_collector(self):
        with patch.object(system_snapshot, "collector_executable", return_value=self.root / "missing"):
            result = self.control.execute(REQUEST, self.record, reply=self.fail)
        self.assertEqual(result, {"operation": "system.get", "ok": False, "error": "采集程序缺失"})

    def test_sync_entry_and_batch_get_an_error(self):
        direct = self.control.execute(REQUEST, self.record)
        batch = self.control.execute({"operation": "batch", "arguments": {"operations": [REQUEST]}}, self.record)
        for result in (direct, batch["results"][0]):
            self.assertFalse(result["ok"])
            self.assertIn("必须在会话中单独调用", result["error"])

    def test_changed_pi_drops_reply(self):
        self.assertEqual(self.call("normal", replace_pi=True), [])

    def test_pi_query_timeout_preserves_the_other_fields(self):
        self.pool.answer = False
        result, = self.call("normal")
        self.assertTrue(result["ok"])
        self.assertIsNone(result["processes"][0]["subagentsLoadedInMemory"])
        self.assertTrue(result["processes"][0]["subagentsMemoryQueryUnavailable"])

    def test_help_lists_the_local_operation_and_its_fields(self):
        docs = Path(__file__).resolve().parents[1] / "runtime/umeko-docs"
        for name in ("operations.md", "control.md"):
            doc = (docs / name).read_text(encoding="utf-8")
            for field in SYSTEM_KEYS | PROCESS_KEYS | {"system.get", "outsideDataDirectory", "limitReached"}:
                self.assertIn(field, doc, name)
        listed = self.control.execute({"operation": "operations.list"}, self.record)
        self.assertIn("system.get", listed["reads"])
