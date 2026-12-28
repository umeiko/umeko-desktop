import importlib.util
import json
import re
import unittest
from pathlib import Path

from types import SimpleNamespace

from app.umeko_control import UmekoControl, redacted
from app.im_widget_channel import ImWidgetChannel

ROOT = Path(__file__).resolve().parents[1]


class UmekoControlTests(unittest.TestCase):
    def test_runtime_lease_bridge_is_scoped_to_allowed_capabilities_and_caller(self):
        calls = []
        manager = SimpleNamespace(
            acquire_runtime_lease=lambda capability, asset_id='', owner='': calls.append(('acquire', capability, asset_id, owner)) or {'leaseId': 'lease-a', 'paths': {'engine': 'x'}},
            release_runtime_lease=lambda lease_id, owner='': calls.append(('release', lease_id, owner)) or (lease_id == 'lease-a' and owner == 'caller-a'),
        )
        control = UmekoControl.__new__(UmekoControl)
        control.b = SimpleNamespace(localCapabilities=manager)
        caller = SimpleNamespace(key='caller-a', cowork='')
        control.operations = {}
        self.assertIn('sessions.get', control._execute('operations.list', {}, caller, False)['reads'])
        request = {'operation': 'localCapabilities.acquireRuntimeLease',
                   'arguments': {'capability': 'quick-ocr'}}
        self.assertTrue(control.allows_runtime_lease_request(caller, request))
        self.assertEqual(control._execute(request['operation'], request['arguments'], caller, False)['leaseId'], 'lease-a')
        self.assertEqual(calls[-1], ('acquire', 'quick-ocr', '', 'caller-a'))
        self.assertFalse(control.allows_runtime_lease_request(caller, {
            'operation': 'localCapabilities.acquireRuntimeLease',
            'arguments': {'capability': 'speech-input'},
        }))
        self.assertTrue(control.allows_runtime_lease_request(caller, {
            'operation': 'localCapabilities.releaseRuntimeLease',
            'arguments': {'leaseId': 'lease-a'},
        }))
        self.assertEqual(control._execute('localCapabilities.releaseRuntimeLease', {'leaseId': 'lease-a'}, caller, False), {'released': True})
        other = SimpleNamespace(key='caller-b', cowork='')
        with self.assertRaises(ValueError):
            control._execute('localCapabilities.releaseRuntimeLease', {'leaseId': 'lease-a'}, other, False)

    def test_external_im_rejects_desktop_operations_and_finishes_jobs(self):
        control = UmekoControl.__new__(UmekoControl)
        control.jobs = {}
        bus = SimpleNamespace(im_channel=ImWidgetChannel(None))
        control.b = SimpleNamespace(desktopPlugins=SimpleNamespace(global_agents=bus))
        caller = SimpleNamespace(im_channel='external')
        for operation in ('help', 'models.list', 'batch', 'sessions.list', 'system.get', 'system.changelog', 'reminders.manage'):
            with self.subTest(operation=operation):
                request = (
                    {'operation': 'batch', 'arguments': {'operations': [{'operation': 'system.changelog', 'arguments': {}}]}}
                    if operation == 'batch' else {'operation': operation}
                )
                self.assertIn('外部 IM', control._dispatch(request, caller)['error'])
                key = control._new_job(operation, 'running')
                job = control.jobs[key]
                job['arguments'] = {}
                job['pending'].add('token')
                result = control.execute(request, caller, _job_id=key)
                self.assertEqual(result['jobId'], key)
                self.assertIn('外部 IM', result['error'])
                self.assertEqual(job['status'], 'failed')
                self.assertNotIn('arguments', job)
                self.assertFalse(job['pending'])

    def test_redaction_preserves_settings_and_metadata(self):
        values = {'maxTokens': 32768, 'hasKey': True, 'secret': True, 'key': 'fixture-key',
                  'credentials': {'custom': 'private'}, 'headers': {'Authorization': 'Bearer fixture'},
                  'env': {'EXAMPLE_API_KEY': 'private'}, 'models': [{'id': 'model', 'contextWindow': 128000}]}
        output = redacted(values)
        self.assertEqual(output['maxTokens'], 32768)
        self.assertIs(output['secret'], True)
        self.assertIs(output['hasKey'], True)
        self.assertEqual(output['credentials'], '[redacted]')
        self.assertEqual(output['headers']['Authorization'], '[redacted]')
        self.assertEqual(output['env']['EXAMPLE_API_KEY'], '[redacted]')
        self.assertEqual(output['models'], values['models'])
        self.assertEqual(values['key'], 'fixture-key')

    def test_reference_and_document_links_match_the_bundled_api(self):
        spec = importlib.util.spec_from_file_location('umeko_docs', ROOT/'scripts/build-umeko-docs.py')
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        docs = ROOT/'runtime/umeko-docs'
        self.assertEqual((docs/'operations.md').read_text(encoding='utf-8'), module.generate())
        for file in docs.glob('*.md'):
            for name in re.findall(r'\]\(([^)#]+\.md)\)', file.read_text(encoding='utf-8')):
                self.assertTrue((file.parent/name).is_file(), (file, name))
        operations = json.loads((ROOT/'runtime/umeko-operations.json').read_text())['operations']
        self.assertGreater(len(operations), 50)
        for name, entry in operations.items():
            self.assertLessEqual(len(entry['args']), 6, name)
            self.assertEqual(len({arg[0] for arg in entry['args']}), len(entry['args']))


if __name__ == '__main__': unittest.main()
