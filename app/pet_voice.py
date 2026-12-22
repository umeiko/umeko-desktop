"""Load the bundled Bibibobo synthesizer and play one PCM buffer per reply."""

from concurrent.futures import ThreadPoolExecutor
import ctypes
import math
import os
import struct
import sys
from bisect import bisect_left, bisect_right
from functools import lru_cache
import io
from pathlib import Path
import threading
import wave

from PySide6.QtCore import QBuffer, QElapsedTimer, QIODevice, QObject, QTimer, QUrl, Signal, Slot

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


class _PreparedAudioView(ctypes.Structure):
    _fields_ = [('handle', ctypes.c_void_p), ('audio', ctypes.c_void_p),
                ('audio_len', ctypes.c_size_t), ('envelope', ctypes.POINTER(ctypes.c_float)),
                ('envelope_len', ctypes.c_size_t), ('duration_ms', ctypes.c_uint32)]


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
        prepare_tts = getattr(library, 'umeko_pet_speech_prepare_tts', None)
        free_prepared = getattr(library, 'umeko_pet_speech_free_prepared', None)
        if prepare_tts is not None and free_prepared is not None:
            prepare_tts.argtypes = [
                ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_uint32,
                ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(_PreparedAudioView),
            ]
            prepare_tts.restype = ctypes.c_bool
            free_prepared.argtypes = [ctypes.c_void_p]
            free_prepared.restype = None
        align_timeline = getattr(library, 'umeko_pet_speech_align_timeline', None)
        if align_timeline is not None:
            align_timeline.argtypes = [
                ctypes.POINTER(ctypes.c_float), ctypes.c_size_t, ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_float), ctypes.c_size_t, ctypes.c_uint32,
                ctypes.POINTER(ctypes.c_uint32),
            ]
            align_timeline.restype = ctypes.c_bool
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


