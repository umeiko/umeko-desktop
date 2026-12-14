"""Load the bundled Bibibobo synthesizer and play one PCM buffer per reply."""

import ctypes
import os
import sys
from bisect import bisect_right
from functools import lru_cache
from pathlib import Path
import threading

from PySide6.QtCore import QBuffer, QElapsedTimer, QIODevice, QObject

from . import native_diagnostics


LIBRARY_NAME = ('umeko_pet_speech.dll' if sys.platform == 'win32' else
                'libumeko_pet_speech.dylib' if sys.platform == 'darwin' else 'libumeko_pet_speech.so')
VOICES = {'fish': 0, 'lumo': 1}
ENCODINGS = {'Int16': (0, 2), 'Int32': (1, 4), 'Float': (2, 4), 'UInt8': (3, 1)}
_FALLBACK_LOCK = threading.Lock()
_RUNTIME_DISABLED = False
_LOADED_PATH = ''


class _Cue(ctypes.Structure):
    _fields_ = [('utf16_start', ctypes.c_uint32), ('frame', ctypes.c_uint32)]


class _SpeechView(ctypes.Structure):
    _fields_ = [('handle', ctypes.c_void_p), ('audio', ctypes.c_void_p),
                ('audio_len', ctypes.c_size_t), ('cues', ctypes.POINTER(_Cue)),
                ('cue_count', ctypes.c_size_t)]


def _library_path() -> Path:
    bundle = getattr(sys, '_MEIPASS', None)
    if bundle:
        directory = Path(bundle) / 'pet-speech'
    else:
        override = os.environ.get('UMEKO_PET_SPEECH_RUNTIME_DIR')
        directory = Path(override) if override else Path(__file__).resolve().parents[1] / 'build/pet-speech'
    return directory / LIBRARY_NAME


def _trip_runtime_fallback(reason: str, detail: str = '') -> None:
    global _RUNTIME_DISABLED
    with _FALLBACK_LOCK:
        _RUNTIME_DISABLED = True
        path = _LOADED_PATH or str(_library_path())
    _library.cache_clear()
    native_diagnostics.record_fallback(
        'pet-speech',
        stage='runtime',
        path=path,
        reason=reason,
        detail=detail,
    )


@lru_cache(maxsize=1)
def _library():
    global _LOADED_PATH
    if _RUNTIME_DISABLED:
        return None
    path = _library_path()
    if os.environ.get('UMEKO_DISABLE_PET_SPEECH') == '1':
        native_diagnostics.record_fallback(
            'pet-speech',
            stage='disabled',
            path=path,
            reason='Disabled by environment variable UMEKO_DISABLE_PET_SPEECH=1',
            increment_failures=False,
        )
        return None
    if not path.is_file():
        native_diagnostics.record_fallback(
            'pet-speech',
            stage='missing',
            path=path,
            reason='Native library not found',
            detail=f'Expected path: {path}',
            increment_failures=False,
        )
        return None
    resolved = path.resolve()
    try:
        library = ctypes.CDLL(str(resolved))
    except OSError as exc:
        native_diagnostics.record_fallback(
            'pet-speech',
            stage='load',
            path=resolved,
            reason=f'{type(exc).__name__}: {exc}',
            detail=f'Failed to load shared library from {resolved}',
        )
        return None
    try:
        library.umeko_pet_speech_render.argtypes = [
            ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_uint32,
            ctypes.c_int32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32,
            ctypes.POINTER(_SpeechView),
        ]
        library.umeko_pet_speech_render.restype = ctypes.c_bool
        library.umeko_pet_speech_free.argtypes = [ctypes.c_void_p]
        library.umeko_pet_speech_free.restype = None
    except AttributeError as exc:
        native_diagnostics.record_fallback(
            'pet-speech',
            stage='symbol',
            path=resolved,
            reason=f'Missing FFI symbol: {exc}',
            detail='Library ABI does not match expected pet-speech exports',
        )
        return None
    _LOADED_PATH = str(resolved)
    native_diagnostics.record_ok('pet-speech', path=resolved, detail='Loaded')
    return library


def available() -> bool:
    return _library() is not None


