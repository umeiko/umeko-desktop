"""Offline voice contract, privacy boundary and local engine routing."""
import json
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from PySide6.QtCore import QCoreApplication, QObject

from app.pet_speech_plugins import SpeechPlugins, audio_info
from app.voice_input import wav_bytes_from_pcm16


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
        self.b.store.data['providers'].append({'id':'test', 'localCapability':'speech-output', 'api':'plugin', 'pluginId':'umeko-tts-provider'})
        self.b.store.data['multimodal']['speech'].update(providerId='test', toolEnabled=True,
            model='local-tts', voice='aiden', speed=1.)
        def generate(identifier, kind, model, text, settings):
            self.assertIs(current_request_cancelled(), token)
            self.assertEqual((identifier, kind, model, text, settings['voice']),
                             ('test', 'speech', 'local-tts', 'hello', 'aiden'))
            return [{'data': wav_bytes_from_pcm16(bytes(32000))}]
        self.b.providerPlugins.generate.side_effect = generate
        _, ms, _ = self.plugins.gen_voice('hello', {'engine': 'umeko'}, token)
        self.assertEqual(ms, 1000)
