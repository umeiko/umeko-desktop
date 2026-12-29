"""Muted PetVoice playback uses a virtual clock and never opens OS audio."""

import os
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer

from app.pet_voice import PetVoice


class PetVoiceClockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def wait_for_finished(self, voice):
        loop = QEventLoop()
        voice.finished.connect(loop.quit)
        QTimer.singleShot(1000, loop.quit)
        loop.exec()

    def test_mute_pcm_emits_lifecycle_and_uses_no_sink(self):
        with patch.dict(os.environ, {'UMEKO_PET_TEST_MUTE': '1'}):
            voice = PetVoice(None)
            self.addCleanup(voice.close)
            started, finished = [], []
            voice.started.connect(lambda text, duration: started.append((text, duration)))
            voice.finished.connect(lambda: finished.append(True))
            identifiers = []
            voice.utteranceStarted.connect(lambda identifier, payload: identifiers.append((identifier, payload)))
            self.assertTrue(voice.play_pcm('hello', b'\x00\x00' * 32, 30, [0.2, 0.8]))
            self.assertIsNone(voice._sink)
            self.assertEqual(started, [('hello', 30)])
            self.assertEqual(identifiers[0][0], 1)
            self.assertEqual(identifiers[0][1]['durationMs'], 30)
            self.assertTrue(voice.is_busy())
            self.wait_for_finished(voice)
            self.assertEqual(finished, [True])
            self.assertFalse(voice.is_busy())
            self.assertEqual(voice.utterance_id, 1)

    def test_abort_has_monotonic_identity_and_no_stale_timer_finish(self):
        with patch.dict(os.environ, {'UMEKO_PET_TEST_MUTE': '1'}):
            voice = PetVoice(None)
            self.addCleanup(voice.close)
            ended, aborted = [], []
            voice.utteranceFinished.connect(ended.append)
            voice.utteranceAborted.connect(aborted.append)
            self.assertTrue(voice.play_pcm('first', b'\x01\x00' * 16, 300, []))
            first = voice.utterance_id
            voice.stop()
            self.assertEqual(aborted, [first])
            self.assertFalse(voice.is_busy())
            self.assertTrue(voice.play_pcm('second', b'\x01\x00' * 16, 20, []))
            self.assertEqual(voice.utterance_id, first + 1)
            self.wait_for_finished(voice)
            self.assertEqual(ended, [first + 1])
            self.assertEqual(aborted, [first])

    def test_mute_open_sets_decoder_format_without_querying_output(self):
        with patch.dict(os.environ, {'UMEKO_PET_TEST_MUTE': '1'}):
            voice = PetVoice(None)
            self.addCleanup(voice.close)
            voice._open()
            self.assertIsNone(voice._sink)
            self.assertEqual(voice.target_format(), (48000, 1, (0, 2)))


if __name__ == '__main__':
    unittest.main()
