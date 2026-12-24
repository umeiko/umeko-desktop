"""Stage 1 voice-cloning occupancy follows the worker lifecycle."""
import threading
import unittest

from PySide6.QtCore import QCoreApplication

from app.voice_cloning import VoiceCloning


class VoiceCloningOccupancyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.voice = VoiceCloning(None)
        self.token = threading.Event()
        self.voice._job = self.token
        self.voice._active_workers[self.token] = {
            'capability': 'speech-output',
            'asset_id': 'sovits-clone',
            'asset_ids': ('sovits-clone', 'tts-engine', 'tts-shared'),
            'account_id': 'local-tts',
            'model': 'umeko-local-tts',
        }

    def tearDown(self):
        self.voice.deleteLater()

    def test_capability_asset_and_account_are_occupied(self):
        self.assertEqual(self.voice.occupancy_reason('speech-output'), 'voice_cloning_running')
        self.assertEqual(self.voice.occupancy_reason(asset_id='tts-engine'), 'voice_cloning_running')
        self.assertTrue(self.voice.occupies(asset_id='local-tts'))
        self.assertFalse(self.voice.occupies('speech-qwen3'))

    def test_close_requests_cancel_without_releasing_worker(self):
        self.voice.close()
        self.assertTrue(self.token.is_set())
        self.assertTrue(self.voice.occupies('speech-output'))

    def test_worker_exit_releases_lock(self):
        self.voice._active_workers.pop(self.token)
        self.assertFalse(self.voice.occupies('speech-output'))


if __name__ == '__main__':
    unittest.main()
