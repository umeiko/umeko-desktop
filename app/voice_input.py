"""Continuous microphone voice input with click-toggle and foreground Right-Alt hold."""
from __future__ import annotations

import array
import ctypes
import io
import math
from pathlib import Path
import queue
import sys
import threading
import time
import uuid
import wave

from PySide6.QtCore import QEvent, QObject, Property, Qt, QTimer, QUrl, Signal, Slot

from umeko_provider_sdk import request_scope
from . import haidass_assets
from .generation import GenerationCancelled
from .multimodal_settings import normalize as normalize_multimodal
from .transcription import transcribe, transcription_selection

TARGET_SAMPLE_RATE = 16_000
CHUNK_SAMPLES = 960  # 60 ms at 16 kHz
CHUNK_BYTES = CHUNK_SAMPLES * 2
VAD_SPEECH_RMS = 0.012
VAD_PAUSE_SECONDS = 0.90
HTTP_PARTIAL_INTERVAL = 1.50
HTTP_MAX_SEGMENT_SECONDS = 20.0
CORRECTION_TIMEOUT_SECONDS = 30.0
CORRECTION_SYSTEM_PROMPT = (
    "你是语音转写文本纠错助手。只修正语音识别产生的同音错别字、漏标点和中英文混排空格，"
    "严格保留说话人原意与语气，不要扩写、回答或解释，直接输出修正后的纯文本。"
)


