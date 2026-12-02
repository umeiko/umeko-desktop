"""Capture the composer microphone and convert an utterance off the UI thread."""
from __future__ import annotations

import copy
import io
import math
import queue
import sys
import threading
import wave
from array import array
from pathlib import Path

from PySide6.QtCore import QObject, Property, QMicrophonePermission, QTimer, Qt, QUrl, Signal, Slot
from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices, QtAudio
from PySide6.QtWidgets import QApplication
from umeko_provider_sdk import request_scope

from . import haidass_assets
from .generation import selection
from .transcription import correct, recognize

MAX_SECONDS = 120


def pcm16_mono(data, sample_format, channels):
    formats = {
        QAudioFormat.SampleFormat.UInt8: ('B', lambda n: (n - 128) * 256),
        QAudioFormat.SampleFormat.Int16: ('h', int),
        QAudioFormat.SampleFormat.Int32: ('i', lambda n: n >> 16),
        QAudioFormat.SampleFormat.Float: ('f', lambda n: int(max(-1, min(1, n)) * 32767) if math.isfinite(n) else 0),
    }
    code, convert = formats[sample_format]
    if code == 'h' and channels == 1 and sys.byteorder == 'little':
        pcm = data[:len(data) - len(data) % 2]
    else:
        samples = array(code)
        frame_size = samples.itemsize * channels
        samples.frombytes(data[:len(data) - len(data) % frame_size])
        converted = array('h', (sum(convert(n) for n in samples[i:i + channels]) // channels
                                for i in range(0, len(samples), channels)))
        if sys.byteorder != 'little':
            converted.byteswap()
        pcm = converted.tobytes()
    return pcm


def wav_bytes(data, sample_format, channels, rate):
    pcm = pcm16_mono(data, sample_format, channels)
    if not pcm:
        return b''
    with io.BytesIO() as output:
        with wave.open(output, 'wb') as stream:
            stream.setparams((1, 2, rate, 0, 'NONE', 'not compressed'))
            stream.writeframes(pcm)
        return output.getvalue()


