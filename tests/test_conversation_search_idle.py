"""Exercise the real Qt event loop and search process without desktop input."""
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
os.environ.setdefault('UMEKO_PET_TEST_MUTE', '1')

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QObject, QProcess, QTimer, Signal
from PySide6.QtWidgets import QApplication

from app.conversation_search import ConversationSearch
from app.windows_job import manage_qprocess


ROOT = Path(__file__).resolve().parents[1]


class Controller(QObject):
    searchVisibleChanged = Signal()
    ready = Signal(int, bool)
    toast = Signal(str)


class IdleSearchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.script = root / 'runtime/conversation-search.mjs'
        rg = root / 'runtime/releases/coding-1.5.2/bin' / ('rg.exe' if os.name == 'nt' else 'rg')
        rg.parent.mkdir(parents=True)
        bundled = ROOT / rg.relative_to(root)
        executable = bundled if bundled.is_file() else shutil.which('rg')
        if not executable:
            self.skipTest('requires ripgrep')
        shutil.copy(executable, rg)
        shutil.copy(ROOT / self.script.relative_to(root), self.script)
        history = root / 'history.jsonl'
        history.write_text(''.join(json.dumps({
            'type': 'message', 'id': str(i), 'parentId': str(i-1) if i else None,
            'message': {'role': role, 'content': text, 'timestamp': 1700000000000 + i},
        }) + '\n' for i, (role, text) in enumerate([
            ('user', 'first marker'), ('assistant', 'ignored marker'), ('user', 'last marker')
        ])), encoding='utf-8')
        c = self.controller = Controller()
        c.root = root
        c.sessionPreview = c
        c.cowork = SimpleNamespace(active=False)
        c.store = SimpleNamespace(directory=root, data={'projects': []})
        c._sessions = [dict(id='one', title='Fixture', file=str(history), workspace=str(root))]
        c._view = SimpleNamespace(id='one', loaded=True, transcript=None, messages=[], search_leaf='')
        c._pool = SimpleNamespace(find=lambda sid: c._view)
        self.model = ConversationSearch(c)
        self.addCleanup(self.shutdown)

    def shutdown(self):
        self.model.close()
        self.controller.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def until(self, condition, signal):
        loop = QEventLoop()
        deadline = QTimer(loop)
        deadline.setSingleShot(True)
        deadline.timeout.connect(loop.quit)
        signal.connect(loop.quit)
        deadline.start(10000)
        while not condition():
            self.assertTrue(deadline.isActive(), 'search worker timed out')
            loop.exec()

    def query(self, text='marker', **options):
        m = self.model
        m.search(text, options)
        self.until(lambda: not m.busy, m.changed)
        self.assertEqual((m.phase, m.error, m.skipped), ('done', '', 0))
        self.assertTrue(m._idle.isActive())
        return m._worker

    def reap(self):
        m = self.model
        worker = m._worker
        exits = []
        worker.finished.connect(lambda code, status: exits.append((code, status)))
        m._idle.start(1)
        self.until(lambda: m._worker is None, worker.finished)
        self.assertEqual(exits, [(0, QProcess.NormalExit)])
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.assertFalse(m.findChildren(QProcess))

    def show_panel(self, visible):
        self.controller.setProperty('searchVisible', visible)
        self.controller.searchVisibleChanged.emit()

    def test_closed_panel_releases_worker_and_search_restarts_with_same_hits(self):
        m = self.model
        self.show_panel(True)
        m.observe_panel(self.controller)
        old = self.query()
        self.assertEqual(m._idle.interval(), 60_000)
        rows = [m.item(i) for i in range(m.rowCount())]
        self.show_panel(False)
        self.assertEqual(m._idle.interval(), 8_000)
        self.until(lambda: m._worker is None, old.finished)
        self.assertEqual([m.item(i) for i in range(m.rowCount())], rows)
        self.show_panel(True)
        self.assertIsNot(self.query(), old)
        self.assertEqual([m.item(i) for i in range(m.rowCount())], rows)

    def test_immediate_reopen_keeps_warm_process(self):
        m = self.model
        self.show_panel(True)
        m.observe_panel(self.controller)
        worker = self.query()
        self.show_panel(False)
        self.show_panel(True)
        self.assertGreater(m._idle.remainingTime(), m.CLOSED_IDLE_MS)
        self.assertIs(self.query('last'), worker)

    def test_close_during_search_waits_for_completion_or_cancel_ack(self):
        m = self.model
        m.observe_panel(self.controller)
        for cancel in (False, True):
            self.show_panel(True)
            m.search('marker', {})
            worker = m._worker
            if cancel:
                m.cancel()
            self.show_panel(False)
            self.assertFalse(m._idle.isActive())
            self.until(m._idle.isActive, m._pump.timeout)
            self.assertIs(m._worker, worker)
            self.assertEqual(m._idle.interval(), m.CLOSED_IDLE_MS)
            self.assertEqual(m.count, 0 if cancel else 3)

    def test_shared_workspace_refreshes_title_project_and_live_text(self):
        c, m = self.controller, self.model
        c._sessions.append(dict(c._sessions[0], id='two', title='Another'))
        c._pool.find = lambda sid: c._view if sid == 'one' else None
        c._view.key = 'view'
        c._view.messages = [dict(text='marker', role='user')]
        c.store.data['projects'] = [dict(path=str(c.root), name='First')]
        self.query()
        self.assertEqual(m.count, 7)
        self.assertEqual(m.item(0)['projectName'], 'First')
        c._sessions[0]['title'] = 'A'
        c.store.data['projects'][0]['name'] = 'Second'
        c._view.messages[0]['text'] = 'changed'
        self.query()
        self.assertEqual(m.count, 6)
        self.assertEqual(m.item(0)['title'], 'A')
        self.assertEqual(m.item(0)['projectName'], 'Second')
        c._view.workspace = str(c.root)
        c._project_workspace_key = Mock(side_effect=os.path.normcase)
        self.query(scope='project')
        self.assertEqual(c._project_workspace_key.call_count, 2)
        self.assertEqual(m.count, 6)

    def test_reap_keeps_filtered_results_jump_and_cache(self):
        m = self.model
        options = dict(scope='session', role='user', include='fixture')
        self.query(**options)
        rows = [m.item(i) for i in range(m.rowCount())]
        self.assertEqual([r['entryId'] for r in rows[1:]], ['0', '2'])
        self.reap()
        self.assertEqual(m.count, 2)
        self.assertTrue(list((self.controller.root / 'cache').rglob('*.txt')))
        self.controller._chat_model = Mock()
        self.controller._chat_model.row_for_entry.return_value = 7
        jumps = []
        m.jumpReady.connect(lambda row, entry: jumps.append((row, entry)))
        m.open(2)
        self.assertEqual(jumps, [(7, '2')])
        self.query(**options)
        self.assertEqual([m.item(i) for i in range(m.rowCount())], rows)

    def test_expiry_during_new_search_cannot_close_its_pipe(self):
        m = self.model
        worker = self.query()
        m.search('last', {})
        self.assertFalse(m._idle.isActive())
        m._idle.timeout.emit()
        self.assertFalse(m._stopping)
        self.until(lambda: not m.busy, m.changed)
        self.assertEqual((m.count, m.item(1)['entryId']), (1, '2'))
        self.assertIs(self.query('first'), worker)

    def test_cancel_awaits_worker_ack_and_clear_preserves_idle_timer(self):
        m = self.model
        m.search('marker', {})
        m.cancel()
        m.clear()
        self.assertFalse(m._idle.isActive())
        self.assertFalse(m.busy)
        m._idle.setInterval(10)
        worker = m._worker
        self.until(lambda: m._worker is None, worker.finished)
        self.assertEqual((m.query, m.count, m.phase, m.error), ('', 0, '', ''))
        self.query()
        m.clear()
        self.assertTrue(m._idle.isActive())

    def test_cancel_and_replace_ignores_buffered_hits_and_done(self):
        m = self.model
        m.search('marker', {})
        old = m._generation
        worker = m._worker
        m.cancel()
        m.search('first', {})
        events = [dict(id=old, type='matches', items=[{}]), dict(id=old, type='done')]
        m._buffer = b''.join(json.dumps(event).encode() + b'\n' for event in events)
        m._drain()
        self.assertTrue(m.busy)
        self.assertFalse(m._idle.isActive())
        self.until(lambda: not m.busy, m.changed)
        self.assertIs(m._worker, worker)
        self.assertEqual((m.count, m.item(1)['entryId']), (1, '0'))

    def test_only_latest_query_restarts_during_eof(self):
        m = self.model
        old = self.query()
        m._reap()
        for text in ('first', 'marker', 'last'):
            m.search(text, {})
            self.assertIs(m._worker, old)
        self.until(lambda: not m.busy, m.changed)
        self.assertIsNot(m._worker, old)
        self.assertEqual((m.query, m.count, m.item(1)['entryId']), ('last', 1, '2'))
        self.reap()
        m.search('first', {})
        new = m._worker
        m.search('last', {})
        self.assertIs(self.query('marker'), new)
        self.assertEqual(m.count, 3)

    def test_clear_during_eof_discards_queued_restart(self):
        m = self.model
        worker = self.query()
        m._reap()
        m.search('last', {})
        m.clear()
        self.until(lambda: m._worker is None, worker.finished)
        self.assertFalse(m.busy)
        self.assertIsNone(m._pending)
        self.assertEqual(m.count, 0)

    def test_stuck_eof_is_bounded_and_queued_query_survives(self):
        m = self.model
        # Leave a live event-loop handle after the real server handles EOF.
        with self.script.open('a', encoding='utf-8') as script:
            script.write('\nsetInterval(() => {}, 10000);\n')
        worker = self.query()
        exits = []
        worker.finished.connect(lambda code, status: exits.append(status))
        shutil.copy(ROOT / 'runtime/conversation-search.mjs', self.script)
        m._reap()
        self.assertIsNot(self.query('last'), worker)
        self.assertEqual(exits, [QProcess.CrashExit])
        self.assertEqual(m.item(1)['entryId'], '2')

    def test_idle_crash_preserves_results_and_stops_timer(self):
        m = self.model
        worker = self.query()
        worker.kill()
        self.until(lambda: m._worker is None, worker.finished)
        self.assertFalse(m._idle.isActive())
        self.assertEqual((m.count, m.error, m.phase), (3, '', 'done'))
        self.query('first')

    def test_idle_exit_before_qt_notifies_replays_unacknowledged_query(self):
        m = self.model
        worker = self.query()
        if os.name == 'nt':
            # Wait for the OS child without dispatching Qt's finished signal.
            import _winapi
            handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, worker.processId())
            try:
                worker.kill()
                self.assertEqual(_winapi.WaitForSingleObject(handle, 5000), _winapi.WAIT_OBJECT_0)
            finally:
                _winapi.CloseHandle(handle)
        else:
            worker.kill()
        self.assertIs(m._worker, worker)
        self.assertIsNot(self.query('last'), worker)
        self.assertEqual((m.count, m.item(1)['entryId']), (1, '2'))
        self.assertIsNone(m._retry)

    def test_failed_pipe_replays_once_unless_cancelled(self):
        m = self.model
        old = self.query()
        with patch.object(old, 'write', side_effect=BrokenPipeError()):
            self.assertIsNot(self.query('first'), old)
        self.assertEqual((m.count, m.item(1)['entryId']), (1, '0'))
        old = m._worker
        with patch.object(old, 'write', return_value=-1):
            m.search('last', {})
        m.cancel()
        self.until(lambda: m._worker is None, old.finished)
        self.assertEqual((m.busy, m.count, m.error), (False, 0, ''))

    def test_pipe_failure_on_respawn_retries_at_most_once(self):
        m = self.model
        for failures in (1, 2):
            self.query()
            m._reap()
            starts = []

            def fail_write(process):
                starts.append(process)
                if len(starts) <= failures:
                    process.write = Mock(side_effect=OSError('pipe closed'))
                return manage_qprocess(process)

            with patch('app.windows_job.manage_qprocess', side_effect=fail_write):
                m.search('last', {})
                self.until(lambda: not m.busy, m.changed)
            self.assertEqual(len(starts), 2)
            if failures == 1:
                self.assertEqual((m.count, m.item(1)['entryId'], m.error), (1, '2', ''))
            else:
                self.assertIsNone(m._worker)
                self.assertTrue(m.error)
                self.assertNotIn('pipe closed', m.error)

    def test_acknowledged_query_does_not_replay_on_crash(self):
        m = self.model
        self.query()
        m.search('last', {})
        m._buffer = (json.dumps(dict(id=m._generation, type='preparing')) + '\n').encode()
        m._drain()
        m._worker.kill()
        self.until(lambda: not m.busy, m.changed)
        self.assertTrue(m.error)
        self.assertIsNone(m._worker)

    def test_close_with_idle_armed_releases_all_timers(self):
        m = self.model
        self.query()
        m.close()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.assertFalse(any(timer.isActive() for timer in m.findChildren(QTimer)))
        self.assertFalse(m.findChildren(QProcess))

    def test_close_while_exiting_drops_restart_and_releases_child(self):
        m = self.model
        worker = self.query()
        m._reap()
        self.assertTrue(m._kill_timer.isActive())
        m.search('last', {})
        m.close()
        m.close()
        self.assertEqual(worker.state(), QProcess.NotRunning)
        self.assertFalse(any(timer.isActive() for timer in m.findChildren(QTimer)))
        self.assertFalse(m.busy)
        self.assertIsNone(m._pending)
        self.assertIsNone(m._worker)

    def test_close_in_flight_and_reopen(self):
        m = self.model
        m.search('marker', {})
        worker = m._worker
        m.close()
        self.assertEqual(worker.state(), QProcess.NotRunning)
        self.assertIsNot(self.query(), worker)

    def test_retire_prevents_overlapping_writers(self):
        m = self.model
        worker = self.query()
        m.clear()
        self.assertIs(m.retire(), worker)
        self.assertFalse(m._idle.isActive())
        self.assertIsNot(self.query(), worker)

    def test_protocol_error_arms_idle_then_recovers(self):
        m = self.model
        m.search('[', dict(regex=True))
        self.until(lambda: not m.busy, m.changed)
        self.assertEqual(m.phase, 'error')
        self.assertTrue(m.error)
        self.assertTrue(m._idle.isActive())
        self.reap()
        self.query()

    def test_crash_in_flight_recovers_on_next_request(self):
        m = self.model
        m.search('marker', {})
        worker = m._worker
        if worker.state() == QProcess.Starting:
            self.assertTrue(worker.waitForStarted(5000))
        # Starting the child doesn't flush Qt's write buffer. Killing it with
        # a pending write can trigger the intentional broken-pipe retry.
        if worker.bytesToWrite():
            self.assertTrue(worker.waitForBytesWritten(5000))
        self.assertEqual(worker.bytesToWrite(), 0)
        self.assertTrue(m.busy)
        worker.kill()
        self.until(lambda: not m.busy, m.changed)
        self.assertTrue(m.error)
        self.assertIsNone(m._worker)
        self.assertIsNot(self.query(), worker)

    def test_failed_start_does_not_poison_retry(self):
        m = self.model
        with patch('app.conversation_search.node_executable', return_value=str(self.controller.root / 'missing')):
            m.search('marker', {})
            self.until(lambda: not m.busy, m.changed)
        self.assertTrue(m.error)
        self.assertIsNone(m._worker)
        self.query()


if __name__ == '__main__':
    unittest.main()
