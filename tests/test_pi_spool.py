"""Exercise bounded Pi output without depending on Windows display power state."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock

from PySide6.QtCore import QCoreApplication, QProcess

from app.pi_output import EVENTS_PER_TICK, OUTPUT_FAILURE, PiOutput
from app.pi_runtime import node_executable
from app.pi_sessions import PiSessionPool, SessionState


class PiSpoolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        temporary = TemporaryDirectory(prefix='umeko-spool-tests-')
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.pool = PiSessionPool()
        self.addCleanup(self.pool.close)
        self.record = SessionState(workspace=str(self.directory))
        self.received = []
        self.pool.event.connect(lambda record, event: self.received.append(event))

    def setup_output(self):
        self.record.process = Mock()
        self.record.process.state.return_value = QProcess.NotRunning
        output = PiOutput(self.record)
        self.pool._spools[self.record.process] = output
        return output

    def test_segments_preserve_partial_lines_and_skip_invalid_events(self):
        output = self.setup_output()
        process = self.record.process
        (output.path/'0').write_bytes(b'{"type":"delta","text":"x"}\n{"type":')
        self.pool._pump_spools()
        self.assertEqual([event['type'] for event in self.received], ['delta'])
        self.assertEqual(output.partial, b'{"type":')
        (output.path/'1').write_bytes(b'"tool"}\nnot-json\nnull\n{"type":"done"}\n')
        self.pool._finished(self.record, process)
        self.pool._pump_spools()
        self.assertFalse((output.path/'0').exists())
        self.assertEqual([event['type'] for event in self.received], ['delta', 'tool', 'done'])
        self.pool._pump_spools()
        self.assertEqual(self.received[-1]['type'], 'exit')
        self.assertFalse(output.path.exists())

    def test_backlog_drains_in_batches_before_exit(self):
        output = self.setup_output()
        (output.path/'0').write_bytes(b'{"type":"delta"}\n' * (EVENTS_PER_TICK + 2))
        self.pool._finished(self.record, self.record.process)
        self.pool._pump_spools()
        self.assertEqual(len(self.received), EVENTS_PER_TICK)
        self.pool._pump_spools()
        self.assertEqual(len(self.received), EVENTS_PER_TICK + 2)
        self.pool._pump_spools()
        self.assertEqual(self.received[-1]['type'], 'exit')
        self.assertFalse(output.path.exists())

    def test_retiring_worker_does_not_remove_replacement_spool(self):
        old_output = self.setup_output()
        old_process = self.record.process
        new_output = self.setup_output()
        self.pool._finished(self.record, old_process)
        self.assertFalse(old_output.path.exists())
        self.assertTrue(new_output.path.is_dir())
        self.assertIs(new_output, self.pool._spools[self.record.process])

    def start_node(self, source):
        script = self.directory/'emit.mjs'
        producer = Path(__file__).resolve().parents[1]/'runtime/desktop-output.mjs'
        script.write_text('import { createDesktopOutput, DESKTOP_OUTPUT_FAILURE } from ' +
                          json.dumps(producer.as_uri()) + ';\n' + source, encoding='utf-8')
        self.pool.start(self.record, node_executable(), script, {'type': 'init'}, spool_events=True)
        process = self.record.process
        return process, self.pool._spools[process].path

    def wait_for_exit(self):
        deadline = time.monotonic() + 10
        while self.record.process is not None and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.01)
        self.assertIsNone(self.record.process)

    def test_worker_flushes_while_qt_is_not_pumping_and_delivers_in_order(self):
        self.start_node('''
const emit = createDesktopOutput(process.env.UMEKO_PI_OUTPUT_DIR);
for (let i = 0; i < 512; i++) {
  emit(JSON.stringify({type:'delta', i, text:'x'.repeat(4096)}) + '\\n');
}
emit('{"type":"done"}\\n');
''')
        output = next(iter(self.pool._spools.values()))
        last = output.path/'2'
        deadline = time.monotonic() + 5
        while (not last.exists() or b'{"type":"done"}\n' not in last.read_bytes()) and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertIn(b'{"type":"done"}\n', last.read_bytes())
        self.assertFalse(self.received)
        self.wait_for_exit()
        self.assertEqual([event['i'] for event in self.received[:-2]], list(range(512)))
        self.assertEqual([event['type'] for event in self.received[-2:]], ['done', 'exit'])
        self.assertFalse(output.path.exists())

    def test_full_output_is_bounded_and_fails_explicitly(self):
        process, spool = self.start_node('''
const emit = createDesktopOutput(process.env.UMEKO_PI_OUTPUT_DIR, 4096, 2);
try {
  for (let i = 0; i < 40; i++) emit(JSON.stringify({type:'delta', text:'x'.repeat(1000)}) + '\\n');
} catch {
  process.exit(DESKTOP_OUTPUT_FAILURE);
}
''')
        # waitForFinished dispatches the QProcess signal, but not the spool timer.
        self.assertTrue(process.waitForFinished(5000))
        self.assertEqual(process.exitCode(), OUTPUT_FAILURE)
        self.assertEqual(sum(path.stat().st_size for path in spool.iterdir()), 8192)
        self.wait_for_exit()
        self.assertIn('暂存', self.received[-1]['message'])
        self.assertFalse(spool.exists())

    def test_removed_executable_cleans_up_its_output_directory(self):
        self.pool.start(self.record, str(self.directory/'missing-node.exe'), self.directory/'emit.mjs',
                        {}, spool_events=True)
        paths = [output.path for output in self.pool._spools.values()]
        self.wait_for_exit()
        self.assertFalse(self.pool._spools)
        self.assertTrue(all(not path.exists() for path in paths))

    def test_multi_megabyte_state_and_done_drain_promptly(self):
        output = self.setup_output()
        # A ~4 MiB state line followed immediately by done should drain in milliseconds,
        # not stall behind 32 KiB chunks across 120+ timer ticks.
        big_state = json.dumps({"type": "state", "payload": "x" * (4 * 1024 * 1024)}).encode("utf-8")
        (output.path / '0').write_bytes(big_state + b'\n{"type":"done","action":"prompt"}\n')
        start = time.monotonic()
        ticks = 0
        while not any(event.get("type") == "done" for event in self.received) and ticks < 10:
            self.pool._pump_spools()
            ticks += 1
        elapsed = time.monotonic() - start
        self.assertEqual([event["type"] for event in self.received], ["state", "done"])
        self.assertLessEqual(ticks, 3, f"expected multi-MB state+done to drain in <=3 ticks, took {ticks}")
        self.assertLess(elapsed, 1.0, f"multi-MB state+done drain took {elapsed:.3f}s")
