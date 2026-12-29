"""Projection boundaries, transactional cancellation and foreground scheduling."""
import json
from pathlib import Path
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app import transcript_index as index
from app.session_preview import SessionPreview
from app.transcript_history import RecentHistory
from PySide6.QtCore import QCoreApplication, QEventLoop, QObject, QTimer, Signal
from test_subagent_history import launch, message, snapshot


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / 'history.jsonl'
        self.repo = index.TranscriptRepository(self.root / 'cache')
        self.append([{'type': 'session', 'id': 'fixture', 'cwd': str(self.root)}])

    def append(self, entries):
        with self.path.open('a', encoding='utf8') as stream:
            for entry in entries:
                print(json.dumps(entry, ensure_ascii=False), file=stream)

    def rows(self, result):
        with index.connect(result.database, readonly=True) as db:
            return {table: [tuple(row) for row in db.execute(f'SELECT * FROM {table} ORDER BY 1, 2')]
                    for table in ('display', 'questions', 'subagents', 'native')} | {
                'branch': sorted(row[0] for row in db.execute('SELECT id FROM branch'))}

    def test_batch_boundaries_and_append_match_single_row_rebuild_including_blobs(self):
        self.append([message(str(i), 'user' if i % 2 == 0 else 'assistant',
                             '问题' + str(i), str(i - 1) if i else None)
                     for i in range(index.PROJECTION_BATCH_ROWS - 1)])
        parent = str(index.PROJECTION_BATCH_ROWS - 2)
        self.append([message('other', content='unselected', parent=parent),
                     message('long', content='字' * (3 * index.FRAGMENT_CHARS), parent=parent),
                     launch('a', parent='long'), snapshot('s', parent='a')])
        for step in range(2):
            if step:
                self.append([message('next', 'user', '新问题', 's')])
            current = self.repo.open(self.path)
            actual = self.rows(current)
            self.assertTrue(actual['subagents'])
            self.assertNotIn('other', actual['branch'])
            self.assertTrue(any(row[-1] == 0 for row in actual['display']))
            if step:
                self.assertEqual(current.parsed_entries, 1)
            with patch.object(index, 'PROJECTION_BATCH_ROWS', 1):
                fresh = index.TranscriptRepository(self.root / str(step)).open(self.path)
                self.assertEqual(actual, self.rows(fresh))

    def test_cancel_after_batch_rolls_back_and_releases_writer(self):
        self.append([message('head', 'user', 'original')])
        original = self.repo.open(self.path)
        before = self.rows(original)
        self.append([message(str(i), 'user', str(i), str(i - 1) if i else 'head')
                     for i in range(index.PROJECTION_BATCH_ROWS + 4)])
        written = False
        execute = index.Database.executemany

        def interrupt(db, sql, values):
            nonlocal written
            result = execute(db, sql, values)
            if sql.startswith('INSERT INTO display'):
                written = True
            self.assertNotIn('INTO subagents', sql)
            return result

        with patch.object(index.Database, 'executemany', interrupt):
            with self.assertRaises(index.Cancelled):
                self.repo.open(self.path, cancelled=lambda: written)
        self.assertTrue(written)
        self.assertEqual(before, self.rows(original))
        self.assertEqual(self.repo.open(self.path).count, index.PROJECTION_BATCH_ROWS + 5)

    def test_foreground_scratch_under_writer_lock_preserves_canonical_index(self):
        self.append([message('first', 'user', 'one')])
        original = self.repo.open(self.path)
        before = self.rows(original)
        self.append([message('reply', content='two', parent='first')])
        with index.connect(original.database) as writer:
            writer.execute('BEGIN IMMEDIATE')
            current = self.repo.open(self.path, foreground=True)
            self.assertNotEqual(current.database, original.database)
            self.assertEqual(current.row(1)['text'], 'two')
            self.assertEqual(self.rows(original), before)
        self.assertEqual(self.repo.open(self.path).count, 2)


class SchedulingTests(unittest.TestCase):
    def test_first_frame_then_scroll_interrupts_and_resumes(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        class Controller(QObject):
            viewChanged = Signal()

        class Model(QObject):
            sourceChanged = Signal()
            firstFrameRows = 5

        controller = Controller()
        controller._closing = False
        controller._view_open_generation = 1
        controller._startup_scheduler = SimpleNamespace(schedule=lambda *args: None)
        preview = controller._session_preview = SessionPreview(controller)
        history = RecentHistory(controller)
        self.addCleanup(history.pool.shutdown, wait=True)
        recent = SimpleNamespace(origin='source', partial=True, matches_source=lambda: True)
        record = controller._view = SimpleNamespace(id='session', transcript=recent)
        model = controller.messageModel = Model()
        loop = QEventLoop()
        starts, results = [], []
        interrupted = Event()

        def open_history(path, *, cancelled):
            starts.append((model.firstFrameRows, preview.history_blocked))
            if len(starts) == 1:
                interrupted.wait(2)
            if cancelled():
                raise index.Cancelled()
            return recent

        def finished(result):
            results.append(result)
            if len(results) == 1:
                preview.setWheelScrolling(False)
            else:
                loop.quit()

        controller.transcripts = SimpleNamespace(open=open_history, same_tail=lambda *args: True)
        record.follow_tail = record.history_wanted = False
        history.finished.connect(finished)
        history.complete(record)
        def finish_frame():
            model.firstFrameRows = 0
            model.sourceChanged.emit()

        QTimer.singleShot(50, finish_frame)

        def scroll():
            if starts and not interrupted.is_set():
                preview.setWheelScrolling(True)
                interrupted.set()

        timer = QTimer()
        timer.timeout.connect(scroll)
        timer.start(5)
        QTimer.singleShot(3000, loop, loop.quit)
        loop.exec()
        timer.stop()
        self.assertEqual(starts, [(0, False), (0, False)])
        self.assertTrue(results[0]['cancelled'])
        self.assertIs(record.history_pending, results[1])
