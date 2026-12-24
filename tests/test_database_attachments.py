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
        self.fail = set()

    def enabled_for(self, record):
        return True

    def preflight(self, record, items):
        self.preflight_calls.append([item['name'] for item in items])
        if items[0]['name'] in self.fail:
            raise ValueError('这个表格文件已损坏或无法读取，请检查文件后重试。')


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
            self.assertEqual(controller._database.preflight_calls, [['bad.xls'], ['good.xlsx']])
            self.assertEqual([item['name'] for item in controller._view.attachments], ['good.xlsx'])
            self.assertEqual(controller._view.attachments[0]['databaseUsage'], 'database')
            controller.toast.emit.assert_called_once()
            self.assertIn('bad.xls：', controller.toast.emit.call_args.args[0])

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