def wav_bytes_from_pcm16(pcm16: bytes, sample_rate: int = TARGET_SAMPLE_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(pcm16)
    return buf.getvalue()


def pcm16_rms(pcm16: bytes) -> float:
    if len(pcm16) < 2:
        return 0.0
    samples = array.array("h")
    samples.frombytes(pcm16[: len(pcm16) - (len(pcm16) % 2)])
    if sys.byteorder == "big":
        samples.byteswap()
    if not samples:
        return 0.0
    mean_sq = sum(s * s for s in samples) / len(samples)
    return min(1.0, math.sqrt(mean_sq) / 32768.0)


def convert_audio_to_pcm16_16k(raw: bytes, sample_rate: int, channels: int, sample_format: str) -> bytes:
    """Convert raw PCM bytes from any common device format into 16 kHz mono signed 16-bit LE."""
    if not raw or sample_rate <= 0 or channels <= 0:
        return b""
    if sample_rate == TARGET_SAMPLE_RATE and channels == 1 and sample_format == "int16":
        usable = len(raw) - (len(raw) % 2)
        return bytes(raw[:usable])

    if sample_format == "int16":
        width = 2
        usable = len(raw) - (len(raw) % (width * channels))
        if usable <= 0:
            return b""
        arr = array.array("h")
        arr.frombytes(raw[:usable])
        if sys.byteorder == "big":
            arr.byteswap()
        floats = [v / 32768.0 for v in arr]
    elif sample_format == "float32":
        width = 4
        usable = len(raw) - (len(raw) % (width * channels))
        if usable <= 0:
            return b""
        arr = array.array("f")
        arr.frombytes(raw[:usable])
        if sys.byteorder == "big":
            arr.byteswap()
        floats = [max(-1.0, min(1.0, v)) if math.isfinite(v) else 0.0 for v in arr]
    elif sample_format == "int32":
        width = 4
        usable = len(raw) - (len(raw) % (width * channels))
        if usable <= 0:
            return b""
        arr = array.array("i")
        arr.frombytes(raw[:usable])
        if sys.byteorder == "big":
            arr.byteswap()
        floats = [v / 2147483648.0 for v in arr]
    elif sample_format == "uint8":
        usable = len(raw) - (len(raw) % channels)
        if usable <= 0:
            return b""
        floats = [(b - 128) / 128.0 for b in raw[:usable]]
    else:
        return b""

    if channels > 1:
        frames = len(floats) // channels
        mono = [
            sum(floats[i * channels + c] for c in range(channels)) / channels
            for i in range(frames)
        ]
    else:
        mono = floats

    if not mono:
        return b""

    if sample_rate != TARGET_SAMPLE_RATE:
        out_len = max(1, int(round(len(mono) * TARGET_SAMPLE_RATE / sample_rate)))
        ratio = sample_rate / TARGET_SAMPLE_RATE
        last = len(mono) - 1
        resampled = []
        for idx in range(out_len):
            pos = idx * ratio
            i0 = int(pos)
            if i0 >= last:
                resampled.append(mono[last])
            else:
                frac = pos - i0
                resampled.append(mono[i0] * (1.0 - frac) + mono[i0 + 1] * frac)
        mono = resampled

    out = array.array("h", (max(-32768, min(32767, int(round(v * 32767.0)))) for v in mono))
    if sys.byteorder == "big":
        out.byteswap()
    return out.tobytes()


def join_segments(committed: list[str], tail: str = "") -> str:
    parts = [p.strip() for p in committed if p and p.strip()]
    if tail and tail.strip():
        parts.append(tail.strip())
    if not parts:
        return ""
    result = parts[0]
    for seg in parts[1:]:
        if result[-1].isascii() and result[-1].isalnum() and seg[0].isascii() and seg[0].isalnum():
            result += " " + seg
        else:
            result += seg
    return result


class _QtMicCapture(QObject):
    """Lazy QtMultimedia microphone capture emitting 16 kHz mono Int16 PCM chunks."""

    def __init__(self, on_chunk, on_error, parent=None):
        super().__init__(parent)
        self._on_chunk = on_chunk
        self._on_error = on_error
        self._source = None
        self._io = None
        self._sample_rate = TARGET_SAMPLE_RATE
        self._channels = 1
        self._sample_format = "int16"
        self._pending = bytearray()

    def start(self):
        try:
            from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices
        except (ImportError, OSError) as exc:
            raise RuntimeError("当前环境缺少 QtMultimedia 音频采集组件") from exc

        device = QMediaDevices.defaultAudioInput()
        if device.isNull():
            raise RuntimeError("未检测到可用麦克风，请检查系统音频输入设备")

        fmt = QAudioFormat()
        fmt.setSampleRate(TARGET_SAMPLE_RATE)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not device.isFormatSupported(fmt):
            fmt = device.preferredFormat()

        fmt_map = {
            QAudioFormat.SampleFormat.Int16: "int16",
            QAudioFormat.SampleFormat.Int32: "int32",
            QAudioFormat.SampleFormat.Float: "float32",
            QAudioFormat.SampleFormat.UInt8: "uint8",
        }
        mapped = fmt_map.get(fmt.sampleFormat())
        if mapped is None:
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            mapped = "int16"

        self._sample_rate = max(8000, fmt.sampleRate())
        self._channels = max(1, fmt.channelCount())
        self._sample_format = mapped
        self._pending.clear()

        self._source = QAudioSource(device, fmt, self)
        self._io = self._source.start()
        if self._io is None:
            self._source.deleteLater()
            self._source = None
            raise RuntimeError("无法打开麦克风，请检查系统麦克风权限")
        self._io.readyRead.connect(self._read_ready)

    def _read_ready(self):
        if self._io is None:
            return
        raw = bytes(self._io.readAll().data())
        if not raw:
            return
        pcm16 = convert_audio_to_pcm16_16k(raw, self._sample_rate, self._channels, self._sample_format)
        if not pcm16:
            return
        self._pending.extend(pcm16)
        while len(self._pending) >= CHUNK_BYTES:
            chunk = bytes(self._pending[:CHUNK_BYTES])
            del self._pending[:CHUNK_BYTES]
            self._on_chunk(chunk)

    def stop(self):
        if self._io is not None:
            try:
                self._io.readyRead.disconnect(self._read_ready)
            except (RuntimeError, TypeError):
                pass
            if self._pending:
                chunk = bytes(self._pending)
                self._pending.clear()
                self._on_chunk(chunk)
            self._io = None
        if self._source is not None:
            try:
                self._source.stop()
            except RuntimeError:
                pass
            self._source.deleteLater()
            self._source = None


def is_right_alt_key(key: int, native_vk: int, native_scancode: int, platform_name: str | None = None) -> bool:
    """Platform-accurate detection of the Right Alt / Right Option key."""
    plat = platform_name or sys.platform
    if plat == "win32":
        if native_vk == 0xA5:  # VK_RMENU
            return True
        if key == int(Qt.Key.Key_AltGr):
            return True
        if native_vk == 0x12 or key == int(Qt.Key.Key_Alt):  # VK_MENU with extended bit
            if native_scancode in (0x138, 0xE038) or (native_scancode & 0x100) != 0:
                return True
        return False
    if plat == "darwin":
        return native_vk == 0x3D  # kVK_RightOption
    # Linux / X11 / Wayland
    if native_vk in (0xFFEA, 0xFE03):  # XK_Alt_R / XK_ISO_Level3_Shift
        return True
    if key == int(Qt.Key.Key_AltGr):
        return True
    if (key == int(Qt.Key.Key_Alt) or native_vk == 0) and native_scancode == 108:
        return True
    return False


def _windows_right_alt_down() -> bool:
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(0xA5) & 0x8000)
    except Exception:
        return False