def _trim_pcm_silence(pcm: bytes, rate: int, channels: int, encoding: int, sample_bytes: int) -> bytes:
    """Trim excess leading/trailing dead silence from neural TTS PCM to eliminate startup lag."""
    if not pcm or rate <= 0 or channels <= 0 or encoding not in (0, 2):
        return pcm
    frame_bytes = channels * sample_bytes
    total_frames = len(pcm) // frame_bytes
    hop_frames = max(1, round(rate * 0.010))  # 10ms analysis windows
    if total_frames < hop_frames * 6:
        return pcm
    mv = memoryview(pcm)
    step = max(1, hop_frames // 24)
    rms_list = []
    for start in range(0, total_frames, hop_frames):
        end = min(total_frames, start + hop_frames)
        acc = 0.0
        cnt = 0
        for f in range(start, end, step):
            off = f * frame_bytes
            v = (struct.unpack_from('<h', mv, off)[0] / 32768.0 if encoding == 0
                 else struct.unpack_from('<f', mv, off)[0])
            acc += v * v
            cnt += 1
        rms_list.append(math.sqrt(acc / max(1, cnt)))
    peak = max(rms_list) if rms_list else 0.0
    if peak < 1e-3:
        return pcm
    lead_thresh = max(0.015, peak * 0.06)
    trail_thresh = max(0.010, peak * 0.04)
    first_voiced = next((i for i, v in enumerate(rms_list) if v >= lead_thresh), None)
    if first_voiced is None:
        return pcm
    last_voiced = next((i for i in range(len(rms_list) - 1, -1, -1) if rms_list[i] >= trail_thresh), first_voiced)
    # Keep a crisp 20ms lead-in and 120ms natural decay tail.
    start_frame = max(0, (first_voiced - 2) * hop_frames)
    end_frame = min(total_frames, (last_voiced + 13) * hop_frames)
    if end_frame <= start_frame + hop_frames * 3:
        return pcm
    if start_frame == 0 and end_frame == total_frames:
        return pcm
    trimmed = bytearray(pcm[start_frame * frame_bytes:end_frame * frame_bytes])
    # Apply a 5ms micro fade-in if leading audio was trimmed to guarantee zero click.
    if start_frame > 0:
        fade_frames = min(max(1, round(rate * 0.005)), len(trimmed) // frame_bytes)
        for f in range(fade_frames):
            gain = f / fade_frames
            for c in range(channels):
                off = (f * channels + c) * sample_bytes
                if encoding == 0:
                    val = int(round(struct.unpack_from('<h', trimmed, off)[0] * gain))
                    struct.pack_into('<h', trimmed, off, max(-32768, min(32767, val)))
                else:
                    val = struct.unpack_from('<f', trimmed, off)[0] * gain
                    struct.pack_into('<f', trimmed, off, val)
    return bytes(trimmed)


def _decode_wav_python(wav_bytes: bytes, target_rate: int, target_channels: int, target_encoding: int) -> bytes:
    """Pure-Python PCM16 WAV fallback converter when native pet-speech decoder is unavailable."""
    if target_encoding not in (0, 2):
        return b''
    try:
        with wave.open(io.BytesIO(wav_bytes)) as f:
            src_rate = f.getframerate()
            src_channels = f.getnchannels()
            if f.getsampwidth() != 2 or src_channels not in (1, 2) or src_rate <= 0:
                return b''
            raw = f.readframes(f.getnframes())
    except (wave.Error, EOFError):
        return b''
    src_frames = len(raw) // (src_channels * 2)
    if src_frames <= 0:
        return b''
    samples = struct.unpack(f'<{src_frames * src_channels}h', raw)
    if src_channels == 2:
        mono = [(samples[i] + samples[i + 1]) * 0.5 for i in range(0, len(samples), 2)]
    else:
        mono = list(samples)
    if src_rate != target_rate:
        out_frames = max(1, round(src_frames * target_rate / src_rate))
        ratio = (src_frames - 1) / max(1, out_frames - 1) if out_frames > 1 else 0.0
        resampled = []
        for i in range(out_frames):
            pos = i * ratio
            idx = int(pos)
            frac = pos - idx
            a = mono[idx]
            b = mono[idx + 1] if idx + 1 < src_frames else a
            resampled.append(a + (b - a) * frac)
        mono = resampled
    if target_encoding == 0:
        if target_channels == 1:
            return struct.pack(f'<{len(mono)}h', *(max(-32768, min(32767, int(round(v)))) for v in mono))
        interleaved = []
        for v in mono:
            iv = max(-32768, min(32767, int(round(v))))
            interleaved.extend((iv,) * target_channels)
        return struct.pack(f'<{len(interleaved)}h', *interleaved)
    scale = 1.0 / 32768.0
    if target_channels == 1:
        return struct.pack(f'<{len(mono)}f', *(v * scale for v in mono))
    interleaved_f = []
    for v in mono:
        fv = v * scale
        interleaved_f.extend((fv,) * target_channels)
    return struct.pack(f'<{len(interleaved_f)}f', *interleaved_f)


def _prepare_wav_for_sink_native(wav_bytes: bytes, target_format: tuple, hop_ms: int = 33):
    """Single-pass Rust DSP: decode WAV/Opus, resample, trim silence, and compute RMS envelope."""
    library = _library()
    if library is None or not wav_bytes:
        return None
    prepare_fn = getattr(library, 'umeko_pet_speech_prepare_tts', None)
    free_fn = getattr(library, 'umeko_pet_speech_free_prepared', None)
    if prepare_fn is None or free_fn is None:
        return None
    rate, channels, (encoding, _sample_bytes) = target_format
    view = _PreparedAudioView()
    try:
        ok = prepare_fn(wav_bytes, len(wav_bytes), rate, channels, encoding, hop_ms, ctypes.byref(view))
    except (OSError, ValueError, TypeError, ctypes.ArgumentError) as exc:
        _trip_runtime_fallback(f'prepare_tts: {type(exc).__name__}: {exc}', f'bytes={len(wav_bytes)}')
        return None
    if not ok:
        return None
    try:
        if not view.audio or not view.audio_len or view.duration_ms == 0:
            return None
        pcm = ctypes.string_at(view.audio, view.audio_len)
        envelope = ([float(view.envelope[i]) for i in range(view.envelope_len)]
                    if view.envelope and view.envelope_len else [])
        return pcm, int(view.duration_ms), envelope
    except (OSError, ValueError, MemoryError) as exc:
        _trip_runtime_fallback(f'prepare_tts_read: {type(exc).__name__}: {exc}', f'bytes={len(wav_bytes)}')
        return None
    finally:
        if view.handle:
            try:
                free_fn(view.handle)
            except (OSError, ValueError, ctypes.ArgumentError) as exc:
                _trip_runtime_fallback(f'free_prepared: {type(exc).__name__}: {exc}')


def _prepare_wav_for_sink_python(wav_bytes: bytes, target_format: tuple, hop_ms: int = 33):
    """Pure-Python fallback for WAV decode, resampling, silence trimming, and RMS envelope."""
    rate, channels, (encoding, sample_bytes) = target_format
    pcm = _decode_wav_python(wav_bytes, rate, channels, encoding)
    if not pcm and decoder_available():
        pcm = decode_audio(wav_bytes, rate, channels, encoding)
    if not pcm:
        return b'', 0, []
    pcm = _trim_pcm_silence(pcm, rate, channels, encoding, sample_bytes)
    frame_bytes = max(1, channels * sample_bytes)
    duration_ms = max(1, round((len(pcm) // frame_bytes) * 1000 / rate))
    envelope = _build_envelope(pcm, rate, channels, encoding, sample_bytes, hop_ms)
    return pcm, duration_ms, envelope


def prepare_wav_for_sink(wav_bytes: bytes, target_format: tuple | None, hop_ms: int = 33):
    """Convert WAV to trimmed device PCM + exact duration + RMS envelope (Rust fast path with Python fallback)."""
    if not target_format or not wav_bytes:
        return b'', 0, []
    native = _prepare_wav_for_sink_native(wav_bytes, target_format, hop_ms)
    if native is not None:
        return native
    return _prepare_wav_for_sink_python(wav_bytes, target_format, hop_ms)


def _align_timeline_native(weights: list[float], duration_ms: int,
                           envelope: list[float], hop_ms: int = 33) -> list[int] | None:
    library = _library()
    if library is None or not weights or duration_ms <= 0:
        return None
    align_fn = getattr(library, 'umeko_pet_speech_align_timeline', None)
    if align_fn is None:
        return None
    n = len(weights)
    m = len(envelope)
    w_arr = (ctypes.c_float * n)(*weights)
    e_arr = (ctypes.c_float * m)(*envelope) if m > 0 else None
    out_arr = (ctypes.c_uint32 * n)()
    try:
        ok = align_fn(w_arr, n, int(duration_ms), e_arr, m, int(hop_ms), out_arr)
    except (OSError, ValueError, TypeError, ctypes.ArgumentError) as exc:
        _trip_runtime_fallback(f'align_timeline: {type(exc).__name__}: {exc}', f'n={n}')
        return None
    if not ok:
        return None
    return [int(out_arr[i]) for i in range(n)]


def _envelope_reveal_times_python(weights: list[float], duration_ms: int,
                                  envelope: list[float], hop_ms: int = 33) -> list[int]:
    n = len(weights)
    if n == 0 or duration_ms <= 0:
        return []
    total_w = sum(weights) or float(n)

    # Locate voiced span in the envelope so text starts on first audible syllable and pauses on breaths.
    start_idx = 0
    end_idx = len(envelope) - 1
    if envelope:
        first = next((i for i, v in enumerate(envelope) if v >= 0.08), 0)
        last = next((i for i in range(len(envelope) - 1, -1, -1) if envelope[i] >= 0.06), len(envelope) - 1)
        # Never delay start past 30% of clip duration in case of soft onset.
        start_idx = min(first, len(envelope) // 3)
        end_idx = max(start_idx, last)

    speech_start_ms = start_idx * hop_ms
    speech_end_ms = min(duration_ms, (end_idx + 1) * hop_ms) if envelope else duration_ms
    if speech_end_ms <= speech_start_ms + 40:
        speech_start_ms = 0
        speech_end_ms = duration_ms

    # Build cumulative voiced-energy curve across [start_idx .. end_idx].
    if envelope and end_idx > start_idx:
        cum = [0.0]
        for idx in range(start_idx, end_idx + 1):
            amp = envelope[idx]
            # Active speech advances subtitles at full rate; silent pauses slow down cleanly.
            energy = 1.0 if amp >= 0.07 else 0.06
            cum.append(cum[-1] + energy)
        total_e = cum[-1] or 1.0
        timeline = []
        acc = 0.0
        for w in weights:
            # Reveal each character as its syllable begins (first char right at speech_start_ms).
            target_e = (acc / total_w) * total_e
            acc += w
            pos = bisect_left(cum, target_e)
            if pos <= 0:
                ms = speech_start_ms
            elif pos >= len(cum) - 1:
                ms = speech_end_ms
            else:
                e0, e1 = cum[pos - 1], cum[pos]
                frac = (target_e - e0) / max(1e-6, e1 - e0)
                ms = round(speech_start_ms + ((pos - 1) + frac) * hop_ms)
            ms = max(timeline[-1] if timeline else 0, min(speech_end_ms, ms))
            timeline.append(ms)
        return timeline

    # Fallback when envelope is empty: punctuation-weighted linear spread across duration_ms.
    span = max(1, speech_end_ms - speech_start_ms)
    timeline = []
    acc = 0.0
    for w in weights:
        ms = round(speech_start_ms + (acc / total_w) * span)
        acc += w
        timeline.append(max(timeline[-1] if timeline else 0, min(duration_ms, ms)))
    return timeline


def envelope_reveal_times(text: str, boundaries: list[int], duration_ms: int,
                          envelope: list[float], hop_ms: int = 33) -> list[int]:
    """Map grapheme reveal times onto voiced segments (Rust fast path with Python fallback)."""
    n = len(boundaries)
    if n == 0 or duration_ms <= 0:
        return []
    weights = []
    prev = 0
    for end in boundaries:
        grapheme = text[prev:end]
        prev = end
        ch = grapheme[0] if grapheme else ''
        if not grapheme.strip():
            w = 0.15
        elif ch in ',，、;；:：':
            w = 0.55
        elif ch in '.!?。！？…~～':
            w = 0.35
        elif ch.isascii() and ch.isalnum():
            w = 0.45
        else:
            w = 1.0
        weights.append(w)
    native = _align_timeline_native(weights, duration_ms, envelope, hop_ms)
    if native is not None:
        return native
    return _envelope_reveal_times_python(weights, duration_ms, envelope, hop_ms)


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
    finished = Signal()
    decoded = Signal(int, object)
    # These signals carry the stable identity used by the hosted companion.
    # The legacy started/finished/aborted signals above remain unchanged for QML
    # and existing built-in pet integrations.
    utteranceStarted = Signal(int, object)
    utteranceFinished = Signal(int)
    utteranceAborted = Signal(int)

    def __init__(self, parent):
        super().__init__(parent)
        self._player = self._wav = self._output = None
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='pet-voice-decode')
        self._generation = 0
        self._pending = None
        self.decoded.connect(self._start_clip)
        self._sink = None
        self._device_sink = None
        self._audio_state_enum = None
        self._volume = 0.7
        self._buffer = None
        self._format = None
        self._clock = QElapsedTimer()
        self._playing_active = False
        self._text = ''
        self._reading_ms = 0
        self._envelope: list[float] = []
        self._envelope_hop_ms = 33
        self._item_id = ''
        self.source = 'tts'
        self._utterance_id = 0
        self._virtual_timer = QTimer(self, singleShot=True)
        self._virtual_timer.timeout.connect(self._on_virtual_finished)

    @staticmethod
    def _test_mute() -> bool:
        """Return the process-wide test mute switch without touching audio hardware."""
        return os.environ.get('UMEKO_PET_TEST_MUTE') == '1'

    def _virtual_output(self) -> bool:
        """Use the silent clock unless a test explicitly supplied a sink double.

        A few legacy fixture tests inject ``_sink = Mock()`` to observe the
        normal QAudio scheduling path. That object is not an OS output device,
        so honoring it preserves those assertions while production mute mode
        still never creates or queries a real sink.
        """
        return self._test_mute() and (self._sink is None or self._sink is self._device_sink)

    @property
    def utterance_id(self):
        return self._utterance_id

    @property
    def item_id(self):
        return self._item_id

    @property
    def envelope(self):
        return tuple(self._envelope)

    @property
    def hop_ms(self):
        return self._envelope_hop_ms

    @property
    def duration_ms(self):
        return self._reading_ms

    @property
    def elapsed_ms(self):
        return self.elapsed()

    def current_presentation(self):
        """Return a serialisable snapshot for an external presentation track."""
        return {
            'utteranceId': self._utterance_id,
            'itemId': self._item_id,
            'text': self._text,
            'durationMs': self._reading_ms,
            'positionMs': self.elapsed(),
            'envelope': list(self._envelope),
            'hopMs': self._envelope_hop_ms,
            'active': bool(self._playing_active),
        }

    def _begin_utterance(self):
        self._utterance_id += 1
        payload = self.current_presentation()
        self.started.emit(self._text, self._reading_ms)
        self.utteranceStarted.emit(self._utterance_id, payload)

    def _finish_playback(self):
        if not self._playing_active:
            return
        self._playing_active = False
        self._virtual_timer.stop()
        identifier = self._utterance_id
        self.finished.emit()
        if identifier:
            self.utteranceFinished.emit(identifier)

    def _on_virtual_finished(self):
        self._finish_playback()

    def _open(self):
        if self._test_mute():
            # Importing the enum keeps old diagnostics/tests working. No output
            # device is queried and no QAudioSink is constructed on this path.
            try:
                from PySide6.QtMultimedia import QAudio
                self._audio_state_enum = QAudio.State
            except (ImportError, OSError):
                self._audio_state_enum = None
            self._format = (48000, 1, ENCODINGS['Int16'])
            return
        try:
            from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSink, QMediaDevices
        except (ImportError, OSError):
            return
        # Touch QAudio.State before connecting stateChanged so Shiboken registers QAudio::State.
        self._audio_state_enum = QAudio.State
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
        self._sink = self._device_sink = QAudioSink(output, fmt, self)
        self._sink.setBufferSize(fmt.bytesForDuration(75_000))
        self._sink.setVolume(self._volume)
        self._sink.stateChanged.connect(self._on_sink_state_changed)

    def target_format(self):
        if self._sink is None:
            self._open()
        return self._format

    @Slot()
    def _on_sink_state_changed(self):
        # PySide 6.10 cannot always marshal QAudio::State. Read it from the sink
        # so the next bubble need not wait for the caption timeout.
        if self._playing_active and self._buffer is not None and self._sink is not None:
            state_name = getattr(self._sink.state(), 'name', '')
            if state_name == 'StoppedState' or (state_name == 'IdleState' and self._buffer.atEnd()):
                self._finish_playback()

    def _on_media_status_changed(self, status):
        try:
            from PySide6.QtMultimedia import QMediaPlayer
        except (ImportError, OSError):
            return
        if status == QMediaPlayer.MediaStatus.EndOfMedia and self._playing_active and self._wav is not None:
            self._finish_playback()

    def set_volume(self, volume):
        self._volume = max(0.0, min(1.0, float(volume)))
        if self._sink is not None:
            self._sink.setVolume(self._volume)
        if self._output is not None:
            self._output.setVolume(self._volume)

    def is_busy(self):
        """Return whether decoding or playback would be interrupted by a new clip."""
        if self._pending is not None:
            return True
        if (self._playing_active and self._sink is not None and self._buffer is not None
                and self._clock.isValid() and self._clock.elapsed() >= 500):
            try:
                state_name = getattr(self._sink.state(), 'name', '')
                if state_name == 'StoppedState' or (state_name == 'IdleState' and self._buffer.atEnd()):
                    self._finish_playback()
            except Exception:
                pass
        return bool(self._playing_active)

    def gen_voice(self, content, options, boundaries):
        return self.play(content, boundaries, options['voice'], options['pitch'], options['intervalMs'])

    def play_pcm(self, text, pcm, duration_ms, envelope, hop_ms=33):
        """Play PCM, using a silent monotonic timer when test mute is enabled."""
        self.stop()
        if not pcm:
            return False
        if self._sink is None:
            self._open()
        if self._sink is None and not self._test_mute():
            return False
        self._text = text
        self._item_id = ''
        self._reading_ms = max(1, int(duration_ms))
        self._envelope = envelope or []
        self._envelope_hop_ms = hop_ms
        self._playing_active = True
        self._clock.start()
        if self._virtual_output():
            self._begin_utterance()
            self._virtual_timer.start(self._reading_ms)
            return True
        self._buffer = QBuffer(self)
        self._buffer.setData(pcm)
        self._buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self._sink.setVolume(self._volume)
        self._sink.start(self._buffer)
        self._begin_utterance()
        return True

    def play_wav(self, text, result, filename='reply.wav'):
        if self._test_mute():
            self.stop()
            self._wav, self._reading_ms, self._envelope = result
            self._envelope_hop_ms = 33
            self._item_id = ''
            self._text = text
            self._playing_active = True
            self._clock.start()
            self._begin_utterance()
            self._virtual_timer.start(max(1, int(self._reading_ms)))
            return True
        from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
        self.stop()
        if self._player is None:
            self._player = QMediaPlayer(self)
            self._output = QAudioOutput(self)
            self._player.setAudioOutput(self._output)
            self._player.mediaStatusChanged.connect(self._on_media_status_changed)
        # A Python-owned QIODevice can deadlock FFmpeg on setSourceDevice(None)
        # while a read is in flight. The worker prepares a private local file.
        self._wav, self._reading_ms, self._envelope = result
        self._envelope_hop_ms = 33
        self._item_id = ''
        self._playing_active = True
        self._output.setVolume(self._volume)
        self._player.setSource(QUrl.fromLocalFile(str(Path(self._wav.name) / filename)))
        self._text = text
        self._clock.start()
        self._player.play()
        self._begin_utterance()

    def play_clip(self, item, text, boundaries):
        self.stop()
        if not decoder_available():
            return None
        if self._sink is None:
            self._open()
        if self._sink is None and not self._test_mute():
            return None
        generation = self._generation
        rate, channels, (encoding, _) = self._format
        duration = round(item['duration_sec'] * 1000)
        self._text, self._reading_ms = text, duration
        self._item_id = str(item.get('id', item.get('itemId', '')) or '')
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
        if not audio:
            self.stop()
            return
        self._pending = None
        if self._virtual_output():
            self._playing_active = True
            self._clock.start()
            self._begin_utterance()
            self._virtual_timer.start(max(1, int(self._reading_ms)))
            return
        self._buffer = QBuffer(self)
        self._buffer.setData(audio)
        self._buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        self._playing_active = True
        self._sink.setVolume(self._volume)
        self._sink.start(self._buffer)
        self._clock.start()
        self._begin_utterance()

    def close(self):
        self.stop()
        self._executor.shutdown(wait=False, cancel_futures=True)

    def play(self, text, boundaries, voice, pitch, interval_ms):
        self.stop()
        if _library() is None:
            return []
        if self._sink is None:
            self._open()
        if self._sink is None and not self._test_mute():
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
        self.source = 'bibibobo'
        self._item_id = ''
        self._envelope = _build_envelope(audio, rate, channels, encoding, sample_bytes, self._envelope_hop_ms)
        self._reading_ms = max(timeline[-1] + 900, round(len(audio) * 1000 / (rate * channels * sample_bytes)))
        self._playing_active = True
        self._clock.start()
        if self._virtual_output():
            self._begin_utterance()
            self._virtual_timer.start(max(1, int(self._reading_ms)))
            return timeline
        self._sink.setVolume(self._volume)
        self._sink.start(self._buffer)
        self._begin_utterance()
        return timeline

    def elapsed(self):
        wall = self._clock.elapsed() if self._clock.isValid() else 0
        if self._virtual_output():
            return min(wall, self._reading_ms) if self._reading_ms else wall
        if self._sink is not None and self._buffer is not None:
            try:
                us = self._sink.processedUSecs()
            except Exception:
                us = 0
            if isinstance(us, int) and us > 0:
                return us // 1000
            # While the real hardware audio sink is priming (first ~220ms), hold at 0 so subtitles
            # and lip-sync begin on the exact millisecond audio reaches the speaker.
            if self._playing_active and wall < 220:
                return 0
        if self._player is not None and self._wav is not None:
            try:
                pos = self._player.position()
            except Exception:
                pos = 0
            if isinstance(pos, int) and pos > 0:
                return pos
            if self._playing_active and wall < 600:
                return 0
        return wall

    def amplitude(self) -> float:
        if not self._envelope or not self._clock.isValid():
            return 0.0
        pos = self.elapsed() / self._envelope_hop_ms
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
        self.source = 'tts'
        was_active = bool(self._playing_active or self._pending is not None)
        identifier = self._utterance_id if self._playing_active else 0
        self._playing_active = False
        self._virtual_timer.stop()
        if was_active:
            self.aborted.emit()
            if identifier:
                self.utteranceAborted.emit(identifier)
        self._generation += 1
        if self._pending is not None:
            self._pending.cancel()
            self._pending = None
        if self._wav is not None:
            if self._player is not None:
                self._player.stop()
                self._player.setSource(QUrl())
            cleanup = getattr(self._wav, 'cleanup', None)
            if cleanup is not None:
                cleanup()
            self._wav = None
        self._clock.invalidate()
        self._text = ''
        self._reading_ms = 0
        self._envelope = []
        if self._buffer is not None:
            if self._sink is not None:
                self._sink.reset()
            self._buffer.close()
            self._buffer.deleteLater()
            self._buffer = None
        self._item_id = ''
