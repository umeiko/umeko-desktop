"""Offline contract tests for the Controller-owned Database manager."""
import hashlib
import os
from tests.database_copy import DatabaseTranslations
from unittest.mock import patch
from app.pi_sessions import SessionState
from app.gateway import ConversationGrants
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

from app.database import DatabaseManager, data_busy, data_records, retire_idle


class DatabaseManagerTests(unittest.TestCase):
    def make_backend(self, root):
        support = patch('app.database.SUPPORTED', True)
        support.start()
        self.addCleanup(support.stop)
        store = NS(directory=Path(root), default_workspace=Path(root) / 'workspace',
                   data={'desktop': {'databaseDefaultEnabled': True}, 'sessionMeta': {},
                         'projects': [], 'agent': {}}, save=Mock())
        capabilities = NS(paths=Mock(side_effect=lambda asset: {'engine': 'rubik.exe', 'weights': 'bge.bin'}),
                          operationFinished=Mock(), activeOperation=None, _migration={}, _root=Path(root))
        pool = NS(records={})
        backend = NS(store=store, localCapabilities=capabilities, _pool=pool,
                     root=Path(root), _closing=False, private_server=NS(),
                     gateway=Mock(), toast=Mock())
        backend._view = SessionState()
        backend._pool.records['session'] = backend._view
        backend.private_server = NS(port=1234, data_grants=ConversationGrants())
        backend._write_pi = Mock()
        return backend

    def test_late_work_and_repeat_close_after_daemon_shutdown(self):
        with tempfile.TemporaryDirectory() as td:
            manager = DatabaseManager(self.make_backend(td))
            manager.close()
            work, done = Mock(), Mock()
            manager._submit(work, done)
            manager.close()
            work.assert_not_called()
            done.assert_not_called()

    def test_non_object_database_response_is_not_a_success(self):
        with tempfile.TemporaryDirectory() as td:
            backend = self.make_backend(td)
            manager = DatabaseManager(backend)
            self.addCleanup(manager.close)
            manager._refresh = Mock()
            manager._capture(backend._view, {'id': 'call', 'phase': 'end', 'result': ['bad']})
            self.assertFalse(manager.firstQuerySucceeded)

    def test_analysis_requires_explicit_session_opt_in_even_when_installed(self):
        with tempfile.TemporaryDirectory() as td:
            b = self.make_backend(td)
            b._cowork = NS(is_data_analysis=lambda r: r.cowork == 'analysis')
            record = b._view
            record.id = 'first'
            record.cowork = 'analysis'
            db = DatabaseManager(b)
            self.addCleanup(db.close)
            self.assertTrue(db.analysisAvailable)
            self.assertFalse(db.analysisPanel)
            self.assertFalse(db.enabled_for(record))
            self.assertTrue(db.enabled_for(SessionState()))
            db.setSessionEnabled(True)
            self.assertTrue(db.analysisPanel)
            record.database_enabled = None  # A reopened chat reads the saved choice.
            self.assertTrue(db.enabled_for(record))
            self.assertFalse(db.needs_analysis_setup(record))
            db.setSessionEnabled(False)
            record.database_enabled = None
            self.assertFalse(db.enabled_for(record))
            b.localCapabilities.paths.side_effect = lambda key: None
            self.assertFalse(db.needs_analysis_setup(record))
            record.id, record.database_enabled = 'second', None
            self.assertFalse(db.analysisAutoSetup)
            self.assertFalse(db.analysisPanel)
            db.setSessionEnabled(True)
            self.assertTrue(db.analysisAutoSetup)
            record.process = Mock()  # A worker may already be warming up without Database.
            db.setSessionEnabled(False)
            self.assertFalse(db.analysisAutoSetup)
            record.database_enabled = None
            self.assertFalse(db.needs_analysis_setup(record))
            db.setSessionEnabled(True)
            self.assertTrue(db.analysisAutoSetup)
            self.assertFalse(db.sessionEnabled)  # tools wait until installation completes
            b._write_pi.assert_not_called()
            record.process = None
            self.assertFalse(b.store.data['sessionMeta']['first']['databaseEnabled'])
            b.localCapabilities._request = Mock()
            db.preflight(record, [{'path': 'first.csv'}])
            self.assertEqual(b.localCapabilities._request.call_args.kwargs['paths'], ['first.csv'])
            b.store.data['agent']['safeMode'] = True
            self.assertFalse(db.needs_analysis_setup(record))
            self.assertFalse(db.analysisPanel)
            self.assertFalse(db.enabled_for(record))
            b.store.data['agent']['safeMode'] = False
            b._desktop_plugins = NS(settings={'enabled': {'database': False}})
            self.assertFalse(db.needs_analysis_setup(record))
            self.assertFalse(db.analysisPanel)
            b._desktop_plugins = None
            record.external_pi = True
            self.assertFalse(db.needs_analysis_setup(record))
            self.assertTrue(b.store.data['desktop']['databaseDefaultEnabled'])

    def test_analysis_install_holds_the_turn_only_once_and_obeys_stop(self):
        from app.controller_runtime import PiControllerMixin
        with tempfile.TemporaryDirectory() as td, patch('app.controller_runtime.QTimer') as timers:
            b = self.make_backend(td)
            b._cowork = NS(is_data_analysis=lambda r: r.cowork == 'analysis')
            manager = b.localCapabilities
            manager.paths.side_effect = lambda key: None
            manager.downloads = dict(active='', queued=[], paused=[], failed={})
            manager.perform = Mock(side_effect=lambda *_: manager.downloads.update(active='data-qa'))
            b._database = DatabaseManager(b)
            self.addCleanup(b._database.close)
            host = PiControllerMixin()
            host._database = b._database
            host._pending_pi_starts = []
            host._resume_pi_start, host._stop, host.toast = Mock(), Mock(), Mock()
            host._stop.side_effect = lambda record: host._pending_pi_starts.clear()
            first, other = b._view, SessionState()
            first.cowork = other.cowork = 'analysis'
            payload = {'type': 'prompt', 'text': '汇总', 'images': ['sample']}
            self.assertFalse(host._await_analysis_database(first, payload, None))
            manager.perform.assert_not_called()
            first.database_enabled = other.database_enabled = True
            self.assertFalse(host._await_analysis_database(first, {'type': 'inspect'}, None))
            self.assertFalse(host._await_analysis_database(first, payload, {'plugin': True}))
            def start(record):
                self.assertTrue(host._await_analysis_database(record, payload, None))
                return timers.return_value.timeout.connect.call_args.args[0]
            tick, stopped = start(first), start(other)
            manager.perform.assert_called_once_with('download', 'data-qa')
            tick()
            host._resume_pi_start.assert_not_called()
            host._pending_pi_starts.pop()  # Stop has removed the second turn
            manager.paths.side_effect = lambda key: {'engine': 'rubik.exe', 'weights': 'bge.bin'}
            stopped()
            tick()
            tick()
            host._resume_pi_start.assert_called_once_with(first, payload, None)
            self.assertIs(host._resume_pi_start.call_args.args[1], payload)
            manager.paths.side_effect = lambda key: None
            manager.downloads.update(active='', paused=['data-qa'])
            start(other)()
            host._stop.assert_called_once_with(other)
            manager.perform.assert_called_once()
            manager.downloads.update(paused=[])
            fail = start(other)
            manager.downloads.update(active='', failed={'data-qa': 'connection failed'})
            fail()
            host.toast.emit.assert_called_with('connection failed')
            host._resume_pi_start.assert_called_once()
            host._resume_pi_start.reset_mock()
            host._stop.reset_mock()
            pending = start(first)
            b._database.setSessionEnabled(False)
            pending()
            pending()
            host._stop.assert_not_called()
            host._resume_pi_start.assert_called_once_with(first, payload, None)
            self.assertEqual(manager.downloads['active'], 'data-qa')
            self.assertFalse(b._database.enabled_for(first))

    def test_non_local_sessions_skip_database_and_keep_attachment_staging(self):
        from app.controller import Controller
        from app.desktop_plugins import DesktopPlugins
        from PySide6.QtCore import QUrl
        with tempfile.TemporaryDirectory() as td:
            b = self.make_backend(td)
            b.database = db = DatabaseManager(b)
            self.addCleanup(db.close)
            b.store.data['projects'] = [{'path': td}, {'path': 'remote'}]
            b._remote_project_for_workspace = lambda path: path == 'remote'
            b._cowork = Mock()
            b.attachmentsChanged = Mock()
            b._file_attachment = Mock(return_value={'path': 'sample.csv'})
            plugins = DesktopPlugins.__new__(DesktopPlugins)
            plugins.b, plugins.closed = b, False
            for external, workspace in [(True, td), (False, 'remote')]:
                record = b._view
                record.workspace, record.external_pi = workspace, external
                record.attachments = []
                record.database_enabled = False
                db.setSessionEnabled(True)
                self.assertFalse(record.database_enabled)
                self.assertFalse(db.enabled_for(record))
                self.assertFalse(plugins.openPage('database'))
                self.assertEqual([p['workspace'] for p in db.projects], [td])
                with patch('app.remote_attachments.service') as service, patch.object(db, 'preflight') as check:
                    url = QUrl.fromLocalFile(str(Path(td) / 'sample.csv')).toString()
                    self.assertTrue(Controller.addAttachments(b, json.dumps([url])))
                    service.return_value.stage.assert_called_once()
                    check.assert_not_called()
            self.assertEqual(db.workspaceScopeId, '')

    def test_download_route_and_perform_overloads(self):
        from app.local_capabilities import LocalCapabilities
        network = Mock(coding_scope='coding')
        manager = NS(b=NS(cowork=NS(webNetwork=network)), busy=False, _pending=None, _rows={}, prepare=Mock())
        manager._start = lambda key, work, **kwargs: work(None, None)
        manager._download_asset = lambda key: LocalCapabilities._download_asset(manager, key)
        manager.enqueue = lambda *args: LocalCapabilities.enqueue(manager, *args)
        for extra in [(), ('',)]:
            LocalCapabilities.perform(manager, 'download', 'data-qa', *extra)
            manager.prepare.call_args.kwargs['route']('https://example.invalid/')
            network.route.assert_called_with({'scope': 'coding', 'url': 'https://example.invalid/'})
        self.assertEqual(network.route.call_count, 2)

    def test_private_root_and_scope_id(self):
        with tempfile.TemporaryDirectory() as td:
            backend = self.make_backend(td)
            manager = DatabaseManager(backend)
            self.addCleanup(manager.close)
            self.assertEqual(manager.private_root, Path(td) / 'cowork' / 'data-private')
            workspace = Path(td) / 'Workspace'
            expected = hashlib.sha256(os.path.normcase(str(workspace.resolve())).encode()).hexdigest()[:16]
            self.assertEqual(manager.scope_id(workspace), expected)

    def test_cold_bridge_read_does_not_start_daemon(self):
        with tempfile.TemporaryDirectory() as td:
            backend = self.make_backend(td)
            manager = DatabaseManager(backend)
            self.addCleanup(manager.close)
            bridge = manager.private_root / 'shared' / 'bridge.json'
            bridge.parent.mkdir(parents=True)
            bridge.write_text(json.dumps({'sources': {'global': [
                {'source_id': 's1', 'scope': 'global', 'name': 'book.xlsx',
                 'tables': [{'name': 'Sheet1', 'row_count': 2,
                             'columns': [{'name': 'amount', 'type': 'number'}]}]}
            ]}}), encoding='utf8')
            manager.daemon.ensure = Mock(side_effect=AssertionError('cold read woke daemon'))
            rows = manager.sourcesFor('global', 'global')
            self.assertEqual(rows[0]['source_id'], 's1')
            self.assertEqual(rows[0]['tables'][0]['columns'][0]['name'], 'amount')
            self.assertFalse(manager.daemon.live())

    def make_catalog(self, root):
        backend = self.make_backend(root)
        backend._view.data_qa_id = '000000000001'
        backend._view.workspace = root
        manager = DatabaseManager(backend)
        self.addCleanup(manager.close)
        bridge = manager.daemon.home / 'bridge.json'
        bridge.parent.mkdir(parents=True, exist_ok=True)
        return manager, bridge

    def test_ready_count_reads_one_snapshot_for_all_scopes(self):
        with tempfile.TemporaryDirectory() as td:
            db, bridge = self.make_catalog(td)
            db._disk = {'capabilities': ['documents_v1']}
            db._knowledge_rows[('global', 'global')] = {'documents': [{'id': 'doc'}]}
            bridge.write_text(json.dumps({
                'sessions': {db.sessionId: {'sources': [{'state': 'ready'}, {'state': 'paused'}]}},
                'scopes': {db.workspaceScopeId: {'files': [{'state': 'ready'}]}},
                'sources': {'global': [{'state': 'ready'}, {'scope': 'session', 'state': 'ready'}]},
            }), encoding='utf8')
            with patch.object(db, '_read', wraps=db._read) as read:
                self.assertEqual(db.readySourceCount, 4)
                read.assert_called_once_with(bridge, {})
            self.assertFalse(db.daemon.live())

    def test_ready_count_tracks_external_edits_even_with_same_size_and_mtime(self):
        with tempfile.TemporaryDirectory() as td:
            db, bridge = self.make_catalog(td)
            def write(state):
                bridge.write_text(json.dumps({'sources': {'global': [{'state': state}]}}), encoding='utf8')
            write('ready')
            stamp = bridge.stat()
            self.assertEqual(db.readySourceCount, 1)
            write('error')
            os.utime(bridge, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            self.assertEqual(db.readySourceCount, 0)
            write('ready')
            os.utime(bridge, ns=(stamp.st_atime_ns, stamp.st_mtime_ns + 2_000_000_000))
            self.assertEqual(db.readySourceCount, 1)

    def test_ready_count_tracks_source_changes_and_catalog_replacement(self):
        with tempfile.TemporaryDirectory() as td:
            db, bridge = self.make_catalog(td)
            rows = []
            def publish(expected):
                temp = bridge.with_suffix('.tmp')
                temp.write_text(json.dumps({'sources': {'global': rows}}), encoding='utf8')
                temp.replace(bridge)
                self.assertEqual(db.readySourceCount, expected)
            self.assertEqual(db.readySourceCount, 0)
            rows.extend([{'source_id': 'a', 'state': 'ready'}, {'source_id': 'b', 'state': 'ready'}])
            publish(2)
            rows[0]['state'] = 'paused'
            publish(1)
            rows.pop()
            publish(0)
            bridge.write_text('{', encoding='utf8')
            self.assertEqual(db.readySourceCount, 0)
            rows[0]['state'] = 'ready'
            publish(1)
            bridge.unlink()
            self.assertEqual(db.readySourceCount, 0)

    def test_cold_source_mutations_do_not_escape_to_other_queries(self):
        with tempfile.TemporaryDirectory() as td:
            db, bridge = self.make_catalog(td)
            source = {'state': 'ready', 'tables': [{'columns': [{'name': 'amount'}]}]}
            bridge.write_text(json.dumps({'sources': {'global': [source]}}), encoding='utf8')
            rows = db.sourcesFor('global', 'global')
            rows[0]['state'] = 'paused'
            rows[0]['tables'][0]['columns'].clear()
            self.assertEqual(db.readySourceCount, 1)
            self.assertEqual(db.sourcesFor('global', 'global'), [source])

    def test_live_ready_count_uses_daemon_rows_without_reading_catalog(self):
        with tempfile.TemporaryDirectory() as td:
            db, _ = self.make_catalog(td)
            db._disk = {'capabilities': []}
            db._rows = {('session', db.sessionId): [], ('project', db.workspaceScopeId): [],
                        ('global', 'global'): [{'state': 'ready'}]}
            with patch.object(db.daemon, 'live', return_value=True), patch.object(db, '_read') as read:
                self.assertEqual(db.readySourceCount, 1)
                read.assert_not_called()

    def test_cold_starter_normalization_preserves_minimal_rows(self):
        with tempfile.TemporaryDirectory() as td:
            backend = self.make_backend(td)
            manager = DatabaseManager(backend)
            self.addCleanup(manager.close)
            bridge = manager.private_root / 'shared' / 'bridge.json'
            bridge.parent.mkdir(parents=True)
            bridge.write_text(json.dumps({'sources': {'global': [
                {'source_id': 'minimal', 'scope': 'global', 'name': 'minimal.xlsx'},
                {'source_id': 'suggested', 'scope': 'global', 'name': 'suggested.xlsx',
                 'suggested_questions': ['总计是多少？']},
            ]}}), encoding='utf8')
            rows = manager.sourcesFor('global', 'global')
            self.assertNotIn('starters', rows[0])
            self.assertEqual(rows[1]['starters'], ['总计是多少？'])

    def test_guide_persistence_and_unavailable_reason(self):
        with tempfile.TemporaryDirectory() as td:
            backend = self.make_backend(td)
            manager = DatabaseManager(backend)
            self.addCleanup(manager.close)
            self.assertFalse(manager.guideDismissed)
            self.assertFalse(manager.firstQuerySucceeded)
            manager.setGuideDismissed(True)
            self.assertTrue(manager.guideDismissed)
            backend.store.data['agent']['safeMode'] = True
            self.assertEqual(manager.unavailableReason, '安全模式下数据库暂停使用。关闭安全模式后即可继续。')

    def test_successful_trace_marks_first_query(self):
        for status in ('success', 'ok'):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as td:
                backend = self.make_backend(td)
                manager = DatabaseManager(backend)
                self.addCleanup(manager.close)
                record = backend._view
                manager.handle_event(record, dict(type='database_trace', phase='start', id='first', args={'question': '总计'}))
                manager.handle_event(record, dict(type='database_trace', phase='end', id='first',
                                                   result=dict(run_id='run', sql='select 1', status=status)))
                self.assertTrue(manager.firstQuerySucceeded)

    def test_guide_and_first_success_persist_across_real_store_reload(self):
        from app.storage import Store
        with tempfile.TemporaryDirectory() as td:
            profile = Path(td)
            store = Store(profile)
            backend = self.make_backend(td)
            backend.store = store
            manager = DatabaseManager(backend)
            self.addCleanup(manager.close)
            manager.setGuideDismissed(True)
            manager.handle_event(backend._view, dict(type='database_trace', phase='end', id='ok-run',
                                                     result=dict(run_id='run-ok', sql='select 1', status='ok')))
            self.assertTrue(manager.guideDismissed)
            self.assertTrue(manager.firstQuerySucceeded)
            reloaded = Store(profile)
            self.assertTrue(reloaded.data['desktop']['databaseGuideDismissed'])
            self.assertTrue(reloaded.data['desktop']['databaseFirstSuccess'])

    def test_cold_trace_read_accepts_list_and_object_forms(self):
        with tempfile.TemporaryDirectory() as td:
            backend = self.make_backend(td)
            manager = DatabaseManager(backend)
            self.addCleanup(manager.close)
            manager.private_root.mkdir(parents=True)
            backend._view.id = 'chat'
            path = manager.private_root / 'chat.database-traces.json'
            path.write_text(json.dumps({'items': [{'question': 'total', 'sql': 'select 1'}]}), encoding='utf8')
            self.assertEqual(manager.traceRows('chat')[0]['sql'], 'select 1')

    def test_cold_trace_read_includes_promoted_engine_history(self):
        with tempfile.TemporaryDirectory() as td:
            backend = self.make_backend(td)
            manager = DatabaseManager(backend)
            self.addCleanup(manager.close)
            record = backend._view
            record.data_qa_id = 'a' * 12
            manager.daemon.home.joinpath('history').mkdir(parents=True)
            manager.daemon.home.joinpath('history', 'a' * 12 + '.jsonl').write_text(
                json.dumps({'run_id': 'engine-run', 'sql': 'select 2', 'row_count': 1}) + '\n', encoding='utf8')
            rows = manager.traceRows('')
            self.assertEqual(rows[0]['run_id'], 'engine-run')
            self.assertEqual(rows[0]['sql'], 'select 2')

    def test_default_and_session_toggles_are_independent(self):
        with tempfile.TemporaryDirectory() as td:
            backend = self.make_backend(td)
            manager = DatabaseManager(backend)
            self.addCleanup(manager.close)
            self.assertTrue(manager.defaultEnabled)
            self.assertTrue(manager.sessionEnabled)
            manager.setSessionEnabled(False)
            self.assertFalse(manager.sessionEnabled)
            self.assertTrue(manager.defaultEnabled)
            manager.setDefaultEnabled(True)
            self.assertFalse(manager.sessionEnabled)
            self.assertTrue(manager.defaultEnabled)

    def test_unrelated_sidebar_parent_does_not_block_current_workspace(self):
        with tempfile.TemporaryDirectory() as td:
            b = self.make_backend(td)
            b.store.data['projects'] = [dict(path=td)]
            manager = DatabaseManager(b)
            self.addCleanup(manager.close)
            manager._submit = Mock()
            manager._activate(b._view, 'allowed')
            manager._submit.assert_called_once()

    def test_current_workspace_must_not_overlap_private_root(self):
        with tempfile.TemporaryDirectory() as td:
            b = self.make_backend(td)
            manager = DatabaseManager(b)
            self.addCleanup(manager.close)
            for work in (td, manager.private_root, manager.private_root / 'shared'):
                b._view.workspace = str(work)
                with self.assertRaisesRegex(ValueError, '当前工作区包含数据库'):
                    manager._activate(b._view, 'blocked')

    def test_missing_project_is_inert_for_display(self):
        with tempfile.TemporaryDirectory() as td:
            manager = DatabaseManager(self.make_backend(td))
            self.addCleanup(manager.close)
            manager._refresh = Mock()
            for key in ('', 'deadbeefdeadbeef'):
                self.assertEqual(manager.sourcesFor('project', key), [])
                manager.refreshSources('project', key)
                with self.assertRaises(ValueError):
                    manager._scope_key('project', key, create=True)
            manager._refresh.assert_not_called()

    def test_cancel_during_registration_does_not_publish_late_lease(self):
        with tempfile.TemporaryDirectory() as td:
            b = self.make_backend(td)
            manager = DatabaseManager(b)
            self.addCleanup(manager.close)
            r = b._view
            r.process = object()
            r.workspace = str(Path(td) / 'x')
            callbacks = []
            manager._submit = lambda fn, done: callbacks.append((fn, done))
            manager.daemon.activate = Mock()
            manager.handle_event(r, dict(type='database_activate', id='pending'))
            manager.handle_event(r, dict(type='database_rollback', id='pending'))
            fn, done = callbacks.pop()
            done(fn(), None)
            self.assertEqual(manager.daemon.activate.call_args.args[3][3],
                             [{'id': 'global', 'kind': 'global'}, {'id': manager.scope_id(r.workspace), 'kind': 'project'}])
            self.assertFalse(b.private_server.data_grants.entries)
            b._write_pi.assert_not_called()

    def test_untruncated_trace_survives_restart(self):
        with tempfile.TemporaryDirectory() as td:
            b = self.make_backend(td)
            manager = DatabaseManager(b)
            r = b._view
            r.file = str(Path(td) / 'session.jsonl')
            sql = 'select ' + 'x' * 12000
            manager.handle_event(r, dict(type='database_trace', phase='start', id='a', args={'question':'total'}))
            manager.handle_event(r, dict(type='database_trace', phase='end', id='a',
                                        result=dict(run_id='run', sql=sql, row_count=3)))
            manager.close()
            cold = DatabaseManager(b)
            self.addCleanup(cold.close)
            row = cold.traceRows('')[0]
            self.assertEqual((row['sql'], row['question']), (sql, 'total'))
            self.assertFalse(cold.daemon.live())

    def test_engine_seconds_and_bridge_milliseconds_merge_without_phantom_calls(self):
        rows = DatabaseManager._reconcile([
            dict(run_id="call_1", timestamp=1797569936877),
            dict(run_id="old", timestamp=1797569913.754, status="cancelled"),
        ], [dict(run_id="real", timestamp=1797569936.874, sql="select 1")])
        self.assertEqual([r["run_id"] for r in rows], ["real", "old"])
        self.assertEqual(rows[0]["timestamp"], 1797569936874)

    def test_background_import_refreshes_its_owner_and_starts_progress_tracking(self):
        with tempfile.TemporaryDirectory() as td:
            b = self.make_backend(td)
            manager = DatabaseManager(b)
            self.addCleanup(manager.close)
            manager.daemon.live = Mock(return_value=True)
            manager.daemon.request = Mock(return_value={'sources':[{'state':'learning', 'source_id':'s'}]})
            manager._submit = lambda fn, done: done(fn(), None)
            manager.timer = Mock()
            record = SessionState(data_qa_id='a' * 16)
            manager.refresh_session_sources(record)
            manager.daemon.request.assert_called_once_with('GET', '/admin/sessions/' + 'a' * 16 + '/sources')
            manager.timer.start.assert_called_once()
            self.assertTrue(manager.building)
            self.assertEqual(manager.sessionId, '')

    def test_history_errors_without_run_ids_are_idempotent(self):
        error = dict(timestamp=1797573590.031, status='error', error='ambiguous_source', question='sum')
        prior = DatabaseManager._reconcile([], [error])
        merged = DatabaseManager._reconcile(prior, [error, dict(error, timestamp=1797573591.031)])
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]['status'], 'error')

    def test_draft_and_scope_isolation(self):
        with tempfile.TemporaryDirectory() as td:
            b = self.make_backend(td)
            manager = DatabaseManager(b)
            self.addCleanup(manager.close)
            b._view.workspace = str(Path(td) / 'x')
            x = manager.workspaceScopeId
            y = manager.scope_id(Path(td) / 'y')
            manager.daemon.home.mkdir(parents=True)
            (manager.daemon.home / 'bridge.json').write_text(json.dumps({'scopes': {
                x: {'sources': [{'name':'x'}]}, y: {'sources': [{'name':'y'}]}}}))
            self.assertEqual(manager.sourcesFor('project', x), [{'name':'x'}])
            self.assertFalse(manager.sessionId)
            self.assertFalse(b.store.data['sessionMeta'])
            manager.setSessionEnabled(False)
            self.assertFalse(b._view.database_enabled)
            self.assertFalse(b.store.data['sessionMeta'])


class DataBusyTests(unittest.TestCase):
    def test_records_and_busy_are_tolerant_of_drafts(self):
        pool = NS(records={'a': NS(data_lease=True, process=object(), busy=False)})
        self.assertEqual(len(data_records(pool)), 1)
        self.assertFalse(data_busy([NS(busy=False)]))


if __name__ == '__main__':
    unittest.main()