class VoiceInputController(QObject):
    """Manages continuous microphone capture, ASR streaming/chunked transcription, and optional LLM correction."""

    stateChanged = Signal()
    levelChanged = Signal()
    textChanged = Signal()
    sessionStarted = Signal()
    liveTextUpdated = Signal(str)
    finalTextReady = Signal(str, str)
    correctedTextReady = Signal(str, str)
    sessionCancelled = Signal()

    # Internal thread-to-GUI marshaling signals
    _workerPartial = Signal(str, str)
    _workerFinal = Signal(str, str)
    _workerCorrected = Signal(str, str)
    _workerError = Signal(str, str)
    _workerStatus = Signal(str, str)

    def __init__(self, controller, *, capture_factory=None):
        super().__init__(controller)
        self.c = controller
        self._capture_factory = capture_factory or (lambda on_chunk, on_err: _QtMicCapture(on_chunk, on_err, self))
        self._listening = False
        self._processing = False
        self._mode = ""
        self._status = ""
        self._draft = ""
        self._error = ""
        self._level = 0.0
        self._capture = None
        self._session_id = ""
        self._audio_queue: queue.Queue[bytes | None] | None = None
        self._cancel_event: threading.Event | None = None
        self._worker_thread: threading.Thread | None = None
        self._closed = False
        self._importing = False

        self._workerPartial.connect(self._on_worker_partial)
        self._workerFinal.connect(self._on_worker_final)
        self._workerCorrected.connect(self._on_worker_corrected)
        self._workerError.connect(self._on_worker_error)
        self._workerStatus.connect(self._on_worker_status)
        self.c.changed.connect(self.settings_changed)
        self.c.viewAboutToChange.connect(self.cancel)
        self.c.jobDone.connect(self._asset_imported)

    def _transcription_settings(self):
        return normalize_multimodal(self.c.store.data.get("multimodal"))["transcription"]

    def _is_configured(self) -> bool:
        try:
            transcription_selection(self.c.store.data)
            return True
        except ValueError:
            return False

    @Property(bool, notify=stateChanged)
    def configured(self):
        return self._is_configured()

    @Property(bool, notify=stateChanged)
    def enabled(self):
        return bool(self._transcription_settings().get("voiceInputEnabled")) and self._is_configured()

    @Property(bool, notify=stateChanged)
    def listening(self):
        return self._listening

    @Property(bool, notify=stateChanged)
    def processing(self):
        return self._processing

    @Property(bool, notify=stateChanged)
    def active(self):
        return self._listening or self._processing

    @Property(str, notify=stateChanged)
    def mode(self):
        return self._mode

    @Property(str, notify=stateChanged)
    def statusText(self):
        return self._status

    @Property(str, notify=textChanged)
    def draftText(self):
        return self._draft

    @Property(str, notify=stateChanged)
    def errorMessage(self):
        return self._error

    @Property(float, notify=levelChanged)
    def audioLevel(self):
        return self._level

    @Property('QVariantMap', notify=stateChanged)
    def assets(self):
        profile = self.c.store.directory
        result = {kind: haidass_assets.installed(profile, kind) for kind in ('engine', 'weights')} | {
            'importing': self._importing}
        try:
            provider, _, _ = transcription_selection(self.c.store.data)
            if provider.get('pluginId') == 'haidass-asr':
                client = self.c.gateway.plugins.clients.get(provider['id'])
                provider_assets = getattr(client, 'assets', None)
                if provider_assets is not None:
                    engine, weights = provider_assets.quick_status()
                    result['engine'] = result['engine'] or engine
                    result['weights'] = result['weights'] or weights
        except (AttributeError, OSError, RuntimeError, ValueError):
            pass
        return result

    @Slot(str, str)
    def importAssets(self, kind, url):
        file = QUrl(url).toLocalFile()
        if self._importing or kind not in ('engine', 'weights') or not file:
            return
        self._importing = True
        self.stateChanged.emit()
        profile = self.c.store.directory
        self.c._job('haidass-asr-assets', lambda: haidass_assets.install(profile, kind, Path(file)))

    def _asset_imported(self, name, result):
        if name != 'haidass-asr-assets':
            return
        self._importing = False
        self.stateChanged.emit()
        if result['ok']:
            message = 'Haidass assets imported' if self.c.language == 'en' else 'Haidass 资产已导入'
            self.c.toast.emit(message)
        else:
            self.c.toast.emit(str(result['value']))

    def settings_changed(self):
        if not self.enabled and (self._listening or self._processing):
            self.cancel()
        self.stateChanged.emit()

    @Slot()
    def toggleClick(self):
        if self._closed:
            return
        if self._listening:
            self._finish_capture()
            return
        if self._processing:
            return
        self._begin("toggle")

    @Slot()
    def beginHold(self):
        if self._closed or not self.enabled:
            return
        if self._listening or self._processing:
            return
        self._begin("hold")

    @Slot()
    def endHold(self):
        if self._listening and self._mode == "hold":
            self._finish_capture()

    @Slot()
    def cancel(self):
        if not self._listening and not self._processing:
            return
        had_session = bool(self._session_id)
        self._session_id = ""
        if self._cancel_event is not None:
            self._cancel_event.set()
        self._stop_capture_device()
        if self._audio_queue is not None:
            try:
                self._audio_queue.put_nowait(None)
            except Exception:
                pass
        self._listening = False
        self._processing = False
        self._mode = ""
        self._status = ""
        self._draft = ""
        self._level = 0.0
        self.levelChanged.emit()
        self.textChanged.emit()
        self.stateChanged.emit()
        if had_session:
            self.sessionCancelled.emit()

    def _begin(self, mode: str):
        if not self.enabled:
            message = "请先在「多模态模型选项 → 语音转写」中选择模型并开启语音输入"
            self._error = message
            self.stateChanged.emit()
            self.c.toast.emit(message)
            return
        try:
            provider, model, settings = transcription_selection(self.c.store.data)
        except ValueError as exc:
            self._error = str(exc)
            self.stateChanged.emit()
            self.c.toast.emit(str(exc))
            return

        session_id = uuid.uuid4().hex
        audio_queue: queue.Queue[bytes | None] = queue.Queue(maxsize=512)
        cancel_event = threading.Event()

        def on_chunk(chunk: bytes):
            if self._session_id != session_id or not self._listening:
                return
            rms = pcm16_rms(chunk)
            smoothed = min(1.0, max(0.0, self._level * 0.5 + min(1.0, rms * 6.0) * 0.5))
            if abs(smoothed - self._level) >= 0.02:
                self._level = smoothed
                self.levelChanged.emit()
            try:
                audio_queue.put_nowait(chunk)
            except queue.Full:
                pass

        def on_err(msg: str):
            self._workerError.emit(session_id, msg)

        capture = self._capture_factory(on_chunk, on_err)
        try:
            capture.start()
        except Exception as exc:
            self._error = str(exc)
            self.stateChanged.emit()
            self.c.toast.emit(str(exc))
            return

        self._capture = capture
        self._session_id = session_id
        self._audio_queue = audio_queue
        self._cancel_event = cancel_event
        self._listening = True
        self._processing = False
        self._mode = mode
        self._error = ""
        self._draft = ""
        self._level = 0.0
        self._status = "按住右 Alt 说话中…" if mode == "hold" else "正在聆听…"
        self.levelChanged.emit()
        self.textChanged.emit()
        self.stateChanged.emit()
        self.sessionStarted.emit()

        worker = threading.Thread(
            target=self._run_worker,
            args=(session_id, provider, model, dict(settings), audio_queue, cancel_event),
            daemon=True,
        )
        self._worker_thread = worker
        worker.start()

    def _finish_capture(self):
        if not self._listening:
            return
        self._stop_capture_device()
        self._listening = False
        self._processing = True
        self._level = 0.0
        self._status = "正在完成转写…"
        self.levelChanged.emit()
        self.stateChanged.emit()
        if self._audio_queue is not None:
            try:
                self._audio_queue.put(None, timeout=1.0)
            except Exception:
                pass

    def _stop_capture_device(self):
        if self._capture is not None:
            capture = self._capture
            self._capture = None
            try:
                capture.stop()
            except Exception:
                pass

    def _run_worker(self, session_id: str, provider: dict, model: str, settings: dict,
                    audio_queue: queue.Queue, cancel_event: threading.Event):
        try:
            with request_scope(cancel_event):
                if provider.get("api") == "plugin" and self.c.gateway.plugins is not None:
                    with self.c.gateway.plugins.transcription_stream(provider["id"], model, {}) as stream:
                        if stream is not None:
                            final_text = self._run_streaming_session(session_id, stream, audio_queue, cancel_event)
                        else:
                            final_text = self._run_chunked_session(session_id, audio_queue, cancel_event)
                else:
                    final_text = self._run_chunked_session(session_id, audio_queue, cancel_event)
            if cancel_event.is_set() or self._closed:
                return
            final_text = (final_text or "").strip()
            self._workerFinal.emit(session_id, final_text)
            if final_text and settings.get("correctionProviderId") and settings.get("correctionModel"):
                self._run_correction(session_id, final_text, settings["correctionProviderId"], settings["correctionModel"])
        except GenerationCancelled:
            return
        except Exception as exc:
            if not cancel_event.is_set() and not self._closed:
                self._workerError.emit(session_id, str(exc) or "语音转写失败")

    def _run_streaming_session(self, session_id: str, stream, audio_queue: queue.Queue, cancel_event: threading.Event) -> str:
        stream.start(TARGET_SAMPLE_RATE)
        last_text = ""
        try:
            while True:
                chunk = audio_queue.get()
                if cancel_event.is_set():
                    if hasattr(stream, "cancel"):
                        stream.cancel()
                    raise GenerationCancelled("语音转写已取消")
                if chunk is None:
                    break
                event = stream.push(chunk)
                if isinstance(event, dict):
                    text = str(event.get("text", "")).strip()
                    if text and text != last_text:
                        last_text = text
                        self._workerPartial.emit(session_id, text)
            if cancel_event.is_set():
                if hasattr(stream, "cancel"):
                    stream.cancel()
                raise GenerationCancelled("语音转写已取消")
            result = stream.finish()
            if isinstance(result, dict):
                return str(result.get("text", "")).strip()
            return str(result or last_text).strip()
        except Exception:
            if cancel_event.is_set() and hasattr(stream, "cancel"):
                try:
                    stream.cancel()
                except Exception:
                    pass
            raise

    def _run_chunked_session(self, session_id: str, audio_queue: queue.Queue, cancel_event: threading.Event) -> str:
        committed: list[str] = []
        segment = bytearray()
        voiced = False
        silence_seconds = 0.0
        last_partial_time = 0.0
        partial_bytes = 0
        partial_text = ""
        partial_lock = threading.Lock()
        partial_in_flight = False
        partial_generation = 0

        def launch_partial(wav_data: bytes, gen: int):
            nonlocal partial_in_flight, partial_text
            try:
                with request_scope(cancel_event):
                    res = transcribe(self.c.gateway, wav_data)
                text = res.get("text", "").strip()
                with partial_lock:
                    if gen == partial_generation and text and not cancel_event.is_set():
                        partial_text = text
                        self._workerPartial.emit(session_id, join_segments(committed, partial_text))
            except Exception:
                pass
            finally:
                with partial_lock:
                    partial_in_flight = False

        def commit_segment():
            nonlocal segment, voiced, silence_seconds, partial_text, partial_bytes, partial_generation
            if not segment or not voiced:
                segment.clear()
                voiced = False
                silence_seconds = 0.0
                return
            wav_data = wav_bytes_from_pcm16(bytes(segment), TARGET_SAMPLE_RATE)
            segment.clear()
            voiced = False
            silence_seconds = 0.0
            partial_bytes = 0
            with partial_lock:
                partial_generation += 1
                partial_text = ""
            res = transcribe(self.c.gateway, wav_data)
            text = res.get("text", "").strip()
            if text:
                committed.append(text)
                self._workerPartial.emit(session_id, join_segments(committed))

        while True:
            chunk = audio_queue.get()
            if cancel_event.is_set():
                raise GenerationCancelled("语音转写已取消")
            if chunk is None:
                break
            segment.extend(chunk)
            chunk_secs = len(chunk) / (2.0 * TARGET_SAMPLE_RATE)
            rms = pcm16_rms(chunk)
            if rms >= VAD_SPEECH_RMS:
                voiced = True
                silence_seconds = 0.0
            elif voiced:
                silence_seconds += chunk_secs

            seg_secs = len(segment) / (2.0 * TARGET_SAMPLE_RATE)
            if voiced and (silence_seconds >= VAD_PAUSE_SECONDS or seg_secs >= HTTP_MAX_SEGMENT_SECONDS):
                commit_segment()
                last_partial_time = time.monotonic()
            elif voiced:
                now = time.monotonic()
                if (now - last_partial_time >= HTTP_PARTIAL_INTERVAL
                        and len(segment) - partial_bytes >= TARGET_SAMPLE_RATE):
                    with partial_lock:
                        can_run = not partial_in_flight
                        if can_run:
                            partial_in_flight = True
                            gen = partial_generation
                    if can_run:
                        last_partial_time = now
                        partial_bytes = len(segment)
                        wav_data = wav_bytes_from_pcm16(bytes(segment), TARGET_SAMPLE_RATE)
                        threading.Thread(target=launch_partial, args=(wav_data, gen), daemon=True).start()

        # Flush remaining audio tail (even if quiet, as long as >150 ms captured)
        if len(segment) >= int(TARGET_SAMPLE_RATE * 0.15) * 2 and (voiced or not committed):
            wav_data = wav_bytes_from_pcm16(bytes(segment), TARGET_SAMPLE_RATE)
            res = transcribe(self.c.gateway, wav_data)
            tail = res.get("text", "").strip()
            if tail:
                committed.append(tail)
        return join_segments(committed)

    def _run_correction(self, session_id: str, raw_text: str, provider_id: str, model: str):
        self._workerStatus.emit(session_id, "正在文本纠错…")
        corr_cancel = threading.Event()
        # Reasoning models spend hundreds of tokens thinking before the answer.
        timer = threading.Timer(CORRECTION_TIMEOUT_SECONDS, corr_cancel.set)
        timer.daemon = True
        timer.start()
        try:
            with request_scope(corr_cancel):
                messages = [
                    {"role": "system", "content": CORRECTION_SYSTEM_PROMPT},
                    {"role": "user", "content": raw_text},
                ]
                completion = self.c.gateway.complete(
                    model, messages, max_tokens=max(2048, min(4096, len(raw_text) * 4 + 1536)),
                    provider_id=provider_id,
                )
            corrected = (completion.text or "").strip()
            if (corrected and corrected != raw_text
                    and len(corrected) <= len(raw_text) * 3 + 60
                    and not self._closed):
                self._workerCorrected.emit(session_id, corrected)
        except Exception:
            pass
        finally:
            timer.cancel()
            self._workerStatus.emit(session_id, "")

    @Slot(str, str)
    def _on_worker_partial(self, session_id: str, text: str):
        if session_id != self._session_id:
            return
        self._draft = text
        self.textChanged.emit()
        self.liveTextUpdated.emit(text)

    @Slot(str, str)
    def _on_worker_final(self, session_id: str, text: str):
        if session_id != self._session_id:
            return
        self._listening = False
        self._processing = False
        self._mode = ""
        self._status = ""
        self._draft = text
        self._level = 0.0
        self.levelChanged.emit()
        self.textChanged.emit()
        self.stateChanged.emit()
        self.finalTextReady.emit(text, session_id)

    @Slot(str, str)
    def _on_worker_corrected(self, session_id: str, text: str):
        if self._closed:
            return
        self.correctedTextReady.emit(text, session_id)

    @Slot(str, str)
    def _on_worker_status(self, session_id: str, status: str):
        if session_id != self._session_id:
            return
        self._status = status
        self.stateChanged.emit()

    @Slot(str, str)
    def _on_worker_error(self, session_id: str, message: str):
        if session_id != self._session_id:
            return
        self._session_id = ""
        self._stop_capture_device()
        self._listening = False
        self._processing = False
        self._mode = ""
        self._status = ""
        self._error = message
        self._level = 0.0
        self.levelChanged.emit()
        self.stateChanged.emit()
        self.sessionCancelled.emit()
        self.c.toast.emit(message)

    def close(self):
        self._closed = True
        self.cancel()


