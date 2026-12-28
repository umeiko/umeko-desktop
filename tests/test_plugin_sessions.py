"""Plugin-owned native sessions; isolated profiles and deterministic Pi events."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')

from PySide6.QtCore import QCoreApplication, QTimer
from app.controller import Controller
from app.pi_output import PiOutput
from app.plugin_sessions import apply_session_policy, session_policy, set_profile_model


def pump_until(app, predicate, label, seconds=12):
    """Deadline is a hang guard; assertions depend on events, never elapsed time."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        value = predicate()
        if value:
            return value
        time.sleep(.005)
    raise AssertionError(label)


def isolated_settings(base):
    profile, workspace, agent = (base / name for name in ('profile', 'workspace', 'agent'))
    for folder in (profile, workspace, agent):
        folder.mkdir(parents=True, exist_ok=True)
    (profile / 'settings.json').write_text(json.dumps({
        'agent': {'agentDir': str(agent), 'outputLimitDefaultVersion': 1},
        'server': {'keys': []}, 'workspace': str(workspace),
        'ui': {'language': 'en', 'lineSpacing': 'standard'},
    }), encoding='utf-8')
    return profile, workspace


def controller():
    # The fixture owns every session; native discovery must not inspect ~/.pi.
    with patch('app.controller.Controller.loadNativeIndex', lambda self: None), \
            patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
        return Controller(ROOT)


class PluginSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='umeko-plugin-sessions-')
        self.base = Path(self.temp.name).resolve()
        profile, self.workspace = isolated_settings(self.base)
        self.environment = patch.dict(os.environ, {'UMEKO_DATA_DIR': str(profile)})
        self.environment.start()
        self.b = controller()
        self.addCleanup(self.cleanup)
        self.b.store.data.update(providers=[{'id': 'test-provider', 'name': 'Test provider',
            'api': 'openai', 'baseUrl': 'http://127.0.0.1:1/v1', 'key': 'offline-fixture',
            'models': [{'upstream': 'test-model', 'alias': 'test-model'}]}],
            selectedProvider='test-provider', selectedModel='test-model')
        self.m = self.b.desktopPlugins
        self.answers, self.frames, self.commands = {}, [], []
        self.m.hostResponse.connect(lambda owner, key, value: self.answers.__setitem__((owner, key), value))
        original_send = self.m.send

        def send(owner, frame):
            if owner.startswith('fixture-'):
                self.frames.append((owner, frame))
            else:
                original_send(owner, frame)

        self.send_patch = patch.object(self.m, 'send', side_effect=send)
        self.send_patch.start()
        self.command_patch = patch.object(self.b, '_command_pi', side_effect=self.command)
        self.command_patch.start()
        self.install_owner('fixture-channel')
        self.install_owner('fixture-other')
        self.selected = self.b._view

    def cleanup(self):
        self.command_patch.stop()
        self.send_patch.stop()
        self.b.store.data['providers'] = []
        self.b.close()
        self.app.processEvents()
        self.environment.stop()
        self.temp.cleanup()

    def install_owner(self, owner, *, lifecycle='application', permissions=None):
        self.m.entries[owner] = {'id': owner, 'name': owner, 'version': '1.0.0',
            'lifecycle': lifecycle, 'permissions': permissions if permissions is not None else ['sessions.manage']}
        self.m.settings.setdefault('enabled', {})[owner] = True
        self.m.workers[owner] = {'service': SimpleNamespace(stop=lambda: None), 'ready': True,
            'pending': set(), 'token': self.m.application_token}
        self.b.store.data.setdefault('pluginSessionProfiles', {})[owner] = {'tasks': {
            'workspace': str(self.workspace), 'model': 'test-model', 'provider': 'test-provider',
            'tools': ['read'], 'permissionMode': 'ask', 'allowApprovals': True}}

    def request(self, operation, arguments=None, *, owner='fixture-channel', wait=True):
        key = uuid.uuid4().hex
        accepted = self.m._host_services.request_for(owner, {'id': key, 'operation': operation,
            'arguments': arguments or {}, 'session': dict(self.m._session)})
        self.assertEqual(accepted, key)
        if not wait:
            return owner, key
        return pump_until(self.app, lambda: self.answers.get((owner, key)), operation + ' did not reply')

    def result(self, operation, arguments=None, **kwargs):
        value = self.request(operation, arguments, **kwargs)
        self.assertTrue(value.get('ok'), value)
        return value['result']

    def acquire(self, key='channel-one', **kwargs):
        return self.result('sessions.acquire', {'namespace': 'default', 'externalKey': key,
            'createIfMissing': True, 'profile': 'tasks'}, **kwargs)

    def command(self, action, record=None, **payload):
        record.action, record.busy = action, True
        if action == 'plugin-session-acquire':
            previous = record.id
            record.id = uuid.uuid4().hex
            record.file = str(self.base / (record.id + '.jsonl'))
            Path(record.file).write_text(json.dumps({'type': 'session', 'version': 3,
                'id': record.id, 'timestamp': '2026-01-01T00:00:00Z',
                'cwd': record.workspace}) + '\n', encoding='utf-8')
            self.b.store.data['sessionMeta'][record.id] = self.b.store.data['sessionMeta'].pop(previous)
            QTimer.singleShot(0, lambda: self.emit(record, {'type': 'done'}))
            return True
        self.commands.append((action, record, payload))
        if action == 'prompt':
            record.messages.append({'role': 'user', 'text': payload.get('text', '')})
        return True

    def emit(self, record, event):
        self.b._pool.event.emit(record, event)
        self.app.processEvents()

    def finish(self, record, text):
        self.emit(record, {'type': 'assistant_start'})
        self.emit(record, {'type': 'message', 'role': 'assistant', 'text': text})
        self.emit(record, {'type': 'done'})

    def events(self, handle):
        return [frame['arguments']['data'] for _, frame in self.frames
                if frame.get('arguments', {}).get('name') == 'sessions.event'
                and frame['arguments']['data'].get('handle') == handle]

    def test_acquire_uses_distinct_native_sessions_host_profile_and_stable_mapping(self):
        one, two = self.acquire(), self.acquire('channel-two')
        self.assertNotEqual(one['sessionId'], two['sessionId'])
        self.assertTrue(one['created'])
        again = self.acquire()
        self.assertEqual(one['sessionId'], again['sessionId'])
        self.assertFalse(again['created'])
        self.assertEqual({one['sessionId'], two['sessionId']},
            {row['id'] for row in self.b.sessions} & {one['sessionId'], two['sessionId']})
        record = self.b._pool.find(one['sessionId'])
        self.assertEqual((record.workspace, record.model, record.provider),
            (str(self.workspace), 'test-model', 'test-provider'))
        self.assertIs(self.b._view, self.selected)
        self.assertFalse(self.commands)
        self.b.store.save()
        persisted = json.loads((self.b.store.directory / 'settings.json').read_text(encoding='utf-8'))
        self.assertTrue(persisted.get('pluginSessions'))
        self.assertIn('pluginSession', persisted['sessionMeta'][one['sessionId']])

    def reasoning_profile(self, effort='medium'):
        model = self.b.store.data['providers'][0]['models'][0]
        model.update(reasoningLevels=['low', 'medium', 'high'], reasoningLevelsAuto=False,
            reasoningFormat='chat-template', reasoningFormatAuto=False)
        profile = self.b.store.data['pluginSessionProfiles']['fixture-channel']['tasks']
        profile['reasoningEffort'] = effort
        return profile

    def test_new_session_applies_profile_effort_before_native_creation(self):
        self.reasoning_profile()
        original = self.command
        observed = []
        def command(action, record=None, **payload):
            observed.append(record.reasoning_effort)
            return original(action, record, **payload)
        self.command_patch.stop()
        self.command_patch = patch.object(self.b, '_command_pi', side_effect=command)
        self.command_patch.start()
        record = self.b._pool.find(self.acquire()['sessionId'])
        self.assertEqual(observed, ['medium'])
        self.assertEqual(record.reasoning_effort, 'medium')
        self.assertEqual(self.b.store.data['sessionMeta'][record.id]['reasoningEffort'], 'medium')

    def test_isolated_context_requires_explicit_boolean_and_clears_prompt(self):
        profile = self.reasoning_profile()
        record = self.b._pool.find(self.acquire()['sessionId'])
        self.assertFalse(session_policy(self.b, record)['isolatedContext'])
        profile['isolatedContext'] = 'false'
        with self.assertRaises(ValueError):
            session_policy(self.b, record)
        profile['isolatedContext'] = True
        policy = session_policy(self.b, record)
        self.b.store.data['agent']['instructions'] = 'desktop only'
        payload = self.b._pi_command_payload(record, 'prompt', plugin_policy=policy)
        self.assertEqual(payload['agent']['instructions'], '')
        self.assertFalse(payload['skillsEnabled'])
        self.assertFalse(payload['systemPromptEnabled'])
        self.assertEqual(payload['widgetPrompts'], [])

    def test_missing_profile_effort_inherits_desktop_then_off(self):
        profile = self.reasoning_profile()
        profile.pop('reasoningEffort')
        self.b.store.data['ui']['reasoningEffort'] = 'medium'
        record = self.b._pool.find(self.acquire()['sessionId'])
        self.assertEqual(record.reasoning_effort, 'medium')
        self.b.store.data['ui'].pop('reasoningEffort')
        self.assertEqual(session_policy(self.b, record)['reasoningEffort'], 'off')

    def test_reloaded_session_applies_current_effort(self):
        profile = self.reasoning_profile('high')
        owned = self.acquire()
        old = self.b._pool.find(owned['sessionId'])
        self.b._pool.records.pop(old.key)
        profile['reasoningEffort'] = 'medium'
        self.assertFalse(self.acquire()['created'])
        record = self.b._pool.find(owned['sessionId'])
        self.assertIsNot(record, old)
        self.assertEqual(record.reasoning_effort, 'medium')
        self.assertFalse(record.process)

    def test_busy_effort_change_waits_for_next_queued_input(self):
        profile = self.reasoning_profile('high')
        owned = self.acquire()
        record = self.b._pool.find(owned['sessionId'])
        self.result('sessions.submit', {'handle': owned['handle'], 'requestId': 'first', 'content': 'first'})
        profile['reasoningEffort'] = 'medium'
        self.result('sessions.submit', {'handle': owned['handle'], 'requestId': 'second', 'content': 'second'})
        self.assertEqual(record.reasoning_effort, 'high')
        self.assertEqual(self.b.store.data['sessionMeta'][record.id]['reasoningEffort'], 'high')
        self.finish(record, 'first reply')
        pump_until(self.app, lambda: len(self.commands) == 2, 'Queued reasoning change did not apply')
        self.assertEqual(record.reasoning_effort, 'medium')

    def test_idle_effort_change_updates_live_pi_without_retiring_it(self):
        profile = self.reasoning_profile('high')
        record = self.b._pool.find(self.acquire()['sessionId'])
        process = SimpleNamespace(write=lambda value: None)
        record.process = process
        profile['reasoningEffort'] = 'medium'
        try:
            with patch.object(self.b._pool, 'write') as write, patch.object(self.b._pool, 'retire') as retire:
                apply_session_policy(self.b, record)
                write.assert_called_once_with(record, {'type': 'reasoning_effort', 'value': 'medium'})
                retire.assert_not_called()
            self.assertIs(record.process, process)
            self.assertEqual(self.b.store.data['sessionMeta'][record.id]['reasoningEffort'], 'medium')
        finally:
            record.process = None

    def test_busy_inherit_waits_for_next_queued_input_without_interrupting(self):
        profile = self.reasoning_profile('medium')
        self.b.store.data['ui']['reasoningEffort'] = 'high'
        owned = self.acquire()
        record = self.b._pool.find(owned['sessionId'])
        first = self.result('sessions.submit', {'handle': owned['handle'],
            'requestId': 'first', 'content': 'first'})
        set_profile_model(self.b, 'fixture-channel', 'tasks', reasoningEffort='inherit')
        self.assertNotIn('reasoningEffort', profile)
        with patch.object(self.b._pool, 'write') as write, patch.object(self.b._pool, 'retire') as retire:
            second = self.result('sessions.submit', {'handle': owned['handle'],
                'requestId': 'second', 'content': 'second'})
            self.assertEqual(second['disposition'], 'queued')
            self.assertTrue(record.busy)
            self.assertEqual(record.reasoning_effort, 'medium')
            self.assertEqual(self.b.store.data['sessionMeta'][record.id]['reasoningEffort'], 'medium')
            self.assertEqual(self.m._host_services._sessions.runs[first['runId']]['status'], 'running')
            self.assertEqual([action for action, _, _ in self.commands], ['prompt'])
            write.assert_not_called()
            retire.assert_not_called()
            self.finish(record, 'first reply')
            pump_until(self.app, lambda: len(self.commands) == 2, 'Queued inherited effort did not apply')
            self.assertEqual(record.reasoning_effort, 'high')
            self.assertEqual(self.b.store.data['sessionMeta'][record.id]['reasoningEffort'], 'high')
            self.assertEqual([action for action, _, _ in self.commands], ['prompt', 'prompt'])

    def test_profile_effort_validation_and_model_reconciliation(self):
        profile = self.reasoning_profile()
        record = self.b._pool.find(self.acquire()['sessionId'])
        self.b.store.data['providers'][0]['models'][0]['reasoningLevels'] = ['low', 'high']
        self.assertEqual(session_policy(self.b, record)['reasoningEffort'], 'low')
        for value in ('invalid', '', None, 1, [], {}):
            with self.subTest(value=value):
                profile['reasoningEffort'] = value
                with self.assertRaisesRegex(ValueError, 'reasoningEffort'):
                    session_policy(self.b, record)

    def test_operation_changes_only_effort_and_rejects_invalid_values(self):
        profile = self.reasoning_profile('high')
        original = dict(profile)
        result = self.b._umeko_control.execute({'operation': 'pluginSessions.setModel',
            'arguments': {'plugin': 'fixture-channel', 'profile': 'tasks', 'reasoningEffort': 'medium'}})
        self.assertTrue(result['ok'], result)
        self.assertEqual(profile, {**original, 'reasoningEffort': 'medium'})
        self.assertEqual(self.b.pluginSessionProfiles[0]['reasoningEffort'], 'medium')
        for value in ('invalid', 'medium high', None, 1):
            result = self.b._umeko_control.execute({'operation': 'pluginSessions.setModel',
                'arguments': {'plugin': 'fixture-channel', 'profile': 'tasks', 'reasoningEffort': value}})
            self.assertFalse(result['ok'], result)
        set_profile_model(self.b, 'fixture-channel', 'tasks', reasoningEffort='')
        self.assertEqual(profile['reasoningEffort'], 'medium')

    def test_failed_save_rolls_back_model_provider_and_effort(self):
        profile = self.reasoning_profile('high')
        self.b.store.data['providers'][0]['models'].append({'upstream': 'test-model-b', 'alias': 'test-model-b'})
        for absent in (False, True):
            if absent:
                profile.pop('reasoningEffort')
            previous = dict(profile)
            with patch.object(self.b.store, 'save', side_effect=[None, OSError('Fixture save failed')]):
                with self.assertRaises(OSError):
                    set_profile_model(self.b, 'fixture-channel', 'tasks', 'test-model-b', reasoningEffort='medium')
            self.assertEqual(profile, previous)

    def test_application_permission_profile_and_foreign_handle_boundaries(self):
        handle = self.acquire()['handle']
        denied = self.request('sessions.history', {'handle': handle}, owner='fixture-other')
        self.assertFalse(denied['ok'])
        self.install_owner('fixture-session', lifecycle='session')
        self.assertFalse(self.request('sessions.acquire', {'namespace': 'default', 'externalKey': 'x',
            'profile': 'tasks', 'createIfMissing': True}, owner='fixture-session')['ok'])
        self.install_owner('fixture-denied', permissions=[])
        self.assertFalse(self.request('sessions.acquire', {'namespace': 'default', 'externalKey': 'x',
            'profile': 'tasks', 'createIfMissing': True}, owner='fixture-denied')['ok'])
        self.assertFalse(self.request('sessions.acquire', {'namespace': 'default', 'externalKey': 'x',
            'profile': 'missing', 'createIfMissing': True})['ok'])
        self.assertFalse(self.request('sessions.acquire', {'namespace': 'default', 'externalKey': 'x',
            'profile': 'tasks', 'createIfMissing': True, 'workspace': str(self.base)})['ok'])

    def test_busy_submit_is_a_separate_run_with_scoped_replies_and_wait(self):
        owned = self.acquire()
        handle = owned['handle']
        self.result('sessions.subscribe', {'handle': handle})
        one = self.result('sessions.submit', {'handle': handle, 'requestId': 'first', 'content': 'one'})
        two = self.result('sessions.submit', {'handle': handle, 'requestId': 'second', 'content': 'two'})
        self.assertEqual((one['disposition'], two['disposition']), ('started', 'queued'))
        self.assertNotEqual(one['runId'], two['runId'])
        self.assertEqual(len(self.commands), 1)
        waiter = self.request('sessions.wait', {'handle': handle, 'runId': two['runId']}, wait=False)
        self.app.processEvents()
        self.assertNotIn(waiter, self.answers)
        record = self.b._pool.find(owned['sessionId'])
        self.finish(record, 'first reply')
        pump_until(self.app, lambda: len(self.commands) == 2, 'Queued run did not start')
        self.assertEqual([row[2]['text'] for row in self.commands], ['one', 'two'])
        self.finish(record, 'second reply')
        terminal = pump_until(self.app, lambda: self.answers.get(waiter), 'Run waiter did not finish')
        self.assertTrue(terminal['ok'], terminal)
        self.assertEqual(terminal['result']['status'], 'completed')
        ends = [event for event in self.events(handle) if event['type'] == 'turn_end']
        self.assertEqual([event['runId'] for event in ends], [one['runId'], two['runId']])
        for event, text in zip(ends, ('first reply', 'second reply')):
            self.assertIn(text, json.dumps(event))
            self.assertEqual(event['sessionId'], owned['sessionId'])
        self.assertIs(self.b._view, self.selected)

    def test_burst_spool_preserves_plugin_delta_boundaries_before_assistant_and_turn_end(self):
        owned = self.acquire()
        handle = owned['handle']
        self.result('sessions.subscribe', {'handle': handle})
        run = self.result('sessions.submit', {'handle': handle, 'requestId': 'burst', 'content': 'test'})
        record = self.b._pool.find(owned['sessionId'])
        record.phase = 'running'
        output = PiOutput(record)
        self.addCleanup(output.close)
        output.pending.extend([b'{"type":"assistant_start"}', b'{"type":"delta","text":"A"}',
                               b'{"_umekoChunkSizes":[2,1],"type":"delta","text":"BCD"}'])
        self.b._pool._dispatch(record, record.process, output.take())
        self.emit(record, {'type': 'message', 'role': 'assistant', 'text': 'ABCD'})
        self.emit(record, {'type': 'done'})
        events = [e for e in self.events(handle) if e.get('runId') == run['runId']]
        self.assertEqual([e['type'] for e in events], ['stream_delta'] * 3 + ['assistant_text', 'turn_end'])
        self.assertEqual([e['text'] for e in events[:3]], ['A', 'BC', 'D'])

    def test_cancel_queued_run_has_its_own_terminal_and_never_executes(self):
        owned = self.acquire()
        handle = owned['handle']
        first = self.result('sessions.submit', {'handle': handle, 'requestId': 'one', 'content': 'one'})
        second = self.result('sessions.submit', {'handle': handle, 'requestId': 'two', 'content': 'two'})
        self.result('sessions.cancel', {'handle': handle, 'runId': second['runId']})
        terminal = self.result('sessions.wait', {'handle': handle, 'runId': second['runId']})
        self.assertEqual(terminal['status'], 'cancelled')
        self.finish(self.b._pool.find(owned['sessionId']), 'first reply')
        self.assertEqual(len(self.commands), 1)
        self.assertEqual(self.result('sessions.wait', {'handle': handle, 'runId': first['runId']})['status'], 'completed')
        self.result('sessions.release', {'handle': handle})
        self.assertFalse(self.request('sessions.history', {'handle': handle})['ok'])

    def test_queued_turn_reapplies_the_current_desktop_tool_ceiling(self):
        profile = self.b.store.data['pluginSessionProfiles']['fixture-channel']['tasks']
        profile['tools'] = ['read', 'write']
        owned = self.acquire()
        handle = owned['handle']
        record = self.b._pool.find(owned['sessionId'])
        self.result('sessions.submit', {'handle': handle, 'requestId': 'first', 'content': 'first'})
        self.result('sessions.submit', {'handle': handle, 'requestId': 'queued', 'content': 'queued'})
        self.assertEqual(record._plugin_policy['allowedTools'], ['read', 'write'])
        profile['tools'] = ['read']
        self.finish(record, 'first reply')
        pump_until(self.app, lambda: len(self.commands) == 2, 'Queued turn did not start')
        self.assertEqual(record._plugin_policy['allowedTools'], ['read'])

    def test_desktop_operation_changes_only_the_profile_model_at_the_next_input(self):
        self.b.store.data['providers'][0]['models'].append({'upstream': 'test-model-b', 'alias': 'test-model-b'})
        owned = self.acquire()
        handle = owned['handle']
        record = self.b._pool.find(owned['sessionId'])
        self.result('sessions.submit', {'handle': handle, 'requestId': 'first', 'content': 'first'})
        self.assertEqual(record.model, 'test-model')
        profile = self.b.store.data['pluginSessionProfiles']['fixture-channel']['tasks']
        approved = dict(profile)
        control = self.b._umeko_control

        def change(**arguments):
            return control.execute({'operation': 'pluginSessions.setModel',
                'arguments': {'plugin': 'fixture-channel', 'profile': 'tasks', **arguments}})

        result = change(model='test-model-b')
        self.assertTrue(result['ok'], result)
        self.assertEqual(profile, {**approved, 'model': 'test-model-b', 'provider': 'test-provider'})
        persisted = json.loads((self.b.store.directory / 'settings.json').read_text(encoding='utf-8'))
        self.assertEqual(persisted['pluginSessionProfiles']['fixture-channel']['tasks'], profile)
        self.assertEqual(record.model, 'test-model')  # The running turn keeps its model.
        self.finish(record, 'first reply')
        self.result('sessions.submit', {'handle': handle, 'requestId': 'second', 'content': 'second'})
        self.assertEqual((record.model, record.provider), ('test-model-b', 'test-provider'))
        for arguments in ({'model': 'test-model', 'tools': ['read', 'write']}, {'model': 'test-model', 'permissionMode': 'auto'},
                          {'model': 'test-model', 'allowApprovals': False}, {'model': 'missing-model'},
                          {'model': 'test-model', 'provider': 'missing-provider'}, {'profile': 'missing', 'model': 'test-model'},
                          {'plugin': 'fixture-missing', 'model': 'test-model'}):
            self.assertFalse(change(**arguments)['ok'], arguments)
        self.assertEqual(profile, {**approved, 'model': 'test-model-b', 'provider': 'test-provider'})
        self.assertEqual(set(self.b.store.data['pluginSessionProfiles']), {'fixture-channel', 'fixture-other'})
        self.assertEqual(set(self.b.store.data['pluginSessionProfiles']['fixture-channel']), {'tasks'})

    def test_profile_reasoning_applies_on_acquire_and_queued_next_input(self):
        from app.plugin_sessions import set_profile_model
        self.b.store.data['providers'][0]['models'][0].update(
            reasoningLevels=['low', 'high'], reasoningLevelsAuto=False)
        profile = self.b.store.data['pluginSessionProfiles']['fixture-channel']['tasks']
        profile['reasoningEffort'] = 'low'
        with patch.object(self.b._pool, 'write') as write:
            owned = self.acquire()
            record = self.b._pool.find(owned['sessionId'])
            self.assertEqual(record.reasoning_effort, 'low')
            write.assert_not_called()  # The native process has not been created yet.
            self.assertEqual(self.b.store.data['sessionMeta'][record.id]['reasoningEffort'], 'low')
            record.process = SimpleNamespace(write=lambda value: None)
            record.ready = True
            self.addCleanup(setattr, record, 'process', None)
            write.reset_mock()
            handle = owned['handle']
            self.result('sessions.submit', {'handle': handle, 'requestId': 'first', 'content': 'first'})
            set_profile_model(self.b, 'fixture-channel', 'tasks', reasoningEffort='high')
            queued = self.result('sessions.submit', {'handle': handle, 'requestId': 'second', 'content': 'second'})
            self.assertEqual(queued['disposition'], 'queued')
            self.assertEqual(record.reasoning_effort, 'low')
            write.assert_not_called()
            self.finish(record, 'first reply')
            pump_until(self.app, lambda: len(self.commands) == 2, 'Queued reasoning update did not start')
            self.assertEqual(record.reasoning_effort, 'high')
            write.assert_called_once_with(record, {'type': 'reasoning_effort', 'value': 'high'})
            self.finish(record, 'second reply')

    def approval(self, record, identifier):
        event = {'type': 'ui_request', 'id': identifier, 'method': 'confirm',
            'title': 'Fixture permission', 'message': 'Allow offline fixture tool?'}
        self.emit(record, event)
        return event

    def test_plugin_approval_answer_is_scoped_and_duplicate_or_late_replies_are_rejected(self):
        owned, unrelated = self.acquire(), self.acquire('unrelated')
        handle, other = owned['handle'], unrelated['handle']
        self.result('approvals.registerHandler', {'handle': handle})
        self.result('approvals.registerHandler', {'handle': other})
        run = self.result('sessions.submit', {'handle': handle, 'requestId': 'approval', 'content': 'ask'})
        record = self.b._pool.find(owned['sessionId'])
        with patch.object(self.b._pool, 'write') as write:
            self.approval(record, 'approve-one')
            requests = [event for event in self.events(handle) if event['type'] == 'approval_request']
            self.assertEqual(requests[-1]['runId'], run['runId'])
            self.assertFalse(record.approval)
            self.assertFalse(self.result('approvals.respond', {'handle': other,
                'requestId': 'approve-one', 'decision': 'allow'})['accepted'])
            self.assertTrue(self.result('approvals.respond', {'handle': handle,
                'requestId': 'approve-one', 'decision': 'allow'})['accepted'])
            write.assert_called_once_with(record, {'type': 'ui_response', 'id': 'approve-one', 'value': True})
            self.assertFalse(self.result('approvals.respond', {'handle': handle,
                'requestId': 'approve-one', 'decision': 'deny'})['accepted'])
            self.assertEqual(write.call_count, 1)
        self.assertIs(self.b._view, self.selected)

    def test_unhandled_and_grace_timeout_use_normal_desktop_approval_then_deadline_denies(self):
        owned = self.acquire()
        handle = owned['handle']
        record = self.b._pool.find(owned['sessionId'])
        self.result('approvals.registerHandler', {'handle': handle})
        service = self.m._host_services._sessions
        with patch.object(self.b._pool, 'write') as write:
            event = self.approval(record, 'unhandled')
            self.assertTrue(self.result('approvals.respond', {'handle': handle,
                'requestId': 'unhandled', 'decision': 'unhandled'})['accepted'])
            self.assertEqual(record.approval, event)
            self.assertIs(self.b._view, self.selected)
            self.b._view = record  # Simulate the user selecting the waiting native chat.
            self.assertEqual(self.b.pendingApproval, event)
            service.approvals['unhandled']['deadline'].timeout.emit()
            self.assertFalse(self.b.pendingApproval)
            self.assertEqual(write.call_args.args[1], {'type': 'ui_response', 'id': 'unhandled', 'value': False})
            self.b._view = self.selected
            event = self.approval(record, 'grace')
            service.approvals['grace']['grace'].timeout.emit()
            self.assertEqual(record.approval, event)
            self.assertFalse(self.result('approvals.respond', {'handle': handle,
                'requestId': 'grace', 'decision': 'allow'})['accepted'])
            service.approvals['grace']['deadline'].timeout.emit()

    def test_profile_approval_default_is_desktop_only(self):
        self.b.store.data['pluginSessionProfiles']['fixture-channel']['tasks'].pop('allowApprovals')
        owned = self.acquire()
        handle = owned['handle']
        self.assertFalse(self.request('approvals.registerHandler', {'handle': handle})['ok'])
        record = self.b._pool.find(owned['sessionId'])
        with patch.object(self.b._pool, 'write'):
            event = self.approval(record, 'desktop-only')
            self.assertEqual(record.approval, event)
            self.assertFalse(any(row['type'] == 'approval_request' for row in self.events(handle)))
            self.m._host_services._sessions.approvals['desktop-only']['deadline'].timeout.emit()

    def test_plugin_session_cannot_gain_a_whole_session_dangerous_approval(self):
        owned = self.acquire()
        record = self.b._pool.find(owned['sessionId'])
        meta = self.b.store.data['sessionMeta'][record.id]
        meta['dangerousAllowed'] = True  # Even an older persisted grant is ineffective.
        self.assertFalse(self.b._dangerous_allowed(record))
        self.b._view = record
        record.approval = {'id': 'dangerous', 'method': 'confirm', 'dangerCategory': 1}
        try:
            self.assertFalse(self.b.dangerousAllowed)
            self.assertFalse(self.b.canGrantDangerousApproval)
            meta.pop('dangerousAllowed')
            self.b.grantDangerousApproval()
            self.assertNotIn('dangerousAllowed', meta)
            self.assertEqual(record.approval['id'], 'dangerous')
        finally:
            record.approval = {}
            self.b._view = self.selected

    def test_handler_stop_preserves_desktop_approval_and_cancels_only_queued_run(self):
        owned = self.acquire()
        handle = owned['handle']
        self.result('approvals.registerHandler', {'handle': handle})
        first = self.result('sessions.submit', {'handle': handle, 'requestId': 'active', 'content': 'active'})
        queued = self.result('sessions.submit', {'handle': handle, 'requestId': 'queued', 'content': 'queued'})
        record = self.b._pool.find(owned['sessionId'])
        service = self.m._host_services._sessions
        with patch.object(self.b._pool, 'write') as write:
            event = self.approval(record, 'handler-stopped')
            self.m._host_services.stop('fixture-channel')
            self.assertEqual(record.approval, event)
            self.assertIs(self.b._view, self.selected)
            self.assertNotIn(handle, service.handles)
            self.assertEqual(service.runs[queued['runId']]['status'], 'cancelled')
            self.assertEqual(service.runs[first['runId']]['status'], 'running')
            self.assertEqual(service.active[record.key], first['runId'])
            write.assert_not_called()
            service.approvals['handler-stopped']['deadline'].timeout.emit()
            write.assert_called_once_with(record, {
                'type': 'ui_response', 'id': 'handler-stopped', 'value': False})
            self.assertFalse(record.approval)
            self.emit(record, {'type': 'done'})
            self.assertEqual(service.runs[first['runId']]['status'], 'completed')
            self.assertNotIn(record.key, service.active)
            self.assertEqual(len(self.commands), 1)


if __name__ == '__main__':
    unittest.main()
