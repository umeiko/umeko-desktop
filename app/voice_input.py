"""Continuous microphone voice input with click-toggle and foreground push-to-talk."""
from __future__ import annotations

import array
import base64
import copy
import ctypes
import io
import json
import math
from pathlib import Path
import queue
import sys
import threading
import time
import uuid
import wave

from PySide6.QtCore import QEvent, QObject, Property, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QApplication

from umeko_provider_sdk import request_scope
from . import haidass_assets
from .desktop_preferences import voice_shortcut_error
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
CORRECTION_TIMEOUT_SECONDS = 12.0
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


def _encode_device_id(raw_id) -> str:
    data = bytes(raw_id)
    if not data:
        return ""
    return base64.urlsafe_b64encode(data).decode("ascii")


def list_audio_input_devices() -> list[dict[str, str]]:
    """Return available audio input devices with stable ASCII IDs."""
    try:
        from PySide6.QtMultimedia import QMediaDevices
    except (ImportError, OSError):
        return []
    try:
        devices = list(QMediaDevices.audioInputs())
    except Exception:
        return []
    rows: list[dict[str, str]] = []
    seen: set[str] = set()
    for dev in devices:
        if dev.isNull():
            continue
        encoded = _encode_device_id(dev.id())
        if not encoded or encoded in seen:
            continue
        seen.add(encoded)
        rows.append({"id": encoded, "label": (dev.description() or "Microphone").strip()})
    return rows


class _QtMicCapture(QObject):
    """Lazy QtMultimedia microphone capture emitting 16 kHz mono Int16 PCM chunks."""

    def __init__(self, on_chunk, on_error, parent=None, device_id: str = ""):
        super().__init__(parent)
        self._on_chunk = on_chunk
        self._on_error = on_error
        self._device_id = device_id or ""
        self._source = None
        self._io = None
        self._state_connection = None
        self._stopping = False
        self._sample_rate = TARGET_SAMPLE_RATE
        self._channels = 1
        self._sample_format = "int16"
        self._pending = bytearray()
        self.device_label = ""

    def start(self, device_id: str | None = None):
        if device_id is not None:
            self._device_id = device_id
        try:
            from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices, QtAudio
        except (ImportError, OSError) as exc:
            raise RuntimeError("当前环境缺少 QtMultimedia 音频采集组件") from exc

        device = None
        if self._device_id:
            for cand in QMediaDevices.audioInputs():
                if not cand.isNull() and _encode_device_id(cand.id()) == self._device_id:
                    device = cand
                    break
        if device is None or device.isNull():
            device = QMediaDevices.defaultAudioInput()
        if device.isNull():
            raise RuntimeError("未检测到可用麦克风，请检查系统音频输入设备")
        self.device_label = (device.description() or "").strip()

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
        self._stopping = False

        self._source = QAudioSource(device, fmt, self)
        self._io = self._source.start()
        if self._io is None or self._source.error() != QtAudio.Error.NoError:
            self._source.deleteLater()
            self._source = None
            self._io = None
            raise RuntimeError("无法打开麦克风，请检查系统麦克风权限")
        self._state_connection = self._source.stateChanged.connect(self._on_source_state)
        self._io.readyRead.connect(self._read_ready)

    @Slot()
    def _on_source_state(self):
        # Query state() without taking the signal arg to avoid Qt 6.10 PySide QAudio::State conversion issues.
        if self._stopping or self._source is None:
            return
        try:
            from PySide6.QtMultimedia import QtAudio
            if self._source.state() == QtAudio.State.StoppedState:
                self._on_error("无法从麦克风录音")
        except Exception:
            pass

    def _read_ready(self):
        if self._io is None or self._stopping:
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
        self._stopping = True
        if self._state_connection is not None:
            try:
                QObject.disconnect(self._state_connection)
            except (RuntimeError, TypeError):
                pass
            self._state_connection = None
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
            source, self._source = self._source, None
            try:
                source.stop()
            except (RuntimeError, TypeError):
                pass
            finally:
                source.deleteLater()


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


