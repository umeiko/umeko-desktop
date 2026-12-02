"""Regressions for capture teardown and PySide's microphone callbacks."""
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QObject, Qt, Signal
from PySide6.QtMultimedia import QtAudio

from app.voice_input import VoiceInput


class Controller(QObject):
    viewAboutToChange = Signal()
    changed = Signal()
    jobDone = Signal(str, dict)
    toast = Signal(str)

    def __init__(self):
        super().__init__()
        self.language = 'zh'
        self._view = object()
        self.store = SimpleNamespace(data={'multimodal': {'transcription': {'voiceInputEnabled': True}}})


class AudioSource(QObject):
    stateChanged = Signal(int)

    def state(self):
        return QtAudio.State.StoppedState

    def stop(self):
        self.stateChanged.emit(0)


class VoiceInputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.controller = Controller()
        self.voice = VoiceInput(self.controller)
        self.toasts = []
        self.controller.toast.connect(self.toasts.append)

    def tearDown(self):
        self.voice.cancel()

    def start_fixture(self, source=None):
        self.voice._source = source
        self.voice._stop = threading.Event()
        self.voice._record = self.controller._view
        self.voice._set_phase('recording')

    def test_permission_request_receives_a_bound_method_and_denial_resets(self):
        def request(permission, receiver, callback):
            self.assertIs(callback.__self__, receiver)
            callback(SimpleNamespace(status=lambda: Qt.PermissionStatus.Denied))

        app = SimpleNamespace(checkPermission=lambda _: Qt.PermissionStatus.Undetermined, requestPermission=request)
        with patch('app.voice_input.QApplication.instance', return_value=app), \
                patch('app.voice_input.selection', return_value=({'id': 'fixture'}, 'asr', {})):
            self.voice.toggle()

        self.assertEqual(self.voice.phase, 'idle')
        self.assertEqual(self.toasts, ['请在系统设置中允许 Umeko 使用麦克风'])

    def test_stop_with_no_audio_leaves_recording_before_stopping_audio(self):
        source = AudioSource()
        self.start_fixture(source)
        self.voice._audio_connections = [source.stateChanged.connect(self.voice._capture_state)]
        self.voice.toggle()
        self.assertEqual(self.voice.phase, 'idle')
        self.assertEqual(self.toasts, ['没有录到音频'])

    def test_native_stop_does_not_need_the_signal_argument(self):
        source = AudioSource()
        self.start_fixture(source)
        self.voice._audio_connections = [source.stateChanged.connect(self.voice._capture_state)]
        source.stateChanged.emit(0)
        self.assertEqual(self.voice.phase, 'idle')
        self.assertEqual(self.toasts, ['无法从麦克风录音'])

    def test_failed_teardown_does_not_leave_red_stop_state(self):
        source = AudioSource()
        self.start_fixture(source)
        with patch.object(source, 'stop', side_effect=TypeError('native state signal')):
            self.voice.toggle()
        self.assertEqual(self.voice.phase, 'idle')
        self.assertEqual(self.toasts, ['无法从麦克风录音'])

    def test_empty_transcript_clears_live_text_and_ignores_late_partials(self):
        self.start_fixture()
        stop = self.voice._stop
        self.voice._partial.emit(stop, 'preview')
        self.assertEqual(self.voice.liveText, 'preview')
        self.voice._finish(stop, '', '')
        self.voice._partial.emit(stop, 'late')
        self.assertEqual(self.voice.phase, 'idle')
        self.assertEqual(self.voice.liveText, '')
        self.assertEqual(self.toasts, ['未识别到语音'])
