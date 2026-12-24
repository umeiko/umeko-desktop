import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from app.database import DatabaseManager, DatabaseRequestError, SharedDataDaemon, engine_info
from tests import test_database


class EngineContract(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_upgrade_and_live_intersection(self):
        case = test_database.DatabaseManagerTests()
        self.addCleanup(case.doCleanups)
        backend = case.make_backend(self.root)
        exe = self.root / 'rubik.exe'
        backend.localCapabilities.paths.side_effect = lambda _: dict(engine=str(exe), weights='bge')
        db = DatabaseManager(backend)
        self.addCleanup(db.close)
        self.assertEqual(engine_info(exe)['protocol_version'], 3)
        self.assertFalse(db.supportsDocuments)
        db.daemon.live = Mock(return_value=True)
        db.daemon.health_info = dict(versions=dict(bridge='0.3.0'))
        (self.root / 'capabilities.json').write_text(json.dumps(dict(
            bridge_version='0.4.0', protocol_version=4, capabilities=['documents_v1', 'knowledge_v1'])))
        db._assets()
        self.assertTrue(db.engineVersionMismatch)
        self.assertFalse(db.supportsDocuments)
        db.daemon.health_info = dict(versions=dict(bridge='0.4.0'), capabilities=['documents_v1', 'multisource_ask_v1'])
        self.assertFalse(db.engineVersionMismatch)
        self.assertEqual(db.capabilities, ['documents_v1'])
        self.assertTrue(db.supportsDocuments)
        self.assertFalse(db.supportsKnowledge)
        db.daemon.health_info['bridge_version'] = '0.5.0'
        self.assertTrue(db.engineVersionMismatch)

    def test_structured_errors(self):
        code = 'empty_document'
        for payload in [dict(error_code=code), dict(error=code), dict(error=dict(code=code, message='raw'))]:
            exc = DatabaseRequestError(422, payload)
            self.assertEqual(exc.code, code)
            self.assertEqual(str(exc), '该文档是空的，没有可索引的文字内容。')
        self.assertEqual(str(DatabaseRequestError(400, dict(error=dict(message='detail')))), 'detail')

    def test_recovery_excludes_new_turn(self):
        original = SharedDataDaemon(self.root)
        original.track_document('a' * 16, 'doc_old')
        original.close()
        daemon = SharedDataDaemon(self.root)
        self.addCleanup(daemon.close)
        daemon.live = Mock(return_value=True)
        daemon.health_info = dict(capabilities=['documents_v1'])
        daemon.request = Mock()
        daemon.track_document('b' * 16, 'doc_new')
        daemon.cleanup_documents()
        daemon.request.assert_called_once_with('DELETE', '/admin/sessions/' + 'a' * 16 + '/documents/doc_old', timeout=30)
        self.assertEqual(daemon.ephemeral, {('b' * 16, 'doc_new')})

    def test_document_only_reconciliation(self):
        rows = [dict(run_id='call_' + str(i), **fields) for i, fields in enumerate(
            [dict(mode='documents'), dict(citations=[dict(quote='abc')]), dict(answer_preview='text'), {}])]
        self.assertEqual(DatabaseManager._reconcile([], rows), rows[:3])


    def test_proposals_persist_only_on_confirmation_and_success(self):
        case = test_database.DatabaseManagerTests()
        self.addCleanup(case.doCleanups)
        backend = case.make_backend(self.root)
        db = DatabaseManager(backend)
        self.addCleanup(db.close)
        record = backend._view
        row = dict(run_id='run', source_ids=['a', 'b'], mode='documents',
                   sql_frames=[dict(engine_id='physical', source_id='b')],
                   rule_proposal=dict(desc='policy', triggers=['tax']),
                   description_proposal=dict(source_id='physical', kind='table', table='main.orders', description='orders'))
        db._merge(record, [row])
        db._start_admin_async = Mock()
        db.acceptProposal('run', 'description', 'global', 'global', row['description_proposal'])
        args, kwargs = db._start_admin_async.call_args
        self.assertEqual(args[2], 'PUT')
        item = args[4]['items'][0]
        self.assertEqual((item['logical_source_id'], item['table_name'], item['column_name'], item['content']),
                         ('b', 'orders', '', 'orders'))
        self.assertNotIn('proposal_state', db.traceRows('')[0])
        kwargs['after']({})
        db.acceptProposal('run', 'rule', 'global', 'global', dict(row['rule_proposal'], title='tax rules'))
        self.assertEqual(db._start_admin_async.call_args.args[4]['content'], 'policy')
        db.dismissProposal('run', 'rule')
        self.assertEqual(db._traces(db._trace_path(record))[0]['proposal_state'],
                         dict(description='accepted', rule='dismissed'))
