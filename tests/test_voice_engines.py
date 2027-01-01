"""Offline voice contract, privacy boundary and local engine routing."""
import json
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QObject

from app import qwen_bangdream as bangdream
from app.local_generation_assets import ManagedGeneration, ManagedProviderSecrets
from app.local_provider_deployment import LocalProviderDeployment
from app.multimodal_settings import QWEN_BASE, QWEN_CUSTOM, QWEN_TTS, QWEN_VOICES, update_speech_voices
from app.pet_speech_plugins import SpeechPlugins, audio_info
from app.voice_cloning import VoiceCloning, clone_command
from app.voice_input import wav_bytes_from_pcm16
from app.voice_models import QWEN_DEFAULT_ASSET, QWEN_DEFAULT_VOICE, voices_dir


class VoiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.b = QObject()
        self.b.store = SimpleNamespace(directory=self.path, data={'providers': [], 'multimodal': {
            'speech': {'providerId': '', 'voice': ''}, 'transcription': {}}})
        self.b.providerPlugins = Mock()
        self.manager = self.b.localCapabilities = SimpleNamespace(b=self.b, root=str(self.path),
                                                                  platform='windows-x64', busy=False)
        self.assets = {}
        self.manager.paths = lambda key: self.assets.get(key, {})
        self.manager._deployment = LocalProviderDeployment(self.manager)
        self.plugins = SpeechPlugins(self.path / 'plugins', self.b)

    def test_plugin_contract_persistence_removal_and_audio_validation(self):
        example = Path(__file__).parents[1] / 'examples/pet-voice'
        archive = self.path / 'voice.zip'
        with zipfile.ZipFile(archive, 'w') as z:
            for name in ('manifest.json', 'voice.py'):
                z.write(example / name, name)
        key = self.plugins.install(archive)
        self.assertEqual(key, 'soft-notes')
        with self.assertRaises(ValueError):
            self.plugins.install(archive)
        reopened = SpeechPlugins(self.path / 'plugins', self.b)
        wav, duration, envelope = reopened.gen_voice('你好', {'engine': key, 'intervalMs': 80}, threading.Event())
        self.assertEqual(duration, 160)
        self.assertTrue(wav.startswith(b'RIFF') and max(envelope) > 0)
        reopened.remove(key)
        self.assertEqual(set(reopened.names), {'bibibobo', 'umeko'})
        with self.assertRaises(ValueError):
            reopened.remove('bibibobo')
        with self.assertRaises(ValueError):
            audio_info(b'bad audio')

    def test_zip_cannot_write_arbitrary_paths_or_replace_builtin(self):
        for key, filename in [('ok', '../voice.py'), ('../bad', 'voice.py'), ('umeko', 'voice.py')]:
            archive = self.path / 'voice.zip'
            with zipfile.ZipFile(archive, 'w') as z:
                z.writestr('manifest.json', json.dumps(dict(apiVersion=1, name='test', id=key)))
                z.writestr(filename, 'raise Exception("must not be executed")')
            with self.assertRaises(ValueError):
                self.plugins.install(archive)
            self.assertFalse((self.path / 'voice.py').exists())

    def test_incomplete_remote_config_never_receives_pet_content(self):
        self.b.gateway = SimpleNamespace(store=self.b.store)
        self.b.store.data['multimodal']['speech'].update(providerId='cloud', toolEnabled=True)
        self.b.store.data['providers'].append({'id': 'cloud', 'api': 'speech'})
        with patch('app.generation._Transport.request') as send, self.assertRaisesRegex(ValueError, '模型 ID'):
            self.plugins.gen_voice('private reply', {'engine': 'umeko'}, threading.Event())
        send.assert_not_called()
        self.b.providerPlugins.generate.assert_not_called()

    def test_pet_uses_selected_local_voice_and_scoped_cancellation(self):
        from umeko_provider_sdk import current_request_cancelled
        token = threading.Event()
        self.b.store.data['providers'].append({'id':'test', 'api':'plugin', 'pluginId':QWEN_TTS, 'localCapability':'speech-qwen3'})
        self.b.store.data['multimodal']['speech'].update(providerId='test', toolEnabled=True,
            model=QWEN_CUSTOM, voice='aiden', speed=1.)
        def generate(identifier, kind, model, text, settings):
            self.assertIs(current_request_cancelled(), token)
            self.assertEqual((identifier, kind, model, text, settings['voice']),
                             ('test', 'speech', QWEN_CUSTOM, 'hello', 'aiden'))
            return [{'data': wav_bytes_from_pcm16(bytes(32000))}]
        self.b.providerPlugins.generate.side_effect = generate
        _, ms, _ = self.plugins.gen_voice('hello', {'engine': 'umeko'}, token)
        self.assertEqual(ms, 1000)

    def install_qwen_base(self):
        catalog = Path(__file__).parents[1] / 'native/local-capabilities/catalog.json'
        rows = json.loads(catalog.read_text(encoding='utf-8'))['assets']
        row = next(r for r in rows if r['id'] == QWEN_DEFAULT_ASSET)
        variant = row['variants']['all']
        self.assertEqual(variant['url'].rsplit('/', 1)[1], QWEN_DEFAULT_VOICE + '.qvoice')
        self.assertEqual(variant['paths']['voice'], QWEN_DEFAULT_VOICE + '.qvoice')
        row.update(state='installed', paths=variant['paths'])
        self.manager._rows = {QWEN_DEFAULT_ASSET: row}
        self.assets[QWEN_DEFAULT_ASSET] = row['paths']
        self.assets['qwen3-tts-base'] = {'talker': 'base.gguf'}
        self.anna = self.manager._deployment.voice_entry(row)
        return [r for r in rows if r['capability'] == 'speech-qwen3']

    def test_sovits_yanami_is_optional_and_separate_from_qwen(self):
        catalog = Path(__file__).parents[1] / 'native/local-capabilities/catalog.json'
        assets = {row['id']: row for row in json.loads(catalog.read_text(encoding='utf-8'))['assets']}
        deploy = self.manager._deployment
        voice = assets['tts-yanami-anna']
        self.assertEqual(voice['capability'], 'speech-output')
        self.assertTrue(deploy.optional(voice))
        self.assertFalse(deploy.optional(assets[QWEN_DEFAULT_ASSET]))
        variant = voice['variants']['all']
        self.assertEqual(variant['paths']['voice'], 'voices/yanami_anna.gsvpack')
        self.assertIn(variant['paths']['voice'], variant['legacyFiles'])
        voice.update(state='installed', paths=variant['paths'])
        self.manager.prepare = Mock(side_effect=[
            {'assets': [dict(id='provider-tts', version='0.1.0', paths={'package': 'tts.zip'})]},
            {'assets': [voice]},
        ])
        self.manager._request = Mock()
        result = deploy.prepare('speech-output', self.path, weight_id=voice['id'])['deployment']
        self.assertEqual(result['voice'], 'yanami_anna')
        self.assertEqual(deploy.voice_entry(voice)['nameZh'], '八奈见杏菜')
        self.manager._request.assert_called_once_with(self.path, 'tts-view', id='tts-yanami-anna')

    def test_optional_assets_and_qwen_deployment(self):
        deploy = self.manager._deployment
        rows = self.install_qwen_base()
        self.assertEqual({r['id'] for r in rows if not deploy.optional(r)},
                         {'qwen3-tts-engine', 'qwen3-tts-tokenizer', 'qwen3-tts-base', QWEN_DEFAULT_ASSET})
        self.manager.prepare = Mock(return_value={'assets': [
            dict(id='qwen3-tts-engine', version='0.1.0', paths=dict(package='qwen.zip'))]})
        prepared = deploy.prepare('speech-qwen3', self.path)['deployment']
        self.manager.prepare.assert_called_once_with('speech-qwen3', self.path, publish=False)
        self.b.providerPlugins._record.return_value = dict(api='plugin',
            generationModels=[QWEN_CUSTOM, QWEN_BASE, bangdream.MODEL, 'unmanaged'],
            speechVoiceLists={QWEN_BASE: [{'id': 'clone_test'}]})
        self.b.saveMultimodalSettings = Mock(return_value=True)
        result = deploy.finish('account', prepared)
        self.assertEqual((result['model'], result['voice']), (QWEN_BASE, 'yanami-anna-zh'))
        self.assertEqual(result['registeredVoices'], [QWEN_DEFAULT_VOICE, 'clone_test'])
        saved = json.loads(self.b.providerPlugins.saveGenerationModels.call_args.args[2])
        self.assertEqual(saved['models'], [QWEN_BASE])
        self.assertEqual(saved['speechVoiceLists'][QWEN_BASE], [self.anna, {'id': 'clone_test'}])
        self.assertEqual(self.anna['nameZh'], '八奈见杏菜（普通话）')

    def test_previous_yanami_choice_survives_mandarin_default(self):
        rows = self.install_qwen_base()
        deploy = self.manager._deployment
        old = next(r for r in rows if r['id'] == 'qwen3-tts-voice-yanami-anna')
        self.assertTrue(deploy.optional(old))
        old.update(state='installed', paths=old['variants']['all']['paths'])
        self.manager._rows[old['id']] = old
        original = deploy.voice_entry(old)
        self.b.providerPlugins._record.return_value = dict(api='plugin', generationModels=[QWEN_BASE],
            speechVoiceLists={QWEN_BASE: [original]})
        self.b.store.data['multimodal']['speech'].update(providerId='one', model=QWEN_BASE, voice='yanami-anna')
        self.b.saveMultimodalSettings = Mock(return_value=True)
        result = deploy.finish('one', dict(capability='speech-qwen3', voice=QWEN_DEFAULT_VOICE))
        self.assertEqual(result['voice'], 'yanami-anna')
        self.assertEqual(result['registeredVoices'], ['yanami-anna-zh', 'yanami-anna'])

    def test_customvoice_is_opt_in_and_keeps_existing_preset(self):
        self.install_qwen_base()
        deploy = self.manager._deployment
        self.assets['qwen3-tts-custom'] = {'talker': 'custom.gguf'}
        engine = dict(id='qwen3-tts-engine', version='0.1.0', paths={'package': 'qwen.zip'})
        self.manager.prepare = Mock(return_value={'assets': [engine]})
        prepared = deploy.prepare('speech-qwen3', self.path, weight_id='qwen3-tts-custom')['deployment']
        self.assertEqual([call.args[0] for call in self.manager.prepare.call_args_list], ['speech-qwen3', 'qwen3-tts-custom'])
        account = dict(api='plugin', generationModels=[QWEN_CUSTOM, QWEN_BASE],
                       generationModelLists={'speech': [QWEN_BASE]}, speechVoiceLists={QWEN_BASE: [self.anna]})
        self.b.providerPlugins._record.return_value = account
        self.b.saveMultimodalSettings = Mock(return_value=True)
        result = deploy.finish('one', prepared)
        self.assertEqual((result['model'], result['voice']), (QWEN_CUSTOM, 'vivian'))
        saved = json.loads(self.b.providerPlugins.saveGenerationModels.call_args.args[2])
        self.assertEqual([v['id'] for v in saved['speechVoiceLists'][QWEN_CUSTOM]], list(QWEN_VOICES))
        account.update(generationModelLists={'speech': saved['models']}, speechVoiceLists=saved['speechVoiceLists'])
        self.b.store.data['multimodal']['speech'].update(providerId='one', model=QWEN_CUSTOM, voice='aiden')
        result = deploy.finish('one', dict(prepared, voice=QWEN_DEFAULT_VOICE))
        self.assertEqual((result['model'], result['voice']), (QWEN_CUSTOM, 'aiden'))

    def test_bangdream_deploy_preserves_existing_voices_and_removal_restores_anna(self):
        catalog = Path(__file__).parents[1] / 'native/local-capabilities/catalog.json'
        row = next(r for r in json.loads(catalog.read_text(encoding='utf-8'))['assets'] if r['id'] == bangdream.ASSET)
        source = row['variants']['all']
        self.assertEqual(source['bytes'], 1182632512)
        self.assertEqual(source['url'].rsplit('/', 1)[1], source['paths']['talker'])
        row.update(state='installed', paths=source['paths'])
        self.install_qwen_base()
        self.manager._rows[bangdream.ASSET] = row
        self.assets[bangdream.ASSET] = row['paths']
        self.assets['qwen3-tts-base'] = {'talker': 'base.gguf'}
        engine = dict(id='qwen3-tts-engine', version='0.1.0', paths={'package': 'qwen.zip'})
        self.manager.prepare = Mock(side_effect=lambda asset, *_a, **_kw: {
            'assets': [{'speech-qwen3': engine, bangdream.ASSET: row}[asset]]})
        deploy = self.manager._deployment
        self.assertTrue(deploy.optional(row))
        deployment = deploy.prepare('speech-qwen3', self.path, weight_id=bangdream.ASSET)['deployment']
        self.assertEqual([c.args[0] for c in self.manager.prepare.call_args_list], ['speech-qwen3', bangdream.ASSET])
        base = [{'id': 'fujian-xiaoge', 'name': 'Fujian Xiaoge'}, {'id': 'clone_0123456789abcdef', 'name': 'Private'}]
        account = dict(id='local', api='plugin', pluginId=QWEN_TTS, localCapability='speech-qwen3',
                       accountLabel='local', generationModels=[QWEN_CUSTOM, bangdream.MODEL, QWEN_BASE],
                       generationModelLists={'speech': [QWEN_CUSTOM, QWEN_BASE]}, speechVoiceLists={QWEN_BASE: base})
        self.b.store.data['providers'].append(account)
        self.b.providerPlugins._record.return_value = account
        self.b.saveMultimodalSettings = Mock(return_value=True)

        def save(_account, kind, raw, **_kwargs):
            changes = json.loads(raw)
            account['generationModelLists'][kind] = changes['models']
            account['speechVoiceLists'] = update_speech_voices(account, changes.get('speechVoiceLists', {}), changes['models'])
            return True

        self.b.providerPlugins.saveGenerationModels.side_effect = save
        self.assertFalse(deploy.weight_deployed(row))
        result = deploy.finish('local', deployment)
        self.assertEqual((result['model'], result['voice']), (bangdream.MODEL, 'mygo_anon'))
        self.assertTrue(deploy.weight_deployed(row))
        voices = account['speechVoiceLists'][bangdream.MODEL]
        self.assertEqual(len(voices), 49)
        self.assertEqual([(v['id'], v['nameZh']) for v in voices[:2]], [('mygo_anon', '千早爱音'), ('mygo_tomori', '高松灯')])
        current = self.b.store.data['multimodal']['speech']
        current.update(providerId='local', model=QWEN_BASE, voice='fujian-xiaoge')
        self.assertEqual(deploy.finish('local', deployment)['voice'], 'fujian-xiaoge')
        current.update(model=bangdream.MODEL, voice='mygo_tomori')
        self.assets['qwen3-tts-custom'] = {'talker': 'custom.gguf'}
        self.assertEqual(deploy.finish('local', dict(deployment, voice='vivian'))['voice'], 'mygo_tomori')
        self.assets.pop(bangdream.ASSET)
        deploy.unregister_removed_voice(dict(row, state='missing', paths={}))
        self.assertNotIn(bangdream.MODEL, account['generationModelLists']['speech'])
        self.assertNotIn(bangdream.MODEL, account['speechVoiceLists'])
        self.assertEqual(account['speechVoiceLists'][QWEN_BASE], [self.anna, *base])
        fallback = json.loads(self.b.saveMultimodalSettings.call_args.args[0])['speech']
        self.assertEqual((fallback['model'], fallback['voice']), (QWEN_BASE, QWEN_DEFAULT_VOICE))

    def test_bangdream_020_automatic_backend_on_apple_silicon(self):
        params = {'voice': '丰川祥子', 'speed': 1.1}
        def resolve(version='0.2.0', platform='macos-arm64', config=None, **extra):
            return bangdream.synthesis_parameters({**params, **extra}, version, platform, config or {})

        self.assertEqual(resolve(), {'voice': 'mujica_sakiko', 'speed': 1.1, 'backend': 'cpu'})
        self.assertEqual(resolve(backend='auto')['backend'], 'cpu')
        self.assertEqual(resolve(backend='mlx')['backend'], 'mlx')
        self.assertNotIn('backend', resolve(config={'backend': 'mlx'}))
        for version in ('0.1.0', '0.2.1'):
            self.assertNotIn('backend', resolve(version=version))
        for platform in ('windows-x64', 'linux-x64'):
            self.assertNotIn('backend', resolve(platform=platform))

    def test_bangdream_synthesis_only_uses_character_model_and_codec(self):
        self.assertEqual(bangdream.voice_id('高松灯'), 'mygo_tomori')
        self.assertEqual(bangdream.voice_id(''), 'mygo_anon')
        with self.assertRaises(ValueError):
            bangdream.voice_id('vivian')
        self.assets['qwen3-tts-tokenizer'] = {'tokenizer': str(self.path / 'codec.gguf')}
        self.assets[bangdream.ASSET] = {'talker': str(self.path / 'band.gguf')}
        for name in ('codec.gguf', 'band.gguf'):
            (self.path / name).touch()
        secrets = ManagedProviderSecrets({}, self.manager, QWEN_TTS)
        generation = ManagedGeneration(self.manager)
        for voice in ('mygo_anon', 'mygo_tomori', 'mujica_mortis', 'ro_yukina'):
            with generation.use(QWEN_TTS, '0.1.0', None, {}, dict(voice=voice), managed=True, account_id='one'):
                view = Path(secrets.get('model_directory'))
                self.assertEqual({p.name for p in view.iterdir()}, {'band.gguf', 'codec.gguf'})
                self.assertNotEqual(Path(secrets.get('voices_directory')), voices_dir(self.path, 'one'))
            self.assertFalse(view.exists())
        self.assets.pop(bangdream.ASSET)
        with self.assertRaisesRegex(ValueError, bangdream.ASSET):
            with generation.use(QWEN_TTS, '0.1.0', None, {}, dict(voice='mygo_anon'), managed=True, account_id='one'):
                self.fail('An unavailable character must not use a preset')

    def test_qwen_model_views_and_account_isolation(self):
        generation = ManagedGeneration(self.manager)
        secrets = ManagedProviderSecrets({}, self.manager, QWEN_TTS)
        for key, name in [('base', 'talker'), ('custom','talker'), ('tokenizer','tokenizer')]:
            path = self.path / (key + '.gguf')
            path.write_bytes(b'fake')
            self.assets['qwen3-tts-' + key] = {name: str(path)}
        voice = 'clone_0123456789abcdef'
        directory = voices_dir(self.path, 'one')
        directory.mkdir(parents=True)
        (directory / (voice + '.qvoice')).touch()
        for chosen, kind in [('vivian','custom'), (voice,'base')]:
            with generation.use(QWEN_TTS,'0.1.0',None,{},dict(voice=chosen),managed=True,account_id='one'):
                view = Path(secrets.get('model_directory'))
                self.assertEqual({p.stem for p in view.iterdir()}, {kind,'tokenizer'})
                self.assertEqual(secrets.get('voices_directory'), str(directory))
            self.assertFalse(view.exists())
            self.assertIsNone(secrets.get('model_directory'))
        with self.assertRaises(ValueError):
            with generation.use(QWEN_TTS,'0.1.0',None,{},dict(voice=voice),managed=True,account_id='two'):
                self.fail('Voice escaped its account')

    def test_fujian_voice_deployment_keeps_presets_and_private_voices_separate(self):
        catalog = Path(__file__).parents[1] / 'native/local-capabilities/catalog.json'
        key = 'qwen3-tts-voice-fujian-xiaoge'
        row = next(item for item in json.loads(catalog.read_text(encoding='utf-8'))['assets'] if item['id'] == key)
        source = row['variants']['all']
        self.assertEqual(source['url'].rsplit('/', 1)[1], source['paths']['voice'])
        self.assertEqual(row['capability'], 'speech-qwen3')
        row.update(state='installed', paths=source['paths'])
        base = dict(id='qwen3-tts-base', paths={'talker': 'base.gguf'})
        engine = dict(id='qwen3-tts-engine', version='0.1.0', paths={'package': 'qwen.zip'})
        self.install_qwen_base()
        self.manager._rows[key] = row
        self.assets[base['id']] = base['paths']
        self.manager.prepare = Mock(side_effect=lambda asset, *_a, **_kw: {
            'assets': [{'speech-qwen3': engine, key: row, base['id']: base}[asset]]})
        deploy = self.manager._deployment
        self.assertTrue(deploy.optional(row))
        deployment = deploy.prepare('speech-qwen3', self.path, weight_id=key)['deployment']
        self.assertEqual([c.args[0] for c in self.manager.prepare.call_args_list], ['speech-qwen3', key])
        private = {'id': 'clone_0123456789abcdef', 'name': 'Private'}
        account = dict(id='one', api='plugin', pluginId=QWEN_TTS, localCapability='speech-qwen3',
                       accountLabel='local', generationModels=[QWEN_CUSTOM, QWEN_BASE],
                       speechVoiceLists={QWEN_BASE: [private]})
        self.b.store.data['providers'].append(account)
        self.b.providerPlugins._record.return_value = account
        self.b.saveMultimodalSettings = Mock(return_value=True)
        def save(_account, _kind, raw, **_kwargs):
            account['speechVoiceLists'].update(json.loads(raw)['speechVoiceLists'])
            return True
        self.b.providerPlugins.saveGenerationModels.side_effect = save
        self.assertFalse(deploy.weight_deployed(row))
        result = deploy.finish('one', deployment)
        self.assertEqual((result['model'], result['voice']), (QWEN_BASE, 'fujian-xiaoge'))
        self.assertTrue(deploy.weight_deployed(row))
        account['pluginVersion'] = '0.1.0'
        self.manager._rows['qwen3-tts-engine'] = dict(engine, version='0.2.0')
        self.assertTrue(deploy.weight_deployed(row))
        self.b.store.data['multimodal']['speech'].update(providerId='one', model=QWEN_BASE, voice=private['id'])
        self.assertEqual(deploy.finish('one', deployment)['voice'], private['id'])
        lists = account['speechVoiceLists']
        self.assertEqual(lists[QWEN_BASE], [self.anna, private, {'id': 'fujian-xiaoge', 'name': 'Fujian Xiaoge', 'nameZh': '福建小哥'}])
        self.assertNotIn(QWEN_CUSTOM, lists)
        self.assets.pop(base['id'])
        self.assertFalse(deploy.weight_deployed(row))
        deploy.unregister_removed_voice(dict(row, state='missing', paths={}))
        self.assertEqual(lists[QWEN_BASE], [self.anna, private])

    def test_fujian_voice_uses_base_and_an_ephemeral_public_voice_directory(self):
        key = 'qwen3-tts-voice-fujian-xiaoge'
        self.manager.rows = [dict(id=key, names=['福建小哥', 'Fujian Xiaoge'])]
        for asset, field, name in [('qwen3-tts-tokenizer', 'tokenizer', 'codec.gguf'),
                                   ('qwen3-tts-base', 'talker', 'base.gguf'),
                                   (key, 'voice', 'fujian-xiaoge.qvoice')]:
            path = self.path / name
            path.write_bytes(b'public')
            self.assets[asset] = {field: str(path)}
        generation = ManagedGeneration(self.manager)
        secrets = ManagedProviderSecrets({}, self.manager, QWEN_TTS)
        for voice in ('fujian-xiaoge', '福建小哥'):
            with generation.use(QWEN_TTS, '0.1.0', None, {}, dict(voice=voice), managed=True, account_id='one'):
                view = Path(secrets.get('model_directory'))
                self.assertEqual({p.name for p in view.glob('*.gguf')}, {'codec.gguf', 'base.gguf'})
                pack = Path(secrets.get('voices_directory')) / (voice + '.qvoice')
                self.assertEqual(pack.read_bytes(), b'public')
                self.assertFalse(voices_dir(self.path, 'one').exists())
            self.assertFalse(pack.exists())
        client = SimpleNamespace(supports_managed_gguf_paths=True)
        with generation.use(QWEN_TTS, '0.2.0', client, {}, dict(voice=voice), managed=True, account_id='one'):
            self.assertEqual(secrets.get('qwen3_gguf_paths'),
                             {'talker': str(self.path / 'base.gguf'), 'tokenizer': str(self.path / 'codec.gguf')})
            self.assertFalse(list(Path(secrets.get('model_directory')).glob('*.gguf')))
            pack = Path(secrets.get('voices_directory')) / (voice + '.qvoice')
            self.assertTrue(pack.is_file())
        self.assertIsNone(secrets.get('qwen3_gguf_paths'))
        self.assertFalse(pack.exists())
        self.assets.pop(key)
        with self.assertRaisesRegex(ValueError, '福建小哥'):
            with generation.use(QWEN_TTS, '0.1.0', None, {}, dict(voice='fujian-xiaoge'), managed=True, account_id='one'):
                self.fail('Missing pack fell back to a different speaker')

    def test_reference_duration_consent_and_recording_tail(self):
        service = VoiceCloning(self.b)
        self.addCleanup(service.close)
        service.begin('speech-output')
        with patch('app.voice_cloning._QtMicCapture') as mic:
            service.record()
            mic.return_value.stop.side_effect = lambda: service._append(b'\x00\x04' * 800)
            service._append(b'\x00\x04' * 47200)
            service.stop()
            self.assertEqual(service.state['seconds'], 3)
            self.assertTrue(service.state['source'])
        service.generate('voice','zh','sample',False)
        self.assertIn('授权',service.state['error'])
        service.begin('speech-qwen3')
        self.assertEqual(service.state['limit'],15)
        service._append(bytes(96000))
        service._prepare()
        self.assertFalse(service.state['source'])
        self.assertIn('音量',service.state['error'])

    def test_engine_specific_transcript_and_cancelled_draft(self):
        self.assets.update({'qwen3-tts-base': {'talker':'base'}, 'qwen3-tts-tokenizer': {'tokenizer':'codec'}})
        path = self.path / 'sample.wav'
        path.write_bytes(wav_bytes_from_pcm16(bytes(96000)))
        output = self.path / 'clone.qvoice'
        with self.assertRaises(ValueError):
            clone_command(self.manager, {'localCapability':'speech-output'}, path, output, 'zh', '')
        with patch('app.voice_cloning.qwen_engine', return_value='engine'):
            args = clone_command(self.manager, {'localCapability':'speech-qwen3'}, path, output, 'zh', '')
            self.assertNotIn('--ref-text',args)
            self.assertIn('base',args)
            self.assertEqual(args[args.index('--language') + 1], 'chinese')
        service = VoiceCloning(self.b)
        service.begin('speech-qwen3')
        output.touch()
        service._draft = {'pack':output}
        service.close()
        self.assertFalse(output.exists())
        self.assertEqual(self.b.store.data['multimodal']['speech']['providerId'], '')
