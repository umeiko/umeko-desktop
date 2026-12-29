"""Exercise bounded Pi output without depending on Windows display power state."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock

from PySide6.QtCore import QCoreApplication, QEventLoop, QProcess, QTimer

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

    def test_full_read_ending_on_newline_keeps_fast_timer_for_next_event(self):
        output = self.setup_output()
        output.notifies = True
        template = b'{"type":"delta","text":"%s"}\n'
        first = template % (b'x' * (524288 - len(template % b'')))
        second = b'{"type":"next","text":"pending!"}\n'
        self.assertEqual((len(first), len(second)), (524288, 34))
        (output.path/'0').write_bytes(first + second)
        self.pool._spool_timer.start(0)
        self.pool._pump_spools()
        self.assertEqual(len(self.received), 1)
        self.assertLessEqual(self.pool._spool_timer.interval(), 25)
        self.wait_for_event('next')
        self.assertEqual(self.received[1]['text'], 'pending!')
        self.assertEqual(self.pool._spool_timer.interval(), 250)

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
        script.write_text('import { createDesktopOutput, desktopEventWriter, DESKTOP_OUTPUT_FAILURE } from ' +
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

    def wait_for_event(self, kind):
        loop = QEventLoop()
        timeout = QTimer(loop)
        timeout.setSingleShot(True)
        timeout.timeout.connect(loop.quit)
        timeout.start(3000)
        self.pool.event.connect(loop.quit)
        try:
            while not any(event['type'] == kind for event in self.received):
                self.assertTrue(timeout.isActive(), kind)
                loop.exec()
        finally:
            self.pool.event.disconnect(loop.quit)

    def test_idle_wakeup_without_polling_preserves_tool_cancel_and_exit_order(self):
        process, _ = self.start_node('''
import { createInterface } from 'node:readline';
const send = desktopEventWriter();
createInterface({input:process.stdin}).on('line', line => {
  switch (JSON.parse(line).type) {
    case 'init': send({type:'ready'}); break;
    case 'run':
      send({type:'delta',text:'a'});
      send({type:'tool_execution_start'});
      send({type:'tool_execution_end'});
      send({type:'delta',text:'b'});
      break;
    case 'abort':
      send({type:'done',cancelled:true});
      process.exit(0);
  }
});
''')
        self.wait_for_event('ready')
        output = self.pool._spools[process]
        read = output._read = Mock(wraps=output._read)
        loop = QEventLoop()
        QTimer.singleShot(650, loop.quit)
        loop.exec()
        self.assertTrue(output.notifies)
        self.assertGreaterEqual(self.pool._spool_timer.interval(), 200)
        self.assertLessEqual(read.call_count, 4)
        # Bypass pool.write and block fallback for longer than the deadline.
        # Only an unsolicited notification can wake the first token.
        self.pool._spool_timer.start(10000)
        process.write(b'{"type":"run"}\n')
        self.wait_for_event('tool_execution_end')
        self.pool.write(self.record, {'type': 'abort'})
        self.wait_for_exit()
        self.assertEqual([e['type'] for e in self.received], [
            'ready', 'delta', 'tool_execution_start', 'tool_execution_end', 'delta', 'done', 'exit'])
        self.assertEqual([e['text'] for e in self.received if e['type'] == 'delta'], ['a', 'b'])
        self.assertTrue(self.received[-2]['cancelled'])

    def test_binary_diagnostics_do_not_advertise_wake_support(self):
        output = self.setup_output()
        self.record.process.readAllStandardOutput.return_value = b"A\x00B"
        self.pool._spool_signal(self.record.process)
        self.pool._pump_spools()
        self.assertFalse(output.notifies)
        self.assertEqual(self.pool._spool_timer.interval(), 25)

    def test_split_wake_header_is_recognized_only_when_complete(self):
        output = self.setup_output()
        self.record.process.readAllStandardOutput.side_effect = [b"\0umeko-", b"wake-v1\0"]
        self.pool._spool_signal(self.record.process)
        self.assertFalse(output.notifies)
        self.pool._spool_signal(self.record.process)
        self.assertTrue(output.notifies)

    def test_legacy_spool_keeps_fast_polling_and_ignores_stdout(self):
        self.start_node('''
const emit = createDesktopOutput(process.env.UMEKO_PI_OUTPUT_DIR);
console.log(JSON.stringify({type:'untrusted'}));
emit(JSON.stringify({type:'ready'}) + '\\n');
process.stdin.resume();
process.stdin.once('end', () => process.exit(0));
''')
        self.wait_for_event('ready')
        self.assertEqual(self.received, [{'type': 'ready'}])
        self.assertEqual(self.pool._spool_timer.interval(), 25)
        self.record.process.closeWriteChannel()
        self.wait_for_exit()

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

    def test_burst_replays_each_unicode_token_to_all_subscribers_before_abort_and_exit(self):
        seen = []
        self.pool.event.connect(lambda _, event: seen.append(('first', event)))
        self.pool.event.connect(lambda _, event: seen.append(('second', event)))
        tokens = ['头', '👩‍💻', 'e\u0301', '\n', '🙂', '完']
        self.start_node('''
const emit = desktopEventWriter();
for (const text of ''' + json.dumps(tokens) + ''') emit({type:'delta', text});
emit({type:'thinking_delta', text:'h'});
emit({type:'tool', state:'running'});
emit({type:'tool', state:'done'});
for (const text of ['x', 'y', 'z']) emit({type:'delta', text});
emit.flush();
emit({type:'stop_state', state:'cleaning'});
emit({type:'done'}, () => process.exit(0));
''')
        self.wait_for_exit()
        expected = [{'type': 'delta', 'text': text} for text in tokens]
        expected.extend([{'type': 'thinking_delta', 'text': 'h'}, {'type': 'tool', 'state': 'running'},
                         {'type': 'tool', 'state': 'done'}])
        expected.extend({'type': 'delta', 'text': text} for text in 'xyz')
        expected.extend([{'type': 'stop_state', 'state': 'cleaning'}, {'type': 'done'}, {'type': 'exit'}])
        self.assertEqual(seen, [(who, event) for event in expected for who in ('first', 'second')])

    def test_uncaught_worker_error_drains_parent_tail_after_nested_subagent_delta(self):
        self.record.phase, self.record.action = 'running', 'prompt'
        self.start_node('''
const emit = desktopEventWriter();
const send = text => emit({type:'delta', text});
for (const s of 'abc') send(s);
emit({type:'subagent_event', id:'child', event:{type:'delta', text:'nested'}});
for (const s of 'xyz') send(s);
throw new Error('worker fixture failed');
''')
        self.wait_for_exit()
        self.assertEqual(self.received[:-1], [
            {'type': 'delta', 'text': 'a'}, {'type': 'delta', 'text': 'bc'},
            {'type': 'subagent_event', 'id': 'child', 'event': {'type': 'delta', 'text': 'nested'}},
            {'type': 'delta', 'text': 'x'}, {'type': 'delta', 'text': 'yz'}])
        self.assertEqual(self.received[-1]['type'], 'exit')

    def test_desktop_combines_only_when_no_terminal_or_plugin_needs_token_boundaries(self):
        self.record.phase, self.record.action = 'running', 'prompt'
        output = self.setup_output()
        packet = '{"_umekoChunkSizes":[1,1,2],"type":"delta","text":"a🙂bc"}'.encode()
        for terminal, plugin in [(0, None), (1, None), (0, {'mode': 'ask'})]:
            self.received.clear()
            self.record.terminal_clients = terminal
            self.record._plugin_policy = plugin
            output.pending.append(packet)
            self.pool._pump_spools()
            parts = ['a', '🙂', 'bc'] if terminal or plugin else ['a🙂bc']
            self.assertEqual(self.received, [{'type': 'delta', 'text': text} for text in parts])

    def test_switch_during_dispatch_never_routes_stale_tail_to_replacement(self):
        old = self.setup_output()
        previous = self.record.process
        other = SessionState(workspace='other')
        other.process = Mock()
        seen = []

        def switch(owner, event):
            seen.append((owner.key, event['text']))
            if owner is self.record:
                self.pool.touch(other, current=True)
                self.record.process = Mock()

        self.pool.event.connect(switch)
        old.pending.append(b'{"_umekoChunkSizes":[1,1],"type":"delta","text":"ab"}')
        self.pool._pump_spools()
        self.pool._consume(other, other.process, b'{"type":"delta","text":"c"}\n{"type":"delta","text":"d"}\n')
        self.assertEqual(seen, [(self.record.key, 'a'), (other.key, 'c'), (other.key, 'd')])
        self.pool._spools.pop(previous)
        old.close()
        other.process = None

    def test_terminal_attach_mid_tick_preserves_original_tokens_and_read_budget(self):
        self.record.phase, self.record.action = 'running', 'prompt'
        output = self.setup_output()
        self.pool.event.connect(lambda owner, event: setattr(owner, 'terminal_clients', 1))
        output.pending.append(b'{"type":"ready"}')
        output.pending.extend([b'{"_umekoChunkSizes":[1,1],"type":"delta","text":"ab"}'] * (EVENTS_PER_TICK // 2))
        output.pending.append(b'{"type":"message_end"}')
        self.pool._pump_spools()
        self.assertEqual(len(self.received), EVENTS_PER_TICK)
        self.pool._pump_spools()
        self.assertEqual(self.received[1:-1], [{'type': 'delta', 'text': c} for c in 'ab' * (EVENTS_PER_TICK // 2)])
        self.assertEqual(self.received[-1], {'type': 'message_end'})

    def test_two_live_spools_keep_separate_owners_across_view_change(self):
        outputs = [self.setup_output()]
        other = SessionState(workspace='other')
        other.process = Mock()
        outputs.append(PiOutput(other))
        self.pool._spools[other.process] = outputs[1]
        seen = []
        self.pool.event.connect(lambda owner, event: seen.append((owner.key, event['text'])))
        for owner in (self.record, other):
            self.pool.touch(owner, current=True)
            for output, word in zip(outputs, ['ab', 'xy']):
                with (output.path/'0').open('ab') as f:
                    f.write(json.dumps({'_umekoChunkSizes': [1, 1], 'type': 'delta', 'text': word},
                                       separators=(',', ':')).encode() + b'\n')
            # A tick can exhaust its time budget after just one worker.
            # Give each live spool a turn before changing the current view.
            for _ in outputs:
                self.pool._pump_spools()
        for owner, expected in [(self.record, 'abab'), (other, 'xyxy')]:
            self.assertEqual(''.join(text for key, text in seen if key == owner.key), expected)
            self.pool._spools.pop(owner.process).close()
            owner.process = None

    def test_combined_multibyte_text_crosses_segment_and_partial_read_boundaries(self):
        self.record.phase, self.record.action = 'running', 'prompt'
        self.start_node('''
const emit = desktopEventWriter();
for (let i = 0; i < 401; ++i) emit({type:'delta', text:'中🙂'.repeat(500)});
emit({type:'done'});
''')
        self.wait_for_exit()
        self.assertEqual(self.received[-2:], [{'type': 'done'}, {'type': 'exit'}])
        self.assertEqual(len(self.received[:-2]), 51)
        self.assertEqual(''.join(event['text'] for event in self.received[:-2]), '中🙂' * (500 * 401))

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
