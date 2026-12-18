"""Remote calls run off the UI thread and late answers never reach another session."""
from __future__ import annotations

import os
import sys
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer

from app.remote_requests import RemoteRequests


class _FakeExecutor:
    def __init__(self):
        self.gates = {}
        self.threads = []

    def execute(self, session, operation, args):
        self.threads.append(threading.current_thread() is threading.main_thread())
        gate = self.gates.get(args.get('path'))
        if gate is not None:
            gate.wait(5)
        if args.get('path') == 'boom':
            raise OSError('connection lost')
        return {'ok': True, 'path': args.get('path'), 'workspace': session.get('workspace')}


class RemoteRequestsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.executor = _FakeExecutor()
        self.requests = RemoteRequests(executor=self.executor)
        self.done = []
        self.requests.finished.connect(lambda *row: self.done.append(row))

    def tearDown(self):
        self.requests.close()

    def wait_for(self, count, timeout_ms=3000):
        loop = QEventLoop()
        timer = QTimer(); timer.setSingleShot(True); timer.timeout.connect(loop.quit); timer.start(timeout_ms)
        poll = QTimer(); poll.timeout.connect(lambda: loop.quit() if len(self.done) >= count else None); poll.start(5)
        loop.exec()
        poll.stop(); timer.stop()

    def settle(self, ms=150):
        loop = QEventLoop(); QTimer.singleShot(ms, loop.quit); loop.exec()

    def test_result_arrives_on_ui_thread_with_ids(self):
        main_thread = threading.current_thread()
        seen = []
        self.requests.finished.connect(lambda *row: seen.append(threading.current_thread() is main_thread))
        request_id = self.requests.execute('preview', 'session-a', {'workspace': 'W'}, 'workspace.previewFile', {'path': 'a.py'})
        self.wait_for(1)
        self.assertEqual(self.done, [('preview', request_id, 'session-a', {'ok': True, 'path': 'a.py', 'workspace': 'W'})])
        self.assertEqual(self.executor.threads, [False])
        self.assertEqual(seen, [True])
        self.assertFalse(self.requests.pending('preview', 'session-a'))

    def test_superseded_request_is_dropped(self):
        gate = threading.Event()
        self.executor.gates['slow.py'] = gate
        self.requests.execute('preview', 's1', {}, 'workspace.previewFile', {'path': 'slow.py'})
        newer = self.requests.execute('preview', 's1', {}, 'workspace.previewFile', {'path': 'fast.py'})
        self.wait_for(1)
        gate.set()
        self.settle()
        self.assertEqual([(row[1], row[3]['path']) for row in self.done], [(newer, 'fast.py')])

    def test_other_session_requests_are_independent(self):
        gate = threading.Event()
        self.executor.gates['a.py'] = gate
        first = self.requests.execute('info', 'session-a', {}, 'workspace.stat', {'path': 'a.py'})
        second = self.requests.execute('info', 'session-b', {}, 'workspace.stat', {'path': 'b.py'})
        self.wait_for(1)
        gate.set()
        self.wait_for(2)
        self.assertEqual({(row[1], row[2]) for row in self.done}, {(first, 'session-a'), (second, 'session-b')})

    def test_cancel_drops_late_answer(self):
        gate = threading.Event()
        self.executor.gates['late.py'] = gate
        self.requests.execute('info', 's1', {}, 'workspace.stat', {'path': 'late.py'})
        self.requests.cancel('info', 's1')
        gate.set()
        self.settle()
        self.assertEqual(self.done, [])

    def test_exception_becomes_error_result(self):
        self.requests.execute('info', 's1', {}, 'workspace.stat', {'path': 'boom'})
        self.wait_for(1)
        self.assertEqual(self.done[0][3], {'ok': False, 'error': 'connection lost'})

    def test_closed_helper_delivers_nothing(self):
        gate = threading.Event()
        self.executor.gates['x'] = gate
        self.requests.execute('info', 's1', {}, 'workspace.stat', {'path': 'x'})
        self.requests.close()
        gate.set()
        self.settle()
        self.assertEqual(self.done, [])

    def test_submit_runs_arbitrary_callable(self):
        request_id = self.requests.submit('home', 'env', lambda: {'ok': True, 'home': '/home/umeko-dev'})
        self.wait_for(1)
        self.assertEqual(self.done, [('home', request_id, 'env', {'ok': True, 'home': '/home/umeko-dev'})])


if __name__ == '__main__':
    unittest.main()