class VoiceInput(QObject):
    changed = Signal()
    liveTextChanged = Signal()
    recognized = Signal(str)
    _completed = Signal(object, str, str)
    _partial = Signal(object, str)
    _stream_completed = Signal(object, object)

    def __init__(self, controller):
        super().__init__(controller)
        self.controller = controller
        self._phase = 'idle'
        self._source = self._device = self._stop = self._selected = None
        self._permission_stop = self._stream = None
        self._record = None
        self._data = bytearray()
        self._audio_connections = []
        self._live_text = ''
        self._importing = False
        self._recording_limit = QTimer(self, singleShot=True, interval=MAX_SECONDS * 1000)
        self._recording_limit.timeout.connect(self._transcribe)
        self._completed.connect(self._finish)
        self._partial.connect(self._show_partial)
        self._stream_completed.connect(self._stream_finished)
        controller.viewAboutToChange.connect(self.cancel)
        controller.changed.connect(self._settings_changed)
        controller.jobDone.connect(self._asset_imported)

    @Property(str, notify=changed)
    def phase(self):
        return self._phase

    @Property(str, notify=liveTextChanged)
    def liveText(self):
        return self._live_text

    def _set_live_text(self, text):
        if self._live_text != text:
            self._live_text = text
            self.liveTextChanged.emit()

    @Slot(object, str)
    def _show_partial(self, stop, text):
        if self._stop is stop and self._phase in ('recording', 'transcribing'):
            self._set_live_text(text)

    @Property('QVariantMap', notify=changed)
    def assets(self):
        profile = self.controller.store.directory
        return {kind: haidass_assets.installed(profile, kind) for kind in ('engine', 'weights')} | {
            'importing': self._importing}

    def _say(self, zh, en):
        self.controller.toast.emit(zh if self.controller.language == 'zh' else en)

    def _set_phase(self, phase):
        if self._phase != phase:
            self._phase = phase
            self.changed.emit()

    def _settings_changed(self):
        if not self.controller.store.data['multimodal']['transcription']['voiceInputEnabled']:
            self.cancel()

    @Slot(str, str)
    def importAssets(self, kind, url):
        file = QUrl(url).toLocalFile()
        if self._importing or kind not in ('engine', 'weights') or not file:
            return
        self._importing = True
        self.changed.emit()
        profile = self.controller.store.directory
        self.controller._job('haidass-asr-assets', lambda: haidass_assets.install(profile, kind, Path(file)))

    def _asset_imported(self, name, result):
        if name != 'haidass-asr-assets':
            return
        self._importing = False
        self.changed.emit()
        if result['ok']:
            self._say('Haidass 资产已导入', 'Haidass assets imported')
        else:
            self.controller.toast.emit(str(result['value']))

    @Slot()
    def toggle(self):
        if self._phase == 'recording':
            self._transcribe()
            return
        if self._phase != 'idle':
            return
        store = self.controller.store
        if not store.data['multimodal']['transcription']['voiceInputEnabled']:
            return
        try:
            selected = selection(store.data, 'transcription')
        except ValueError:
            self._say('请先在语音转写设置中配置供应商和模型', 'Choose a transcription provider and model in Settings')
            return
        if selected[0].get('pluginId') == 'haidass-asr' and not all(
                haidass_assets.installed(store.directory, kind) for kind in ('engine', 'weights')):
            self._say('请先导入 Haidass 引擎和权重', 'Import the Haidass engine and weights first')
            return
        permission = QMicrophonePermission()
        app = QApplication.instance()
        status = app.checkPermission(permission)
        if status == Qt.PermissionStatus.Undetermined and self._permission_stop is not None:
            return
        self._selected = copy.deepcopy(selected)
        self._stop = threading.Event()
        self._record = self.controller._view
        self._set_phase('permission')
        if status == Qt.PermissionStatus.Undetermined:
            self._permission_stop = self._stop
            try:
                # PySide's overload with a QObject context requires a bound method.
                app.requestPermission(permission, self, self._permission_response)
            except (AttributeError, RuntimeError, TypeError):
                self._permission_stop = None
                self._permission(self._stop, Qt.PermissionStatus.Denied)
        else:
            self._permission(self._stop, status)

    def _permission_response(self, result):
        stop, self._permission_stop = self._permission_stop, None
        if stop is not None:
            self._permission(stop, result.status())

    def _permission(self, stop, status):
        if self._stop is not stop:
            return
        if status != Qt.PermissionStatus.Granted:
            self.cancel()
            self._say('请在系统设置中允许 Umeko 使用麦克风', 'Allow Umeko to use the microphone in system settings')
            return
        microphone = QMediaDevices.defaultAudioInput()
        if microphone.isNull():
            self.cancel()
            self._say('找不到可用麦克风', 'No microphone is available')
            return
        fmt = microphone.preferredFormat()
        preferred = QAudioFormat()
        for rate in (16000, fmt.sampleRate(), 48000, 44100):
            preferred.setSampleRate(rate)
            preferred.setChannelCount(1)
            preferred.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            if 8000 <= rate <= 48000 and microphone.isFormatSupported(preferred):
                fmt = preferred
                break
        if not 8000 <= fmt.sampleRate() <= 48000 or not 1 <= fmt.channelCount() <= 8 or not fmt.bytesPerFrame():
            self.cancel()
            self._say('麦克风音频格式不受支持', 'The microphone format is unsupported')
            return
        self._format = fmt
        self._limit = fmt.bytesForDuration(MAX_SECONDS * 1_000_000)
        self._data.clear()
        source = QAudioSource(microphone, fmt, self)
        self._source = source
        self._device = source.start()
        if self._device is None or source.error() != QtAudio.Error.NoError:
            self._capture_failed()
            return
        self._audio_connections = [
            source.stateChanged.connect(self._capture_state),
            self._device.readyRead.connect(self._drain),
        ]
        if self._selected[0].get('pluginId') == 'haidass-asr':
            self._start_stream()
        self._recording_limit.start()
        self._set_phase('recording')
        self._drain()

    @Slot()
    def _capture_state(self):
        # Qt 6.10's signal still names QAudio::State. Query the enum through
        # state() so PySide does not need to convert the signal argument.
        if self._source is not None and self._source.state() == QtAudio.State.StoppedState:
            self._capture_failed()

    def _capture_failed(self):
        self.cancel()
        self._say('无法从麦克风录音', 'Unable to record from the microphone')

    def _collect_audio(self):
        if self._device is not None:
            chunk = bytes(self._device.readAll())[:self._limit - len(self._data)]
            if chunk:
                self._data.extend(chunk)
                if self._stream is not None:
                    self._stream.put(chunk)

    @Slot()
    def _drain(self):
        if self._phase == 'recording':
            self._collect_audio()
            if len(self._data) >= self._limit:
                self._transcribe()

    def _stop_audio(self):
        source, self._source, self._device = self._source, None, None
        self._recording_limit.stop()
        for connection in self._audio_connections:
            QObject.disconnect(connection)
        self._audio_connections.clear()
        if source is not None:
            try:
                source.stop()
            finally:
                source.deleteLater()

    @Slot()
    def _transcribe(self):
        if self._phase != 'recording':
            return
        # Leave the red stop state before touching the native audio source.
        self._set_phase('transcribing')
        try:
            self._collect_audio()
            self._stop_audio()
        except (RuntimeError, TypeError):
            self._capture_failed()
            return
        if not self._data:
            self.cancel()
            self._say('没有录到音频', 'No audio was recorded')
            return
        if self._stream is not None:
            self._stream.put(None)
        else:
            self._finish_transcription()

    def _start_stream(self):
        frames = queue.SimpleQueue()
        self._stream = frames
        fmt = self._format
        sample_format, channels, rate = fmt.sampleFormat(), fmt.channelCount(), fmt.sampleRate()
        frame_size = fmt.bytesPerFrame()
        stop, selected = self._stop, self._selected
        plugins = self.controller.gateway.plugins
        finished = threading.Event()

        def pcm_frames():
            remainder = b''
            while not stop.is_set() and not finished.is_set():
                try:
                    raw = frames.get(timeout=.1)
                except queue.Empty:
                    continue
                if raw is None:
                    return
                raw = remainder + raw
                boundary = len(raw) - len(raw) % frame_size
                remainder = raw[boundary:]
                if boundary:
                    yield pcm16_mono(raw[:boundary], sample_format, channels)

        def stream():
            with request_scope(stop):
                try:
                    text = plugins.stream_transcription(
                        selected[0]['id'], selected[1], rate, pcm_frames(),
                        lambda text: self._partial.emit(stop, text),
                    )
                except (OSError, RuntimeError, ValueError):
                    text = None
                finally:
                    finished.set()
                if not stop.is_set():
                    self._stream_completed.emit(stop, text)

        threading.Thread(target=stream, daemon=True, name='umeko-live-transcription').start()

    @Slot(object, object)
    def _stream_finished(self, stop, text):
        if self._stop is not stop:
            return
        self._stream = None
        if self._phase == 'transcribing':
            self._finish_transcription(text)

    def _finish_transcription(self, live_result=None):
        data, self._data = self._data, bytearray()
        fmt = self._format
        sample_format, channels, rate = fmt.sampleFormat(), fmt.channelCount(), fmt.sampleRate()
        stop, selected = self._stop, self._selected
        gateway = self.controller.gateway

        def worker():
            with request_scope(stop):
                try:
                    text = live_result
                    if text is None:
                        audio = wav_bytes(data, sample_format, channels, rate)
                        text = recognize(gateway, audio, 'audio.wav', selected=selected) if audio and not stop.is_set() else ''
                    text = correct(gateway, selected[2], text)
                except (OSError, RuntimeError, ValueError) as error:
                    if not stop.is_set():
                        self._completed.emit(stop, '', str(error)[:250])
                else:
                    if not stop.is_set():
                        self._completed.emit(stop, text, '')

        threading.Thread(target=worker, daemon=True, name='umeko-voice-input').start()

    @Slot(object, str, str)
    def _finish(self, stop, text, error):
        if self._stop is not stop or self.controller._view is not self._record:
            return
        self.cancel()
        if error:
            self.controller.toast.emit(error)
        elif text:
            self.recognized.emit(text)
        else:
            self._say('未识别到语音', 'No speech was recognized')

    @Slot()
    def cancel(self):
        if self._stop is not None:
            self._stop.set()
        self._record = self._selected = self._stop = None
        self._stream = None
        try:
            self._stop_audio()
        except (RuntimeError, TypeError):
            pass
        finally:
            self._data.clear()
            self._set_live_text('')
            self._set_phase('idle')
