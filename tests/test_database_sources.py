"""Zero-cost admin request and grant lifecycle tests."""
import base64
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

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
        self.manager.finish_builds('global', 'global', [dict(source_id='s', state='ready')])
        self.assertIsNone(grants.resolve(token))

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
