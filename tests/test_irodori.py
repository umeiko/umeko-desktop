"""Agent control of a speech account, with a real provider lifecycle and no model downloads."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent, QUrl

from app.controller import Controller
from app.multimodal_settings import IRODORI_TTS, speech_options
from umeko_provider_sdk.packages import pack_package

ROOT = Path(__file__).resolve().parents[1]


class SpeechEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        env = patch.dict(os.environ, UMEKO_DATA_DIR=str(root / 'data'))
        env.start()
        self.addCleanup(env.stop)
        with patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
            self.b = Controller(ROOT)
        self.addCleanup(self.close_controller)
        self.b.desktopPlugins.pet.configure({'soulHooksEnabled': False}, persist=False)
        self.manager = self.b.providerPlugins
        folder = root / 'plugin'
        (folder / 'scripts').mkdir(parents=True)
        (folder / 'manifest.json').write_text(json.dumps({
            'apiVersion': 1, 'id': IRODORI_TTS, 'name': 'Irodori fixture', 'version': '0.1.0',
            'generationCapabilities': ['speech'], 'entrypoint': 'scripts/provider.py:create_provider'
        }))
        (folder / 'config.json').write_text('{}')
        (folder / 'config.schema.json').write_text('{"type":"object","additionalProperties":false}')
        (folder / 'scripts/provider.py').write_text('from umeko_provider_sdk import Provider as create_provider')
        archive = root / 'provider.zip'
        pack_package(folder, archive)
        self.assertTrue(self.manager.importZip(QUrl.fromLocalFile(str(archive)).toString()))
        self.account = self.manager.rows[-1]['id']
        self.base = {'checkpoint': 'weights/model.safetensors', 'tokenizer': 'tok', 'codec': 'codec'}

    def close_controller(self):
        # Dispose of Qt timers on their owning thread, before another
        # fixture starts a provider worker that could trigger Python GC.
        self.b.close()
        self.b.deleteLater()
        self.app.sendPostedEvents(self.b, QEvent.Type.DeferredDelete)

    def call(self, **kwargs):
        return self.b._umeko_control.execute({'operation': 'generation.speechEngine',
            'arguments': {'id': self.account, 'config': kwargs}})

    def test_install_patch_and_reload(self):
        result = self.call()
        self.assertTrue(result['ok'], result)
        path = Path(result['result']['path'])
        self.assertFalse(path.exists())
        self.assertTrue(self.call(settings=self.base)['ok'])
        self.assertTrue(self.manager.addAccount(IRODORI_TTS, '0.1.0'))
        other = self.manager.rows[-1]['id']
        self.assertNotEqual(other, self.account)
        original = self.manager._client(self.account)
        other_client = self.manager._client(other)
        result = self.call(settings={'threads': 4, 'backend': 'auto'})
        self.assertTrue(result['ok'], result)
        self.assertTrue(original.context.cancelled.is_set())
        self.assertEqual(json.loads(path.read_text()), dict(self.base, threads=4, backend='auto'))
        self.assertFalse(self.manager._state_path(other).joinpath('irodori.json').exists())
        self.assertFalse(other_client.context.cancelled.is_set())
        self.assertTrue(self.call(settings={'threads': None})['ok'])
        self.assertNotIn('threads', self.call()['result']['settings'])
        original = self.manager._client(self.account)
        path.write_text(json.dumps(dict(self.base, speed=1.2)))
        result = self.call(restart=True)
        self.assertTrue(result['ok'], result)
        self.assertEqual(result['result']['settings']['speed'], 1.2)
        self.assertTrue(original.context.cancelled.is_set())
        self.assertEqual(self.manager.configJson(self.account).strip(), '{}')
        self.assertEqual(speech_options(self.manager._record(self.account),
                                      {'format': 'mp3', 'speed': 3}), {'format': 'wav', 'speed': 2})

    def test_reference_enrollment_and_removal_preserve_custom_voices(self):
        from app.irodori import SAKIKO, set_reference
        custom = {'reader': {'reference': 'reader.irospk'}}
        self.assertTrue(self.call(settings={**self.base, 'voices': custom})['ok'])
        path = Path('library/weights/irodori-sakiko/1.0.0/all/sakiko.irospk')
        set_reference(self.manager, self.account, SAKIKO, path)
        config = self.call()['result']['settings']
        self.assertEqual(config['voices'][SAKIKO]['reference'], str(path))
        self.assertTrue(self.call(settings={'default_voice': SAKIKO})['ok'])
        set_reference(self.manager, self.account, SAKIKO, None)
        self.assertEqual(self.call()['result']['settings'], {**self.base, 'voices': custom})
        self.assertTrue(self.call(settings={'voices': {SAKIKO: custom['reader']}})['ok'])
        with self.assertRaisesRegex(ValueError, '同名'):
            set_reference(self.manager, self.account, SAKIKO, path)
        self.assertFalse(set_reference(self.manager, self.account, SAKIKO, None))
        self.assertEqual(self.call()['result']['settings']['voices'][SAKIKO], custom['reader'])

    def test_irodori_clone_is_private_until_saved_and_rollback_is_clean(self):
        from app.irodori import MODEL
        from app.voice_cloning import VoiceCloning
        self.assertTrue(self.call(settings=self.base)['ok'])
        record = self.manager._record(self.account)
        record.update(generationModelLists={'speech': [MODEL]})
        service = VoiceCloning(self.b)
        self.addCleanup(service.close)
        service.begin('speech-irodori')
        self.assertEqual(service.limit, 30)
        service._append(b'\x00\x04' * 64000)
        service._prepare()
        service.generate('Reader', '', '', False)
        self.assertIn('授权', service.state['error'])
        key = 'clone_0123456789abcdef'
        sample = Path(service._temp.name) / (key + '.wav')
        sample.write_bytes(Path(QUrl(service.state['source']).toLocalFile()).read_bytes())
        service._draft = dict(identifier=self.account, name='Reader', model=MODEL, pack=sample)
        target = self.manager._state_path(self.account) / 'voices' / sample.name
        with patch.object(self.b.localCapabilities._deployment, 'account', return_value=record), \
             patch.object(self.manager, 'saveGenerationModels', return_value=True), \
             patch.object(self.b, 'saveMultimodalSettings', side_effect=[False, True]):
            self.assertFalse(service.save())
            self.assertFalse(target.exists())
            self.assertNotIn(key, self.call()['result']['settings'].get('voices', {}))
            self.assertTrue(service.save(), service.state)
        self.assertTrue(target.is_file())
        self.assertFalse(sample.exists())
        self.assertEqual(self.call()['result']['settings']['voices'][key]['reference'], 'voices/' + sample.name)

    def test_clone_can_pause_its_own_engine_while_other_actions_stay_blocked(self):
        from PySide6.QtTest import QSignalSpy
        self.assertTrue(self.call(settings=self.base)['ok'])
        service = self.b.voiceCloning
        service.begin('speech-irodori')
        service._append(b'\x00\x04' * 64000)
        service._prepare()
        record = self.manager._record(self.account)
        exited = QSignalSpy(service._workerExited)
        observed = []

        def render(*args, **kwargs):
            observed.append((self.manager.local_activity(self.account),
                             service.occupies('speech-irodori', 'irodori-codec'),
                             self.manager._account_in_use(self.account)))
            return b'preview'

        with patch.object(self.b.localCapabilities._deployment, 'account', return_value=record), \
             patch('app.voice_cloning.irodori.bind_library'), \
             patch('app.voice_cloning.speech_engine', return_value='fixture'), \
             patch('app.voice_cloning.render_preview', side_effect=render):
            service.generate('Reader', '', '', True)
            self.assertTrue(exited.count() or exited.wait(5000), service.state['error'])
        self.assertEqual(observed, [('stopping', True, True)], service.state['error'])
        self.assertFalse(self.manager._account_in_use(self.account))

    def test_reject_bad_patch_and_busy_account(self):
        self.assertTrue(self.call(settings=self.base)['ok'])
        with self.manager._lease(self.account) as worker:
            self.assertFalse(self.call(restart=True)['ok'])
            self.assertFalse(self.call(settings={'backend': 'cpu'})['ok'])
            self.assertFalse(worker.context.cancelled.is_set())
        for patch in ({'steps': 0}, {'backend': 'cuda'}, {'engine_path': '/bad'},
                      {'voices': {'a': {'reference': 'x.dat'}}}, {'speed': True},
                      {'checkpoint': None}, {'idle_seconds': -1}, {'default_voice': 'ghost'},
                      {'fast_decoder': 'a', 'distilled_decoder': 'b'}):
            self.assertFalse(self.call(settings=patch)['ok'], patch)
        self.assertEqual(self.call()['result']['settings'], self.base)
        self.assertFalse(worker.context.cancelled.is_set())
        self.manager._record(self.account)['pluginId'] = 'other'
        self.assertFalse(self.call(restart=True)['ok'])

    def test_delayed_catalog_binds_managed_account_and_tracks_root(self):
        self.manager._record(self.account)['localCapability'] = 'speech-irodori'
        assets = self.b.localCapabilities
        for name in ('initial', 'moved'):
            root = self.manager.root / name
            rows = []
            for key, field, filename in (('zh', 'checkpoint', 'model.safetensors'),
                                         ('codec', 'codec', 'weights.pth'),
                                         ('tokenizer', 'tokenizer', 'tokenizer.json')):
                path = root / 'weights' / ('irodori-' + key) / '0.1.0' / 'all' / filename
                path.parent.mkdir(parents=True)
                path.write_bytes(b'x')
                rows.append({'id': 'irodori-' + key, 'state': 'installed', 'paths': {field: str(path)},
                             'capability': 'speech-irodori', 'kind': 'weights'})
            assets._apply_catalog({'root': str(root), 'platform': 'windows-x64', 'assets': rows}, str(root))
            expected = rows[0]['paths']['checkpoint']
            self.assertEqual(self.call()['result']['settings']['checkpoint'], expected)
            self.assertEqual(self.b.irodoriTts.state['discovered']['zhRf'], expected)
            self.assertEqual(assets.paths('irodori-tts-weights')['zhRf'], expected)
            self.assertFalse(any(row['capability'] == 'speech-irodori-service' for row in assets.displayAssets))

    def test_legacy_scan_only_offers_owned_irodori_downloads(self):
        from app.legacy_local_assets import scan_generation_assets
        state = self.manager._state_path(self.account)
        weight = state / 'models/Irodori-TTS-v5-Small-ZH/model.safetensors'
        weight.parent.mkdir(parents=True)
        weight.write_bytes(b'x')
        snapshot = {'platform': 'windows-x64', 'assets': [{'id': 'irodori-zh', 'state': 'missing'}]}
        def scan():
            return scan_generation_assets(self.b.store.directory, self.manager,
                                          [self.manager._record(self.account)], snapshot)
        self.assertEqual(scan(), {'irodori-zh': {'archive': str(weight)}})
        snapshot['assets'][0]['state'] = 'installed'
        self.assertEqual(scan(), {})

    def test_library_tracks_optional_weights_and_preserves_custom_settings(self):
        from app.irodori import bind_library
        from unittest.mock import Mock

        assets = Mock()
        library = Path(self.manager.root) / 'weights'
        def model(name):
            return str(library / name / '0.1.0' / 'all' / 'model.safetensors')
        paths = {
            'irodori-zh': {'checkpoint': model('irodori-zh')},
            'irodori-codec': {'codec': str(library / 'irodori-codec/0.1.0/all/weights.pth')},
            'irodori-tokenizer': {'tokenizer': str(library / 'irodori-tokenizer/0.1.0/all/tokenizer.json')},
        }
        assets.paths.side_effect = lambda key: paths.get(key, {})
        bind_library(self.manager, self.account, assets)
        settings = self.call()['result']['settings']
        self.assertEqual(settings['checkpoint'], model('irodori-zh'))
        self.assertNotIn('ja_checkpoint', settings)
        self.assertEqual(settings['language'], 'auto')
        self.assertTrue(self.call(settings={'threads': 3, 'backend': 'cpu', 'codec': 'custom.pth'})['ok'])
        from app.irodori import SAKIKO, set_reference
        set_reference(self.manager, self.account, SAKIKO, library / SAKIKO / '1.0.0/all/sakiko.irospk')
        library = library.parent / 'moved' / 'weights'
        paths[SAKIKO] = {'reference': str(library / SAKIKO / '1.0.0/all/sakiko.irospk')}
        paths['irodori-zh'] = {'checkpoint': model('irodori-zh')}
        paths['irodori-ja'] = {'checkpoint': model('irodori-ja')}
        bind_library(self.manager, self.account, assets)
        settings = self.call()['result']['settings']
        self.assertEqual(settings['ja_checkpoint'], model('irodori-ja'))
        self.assertEqual(settings['voices'][SAKIKO], paths[SAKIKO])
        self.assertEqual(settings['checkpoint'], model('irodori-zh'))
        self.assertEqual((settings['threads'], settings['backend'], settings['codec']), (3, 'cpu', 'custom.pth'))
        paths.pop('irodori-ja')
        bind_library(self.manager, self.account, assets)
        self.assertNotIn('ja_checkpoint', self.call()['result']['settings'])
        paths.pop('irodori-zh')
        with self.assertRaisesRegex(ValueError, 'irodori-zh'):
            bind_library(self.manager, self.account, assets)
