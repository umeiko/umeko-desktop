"""Zero-cost admin request and grant lifecycle tests."""
import base64
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace as NS

from app.database import DatabaseManager, DatabaseRequestError
from tests import test_database


class DatabaseSourceTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.b = test_database.DatabaseManagerTests.make_backend(self, directory)
        self.b.localCapabilities._request = Mock()
        self.manager = DatabaseManager(self.b)
        self.addCleanup(self.manager.close)
        self.manager.daemon.ensure = Mock()
        self.request = self.manager.daemon.request = Mock(return_value={'source_id': 's'})
        self.manager._refresh = Mock()
        self.manager.timer = Mock()
        self.uri = (Path(directory) / 'book one.xlsx').as_uri()
        def submit(fn, done):
            try:
                result = fn()
            except Exception as error:
                done(None, error)
            else:
                done(result, None)
        self.manager._submit = submit

    def test_offline_import_is_model_free(self):
        self.manager.addSource(self.uri, 'global', 'global')
        self.b.localCapabilities._request.assert_called_once()
        self.assertEqual(self.request.call_args.args[:2], ('POST', '/admin/scopes/global/sources'))
        self.assertTrue(self.request.call_args.args[2]['path'].endswith('book one.xlsx'))
        self.assertEqual(self.request.call_args.kwargs['headers'], {})

    def test_rebuild_holds_lease_until_terminal_state(self):
        self.b._view.model, self.b._view.provider = 'm', 'p'
        self.manager.rebuildSource('s', 'global', 'global')
        headers = self.request.call_args.kwargs['headers']
        token = base64.b64decode(headers['X-Rubik-KEY']).decode()
        grants = self.b.private_server.data_grants
        self.manager.finish_builds('global', 'global', [dict(source_id='s', state='learning')])
        self.assertEqual(grants.resolve(token)[1:], ('p', 'm'))
        self.manager.finish_builds('global', 'global', [dict(source_id='s', state='ready', starters=['总计是多少？'])])
        self.assertIsNone(grants.resolve(token))

    def test_pending_rebuild_keeps_grant_despite_old_starters(self):
        self.b._view.model, self.b._view.provider = 'm', 'p'
        self.manager.rebuildSource('s', 'global', 'global')
        token = base64.b64decode(self.request.call_args.kwargs['headers']['X-Rubik-KEY']).decode()
        grants = self.b.private_server.data_grants
        row = dict(source_id='s', state='ready', starters=['old'], pending_rebuild={'progress': 0.2})
        self.manager.finish_builds('global', 'global', [row])
        self.assertIsNotNone(grants.resolve(token))
        row.pop('pending_rebuild')
        self.manager.finish_builds('global', 'global', [row])
        self.assertIsNone(grants.resolve(token))

    def test_poll_before_first_source_refresh(self):
        self.manager.daemon.live = Mock(return_value=True)
        self.manager._build_grants['grant'] = ('global', 'global', 's')
        self.manager._poll()
        self.manager._refresh.assert_called_once_with('global', 'global')
        self.manager.timer.stop.assert_not_called()

    def test_ready_without_starters_retains_grant_during_bounded_grace(self):
        self.b._view.model, self.b._view.provider = 'm', 'p'
        self.manager.rebuildSource('s', 'global', 'global')
        headers = self.request.call_args.kwargs['headers']
        token = base64.b64decode(headers['X-Rubik-KEY']).decode()
        grants = self.b.private_server.data_grants
        self.manager.finish_builds('global', 'global', [dict(source_id='s', state='ready', starters=[])])
        self.assertIsNotNone(grants.resolve(token))
        self.assertFalse(self.manager.building)
        with patch('app.database_sources.time.monotonic', return_value=100.0):
            self.manager._starter_deadlines.clear()
            self.manager.finish_builds('global', 'global', [dict(source_id='s', state='ready', starters=[])])
        with patch('app.database_sources.time.monotonic', return_value=146.0):
            self.manager.finish_builds('global', 'global', [dict(source_id='s', state='ready', starters=[])])
        self.assertIsNone(grants.resolve(token))

    def test_starter_poll_refreshes_ready_row_without_learning(self):
        self.b._view.model, self.b._view.provider = 'm', 'p'
        self.manager.daemon.live = Mock(return_value=True)
        self.manager.rebuildSource('s', 'global', 'global')
        ready = dict(source_id='s', state='ready', starters=[])
        self.manager._rows['global', 'global'] = [ready]
        self.manager.finish_builds('global', 'global', [ready])
        self.assertEqual(self.manager.status, 'running')
        del self.manager._refresh
        self.request.return_value = {'sources': [dict(ready, suggested_questions=['总额是多少？'])]}
        self.manager._poll()
        self.request.assert_called_with('GET', '/admin/scopes/global/sources')
        self.assertEqual(self.manager.sourcesFor('global', 'global')[0]['starters'], ['总额是多少？'])
        self.assertFalse(self.manager._build_grants)
        self.assertFalse(self.manager._starter_deadlines)

    def test_startup_status_and_clean_recovery(self):
        self.manager._start_begin()
        self.assertEqual(self.manager.status, 'starting')
        self.manager._start_end(RuntimeError('数据库服务启动失败'))
        self.assertEqual(self.manager.status, 'error')
        self.assertEqual(self.manager.lastError, '数据库服务启动失败')
        self.manager.daemon.live = Mock(return_value=True)
        self.manager._start_begin()
        self.manager._start_end()
        self.assertEqual(self.manager.status, 'running')
        self.assertFalse(self.manager.lastError)
        self.manager.daemon.live.return_value = False
        self.assertEqual(self.manager.status, 'ready')

    def test_retire_daemon_releases_starter_grace_and_timer(self):
        self.b._view.model, self.b._view.provider = 'm', 'p'
        self.manager.rebuildSource('s', 'global', 'global')
        self.manager.finish_builds('global', 'global', [dict(source_id='s', state='ready', starters=[])])
        self.manager.daemon.retire = Mock()
        self.manager.daemon.worker.submit = Mock(return_value=NS(result=lambda timeout=None: None))
        sources, status = Mock(), Mock()
        self.manager.sourcesChanged.connect(sources)
        self.manager.changed.connect(status)
        self.manager.retire_daemon()
        sources.assert_called_once()
        status.assert_called_once()
        self.manager.timer.stop.assert_called_once()
        self.assertFalse(self.manager._build_grants)

    def test_duplicate_import_shows_rebuild_hint(self):
        self.request.side_effect = DatabaseRequestError(409, {'error': 'duplicate_source'})
        self.manager.addSource(self.uri, 'global', 'global')
        self.b.toast.emit.assert_called_once_with('这个表格文件已存在于当前数据源列表中，无需重复添加；如需更新请使用「刷新重建」。')

    def test_delete_conflict_is_visible(self):
        self.request.side_effect = DatabaseRequestError(409, {'error': 'source_in_use'})
        self.manager.deleteSource('s', 'global', 'global')
        self.assertEqual(self.request.call_args.args[:2], ('DELETE', '/admin/scopes/global/sources/s?force=false'))
        self.b.toast.emit.assert_called_once_with('数据源正在被查询，请等待当前查询结束或停止后再删除。')

    def test_preflight_blocks_safe_mode(self):
        self.b.store.data['agent']['safeMode'] = True
        with self.assertRaises(ValueError):
            self.manager.preflight(self.b._view, [{'path': 'sample.csv'}])
        self.request.assert_not_called()
