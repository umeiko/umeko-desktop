import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from PySide6.QtCore import QObject, QCoreApplication

from app.pi_sessions import PiSessionPool, SessionState
from app.session_requests import SessionRequests


class SessionRequestsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.host = host = QObject()
        host._closing = host.kernelBusy = False
        host._management_jobs = set()
        host._pool = PiSessionPool(host)
        host.store = SimpleNamespace(data={'sessionMeta':{}})
        self.a, self.b, self.other = [SessionState(id=key, title=key.upper()) for key in ('a', 'b', 'c')]
        for record in (self.a, self.b, self.other):
            host._pool.touch(record)
        self.sessions = {r.id:{'id':r.id, 'title':r.title, 'file':r.id+'.jsonl'} for r in (self.a, self.b, self.other)}
        host.sessionGroup = SimpleNamespace(sessions=lambda:self.sessions)
        host._command_pi = Mock(return_value=True)
        self.api = SessionRequests(host)
        self.addCleanup(self.api.timer.stop)

    def call(self, op, caller=None, reply=None, **args):
        return self.api.execute('sessions.'+op, args, caller or self.a, reply)

    def send(self, text='hello'):
        return self.call('send', id='b', text=text)['requestId']

    def test_request_waits_for_stop_and_reaches_final_answer(self):
        for warm in (False, True):
            self.b.process, self.b.ready = object() if warm else None, warm
            self.b.phase, self.b.cancelled = 'running', True
            identifier = self.send()
            self.api.drain()
            self.host._command_pi.assert_not_called()
            self.b.phase = 'idle'
            self.emit('done')
            self.api.drain()
            self.assertEqual(self.host._command_pi.call_args.kwargs['notification']['id'], identifier)
            self.b.cancelled = False
            self.emit('widget_delivery', id=identifier, status='delivered')
            self.emit('message', role='assistant', text='answer', stopReason='stop')
            self.emit('done')
            self.assertEqual(self.call('result', requestId=identifier)['result'], 'answer')
            self.host._command_pi.reset_mock()

    def test_busy_or_read_only_target_is_not_recovered(self):
        self.b.busy = True
        with self.assertRaises(ValueError):
            self.call('recover', id='b')
        self.b.busy = False
        self.b.agent_task_read_only = True
        with self.assertRaises(ValueError):
            self.call('recover', id='b')
        self.host._command_pi.assert_not_called()

    def test_automatic_limit_update_requires_explicit_budget(self):
        with self.assertRaises(ValueError):
            self.call('recover', id='b', saveAutomaticLimit=True)
        self.host._command_pi.assert_not_called()

    def emit(self, kind, **kwargs):
        self.host._pool.event.emit(self.b, dict(type=kind, **kwargs))

    def start(self):
        identifier = self.send()
        self.api.drain()
        self.emit('widget_delivery', id=identifier, status='delivered')
        return identifier

    def test_live_messages_need_individual_replies_and_never_capture_unrelated_text(self):
        self.b.phase, self.b.action = 'running', 'prompt'
        self.b.process, self.b.ready = Mock(), True
        self.host._pool.write = Mock()
        first, second = self.send(), self.send('second')
        self.api.drain()
        self.host._command_pi.assert_not_called()
        self.assertEqual(self.host._pool.write.call_count, 2)
        for call, rid in zip(self.host._pool.write.call_args_list, (first, second)):
            record, payload = call.args
            self.assertIs(record, self.b)
            self.assertEqual(payload['type'], 'widget-notify')
            note = payload['notification']
            self.assertTrue(note['afterTools'])
            self.assertEqual(note['id'], rid)
            self.assertIn('sessions.reply', note['message'])
            self.emit('widget_delivery', id=rid, status='queued')
            self.api.requests[rid].started -= 125
            self.api.drain()
            self.assertEqual(self.call('status', requestId=rid)['status'], 'starting')
            with self.assertRaises(ValueError):
                self.call('reply', self.b, requestId=rid, result='too early')
            self.emit('widget_delivery', id=rid, status='delivered')
        with self.assertRaises(ValueError):
            self.call('reply', self.other, requestId=first, result='foreign')
        self.call('reply', self.b, requestId=first, result='separate reply')
        with self.assertRaises(ValueError):
            self.call('reply', self.b, requestId=first, result='late')
        self.emit('message', role='assistant', text='original result', stopReason='stop')
        self.emit('done', action='prompt')
        self.assertEqual(self.call('result', requestId=first)['result'], 'separate reply')
        self.assertEqual(self.call('result', requestId=second)['status'], 'interrupted')
        self.assertNotIn('result', self.call('result', requestId=second))

    def test_insert_stop_and_transport_failure_do_not_leave_pending_replies(self):
        self.b.phase, self.b.action = 'running', 'prompt'
        self.b.process, self.b.ready = Mock(), True
        for outcome in ('failed', 'cancelled'):
            rid = self.send()
            self.api.drain()
            if outcome == 'failed':
                self.api.requests[rid].started -= 121
                self.api.drain()
            else:
                self.emit('widget_delivery', id=rid, status='queued')
                self.emit('done', action='prompt', stopped=True)
            self.emit('widget_delivery', id=rid, status='delivered')
            self.assertEqual(self.call('status', requestId=rid)['status'], outcome)
            with self.assertRaises(ValueError):
                self.call('reply', self.b, requestId=rid, result='late')

    def test_unready_target_waits_and_result_wait_is_nonblocking(self):
        self.b.phase = 'running'
        first = self.send()
        second = self.send('second')
        self.api.drain()
        self.host._command_pi.assert_not_called()
        self.assertEqual(self.call('status', id='b')['status'], 'running')
        self.emit('message', role='assistant', text='previous reply', stopReason='stop')
        self.b.phase = 'idle'
        self.api.drain()
        self.assertEqual(self.host._command_pi.call_args.kwargs['notification']['id'], first)
        self.emit('widget_delivery', id=first, status='delivered')
        self.b.approval = {'id':'approval'}
        self.assertEqual(self.call('status', requestId=first)['status'], 'waiting_approval')
        self.b.approval = {}
        self.emit('message', role='assistant', text='tool preface', stopReason='toolUse')
        self.assertNotIn('result', self.call('result', requestId=first))
        reply = Mock()
        self.assertIsNone(self.call('result', requestId=first, waitSeconds=5, reply=reply))
        self.api.drain()
        reply.assert_not_called()
        self.emit('message', role='assistant', text='final answer', stopReason='stop')
        self.emit('done')
        self.api.drain()
        self.assertEqual(reply.call_args.args[0]['result'], 'final answer')
        self.assertEqual(self.host._command_pi.call_args.kwargs['notification']['id'], second)
        self.assertNotIn('result', self.call('result', requestId=second))

    def test_reverse_request_can_wake_a_stopped_sender_with_outstanding_work(self):
        original = self.start()
        reply = Mock()
        self.call('result', requestId=original, waitSeconds=30, reply=reply)
        self.a.cancelled, self.a.stop_state = True, 'stopped'
        self.api.observe(self.a, {'type':'done'})
        self.assertFalse(self.api.waiters)
        reverse = self.call('send', self.b, id='a', text='new work')
        self.api.drain()
        self.assertEqual(self.host._command_pi.call_args.args[1], self.a)
        self.assertEqual(self.host._command_pi.call_args.kwargs['notification']['id'], reverse['requestId'])
        self.assertEqual(self.call('status', requestId=original)['status'], 'running')

    def test_reciprocal_messages_can_queue_but_do_not_block_each_other(self):
        first = self.send()
        second = self.call('send', self.b, id='a', text='new question')['requestId']
        self.assertIsNone(self.call('result', requestId=first, waitSeconds=30, reply=Mock()))
        result = self.call('result', self.b, requestId=second, waitSeconds=30, reply=Mock())
        self.assertEqual(result['status'], 'queued')
        self.assertEqual(len(self.api.waiters), 1)

    def test_burst_does_not_drop_active_requests_at_history_limit(self):
        identifiers = [self.send(str(i)) for i in range(130)]
        self.api.drain()
        self.assertEqual(self.host._command_pi.call_count, 1)
        self.assertEqual(self.call('status', requestId=identifiers[0])['status'], 'starting')
        self.assertEqual(self.call('status', requestId=identifiers[-1])['status'], 'queued')

    def test_self_and_foreign_queries_are_rejected(self):
        identifier = self.send()
        with self.assertRaises(ValueError):
            self.call('send', id='a', text='self')
        with self.assertRaises(ValueError):
            self.call('result', self.other, requestId=identifier)
        self.b.terminal_owned = True
        self.api.drain()
        self.assertEqual(self.call('result', requestId=identifier)['status'], 'failed')
        self.host._command_pi.assert_not_called()
        self.a.global_agent = 'global'
        with self.assertRaises(ValueError):
            self.call('send', id='c', text='global')

    def test_steering_never_returns_an_unrelated_answer(self):
        request = self.start()
        self.emit('user_start', text='private question')
        self.emit('message', role='assistant', text='private answer', stopReason='stop')
        self.emit('done')
        result = self.call('result', requestId=request)
        self.assertEqual(result['status'], 'interrupted')
        self.assertNotIn('result', result)

    def test_stop_and_exit(self):
        request = self.start()
        self.b.cancelled = True
        self.emit('done')
        self.assertEqual(self.call('status', requestId=request)['status'], 'cancelled')
        self.b.cancelled = False
        request = self.start()
        self.emit('exit')
        self.assertEqual(self.call('status', requestId=request)['status'], 'failed')

    def test_expired_delivery_and_wait_do_not_resend(self):
        identifier = self.send()
        self.api.drain()
        self.api.requests[identifier].started -= 121
        self.api.drain()
        self.assertEqual(self.call('status', requestId=identifier)['status'], 'failed')
        self.assertFalse(self.api.running)
        identifier = self.start()
        reply = Mock()
        self.call('result', requestId=identifier, waitSeconds=2, reply=reply)
        self.b.approval = {'id':'ask'}
        self.api.drain()
        self.assertEqual(reply.call_args.args[0]['status'], 'waiting_approval')
        self.assertFalse(self.call('status', requestId=identifier)['done'])
        self.assertEqual(self.host._command_pi.call_count, 2)

    def test_cold_target_uses_saved_settings_and_does_not_read_history_on_ui_thread(self):
        self.host._pool.records.pop(self.b.key)
        self.host._saved_pi_record = Mock(return_value=self.b)
        request = self.start()
        self.host._saved_pi_record.assert_called_once_with(self.sessions['b'], read_transcript=False)
        self.assertEqual(self.call('status', requestId=request)['status'], 'running')
        self.emit('message', role='assistant', text='done', stopReason='stop')
        self.emit('done')
        self.assertEqual(self.call('result', requestId=request)['result'], 'done')

    def test_other_ordinary_chat_can_recover_a_cold_node_without_diagnostic_grant(self):
        self.host._pool.records.pop(self.b.key)
        self.host._saved_pi_record = Mock(return_value=self.b)
        token = self.call('recover', id='b', contextWindow=16384)['requestId']
        self.host._saved_pi_record.assert_called_once_with(self.sessions['b'], read_transcript=False)
        self.host._command_pi.assert_called_once_with('compact', self.b, recovery={
            'id': 'b', 'window': 16384})
        self.emit('compaction_event', state='success', window=16384, verified=True)
        self.emit('done', action='compact')
        self.assertIn('通过原模型验证', self.call('result', requestId=token)['result'])
        self.assertFalse(self.api.pending_limits)

    def test_unverified_receipt_cannot_report_recovery(self):
        token = self.call('recover', id='b')['requestId']
        self.emit('compaction_event', state='success')
        self.emit('done', action='compact')
        self.assertEqual('failed', self.call('result', requestId=token)['status'])

    def test_recovery_limits_apply_after_idle_without_overwriting_manual_edits(self):
        for manual in [False, True]:
            model = dict(alias=self.b.model, contextWindowAuto=True, contextWindow=128000)
            self.host.store.data['providers'] = [dict(id=self.b.provider, models=[model])]
            self.host.store.save = Mock()
            self.host.changed = Mock()
            self.host._models_busy = Mock(return_value=True)
            self.call('recover', id='b', contextWindow=16384, saveAutomaticLimit=True)
            self.emit('compaction_event', state='success', window=16384, verified=True, confirmedLimit=True)
            self.emit('done', action='compact')
            self.api.drain()
            self.assertEqual(model['contextWindow'], 128000)
            if manual:
                model.update(contextWindowAuto=False, contextWindow=64000)
            self.host._models_busy.return_value = False
            self.api.drain()
            self.assertEqual(model['contextWindow'], 64000 if manual else 16384)
            self.assertEqual(self.host.store.save.call_count, 0 if manual else 1)