class VoiceHotkeyFilter(QObject):
    """Application-level foreground Right-Alt push-to-talk filter."""

    def __init__(self, app, window, voice_input: VoiceInputController):
        super().__init__(app)
        self._app = app
        self._window = window
        self._voice = voice_input
        self._holding = False
        self._watchdog = QTimer(self)
        self._watchdog.setInterval(120)
        self._watchdog.timeout.connect(self._check_windows_release)
        app.installEventFilter(self)
        if hasattr(app, "applicationStateChanged"):
            app.applicationStateChanged.connect(self._on_app_state)
        if hasattr(app, "focusWindowChanged"):
            app.focusWindowChanged.connect(self._on_focus_window)

    def _is_foreground_chat(self) -> bool:
        if not self._voice.enabled:
            return False
        if hasattr(self._app, "applicationState") and self._app.applicationState() != Qt.ApplicationState.ApplicationActive:
            return False
        if hasattr(self._app, "focusWindow") and self._app.focusWindow() is None:
            return False
        if self._window is not None:
            try:
                if self._window.property("page") != "chat":
                    return False
            except RuntimeError:
                return False
        return True

    def _release_hold(self):
        self._watchdog.stop()
        if self._holding:
            self._holding = False
            self._voice.endHold()

    def _on_app_state(self, state):
        if state != Qt.ApplicationState.ApplicationActive:
            self._release_hold()

    def _on_focus_window(self, window):
        if window is None:
            self._release_hold()

    def _check_windows_release(self):
        if self._holding and sys.platform == "win32" and not _windows_right_alt_down():
            self._release_hold()

    def eventFilter(self, receiver, event):
        etype = event.type()
        if etype == QEvent.Type.ApplicationDeactivate:
            self._release_hold()
            return False

        if etype not in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            return False

        key = int(event.key())
        native_vk = int(event.nativeVirtualKey())
        native_sc = int(event.nativeScanCode())
        is_right_alt = is_right_alt_key(key, native_vk, native_sc)
        if not is_right_alt and sys.platform == "win32" and etype == QEvent.Type.KeyPress:
            if key == int(Qt.Key.Key_Alt) and native_vk in (0, 0x12) and _windows_right_alt_down():
                is_right_alt = True

        if not is_right_alt:
            if etype == QEvent.Type.KeyPress and key == int(Qt.Key.Key_Escape) and self._voice.active:
                self._holding = False
                self._watchdog.stop()
                self._voice.cancel()
                return True
            return False

        if etype == QEvent.Type.KeyPress:
            if event.isAutoRepeat():
                return self._holding
            other_mods = event.modifiers() & (
                Qt.KeyboardModifier.ControlModifier
                | Qt.KeyboardModifier.ShiftModifier
                | Qt.KeyboardModifier.MetaModifier
            )
            if other_mods:
                return False
            if not self._is_foreground_chat():
                return False
            if not self._holding and not self._voice.active:
                self._holding = True
                self._voice.beginHold()
                if sys.platform == "win32":
                    self._watchdog.start()
            return True

        # KeyRelease
        if self._holding:
            if event.isAutoRepeat():
                return True
            self._release_hold()
            return True
        return False
