import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PySide6.QtCore import QCoreApplication
from app.controller import Controller

APP = QCoreApplication.instance() or QCoreApplication([])
ROOT = Path(__file__).resolve().parents[1]


class CommonProviderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.environment = patch.dict(os.environ, {'UMEKO_DATA_DIR': self.temp.name})
        self.environment.start()
        # This fixture tests only the accounts it explicitly adds.
        with patch("app.provider_plugins.BundledProviders.sync", return_value=[]):
            self.controller = Controller(ROOT)

    def tearDown(self):
        self.controller.close()
        self.environment.stop()
        self.temp.cleanup()

    def wait_for_catalog(self):
        from PySide6.QtTest import QTest
        for _ in range(100):
            APP.processEvents()
            if not self.controller._catalog_jobs:
                return
            QTest.qWait(10)
        self.fail("Model catalog did not finish")

    def test_invalid_key_is_rejected_when_adding_and_editing(self):
        c = self.controller
        notices = []
        c.toast.connect(notices.append)
        self.assertFalse(c.addCommonProvider('kimi', 'fixture-key；附注', ''))
        self.assertIn('中文分号', notices[-1])
        self.assertNotIn('fixture-key', notices[-1])
        self.assertTrue(c.addCommonProvider('kimi', 'valid-key', ''))
        provider = c.store.data['providers'][-1]
        self.assertFalse(c.saveProvider(provider['id'], 'Kimi', 'openai', provider['baseUrl'],
                                       'Bearer fixture-key', 'k3'))
        self.assertIn('Bearer', notices[-1])
        self.assertEqual(provider['key'], 'valid-key')
        provider['key'] = 'fixture-key；附注'
        self.assertIn('中文分号', c.providerKeyIssue(provider['id'], ''))
        self.assertFalse(c.providerKeyIssue(provider['id'], 'valid-key'))

    @patch.dict(os.environ, {'UMEKO_FORCE_MODEL_SYNC':'1'})
    def test_kimi_model_catalog_refresh_and_manual_control(self):
        c = self.controller
        with patch.object(c._reasoning_discovery, 'refresh'), patch(
                'app.common_providers.fetch_available_models', return_value=[
                    {'upstream':'k3.2-flash'}, {'upstream':'k3'}]) as fetch:
            self.assertTrue(c.addCommonProvider('kimi', 'other-key', 'Offline'))
            other = c.store.data['providers'][-1]
            other['baseUrl'] = 'https://example.org/v1'
            self.assertTrue(c.addCommonProviderFromForm('kimi', 'fixture-key', '', 'cn', True, []))
            provider = c.store.data['providers'][-1]
            selected = c.config['selectedModel']
            self.wait_for_catalog()
            fetch.assert_called_once()
            self.assertEqual(fetch.call_args.args[0]['baseUrl'], 'https://api.kimi.com/coding/v1')
            self.assertTrue(provider['dailyModelSync'])
            self.assertEqual(provider['models'][-1]['upstream'], 'k3.2-flash')
            self.assertEqual(c.config['selectedModel'], selected)
            self.assertIn('k3.2-flash', provider['knownModelIds'])
            provider['models'].pop()
            provider['models'][1].update(hidden=True, alias='my-model')
            notices = []
            c.toast.connect(notices.append)
            c._daily_catalogs()
            self.assertFalse(c._catalog_jobs)
            fetch.assert_called_once()
            provider['modelCatalogCheckedAt'] = 0
            fetch.return_value = [{'upstream':'k3.2-flash'}, {'upstream':'k4'}]
            c._daily_catalogs()
            c._daily_catalogs()
            self.wait_for_catalog()
            self.assertEqual(fetch.call_count, 2)
            self.assertNotIn('k3.2-flash', [m['upstream'] for m in provider['models']])
            self.assertEqual(provider['models'][-1]['upstream'], 'k4')
            self.assertEqual(provider['models'][1]['alias'], 'my-model')
            self.assertTrue(provider['models'][1]['hidden'])
            self.assertEqual(c.config['selectedModel'], selected)
            self.assertFalse(notices)
            c.setDailyModelSync(provider['id'], False)
            provider['modelCatalogCheckedAt'] = 0
            c._daily_catalogs()
            self.assertFalse(c._catalog_jobs)
            self.assertEqual(fetch.call_count, 2)
            c.syncCommonProviderModelsAsync(provider['id'])
            self.wait_for_catalog()
            self.assertEqual(provider['models'][-1]['upstream'], 'k3.2-flash')
            self.assertEqual(notices[-1], '模型 ID 已刷新')
            self.assertEqual(fetch.call_count, 3)

    @patch.dict(os.environ, {'UMEKO_FORCE_MODEL_SYNC':'1'})
    def test_kimi_preview_is_reused_and_failed_or_stale_responses_do_not_mutate_models(self):
        c = self.controller
        with patch.object(c._reasoning_discovery, 'refresh'), patch(
                'app.common_providers.fetch_available_models', side_effect=ValueError('HTTP 401 secret')) as fetch:
            self.assertTrue(c.addCommonProviderFromForm('kimi', 'fixture-key', '', 'cn', True,
                                                        [{'upstream':'k3.2-flash'}]))
            provider = c.store.data['providers'][-1]
            self.assertEqual([m['upstream'] for m in provider['models']], ['k3.2-flash'])
            fetch.assert_not_called()
            provider['modelCatalogCheckedAt'] = 0
            notices = []
            c.toast.connect(notices.append)
            c._daily_catalogs()
            self.wait_for_catalog()
            self.assertFalse(notices)
            c._daily_catalogs()
            fetch.assert_called_once()
            c.syncCommonProviderModelsAsync(provider['id'])
            self.wait_for_catalog()
            self.assertIn('401', notices[-1])
            self.assertNotIn('secret', notices[-1])
            fetch.side_effect = None
            fetch.return_value = [{'upstream':'new-model'}]
            c.syncCommonProviderModelsAsync(provider['id'])
            provider['key'] = 'replacement'
            self.wait_for_catalog()
            self.assertEqual([m['upstream'] for m in provider['models']], ['k3.2-flash'])
            self.assertEqual(provider['modelCatalogCheckedAt'], 0)

    def test_seven_presets_are_ready_and_repeated_accounts_have_unique_routes(self):
        self.assertEqual({p['id'] for p in self.controller.commonProviders},
                         {'claude', 'codex', 'gemini', 'kimi', 'deepseek', 'glm', 'minimax'})
        presets = {p['id']: p for p in self.controller.commonProviders}
        self.assertEqual(presets['gemini']['baseUrl'], 'https://generativelanguage.googleapis.com/v1beta/openai')
        self.assertEqual(presets['gemini']['api'], 'openai')
        self.assertEqual(presets['gemini']['keyUrl'], 'https://aistudio.google.com/api-keys')
        self.assertNotIn('benefitUrl', presets['gemini'])
        self.assertEqual(presets['codex']['benefitUrl'], 'https://platform.openai.com/settings/organization/billing/overview')
        for preset in self.controller.commonProviders:
            self.assertTrue(self.controller.addCommonProvider(preset['id'], 'fixture-key', ''))
            self.assertTrue(self.controller.addCommonProvider(preset['id'], 'fixture-key-2', ''))
            rows = [p for p in self.controller.store.data['providers'] if p.get('presetId') == preset['id']]
            self.assertEqual([p['name'] for p in rows], [preset['name'], preset['name']+'(2)'])
            self.assertEqual([m['upstream'] for m in rows[1]['models']], [m['upstream'] for m in preset['models']])
            self.assertEqual(rows[1]['baseUrl'], preset['baseUrl'])
            self.assertEqual(self.controller.config['selectedProvider'], rows[1]['id'])
            self.assertNotIn('key', next(p for p in self.controller.config['providers'] if p['id'] == rows[1]['id']))
        aliases = [m['alias'] for p in self.controller.store.data['providers'] for m in p['models']]
        self.assertEqual(len(aliases), len(set(aliases)))

    def test_subscription_presets_keep_regions_separate_and_current_models(self):
        presets = {p['id']: p for p in self.controller.commonProviders}
        glm, minimax = presets['glm'], presets['minimax']
        zai = glm['international']
        self.assertTrue(glm['subscription'] and minimax['subscription'])
        self.assertEqual(glm['baseUrl'], 'https://open.bigmodel.cn/api/coding/paas/v4')
        self.assertEqual(glm['keyUrl'], 'https://bigmodel.cn/coding-plan/personal/overview')
        self.assertEqual([(m['upstream'], m['vision']) for m in glm['models']],
                         [('glm-5.3', False), ('glm-5.3-flash', True)])
        self.assertEqual(zai['baseUrl'], 'https://api.z.ai/api/coding/paas/v4')
        self.assertEqual(zai['keyUrl'], 'https://z.ai/manage-apikey/apikey-list')
        self.assertEqual(zai['models'], glm['models'])
        self.assertEqual(minimax['baseUrl'], 'https://api.minimax.cn/v1')
        self.assertEqual(minimax['keyUrl'], 'https://platform.minimax.cn/console/plan')
        self.assertEqual(minimax['models'][0]['upstream'], 'MiniMax-M3.1-Flash')
        self.assertEqual(minimax['international']['baseUrl'], 'https://api.minimax.io/v1')
        self.assertEqual(minimax['international']['keyUrl'], 'https://platform.minimax.io/console/plan')
        for preset in (glm, minimax):
            self.assertTrue(self.controller.addCommonProvider(preset['id'], 'fixture-subscription-key', '工作号'))
            provider = self.controller.store.data['providers'][-1]
            self.assertEqual(provider['name'], preset['name'] + '(工作号)')
            self.assertEqual(provider['api'], 'openai')
            self.assertEqual(provider['presetId'], preset['id'])
            self.assertNotIn('fixture-subscription-key', self.controller.store.path.read_text(encoding='utf-8'))

    def test_region_accounts_keep_credentials_names_and_aliases_separate(self):
        c = self.controller
        for preset_id, domestic_name, global_name in [('glm', 'GLM', 'Z.ai'), ('minimax', 'MiniMax', 'MiniMax(2)')]:
            self.assertTrue(c.addCommonProvider(preset_id, 'fixture-domestic', ''))
            domestic = c.store.data['providers'][-1]
            self.assertTrue(c.addCommonProvider(preset_id, 'fixture-international', '', 'international'))
            international = c.store.data['providers'][-1]
            self.assertEqual((domestic['name'], international['name']), (domestic_name, global_name))
            self.assertEqual((domestic['presetRegion'], international['presetRegion']), ('cn', 'international'))
            self.assertNotEqual(domestic['baseUrl'], international['baseUrl'])
            self.assertEqual([m['upstream'] for m in domestic['models']], [m['upstream'] for m in international['models']])
            self.assertTrue({m['alias'] for m in domestic['models']}.isdisjoint(m['alias'] for m in international['models']))
            self.assertTrue(c.saveProvider(international['id'], international['name'] + '(Work)', international['api'],
                                           international['baseUrl'], '', json.dumps(international['models'])))
            saved = c.gateway.provider(international['id'])
            self.assertEqual((saved['presetId'], saved['presetRegion'], saved['key']),
                             (preset_id, 'international', 'fixture-international'))
            self.assertEqual(c.gateway.provider(domestic['id'])['key'], 'fixture-domestic')
        self.assertTrue(c.addCommonProvider('glm', 'fixture-international-2', '', 'international'))
        self.assertEqual(c.store.data['providers'][-1]['name'], 'Z.ai(2)')
        before = len(c.store.data['providers'])
        self.assertFalse(c.addCommonProvider('kimi', 'fixture', '', 'international'))
        self.assertFalse(c.addCommonProvider('glm', 'fixture', '', 'unknown-region'))
        self.assertEqual(len(c.store.data['providers']), before)

    def test_custom_names_numbering_and_deleted_account_collisions(self):
        c = self.controller
        self.assertTrue(c.addCommonProvider('kimi', 'fixture', ' Work '))
        self.assertTrue(c.addCommonProvider('kimi', 'fixture', ''))
        self.assertTrue(c.addCommonProvider('kimi', 'fixture', ''))
        rows = c.store.data['providers']
        self.assertEqual([p['name'] for p in rows], ['Kimi(Work)', 'Kimi(2)', 'Kimi(3)'])
        c.removeProvider(rows[1]['id'])
        self.assertTrue(c.addCommonProvider('kimi', 'fixture', ''))
        self.assertEqual(c.store.data['providers'][-1]['name'], 'Kimi(4)')
        before = len(c.store.data['providers'])
        for preset, key, alias in [('kimi', '', ''), ('missing', 'fixture', ''), ('kimi', 'fixture', 'Work'), ('kimi', 'fixture', 'bad\nname')]:
            self.assertFalse(c.addCommonProvider(preset, key, alias))
            self.assertEqual(len(c.store.data['providers']), before)

    def test_edit_keeps_responses_transport_and_credentials(self):
        c = self.controller
        self.assertTrue(c.addCommonProvider('codex', 'fixture', 'Work'))
        provider = c.store.data['providers'][-1]
        self.assertTrue(c.saveProvider(provider['id'], 'Codex(Updated)', 'openai', provider['baseUrl'], '', json.dumps(provider['models'])))
        saved = c.gateway.provider(provider['id'])
        self.assertEqual((saved['wireApi'], saved['presetId'], saved['key']), ('responses', 'codex', 'fixture'))

    def test_updated_codex_gemini_kimi_presets(self):
        presets = {p['id']: p for p in self.controller.commonProviders}
        codex_models = presets['codex']['models']
        self.assertEqual([m['upstream'] for m in codex_models],
                         ['gpt-6.3-astra', 'gpt-6.2-sol', 'gpt-6.1-terra', 'gpt-6-luna'])
        self.assertTrue(codex_models[0]['audioInput'])
        self.assertFalse(codex_models[0]['audioInputAuto'])
        self.assertTrue(codex_models[0]['videoInput'])
        self.assertFalse(codex_models[0]['videoInputAuto'])
        for m in codex_models:
            self.assertEqual(m['contextWindow'], 1050000)
            self.assertFalse(m['contextWindowAuto'])
            self.assertTrue(m['vision'])
            self.assertFalse(m['visionAuto'])

        gemini_models = presets['gemini']['models']
        self.assertEqual([m['upstream'] for m in gemini_models], [
            'gemini-4-neon', 'gemini-4-carbon', 'gemini-4-hydrogen',
            'gemini-helium', 'gemini-3.8-flash', 'gemini-3.5-flash-lite',
        ])
        for m in gemini_models:
            self.assertTrue(m['audioInput'])
            self.assertFalse(m['audioInputAuto'])
            self.assertTrue(m['videoInput'])
            self.assertFalse(m['videoInputAuto'])

        kimi_models = presets['kimi']['models']
        self.assertEqual([m['upstream'] for m in kimi_models], [
            'k3.1-pro', 'k3.1-pro-highspeed', 'k3', 'k3-256k',
            'kimi-for-coding', 'kimi-for-coding-highspeed',
        ])

    def test_add_common_provider_sync_models_merges_and_falls_back(self):
        c = self.controller
        discovered = [
            {
                'upstream': 'gpt-6.3-astra',
                'contextWindow': 200000,
                'contextWindowAuto': True,
                'vision': True,
                'visionAuto': True,
                'audioInput': True,
                'audioInputAuto': True,
                'videoInput': True,
                'videoInputAuto': True,
            },
            {
                'upstream': 'gpt-6.4-live-new',
                'contextWindow': 512000,
                'contextWindowAuto': False,
                'vision': True,
                'visionAuto': True,
                'audioInput': False,
                'audioInputAuto': True,
                'videoInput': False,
                'videoInputAuto': True,
            },
        ]
        with patch('app.common_providers.fetch_available_models', return_value=discovered) as mock_fetch:
            self.assertTrue(c.addCommonProvider('codex', 'fixture-key', 'Synced', 'cn', True))
            mock_fetch.assert_called_once()
        synced = c.store.data['providers'][-1]
        self.assertEqual([m['upstream'] for m in synced['models']], ['gpt-6.3-astra', 'gpt-6.4-live-new'])
        # Preset explicit metadata wins for known IDs.
        self.assertEqual(synced['models'][0]['contextWindow'], 1050000)
        self.assertFalse(synced['models'][0]['contextWindowAuto'])
        self.assertTrue(synced['models'][0]['audioInput'])
        self.assertFalse(synced['models'][0]['audioInputAuto'])
        self.assertEqual(synced['models'][1]['contextWindow'], 512000)

        # Cap at 40 discovered models.
        many = [{
            'upstream': f'gpt-new-{i}',
            'contextWindow': 128000,
            'contextWindowAuto': True,
            'vision': False,
            'visionAuto': True,
            'audioInput': False,
            'audioInputAuto': True,
            'videoInput': False,
            'videoInputAuto': True,
        } for i in range(50)]
        with patch('app.common_providers.fetch_available_models', return_value=many):
            self.assertTrue(c.addCommonProvider('codex', 'fixture-key', 'Capped', 'cn', True))
        self.assertEqual(len(c.store.data['providers'][-1]['models']), 40)

        # Network failure silently falls back to preset models.
        with patch('app.common_providers.fetch_available_models', side_effect=RuntimeError('offline')):
            self.assertTrue(c.addCommonProvider('codex', 'fixture-key', 'Fallback', 'cn', True))
        fallback = c.store.data['providers'][-1]
        presets = {p['id']: p for p in c.commonProviders}
        self.assertEqual([m['upstream'] for m in fallback['models']],
                         [m['upstream'] for m in presets['codex']['models']])
