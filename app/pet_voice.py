"""Load the bundled Bibibobo synthesizer and play one PCM buffer per reply."""

from concurrent.futures import ThreadPoolExecutor
import ctypes
import math
import os
import struct
import sys
from bisect import bisect_right
from functools import lru_cache
from pathlib import Path
import threading

from PySide6.QtCore import QBuffer, QElapsedTimer, QIODevice, QObject, QUrl, Signal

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
        decode = getattr(library, 'umeko_pet_speech_decode_audio', None)
        if decode is not None:
            decode.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_uint32,
                               ctypes.c_uint32, ctypes.POINTER(_SpeechView)]
            decode.restype = ctypes.c_bool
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


def _build_envelope(audio: bytes, rate: int, channels: int, encoding: int, sample_bytes: int, hop_ms: int = 33) -> list[float]:
    """Compute a lightweight 30Hz normalized RMS amplitude envelope [0..1] from rendered PCM audio."""
    frame_bytes = max(1, channels * sample_bytes)
    total_frames = len(audio) // frame_bytes
    if total_frames <= 0 or rate <= 0:
        return []
    hop_frames = max(1, round(rate * hop_ms / 1000.0))
    # Subsample up to 64 points per 33ms hop so even long replies take <0.2ms in pure Python
    step = max(1, hop_frames // 64)
    raw = []
    mv = memoryview(audio)
    for start in range(0, total_frames, hop_frames):
        end = min(total_frames, start + hop_frames)
        acc = 0.0
        cnt = 0
        for f in range(start, end, step):
            off = f * frame_bytes
            if encoding == 0:  # Int16
                v = struct.unpack_from('<h', mv, off)[0] / 32768.0
            elif encoding == 2:  # Float32
                v = struct.unpack_from('<f', mv, off)[0]
            elif encoding == 1:  # Int32
                v = struct.unpack_from('<i', mv, off)[0] / 2147483648.0
            else:  # UInt8
                v = (mv[off] - 128) / 128.0
            acc += v * v
            cnt += 1
        raw.append(math.sqrt(acc / max(1, cnt)))
    peak = max(raw) if raw else 0.0
    if peak < 1e-4:
        return [0.0] * len(raw)
    # Soft gamma curve boosts natural vowel openness while keeping pauses crisp
    inv = 1.0 / peak
    return [min(1.0, (v * inv) ** 0.65) for v in raw]


def decoder_available():
    return hasattr(_library(), 'umeko_pet_speech_decode_audio')


def decode_audio(data, rate=48000, channels=1, encoding=0):
    library = _library()
    decode = getattr(library, 'umeko_pet_speech_decode_audio', None)
    if decode is None:
        return b''
    view = _SpeechView()
    try:
        if not decode(data, len(data), rate, channels, encoding, ctypes.byref(view)):
            return b''
        if not view.audio or not view.audio_len:
            return b''
        return ctypes.string_at(view.audio, view.audio_len)
    except Exception as exc:
        _trip_runtime_fallback(f'decode: {type(exc).__name__}: {exc}', f'bytes={len(data)}')
        return b''
    finally:
        if view.handle:
            try:
                library.umeko_pet_speech_free(view.handle)
            except Exception as exc:
                _trip_runtime_fallback(f'free: {type(exc).__name__}: {exc}')


class PetVoice(QObject):
    aborted = Signal()
    started = Signal(str, int)
    decoded = Signal(int, object)

    def __init__(self, parent):
        super().__init__(parent)
        self._player = self._wav = self._output = None
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='pet-voice-decode')
        self._generation = 0
        self._pending = None
        self.decoded.connect(self._start_clip)
        self._sink = None
        self._volume = 0.7
        self._buffer = None
        self._format = None
        self._clock = QElapsedTimer()
        self._text = ''
        self._reading_ms = 0
        self._envelope: list[float] = []
        self._envelope_hop_ms = 33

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
        self._sink.setVolume(self._volume)

    def set_volume(self, volume):
        self._volume = max(0.0, min(1.0, float(volume)))
        if self._sink is not None:
            self._sink.setVolume(self._volume)
        if self._output is not None:
            self._output.setVolume(self._volume)

    def gen_voice(self, content, options, boundaries):
        return self.play(content, boundaries, options['voice'], options['pitch'], options['intervalMs'])

    def play_wav(self, text, result):
        from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
        self.stop()
        if self._player is None:
            self._player = QMediaPlayer(self)
            self._output = QAudioOutput(self)
            self._player.setAudioOutput(self._output)
        # A Python-owned QIODevice can deadlock FFmpeg on setSourceDevice(None)
        # while a read is in flight. The worker prepares a private local file.
        self._wav, self._reading_ms, self._envelope = result
        self._output.setVolume(self._volume)
        self._player.setSource(QUrl.fromLocalFile(str(Path(self._wav.name) / 'reply.wav')))
        self._text = text
        self._clock.start()
        self._player.play()

    def play_clip(self, item, text, boundaries):
        self.stop()
        if not decoder_available():
            return []
        if self._sink is None:
            self._open()
        if self._sink is None:
            return []
        generation = self._generation
        rate, channels, (encoding, _) = self._format
        duration = round(item['duration_sec'] * 1000)
        self._text, self._reading_ms = text, duration
        self._envelope = [frame['open'] for frame in item['envelope']]
        self._envelope_hop_ms = 1000 / 60

        def load():
            if generation != self._generation:
                return
            try:
                audio = decode_audio(item['path'].read_bytes(), rate, channels, encoding)
            except Exception:
                audio = b''
            try:
                self.decoded.emit(generation, audio)
            except RuntimeError:
                pass  # Pet closed while decoding.

        self._pending = self._executor.submit(load)
        return [round(i * duration / len(boundaries)) for i in range(len(boundaries))]

    def _start_clip(self, generation, audio):
        if generation != self._generation:
            return
        self._pending = None
        if not audio:
            self.stop()
            return
        self._buffer = QBuffer(self)
        self._buffer.setData(audio)
        self._buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self._sink.setVolume(self._volume)
        self._sink.start(self._buffer)
        self._clock.start()
        self.started.emit(self._text, self._reading_ms)

    def close(self):
        self.stop()
        self._executor.shutdown(wait=False, cancel_futures=True)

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
        self._envelope_hop_ms = 33
        self._text = text
        self._envelope = _build_envelope(audio, rate, channels, encoding, sample_bytes, self._envelope_hop_ms)
        self._reading_ms = max(timeline[-1] + 900, round(len(audio) * 1000 / (rate * channels * sample_bytes)))
        self._sink.setVolume(self._volume)
        self._sink.start(self._buffer)
        self._clock.start()
        return timeline

    def elapsed(self):
        return self._clock.elapsed() if self._clock.isValid() else 0

    def amplitude(self) -> float:
        if not self._envelope or not self._clock.isValid():
            return 0.0
        pos = self._clock.elapsed() / self._envelope_hop_ms
        idx = int(pos)
        if idx < 0 or idx >= len(self._envelope):
            return 0.0
        frac = pos - idx
        a = self._envelope[idx]
        b = self._envelope[idx + 1] if idx + 1 < len(self._envelope) else 0.0
        return a + (b - a) * frac

    def reading_ms(self, text):
        return self._reading_ms if self._text == text else 0

    def stop(self):
        if self._text or self._pending is not None:
            self.aborted.emit()
        self._generation += 1
        if self._pending is not None:
            self._pending.cancel()
            self._pending = None
        if self._wav is not None:
            self._player.stop()
            self._player.setSource(QUrl())
            self._wav.cleanup()
            self._wav = None
        self._clock.invalidate()
        self._text = ''
        self._reading_ms = 0
        self._envelope = []
        if self._buffer is not None:
            self._sink.reset()
            self._buffer.close()
            self._buffer.deleteLater()
            self._buffer = None
