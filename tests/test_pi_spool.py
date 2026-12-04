"""Exercise the file-spool stdout path that keeps the Pi worker from blocking."""
import json
import os
import tempfile
import time
import unittest
from unittest.mock import Mock

from PySide6.QtCore import QCoreApplication

from app.pi_sessions import PiSessionPool, SessionState


def _write_spool(data):
    descriptor, path = tempfile.mkstemp(prefix="umeko-test-", suffix=".log")
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)
    return path


def _append(path, data):
    with open(path, "ab") as handle:
        handle.write(data)


class PiSpoolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_spool_reader_dispatches_events_and_preserves_partial_lines(self):
        pool = PiSessionPool()
        received = []
        pool.event.connect(lambda record, event: received.append(event))
        record = SessionState(process=Mock())
        pool.touch(record, current=True)
        record.spool_path = _write_spool(b'{"type":"delta","text":"hi"}\n{"type":"tool",')

        pool._read_spool(record)
        self.assertEqual([event["type"] for event in received], ["delta"])
        self.assertEqual(record.buffer, b'{"type":"tool",')

        _append(record.spool_path, b'"name":"bash"}\n{"type":"notice","message":"ok"}\n')
        pool._read_spool(record)
        self.assertEqual([event["type"] for event in received], ["delta", "tool", "notice"])
        self.assertEqual(record.buffer, b"")

    def test_spool_reader_skips_invalid_lines_without_losing_valid_ones(self):
        pool = PiSessionPool()
        received = []
        pool.event.connect(lambda record, event: received.append(event["type"]))
        record = SessionState(process=Mock())
        pool.touch(record, current=True)
        record.spool_path = _write_spool(b"not-json\n{\"type\":\"delta\",\"text\":\"ok\"}\n")

        pool._read_spool(record)
        self.assertEqual(received, ["delta"])

    def test_finished_drains_tail_and_removes_spool(self):
        pool = PiSessionPool()
        received = []
        pool.event.connect(lambda record, event: received.append(event.get("type")))
        process = Mock()
        record = SessionState(process=process)
        pool.touch(record, current=True)
        spool = record.spool_path = _write_spool(b'{"type":"delta","text":"tail"}\n')
        pool._spools[process] = spool

        pool._finished(record, process)

        self.assertIn("delta", received)
        self.assertIn("exit", received)
        self.assertIsNone(record.process)
        self.assertFalse(os.path.exists(spool))

    def test_real_node_event_reaches_the_spool_pump(self):
        from app.pi_runtime import node_executable

        script = os.path.join(tempfile.mkdtemp(), "emit.mjs")
        with open(script, "w", encoding="utf-8") as handle:
            handle.write('console.log(JSON.stringify({type:"delta",text:"spooled"}));\n')

        pool = PiSessionPool()
        received = []
        pool.event.connect(lambda record, event: received.append(event.get("type")))
        record = SessionState(workspace=os.getcwd())
        pool.touch(record, current=True)
        pool.start(record, node_executable(), script, {"type": "init"})
        deadline = time.monotonic() + 10
        while record.process is not None and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.02)
        self.assertEqual(received.count("delta"), 1)
        self.assertFalse(record.spool_path)
