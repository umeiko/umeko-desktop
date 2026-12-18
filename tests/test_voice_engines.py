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

from app.local_generation_assets import ManagedGeneration, ManagedProviderSecrets
from app.local_provider_deployment import LocalProviderDeployment
from app.multimodal_settings import QWEN_BASE, QWEN_CUSTOM, QWEN_TTS, QWEN_VOICES
from app.pet_speech_plugins import SpeechPlugins, audio_info
from app.voice_cloning import VoiceCloning, clone_command
from app.voice_input import wav_bytes_from_pcm16
from app.voice_models import voices_dir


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

    def test_remote_config_never_receives_pet_content(self):
        self.b.store.data['multimodal']['speech'].update(providerId='cloud', toolEnabled=True)
        self.b.store.data['providers'].append({'id': 'cloud', 'api': 'speech'})
        with self.assertRaises(ValueError):
            self.plugins.gen_voice('private reply', {'engine': 'umeko'}, threading.Event())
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

    def test_optional_assets_and_qwen_deployment(self):
        deploy = self.manager._deployment
        for key in ('sovits-clone', 'qwen3-tts-base'):
            self.assertTrue(deploy.optional({'id': key}))
        self.manager.prepare = Mock(return_value={'assets': [
            dict(id='qwen3-tts-engine', version='0.1.0', paths=dict(package='qwen.zip'))]})
        prepared = deploy.prepare('speech-qwen3', self.path)['deployment']
        self.manager.prepare.assert_called_once_with('speech-qwen3', self.path, publish=False)
        self.b.providerPlugins._record.return_value = dict(api='plugin',
            generationModels=[QWEN_CUSTOM, QWEN_BASE, 'unmanaged'], speechVoiceLists={QWEN_BASE: [{'id': 'clone_test'}]})
        self.b.saveMultimodalSettings = Mock(return_value=True)
        result = deploy.finish('account', prepared)
        self.assertEqual(result['voice'], 'vivian')
        self.assertEqual(result['registeredVoices'], list(QWEN_VOICES))
        saved = json.loads(self.b.providerPlugins.saveGenerationModels.call_args.args[2])
        self.assertEqual(saved['models'], [QWEN_CUSTOM, QWEN_BASE])
        self.assertEqual(saved['speechVoiceLists'][QWEN_BASE], [{'id':'clone_test'}])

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