def is_right_ctrl_key(key: int, native_vk: int, native_scancode: int, platform_name: str | None = None) -> bool:
    """Use the physical key: Qt's ControlModifier alone cannot distinguish sides."""
    plat = platform_name or sys.platform
    if plat == "win32":
        return native_vk == 0xA3 or (key == Qt.Key_Control and native_vk in (0, 0x11)
                                    and native_scancode in (0x11D, 0xE01D))
    if plat == "darwin":
        return native_vk == 0x3E  # kVK_RightControl (Qt maps physical Control to Meta)
    return native_vk == 0xFFE4 or (key == Qt.Key_Control and native_scancode == 105)


def _windows_key_down(vk: int) -> bool:
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)
    except Exception:
        return False


def _windows_right_alt_down() -> bool:
    return _windows_key_down(0xA5)


class VoiceInputController(QObject):
    """Manages continuous microphone capture, ASR streaming/chunked transcription, and optional LLM correction."""

    stateChanged = Signal()
    levelChanged = Signal()
    textChanged = Signal()
    devicesChanged = Signal()
    micTestChanged = Signal()
    sessionStarted = Signal()
    liveTextUpdated = Signal(str)
    finalTextReady = Signal(str, str)
    correctedTextReady = Signal(str, str)
    transcriptionFinished = Signal(str, bool)
    sessionCancelled = Signal()
    shortcutChanged = Signal()

    # Internal thread-to-GUI marshaling signals
    _workerPartial = Signal(str, str)
    _workerFinal = Signal(str, str)
    _workerCorrected = Signal(str, str)
    _workerFinished = Signal(str, bool)
    _workerError = Signal(str, str)
    _workerStatus = Signal(str, str)
    _workerNotice = Signal(str, str)

    def __init__(self, controller, *, capture_factory=None, device_lister=None):
        super().__init__(controller)
        self.c = controller
        self._capture_factory = capture_factory or (lambda on_chunk, on_err: _QtMicCapture(on_chunk, on_err, self))
        self._device_lister = device_lister or list_audio_input_devices
        self._listening = False
        self._processing = False
        self._mode = ""
        self._destination = "main"
        self._status = ""
        self._draft = ""
        self._error = ""
        self._level = 0.0
        self._capture = None
        self._session_id = ""
        self._session_provider = ""
        self._audio_queue: queue.Queue[bytes | None] | None = None
        self._cancel_event: threading.Event | None = None
        self._worker_thread: threading.Thread | None = None
        self._closed = False
        self._permission_token = None
        self._permission_callback = None
        self._devices_cache: list[dict[str, str]] | None = None
        self._testing_mic = False
        self._test_capture = None
        self._test_level = 0.0
        self._test_status = ""
        self._test_detected_voice = False
        self._test_decay = QTimer(self)
        self._test_decay.setInterval(80)
        self._test_decay.timeout.connect(self._decay_test_level)

        self._workerPartial.connect(self._on_worker_partial)
        self._workerFinal.connect(self._on_worker_final)
        self._workerCorrected.connect(self._on_worker_corrected)
        self._workerFinished.connect(self._on_worker_finished)
        self._workerError.connect(self._on_worker_error)
        self._workerStatus.connect(self._on_worker_status)
        self._workerNotice.connect(self._on_worker_notice)
        self.c.changed.connect(self.settings_changed)
        self.c.desktopSettingsChanged.connect(self.shortcutChanged)
        self.c.viewAboutToChange.connect(self.cancel)
        self.c.localCapabilities.changed.connect(self.stateChanged)

    def _transcription_settings(self):
        return normalize_multimodal(self.c.store.data.get("multimodal"))["transcription"]

    @property
    def shortcut(self):
        return self.c.store.data['desktop'].get('voiceInputShortcut', 'RightAlt')

    @Property(str, notify=shortcutChanged)
    def shortcutLabel(self):
        if self.shortcut == 'RightCtrl':
            return 'Right Ctrl'
        if self.shortcut == 'RightAlt':
            return 'Right Option' if sys.platform == 'darwin' else 'Right Alt'
        return QKeySequence.fromString(self.shortcut).toString(QKeySequence.NativeText)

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

    @property
    def active_provider(self):
        return self._session_provider if self.active else ""

    @Property(str, notify=stateChanged)
    def mode(self):
        return self._mode

    @Property(str, notify=stateChanged)
    def destination(self):
        return self._destination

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

    @Property("QVariantList", notify=devicesChanged)
    def audioInputDevices(self):
        if self._devices_cache is None:
            self._devices_cache = list(self._device_lister())
        default_label = "System default microphone" if getattr(self.c, "language", "zh") == "en" else "系统默认麦克风"
        return [{"id": "", "label": default_label}, *self._devices_cache]

    @Property(bool, notify=micTestChanged)
    def testingMic(self):
        return self._testing_mic

    @Property(float, notify=micTestChanged)
    def testLevel(self):
        return self._test_level

    @Property(str, notify=micTestChanged)
    def testStatus(self):
        return self._test_status

    @Slot()
    def refreshAudioDevices(self):
        self._devices_cache = list(self._device_lister())
        self.devicesChanged.emit()

    def _say(self, zh: str, en: str):
        self.c.toast.emit(en if getattr(self.c, "language", "zh") == "en" else zh)

    def _start_capture(self, capture, device_id: str):
        if hasattr(capture, "start"):
            try:
                capture.start(device_id)
                return
            except TypeError:
                capture.start()

    def _ensure_mic_permission(self, on_granted):
        app = QApplication.instance()
        if app is None or not hasattr(app, "checkPermission") or not hasattr(app, "requestPermission"):
            on_granted()
            return
        try:
            from PySide6.QtCore import QMicrophonePermission
        except (ImportError, OSError):
            on_granted()
            return
        permission = QMicrophonePermission()
        status = app.checkPermission(permission)
        if status == Qt.PermissionStatus.Granted:
            on_granted()
            return
        if status == Qt.PermissionStatus.Undetermined:
            token = object()
            self._permission_token = token
            self._permission_callback = on_granted
            try:
                # PySide's overload with a QObject context requires a bound method.
                app.requestPermission(permission, self, self._on_permission_result)
                return
            except (AttributeError, RuntimeError, TypeError):
                self._permission_token = None
                self._permission_callback = None
        self._say("请在系统设置中允许 Umeko 使用麦克风", "Allow Umeko to use the microphone in system settings")

    def _on_permission_result(self, result):
        token, callback = self._permission_token, self._permission_callback
        self._permission_token = None
        self._permission_callback = None
        if token is None or self._closed:
            return
        if result.status() == Qt.PermissionStatus.Granted:
            if callback is not None:
                callback()
        else:
            self._say("请在系统设置中允许 Umeko 使用麦克风", "Allow Umeko to use the microphone in system settings")

    def _decay_test_level(self):
        if not self._testing_mic:
            self._test_decay.stop()
            return
        if self._test_level > 0.01:
            self._test_level = max(0.0, self._test_level * 0.72 - 0.01)
            self.micTestChanged.emit()

    @Slot(str)
    def toggleMicTest(self, device_id: str = ""):
        if self._closed:
            return
        if self._testing_mic:
            self.stopMicTest()
            return
        if self._listening or self._processing:
            self.cancel()
        chosen = device_id if device_id is not None else ""
        if not chosen:
            chosen = str(self._transcription_settings().get("microphoneId") or "")
        self._ensure_mic_permission(lambda: self._begin_mic_test(chosen))

    def _begin_mic_test(self, device_id: str):
        if self._closed or self._testing_mic:
            return
        self._test_detected_voice = False

        def on_chunk(chunk: bytes):
            if not self._testing_mic:
                return
            rms = pcm16_rms(chunk)
            level = min(1.0, max(0.0, rms * 6.5))
            self._test_level = max(level, self._test_level * 0.45)
            if rms >= VAD_SPEECH_RMS and not self._test_detected_voice:
                self._test_detected_voice = True
                self._test_status = "已检测到声音输入"
            self.micTestChanged.emit()

        def on_err(msg: str):
            self.stopMicTest()
            self.c.toast.emit(msg)

        capture = self._capture_factory(on_chunk, on_err)
        try:
            self._start_capture(capture, device_id)
        except Exception as exc:
            self._test_status = str(exc)
            self.micTestChanged.emit()
            self.c.toast.emit(str(exc))
            return

        self._test_capture = capture
        self._testing_mic = True
        self._test_level = 0.0
        self._test_status = "正在测试麦克风，请说话…"
        self._test_decay.start()
        self.micTestChanged.emit()

    @Slot()
    def stopMicTest(self):
        self._test_decay.stop()
        capture, self._test_capture = self._test_capture, None
        if capture is not None:
            try:
                capture.stop()
            except Exception:
                pass
        if self._testing_mic or self._test_level != 0.0 or self._test_status:
            self._testing_mic = False
            self._test_level = 0.0
            self._test_status = ""
            self._test_detected_voice = False
            self.micTestChanged.emit()

    @Property('QVariantMap', notify=stateChanged)
    def assets(self):
        profile = self.c.store.directory
        manager = self.c.localCapabilities
        result = {kind: bool(manager.paths('asr-' + kind) or haidass_assets.installed(profile, kind))
                  for kind in ('engine', 'weights')}
        result['importing'] = manager.busy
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
        if kind in ('engine', 'weights'):
            self.c.localCapabilities.perform('import', 'asr-' + kind, url)

    def settings_changed(self):
        if not self.enabled and (self._listening or self._processing):
            self.cancel()
        self.stateChanged.emit()

    @Slot()
    @Slot(str)
    def toggleClick(self, destination="main"):
        if self._closed or (self.active and destination != self._destination):
            return
        if self._listening:
            self.finishCapture()
            return
        if self._processing:
            return
        self._begin("toggle", destination)

    @Slot()
    @Slot(str)
    def beginHold(self, destination="main"):
        if self._closed or not self.enabled:
            return
        if self._listening or self._processing:
            return
        self._begin("hold", destination)

    @Slot()
    def endHold(self):
        if self._listening and self._mode == "hold":
            self.finishCapture()
        elif self._permission_token is not None and not self.active:
            # The system prompt may finish after the key has already been released.
            self.cancel()

    @Slot(str)
    def cancelDestination(self, destination):
        if self._destination == destination:
            self.cancel()

    @Slot()
    def cancel(self):
        self._permission_token = None
        self._permission_callback = None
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

    def _begin(self, mode: str, destination: str):
        if self._permission_token is not None:
            return
        if not self.enabled:
            message = "请先在「多模态能力 → 语音转写」中选择模型并开启语音输入"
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
        self.stopMicTest()
        self._destination = destination
        # Freeze the provider identity, model and ASR options before the
        # microphone starts.  Settings edits during this recording must only
        # affect the next recording.
        frozen_provider = {key: provider.get(key) for key in ("id", "api", "baseUrl", "pluginId", "name")}
        frozen_settings = copy.deepcopy(settings)
        self._ensure_mic_permission(lambda: self._start_session(mode, frozen_provider, model, frozen_settings))

    def _start_session(self, mode: str, provider: dict, model: str, settings: dict):
        if self._closed or self._listening or self._processing:
            return
        session_id = uuid.uuid4().hex
        # Reserve one slot for the end marker even when the provider falls behind.
        audio_queue: queue.Queue[bytes | None] = queue.Queue(maxsize=513)
        cancel_event = threading.Event()

        def on_chunk(chunk: bytes):
            if self._session_id != session_id or not self._listening:
                return
            rms = pcm16_rms(chunk)
            smoothed = min(1.0, max(0.0, self._level * 0.5 + min(1.0, rms * 6.0) * 0.5))
            if abs(smoothed - self._level) >= 0.02:
                self._level = smoothed
                self.levelChanged.emit()
            if audio_queue.qsize() < audio_queue.maxsize - 1:
                audio_queue.put_nowait(chunk)

        def on_err(msg: str):
            self._workerError.emit(session_id, msg)

        capture = self._capture_factory(on_chunk, on_err)
        try:
            self._start_capture(capture, str(settings.get("microphoneId") or ""))
        except Exception as exc:
            self._error = str(exc)
            self.stateChanged.emit()
            self.c.toast.emit(str(exc))
            return

        self._capture = capture
        self._session_id = session_id
        self._session_provider = provider["id"]
        self._audio_queue = audio_queue
        self._cancel_event = cancel_event
        self._listening = True
        self._processing = False
        self._mode = mode
        self._error = ""
        self._draft = ""
        self._level = 0.0
        self._status = "松开快捷键结束录音" if mode == "hold" else "正在聆听…"
        self.levelChanged.emit()
        self.textChanged.emit()
        self.stateChanged.emit()
        self.sessionStarted.emit()

        worker = threading.Thread(
            target=self._run_worker,
            args=(session_id, (provider, model, settings), audio_queue, cancel_event),
            daemon=True,
        )
        self._worker_thread = worker
        worker.start()

    @Slot()
    def finishCapture(self):
        if not self._listening:
            return
        audio_queue = self._audio_queue
        self._stop_capture_device()
        self._listening = False
        self._processing = True
        self._level = 0.0
        self._status = "正在完成转写…"
        if audio_queue is not None:
            audio_queue.put_nowait(None)
        self.levelChanged.emit()
        self.stateChanged.emit()

    def _stop_capture_device(self):
        if self._capture is not None:
            capture = self._capture
            self._capture = None
            try:
                capture.stop()
            except Exception:
                pass

    def _run_worker(self, session_id: str, selected, audio_queue: queue.Queue, cancel_event: threading.Event):
        provider, model, settings = selected
        try:
            with request_scope(cancel_event):
                if provider.get("api") == "plugin" and self.c.gateway.plugins is not None:
                    with self.c.gateway.plugins.transcription_stream(provider["id"], model, {}) as stream:
                        if stream is not None:
                            final_text = self._run_streaming_session(session_id, stream, audio_queue, cancel_event)
                        else:
                            final_text = self._run_chunked_session(session_id, audio_queue, cancel_event, selected)
                else:
                    final_text = self._run_chunked_session(session_id, audio_queue, cancel_event, selected)
            if cancel_event.is_set() or self._closed:
                return
            final_text = (final_text or "").strip()
            self._workerFinal.emit(session_id, final_text)
            ready = bool(final_text)
            if final_text and settings.get("correctionProviderId") and settings.get("correctionModel"):
                ready = self._run_correction(session_id, final_text, settings["correctionProviderId"],
                                             settings["correctionModel"], cancel_event)
            self._workerFinished.emit(session_id, ready)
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

    def _run_chunked_session(self, session_id: str, audio_queue: queue.Queue,
                             cancel_event: threading.Event, selected) -> str:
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
                    res = transcribe(self.c.gateway, wav_data, selected=selected)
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
            res = transcribe(self.c.gateway, wav_data, selected=selected)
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
            res = transcribe(self.c.gateway, wav_data, selected=selected)
            tail = res.get("text", "").strip()
            if tail:
                committed.append(tail)
        return join_segments(committed)

    def _run_correction(self, session_id: str, raw_text: str, provider_id: str, model: str,
                        cancel_event: threading.Event) -> bool:
        self._workerStatus.emit(session_id, "正在文本纠错…")
        # Reasoning models spend hundreds of tokens thinking before the answer.
        timer = threading.Timer(CORRECTION_TIMEOUT_SECONDS, cancel_event.set)
        timer.daemon = True
        timer.start()
        try:
            with request_scope(cancel_event):
                messages = [
                    {"role": "system", "content": CORRECTION_SYSTEM_PROMPT},
                    {"role": "user", "content": raw_text},
                ]
                completion = self.c.gateway.complete(
                    model, messages, max_tokens=max(2048, min(4096, len(raw_text) * 4 + 1536)),
                    provider_id=provider_id,
                    parameters={"_umeko_reasoning_effort": "off"}, auxiliary=True,
                )
            finish_reason = getattr(completion, "finish_reason", "stop")
            corrected = (completion.text or "").strip()
            if (cancel_event.is_set() or finish_reason not in ("", "stop", None)
                    or not corrected or len(corrected) > len(raw_text) * 3 + 60):
                raise ValueError("Incomplete transcript correction")
            if corrected != raw_text and not self._closed:
                self._workerCorrected.emit(session_id, corrected)
            return True
        except Exception:
            if not self._closed:
                en = getattr(self.c, "language", "zh") == "en"
                if cancel_event.is_set():
                    msg = "Transcript correction timed out; kept original text" if en else "文本纠错超时，已保留原转写"
                else:
                    msg = "Transcript correction unavailable; kept original text" if en else "文本纠错不可用，已保留原转写"
                self._workerNotice.emit(session_id, msg)
            return False
        finally:
            timer.cancel()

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
        self._draft = text
        self.textChanged.emit()
        self.finalTextReady.emit(text, session_id)
        if not text:
            self._say("未识别到语音", "No speech was recognized")

    @Slot(str, str)
    def _on_worker_corrected(self, session_id: str, text: str):
        if self._closed or session_id != self._session_id:
            return
        self.correctedTextReady.emit(text, session_id)

    @Slot(str, bool)
    def _on_worker_finished(self, session_id: str, ready: bool):
        # The raw transcript is editable while correction runs, but only the
        # completion of this exact utterance can release a pending send.
        if self._closed or session_id != self._session_id:
            return
        self._session_id = ""
        self._processing = False
        self._mode = ""
        self._status = ""
        self.stateChanged.emit()
        self.transcriptionFinished.emit(session_id, ready)

    @Slot(str, str)
    def _on_worker_status(self, session_id: str, status: str):
        if session_id != self._session_id:
            return
        self._status = status
        self.stateChanged.emit()

    @Slot(str, str)
    def _on_worker_notice(self, session_id: str, message: str):
        if self._closed or session_id != self._session_id or not message:
            return
        self.c.toast.emit(message)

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
        self.stopMicTest()
        self.cancel()


