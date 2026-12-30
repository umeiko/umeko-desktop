"""Composer state survives a process boundary without entering preferences."""
import json
import sqlite3
from contextlib import closing
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.chat_state import ScopeKey
from app.chat_state_store import ChatStateRepository
from app.draft_coordinator import DraftCoordinator
from PySide6.QtCore import QCoreApplication


class DraftCoordinatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.directory = Path(self.root.name)
        self.repository = ChatStateRepository(self.directory)
        self.coordinator = DraftCoordinator(self.repository)

    def tearDown(self):
        self.coordinator.close()
        self.repository.close()
        self.root.cleanup()

    def reopen(self):
        self.coordinator.close()
        self.repository.close()
        self.repository = ChatStateRepository(self.directory)
        self.coordinator = DraftCoordinator(self.repository)

    def test_external_commit_and_locked_index_miss(self):
        scope = ScopeKey("session", "shared")
        self.assertFalse(self.repository.has_session(scope.owner))
        other = ChatStateRepository(self.directory)
        writer = DraftCoordinator(other)
        try:
            self.assertTrue(writer.update(scope, text="另一窗口", immediate=True))
            other.flush()
            with closing(sqlite3.connect(other.path)) as db:
                db.execute("BEGIN EXCLUSIVE")
                self.assertTrue(self.coordinator.get(scope).get("loadFailed"))
            self.assertEqual(self.coordinator.update(scope, text="from A"), 0)
            self.assertEqual(self.coordinator.get(scope)["text"], "另一窗口")
            self.assertTrue(self.coordinator.update(scope, text="local edit"))
            sibling = ScopeKey("session", "sibling")
            self.assertTrue(self.coordinator.update(sibling, text="independent"))
            self.assertTrue(writer.update(scope, text="newer", immediate=True))
            other.flush()
            failures = []
            self.coordinator.failed.connect(failures.append)
            self.coordinator.flush(wait=True)
            QCoreApplication.processEvents()
            self.assertIn("conflict", failures)
            with closing(sqlite3.connect(other.path)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM drafts WHERE scope_key=?",
                                            (sibling.encode(),)).fetchone()[0], 1)
                row = db.execute("SELECT payload_json FROM drafts WHERE scope_key=?", (scope.encode(),)).fetchone()
                self.assertEqual(json.loads(row[0])["text"], "newer")
        finally:
            writer.close()
            other.close()

    def test_empty_editor_cannot_replace_external_insert(self):
        scope = ScopeKey("session", "new")
        self.assertEqual(self.coordinator.get(scope)["text"], "")
        other = ChatStateRepository(self.directory)
        writer = DraftCoordinator(other)
        try:
            self.assertTrue(writer.update(scope, text="external", immediate=True))
        finally:
            writer.close()
            other.close()
        self.assertEqual(self.coordinator.update(scope, text="stale", immediate=True), 0)
        self.assertEqual(self.coordinator.get(scope)["text"], "external")

    def test_viewports_only_upgrade(self):
        with closing(sqlite3.connect(self.repository.path)) as db:
            db.execute("CREATE TABLE viewports(scope_key TEXT PRIMARY KEY, owner_id TEXT, "
                       "updated_ms INTEGER, payload_json TEXT)")
            db.execute("PRAGMA user_version=1")
        self.reopen()
        scope = ScopeKey("session", "legacy")
        self.assertFalse(self.coordinator.get(scope).get("loadFailed"))
        self.assertEqual(self.coordinator.update(scope, text="saved", immediate=True), 1)
        self.reopen()
        self.assertEqual(self.coordinator.get(scope)["text"], "saved")

    def test_future_schema_is_read_only(self):
        with closing(sqlite3.connect(self.repository.path)) as db:
            db.execute("PRAGMA user_version=2")
        self.reopen()
        scope = ScopeKey("session", "future")
        self.assertTrue(self.coordinator.get(scope).get("loadFailed"))
        self.assertEqual(self.coordinator.update(scope, text="edit"), 0)
        self.assertEqual(self.coordinator.update(ScopeKey("side", "future"), text="edit", immediate=True), 0)
        self.coordinator.close()
        self.repository.close()
        self.assertFalse(self.repository.draft_pending)
        self.assertFalse(self.repository.pending)

    def corrupt_row(self, **fields):
        scope = ScopeKey('session', 'example')
        self.coordinator.update(scope, text='initial')
        self.coordinator.flush(wait=True)
        with closing(sqlite3.connect(self.repository.path)) as db:
            db.execute('UPDATE drafts SET payload_json=? WHERE scope_key=?',
                       (json.dumps(fields), scope.encode()))
            db.commit()
        self.reopen()
        return self.repository.get_draft(scope)

    def test_full_text_and_twenty_large_descriptors_round_trip(self):
        scope = ScopeKey('session', 'large')
        text = '\x01' * 524288
        files = [dict(id=str(i), kind='file', path=str(self.directory / str(i)), name='a' * 65000)
                 for i in range(20)]
        self.coordinator.update(scope, text=text, attachments=files, cursorPosition=42, composerScrollY=19.5)
        self.coordinator.flush(wait=True)
        self.reopen()
        row = self.repository.get_draft(scope)
        self.assertEqual(row['text'], text)
        self.assertEqual(row['attachments'], files)
        self.assertEqual((row['cursorPosition'], row['composerScrollY']), (42, 19.5))

    def test_corrupt_rows_count_only_valid_attachments(self):
        good = dict(id='file', kind='file', path=str(self.directory / 'note.txt'))
        with self.assertLogs('app.chat_state_store', level='WARNING'):
            row = self.corrupt_row(version=1, text='keep', attachments=[{}] * 20 + [good])
        self.assertEqual(row['text'], 'keep')
        self.assertEqual([ref['id'] for ref in row['attachments']], ['file'])

    def test_storage_clamps_utf16_without_sorting_selection(self):
        for scroll in (-50, float('nan'), float('inf')):
            with self.subTest(scroll=scroll):
                state = self.corrupt_row(version=1, text='a🙂', cursorPosition=99,
                                         selectionStart=90, selectionEnd=-2, composerScrollY=scroll)
                self.assertIsNotNone(state)
                self.assertEqual((state['cursorPosition'], state['selectionStart'],
                                  state['selectionEnd'], state['composerScrollY']), (3, 3, 0, 0.0))

    def test_storage_rejects_boolean_version(self):
        self.assertIsNone(self.corrupt_row(version=True, text='bad'))

    def test_storage_isolates_invalid_attachment_fields(self):
        good = {'id': 'note', 'kind': 'file', 'path': str(self.directory / 'note.txt'), 'localFile': True}
        bad = [dict(good, **fields) for fields in (
            {'localFile': 'oops'}, {'size': True}, {'name': 3}, {'kind': []}, {'unavailable': 1})]
        with self.assertLogs('app.chat_state_store', level='WARNING'):
            state = self.corrupt_row(version=1, text='keep', attachments=bad + [good])
        self.assertEqual(state['text'], 'keep')
        self.assertEqual(state['attachments'], [dict(good, name='note.txt')])

    def test_child_attachments_keep_parent_until_last_child_clears(self):
        parent = ScopeKey.workspace('project', 'slot')
        child = ScopeKey('subagent', parent.encode(), 'agent')
        self.coordinator.update(child, attachments=[{'id': 'note', 'kind': 'file', 'path': str(self.directory / 'note.txt')}])
        self.reopen()
        self.assertEqual(self.coordinator.list_workspace(parent.owner), [parent])
        self.coordinator.update(child, attachments=[])
        self.assertEqual(self.coordinator.list_workspace(parent.owner), [])

    def test_round_trip_keeps_editor_metadata_and_does_not_touch_preferences(self):
        scope = ScopeKey('workspace_draft', 'workspace', 'draft', 'builtin')
        self.coordinator.update(scope, text='甲🙂乙', attachments=[{
            'id': 'note', 'kind': 'file', 'path': str(self.directory / 'note.txt'), 'name': 'note.txt',
        }], cursor=2, anchor=4, selectionEnd=1, scrollY=18.5)
        self.coordinator.flush(wait=True)
        self.reopen()
        state = self.coordinator.get(scope)
        self.assertEqual(state['text'], '甲🙂乙')
        self.assertEqual(state['cursorPosition'], 2)
        self.assertEqual(state['selectionStart'], 4)
        self.assertEqual(state['selectionEnd'], 1)
        self.assertEqual(state['composerScrollY'], 18.5)
        self.assertEqual(state['attachments'][0]['path'], str(self.directory / 'note.txt'))
        self.assertFalse((self.directory / 'settings.json').exists())

    def test_migration_moves_children_and_does_not_leave_source(self):
        source = ScopeKey('session', 'source')
        child = ScopeKey('subagent', source.owner, 'worker')
        target = ScopeKey('session', 'target')
        self.coordinator.update(source, text='main')
        self.coordinator.update(child, text='child')
        self.coordinator.flush(wait=True)
        self.assertTrue(self.coordinator.migrate(source, target))
        self.coordinator.flush(wait=True)
        self.assertIsNone(self.repository.get_draft(source))
        self.assertEqual(self.repository.get_draft(target)['text'], 'main')
        migrated_child = ScopeKey('subagent', target.owner, 'worker')
        self.assertEqual(self.repository.get_draft(migrated_child)['text'], 'child')

    def test_binary_attachment_is_rejected_without_losing_text(self):
        scope = ScopeKey('session', 'safe')
        self.coordinator.update(scope, text='keep')
        revision = self.coordinator.update(scope, attachments=[{'data': 'bytes'}])
        self.coordinator.flush(wait=True)
        self.assertEqual(revision, 1)
        self.assertEqual(self.coordinator.get(scope)['text'], 'keep')
        self.assertEqual(self.coordinator.get(scope)['attachments'], [])

    def test_corrupt_row_is_a_miss(self):
        scope = ScopeKey('session', 'broken')
        self.coordinator.update(scope, text='value')
        self.coordinator.flush(wait=True)
        with closing(sqlite3.connect(self.repository.path)) as db, db:
            db.execute('UPDATE drafts SET payload_json=? WHERE scope_key=?',
                       (json.dumps({'version': 1, 'text': ['bad']}), scope.encode()))
        self.reopen()
        self.assertIsNone(self.repository.get_draft(scope))

    def test_failed_write_keeps_latest_memory(self):
        scope = ScopeKey('session', 'retry')
        self.coordinator.update(scope, text='retained')
        with patch('app.chat_state_store.sqlite3.connect', side_effect=sqlite3.OperationalError('locked')):
            self.coordinator.flush()
        self.assertEqual(self.coordinator.get(scope)['text'], 'retained')

    def test_promotion_does_not_move_sibling_workspace_drafts(self):
        source = ScopeKey.workspace("project", "first")
        sibling = ScopeKey.workspace("project", "second")
        external = ScopeKey.workspace("project", "third", "external_pi")
        target = ScopeKey("session", "saved")
        for scope in (source, sibling, external):
            self.coordinator.update(scope, text=scope.child)
            self.coordinator.update(ScopeKey("side", scope.encode(), runtime=scope.runtime),
                                    text="child " + scope.child)
        self.assertTrue(self.coordinator.migrate(source, target))
        self.reopen()
        self.assertEqual(self.coordinator.get(target)["text"], "first")
        self.assertEqual(self.coordinator.get(ScopeKey("side", "saved"))["text"], "child first")
        for scope in (sibling, external):
            self.assertEqual(self.coordinator.get(scope)["text"], scope.child)
            self.assertEqual(self.coordinator.get(ScopeKey("side", scope.encode(), runtime=scope.runtime))["text"],
                             "child " + scope.child)

    def test_debounce_and_delete_before_timer_fires(self):
        scope = ScopeKey("session", "discard")
        self.coordinator.update(scope, text="draft")
        self.assertEqual(self.coordinator._idle.interval(), 500)
        self.assertEqual(self.coordinator._maximum.interval(), 3000)
        self.assertTrue(self.coordinator._maximum.isActive())
        self.coordinator._maximum.timeout.emit()
        self.repository.flush()
        self.assertEqual(self.repository.get_draft(scope)["text"], "draft")
        self.coordinator.update(scope, text="newer")
        self.coordinator.update(ScopeKey("side", scope.owner), text="question")
        self.coordinator.delete_owner(scope.owner)
        self.coordinator._idle.timeout.emit()
        self.reopen()
        self.assertIsNone(self.repository.get_draft(scope))
        self.assertIsNone(self.repository.get_draft(ScopeKey("side", scope.owner)))

    def test_migration_conflict_keeps_source(self):
        source = ScopeKey('session', 'source')
        target = ScopeKey('session', 'target')
        self.coordinator.update(source, text='source')
        self.coordinator.update(target, text='existing')
        self.coordinator.flush(wait=True)
        self.assertFalse(self.coordinator.migrate(source, target))
        self.assertEqual(self.repository.get_draft(source)['text'], 'source')
        self.assertEqual(self.repository.get_draft(target)['text'], 'existing')

    def test_workspace_limit_rejects_new_nonempty_entry_without_eviction(self):
        self.repository.draft_limit = 256
        owner = 'workspace'
        scopes = [ScopeKey('workspace_draft', owner, str(i)) for i in range(20)]
        for scope in scopes:
            self.coordinator.update(scope, text='value')
        self.coordinator.flush(wait=True)
        extra = ScopeKey('workspace_draft', owner, 'extra')
        self.assertEqual(self.coordinator.update(extra, text='keep'), 1)
        self.coordinator.flush(wait=True)
        self.assertIsNone(self.repository.get_draft(extra))
        self.assertEqual(self.repository.get_draft(scopes[0])['text'], 'value')

    def test_disk_migration_moves_children_owned_by_source_key(self):
        source = ScopeKey('session', 'source')
        child = ScopeKey('subagent', source.encode(), 'worker')
        target = ScopeKey('session', 'target')
        self.coordinator.update(source, text='source')
        self.coordinator.update(child, text='child')
        self.coordinator.flush(wait=True)
        self.coordinator.close()
        self.repository.close()
        self.repository = ChatStateRepository(self.directory)
        self.coordinator = DraftCoordinator(self.repository)
        self.assertTrue(self.coordinator.migrate(source, target))
        self.coordinator.flush(wait=True)
        self.assertEqual(self.repository.get_draft(target)['text'], 'source')
        migrated = ScopeKey('subagent', target.owner, 'worker')
        self.assertEqual(self.repository.get_draft(migrated)['text'], 'child')
