"""Database widget integration, isolated from user data and the Windows engine."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from app.database import DatabaseManager
from app.database_widget import execute, request
from tests import test_database


class DatabaseWidgetTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(directory).resolve()
        self.work = self.root / 'workspace'
        self.work.mkdir()
        self.b = test_database.DatabaseManagerTests.make_backend(self, directory)
        self.b._view.workspace = str(self.work)
        self.b.localCapabilities._request = Mock()
        self.db = self.b.database = DatabaseManager(self.b)
        self.addCleanup(self.db.close)
        self.db._disk['capabilities'] = ['documents_v1', 'knowledge_v1', 'knowledge_preview_v1']
        self.db.daemon.ensure = Mock()
        self.db.daemon.request = Mock(return_value={'id': 'doc'})
        self.db.timer = Mock()
        self.db._refresh = Mock()

        def submit(fn, done):
            try:
                result = fn()
            except Exception as exc:
                done(None, exc)
            else:
                done(result, None)
        self.db._submit = submit
        self.manager = NS(b=self.b)

    def invoke(self, action, **args):
        output = []
        execute(self.manager, dict(action=action, **args),
                lambda result=None, error=None: output.append((result, error)))
        self.assertEqual(len(output), 1)
        result, error = output[0]
        if error:
            raise ValueError(error) if isinstance(error, str) else error
        return result

    def test_clear_removes_both_logs_only_and_discards_inflight_page(self):
        db, record = self.db, self.b._view
        record.data_qa_id = 'a' * 16
        folder = db.daemon.home / 'history'
        folder.mkdir(parents=True)
        old = dict(run_id='engine', sql='select 1', timestamp=2000)
        path = folder / (record.data_qa_id + '.jsonl')
        other = folder / ('b' * 16 + '.jsonl')
        export = self.work / 'data.csv'
        for item in (path, other, export):
            item.write_text(json.dumps(old))
        db._merge(record, [dict(run_id='desktop', timestamp=3000, sql='select 2')])
        self.assertEqual(self.invoke('history', limit=1)['total'], 2)
        self.assertEqual(self.invoke('history', id='engine')['items'][0]['sql'], 'select 1')
        with self.assertRaises(ValueError):
            self.invoke('clear_history')
        self.assertTrue(path.exists())
        pending = []
        with patch.object(db.daemon, 'live', return_value=True), patch.object(db, '_submit',
                side_effect=lambda fn, callback: pending.append(callback)):
            db._history(record)
            db.loadTraceRows()
            self.assertTrue(self.invoke('clear_history', confirm=True)['cleared'])
            with patch.object(db, 'traceRowsReady') as signal:
                for complete in pending:
                    complete([old], None)
                signal.emit.assert_not_called()
        self.assertFalse(db._trace_path(record).exists())
        self.assertFalse(path.exists())
        self.assertTrue(other.is_file() and export.is_file())
        self.assertEqual(db.traceRows(''), [])
        db._merge(record, [dict(run_id='new', timestamp=4000)])
        self.assertEqual([r['run_id'] for r in db.traceRows('')], ['new'])

    def test_export_actions_only_open_real_csv_files_for_the_current_run(self):
        record = self.b._view
        record.data_qa_id = 'a' * 16
        folder = self.work / 'exports' / record.data_qa_id
        folder.mkdir(parents=True)
        export = folder / 'results.csv'
        export.write_text('amount')
        outside = self.work / 'outside.csv'
        outside.write_text('not an export')
        self.db._merge(record, [dict(run_id='good', sql='select 1', csv_path=str(export)),
                                dict(run_id='other', csv_path=str(outside))])
        with patch('app.plugin_file_actions.reveal_file', return_value=True) as open_file:
            self.invoke('reveal_csv', id='good')
            with self.assertRaisesRegex(ValueError, 'No CSV'):
                self.invoke('reveal_csv', id='other')
            open_file.assert_called_once_with(export)
        with patch.object(self.db, 'copySql') as copy:
            self.invoke('copy_sql', id='good')
            copy.assert_called_once_with('select 1')

    def test_existing_document_requires_the_same_original_and_live_id(self):
        guide = self.work / 'guide.md'
        guide.write_text('content')
        other = self.root / guide.name
        other.write_text('content')
        doc = self.invoke('add', kind='document', path=guide.name, scope='project')
        self.assertEqual(doc['id'], 'doc')
        key = self.db.workspaceScopeId
        self.db._knowledge_rows['project', key] = dict(documents=[dict(id='doc', display_name=guide.name)])
        self.assertTrue(self.db.existing_document(guide))
        self.assertFalse(self.db.existing_document(other))
        with patch('app.plugin_file_actions.reveal_file', return_value=True) as reveal:
            self.invoke('reveal', scope='project', kind='document', id='doc')
            reveal.assert_called_once_with(guide)
        guide.write_text('new version')
        self.assertFalse(self.db.existing_document(guide))
        with patch.object(self.db, '_cold_knowledge', return_value=self.db._knowledge_rows['project', key]):
            self.invoke('replace', kind='document', scope='project', id='doc', path=guide.name, confirm=True)
        self.assertTrue(self.db.existing_document(guide))
        self.db._knowledge_rows['project', key]['documents'] = []
        self.assertFalse(self.db.existing_document(guide))
        self.invoke('delete', kind='document', scope='project', id='doc', confirm=True)
        self.assertFalse(self.db._origins_path('project', key).exists())
        self.assertTrue(guide.exists())

    def test_chat_table_import_can_be_located_when_only_a_display_name_is_available(self):
        table = self.work / 'sales.csv'
        table.write_text('x\n1')
        key = self.db._key(self.b._view, True)
        self.db.remember_table_import(self.b._view, dict(args={'path': str(table)},
            result=json.dumps(dict(result=json.dumps(dict(source_id='s1'))))))
        with patch.object(self.db, 'sourcesFor', return_value=[dict(source_id='s1', name=table.name)]), \
                patch('app.plugin_file_actions.reveal_file', return_value=True) as reveal:
            self.assertTrue(self.db.revealSource('session', key, 'table', 's1'))
            reveal.assert_called_once_with(table)
            self.assertFalse(self.db.revealSource('session', key, 'table', 's2'))

    def test_workspace_scope_and_write_failures(self):
        table = self.work / 'sales.csv'
        table.write_text('x\n1')
        outside = self.root / 'outside.csv'
        outside.write_text('x\n2')
        for args in (dict(path='../outside.csv'), dict(path='sales.csv', scope='another'),
                     dict(path='sales.csv', scope_id='other')):
            with self.assertRaises(ValueError):
                self.invoke('add', kind='table', **args)
        self.db.daemon.request.assert_not_called()
        self.db.daemon.request.return_value = {'source_id': 'orders'}
        self.invoke('add', kind='table', path='sales.csv', scope='global')
        self.assertEqual(self.db.daemon.request.call_args.args[:2], ('POST', '/admin/scopes/global/sources'))
        self.db.daemon.request.side_effect = RuntimeError('offline')
        with self.assertRaises(ValueError):
            self.invoke('rebuild', kind='table', id='orders', scope='global')
        with self.assertRaisesRegex(RuntimeError, 'offline'):
            self.invoke('add', kind='rule', scope='global', payload=dict(title='Tax', content='Before tax'))

    def test_preview_uses_original_file_and_falls_back_only_for_unsupported_formats(self):
        db = self.db
        self.b.webviewAvailable = True
        with patch('app.plugin_file_actions.reveal_file', return_value=True) as reveal:
            for extension, preview in [('md', 'markdown'), ('txt', 'text'), ('pdf', 'pdf'),
                                       ('xlsx', 'xlsx'), ('csv', 'text'), ('xls', ''), ('docx', '')]:
                path = self.work / ('test.' + extension)
                path.touch()
                table = extension in ('xlsx', 'csv', 'xls')
                kind = 'table' if table else 'document'
                getter = 'sourcesFor' if table else 'documentsFor'
                with patch.object(db, getter, return_value=[dict(source_id='row', id='row', path=str(path))]):
                    result = db.previewSource('global', 'global', kind, 'row')
                    if preview:
                        self.assertEqual(result, dict(path=str(path), kind=preview))
                        reveal.assert_not_called()
                    else:
                        self.assertEqual(result, {})
                        reveal.assert_called_once_with(path)
                        reveal.reset_mock()
                    path.unlink()
                    self.assertEqual(db.previewSource('global', 'global', kind, 'row'), {})
                    reveal.assert_not_called()

    def test_proposals_and_commit_require_the_current_owners_preview(self):
        row = dict(run_id='one', rule_proposal=dict(title='Tax', desc='Deduct tax'))
        self.db._merge(self.b._view, [row])
        self.invoke('accept', id='one', kind='rule', scope='global', confirm=True)
        self.assertEqual(self.db.daemon.request.call_args.args[2]['content'], 'Deduct tax')
        self.assertEqual(self.db.traceRows('')[0]['proposal_state'], {'rule': 'accepted'})
        self.db._knowledge_preview = dict(scope='global', scope_id='global', preview_id='p',
            status='ready', visible=True, kind='rules', items=[dict(title='Tax', content='After tax')])
        for scope, uid in (('global', 'old'), ('session', 'p')):
            with self.assertRaises(ValueError):
                self.invoke('commit', id=uid, scope=scope, confirm=True)
        self.assertEqual(self.invoke('commit', id='p', scope='global', confirm=True)['status'], 'committed')

    def test_stale_session_and_disabled_tool_never_execute(self):
        self.manager.widget_tools = Mock()
        self.manager.response = Mock()
        self.manager.widget_tools.active.return_value = []
        record = self.b._view
        session = dict(token=record.key, workspace=record.workspace)
        with patch('app.database_widget.QTimer') as timer, patch.object(self.db, 'clearHistory') as clear:
            timer.singleShot.side_effect = lambda delay, owner, fn: fn()
            for token in (record.key, 'another-session'):
                request(self.manager, '{"action":"clear_history","confirm":true}', dict(session, token=token), 3000)
                self.assertFalse(self.manager.response.emit.call_args.args[1]['ok'])
                self.manager.widget_tools.active.return_value = [dict(widget='database', name='widget_database')]
            clear.assert_not_called()
