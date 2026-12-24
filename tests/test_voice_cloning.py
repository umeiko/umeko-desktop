"""Exercise the real clone worker and Qt completion without launching an engine."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, RLock
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from PySide6.QtCore import QCoreApplication, QObject, Qt
from app.voice_cloning import VoiceCloning


class CloneWorkerTests(unittest.TestCase):
    def setUp(self):
        self.app = QCoreApplication.instance() or QCoreApplication([])
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        host = self.host = QObject()
        host.store = SimpleNamespace(directory=Path(temp.name))
        host._models_busy = Mock(return_value=True)
        host.localCapabilities = SimpleNamespace(blocks_capability=lambda cap: cap == 'quick-ocr',
            _deployment=SimpleNamespace(account=lambda cap: {'id': 'tts', 'localCapability': cap}))
        host.providerPlugins = SimpleNamespace(lock=RLock(), _account_in_use=lambda _: False,
                                               local_activity=lambda _: '')
        self.voice = VoiceCloning(host)
        self.addCleanup(self.voice.close)
        self.voice.begin('speech-qwen3')
        self.voice._source = 'file:///sample.wav'

    def test_cancel_during_render_retains_occupancy_until_finally(self):
        started, release, exited = Event(), Event(), Event()
        voice = self.voice
        states = []
        voice.changed.connect(lambda: states.append(voice.occupies()))
        voice._workerExited.connect(lambda _: exited.set(), Qt.DirectConnection)

        def render(*args):
            started.set()
            release.wait(5)
            return b''

        with patch('app.voice_cloning.clone_command', return_value=[]), \
                patch('app.voice_cloning.render_preview', side_effect=render):
            voice.generate('Sample', 'zh', '', True)
            try:
                self.assertTrue(started.wait(2), voice.state['error'])
                voice.cancel()
                self.assertTrue(voice.occupies('speech-qwen3', 'qwen3-tts-base'))
                self.assertFalse(voice.occupies('speech-output'))
                self.assertTrue(voice.occupies(asset_id='tts'))
            finally:
                release.set()
            self.assertTrue(exited.wait(2))
        self.app.processEvents()
        self.assertFalse(voice.occupies())
        self.assertFalse(voice.state['busy'])
        self.assertIn(True, states)
        self.assertFalse(states[-1])
        self.host._models_busy.assert_not_called()

    def test_paused_account_prevents_launch(self):
        self.host.providerPlugins._account_in_use = lambda _: True
        self.host.providerPlugins.local_activity = lambda _: 'stopping'
        with patch('app.voice_cloning.clone_command', return_value=[]), \
                patch('app.voice_cloning.threading.Thread') as worker:
            self.voice.generate('Sample', 'zh', '', True)
            worker.assert_not_called()
        self.assertFalse(self.voice.occupies())
        self.assertEqual(self.voice.state['error'], '正在释放本地能力，请稍后操作。')
