"""Projection boundaries, transactional cancellation and foreground scheduling."""
import json
from pathlib import Path
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app import transcript_index as index
from app.pi_sessions import SessionState
from app.session_preview import SessionPreview
from app.transcript_history import RecentHistory
from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QObject, QTimer, Signal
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

    def test_selected_index_observes_external_turn_without_reopening_or_reset(self):
        self.check_external_turn()

    def test_external_turn_before_cold_history_completion_follows_tail_without_scrolling(self):
        self.check_external_turn(cold=True)

    def test_external_turn_during_background_job_is_published_after_release(self):
        self.check_external_turn(protected=True)

    def test_first_durable_index_binds_watcher_without_switching_views(self):
        self.check_external_turn(new_chat=True)

    def test_small_sync_preview_refreshes_without_consuming_later_pi_rows(self):
        self.check_external_turn(tiny=True)

    def test_append_during_prepend_keeps_existing_reader_anchor(self):
        self.check_external_turn(cold=True, reading=True)

    def test_small_preview_republished_as_equivalent_rows_still_follows_file(self):
        self.check_external_turn(tiny=True, republished=True)

    def test_indexed_chat_followed_by_nonpaged_pi_turn_revalidates_external_append(self):
        self.check_external_turn(tiny=True, pi_turn=True)

    def check_external_turn(self, cold=False, protected=False, new_chat=False, tiny=False,
                            reading=False, republished=False, pi_turn=False):
        from app.chat_model import ChatModel
        from app.controller import Controller

        class View(QObject):
            viewChanged = Signal()
            chatChanged = Signal()
            messageCountChanged = Signal()
            backgroundJobsChanged = Signal()
            _closing = _stream_projection = False
            _view_open_generation = 1
            update = Controller._update_chat_model

        app = QCoreApplication.instance() or QCoreApplication([])
        view = View()
        # Dispose Qt's native watcher and queued callbacks on the GUI thread
        # before the next test creates another event loop.
        self.addCleanup(app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(view.deleteLater)
        view.transcripts = self.repo
        view._session_preview = SessionPreview(view)
        view._chat_model = model = ChatModel(view)
        self.addCleanup(model.close)
        view.chatChanged.connect(view.update)
        history = RecentHistory(view)
        view.backgroundJobsChanged.connect(history.resumeRefresh)
        view.chatChanged.connect(history.resumeRefresh)
        self.addCleanup(history.pool.shutdown, wait=True)
        self.addCleanup(history.close)
        parent = None

        def line(kind, identifier, **values):
            nonlocal parent
            row = dict(type=kind, id=identifier, parentId=parent,
                       timestamp='2026-12-30T01:00:00.000Z', **values)
            parent = identifier
            return (json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n').encode()

        def turn(number, question, answer):
            return (line('message', f'{number:08x}', message=dict(
                role='user', content=[dict(type='text', text=question)], timestamp=1798592401000))
                + line('message', f'{number+1:08x}', message=dict(
                    role='assistant', content=[dict(type='text', text=answer)], api='openai-completions',
                    provider='umeko', model='text-only-main', stopReason='stop', timestamp=1798592402000)))

        turns = 2 if tiny else 1500
        with self.path.open('ab') as stream:
            for n in range(1, turns + 1):
                city = '杭州 上海 深圳 成都 北京 武汉'.split()[(n-1) % 6]
                step = '缺失记录 重复提交 跨日更新 状态变化 分组汇总 异常归档'.split()[((n-1)//6) % 6]
                marker = f'A 订单对账 · 第{n:04}轮'
                question = f'{marker}，请帮我核对{city}分部的{step}。请按业务日期统计，列出需要跟进的明细。'
                body = (f'### {marker} ｜ {city} · {step}\n\n本批共有 **{300+n*7} 条**订单对账数据，'
                        f'其中 {n} 条需要跟进。先按业务日期筛选，再按来源单号归组，'
                        '避免把补录时间误当成发生时间。保留原始流水，单独导出待核对的记录。\n\n')
                if n % 6 == 0 and n != 1500:
                    body += '|日期|地区|待核对|\n|---|---|---:|\n' + ''.join(
                        f'|12-{d:02}|{city}|{n+d}|\n' for d in range(1, 31))
                elif n % 2:
                    body += f'```sql\nSELECT source_id, COUNT(*) AS n FROM report_0\nWHERE batch_id = {n} GROUP BY source_id;\n```'
                else:
                    body += f'```rust\nlet pending = rows.iter().filter(|r| r.batch == {n} && !r.done).count();\n```'
                stream.write(turn(n*2, question, body))
                if n == (1 if tiny else 1469):
                    old = question

        initial = None if tiny and not pi_turn else (self.repo.open_recent(self.path) if cold else self.repo.open(self.path))
        record = view._view = SessionState(id='fixture', loaded=True, follow_tail=cold,
                                          scroll_index=-1 if cold else (0 if tiny else 2936), scroll_y=37.5)
        if reading:
            record.follow_tail, record.scroll_index = False, 7
            anchor = initial.copy_text(7)
        if new_chat:
            view.viewChanged.emit()
            history.frameReady(1)
        # The first durable Pi index is published with chatChanged only.
        record.file, record.transcript = str(self.path), initial
        if tiny:
            from app.session_preview import SyncPreview, current_body, display_source
            from app.transcripts import preview
            self.assertFalse(self.repo.needs_async_open(record.file))
            if pi_turn:
                # Sidebar selection initially presents an index, even for a
                # small file. A later Pi state replaces it with ordinary rows.
                view.chatChanged.emit()
                self.assertEqual(model.rowCount(), 4)
                with self.path.open('ab') as stream:
                    stream.write(turn(0x80000000, '请确认库存已经核对', '库存核对已完成。'))
                turns += 1
                record.live_revision += 1
                record.transcript = None
            stat = self.path.stat()
            record.messages, record.tree = preview(record.file)
            if pi_turn:
                event = {'session': {'id': record.id, 'file': record.file}, 'leafId': parent,
                         'transcriptStat': {'size': stat.st_size,
                                            'modifiedMs': (stat.st_mtime_ns + 500_000) // 1_000_000},
                         'sessions': [{'id': record.id, 'file': record.file,
                                       'fileModifiedAt': (stat.st_mtime_ns + 500_000) // 1_000_000}]}
                record.sync_preview = SyncPreview.from_pi_state(record, event)
                self.assertIsNotNone(record.sync_preview)
                warm_source = record.sync_preview
                record.busy = True
                self.assertIsNone(display_source(record))
                record.busy = False
                last = record.tree.pop()
                self.assertIsNone(SyncPreview.from_pi_state(record, event))
                record.tree.append(last)
            else:
                record.sync_preview = SyncPreview.capture(record, stat)
            self.assertTrue(current_body(record))
        view.chatChanged.emit()
        self.assertEqual(bool(initial and initial.partial), cold)
        if not cold:
            self.assertEqual(model.rowCount(), turns * 2)
        resets, inserts = [], []
        model.modelReset.connect(lambda: resets.append(True))
        model.rowsInserted.connect(lambda _, first, last: inserts.append((first, last)))
        loop = QEventLoop(view)
        timer = QTimer(view)
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        # Start writing only after the initial bind check. This requires an
        # actual file notification, not just a delayed read on open.
        if not new_chat:
            view.viewChanged.emit()
        if cold:
            history.complete(record)
        else:
            history.frameReady(1)
            history.refreshed.connect(loop.quit)
            timer.start(5000)
            loop.exec()
            self.assertTrue(timer.isActive())
            history.refreshed.disconnect(loop.quit)
        metadata = line('thinking_level_change', 'ab001001', thinkingLevel='off')
        delta = metadata[:-1].ljust(131) + b'\n'
        user = '追加核对：杭州仓的三笔退款是否已全部到账？'
        answer = '三笔退款已全部到账，合计 1,280 元。对账单已标记为已核销。'
        response = turn(0xab001002, user, answer)
        self.assertEqual((len(delta), len(response)), (132, 613))
        def append_bytes(data):
            with self.path.open('ab', buffering=0) as stream:
                stream.write(data)

        if protected:
            record.background_job_reporting = True
            view.backgroundJobsChanged.emit()
        def finish_turn():
            append_bytes(response)
            if cold:
                if reading:
                    history.loadEarlier()
                history.frameReady(1)

        append_bytes(delta)
        if tiny:
            if pi_turn:
                # Two writes can share the timestamp reported by the bridge.
                import os
                os.utime(self.path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            self.assertFalse(current_body(record))
            if republished:
                # Read a second real projection of the same durable messages.
                record.messages, record.tree = preview(record.file)
                record.search_leaf = record.tree[-1]['id']
                record.live_revision += 1
                view.chatChanged.emit()
                self.assertIsNotNone(display_source(record))
                text = record.messages[-1]['text']
                record.messages[-1]['text'] += '（正在生成）'
                self.assertIsNone(display_source(record))
                record.messages[-1]['text'] = text
            # A real Pi prompt inserts an optimistic pair before persistence.
            record.messages.extend([{'role': 'user', 'text': user, 'error': False},
                                    {'role': 'assistant', 'text': '', 'error': False}])
            self.assertIsNone(display_source(record))
            del record.messages[-2:]
        QTimer.singleShot(250, loop, finish_turn)
        view.messageCountChanged.connect(loop.quit)
        if protected:
            timer.start(1000)
            loop.exec()
            self.assertIs(record.transcript, initial)
            record.background_job_reporting = False
            view.backgroundJobsChanged.emit()
        timer.start(5000)
        loop.exec()
        if pi_turn:
            self.assertFalse(warm_source.matches_source())
            self.assertEqual(model.snapshot.copy_text(5), '库存核对已完成。')
        self.assertIs(view._view, record)
        self.assertIs(model.snapshot, record.transcript)
        self.assertEqual(model.rowCount(), turns * 2 + 2)
        self.assertFalse(record.transcript.partial)
        self.assertFalse(record.history_wanted)
        if reading:
            self.assertEqual(record.scroll_index, 3000 - initial.count + 7)
            self.assertEqual(record.transcript.copy_text(record.scroll_index), anchor)
            self.assertEqual(record.scroll_y, 37.5)
            self.assertEqual((resets, inserts), ([], [(0, 3000-initial.count-1), (3000, 3001)]))
        elif cold:
            self.assertTrue(record.follow_tail)
        elif tiny:
            self.assertFalse(record.messages)
            self.assertFalse(record.follow_tail)
            self.assertIsNone(record.sync_preview)
        else:
            self.assertEqual((resets, inserts), ([], [(3000, 3001)]))
            self.assertEqual((record.scroll_index, record.scroll_y, record.follow_tail), (2936, 37.5, False))
        self.assertEqual([model.snapshot.copy_text(i) for i in (0 if tiny else 2936, turns*2, turns*2+1)],
                         [old, user, answer])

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
        recent = SimpleNamespace(origin='source', partial=True, matches_source=lambda: True)
        self.record = ctrl._view = SessionState(id='session', transcript=recent,
                                               history_wanted=True, follow_tail=True)

    def dispose_history(self, controller, history):
        # Disconnect the watched fixture before its directory disappears.
        # Waiting for the worker alone leaves the Qt timer, watcher and signal
        # cycles alive in the next test's event loop (or a worker's GC).
        controller._closing = True
        controller._session_preview.prefetch_timer.stop()
        history.close()
        history.pool.shutdown(wait=True)
        controller.deleteLater()
        self.app.sendPostedEvents(controller, QEvent.DeferredDelete)

    def tearDown(self):
        self.dispose_history(self.ctrl, self.history)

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
            loop = QEventLoop(self.ctrl)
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
        loop = QEventLoop(self.ctrl)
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
        timer = QTimer(loop)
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
        loop = QEventLoop(self.ctrl)
        deadline = QTimer(loop)
        deadline.setSingleShot(True)
        deadline.timeout.connect(loop.quit)
        connection = self.history.finished.connect(loop.quit)
        try:
            deadline.start(3000)
            start()
            loop.exec()
            self.assertTrue(deadline.isActive(), 'History worker did not finish before the deadline')
        finally:
            deadline.stop()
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
        loop = QEventLoop(self.ctrl)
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
        self.addCleanup(self.dispose_history, controller, history)
        recent = SimpleNamespace(origin='source', partial=True, matches_source=lambda: True)
        record = controller._view = SimpleNamespace(id='session', transcript=recent)
        model = controller.messageModel = Model(controller)
        loop = QEventLoop(controller)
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

        QTimer.singleShot(50, controller, finish_frame)

        def scroll():
            if starts and not interrupted.is_set():
                preview.setWheelScrolling(True)
                interrupted.set()

        timer = QTimer(loop)
        timer.timeout.connect(scroll)
        timer.start(5)
        QTimer.singleShot(3000, loop, loop.quit)
        loop.exec()
        timer.stop()
        self.assertEqual(starts, [(0, False), (0, False)])
        self.assertTrue(results[0]['cancelled'])
        self.assertIs(record.history_pending, results[1])
