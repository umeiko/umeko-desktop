"""Session cache/controller contracts; isolated Qt and no model or desktop I/O."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')

from tests.test_preview_channel import qt_application, isolated_test_module
from tests.test_session_cache import CachedKernel
from PySide6.QtTest import QSignalSpy
from app.controller import Controller
from app.pi_sessions import SessionState
from app.storage import Store
from tests.test_session_files import wait


class ControllerCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_application()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='umeko-session-cache-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.environment = patch.dict(os.environ, {'UMEKO_DATA_DIR': str(self.root / 'profile')})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        seed = Store()
        seed.data['agent']['agentDir'] = str(self.root / 'agent')
        seed.save()
        self.controller = Controller(ROOT)
        self.addCleanup(self.controller.close)

    def session(self, identifier, **values):
        record = SessionState(id=identifier, title=identifier,
                              messages=[{'role': 'assistant', 'text': 'Completed reply', 'error': False}], **values)
        self.controller._sessions.append({'id': identifier, 'title': identifier, 'file': record.file})
        self.controller._pool.touch(record)
        return record

    def test_capacity_persists_and_failed_save_keeps_previous_policy(self):
        c = self.controller
        self.assertEqual(c._pool.limit, 3)
        self.assertTrue(c.setSessionCacheSize(1))
        self.assertEqual(c._pool.limit, 1)
        self.assertEqual(Store().data['ui']['sessionCacheSize'], 1)
        with patch.object(c.store, 'save', side_effect=OSError('Cannot save')):
            self.assertFalse(c.setSessionCacheSize(0))
        self.assertEqual(c._pool.limit, 1)
        self.assertEqual(c.store.data['ui']['sessionCacheSize'], 1)
        for value in (-1, True, '3', 2147483648):
            self.assertFalse(c.setSessionCacheSize(value))

    def test_store_invalid_capacity_uses_default(self):
        settings = self.root / 'separate'
        settings.mkdir()
        (settings / 'settings.json').write_text(json.dumps({'ui': {'sessionCacheSize': -3}}), encoding='utf-8')
        self.assertEqual(Store(settings).data['ui']['sessionCacheSize'], 3)

    def test_cached_switch_only_refreshes_global_settings_when_configuration_changes(self):
        c = self.controller
        first = self.session('first')
        second = self.session('second')
        c.openSession(first.id)
        c.openSession(second.id)
        c.openSession(first.id)
        changed, view = QSignalSpy(c.changed), QSignalSpy(c.viewChanged)
        c.openSession(second.id)
        self.assertEqual(changed.count(), 0)
        self.assertEqual(view.count(), 1)
        c.store.data['providers'] = [{'id': 'test-provider', 'name': 'Test provider',
                                     'api': 'openai', 'models': [{'alias': 'test-model', 'upstream': 'test-model'}]}]
        different = self.session('different', provider='test-provider', model='test-model')
        c.openSession(different.id)
        self.assertEqual(changed.count(), 1)
        self.assertEqual(c.config['selectedModel'], 'test-model')

    def test_crashed_cached_kernel_restarts_on_switch_back_but_cold_history_is_lazy(self):
        c = self.controller
        crashed = self.session('crashed', crashed=True)
        with patch.object(c, '_command_pi', return_value=True) as command:
            c.openSession(crashed.id)
            command.assert_called_once_with('inspect', record=crashed)
        cold = self.session('cold')
        with patch.object(c, '_command_pi') as command:
            c.openSession(cold.id)
            command.assert_not_called()

    def test_delete_without_transcript_retires_kernel_and_erases_unsaved_body(self):
        c = self.controller
        record = self.session('no-file', process=CachedKernel(c._pool))
        with patch.object(c._pool, 'retire', wraps=c._pool.retire) as retire:
            c.deleteSession(record.id)
            retire.assert_called_once_with(record)
        wait(lambda: not c.sessionFiles.busy)
        self.assertIsNone(record.process)
        self.assertEqual(record.messages, [])
        self.assertIsNone(c._pool.find(record.id))
        self.assertFalse(any(row['id'] == record.id for row in c._sessions))

    def test_archive_releases_idle_resources_and_keeps_waiting_session(self):
        c = self.controller
        idle = self.session('idle', file=str(self.root / 'idle.jsonl'), process=CachedKernel(c._pool))
        waiting = self.session('waiting', file=str(self.root / 'waiting.jsonl'),
                               process=CachedKernel(c._pool), approval={'id': 'question'})
        with patch.object(c._pool, 'retire', wraps=c._pool.retire) as retire:
            c.archiveSession(idle.id, True)
            retire.assert_called_once_with(idle)
            c.archiveSession(waiting.id, True)
            self.assertEqual(retire.call_count, 1)
        self.assertIsNone(idle.process)
        self.assertFalse(idle.loaded)
        self.assertEqual(idle.messages, [])
        self.assertIsNotNone(waiting.process)
        self.assertTrue(waiting.loaded)
        c.deleteSession(waiting.id)
        self.assertIs(c._pool.find(waiting.id), waiting)
        c._handle_pi_event(waiting, {'type': 'done'})
        self.assertIsNone(waiting.process)
        self.assertFalse(waiting.loaded, 'Archived task must release its replayable body once idle')
        self.assertEqual(waiting.messages, [])

    def test_delete_saved_session_releases_kernel_and_replayable_body(self):
        c = self.controller
        path = c.store.directory / 'pi/sessions/deleted.jsonl'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('fixture transcript', encoding='utf-8')
        record = self.session('saved', file=str(path), process=CachedKernel(c._pool))
        c.deleteSession(record.id)
        wait(lambda: not c.sessionFiles.busy)
        self.assertFalse(c.sessionFiles.failure, c.sessionFiles.failure)
        self.assertIsNone(record.process)
        self.assertFalse(record.loaded)
        self.assertEqual(record.messages, [])
        self.assertFalse(path.exists())
        self.assertIsNone(c._pool.find(record.id))

    def test_language_change_invalidates_startup_configuration(self):
        c = self.controller
        with patch.object(c, '_restart_pi') as restart:
            c.setLanguage('en' if c.language == 'zh' else 'zh')
            restart.assert_called_once_with()

    def test_subagent_events_share_one_trim_and_approval_flushes_progress(self):
        c = self.controller
        record = c._view
        hub = c.subagents
        with patch.object(c._pool, 'trim_bodies', wraps=c._pool.trim_bodies) as checks:
            c._handle_pi_event(record, {'type': 'subagents', 'agents': [{'id': 'a', 'status': 'running'}]})
            for step in range(100):
                c._handle_pi_event(record, {'type': 'subagent_event', 'id': 'a',
                                            'event': {'type': 'delta', 'text': '.'}})
                hub.merge(record, {'id': 'a', 'activity': step})
            observed = []
            c.approvalChanged.connect(lambda: observed.append(hub.rowForId('a').fields['activity']))
            c._handle_pi_event(record, {'type': 'ui_request', 'subagent': True, 'id': 'question'})
            hub.merge(record, {'id': 'a', 'activity': 'resuming'})
            c._handle_pi_event(record, {'type': 'ui_request_cleared', 'id': 'question'})
            self.assertEqual(observed, [99, 'resuming'])
            checks.assert_not_called()
            self.app.processEvents()
            checks.assert_called_once()

    def test_user_answers_flush_pending_child_progress(self):
        c = self.controller
        record = c._view
        hub = c.subagents
        hub.merge(record, {'id': 'a', 'status': 'running'})
        observed = []
        c.approvalChanged.connect(lambda: observed.append(hub.rowForId('a').fields.get('activity')))
        for method, answer, value in [('confirm', c.respondApproval, True), ('input', c.respondPiDialog, 'yes')]:
            c._handle_pi_event(record, {'type': 'ui_request', 'id': method, 'method': method, 'subagent': True})
            hub.merge(record, {'id': 'a', 'activity': method})
            answer(value)
            self.assertEqual(observed[-1], method)
            self.assertFalse(hub._change_timer.isActive())

    def test_stale_kernel_waits_for_both_child_and_approval_below_capacity(self):
        c = self.controller
        record = self.session('old', process=CachedKernel(c._pool), stale=True, subagents_active=True)
        c.subagents.merge(record, {'id': 'a', 'status': 'running'})
        record.approval = {'id': 'q', 'subagent': True}
        c._handle_pi_event(record, {'type': 'tool', 'name': 'subagent', 'id': 'subagent:a', 'state': 'error',
                                    'subagent': {'id': 'a', 'status': 'error'}})
        self.app.processEvents()
        self.assertIsNotNone(record.process)
        c._handle_pi_event(record, {'type': 'ui_request_cleared', 'id': 'q'})
        self.assertIsNone(record.process)

    def test_final_child_tool_releases_idle_kernel_without_another_snapshot(self):
        c = self.controller
        c.setSessionCacheSize(0)
        record = self.session('background', process=CachedKernel(c._pool), subagents_active=True)
        c.subagents.merge(record, {'id': 'a', 'status': 'running'})
        c._handle_pi_event(record, {'type': 'tool', 'name': 'subagent', 'id': 'subagent:a', 'state': 'done',
                                    'subagent': {'id': 'a', 'status': 'completed'}})
        self.assertFalse(record.subagents_active)
        self.assertIsNotNone(record.process)
        self.app.processEvents()
        self.assertIsNone(record.process)

    def test_stale_kernel_with_running_child_is_not_closed(self):
        c = self.controller
        record = self.session('children', stale=True, subagents_active=True)
        with patch.object(c._pool, 'retire') as retire:
            self.assertFalse(c._command_pi('inspect', record=record))
            retire.assert_not_called()
        c._handle_pi_event(record, {'type': 'done'})
        self.assertTrue(record.stale)

    def test_finished_background_task_rechecks_idle_capacity(self):
        c = self.controller
        c.setSessionCacheSize(0)
        running = self.session('running', phase='running', action='inspect', process=CachedKernel(c._pool))
        self.assertIsNotNone(running.process)
        c._handle_pi_event(running, {'type': 'done'})
        self.assertIsNone(running.process)
        self.assertTrue(running.loaded)
        self.assertEqual(running.messages[-1]['text'], 'Completed reply')

    def test_five_loaded_histories_switch_synchronously_after_kernel_eviction(self):
        c = self.controller
        records = [self.session(str(index), file=str(self.root / (str(index) + '.jsonl')),
                                process=CachedKernel(c._pool)) for index in range(5)]
        bodies = {record.key: record.messages for record in records}
        self.assertEqual(sum(record.process is not None for record in records), 3)
        self.assertTrue(all(record.loaded for record in records))
        with patch.object(c._session_preview, 'open_direct') as preview, patch.object(c, '_command_pi') as command:
            for record in records:
                c.openSession(record.id)
                self.assertEqual(c.activeSession, record.id)
                self.assertIs(c._view.messages, bodies[record.key])
                self.assertEqual(c.messages[-1]['text'], 'Completed reply')
            preview.assert_not_called()
            command.assert_not_called()



def load_tests(loader, tests, pattern):
    if __name__ == '__main__':
        return tests
    class Isolated(unittest.TestCase):
        def runTest(self):
            isolated_test_module(self, Path(__file__))
    return unittest.TestSuite([Isolated()])


if __name__ == '__main__':
    unittest.main(verbosity=2)
