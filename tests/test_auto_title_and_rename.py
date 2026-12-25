"""Comprehensive tests for Issue #540: reliable auto-title queueing/backfill and running-session manual rename."""
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEventLoop, QObject, QTimer, Signal
from PySide6.QtTest import QSignalSpy, QTest

from app import conversation_titles as titles
from app import native_core
from app.controller import Controller
from app.controller_runtime import PiControllerMixin
from app.desktop_preferences import DEFAULTS, normalize, validate_patch
from app.pi_sessions import SessionState
from app.storage import Store

ROOT = Path(__file__).resolve().parents[1]
APP = QCoreApplication.instance() or QCoreApplication([])


class MiniDesktop(QObject):
    chatChanged = Signal()
    _index_record = PiControllerMixin._index_record

    def __init__(self, *, language='zh', auto_title_enabled=True):
        super().__init__()
        self.language = language
        self._sessions = []
        self.sent = []
        self.saved_sessions = 0
        self.store = SimpleNamespace(
            data={'desktop': {'autoTitleEnabled': auto_title_enabled}, 'sessionMeta': {}},
            save=Mock(),
        )
        self.gateway = SimpleNamespace()
        self._records = {}
        self._pool = SimpleNamespace(
            records=self._records,
            find=lambda sid: next((r for r in self._records.values() if r.id == sid), None),
        )

    def register(self, record):
        self._records[record.key] = record
        return record

    def _write_pi(self, payload, record):
        self.sent.append((payload, record))

    def _save_session(self):
        self.saved_sessions += 1


