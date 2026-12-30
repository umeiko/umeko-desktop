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

    def test_rewritten_first_message_with_unchanged_tail_is_not_an_append(self):
        self.append([message(str(i), 'user', f'{i:05}', str(i - 1) if i else None)
                     for i in range(1000)])
        old = self.repo.open(self.path)
        with self.path.open('r+b') as stream:
            start = stream.read().index(b'00000')
            self.assertGreater(old.size - start - 5, 4096)
            stream.seek(start)
            stream.write(b'WRONG')
        self.append([message('next', 'user', 'new', '999')])
        with self.assertRaises(index.StaleIndex):
            old.copy_text(0)
        current = self.repo.open(self.path)
        self.assertEqual((old.revision, current.revision), (1, 2))
        with self.assertRaises(index.StaleIndex):
            old.copy_text(0)
        with self.assertRaises(index.StaleIndex):
            old.page(0)
        self.assertEqual(current.page(0)[0]['text'], 'WRONG')

    def test_retry_after_branch_replacement_reads_current_revision(self):
        from app.chat_model import ChatModel
        app = QCoreApplication.instance() or QCoreApplication([])
        model = ChatModel()
        self.addCleanup(model.close)
        self.append([message(str(i), 'user', str(i), str(i - 1) if i else None)
                     for i in range(1000)])
        original = self.repo.open(self.path)
        self.append([message('branch', 'user', 'replacement', '499')])
        current = self.repo.open(self.path)
        self.assertEqual((original.revision, current.revision), (1, 2))

        def wait_for_page():
            loop = QEventLoop()
            timer = QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(loop.quit)
            def on_change(*_):
                if model.isReady(500):
                    loop.quit()
            model.dataChanged.connect(on_change)
            timer.start(5000)
            if not model.isReady(500):
                loop.exec()
            model.dataChanged.disconnect(on_change)
            self.assertTrue(model.isReady(500))

        model.set_snapshot(original)
        model.requestRange(500, 500)
        wait_for_page()
        self.assertTrue(model.message(500)['_loadError'])
        model.retryPage(500)
        wait_for_page()
        self.assertEqual(model.snapshot.revision, 2)
        self.assertEqual(model.message(500)['text'], 'replacement')

    def test_open_history_survives_metadata_and_message_appends(self):
        self.append([message(str(i), 'user', f'row {i}', str(i - 1) if i > 1 else None)
                     for i in range(1, 5001)])
        visible = self.repo.open(self.path)
        self.assertEqual(visible.count, 5000)
        metadata = (b'{"type":"session_info","id":"a","parentId":"5000","name":"Review"}\n'
                    b'{"type":"session_info","id":"b","parentId":"a","name":"Review2"}\n')
        self.assertEqual(len(metadata), 132)
        with self.path.open('ab') as stream:
            stream.write(metadata)
        self.assertFalse(visible.matches_source())
        self.assertEqual(visible.copy_text(0), 'row 1')
        for phase in ('metadata', 'message'):
            if phase == 'message':
                self.append([message('next', 'user', 'new', 'b')])
            refreshed = self.repo.open(self.path)
            self.assertEqual(refreshed.count, 5000 if phase == 'metadata' else 5001)
            for i in (1, 2, 2500):
                with self.subTest(phase=phase, copy=i):
                    self.assertEqual(visible.copy_text(i - 1), f'row {i}')
                    page = visible.page((i - 1) // index.PAGE_ROWS)
                    self.assertEqual(page[i - 1]['text'], f'row {i}')
            for attempt in range(2):
                with self.subTest(phase=phase, attempt=attempt):
                    self.assertEqual(visible.page(0)[0]['text'], 'row 1')

    def test_append_during_projection_and_branch_replacement(self):
        self.append([message(str(i), 'user', f'row {i}', str(i - 1) if i else None)
                     for i in range(5000)])
        project = self.repo._project

        def append_before_commit(*args):
            project(*args)
            self.append([message('more', 'user', 'next', '4999')])

        with patch.object(self.repo, '_project', append_before_commit):
            visible = self.repo.open(self.path)
        current = self.repo.open(self.path)
        self.assertEqual(current.parsed_entries, 1)
        self.assertEqual(current.copy_text(5000), 'next')
        self.assertEqual(visible.copy_text(2499), 'row 2499')
        self.assertEqual(visible.page(0)[1]['text'], 'row 1')
        self.append([message('branch', 'user', 'replacement', '0')])
        changed = self.repo.open(self.path)
        self.assertEqual(changed.copy_text(1), 'replacement')
        with self.assertRaises(index.StaleIndex):
            visible.copy_text(1)
        with self.assertRaises(index.StaleIndex):
            visible.page(10)

    def test_filtered_native_positions_and_copy(self):
        from app.message_attachments import ATTACHMENT_HEADER
        self.append([message('a', 'user', '问题'),
                     dict(message('b', 'assistant', '隐藏', 'a'), customType='umeko-batch'),
                     message('c', 'assistant', '回答一', 'b'),
                     message('d', 'assistant', '回答二', 'c'),
                     message('e', 'user', '附件' + ATTACHMENT_HEADER + '- file: docs/test.txt', 'd')])
        result = self.repo.open(self.path)
        rows = self.rows(result)
        self.assertEqual([(result.row(i)['entryId'], result.row(i)['text'], result.copy_text(i))
                          for i in range(result.count)],
                         [('a', '问题', '问题'), ('c', '回答一', '回答一'), ('d', '回答二', '回答二'),
                          ('e', '附件', '附件\ntest.txt')])
        self.assertEqual([row[1:3] for row in rows['display']], [(0, 0), (2, 2), (3, 3), (4, 4)])
        self.assertEqual(rows['questions'], [(0, 0, '问题'), (1, 3, '附件')])

    def test_empty_stop_continuation_is_hidden_in_chat_and_copy(self):
        from app.transcripts import present
        entries = [
            message('q', 'user', 'Read the file'),
            {'type': 'custom_message', 'id': 'hidden', 'parentId': 'q',
             'customType': 'umeko-empty-stop-continuation', 'display': False,
             'content': 'Continue the original task from the tool result without repeating completed work. '
                        'If finished, provide a clear final answer.',
             'details': {'version': 1, 'attempt': 1, 'maxAttempts': 1}},
            message('answer', 'assistant', 'Done', 'hidden'),
        ]
        self.append(entries)
        expected = ['Read the file', 'Done']
        messages, _ = present(entries, str(self.root))
        self.assertEqual([row['text'] for row in messages], expected)
        result = self.repo.open(self.path)
        self.assertEqual([result.copy_text(i) for i in range(result.count)], expected)

    def test_continuation_across_write_boundary(self):
        first = message('one', content='上')
        first['message']['stopReason'] = 'length'
        with patch.object(index, 'GROUP_MESSAGES', 1), patch.object(index, 'PROJECTION_BATCH_ROWS', 2):
            self.append([message('q', 'user', '问'), dict(first, parentId='q'),
                         message('two', content='下', parent='one')])
            result = self.repo.open(self.path)
        self.assertEqual([row[6:] for row in self.rows(result)['display']],
                         [('q', 0, 1), ('one', 0, 0), ('one', 1, 1)])
        self.assertEqual([result.copy_text(i) for i in (1, 2)], ['上下', '上下'])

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
    def setUp(self):
        self.app = QCoreApplication.instance() or QCoreApplication([])
        class Controller(QObject):
            viewChanged = Signal()
            chatChanged = Signal()

        self.ctrl = ctrl = Controller()
        ctrl._closing = False
        ctrl._view_open_generation = 1
        ctrl._sessions = []
        ctrl._cancel_pi_warmup = lambda: None
        ctrl._startup_scheduler = SimpleNamespace(schedule=lambda *args: None)
        ctrl.messageModel = SimpleNamespace(firstFrameRows=0, openGeneration=1)
        self.preview = ctrl._session_preview = SessionPreview(ctrl)
        self.history = RecentHistory(ctrl)
        self.addCleanup(self.history.pool.shutdown, wait=True)
        recent = SimpleNamespace(origin='source', partial=True, matches_source=lambda: True)
        self.record = ctrl._view = SimpleNamespace(id='session', transcript=recent, history_pending=None,
                                                   history_wanted=True, follow_tail=True)

    def test_deleted_or_superseded_selection(self):
        preview = self.preview
        preview.request = 2
        preview.prepared = {'token': 2, 'saved': {'id': 'gone'}}
        self.assertFalse(preview.activate(1))
        self.assertIsNotNone(preview.prepared)
        self.assertFalse(preview.activate(2))
        self.assertFalse(preview.history_blocked)
        preview.request = 3
        preview.prepared = {'token': 2}
        self.assertFalse(preview.activate(2))
        self.assertIsNone(preview.prepared)
        self.assertEqual(preview.request, 3)

    def test_cached_restore_waits_for_reveal_and_foreground(self):
        self.ctrl.transcripts = SimpleNamespace()
        self.record.pending_viewport = SimpleNamespace(anchor_entry_id='anchor')
        with patch.object(self.history.pool, 'submit') as submit:
            self.history.complete(self.record)
            self.history.frameReady(0)
            loop = QEventLoop()
            QTimer.singleShot(60, loop, loop.quit)
            loop.exec()
            submit.assert_not_called()
            self.preview._fg_reading = True
            self.history.frameReady(1)
            submit.assert_not_called()
            self.preview._completed(dict(lane='fg', epoch=-1, cancelled=True))
            self.app.processEvents()
            submit.assert_called_once()

    def test_growth_before_commit_resumes_without_scroll(self):
        self.record.history_wanted = False
        recent = self.record.transcript
        recent.matches_source = lambda: False
        stale = SimpleNamespace(matches_source=lambda: False)
        self.ctrl.transcripts = SimpleNamespace()
        self.history.frameReady(1)
        with patch.object(self.history.pool, 'submit') as submit:
            self.history._finished(dict(id='session', recent=recent, generation=1,
                                        snapshot=stale, same=True))
            submit.assert_called_once()

    def test_scroll_during_finalization(self):
        loop = QEventLoop()
        entered, release = Event(), Event()
        opened, changed = [], []
        snapshot = SimpleNamespace(matches_source=lambda: True)
        def same_tail(*args):
            entered.set()
            release.wait(2)
            return False

        self.ctrl.transcripts = SimpleNamespace(open=lambda *a, **kw: opened.append(1) or snapshot,
                                                same_tail=same_tail)
        self.ctrl.chatChanged.connect(lambda: changed.append(self.preview.wheel_scrolling))
        self.history.finished.connect(lambda result: loop.quit())
        self.history.complete(self.record)
        self.history.frameReady(1)
        def scroll():
            if entered.is_set():
                self.preview.setWheelScrolling(True)
                release.set()
                timer.stop()
        timer = QTimer()
        timer.timeout.connect(scroll)
        timer.start(5)
        QTimer.singleShot(3000, loop, loop.quit)
        loop.exec()
        self.assertTrue(release.is_set())
        self.assertEqual(changed, [])
        self.preview.setWheelScrolling(False)
        self.app.processEvents()
        self.assertEqual(changed, [False])
        self.assertIs(self.record.transcript, snapshot)
        self.assertEqual(opened, [1])

    def pending_history(self):
        from test_recent_history import Conversation
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        chat = Conversation(root / 'conversation.jsonl')
        chat.turns(60, tools=False)
        chat.write()
        repo = self.ctrl.transcripts = index.TranscriptRepository(root / 'cache')
        record = self.record
        record.transcript = repo.open_recent(chat.path, messages=24, chunk=4096)
        record.follow_tail = record.history_wanted = False
        record.scroll_index = 0
        self.history.frameReady(1)
        self.wait_for_index(lambda: self.history.complete(record))
        self.assertIsNotNone(record.history_pending)
        return chat

    def wait_for_index(self, start):
        loop = QEventLoop()
        connection = self.history.finished.connect(loop.quit)
        QTimer.singleShot(3000, loop, loop.quit)
        start()
        loop.exec()
        self.history.finished.disconnect(connection)

    def test_append_during_scroll_keeps_new_snapshot_and_reindexes(self):
        chat = self.pending_history()
        record = self.record
        self.preview.setWheelScrolling(True)
        self.history.loadEarlier()
        chat.turns(1, tools=False)
        with chat.path.open('a', encoding='utf8') as stream:
            for entry in chat.entries[-2:]:
                print(json.dumps(entry), file=stream)
        updated = index.TranscriptRepository(chat.path.parent / 'foreground').open_recent(
            chat.path, messages=24, chunk=4096)
        self.assertTrue(updated.partial)
        record.transcript = updated
        changes = []
        self.ctrl.chatChanged.connect(lambda: changes.append(record.transcript))
        self.wait_for_index(lambda: self.preview.setWheelScrolling(False))
        self.assertIsNot(record.transcript, None)
        self.assertTrue(record.transcript.matches_source())
        self.assertFalse(record.transcript.partial)
        self.assertEqual(record.transcript.count, 122)
        self.assertEqual(changes, [record.transcript])
        self.assertFalse(record.history_wanted)

    def test_second_scroll_cancels_and_resumes_rebuild_after_append(self):
        chat = self.pending_history()
        record = self.record
        self.preview.setWheelScrolling(True)
        self.history.loadEarlier()
        chat.turns(1, tools=False)
        with chat.path.open('a', encoding='utf8') as stream:
            for entry in chat.entries[-2:]:
                print(json.dumps(entry), file=stream)
        self.assertFalse(record.transcript.matches_source())

        # Hold the single worker until the second gesture interrupts the queued rebuild.
        release = Event()
        self.history.pool.submit(release.wait, 3)
        self.preview.setWheelScrolling(False)
        self.app.processEvents()
        self.assertIsNone(record.history_pending)
        self.assertIn(record.transcript.origin, self.history.building)
        self.preview.setWheelScrolling(True)
        results = []
        self.history.finished.connect(results.append)
        self.wait_for_index(release.set)
        self.assertTrue(results[0]['cancelled'])
        self.assertTrue(record.history_wanted)
        self.assertTrue(record.transcript.partial)

        self.wait_for_index(lambda: self.preview.setWheelScrolling(False))
        self.assertFalse(record.transcript.partial)
        self.assertTrue(record.transcript.matches_source())
        self.assertEqual(record.transcript.count, 122)
        self.assertFalse(record.history_wanted)
        self.assertFalse(self.history.building)

    def test_reopen_scroll_before_first_frame_keeps_index_start(self):
        self.pending_history()
        self.ctrl._view_open_generation = 2
        self.ctrl._view = SimpleNamespace(id='other', transcript=None)
        self.ctrl.viewChanged.emit()
        self.ctrl._view_open_generation = 3
        self.ctrl._view = self.record
        self.ctrl.viewChanged.emit()
        self.history.complete(self.record)
        self.preview.setWheelScrolling(True)
        self.history.loadEarlier()
        self.history.frameReady(3)
        self.assertTrue(self.record.transcript.partial)
        self.wait_for_index(lambda: self.preview.setWheelScrolling(False))
        self.assertFalse(self.history.building)
        self.assertIsNone(self.record.history_pending)
        self.assertFalse(self.record.transcript.partial)
        self.assertEqual(self.record.transcript.count, 120)
        self.assertFalse(self.record.history_wanted)

    def test_foreground_switch_discards_deferred_result(self):
        recent = self.record.transcript
        snapshot = SimpleNamespace(matches_source=lambda: True)
        self.history.frameReady(1)
        self.preview.setWheelScrolling(True)
        self.history._finished(dict(id='session', recent=recent, generation=1, epoch=0,
                                    speculation_epoch=0, snapshot=snapshot, same=False))
        self.assertIs(self.record.transcript, recent)
        self.ctrl._view_open_generation += 1
        self.ctrl._view = SimpleNamespace(id='other', transcript=None)
        self.ctrl.viewChanged.emit()
        self.preview.setWheelScrolling(False)
        self.app.processEvents()
        self.assertIs(self.record.transcript, recent)
        self.assertFalse(self.history.building)

    def test_blocked_timeout_does_not_poll(self):
        self.ctrl.transcripts = SimpleNamespace()
        self.preview.setWheelScrolling(True)
        loop = QEventLoop()
        with patch('app.transcript_history.FRAME_TIMEOUT_MS', 25), patch.object(
                QTimer, 'singleShot', wraps=QTimer.singleShot) as shots:
            self.history.complete(self.record)
            QTimer.singleShot(130, loop, loop.quit)
            loop.exec()
            self.assertFalse([call for call in shots.call_args_list if call.args[0] == 16])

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
            history.frameReady(1)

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
