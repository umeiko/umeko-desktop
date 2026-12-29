"""Offline attachment contracts for Database spreadsheet routing."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from PySide6.QtCore import QUrl
from PySide6.QtCore import QObject, Signal

from app.controller import Controller
from app.controller_runtime import PiControllerMixin
from app.message_attachments import attachment_prompt
from app.pi_sessions import SessionState


class _Database:
    def __init__(self):
        self.preflight_calls = []
        self.document_preflight_calls = []
        self.fail = set()
        self.installed = True
        self.sessionEnabled = True
        self.supportsDocuments = True

    def enabled_for(self, record):
        return True

    def preflight(self, record, items):
        self.preflight_calls.append([item['name'] for item in items])
        if any(item['name'] in self.fail for item in items):
            raise ValueError('这个表格文件已损坏或无法读取，请检查文件后重试。')

    def _knowledge_preflight(self, action, path, **kwargs):
        self.document_preflight_calls.append((action, path))
        if Path(path).name in self.fail:
            raise ValueError('该文档是空的，没有可索引的文字内容。')


class _SendHarness(PiControllerMixin, QObject):
    changed = Signal()

    def __init__(self, root):
        super().__init__()
        self._database = _Database()
        self._view = SessionState(id='chat', workspace=str(root), provider='demo', model='demo-model', ready=True)
        self._cowork = NS(active=False, activeRole=True, image_paths_only=lambda record: False)
        self.toast = NS(emit=Mock())
        self.attachmentsChanged = Mock()
        self.editorText = Mock()
        self.chatChanged = Mock()
        self.piCommandStarted = Mock()
        self.transcriptChanged = Mock()
        self._sessions = []
        self._project_drafts = {}
        self._kernel_busy = False
        self._last_send_error = ''
        self.language = 'zh'
        self.runningInputDelivery = 'afterTask'
        self.store = NS(data={
            'selectedProvider': 'demo', 'selectedModel': 'demo-model',
            'sessionMeta': {'chat': {}}, 'projects': [], 'removedProjects': [],
            'desktop': {'composerSuggestions': False},
        })
        self.gateway = NS(model_group_descriptor=lambda: None,
                          supports_vision=lambda model, provider: True)
        self.desktopPlugins = NS(checkpoint_locked=lambda workspace: False)
        self._repair_model_group_selection = lambda record: None
        self._reasoning_levels = lambda record=None: []
        self._can_analyze_attachments = lambda model, provider: False
        self._auxiliary_vision = lambda: {'model': '', 'toolEnabled': False}
        self._apply_pending_selection = lambda record: None
        self._index_record = lambda record: None
        self._save_session = lambda: None
        self._write_pi = Mock()
        self._command_pi = Mock(return_value=True)

    @property
    def database(self):
        return self._database


class DatabaseAttachmentTests(unittest.TestCase):
    def make_controller(self, root):
        controller = NS()
        controller._view = SessionState(workspace=str(root))
        controller._database = _Database()
        controller.database = controller._database
        controller._cowork = NS(image_paths_only=lambda record: False)
        controller.toast = NS(emit=Mock())
        controller.attachmentsChanged = NS(emit=Mock())
        controller._file_attachment = lambda url, **kwargs: {
            'id': Path(QUrl(url).toLocalFile()).stem,
            'name': Path(QUrl(url).toLocalFile()).name,
            'path': QUrl(url).toLocalFile(), 'kind': 'file', 'localFile': True,
        }
        return controller

    def test_each_spreadsheet_is_preflighted_and_bad_sibling_is_removed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bad, good = root / 'bad.xls', root / 'good.xlsx'
            bad.write_bytes(b'x')
            good.write_bytes(b'x')
            controller = self.make_controller(root)
            controller._database.fail.add('bad.xls')
            with patch('app.remote_attachments.service') as service:
                service.return_value.stage = Mock()
                raw = json.dumps([QUrl.fromLocalFile(str(bad)).toString(), QUrl.fromLocalFile(str(good)).toString()])
                self.assertTrue(Controller.addAttachments(controller, raw))
            self.assertEqual(controller._database.preflight_calls, [['bad.xls', 'good.xlsx'], ['bad.xls'], ['good.xlsx']])
            self.assertEqual([item['name'] for item in controller._view.attachments], ['good.xlsx'])
            self.assertEqual(controller._view.attachments[0]['databaseUsage'], 'database')
            controller.toast.emit.assert_called_once()
            self.assertIn('bad.xls：', controller.toast.emit.call_args.args[0])

    def test_batch_uses_one_native_check_and_honors_aggregate_space_errors(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            controller = self.make_controller(root)
            paths = [root / f"{i}.csv" for i in range(20)]
            raw = json.dumps([QUrl.fromLocalFile(str(path)).toString() for path in paths])
            with patch('app.remote_attachments.service'):
                Controller.addAttachments(controller, raw)
            self.assertEqual(controller.database.preflight_calls, [[path.name for path in paths]])
            self.assertEqual(len(controller._view.attachments), 20)
            harness = _SendHarness(root)
            harness._view.attachments = controller._view.attachments
            with patch.object(harness.database, 'preflight', side_effect=[ValueError('capacity')] + [None]*20):
                self.assertFalse(harness._send('inspect'))
            self.assertEqual(len(harness._view.attachments), 20)
            harness.toast.emit.assert_called_once_with('capacity')

    def test_database_usage_switch_preflights_only_when_returning_to_database(self):
        with tempfile.TemporaryDirectory() as td:
            controller = self.make_controller(Path(td))
            item = {'id': 'a', 'name': 'sheet.xls', 'path': str(Path(td) / 'sheet.xls'), 'kind': 'file',
                    'databaseUsage': 'ordinary'}
            controller._view.attachments = [item]
            self.assertTrue(Controller.setAttachmentDatabaseUsage(controller, 'a', 'ordinary'))
            self.assertEqual(controller._database.preflight_calls, [])
            self.assertTrue(Controller.setAttachmentDatabaseUsage(controller, 'a', 'database'))
            self.assertEqual(controller._database.preflight_calls, [['sheet.xls']])
            Controller.setAttachmentDatabaseUsage(controller, 'a', 'ordinary')
            controller._database.fail.add('sheet.xls')
            self.assertFalse(Controller.setAttachmentDatabaseUsage(controller, 'a', 'database'))
            self.assertEqual(item['databaseUsage'], 'ordinary')
            self.assertTrue(controller.toast.emit.call_args.args[0].startswith('sheet.xls：'))

    def test_reference_documents_default_to_ordinary_and_are_not_preflighted(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = root / '说明.md'
            path.write_text('正文', encoding='utf-8')
            controller = self.make_controller(root)
            with patch('app.remote_attachments.service') as service:
                service.return_value.stage = Mock()
                self.assertTrue(Controller.addAttachments(controller, json.dumps([QUrl.fromLocalFile(str(path)).toString()])))
            self.assertEqual(controller._view.attachments[0].get('databaseUsage'), 'ordinary')
            self.assertEqual(controller._database.document_preflight_calls, [])

    def test_reuse_library_document_preserves_the_marker_without_another_upload(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = root / 'guide.md'
            path.write_text('policy')
            controller = self.make_controller(root)
            controller.database.existing_document = lambda name: Path(name) == path
            with patch('app.remote_attachments.service'):
                Controller.addAttachments(controller, json.dumps([path.as_uri()]))
            item = controller._view.attachments[0]
            self.assertEqual(item['databaseUsage'], 'existing')
            self.assertTrue(Controller.setAttachmentDatabaseUsage(controller, item['id'], 'ordinary'))
            self.assertTrue(Controller.setAttachmentDatabaseUsage(controller, item['id'], 'existing'))
            host = _SendHarness(root)
            host.database.existing_document = Mock(return_value=False)
            host._view.attachments = [item]
            self.assertFalse(host._send('inspect'))
            host.database.existing_document.return_value = True
            self.assertTrue(host._send('inspect'))
            args = host._command_pi.call_args.kwargs
            self.assertEqual(args['databaseIndexedDocuments'], ['guide.md'])
            self.assertEqual(args['databaseDocumentUsages'], {str(path.resolve()): 'existing'})
            self.assertEqual(args['databaseOrdinaryFiles'], [])

    def test_document_mode_switch_runs_document_check_and_keeps_ordinary_on_failure(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            path = root / '说明.pdf'
            path.write_bytes(b'%PDF-1.7')
            controller = self.make_controller(root)
            item = {'id': 'doc', 'name': path.name, 'path': str(path), 'kind': 'file', 'databaseUsage': 'ordinary'}
            controller._view.attachments = [item]
            self.assertTrue(Controller.setAttachmentDatabaseUsage(controller, 'doc', 'turn_ref'))
            self.assertEqual(item['databaseUsage'], 'turn_ref')
            self.assertEqual(controller._database.document_preflight_calls[0][0], 'document-check')
            controller._database.fail.add(path.name)
            self.assertFalse(Controller.setAttachmentDatabaseUsage(controller, 'doc', 'library'))
            self.assertEqual(item['databaseUsage'], 'ordinary')

    def test_documents_wait_for_upload_and_preserve_failed_draft(self):
        with tempfile.TemporaryDirectory() as td:
            host = _SendHarness(Path(td))
            db, record = host.database, host._view
            record.draft = 'inspect'
            item = dict(id='doc', name='guide.pdf', kind='file', path=str(Path(td) / 'guide.pdf'), databaseUsage='turn_ref')
            record.attachments = [item]
            db._key = Mock(return_value='a' * 16)
            db._submit = Mock()
            db._knowledge_workspace = Mock(return_value=(Path(td) / 'ui-cwd', 'project-scope'))
            db.daemon = Mock()
            db.upload_documents_for_turn = Mock(return_value=[('new', 'guide.pdf')])
            db.refresh_session_sources = Mock()
            record.phase = 'running'
            self.assertFalse(host._send('inspect'))
            record.phase = 'idle'
            record.stop_token = 'stopping'
            self.assertFalse(host._send('inspect'))
            db._submit.assert_not_called()
            record.stop_token = ''
            self.assertTrue(host._send('inspect'))
            work = db._submit.call_args.args[0]
            work()
            db.upload_documents_for_turn.assert_called_once_with(
                'a' * 16, [item], workdir=Path(td) / 'ui-cwd', workspace='project-scope')
            self.assertFalse(host._send('inspect'))
            db._submit.call_args.args[1](None, ValueError('empty'))
            host._command_pi.assert_not_called()
            self.assertEqual(record.attachments, [item])
            self.assertEqual(record.draft, 'inspect')
            self.assertTrue(host._send('inspect'))
            db._submit.call_args.args[1]([('new', 'guide.pdf')], None)
            self.assertIs(record.database_turn_daemon, db.daemon)
            self.assertEqual(host._command_pi.call_args.kwargs['databaseIndexedDocuments'], ['guide.pdf'])
            self.assertEqual(record.attachments, [])

    def test_document_upload_is_rolled_back_if_the_draft_or_destination_changes(self):
        with tempfile.TemporaryDirectory() as td:
            for change in ('draft', 'workspace', 'session'):
                with self.subTest(change=change):
                    host = _SendHarness(Path(td))
                    db, record = host.database, host._view
                    db._key = Mock(return_value='a' * 16)
                    db._knowledge_workspace = Mock(return_value=(Path(td), 'project'))
                    db._submit, db.rollback_documents = Mock(), Mock()
                    record.draft = 'inspect'
                    record.attachments = [dict(id=str(i), name='sample.pdf', kind='file',
                                               path=str(Path(td) / str(i) / 'sample.pdf'), databaseUsage=usage)
                                          for i, usage in enumerate(('turn_ref', 'library'))]
                    self.assertTrue(host._send(record.draft))
                    self.assertTrue(all(item['indexing'] for item in Controller.attachments.fget(host)))
                    if change == 'session':
                        host._view = SessionState(id='other')
                    else:
                        setattr(record, change, 'changed')
                    uploaded = [('tmp', 'sample.pdf'), ('library', 'sample.pdf')]
                    db._submit.call_args.args[1](uploaded, None)
                    host._command_pi.assert_not_called()
                    self.assertEqual(db._submit.call_count, 2)
                    db._submit.call_args.args[0]()
                    db.rollback_documents.assert_called_once_with('a' * 16, uploaded)
                    self.assertFalse(record._database_upload_lock)
                    self.assertEqual(len(record.attachments), 2)

    def test_mixed_broken_table_rejects_before_document_upload(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bad = root / 'bad.xlsx'
            doc = root / 'guide.md'
            bad.write_bytes(b'broken')
            doc.write_text('reference', encoding='utf8')
            host = _SendHarness(root)
            host._database.fail.add(bad.name)
            host._database._submit = Mock()
            host._database._knowledge_workspace = Mock(return_value=(root, 'project-scope'))
            host._view.attachments = [
                {'id': 'bad', 'name': bad.name, 'path': str(bad), 'kind': 'file', 'databaseUsage': 'database'},
                {'id': 'doc', 'name': doc.name, 'path': str(doc), 'kind': 'file', 'databaseUsage': 'library'},
            ]
            self.assertFalse(host._send('inspect'))
            self.assertEqual(host._database.preflight_calls, [[bad.name]])
            host._database._submit.assert_not_called()

    def test_running_payload_carries_ordinary_paths_and_starter_target(self):
        record = SessionState()
        record.staged_starter = ('What is here?', 'source-1', 'global')
        attachment = {'kind': 'file', 'path': 'table.xlsx', 'databaseUsage': 'ordinary'}
        fields, had_target = PiControllerMixin._database_send_fields(PiControllerMixin(), record, ' What is here? ', [attachment])
        self.assertTrue(had_target)
        self.assertEqual(fields['databaseOrdinaryFiles'], [str(Path('table.xlsx').resolve())])
        self.assertEqual(fields['databaseTargetSource'], {'sourceId': 'source-1', 'scope': 'global'})
        PiControllerMixin._consume_database_starter(record, had_target)
        self.assertIsNone(record.staged_starter)

    def test_engine_off_sends_new_and_previously_staged_tables_as_ordinary(self):
        with tempfile.TemporaryDirectory() as td:
            for running in (False, True):
                harness = _SendHarness(Path(td))
                harness.database.enabled_for = lambda record: False
                harness.database.sessionEnabled = False
                staged = dict(id='old', kind='file', path=str(Path(td) / 'old.xlsx'),
                              name='old.xlsx', databaseUsage='database')
                fresh = dict(id='new', kind='file', path=str(Path(td) / 'new.CSV'), name='new.CSV')
                harness._view.attachments = [staged, fresh]
                self.assertFalse(Controller.setAttachmentDatabaseUsage(harness, 'new', 'database'))
                if running:
                    harness._view.phase = 'running'
                self.assertTrue(harness._send('inspect'))
                payload = harness._write_pi.call_args.args[0] if running else harness._command_pi.call_args.kwargs
                self.assertEqual(harness.database.preflight_calls, [])
                self.assertEqual(payload['databaseOrdinaryFiles'],
                                 [str(Path(item['path']).resolve()) for item in (staged, fresh)])
                self.assertEqual(staged['databaseUsage'], 'database')
                self.assertNotIn('databaseUsage', fresh)

    def test_send_paths_carry_ordinary_metadata_and_preflight_failure_keeps_draft(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'ordinary.xlsx'
            path.write_bytes(b'fixture')
            for mode in ('prompt', 'follow-up', 'steer', 'native-steer'):
                harness = _SendHarness(Path(td))
                item = {'id': 'sheet', 'name': path.name, 'path': str(path), 'kind': 'file', 'databaseUsage': 'ordinary'}
                harness._view.attachments = [item]
                harness._view.staged_starter = ('inspect', 'sales', 'project')
                if mode == 'prompt':
                    sent = harness._send('inspect')
                    payload = harness._command_pi.call_args.kwargs
                else:
                    harness._view.phase = 'running'
                    sent = harness._send('inspect', steering=mode == 'steer', native_steer=mode == 'native-steer')
                    payload = harness._write_pi.call_args.args[0]
                self.assertTrue(sent, mode)
                self.assertEqual(harness._database.preflight_calls, [])
                self.assertEqual(payload['databaseTargetSource'], {'sourceId': 'sales', 'scope': 'project'})
                self.assertIsNone(harness._view.staged_starter)
                self.assertEqual(payload['databaseOrdinaryFiles'], [str(path.resolve())])
                self.assertIn('inspect', payload['text'])
                self.assertIn(str(path), payload['text'])

    def test_memory_gets_only_original_composer_text_for_idle_and_queued_turns(self):
        with tempfile.TemporaryDirectory() as td:
            for mode in ('prompt', 'follow-up', 'steer', 'native-steer'):
                harness = _SendHarness(Path(td))
                harness.quoteMem = NS(client=Mock(return_value={'instance': 'one'}))
                harness._view.attachments = [dict(kind='file', name='example.txt', path=str(Path(td) / 'example.txt'))]
                if mode != 'prompt':
                    harness._view.phase = 'running'
                self.assertTrue(harness._send('2', steering=mode == 'steer', native_steer=mode == 'native-steer'))
                payload = (harness._command_pi.call_args.kwargs if mode == 'prompt'
                           else harness._write_pi.call_args.args[0])
                self.assertEqual(payload['quoteMem'], {'instance': 'one', 'text': '2'})
                self.assertIn('example.txt', payload['text'])
            harness.store.data['sessionMeta']['chat']['pluginSession'] = {'plugin': 'sample'}
            self.assertTrue(harness._send('private'))
            self.assertNotIn('quoteMem', harness._write_pi.call_args.args[0])

    def test_send_preflight_error_names_file_and_preserves_composer_state(self):
        with tempfile.TemporaryDirectory() as td:
            harness = _SendHarness(Path(td))
            path = Path(td) / 'bad.xls'
            path.write_bytes(b'fixture')
            harness._database.fail.add(path.name)
            harness._view.draft = 'keep this draft'
            harness._view.attachments = [{'id': 'bad', 'name': path.name, 'path': str(path), 'kind': 'file'}]
            self.assertFalse(harness._send('keep this draft'))
            self.assertEqual(harness._view.draft, 'keep this draft')
            self.assertEqual(len(harness._view.attachments), 1)
            self.assertEqual(harness.toast.emit.call_args.args[0], f'{path.name}：这个表格文件已损坏或无法读取，请检查文件后重试。')

    def test_stop_and_queue_restore_keep_ordinary_database_usage(self):
        with tempfile.TemporaryDirectory() as td:
            harness = _SendHarness(Path(td))
            path = Path(td) / 'ordinary.csv'
            path.write_bytes(b'fixture')
            item = {'id': 'sheet', 'name': path.name, 'path': str(path), 'kind': 'file', 'databaseUsage': 'ordinary'}
            harness._view.attachments = [item]
            harness._view.phase = 'running'
            harness._view.stop_token = 'stopping'
            self.assertTrue(harness._send('queued'))
            pending = harness._view.prompt_after_stop
            self.assertEqual(pending[0:2], ('queued', False))
            self.assertEqual(pending[2]['databaseOrdinaryFiles'], [str(path.resolve())])
            harness._view.attachments = []
            harness._restore_queued(harness._view, [{'text': attachment_prompt('queued', [item]), **pending[2]}])
            self.assertEqual(harness._view.attachments[0]['databaseUsage'], 'ordinary')


if __name__ == '__main__':
    unittest.main()