class AutoTitleAndRenameTests(unittest.TestCase):
    def setUp(self):
        bundles = patch('app.provider_plugins.BundledProviders.sync', return_value=[])
        bundles.start()
        self.addCleanup(bundles.stop)
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        roots = patch('app.platform_support._conversation_workspace_roots', return_value=[Path(root.name)])
        roots.start()
        self.addCleanup(roots.stop)

    def _configure_provider(self, controller):
        controller.store.data['providers'] = [{
            'id': 'fixture',
            'name': 'Fixture',
            'api': 'openai',
            'baseUrl': 'http://127.0.0.1:18181/v1',
            'key': '',
            'models': [{'upstream': 'm1', 'alias': 'chat'}],
        }]
        controller.store.data['selectedProvider'] = 'fixture'
        controller.store.data['selectedModel'] = 'chat'

    def test_auto_title_decoupled_from_composer_suggestions_and_configurable(self):
        self.assertTrue(DEFAULTS['autoTitleEnabled'])
        self.assertTrue(normalize({'composerSuggestions': False})['autoTitleEnabled'])
        self.assertFalse(normalize(validate_patch({'autoTitleEnabled': False}))['autoTitleEnabled'])
        with self.assertRaises(ValueError):
            validate_patch({'autoTitleEnabled': 'false'})

        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'UMEKO_DATA_DIR': temp}):
            # Existing profile with composerSuggestions=False must still default autoTitleEnabled=True.
            path = Path(temp) / 'settings.json'
            path.write_text(json.dumps({'desktop': {'composerSuggestions': False}}), encoding='utf-8')
            controller = Controller(ROOT)
            try:
                self._configure_provider(controller)
                self.assertFalse(controller.desktopSettings['composerSuggestions'])
                self.assertTrue(controller.desktopSettings['autoTitleEnabled'])

                record = controller._view
                record.draft = 'Debug the worker pool deadlock in staging'
                with patch.object(controller, '_command_pi', return_value=True) as cmd:
                    self.assertTrue(controller.send(record.draft))
                self.assertIn('titleKey', cmd.call_args.kwargs)
                self.assertIn(record.key, controller._titles.jobs)

                # Disabling autoTitleEnabled via desktop.configure cancels in-flight jobs and suppresses new ones.
                res = controller._umeko_control.execute({
                    'operation': 'desktop.configure',
                    'arguments': {'config': {'autoTitleEnabled': False}},
                })
                self.assertTrue(res['ok'], res)
                self.assertFalse(controller.desktopSettings['autoTitleEnabled'])
                self.assertFalse(controller._titles.jobs)

                second = controller._new_view(record.workspace)
                controller._activate(second)
                second.draft = 'Should not trigger auto-title when disabled'
                with patch.object(controller, '_command_pi', return_value=True) as cmd2:
                    self.assertTrue(controller.send(second.draft))
                self.assertNotIn('titleKey', cmd2.call_args.kwargs)
                self.assertNotIn(second.key, controller._titles.jobs)
            finally:
                controller.close()

    def test_four_concurrent_sessions_use_fifo_queue_and_all_summarize(self):
        desktop = MiniDesktop()
        manager = titles.ConversationTitles(desktop)
        try:
            active_now = 0
            peak_active = 0
            started_order = []
            lock = threading.Lock()
            release_first_wave = threading.Event()
            first_wave_ready = threading.Event()

            def fake_events(model, messages, **kwargs):
                nonlocal active_now, peak_active
                user_text = json.loads(messages[1]['content'])['text']
                with lock:
                    started_order.append(user_text)
                    active_now += 1
                    peak_active = max(peak_active, active_now)
                    if len(started_order) >= titles.MAX_CONCURRENCY:
                        first_wave_ready.set()
                try:
                    if user_text in ('Topic 0', 'Topic 1'):
                        release_first_wave.wait(5.0)
                    else:
                        time.sleep(0.02)
                    return [user_text]
                finally:
                    with lock:
                        active_now -= 1

            desktop.gateway.events = fake_events
            desktop.gateway._completion = lambda ev: SimpleNamespace(text='Summary ' + ev[0], tool_calls=[])

            records = []
            for idx in range(4):
                rec = desktop.register(SessionState(
                    id=f'sess-{idx}',
                    title=f'Topic {idx}',
                    provider='own',
                    model='chat',
                    phase='running',
                    process=object(),
                ))
                records.append(rec)
                manager.start(rec, f'Topic {idx}')
                manager.bind(rec, f'sess-{idx}.jsonl')
                manager.dispatched.emit(rec.id, 'own', 'chat')

            APP.processEvents()
            self.assertTrue(first_wave_ready.wait(5.0))
            # Sessions 2 & 3 are queued via FIFO, NOT dropped!
            self.assertEqual(len(manager.jobs), 4)
            self.assertEqual(len(manager._queue), 2)
            # Even if a fast turn finishes while its title job is waiting in FIFO queue, discard_unstarted keeps it.
            manager.discard_unstarted(records[2])
            manager.discard_unstarted(records[3])
            self.assertIn(records[2].key, manager.jobs)
            self.assertIn(records[3].key, manager.jobs)

            release_first_wave.set()
            deadline = time.monotonic() + 5.0
            while len(desktop.sent) < 4 and time.monotonic() < deadline:
                QTest.qWait(15)

            self.assertEqual(len(desktop.sent), 4)
            self.assertLessEqual(peak_active, titles.MAX_CONCURRENCY)
            self.assertEqual(started_order[:2], ['Topic 0', 'Topic 1'])
            self.assertEqual(started_order[2:], ['Topic 2', 'Topic 3'])
            sent_by_id = {payload['id']: payload['title'] for payload, _ in desktop.sent}
            for idx, rec in enumerate(records):
                self.assertEqual(sent_by_id[rec.id], f'Summary Topic {idx}')
                payload = next(p for p, _ in desktop.sent if p['id'] == rec.id)
                manager.accept(rec, payload)
                self.assertEqual(rec.title, f'Summary Topic {idx}')
                self.assertTrue(desktop.store.data['sessionMeta'][rec.id]['titleAutoDone'])
        finally:
            manager.close()

    def test_cold_startup_and_slow_provider_beyond_15s_succeed(self):
        desktop = MiniDesktop()
        manager = titles.ConversationTitles(desktop)
        real_monotonic = time.monotonic
        try:
            clock = [100.0]

            def fake_monotonic():
                return clock[0]

            with patch.object(titles.time, 'monotonic', side_effect=fake_monotonic), patch.object(titles, 'QTimer'):
                rec = desktop.register(SessionState(
                    id='pending-cold',
                    title='Cold start prompt',
                    provider='own',
                    model='chat',
                    phase='running',
                    process=object(),
                ))
                manager.start(rec, 'Cold start prompt')
                # Simulate 25s cold Pi startup before gateway dispatches and 30s before bind() arrives.
                clock[0] = 125.0
                manager._dispatched('cold-uuid', 'own', 'chat')
                self.assertIn('cold-uuid', manager.pending_dispatch)

                captured_deadlines = []

                def slow_events(model, messages, **kwargs):
                    # Verify the HTTP timeout starts fresh (45s) AFTER cold startup!
                    captured_deadlines.append(manager.jobs[rec.key].deadline - clock[0])
                    # Simulate a 25s slow provider response (> old 15s limit, < new 45s limit).
                    clock[0] += 25.0
                    return ['ok']

                desktop.gateway.events = slow_events
                desktop.gateway._completion = lambda ev: SimpleNamespace(text='Cold Start Summary', tool_calls=[])

                clock[0] = 130.0
                rec.id = 'cold-uuid'
                manager.bind(rec, 'cold.jsonl')

                deadline = real_monotonic() + 5.0
                while not desktop.sent and real_monotonic() < deadline:
                    QTest.qWait(15)

                self.assertEqual(len(desktop.sent), 1)
                self.assertEqual(desktop.sent[0][0]['title'], 'Cold Start Summary')
                self.assertGreaterEqual(captured_deadlines[0], titles.TIMEOUT - 1)
        finally:
            manager.close()

    def test_backfill_on_attachment_only_first_turn_then_substantive_second_turn(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'UMEKO_DATA_DIR': temp}):
            controller = Controller(ROOT)
            try:
                self._configure_provider(controller)
                record = controller._view
                record.attachments = [{'kind': 'file', 'name': 'crash_screenshot.png', 'path': '/tmp/crash_screenshot.png'}]
                record.draft = ''
                with patch.object(controller, '_command_pi', return_value=True) as cmd1:
                    self.assertTrue(controller.send(''))
                # Turn 1 had no text -> no title job armed, fallback title recorded.
                self.assertNotIn('titleKey', cmd1.call_args.kwargs)
                self.assertNotIn(record.key, controller._titles.jobs)
                self.assertEqual(record.title, 'crash_screenshot.png')
                # Promote pending id to real UUID and complete turn 1.
                controller._handle_pi_event(record, {
                    'type': 'session',
                    'session': {'id': 'uuid-attach-1', 'file': 'attach.jsonl', 'title': 'crash_screenshot.png', 'workspace': ''},
                })
                record.phase = 'idle'
                self.assertEqual(controller.store.data['sessionMeta']['uuid-attach-1']['titleFallback'], 'crash_screenshot.png')

                # Turn 2: substantive text triggers backfill ONCE.
                record.draft = '帮我分析这张截图里的内存溢出报错'
                with patch.object(controller, '_command_pi', return_value=True) as cmd2:
                    self.assertTrue(controller.send(record.draft))
                self.assertEqual(cmd2.call_args.kwargs.get('titleKey'), record.key)
                self.assertIn(record.key, controller._titles.jobs)

                controller._handle_pi_event(record, {
                    'type': 'session',
                    'session': {'id': 'uuid-attach-1', 'file': 'attach.jsonl', 'title': 'crash_screenshot.png', 'workspace': ''},
                    'titleFile': 'attach.jsonl',
                })
                record.process = Mock()
                record.ready = True
                job = controller._titles.jobs[record.key]
                with patch.object(controller, '_write_pi'):
                    controller._titles._finished(job, '分析截图内存溢出报错')
                self.assertTrue(job.sent)
                controller._titles.accept(record, {
                    'type': 'auto-title', 'id': 'uuid-attach-1', 'key': record.key,
                    'file': 'attach.jsonl', 'expected': 'crash_screenshot.png', 'title': '分析截图内存溢出报错',
                })
                self.assertEqual(record.title, '分析截图内存溢出报错')
                self.assertTrue(controller.store.data['sessionMeta']['uuid-attach-1']['titleAutoDone'])

                # Turn 3: must NOT re-trigger auto-title.
                record.phase = 'idle'
                record.draft = '继续优化一下垃圾回收参数'
                with patch.object(controller, '_command_pi', return_value=True) as cmd3:
                    self.assertTrue(controller.send(record.draft))
                self.assertNotIn('titleKey', cmd3.call_args.kwargs)
                self.assertNotIn(record.key, controller._titles.jobs)
            finally:
                record.process = None
                controller.close()

    def test_backfill_after_turn1_stop_error_or_unusable_model_output(self):
        for failure_kind in ('stopped', 'provider_error', 'tool_calls_or_none', 'unbind_before_error'):
            with self.subTest(failure_kind=failure_kind), tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'UMEKO_DATA_DIR': temp}):
                controller = Controller(ROOT)
                try:
                    self._configure_provider(controller)
                    record = controller._view
                    record.draft = 'Investigate production Redis connection timeout spikes'
                    with patch.object(controller, '_command_pi', return_value=True) as cmd1:
                        self.assertTrue(controller.send(record.draft))
                    self.assertEqual(cmd1.call_args.kwargs.get('titleKey'), record.key)
                    self.assertIn(record.key, controller._titles.jobs)

                    # Simulate real session ID assigned (except in unbind_before_error where session event arrives without titleFile).
                    controller._handle_pi_event(record, {
                        'type': 'session',
                        'session': {'id': f'uuid-{failure_kind}', 'file': 's.jsonl', 'title': record.title, 'workspace': ''},
                        **({} if failure_kind == 'unbind_before_error' else {'titleFile': 's.jsonl'}),
                    })
                    if failure_kind == 'stopped':
                        record.phase = 'running'
                        with patch.object(controller._pool, 'write'):
                            controller._stop(record)
                    elif failure_kind in ('provider_error', 'unbind_before_error'):
                        controller._handle_pi_event(record, {'type': 'error', 'message': '503 upstream timeout'})
                    elif failure_kind == 'tool_calls_or_none':
                        job = controller._titles.jobs[record.key]
                        controller._titles._finished(job, '')

                    self.assertNotIn(record.key, controller._titles.jobs)
                    self.assertFalse(controller.store.data['sessionMeta'][f'uuid-{failure_kind}'].get('titleAutoDone'))

                    # Turn 2: substantive text triggers backfill cleanly.
                    record.phase = 'idle'
                    record.cancelled = False
                    record.stop_token = ''
                    record.draft = 'Please check pool_size and timeout settings now'
                    with patch.object(controller, '_command_pi', return_value=True) as cmd2:
                        self.assertTrue(controller.send(record.draft))
                    self.assertEqual(cmd2.call_args.kwargs.get('titleKey'), record.key)
                    job2 = controller._titles.jobs[record.key]
                    # Combined context retains the turn-1 topic as well as turn 2.
                    self.assertIn('Redis connection timeout', job2.text)
                    self.assertIn('pool_size', job2.text)
                finally:
                    controller.close()

    def test_manual_rename_while_running_persists_cancels_auto_title_and_survives_restart(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'UMEKO_DATA_DIR': temp}):
            controller = Controller(ROOT)
            try:
                self._configure_provider(controller)
                record = controller._view
                record.id = 'run-uuid-1'
                record.file = 'run.jsonl'
                record.title = 'Initial long message prefix'
                record.phase = 'running'
                record.process = Mock()
                record.ready = True
                record.provider, record.model = 'fixture', 'chat'
                controller._index_record(record)

                # Arm an active auto-title job first.
                controller._titles.start(record, 'Initial long message prefix')
                controller._titles.bind(record, 'run.jsonl')
                in_flight_job = controller._titles.jobs[record.key]
                in_flight_job.sent = True
                in_flight_job.result = 'Late Auto Title'

                writes = []
                chat_spy = QSignalSpy(controller.chatChanged)
                sidebar_spy = QSignalSpy(controller.sidebarChanged)
                with patch.object(controller, '_write_pi', side_effect=lambda p, r=None: writes.append((p, r))):
                    # Reject invalid titles first (empty, > 120 chars, control chars).
                    self.assertFalse(controller.renameSession('run-uuid-1', '   \n\t  '))
                    self.assertFalse(controller.renameSession('run-uuid-1', 'x' * 121))
                    self.assertFalse(controller.renameSession('run-uuid-1', 'bad\x00title'))
                    self.assertFalse(controller.renameSession('run-uuid-1', 'bad\x1btitle'))

                    # Valid rename with newlines/tabs collapsed while running!
                    ok = controller.renameSession('run-uuid-1', '  Q4\nRevenue\tReview  ')
                    self.assertTrue(ok)

                # Running turn was NOT interrupted!
                self.assertTrue(record.busy)
                self.assertEqual(record.phase, 'running')
                self.assertEqual(record.title, 'Q4 Revenue Review')
                self.assertEqual(controller.sessionTitle, 'Q4 Revenue Review')
                self.assertGreaterEqual(chat_spy.count(), 1)
                self.assertGreaterEqual(sidebar_spy.count(), 1)
                self.assertTrue(in_flight_job.cancelled.is_set())
                self.assertNotIn(record.key, controller._titles.jobs)
                self.assertTrue(controller.store.data['sessionMeta']['run-uuid-1']['titleManual'])

                # Non-blocking rename payload sent to bridge.mjs.
                self.assertEqual(len(writes), 1)
                self.assertEqual(writes[0][0]['type'], 'rename')
                self.assertEqual(writes[0][0]['title'], 'Q4 Revenue Review')
                self.assertTrue(writes[0][0]['nonBlocking'])

                # Stale in-flight session event with old title must NOT revert manual rename before ack!
                controller._handle_pi_event(record, {
                    'type': 'session',
                    'session': {'id': 'run-uuid-1', 'file': 'run.jsonl', 'title': 'Initial long message prefix', 'workspace': ''},
                })
                self.assertEqual(record.title, 'Q4 Revenue Review')

                # Late auto-title arrival must be strictly rejected.
                controller._handle_pi_event(record, {
                    'type': 'auto-title', 'id': 'run-uuid-1', 'key': record.key,
                    'file': 'run.jsonl', 'expected': 'Initial long message prefix', 'title': 'Late Auto Title',
                })
                self.assertEqual(record.title, 'Q4 Revenue Review')

                # Bridge acknowledges rename and turn finishes.
                controller._handle_pi_event(record, {
                    'type': 'rename', 'id': 'run-uuid-1', 'key': record.key,
                    'file': 'run.jsonl', 'title': 'Q4 Revenue Review', 'ok': True,
                })
                controller._handle_pi_event(record, {'type': 'done', 'action': 'prompt'})
                self.assertEqual(record.title, 'Q4 Revenue Review')

                # Verify persisted to settings.json + sessions.json across simulated restart.
                reloaded = Store(Path(temp))
                self.assertTrue(reloaded.data['sessionMeta']['run-uuid-1']['titleManual'])
                saved_rows = reloaded.load_sessions()
                self.assertEqual(next(r for r in saved_rows if r['id'] == 'run-uuid-1')['title'], 'Q4 Revenue Review')

                # Subsequent turns must NEVER trigger auto-title on a manually renamed session.
                record.draft = 'Follow-up turn after manual rename'
                with patch.object(controller, '_command_pi', return_value=True) as cmd:
                    self.assertTrue(controller.send(record.draft))
                self.assertNotIn('titleKey', cmd.call_args.kwargs)
                self.assertNotIn(record.key, controller._titles.jobs)

                # umeko_desktop sessions.rename also succeeds immediately while busy!
                record.phase = 'running'
                with patch.object(controller, '_write_pi', side_effect=lambda p, r=None: writes.append((p, r))):
                    result = controller._umeko_control.execute({
                        'operation': 'sessions.rename',
                        'arguments': {'id': 'run-uuid-1', 'title': 'Agent Renamed Live'},
                    })
                self.assertTrue(result['ok'], result)
                self.assertEqual(record.title, 'Agent Renamed Live')
            finally:
                record.process = None
                controller.close()

    def test_idle_offline_rename_persists_title_manual_and_dispatches_session_action(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'UMEKO_DATA_DIR': temp}):
            controller = Controller(ROOT)
            try:
                controller._sessions = [{'id': 'offline-1', 'title': 'Old title', 'file': '', 'workspace': ''}]
                with patch.object(controller, '_session_action') as action:
                    self.assertTrue(controller.renameSession('offline-1', 'Manual Offline Name'))
                action.assert_called_once_with('rename', 'offline-1', title='Manual Offline Name')
                self.assertTrue(Store(Path(temp)).data['sessionMeta']['offline-1']['titleManual'])
            finally:
                controller.close()

    def test_title_quality_python_fallback_and_language_tiebreaker(self):
        # Verify Python fallback matches native Rust when native core is disabled.
        with patch.dict(os.environ, {'UMEKO_DISABLE_NATIVE_CORE': '1'}):
            native_core.reset_cache()
            self.assertFalse(native_core.available())
            self.assertEqual(native_core.conversation_title('  /var/log/app   errors  '), '/var/log/app errors')
            self.assertEqual(native_core.conversation_title('/new'), '')
            self.assertEqual(native_core.conversation_title('!ls -la'), '')
            self.assertEqual(native_core.conversation_title('<think>notes</think> Title: "Log review."', output=True), 'Log review')
            self.assertEqual(native_core.conversation_title('NONE', output=True), '')
            self.assertEqual(native_core.conversation_title('好的，下面是答案', output=True), '')
            # clean_title_output rescues common markdown/trailing punctuation while rejecting unsafe outputs.
            self.assertEqual(titles.clean_title_output('**排查数据库连接池超时。**'), '排查数据库连接池超时')
            self.assertEqual(titles.clean_title_output('《Fix auth token refresh!》'), 'Fix auth token refresh')
            self.assertEqual(titles.clean_title_output('好的。这是标题'), '')
            self.assertEqual(titles.clean_title_output('Can I help you?'), '')
            self.assertEqual(titles.clean_title_output('<think>unclosed'), '')
            self.assertEqual(titles.clean_title_output('Line 1\nLine 2'), '')
        native_core.reset_cache()

        # Language tiebreaker prompt reflects UI language.
        self.assertIn('English', titles.title_prompt('en'))
        self.assertIn('Simplified Chinese', titles.title_prompt('zh'))


if __name__ == '__main__':
    unittest.main()
