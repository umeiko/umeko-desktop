"""Exercise phased desktop startup with real subprocesses and isolated state."""
import json
from pathlib import Path
import sys
import tempfile
import time
import traceback
from types import SimpleNamespace
import unittest

from PySide6.QtCore import QCoreApplication, QEventLoop, QLockFile, QTimer

from app.startup_scheduler import StartupScheduler
from app.desktop_plugins import DesktopPlugins

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
sys.path.insert(0, str(ROOT / 'umeko-plugins/scheduled-tasks/scripts'))
from test_desktop_plugins import Host
from scheduled_tasks import Schedule, ScheduledTasks


class ActivationTests(unittest.TestCase):
    def setUp(self):
        self.app = QCoreApplication.instance() or QCoreApplication([])
        self.callback_errors = []
        self.addCleanup(setattr, sys, 'excepthook', sys.excepthook)
        sys.excepthook = lambda *exc: self.callback_errors.append(''.join(traceback.format_exception(*exc)))
        self.addCleanup(self.check_callbacks)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.host = Host(Path(temp.name))
        self.scheduler = self.host._startup_scheduler = StartupScheduler(self.host)
        self.addCleanup(self.scheduler.close)
        self.state = self.host.store.directory / 'desktop-plugins/state/scheduled-tasks/application'
        self.responses = {}

    def check_callbacks(self):
        self.app.processEvents()
        self.assertFalse(self.callback_errors, self.callback_errors)

    def start(self):
        self.manager = m = DesktopPlugins(self.host)
        self.addCleanup(m.close)
        m.response.connect(lambda k, v: self.responses.update({k: v}))
        self.scheduler.run_now('desktop_plugin_workers')
        m._load_review_cards()
        return m

    def until(self, predicate):
        loop = QEventLoop()
        timer = QTimer(loop)
        def check():
            if self.callback_errors or predicate():
                loop.quit()
        timer.timeout.connect(check)
        timer.start(10)
        QTimer.singleShot(8000, loop, loop.quit)
        try:
            loop.exec()
        finally:
            timer.stop()
            timer.timeout.disconnect(check)
        self.assertTrue(predicate(), self.manager.status)

    def result(self, key):
        self.assertTrue(key)
        self.until(lambda: key in self.responses)
        reply = self.responses.pop(key)
        self.assertTrue(reply['ok'], reply)
        return reply['result']

    def test_idle_start_and_two_calls_during_wake(self):
        m = self.start()
        self.host._view.title = 'Updated'
        m.synchronize()
        self.assertEqual(set(m.workers), {'desktop-pet', 'global-agents', 'scheduled-tasks'})
        for _ in range(10):
            self.assertTrue(m.openPage('terminal'))
            m.closePage()
        first = m.call_for('terminal', 'list', '{}', agent=True)
        worker = m.workers['terminal']
        second = m.call_for('terminal', 'list', '{}')
        self.assertIs(worker, m.workers['terminal'])
        self.assertEqual(worker['pending'], {first, second})
        events = [q for q in worker['queue'] if q['arguments'].get('name') == 'page.visibility']
        self.assertEqual([q['arguments']['data']['visible'] for q in events], [False])
        m._probe_idle('terminal', worker)
        self.assertNotIn('probe', worker)
        self.result(first)
        self.result(second)
        self.assertNotIn('terminal', m._failed_services)
        m.close()
        self.assertFalse(m.workers)
        self.assertFalse(m._retiring_workers)

    def test_startup_rpc_capacity_is_independent_of_events(self):
        m = self.start()
        m.start('terminal')
        for i in range(16):
            self.assertTrue(m.send('terminal', {'id': str(i), 'operation': 'event',
                                                'arguments': {'name': 'test', 'data': {}}}))
        calls = [m.call_for('terminal', 'list', '{}', agent=bool(i % 2)) for i in range(8)]
        self.assertEqual(m.call_for('terminal', 'list', '{}'), '')
        self.assertIn('队列已满', m.status)
        for key in calls:
            self.result(key)
        self.assertNotIn('terminal', m._failed_services)

    def test_menu_warmup_expires_without_opening_a_page(self):
        m = self.start()
        m.prepareSessionMenu()
        self.assertFalse(m.page)
        self.assertTrue({'terminal', 'change-review'}.isdisjoint(m.workers))
        self.until(lambda: {'terminal', 'change-review'}.issubset(m.workers))
        for name in ('terminal', 'change-review'):
            m.workers[name]['idle_timer'].setInterval(100)
        self.until(lambda: not {'terminal', 'change-review'}.intersection(m.workers))
        self.assertFalse(m._failed_services)

    def test_menu_click_starts_worker_before_delayed_warmup(self):
        m = self.start()
        m.prepareSessionMenu()
        self.assertTrue(m.openPage('terminal'))
        worker = m.workers['terminal']
        self.until(lambda: 'change-review' in m.workers and worker['ready'])
        self.assertIs(m.workers['terminal'], worker)
        self.assertFalse(worker['idle_timer'].isActive())

    def test_session_updates_do_not_extend_idle_or_cancel_probe(self):
        m = self.start()
        self.result(m.call_for('terminal', 'list', '{}'))
        worker = m.workers['terminal']
        timer = worker['idle_timer']
        timer.start(200)
        deadline = timer.timerId()
        for i in range(3):
            self.host._view.title = f'chat {i}'
            m.synchronize()
            self.assertEqual(timer.timerId(), deadline)
        key = m.call_for('terminal', 'list', '{}')
        self.assertNotEqual(timer.timerId(), deadline)
        self.result(key)
        self.assertIs(m.workers['terminal'], worker)
        self.assertTrue(timer.isActive())

        def update_chat():
            self.host._view.title += '.'
            m.synchronize()

        updates = QTimer(m)
        updates.timeout.connect(update_chat)
        updates.start(20)
        timer.timeout.connect(update_chat)  # Also sync while awaiting the idle reply.
        self.until(lambda: 'terminal' not in m.workers)
        updates.stop()
        self.assertFalse(m._failed_services)

    def test_open_close_reclaim_and_wake(self):
        m = self.start()
        for name, method in [('terminal', 'list'), ('change-review', 'cards')]:
            self.assertTrue(m.openPage(name))
            self.result(m.call_for(name, method, '{}'))
            w = m.workers[name]
            m._probe_idle(name, w)
            self.assertNotIn('probe', w)
            m.closePage()
            m._probe_idle(name, w)
            self.assertIn('probe', w)
            self.result(m.call_for(name, method, '{}'))
            self.assertIs(m.workers[name], w)
            w['idle_timer'].start(20)
            self.until(lambda: name not in m.workers)
            self.result(m.call_for(name, method, '{}'))
            self.assertIsNot(m.workers[name], w)

    def test_live_terminal_survives_idle(self):
        m = self.start()
        self.assertTrue(m.openPage('terminal'))
        terminal = self.result(m.call_for('terminal', 'create', '{}'))
        m.closePage()
        w = m.workers['terminal']
        m._probe_idle('terminal', w)
        self.until(lambda: 'probe' not in w)
        self.assertIs(m.workers['terminal'], w)
        args = json.dumps({'terminalId': terminal['id']})
        self.result(m.call_for('terminal', 'kill', args))
        m._probe_idle('terminal', w)
        self.until(lambda: 'terminal' not in m.workers)

    def test_natural_exit_rearms_idle_after_live_probe(self):
        m = self.start()
        self.assertTrue(m.openPage('terminal'))
        terminal = self.result(m.call_for('terminal', 'create', '{"profile":"cmd"}'))
        w = m.workers['terminal']
        command = (f'"{sys.executable}" -c "import time; time.sleep(1)" & exit'
                   if sys.platform == 'win32' else 'sleep 1 && exit')
        args = json.dumps({'terminalId': terminal['id'], 'command': command})
        self.result(m.call_for('terminal', 'run', args))
        w['idle_timer'].setInterval(100)
        m.closePage()
        self.until(lambda: not w['idle_timer'].isActive() and 'probe' not in w)
        self.assertIs(m.workers['terminal'], w)
        self.until(lambda: 'terminal' not in m.workers)
        self.assertNotIn('terminal', m._failed_services)

    def test_grant_keeps_exited_terminal_readable(self):
        m = self.start()
        self.assertTrue(m.openPage('terminal'))
        terminal = self.result(m.call_for('terminal', 'create', '{"profile":"cmd"}'))
        args = json.dumps({'terminalId': terminal['id']})
        self.result(m.call_for('terminal', 'attach', args))
        self.result(m.call_for('terminal', 'run', json.dumps({'terminalId': terminal['id'], 'command': 'exit'})))
        m.closePage()
        w = m.workers['terminal']
        deadline = time.monotonic() + 5
        while self.result(m.call_for('terminal', 'list', '{}'))['terminals'][0]['alive']:
            self.assertLess(time.monotonic(), deadline)
        m._probe_idle('terminal', w)
        self.until(lambda: 'probe' not in w)
        self.assertIs(m.workers['terminal'], w)
        self.result(m.call_for('terminal', 'read', args, agent=True))

    def test_background_review_preserves_live_diff(self):
        m = self.start()
        record = self.host._view
        path = Path(record.workspace) / 'example.txt'
        path.write_text('before\n')
        event = {'type': 'loop_review', 'loopId': 'turn'}
        self.host._pool.event.emit(record, dict(event, phase='begin', id='begin'))
        self.until(lambda: any(row['id'] == 'begin' for _, row in self.host._pool.writes))
        path.write_text('after\n')
        record.messages.append({'role': 'assistant', 'timestamp': 123, 'text': 'done'})
        self.host._pool.event.emit(record, dict(event, phase='finish', id='finish'))
        self.until(lambda: '123' in m.reviewCards)
        worker = m.workers['change-review']
        m._probe_idle('change-review', worker)
        self.assertIn('probe', worker)
        self.until(lambda: 'probe' not in worker)
        self.assertIs(m.workers['change-review'], worker)
        diff = self.result(m.call_for('change-review', 'diff', json.dumps({'path': path.name})))
        self.assertIn('-before', diff['text'])
        self.assertIn('+after', diff['text'])

    def test_empty_scheduler_stays_resident(self):
        self.state.mkdir(parents=True)
        ScheduledTasks(self.state / 'schedules.sqlite3')
        m = self.start()
        worker = m.workers['scheduled-tasks']
        self.assertTrue(m.openPage('scheduled-tasks'))
        self.until(lambda: worker['ready'])
        m.closePage()
        self.assertIs(m.workers['scheduled-tasks'], worker)
        self.assertNotIn('idle_timer', worker)

    def test_agent_creates_first_timer_without_page(self):
        m = self.start()
        args = {'name': 'Timer', 'message': 'Check progress',
                'schedule': {'frequency': 'interval', 'interval_value': 1, 'interval_unit': 'minutes'}}
        created = self.result(m.call_for('scheduled-tasks', 'create', json.dumps(args), agent=True))
        self.assertTrue(created['next_at'])
        self.assertFalse(m.page)
        self.until(lambda: self.host._view.id in m.scheduledSessions)

    def test_external_timer_wakes_without_page_and_releases_lock_at_close(self):
        # The scheduler keeps weak references to native session records.
        class Record(SimpleNamespace):
            pass

        record = Record(**vars(self.host._view))
        record.busy = record.ready = True
        record.process = object()
        self.host._view = self.host._pool.records[record.key] = record
        self.state.mkdir(parents=True)
        store = ScheduledTasks(self.state / 'schedules.sqlite3')
        m = self.start()
        self.until(lambda: m.workers['scheduled-tasks']['ready'])
        now = int(time.time())
        store.save(name='Timer', message='Check progress', enabled=True, now=now,
                   schedule=Schedule('interval', interval_value='1', anchor_at=now + 3 - 60),
                   source={'token': self.host._view.key, 'id': self.host._view.id,
                           'workspace': self.host._view.workspace})
        lock = QLockFile(str(self.state / 'scheduler.lock'))
        lock.setStaleLockTime(0)
        self.assertFalse(lock.tryLock(0))
        self.until(lambda: bool(self.host._pool.writes))
        (target, event), = self.host._pool.writes
        self.assertEqual(target, record.key)
        self.assertEqual(event['type'], 'widget-notify')
        self.assertEqual(event['notification']['message'], 'Check progress')
        self.assertTrue(event['notification']['wake'])
        m.close()
        self.assertTrue(lock.tryLock(0))
        lock.unlock()
