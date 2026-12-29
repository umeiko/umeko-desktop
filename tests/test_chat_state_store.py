"""Reading state is bounded independently of the settings and transcript stores."""
from contextlib import closing
import json
import sqlite3
import threading
from unittest.mock import patch
import tempfile
import unittest
from pathlib import Path

from app.chat_state import ScopeKey, ViewportState
from app.chat_state_store import ChatStateRepository
from tests.test_preview_channel import qt_application


class ReadingStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_application()

    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.directory = Path(root.name)
        self.store = ChatStateRepository(self.directory)
        self.addCleanup(self.store.close)

    def reopen(self):
        self.store.close()
        self.store = ChatStateRepository(self.directory)
        self.addCleanup(self.store.close)

    def test_locked_writer_coalesces_and_keeps_evicted_position(self):
        key = ScopeKey('session', 'reading')
        self.store.put(key, ViewportState(False, row=1))
        self.store.flush()
        with closing(sqlite3.connect(self.store.path)) as db, patch.object(
                self.store.writer, 'submit', wraps=self.store.writer.submit) as submit:
            db.execute('BEGIN IMMEDIATE')
            for i in range(800):
                self.store.put(key, ViewportState(False, row=2 + i % 8))
                self.store.submit()
            self.assertEqual(submit.call_count, 1)
            self.assertEqual(len(self.store.pending), 1)
            for i in range(300):
                self.store.put(ScopeKey('session', str(i)), ViewportState(False, row=i))
            self.assertNotIn(key.encode(), self.store.cache)
            self.assertEqual(self.store.get(key).row, 9)
            db.rollback()
        self.store.flush()
        self.assertEqual(self.store.get(key).row, 9)
        self.reopen()
        self.assertEqual(self.store.get(key).row, 9)

    def test_pending_limit_discards_oldest_uncommitted_scope(self):
        self.store.limit = 3
        keys = [ScopeKey('session', str(i)) for i in range(4)]
        for i in (0, 1, 2, 0, 3):
            self.store.put(keys[i], ViewportState(False, row=i))
        self.assertEqual(len(self.store.pending), 3)
        self.assertIsNone(self.store.get(keys[0]))
        self.assertEqual(self.store.get(keys[3]).row, 3)

    def test_late_database_read_cannot_overwrite_new_save(self):
        key = ScopeKey('session', 'reading')
        self.store.put(key, ViewportState(False, row=1))
        self.reopen()
        from app.chat_state_store import _decode
        started, resume = threading.Event(), threading.Event()

        def delayed(payload):
            started.set()
            resume.wait(5)
            return _decode(payload)

        result = []
        with patch('app.chat_state_store._decode', delayed):
            reader = threading.Thread(target=lambda: result.append(self.store.get(key)))
            reader.start()
            try:
                self.assertTrue(started.wait(3))
                self.store.put(key, ViewportState(False, row=9))
            finally:
                resume.set()
                reader.join()
        self.assertEqual(result[0].row, 9)
        self.store.flush()
        self.assertEqual(self.store.get(key).row, 9)

    def test_malformed_positions_are_cache_misses(self):
        key = ScopeKey('session', 'reading')
        self.store.put(key, ViewportState(False, row=1))
        self.reopen()
        with closing(sqlite3.connect(self.store.path)) as db:
            for field, value in [('body_revision', 'bad'), ('offset', True), ('offset', float('inf')),
                                 ('row', 1.5), ('row_offset', -1), ('row_count', '4'),
                                 ('live_revision', None), ('updated_ms', []), ('anchor_segment', False)]:
                with self.subTest(field=field):
                    payload = dict(row=1, follow_tail=False, source_id='history')
                    payload[field] = value
                    db.execute('UPDATE viewports SET payload_json=?', (json.dumps(payload),))
                    db.commit()
                    self.assertIsNone(self.store.get(key))

    def test_read_only_failure_retries_identical_save_and_shutdown(self):
        key = ScopeKey('session', 'reading')
        self.store.put(key, ViewportState(False, row=2))
        self.store.flush()
        connect = sqlite3.connect
        for row in (5, 7):
            state = ViewportState(False, row=row)
            with patch('app.chat_state_store.sqlite3.connect',
                       side_effect=lambda path: connect(path.as_uri() + '?mode=ro', uri=True)):
                self.store.put(key, state)
                with self.assertLogs(level='WARNING'):
                    self.store.flush()
            self.assertEqual(self.store.get(key), state)
            if row == 5:
                self.store.put(key, state)
                self.store.flush()
                self.assertFalse(self.store.pending)
            self.reopen()
            self.assertEqual(self.store.get(key).row, row)

    def test_owner_cleanup_preserves_other_namespaces(self):
        main = ScopeKey('session', 'a/b')
        child = ScopeKey('subagent', 'a/b', 'c')
        sibling = ScopeKey('subagent', 'a', 'b/c')
        agent = ScopeKey('global_agent', 'a/b')
        external = ScopeKey('session', 'a/b', runtime='external_pi')
        keys = [main, child, sibling, agent, external]
        self.assertEqual(len({key.encode() for key in keys}), 5)
        for i, key in enumerate(keys):
            self.store.put(key, ViewportState(False, row=i))
        self.store.submit()
        self.store.delete_owner(main.owner)
        self.store.close()
        fresh = ChatStateRepository(self.directory)
        self.addCleanup(fresh.close)
        for key in (main, child, external):
            self.assertIsNone(fresh.get(key))
        self.assertEqual(fresh.get(sibling).row, 2)
        self.assertEqual(fresh.get(agent).row, 3)
        self.assertFalse((self.directory / 'settings.json').exists())

    def test_limits_and_coalesced_exit_save(self):
        for i in range(2010):
            self.store.put(ScopeKey('session', str(i)), ViewportState(False, row=i))
        last = ScopeKey('session', '2009')
        self.store.put(last, ViewportState(False, row=44, live_revision=99))
        self.assertLessEqual(len(self.store.cache), 256)
        self.assertLessEqual(self.store.cache_bytes, 512 * 1024)
        self.store.close()
        db = sqlite3.connect(self.store.path)
        self.addCleanup(db.close)
        self.assertEqual(db.execute('SELECT count(*) FROM viewports').fetchone()[0], 2000)
        fresh = ChatStateRepository(self.directory)
        self.addCleanup(fresh.close)
        self.assertIsNone(fresh.get(ScopeKey('session', '0')))
        self.assertEqual((fresh.get(last).row, fresh.get(last).live_revision), (44, 0))
