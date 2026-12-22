import unittest
from app.pet_input import PetInputMask
from PySide6.QtCore import QUrl, QRectF


class PetShutdown(unittest.TestCase):
    def test_muted_wav_never_opens_output_and_close_aborts(self):
        from unittest.mock import Mock, patch
        from PySide6.QtCore import QCoreApplication
        from app.pet_voice import PetVoice
        app = QCoreApplication.instance() or QCoreApplication([])
        voice = PetVoice(None)
        aborted = []
        voice.utteranceAborted.connect(aborted.append)
        wav = Mock()
        with patch.dict('os.environ', UMEKO_PET_TEST_MUTE='1'), \
                patch('PySide6.QtMultimedia.QAudioSink', side_effect=AssertionError), \
                patch('PySide6.QtMultimedia.QMediaPlayer', side_effect=AssertionError), \
                patch('PySide6.QtMultimedia.QAudioOutput', side_effect=AssertionError):
            voice._open()
            voice.play_wav('test', (wav, 500, [0.2]))
            self.assertTrue(voice.is_busy())
            voice.close()
            self.assertFalse(voice.is_busy())
            self.assertEqual(aborted, [1])
            wav.cleanup.assert_called_once()

    def test_late_mask_calls_are_inert(self):
        mask = PetInputMask(None)
        calls = []
        mask.changed.connect(lambda: calls.append(True))
        mask.clear()
        mask.close()
        mask.clear()
        mask.close()
        rect = QRectF()
        with self.subTest('deferred update'):
            mask.update(None, QUrl.fromLocalFile('late.png'), rect, 0, rect, rect)
        with self.subTest('late shape'):
            self.assertIsNone(mask._shape('other.png'))
        self.assertEqual(calls, [True])

    def test_rejected_submission_can_be_retried(self):
        mask = PetInputMask(None)
        self.addCleanup(mask.close)
        mask._executor.shutdown()
        self.assertIsNone(mask._shape('late.png'))
        self.assertEqual(mask._path, '')
        self.assertIsNone(mask._pending)
