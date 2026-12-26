"""Offline-first controller reasoning resolution, /models refresh, ephemeral test, async fetch & SideChat coalescing."""
import copy
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QSignalSpy

from app.controller import Controller
from app.model_capabilities import normalize_model
from app.provider_models import ModelWindows
from app.storage import Store

ROOT = Path(__file__).resolve().parents[1]


class ReasoningAutoControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.catalog_calls, self.controllers = [], []
        self.catalog = ModelWindows()
        for target, kwargs in (
            ('app.provider_plugins.BundledProviders.sync', {'return_value': []}),
            ('app.controller.LocalServer', {}),
            ('app.controller.Controller._restart_pi', {'new': lambda self: None}),
            ('app.controller.Controller._write_pi', {'new': lambda self, payload, record=None: None}),
            ('app.controller_reasoning.fetch_model_windows', {'side_effect': self.fetch}),
        ):
            mock = patch(target, **kwargs)
            mock.start()
            self.addCleanup(mock.stop)
        self.env = patch.dict(os.environ, {'UMEKO_DATA_DIR': self.temp.name})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.close_controllers)

    def close_controllers(self):
        for controller in self.controllers:
            controller.close()
        self.app.processEvents()

    def fetch(self, provider, request_headers=None):
        self.catalog_calls.append(provider['id'])
        return copy.deepcopy(self.catalog)

    def controller(self, rows=None, selected='model', *, base_url='https://fixture.invalid/v1', api='openai'):
        if rows is not None:
            store = Store()
            store.data['providers'] = [{'id': 'fixture', 'name': 'Fixture', 'api': api,
                'baseUrl': base_url, 'key': 'synthetic-key',
                'models': [{'upstream': row.get('upstream', row.get('alias', 'model')),
                            'alias': row.get('alias', 'model'),
                            **normalize_model(row)} for row in rows]}]
            store.data.update(selectedProvider='fixture', selectedModel=selected)
            store.save()
        controller = Controller(ROOT)
        self.controllers.append(controller)
        return controller

    def until(self, predicate):
        deadline = time.monotonic() + 4
        while not predicate() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(predicate(), 'controller event deadline exceeded')

    def row(self, controller, alias='model'):
        return controller._reasoning_discovery.model('fixture', alias)

    def test_zero_network_calls_on_startup_save_select_and_ensure_with_o1_offline_resolution(self):
        controller = self.controller([
            {'alias': 'astra', 'upstream': 'gpt-6.3-astra'},
            {'alias': 'plain', 'upstream': 'gpt-4o'},
            {'alias': 'opaque', 'upstream': 'my-corp-opaque-v3'},
        ], selected='astra')
        controller.ensureReasoningDetection()
        controller.selectModel('fixture', 'plain')
        controller.ensureReasoningDetection()
        controller.selectModel('fixture', 'opaque')
        controller.ensureReasoningDetection()
        self.assertTrue(controller.saveProvider('', 'Second', 'openai',
            'https://api.deepseek.com/v1', 'synthetic-key',
            json.dumps([{'upstream': 'deepseek-v4-pro', 'alias': 'ds4'}])))
        self.app.processEvents()
        self.assertEqual(self.catalog_calls, [])
        self.assertFalse(controller._reasoning_discovery.jobs)

        self.assertEqual(self.row(controller, 'astra')['reasoningLevels'], ['low', 'medium', 'high', 'xhigh'])
        self.assertEqual(self.row(controller, 'astra')['reasoningFormat'], 'openai')
        self.assertEqual(self.row(controller, 'plain')['reasoningLevels'], [])
        self.assertEqual(self.row(controller, 'plain')['reasoningDetection']['state'], 'known')
        self.assertEqual(self.row(controller, 'opaque')['reasoningDetection']['state'], 'unknown')

        second_id = controller.store.data['providers'][-1]['id']
        ds_row = controller._reasoning_discovery.model(second_id, 'ds4')
        self.assertEqual(ds_row['reasoningLevels'], ['low', 'medium', 'high', 'max'])
        self.assertEqual(ds_row['reasoningFormat'], 'deepseek')

    def test_refresh_provider_models_fetches_catalog_only_and_applies_metadata_and_windows(self):
        self.catalog['opaque'] = 64000
        self.catalog.reasoning['opaque'] = ['low', 'high']
        controller = self.controller([{'alias': 'opaque', 'upstream': 'opaque'}], selected='opaque')
        self.assertEqual(controller.reasoningDetectionState, 'unknown')
        controller.refreshProviderModels('fixture')
        self.until(lambda: len(self.catalog_calls) == 1 and not controller._reasoning_discovery.jobs)
        row = self.row(controller, 'opaque')
        self.assertEqual(row['providerContextWindow'], 64000)
        self.assertEqual(row['contextWindow'], 64000)
        self.assertEqual(row['reasoningLevels'], ['low', 'high'])
        self.assertEqual(row['reasoningDetection']['source'], 'metadata')

    def test_connection_ignores_api_key_and_proxy_rotation_but_invalidates_on_url_change(self):
        controller = self.controller([{
            'alias': 'opaque', 'upstream': 'my-corp-opaque',
            'reasoningLevels': ['cached'], 'reasoningLevelsAuto': True,
            'reasoningDetection': {'state': 'known', 'source': 'metadata', 'levels': ['cached']},
            'reasoningFormat': 'qwen', 'reasoningFormatAuto': True,
            'reasoningFormatDetection': {'state': 'known', 'source': 'host', 'format': 'qwen'},
        }], selected='opaque')
        rows = copy.deepcopy(controller.store.data['providers'][0]['models'])
        # Rotating API key or proxy must NOT wipe cached discovery.
        self.assertTrue(controller.saveProvider('fixture', 'Fixture', 'openai',
            'https://fixture.invalid/v1', 'rotated-new-key', json.dumps(rows)))
        controller.store.data['providers'][0]['proxy'] = {'mode': 'custom', 'url': 'http://127.0.0.1:8888'}
        self.assertEqual(
            controller._reasoning_discovery.connection(controller.store.data['providers'][0]),
            controller._reasoning_discovery.connection({'api': 'openai', 'baseUrl': 'https://fixture.invalid/v1'}),
        )
        row = self.row(controller, 'opaque')
        self.assertEqual(row['reasoningLevels'], ['cached'])
        self.assertEqual(row['reasoningFormat'], 'qwen')
        # Changing baseUrl invalidates automatic dimensions.
        self.assertTrue(controller.saveProvider('fixture', 'Fixture', 'openai',
            'https://different-host.invalid/v1', '', json.dumps(rows)))
        row = self.row(controller, 'opaque')
        self.assertEqual(row['reasoningDetection']['state'], 'unknown')
        self.assertEqual(row['reasoningFormatDetection']['state'], 'unknown')

    def test_manual_overrides_survive_and_auto_toggles_resolve_offline(self):
        controller = self.controller([{'alias': 'astra', 'upstream': 'gpt-6.3-astra'}], selected='astra')
        self.assertTrue(controller.setModelReasoningLevels('fixture', 'astra', ['vendor-z', 'vendor-a'], False))
        self.assertTrue(controller.setModelReasoningFormat('fixture', 'astra', 'qwen', False))
        self.assertEqual(controller.reasoningLevels, ['vendor-z', 'vendor-a'])
        self.assertEqual(controller.reasoningFormat, 'qwen')
        self.assertFalse(controller.reasoningLevelsAuto)
        self.assertFalse(controller.reasoningFormatAuto)
        self.assertTrue(controller.setModelReasoningLevels('fixture', 'astra', [], True))
        self.assertTrue(controller.setModelReasoningFormat('fixture', 'astra', 'openai', True))
        self.assertEqual(controller.reasoningLevels, ['low', 'medium', 'high', 'xhigh'])
        self.assertEqual(controller.reasoningFormat, 'openai')
        self.assertEqual(self.catalog_calls, [])

    def test_ephemeral_test_model_reasoning_is_cancellable_and_never_persisted(self):
        controller = self.controller([{'alias': 'opaque', 'upstream': 'my-corp-opaque'}], selected='opaque')
        before_settings = (Path(self.temp.name) / 'settings.json').read_text(encoding='utf-8')
        received = []
        controller.reasoningTestFinished.connect(lambda tok, res: received.append((tok, res)))
        fake_res = {'ok': True, 'cancelled': False, 'status': 200, 'requestCount': 2,
                    'summary': 'HTTP 200 · 检测到思考内容 (32 tokens) · 关闭已生效'}
        with patch.object(controller.gateway, 'test_reasoning', return_value=fake_res) as mock_test:
            token = controller.testModelReasoning('fixture', 'opaque', 'high', 'deepseek')
            self.assertTrue(token)
            self.until(lambda: len(received) == 1)
        self.assertEqual(received[0], (token, fake_res))
        self.assertEqual(mock_test.call_args.kwargs['format'], 'deepseek')
        # Result is strictly ephemeral: settings.json is unchanged.
        after_settings = (Path(self.temp.name) / 'settings.json').read_text(encoding='utf-8')
        self.assertEqual(before_settings, after_settings)

    def test_passive_observation_and_rejection_update_without_starting_probes(self):
        controller = self.controller([{'alias': 'opaque', 'upstream': 'my-corp-opaque'}], selected='opaque')
        self.assertEqual(controller.reasoningDetectionState, 'unknown')
        # Zero-cost passive observation records an observedThinking hint without fabricating effort levels.
        controller.gateway.reasoning_observed('fixture', 'my-corp-opaque', {'observedThinking': True})
        self.app.processEvents()
        self.assertEqual(controller.reasoningLevelsState, 'unknown')
        self.assertEqual(controller.reasoningLevels, [])
        self.assertTrue(self.row(controller, 'opaque')['reasoningDetection'].get('observedThinking'))
        self.assertNotIn('reasoningLevels', self.row(controller, 'opaque'))
        self.assertFalse(controller._reasoning_discovery.jobs)

        # Real 400 enum rejection with allowed list records levels cleanly without starting any background probes.
        controller.gateway.reasoning_rejected('fixture', 'my-corp-opaque', 'medium', ['low', 'high'])
        self.app.processEvents()
        self.assertEqual(controller.reasoningLevelsState, 'known')
        self.assertEqual(self.row(controller, 'opaque')['reasoningDetection']['source'], 'error')
        self.assertEqual(controller.reasoningLevels, ['low', 'high'])
        self.assertTrue(controller.setReasoningEffort('high'))
        controller.gateway.reasoning_rejected('fixture', 'my-corp-opaque', 'high', ['low'])
        self.app.processEvents()
        self.assertEqual(controller.reasoningLevels, ['low'])
        self.assertEqual(controller.reasoningEffort, 'low')
        self.assertFalse(controller._reasoning_discovery.jobs)
        self.assertEqual(self.catalog_calls, [])

    def test_shallow_settings_and_single_lookup_reasoning_off_supported(self):
        controller = self.controller([{'alias': 'astra', 'upstream': 'gpt-6.3-astra'}], selected='astra')
        with patch.object(controller._reasoning_discovery, 'settings',
                          side_effect=AssertionError('reasoningOffSupported must not call settings()')):
            self.assertIsNone(controller.reasoningOffSupported)
            self.assertEqual(controller.reasoningSwitchStatus, 'unknown')
        snap = controller.modelReasoningSettings('fixture', 'astra')
        snap['reasoningLevels'].append('mutated')
        self.assertNotIn('mutated', self.row(controller, 'astra')['reasoningLevels'])

    def test_fetch_provider_models_runs_off_gui_thread_and_emits_signal(self):
        controller = self.controller([{'alias': 'astra', 'upstream': 'gpt-6.3-astra'}], selected='astra')
        gui_tid = threading.get_ident()
        worker_tids = []
        results = []
        controller.providerModelsFetched.connect(lambda tok, payload: results.append((tok, payload)))

        def fake_fetch(provider, *, kind='chat', request_headers=None, timeout=12):
            worker_tids.append(threading.get_ident())
            return [{'upstream': 'gpt-6.3-astra', 'contextWindow': 256000, 'contextWindowAuto': False,
                     'vision': True, 'visionAuto': True}]

        with patch('app.provider_models.fetch_available_models', side_effect=fake_fetch):
            token = controller.fetchProviderModels('fixture', 'openai', 'https://api.openai.com/v1', 'synthetic', 'chat')
            self.until(lambda: len(results) == 1)
        self.assertEqual(results[0][0], token)
        self.assertTrue(results[0][1]['ok'])
        self.assertEqual(len(results[0][1]['models']), 1)
        self.assertNotEqual(worker_tids[0], gui_tid)

    def test_fetch_provider_models_validation_error_emits_asynchronously_after_return(self):
        controller = self.controller([{'alias': 'astra', 'upstream': 'gpt-6.3-astra'}], selected='astra')
        received = []
        controller.providerModelsFetched.connect(lambda tok, payload: received.append((tok, payload)))

        # Blank API key: must return token BEFORE emitting providerModelsFetched so QML stores pendingFetchToken first.
        tok_key = controller.fetchProviderModels('', 'openai', 'https://api.openai.com/v1', '', 'chat')
        self.assertTrue(tok_key)
        self.assertEqual(received, [])
        self.until(lambda: len(received) == 1)
        self.assertEqual(received[0][0], tok_key)
        self.assertFalse(received[0][1]['ok'])
        self.assertIn('API Key', received[0][1]['error'])

        # Blank Base URL: also deferred until after return.
        tok_url = controller.fetchProviderModels('', 'openai', '', 'synthetic-key', 'chat')
        self.assertTrue(tok_url)
        self.assertEqual(len(received), 1)
        self.until(lambda: len(received) == 2)
        self.assertEqual(received[1][0], tok_url)
        self.assertFalse(received[1][1]['ok'])
        self.assertIn('Base URL', received[1][1]['error'])

    def test_side_chat_coalesces_view_switch_notifications(self):
        controller = self.controller([{'alias': 'astra', 'upstream': 'gpt-6.3-astra'}], selected='astra')
        spy = QSignalSpy(controller.sideChat.changed)
        controller.sideChat.begin_view_switch()
        controller.sideChat.notify_external_change()
        controller.sideChat.notify_external_change()
        self.assertEqual(spy.count(), 0)
        controller.sideChat.end_view_switch()
        self.assertEqual(spy.count(), 1)


if __name__ == '__main__':
    unittest.main()