def reset_cache() -> None:
    global _RUNTIME_DISABLED, _LOADED_PATH
    with _FALLBACK_LOCK:
        _RUNTIME_DISABLED = False
        _LOADED_PATH = ''
    _library.cache_clear()
    native_diagnostics.reset('pet-speech')


def _render(text, voice, interval_ms, pitch, rate, channels, encoding):
    library = _library()
    if library is None:
        return b'', ()
    try:
        source = text.encode('utf-8')
    except UnicodeEncodeError:
        return b'', ()
    view = _SpeechView()
    try:
        ok = library.umeko_pet_speech_render(
            source, len(source), VOICES[voice], interval_ms, pitch,
            rate, channels, encoding, ctypes.byref(view),
        )
    except (OSError, ValueError, TypeError, KeyError, ctypes.ArgumentError) as exc:
        _trip_runtime_fallback(f'render: {type(exc).__name__}: {exc}', f'text_len={len(text)}')
        return b'', ()
    if not ok:
        return b'', ()
    try:
        return (ctypes.string_at(view.audio, view.audio_len),
                tuple((cue.utf16_start, cue.frame) for cue in view.cues[:view.cue_count]))
    except (OSError, ValueError) as exc:
        _trip_runtime_fallback(f'render: {type(exc).__name__}: {exc}', f'text_len={len(text)}')
        return b'', ()
    finally:
        if view.handle:
            try:
                library.umeko_pet_speech_free(view.handle)
            except OSError:
                pass


def _reveal_times(boundaries, cues, rate, interval_ms):
    reveal = []
    last_index, last_ms = -1, 0
    for start, frame in cues:
        index = bisect_right(boundaries, start)
        if index <= last_index or index >= len(boundaries):
            continue
        # ASCII words and silent graphemes still reveal individually between spoken tokens.
        milliseconds = round(frame * 1000 / rate)
        gap = index - last_index
        reveal.extend(round(last_ms + (milliseconds - last_ms) * step / gap)
                      for step in range(1, gap + 1))
        last_index, last_ms = index, milliseconds
    if reveal:
        reveal.extend(last_ms + min(interval_ms, 35) * step
                      for step in range(1, len(boundaries) - last_index))
    return reveal


class PetVoice(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self._sink = None
        self._buffer = None
        self._format = None
        self._clock = QElapsedTimer()
        self._text = ''
        self._reading_ms = 0

    def _open(self):
        try:
            from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
        except (ImportError, OSError):
            return
        output = QMediaDevices.defaultAudioOutput()
        if output.isNull():
            return
        fmt = output.preferredFormat()
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not output.isFormatSupported(fmt):
            fmt = output.preferredFormat()
        encoding = ENCODINGS.get(fmt.sampleFormat().name)
        if encoding is None:
            return
        self._format = fmt.sampleRate(), fmt.channelCount(), encoding
        self._sink = QAudioSink(output, fmt, self)
        self._sink.setBufferSize(fmt.bytesForDuration(75_000))

    def play(self, text, boundaries, voice, pitch, interval_ms):
        self.stop()
        if _library() is None:
            return []
        if self._sink is None:
            self._open()
        if self._sink is None:
            return []
        rate, channels, (encoding, sample_bytes) = self._format
        audio, cues = _render(text, voice, interval_ms, pitch, rate, channels, encoding)
        timeline = _reveal_times(boundaries, cues, rate, interval_ms)
        if not timeline:
            return []
        self._buffer = QBuffer(self)
        self._buffer.setData(audio)
        self._buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self._text = text
        self._reading_ms = max(timeline[-1] + 900, round(len(audio) * 1000 / (rate * channels * sample_bytes)))
        self._sink.start(self._buffer)
        self._clock.start()
        return timeline

    def elapsed(self):
        return self._clock.elapsed() if self._clock.isValid() else 0

    def reading_ms(self, text):
        return self._reading_ms if self._text == text else 0

    def stop(self):
        self._text = ''
        self._reading_ms = 0
        if self._buffer is not None:
            self._sink.reset()
            self._buffer.close()
            self._buffer.deleteLater()
            self._buffer = None
