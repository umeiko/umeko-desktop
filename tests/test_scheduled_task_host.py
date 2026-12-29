"""Native timers retain the original target and check availability on delivery."""
from pathlib import Path
from types import SimpleNamespace
import unittest
from PySide6.QtCore import QCoreApplication, QObject, Signal
from app.pi_sessions import SessionState
from app.scheduled_task_host import ScheduledTaskHost


class Pool(QObject):
    event = Signal(object, object)
    def __init__(self, record):
        super().__init__();self.records = {record.key: record};self.writes = []
    def find(self, identifier):return next((r for r in self.records.values() if r.id == identifier), None)
    def write(self, record, value):self.writes.append((record, value))


class ScheduledTaskHostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.app = QCoreApplication.instance() or QCoreApplication([])
    def setUp(self):
        self.record = SessionState(id='one', workspace='/one')
        self.pool = Pool(self.record)
        self.dispatched = []
        self.bus = SimpleNamespace(active=True, agents={'a'*32:{'name':'First'}, 'b'*32:{'name':'Other'}}, records={}, requests={})
        def dispatch(operation, args, caller, *, timer_run_id):
            self.dispatched.append((operation, args, caller, timer_run_id));key='request-one'
            self.bus.requests[key] = {'status':'queued'}
            return {'requestId':key}
        self.bus.execute = dispatch
        self.commands = []
        self.b = SimpleNamespace(_pool=self.pool, _command_pi=lambda *args, **kw:self.commands.append((args,kw)) or True)
        self.m = SimpleNamespace(entries={'scheduled-tasks':{'builtin':True}}, global_agents=self.bus)
        self.host = ScheduledTaskHost(SimpleNamespace(m=self.m, b=self.b))
        self.source = {'id':self.record.id, 'token':self.record.key, 'workspace':self.record.workspace}
    def request(self, operation, args, source=None):
        return self.host.request({'widget':'scheduled-tasks', 'operation':'scheduledTasks.'+operation,
                                  'arguments':args, 'session':source or self.source, 'page':False})
    def trigger(self, key='c'*32, target='main'):
        return self.request('trigger', {'run_id':key, 'target':target, 'text':'Check progress'})

    def test_old_briefing_timer_checks_are_updated_at_delivery_without_rewriting_custom_text(self):
        from app.cowork_briefing import (BRIEFING_NETWORK_CHECK, BRIEFING_NETWORK_CHECK_ZH,
                                         _OLD_CHECK_EN, _OLD_CHECK_ZH, current_briefing_wake)
        self.record.cowork = 'briefing'
        self.b.cowork = SimpleNamespace(profiles={'briefing': {'typeId': 'briefing'}})
        for key, prefix, old, new in (
            ('e', '[Scheduled Umeko DAILY] ', _OLD_CHECK_EN + ' After verification, run ', BRIEFING_NETWORK_CHECK + ' Run '),
            ('f', '【定时出刊 · Umeko DAILY】', _OLD_CHECK_ZH + '验证通过后运行 ', BRIEFING_NETWORK_CHECK_ZH + '运行 '),
        ):
            tail = '`fetch_briefing.py --config sources.json` Keep my custom instructions.'
            self.request('trigger', {'run_id': key * 32, 'target': 'main', 'text': prefix + old + tail})
            delivered = self.commands[-1][1]['notification']['message']
            self.assertEqual(delivered, prefix + new + tail)
            self.assertEqual(current_briefing_wake(delivered), delivered)
            self.assertEqual(current_briefing_wake(old + tail), old + tail)

    def test_timer_defers_until_stop_finishes_and_settles_cancelled_receipts(self):
        for index, warm in enumerate((True, False)):
            record = self.record
            record.process, record.ready = object() if warm else None, warm
            record.phase, record.cancelled = 'running', True
            key = str(index)*32
            self.trigger(key)
            self.assertFalse(self.pool.writes or self.commands)
            record.phase = 'idle'
            self.pool.event.emit(record, {'type':'done' if warm else 'exit'})
            self.app.processEvents()
            self.assertEqual(self.commands.pop()[1]['notification']['id'], key)
            self.pool.event.emit(record, {'type':'widget_delivery','id':key,'status':'delivered'})
            self.assertEqual(self.host.jobs[key]['state'], 'delivered')
            key = str(index+2)*32
            self.trigger(key)
            self.assertEqual(self.commands.pop()[1]['notification']['id'], key)
            self.pool.event.emit(record, {'type':'widget_delivery','id':key,'status':'cancelled'})
            self.assertEqual(self.host.jobs[key]['state'], 'failed')

    def test_native_receipt_is_not_model_completion_and_duplicate_is_not_resent(self):
        self.assertEqual(self.trigger()['state'], 'queued')
        self.trigger()
        self.assertEqual(len(self.commands), 1)
        wrong = SessionState(id='two', workspace='/two')
        self.host.observe(wrong, {'type':'widget_delivery','id':'c'*32,'status':'delivered'})
        self.assertEqual(self.request('status', {'run_ids':['c'*32]})['runs'][0]['state'], 'queued')
        self.host.observe(self.record, {'type':'widget_delivery','id':'c'*32,'status':'delivered'})
        self.assertEqual(self.request('status', {'run_ids':['c'*32]})['runs'][0]['state'], 'delivered')

    def test_all_global_targets_and_deleted_target_checked_at_delivery(self):
        self.assertEqual([row['id'] for row in self.request('targets', {})['targets']], ['main','agent:'+'a'*32,'agent:'+'b'*32])
        self.trigger(target='agent:'+'a'*32)
        self.assertIs(self.dispatched[0][2], self.record)
        self.assertEqual(self.dispatched[0][3], 'c' * 32)
        self.bus.requests['request-one']['status'] = 'running'
        self.assertEqual(self.request('status', {'run_ids':['c'*32]})['runs'][0]['state'], 'delivered')
        del self.bus.agents['a'*32]
        with self.assertRaises(ValueError):self.trigger('d'*32, 'agent:'+'a'*32)
        self.assertEqual(len(self.dispatched), 1)

    def test_other_conversation_and_changed_workspace_cannot_access_a_run(self):
        self.trigger()
        other = SessionState(id='two', workspace='/two')
        self.pool.records[other.key] = other
        with self.assertRaises(ValueError):
            self.request('status', {'run_ids':['c'*32]}, {'id':other.id,'token':other.key,'workspace':other.workspace})
        self.record.workspace='/changed'
        with self.assertRaises(ValueError):self.trigger('d'*32)

    def test_native_identity_can_be_recaptured_after_restart_without_opening_foreground(self):
        self.record.key = 'new-process-token'
        self.pool.records = {self.record.key:self.record}
        self.trigger()
        self.assertIs(self.commands[0][0][1], self.record)
        self.assertEqual(self.host.capture(self.source)['token'], 'new-process-token')

    def test_native_delivery_honors_existing_concurrency_capacity(self):
        for index in range(8):
            record = SessionState(id=str(index), workspace='/other', phase='running')
            self.pool.records[record.key] = record
        with self.assertRaisesRegex(ValueError, 'capacity'):self.trigger()
        self.assertEqual(self.commands, [])