class VoiceHotkeyFilter(QObject):
    """Window-scoped shortcut recording and foreground push-to-talk."""

    _MODIFIERS = {
        Qt.Key_Control: Qt.ControlModifier, Qt.Key_Alt: Qt.AltModifier,
        Qt.Key_Shift: Qt.ShiftModifier, Qt.Key_Meta: Qt.MetaModifier,
    }

    def __init__(self, app, window, voice_input: VoiceInputController):
        super().__init__(app)
        self._app = app
        self._window = window
        self._voice = voice_input
        self._held_key = None
        self._held_modifiers = Qt.NoModifier
        self._held_vk = 0
        self._modifier_delay = QTimer(self)
        self._modifier_delay.setSingleShot(True)
        self._modifier_delay.setInterval(160)
        self._modifier_delay.timeout.connect(self._start_hold)
        self._watchdog = QTimer(self)
        self._watchdog.setInterval(120)
        self._watchdog.timeout.connect(self._check_windows_release)
        # Attach to the main window (not QApplication) so unrelated timers, paints,
        # and animation events across the whole process do not cross into Python/Shiboken.
        self._filter_target = window if window is not None and hasattr(window, "installEventFilter") else app
        self._filter_target.installEventFilter(self)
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
                if self._window.property("page") != "chat" or self._window.property("localCapabilitiesVisible"):
                    return False
            except RuntimeError:
                return False
        return True

    def _release_hold(self, *, cancel=False):
        self._watchdog.stop()
        held = self._held_key is not None and not self._modifier_delay.isActive()
        self._modifier_delay.stop()
        self._held_key = None
        if cancel:
            self._voice.cancel()
        elif held:
            self._voice.endHold()

    def _start_hold(self):
        if self._held_key is None or not self._is_foreground_chat() or self._voice.active:
            self._release_hold()
            return
        destination = self._window.property("voiceInputDestination") if self._window is not None else None
        self._voice.beginHold(destination if destination in ("side", "subagent", "global") else "main")

    def _on_app_state(self, state):
        if state != Qt.ApplicationState.ApplicationActive:
            self._release_hold()

    def _on_focus_window(self, window):
        if window is not self._window:
            self._release_hold()

    def _check_windows_release(self):
        down = _windows_right_alt_down() if self._held_vk == 0xA5 else _windows_key_down(self._held_vk)
        if not down:
            self._release_hold()

    @staticmethod
    def _key(event):
        # Qt can report the same physical key as AltGr on press and Alt on release.
        return Qt.Key_Alt if event.key() == Qt.Key_AltGr else event.key()

    def _right_modifier(self, event):
        key, vk, sc = event.key(), event.nativeVirtualKey(), event.nativeScanCode()
        modifiers = event.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier | Qt.MetaModifier | Qt.AltModifier)
        if self._key(event) == Qt.Key_Alt:
            # AltGr can carry a synthetic Ctrl flag. Never infer Right Alt from
            # Ctrl+Alt alone: a real left Alt must still work in normal chords.
            if not (is_right_alt_key(key, vk, sc) or (
                    not sc and vk in (0, 0x12) and _windows_right_alt_down())):
                return ""
            if key == Qt.Key_AltGr or sys.platform == "win32" or event.modifiers() & Qt.GroupSwitchModifier:
                modifiers &= ~Qt.ControlModifier
            return "" if modifiers & ~Qt.AltModifier else "RightAlt"
        if not modifiers & ~self._MODIFIERS.get(key, Qt.NoModifier):
            if is_right_ctrl_key(key, vk, sc) or (
                    key == Qt.Key_Control and not sc and vk in (0, 0x11) and _windows_key_down(0xA3)):
                return "RightCtrl"
        return ""

    def _record_shortcut(self, editor, event):
        # Consume ShortcutOverride before Qt can invoke an existing window shortcut.
        event.accept()
        if event.type() == QEvent.ShortcutOverride or event.isAutoRepeat():
            return
        key = self._key(event)
        label = None
        if event.type() == QEvent.KeyRelease:
            # Wait for release so a right modifier can still start a chord.
            if not editor.property("pendingKey") or key != editor.property("pendingKey"):
                return
            shortcut = editor.property("pendingModifier") or self._right_modifier(event)
            editor.setProperty("pendingKey", 0)
            if not shortcut:
                shortcut = {Qt.Key_Control: "Ctrl", Qt.Key_Alt: "Alt", Qt.Key_Meta: "Meta",
                            Qt.Key_Shift: "Shift"}.get(key, "")
                label = QKeySequence(key).toString(QKeySequence.NativeText)
        elif key == Qt.Key_Escape:
            editor.setProperty("recordingVoiceShortcut", False)
            return
        elif key in self._MODIFIERS:
            editor.setProperty("pendingKey", int(key))
            editor.setProperty("pendingModifier", self._right_modifier(event))
            return
        else:
            # Do not let releasing Ctrl after Ctrl+N replace the conflict message.
            editor.setProperty("pendingKey", 0)
            editor.setProperty("pendingModifier", "")
            sequence = QKeySequence(event.keyCombination())
            shortcut = sequence.toString(QKeySequence.PortableText)
            label = sequence.toString(QKeySequence.NativeText)
        error = voice_shortcut_error(shortcut, english=self._voice.c.language == "en", label=label)
        editor.setProperty("shortcutError", error)
        if error:
            return
        if self._voice.c.saveDesktopSettings(json.dumps({"voiceInputShortcut": shortcut})):
            editor.setProperty("recordingVoiceShortcut", False)

    def eventFilter(self, receiver, event):
        etype = event.type()
        if etype == QEvent.Type.ApplicationDeactivate:
            self._release_hold()
            return False

        if etype not in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            return False

        if self._window is not None and self._window.property("page") == "settings":
            editor = self._window.activeFocusItem()
            if editor is not None and editor.property("recordingVoiceShortcut"):
                self._record_shortcut(editor, event)
                return True

        key = self._key(event)
        if key == Qt.Key_Escape and (self._voice.active or self._held_key is not None):
            if self._window is not None and self._window.property("localCapabilitiesVisible"):
                return False
            if etype == QEvent.Type.ShortcutOverride:
                event.accept()
                return True
            if etype == QEvent.Type.KeyPress:
                self._release_hold(cancel=True)
                return True

        # Release the original chord even if the preference changed while it was held.
        if self._held_key is not None:
            main_key = key == self._held_key
            if self._modifier_delay.isActive() and not main_key and etype in (QEvent.ShortcutOverride, QEvent.KeyPress):
                self._release_hold()
                return False
            if etype == QEvent.KeyRelease and not event.isAutoRepeat() and (
                    main_key or self._held_modifiers & self._MODIFIERS.get(key, Qt.NoModifier)):
                self._release_hold()
            return main_key
        if etype == QEvent.KeyRelease or event.isAutoRepeat():
            return False
        shortcut = self._voice.shortcut
        vk = event.nativeVirtualKey()
        if shortcut in ("RightAlt", "RightCtrl"):
            if self._right_modifier(event) != shortcut:
                return False
            vk = 0xA3 if shortcut == "RightCtrl" else 0xA5
        elif event.keyCombination() != QKeySequence.fromString(shortcut)[0]:
            return False
        if not self._is_foreground_chat():
            return False
        if etype == QEvent.ShortcutOverride:
            event.accept()
            return True
        if not self._voice.active:
            self._held_key = key
            self._held_modifiers = Qt.NoModifier if shortcut in ("RightAlt", "RightCtrl") else event.modifiers()
            self._held_vk = vk
            # Give Ctrl+C and AltGr typing a chance to claim the key.
            if shortcut == 'RightCtrl' or (shortcut == 'RightAlt' and (
                    event.key() == Qt.Key_AltGr or event.modifiers() & Qt.ControlModifier)):
                self._modifier_delay.start()
            else:
                self._start_hold()
            if sys.platform == "win32" and vk and self._held_key is not None:
                self._watchdog.start()
        return True
