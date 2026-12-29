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
from tests.test_session_files import history, wait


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

    def test_resident_preview_eviction(self):
        c = self.controller
        path = self.root / 'resident.jsonl'
        path.write_text(history('resident', self.root, messages=4), encoding='utf-8')
        record = self.session('resident', file=str(path))
        c.openSession(record.id)
        c.openSession(self.session('other').id)
        preview = c.sessionPreview
        preview.prepare(record.id, 77)
        events = []
        c._pool.bodyDiscarded.connect(lambda *args: events.append((record.loaded, args)))
        c._pool._clear_body(record)
        self.assertEqual(events, [(False, (record.key, 1))])
        self.assertNotIn(record.key, c._conversation_views.models)
        self.assertFalse(preview.activate(77))
        self.assertFalse(record.loaded)
        wait(lambda: preview.prepared and preview.prepared.get('snapshot'))
        self.assertTrue(preview.activate(77))
        self.assertEqual(c.messageCount, 4)

    def test_live_viewport_and_restart(self):
        c = self.controller
        record = self.session('live')
        record.messages[0]['entryId'] = 'first'
        other = self.session('other')
        c.openSession(record.id)
        c.saveViewport(0, 7.25, False)
        c.openSession(other.id)
        record.messages.append({'role': 'user', 'text': 'more'})
        c.openSession(record.id)
        self.assertEqual((c.scrollAnchor, c.scrollPosition, c.followTail), (0, 7.25, False))
        c._chat_state.flush()
        fresh = Controller(ROOT)
        self.addCleanup(fresh.close)
        fresh._activate(SessionState(id='live', messages=record.messages))
        self.assertEqual((fresh.scrollAnchor, fresh.scrollPosition, fresh.followTail), (0, 7.25, False))

    def test_live_entry_relocated_by_preview_worker(self):
        from app.chat_state import ScopeKey, ViewportState
        c = self.controller
        path = self.root / 'indexed.jsonl'
        path.write_text(history('indexed', self.root, messages=8), encoding='utf-8')
        c._sessions.append(dict(id='indexed', file=str(path), title='Indexed'))
        c._chat_state.put(ScopeKey('session', 'indexed'), ViewportState(False, 'm3', row=1, offset=2.25))
        c.sessionPreview.prepare('indexed', 42)
        wait(lambda: c.sessionPreview.prepared is not None)
        self.assertTrue(c.sessionPreview.activate(42))
        self.assertEqual((c.scrollAnchor, c.scrollPosition, c.followTail), (3, 2.25, False))

    def test_shared_auxiliary_pressure_keeps_active_models(self):
        from app.conversation_state import ConversationState
        states = [ConversationState(self.controller) for _ in range(2)]
        for state in states:
            self.addCleanup(state.close)
            state.switch_to('first')
            state.switch_to('second')
        self.assertIs(states[0].views.budget, states[1].views.budget)
        states[0].views.budget.limit = 1
        states[0].views.remember_file(('agent',), {'messages': ['body']})
        for state in states:
            self.assertEqual(list(state.views.models), ['second'])
            self.assertFalse(state.file_cache)

    def test_idle_retains_recent_model(self):
        c = self.controller
        path = self.root / 'recent.jsonl'
        path.write_text(history('recent', self.root, messages=4), encoding='utf-8')
        record = self.session('recent', file=str(path), transcript=c.transcripts.open(path),
                              process=CachedKernel(c._pool), ready=True)
        c.openSession(record.id)
        model = c.messageModel
        c.saveViewport(1, 6.5, False)
        c.openSession(self.session('other').id)
        c._pool._expire_idle(record.key)
        self.assertIsNone(record.process)
        self.assertIs(c._conversation_views.models.get(record.key), model)
        self.assertEqual(record.scroll_y, 6.5)
        for i in range(8):
            c.openSession(self.session(str(i)).id)
            self.assertLessEqual(len(c._conversation_views.models), 5)

    def test_agent_rebind_and_warm_load(self):
        from app.conversation_state import ConversationState
        state = ConversationState(self.controller)
        self.addCleanup(state.close)
        state.switch_to('global/a')
        old = state.model
        state.switch_to('global/b')
        spy = QSignalSpy(state.chatChanged)
        state.model.update([{'role': 'user', 'text': 'hello'}])
        self.assertGreater(spy.count(), 0)
        count = spy.count()
        old.update([{'role': 'user', 'text': 'old'}])
        self.assertEqual(spy.count(), count)
        path = self.root / 'agent.jsonl'
        path.write_text(history('agent', self.root, messages=4), encoding='utf-8')
        state.load(path)
        wait(lambda: not state.loading)
        state.switch_to('global/a')
        state.switch_to('global/b')
        shown = []
        state.chatChanged.connect(lambda: shown.append(state.showLoading))
        state.load(path)
        wait(lambda: not state.loading)
        self.assertTrue(shown)
        self.assertFalse(any(shown))
        self.assertLessEqual(len(state.views.models), 2)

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

    def test_idle_view_rebuilds_all_indexed_rows_and_keeps_the_live_tail_and_draft(self):
        c = self.controller
        c._pi_warmup.timeout.disconnect(c._warm_active_pi)
        path = self.root / 'large.jsonl'
        path.write_text(history('large', self.root, messages=400), encoding='utf-8')
        snapshot = c.transcripts.open(path)
        record = self.session('large', file=str(path), transcript=snapshot, draft='unsent',
                              attachments=[{'path': 'draft.txt'}], reasoning_effort='high')
        c.openSession(record.id)
        expected = [c.messageModel.message(i, synchronous=True)['text'] for i in range(401)]
        self.assertEqual(expected[-1], 'Completed reply')
        wait(lambda: c.messageModel._job is None)
        old_model = c.messageModel
        record.staged_starter = ('unsent', 'sales', 'project')
        c.saveViewport(27, 4.5, False)
        c.openSession(self.session('other').id)
        c._conversation_views.byte_limit = 1
        c.store.data['sessionMeta'].setdefault('large', {})['unread'] = True
        c._pool._expire_idle(record.key)
        self.assertTrue(c.store.data['sessionMeta']['large']['unread'])
        self.assertEqual(record.staged_starter, ('unsent', 'sales', 'project'))
        self.assertEqual((record.scroll_index, record.scroll_y, record.follow_tail), (27, 4.5, False))
        self.assertFalse(c.cachedConversationToken(record.id))
        self.assertIsNone(snapshot.cached(399))
        self.assertIs(record.transcript, snapshot)
        self.assertEqual(record.draft, 'unsent')
        self.assertEqual(record.attachments, [{'path': 'draft.txt'}])
        c.openSession('large')
        self.assertIs(c._view, record)
        self.assertIsNot(c.messageModel, old_model)
        self.assertEqual((c.scrollAnchor, c.scrollPosition, c.followTail), (27, 4.5, False))
        self.assertEqual(c._database_starter_target(record, record.draft)[0]['sourceId'], 'sales')
        self.assertEqual(record.reasoning_effort, 'high')
        self.assertEqual(c.messageModel.rowCount(), len(expected))
        c.messageModel.requestRange(398, 399)
        wait(lambda: c.messageModel.isReady(399))
        self.assertEqual(c.messageModel.message(399)['text'], expected[399])
        self.assertEqual([c.messageModel.message(i, synchronous=True)['text'] for i in range(401)], expected)

    def test_evicted_view_restores_only_unchanged_indexed_rows(self):
        c = self.controller
        c._pi_warmup.timeout.disconnect(c._warm_active_pi)
        path = self.root / 'reading.jsonl'
        original = history('reading', self.root, messages=4)
        path.write_text(original, encoding='utf-8')
        record = self.session('reading', file=str(path), transcript=c.transcripts.open(path))
        other = self.session('other')
        c.openSession(record.id)

        c._conversation_views.byte_limit = 1

        def evict(index):
            c.saveViewport(index, 4.5, False)
            c.openSession(other.id)
            c._pool._expire_idle(record.key)
            self.assertFalse(c.cachedConversationToken(record.id))

        evict(1)
        for i in range(2):
            with path.open('a', encoding='utf-8') as out:
                print(json.dumps(dict(type='thinking_level_change', id=f'meta{i}',
                                      parentId=record.transcript.leaf, thinkingLevel='off')), file=out)
            record.transcript = c.transcripts.open(path)
        c.openSession(record.id)
        self.assertEqual((c.scrollAnchor, c.scrollPosition, c.followTail), (1, 4.5, False))

        evict(1)
        path.write_text(original.replace('private', 'updated'), encoding='utf-8')
        record.transcript = c.transcripts.open(path)
        self.assertEqual(record.transcript.count, 4)
        c.openSession(record.id)
        self.assertEqual((c.scrollAnchor, c.scrollPosition, c.followTail), (-1, 0.0, True))

        # The index cannot vouch for the live reply after the last indexed row.
        evict(record.transcript.count)
        c.openSession(record.id)
        self.assertTrue(c.followTail)

    def _return_during_idle_shutdown(self, *, early=False):
        from app.pi_runtime import node_executable
        c = self.controller
        c._release = self.root
        bridge = self.root / 'bridge.mjs'
        bridge.write_text("""import {createInterface} from 'node:readline';
createInterface({input:process.stdin}).on('line', line => {
    if (JSON.parse(line).type === 'shutdown') setTimeout(() => process.exit(0), 150);
    else {
        console.log(JSON.stringify({type:'ready'}));
        console.log(JSON.stringify({type:'done'}));
    }
});
""", encoding='utf-8')
        record = self.session('old', file=str(self.root / 'old.jsonl'))
        c.openSession(record.id)
        c._pool.start(record, node_executable(), bridge, {'type': 'inspect'})
        wait(lambda: record.ready and not record.busy)
        old = record.process
        c.openSession(self.session('other').id)
        if early:
            c._pool.BACKGROUND_IDLE_MS = 20
            c.openSession(self.session('third').id)
            wait(lambda: record.process is None)
        else:
            c._pool._expire_idle(record.key)
        self.assertIn(old, c._pool.retiring)
        c.openSession(record.id)
        self.assertTrue(c._command_pi('inspect'))
        self.assertIsNone(record.process)
        return record, old

    def test_return_after_early_reap_restarts_on_the_same_session(self):
        record, old = self._return_during_idle_shutdown(early=True)
        wait(lambda: record.ready and not record.busy)
        self.assertIs(self.controller._view, record)
        self.assertEqual(record.file, str(self.root / 'old.jsonl'))
        self.assertIsNot(record.process, old)
        self.assertNotIn(old, self.controller._pool.retiring)

    def test_return_and_send_during_idle_shutdown_waits_for_previous_worker(self):
        c = self.controller
        record, old = self._return_during_idle_shutdown()
        wait(lambda: record.ready and not record.busy)
        self.assertNotIn(old, c._pool.retiring)
        self.assertIsNot(record.process, old)
        self.assertFalse(record.crashed)

    def test_cancel_during_shutdown_does_not_replay_on_exit(self):
        c = self.controller
        record, old = self._return_during_idle_shutdown()
        c._stop(record)
        wait(lambda: old not in c._pool.retiring)
        self.assertIsNone(record.process)
        self.assertFalse(record.busy)
        self.assertFalse(c._pending_pi_starts)

    def test_unacknowledged_child_input_pins_only_its_owner(self):
        c = self.controller
        old = self.session('pending', file='saved.jsonl', process=CachedKernel(c._pool), ready=True)
        other = self.session('other', file='other.jsonl', process=CachedKernel(c._pool), ready=True)
        c._subagents._pending['input'] = {'key': (old.key, 'child')}
        c._pool._expire_idle(other.key)
        self.assertIsNone(other.process)
        c._pool._expire_idle(old.key)
        self.assertIsNotNone(old.process)
        c._subagents._pending.clear()
        c._pool._expire_idle(old.key)
        self.assertIsNone(old.process)

    def test_startup_defers_optional_services_and_badge_skips_build_metadata(self):
        c = self.controller
        self.assertIsNone(c._voice_cloning)
        self.assertIs(c.voiceCloning, c.voiceCloning)
        with patch('app.app_about.project_info', return_value={'commit': 'fixture'}) as read:
            from app.project_info import VERSION
            self.assertEqual(c.appAbout.version, VERSION)
            read.assert_not_called()
            self.assertEqual(c.appAbout.info['commit'], 'fixture')
            read.assert_called_once_with(ROOT)

    def test_idle_view_releases_partial_pages_without_discarding_a_shared_index(self):
        from dataclasses import replace
        c = self.controller
        path = self.root / 'partial.jsonl'
        path.write_text(history('partial', self.root, messages=400), encoding='utf-8')
        tail = c.transcripts.open_recent(path)
        full = c.transcripts.open(path)
        record = self.session('partial', file=str(path), transcript=replace(full, extends=tail))
        self.session('shared', transcript=full, phase='running')
        tail.row(0)
        full.row(0)
        self.assertIsNotNone(tail.cached(0))
        c._pool._expire_idle(record.key)
        self.assertIsNone(tail.cached(0))
        self.assertIsNotNone(full.cached(0))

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
