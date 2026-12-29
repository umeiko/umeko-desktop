"""Unit and integration tests for voice input (click-toggle, Right-Alt hold, streaming & HTTP ASR, LLM correction)."""
from __future__ import annotations

import array
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import queue
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from app.controller import Controller
from app.integration import Completion
from app.voice_input import (
    CHUNK_SAMPLES,
    TARGET_SAMPLE_RATE,
    VoiceHotkeyFilter,
    VoiceInputController,
    convert_audio_to_pcm16_16k,
    is_right_alt_key,
    is_right_ctrl_key,
    join_segments,
    pcm16_rms,
    wav_bytes_from_pcm16,
)

APP = QApplication.instance() or QApplication([])
ROOT = Path(__file__).resolve().parents[1]


def tone_pcm16(seconds: float, amplitude: int = 8000, freq: float = 440.0) -> bytes:
    n = int(TARGET_SAMPLE_RATE * seconds)
    samples = array.array(
        "h",
        (int(amplitude * math.sin(2.0 * math.pi * freq * i / TARGET_SAMPLE_RATE)) for i in range(n)),
    )
    if sys.byteorder == "big":
        samples.byteswap()
    return samples.tobytes()


def silence_pcm16(seconds: float) -> bytes:
    return b"\x00\x00" * int(TARGET_SAMPLE_RATE * seconds)


def right_alt_event(event_type, auto_repeat=False):
    if sys.platform == "win32":
        scancode, virtual_key = 0x138, 0xA5
    elif sys.platform == "darwin":
        scancode, virtual_key = 0, 0x3D
    else:
        scancode, virtual_key = 108, 0xFFEA
    return QKeyEvent(event_type, Qt.Key.Key_Alt, Qt.KeyboardModifier.NoModifier,
                     scancode, virtual_key, 0, "", auto_repeat)


class FakeMic:
    def __init__(self, on_chunk, on_err):
        self.on_chunk = on_chunk
        self.on_err = on_err
        self.started = False
        self.stopped = False
        self.device_id = ""

    def start(self, device_id=""):
        self.device_id = device_id
        self.started = True

    def feed(self, pcm16: bytes):
        step = CHUNK_SAMPLES * 2
        for off in range(0, len(pcm16), step):
            self.on_chunk(pcm16[off : off + step])

    def stop(self):
        self.stopped = True


class FakeStreamingSession:
    def __init__(self, partials, final_text):
        self.partials = list(partials)
        self.final_text = final_text
        self.started_rate = None
        self.pushed_bytes = 0
        self.finished = False
        self.cancelled = False
        self.closed = False
        self._push_count = 0

    def start(self, sample_rate=16000):
        self.started_rate = sample_rate

    def push(self, pcm16: bytes):
        self.pushed_bytes += len(pcm16)
        idx = self._push_count
        self._push_count += 1
        if idx < len(self.partials):
            return {"text": self.partials[idx], "revision": idx + 1}
        return None

    def finish(self):
        self.finished = True
        return self.final_text

    def cancel(self):
        self.cancelled = True

    def close(self):
        self.closed = True


def spin_until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        APP.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    APP.processEvents()
    return predicate()


class VoiceInputTests(unittest.TestCase):
    def test_chunked_recording_keeps_start_selection_when_live_asr_changes(self):
        """Every chunk uses the recording-start snapshot, even after a save."""
        voice = VoiceInputController.__new__(VoiceInputController)
        calls = []
        live = {"providerId": "asr-a", "model": "model-a"}
        voice.c = SimpleNamespace(gateway=SimpleNamespace(store=SimpleNamespace(data={"multimodal": {
            "transcription": live,
        }})))
        voice._workerPartial = SimpleNamespace(emit=lambda *_: None)

        selected = ({"id": "asr-a", "name": "A", "api": "plugin"}, "model-a", {"toolEnabled": True})
        audio = queue.Queue()
        audio.put(tone_pcm16(0.20))
        audio.put(bytes(32000))
        audio.put(tone_pcm16(0.20))
        audio.put(None)

        def fake_transcribe(_gateway, _audio, *, selected=None, **_kwargs):
            calls.append((selected[0]["id"], selected[1]))
            # Simulate a settings save while this recording is being processed.
            live.update(providerId="asr-b", model="model-b")
            return {"text": "固定供应商", "provider": "A", "model": "model-a"}

        with patch("app.voice_input.transcribe", side_effect=fake_transcribe):
            result = voice._run_chunked_session("session", audio, threading.Event(), selected)

        self.assertEqual(result.count("固定供应商"), 2)
        self.assertEqual(calls, [("asr-a", "model-a")] * 2)

    def test_audio_helpers_and_resampling(self):
        # 48 kHz stereo float32 -> 16 kHz mono int16
        frames = 480
        stereo = array.array("f")
        for i in range(frames):
            v = 0.5 * math.sin(2.0 * math.pi * 440.0 * i / 48000.0)
            stereo.append(v)
            stereo.append(v)
        pcm = convert_audio_to_pcm16_16k(stereo.tobytes(), 48000, 2, "float32")
        self.assertEqual(len(pcm), 160 * 2)
        self.assertGreater(pcm16_rms(pcm), 0.2)
        wav = wav_bytes_from_pcm16(pcm)
        self.assertTrue(wav.startswith(b"RIFF") and b"WAVE" in wav[:16])
        self.assertEqual(join_segments(["你好", "世界"], "hello"), "你好世界hello")
        self.assertEqual(join_segments(["hello"], "world"), "hello world")

    def test_custom_hold_shortcut_and_release_boundaries(self):
        voice = SimpleNamespace(shortcut='Ctrl+Shift+M', active=False)
        calls = []
        voice.beginHold = lambda target: calls.append(target)
        voice.endHold = lambda: calls.append('end')
        voice.cancel = lambda: calls.append('cancel')
        window = SimpleNamespace(property=lambda name: {'page': 'chat', 'voiceInputDestination': 'side'}.get(name))
        hk = VoiceHotkeyFilter(APP, window, voice)
        APP.removeEventFilter(hk)
        chord = Qt.ControlModifier | Qt.ShiftModifier

        def send(key, modifiers=Qt.NoModifier, kind=QEvent.KeyPress, repeat=False):
            return hk.eventFilter(APP, QKeyEvent(kind, key, modifiers, '', repeat))

        with patch.object(hk, '_is_foreground_chat', return_value=True):
            self.assertFalse(hk.eventFilter(APP, right_alt_event(QEvent.KeyPress)))
            self.assertFalse(send(Qt.Key_M))
            self.assertFalse(send(Qt.Key_M, Qt.ControlModifier))
            self.assertTrue(send(Qt.Key_M, chord))
            self.assertTrue(send(Qt.Key_M, chord, repeat=True))
            self.assertFalse(send(Qt.Key_X, chord, QEvent.KeyRelease))
            self.assertEqual(calls, ['side'])
            self.assertTrue(send(Qt.Key_M, chord, QEvent.KeyRelease, repeat=True))
            voice.shortcut = 'F8'
            self.assertTrue(send(Qt.Key_M, Qt.NoModifier, QEvent.KeyRelease))
            self.assertTrue(send(Qt.Key_F8))
            hk._on_focus_window(None)
            self.assertTrue(send(Qt.Key_F8))
            self.assertTrue(send(Qt.Key_Escape))
            voice.shortcut = 'Ctrl+Shift+M'
            self.assertTrue(send(Qt.Key_M, chord))
            send(Qt.Key_Shift, Qt.ControlModifier, QEvent.KeyRelease)
            send(Qt.Key_M, Qt.NoModifier, QEvent.KeyRelease)
            self.assertEqual(calls, ['side', 'end', 'side', 'end', 'side', 'cancel', 'side', 'end'])
        hk.deleteLater()

    def test_shortcut_validation_and_legacy_defaults(self):
        from app.desktop_preferences import normalize, validate_patch
        self.assertEqual(normalize({})['voiceInputShortcut'], 'RightAlt')
        for value in ('RightAlt', 'RightCtrl', 'F8', 'Ctrl+Shift+M', 'Alt+V', 'Ctrl+Alt+Space',
                      'Ctrl+/', 'Alt+[', 'Ctrl+Shift+?', 'Alt+Num+1', 'Alt++'):
            self.assertEqual(normalize(validate_patch({'voiceInputShortcut': value}))['voiceInputShortcut'], value)
        for value in (None, 0, [], '', 'Ctrl', 'Ctrl+N', 'Ctrl+C', 'F2', 'F25', 'M', 'Shift+A', 'Space', 'Esc', 'F1, F3'):
            with self.assertRaises(ValueError):
                validate_patch({'voiceInputShortcut': value})
            self.assertEqual(normalize({'voiceInputShortcut': value})['voiceInputShortcut'], 'RightAlt')

    def test_shortcut_rejection_names_the_action_or_explains_the_rule(self):
        from app.desktop_preferences import validate_patch, voice_shortcut_error
        for chord, reason in (
            ('Ctrl+N', '新建会话'), ('Ctrl+K', '搜索会话'), ('F2', '重命名会话'),
            ('Ctrl+;', '侧边聊天'), ('Ctrl+,', '打开设置'), ('Ctrl+S', '立即发送消息'),
            ('Ctrl+C', '复制'), ('Ctrl+Shift+V', '终端粘贴'), ('Ctrl+Num++', '放大字体'),
            ('Ctrl+Shift+=', '放大字体'), ('Ctrl+Num+0', '重置字体大小'), ('Ctrl+-', '缩小字体'),
            ('Return', '发送消息'), ('Shift+Return', '换行'), ('Ctrl+Enter', '换行'),
            ('Shift+A', '输入文字'), ('Space', '输入文字'), ('Ctrl', '搭配'), ('CapsLock', '暂不支持'),
        ):
            with self.subTest(chord=chord), self.assertRaises(ValueError) as result:
                validate_patch({'voiceInputShortcut': chord})
            self.assertIn(chord, str(result.exception))
            self.assertIn(reason, str(result.exception))
        self.assertIn('New chat', voice_shortcut_error('Ctrl+N', english=True))
        self.assertNotIn('reserved', voice_shortcut_error('A', english=True))

    def test_right_ctrl_physical_key_and_chords(self):
        self.assertTrue(is_right_ctrl_key(Qt.Key_Control, 0xA3, 0, 'win32'))
        self.assertTrue(is_right_ctrl_key(Qt.Key_Control, 0x11, 0x11D, 'win32'))
        self.assertTrue(is_right_ctrl_key(Qt.Key_Control, 0x11, 0xE01D, 'win32'))
        self.assertFalse(is_right_ctrl_key(Qt.Key_Control, 0x11, 0x1D, 'win32'))
        self.assertFalse(is_right_ctrl_key(Qt.Key_Control, 0xA2, 0x1D, 'win32'))
        self.assertTrue(is_right_ctrl_key(Qt.Key_Meta, 0x3E, 0, 'darwin'))
        self.assertFalse(is_right_ctrl_key(Qt.Key_Meta, 0x3B, 0, 'darwin'))
        self.assertTrue(is_right_ctrl_key(Qt.Key_Control, 0xFFE4, 105, 'linux'))
        self.assertFalse(is_right_ctrl_key(Qt.Key_Control, 0xFFE3, 37, 'linux'))
        voice = SimpleNamespace(shortcut='RightCtrl', active=False)
        calls = []
        voice.beginHold = lambda target: calls.append(target)
        voice.endHold = lambda: calls.append('end')
        window = SimpleNamespace(property=lambda name: {'page': 'chat'}.get(name))
        hk = VoiceHotkeyFilter(APP, window, voice)
        APP.removeEventFilter(hk)
        self.addCleanup(hk.deleteLater)
        with patch.object(hk, '_is_foreground_chat', return_value=True), \
                patch('app.voice_input.sys.platform', 'win32'), patch('app.voice_input._windows_key_down', return_value=True):
            press = QKeyEvent(QEvent.KeyPress, Qt.Key_Control, Qt.ControlModifier, 0x11D, 0x11, 0)
            release = QKeyEvent(QEvent.KeyRelease, Qt.Key_Control, Qt.NoModifier, 0x11D, 0x11, 0)
            self.assertFalse(hk.eventFilter(APP, QKeyEvent(QEvent.KeyPress, Qt.Key_Control, Qt.NoModifier, 0x1D, 0x11, 0)))
            self.assertTrue(hk.eventFilter(APP, press))
            self.assertFalse(hk.eventFilter(APP, QKeyEvent(QEvent.KeyPress, Qt.Key_C, Qt.ControlModifier)))
            self.assertFalse(hk._modifier_delay.isActive())
            hk.eventFilter(APP, release)
            self.assertEqual(calls, [])
            self.assertTrue(hk.eventFilter(APP, press))
            self.assertTrue(spin_until(lambda: bool(calls)))
            self.assertTrue(hk.eventFilter(APP, release))
            self.assertEqual(calls, ['main', 'end'])

    def test_right_alt_with_synthetic_ctrl_and_mixed_release(self):
        calls = []
        voice = SimpleNamespace(shortcut='RightAlt', active=False,
                                beginHold=calls.append, endHold=lambda: calls.append('end'))
        window = SimpleNamespace(property=lambda name: {'page': 'chat'}.get(name))
        hk = VoiceHotkeyFilter(APP, window, voice)
        APP.removeEventFilter(hk)
        self.addCleanup(hk.deleteLater)
        with patch.object(hk, '_is_foreground_chat', return_value=True), \
                patch('app.voice_input.sys.platform', 'win32'), patch('app.voice_input._windows_right_alt_down', return_value=True):
            mods = Qt.ControlModifier | Qt.AltModifier
            left = QKeyEvent(QEvent.KeyPress, Qt.Key_Alt, mods, 0x38, 0x12, 0)
            press = QKeyEvent(QEvent.KeyPress, Qt.Key_AltGr, mods, 0xE038, 0x12, 0)
            release = QKeyEvent(QEvent.KeyRelease, Qt.Key_Alt, Qt.NoModifier, 0xE038, 0x12, 0)
            self.assertFalse(hk.eventFilter(APP, left))
            self.assertTrue(hk.eventFilter(APP, press))
            self.assertFalse(hk.eventFilter(APP, QKeyEvent(QEvent.KeyPress, Qt.Key_Q, mods)))
            self.assertFalse(hk.eventFilter(APP, release))
            self.assertEqual(calls, [])
            self.assertTrue(hk.eventFilter(APP, press))
            self.assertTrue(spin_until(lambda: bool(calls)))
            self.assertTrue(hk.eventFilter(APP, release))
            self.assertEqual(calls, ['main', 'end'])

    def test_right_alt_detection_per_platform(self):
        # Windows: Right Alt only, never Left Alt
        self.assertTrue(is_right_alt_key(int(Qt.Key.Key_Alt), 0xA5, 0x138, "win32"))
        self.assertTrue(is_right_alt_key(int(Qt.Key.Key_Alt), 0x12, 0x138, "win32"))
        self.assertTrue(is_right_alt_key(int(Qt.Key.Key_AltGr), 0xA5, 0x138, "win32"))
        self.assertFalse(is_right_alt_key(int(Qt.Key.Key_Alt), 0xA4, 0x38, "win32"))
        self.assertFalse(is_right_alt_key(int(Qt.Key.Key_Alt), 0x12, 0x38, "win32"))
        # macOS: Right Option (0x3D), never Left Option (0x3A)
        self.assertTrue(is_right_alt_key(int(Qt.Key.Key_Alt), 0x3D, 0, "darwin"))
        self.assertFalse(is_right_alt_key(int(Qt.Key.Key_Alt), 0x3A, 0, "darwin"))
        # Linux: XK_Alt_R (0xFFEA) or scancode 108, never Left Alt (0xFFE9 / scancode 64)
        self.assertTrue(is_right_alt_key(int(Qt.Key.Key_Alt), 0xFFEA, 108, "linux"))
        self.assertTrue(is_right_alt_key(int(Qt.Key.Key_Alt), 0, 108, "linux"))
        self.assertFalse(is_right_alt_key(int(Qt.Key.Key_Alt), 0xFFE9, 64, "linux"))

    def test_click_toggle_streaming_and_llm_correction(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"UMEKO_DATA_DIR": directory}), \
                patch("app.provider_plugins.BundledProviders.sync", return_value=[]):
            controller = Controller(ROOT)
            try:
                self.assertTrue(controller.saveProvider("", "Chat LLM", "anthropic",
                                                        "https://llm.invalid", "fixture-key", "chat-model"))
                llm = controller.transcriptionCorrectionModels[0]
                # Register a fake plugin transcription provider directly in store
                plugin_provider = {
                    "id": "asr-plugin-1", "api": "plugin", "name": "HAIDASS ASR",
                    "pluginId": "haidass-asr", "pluginVersion": "0.1.0",
                    "key": "", "baseUrl": "", "models": [],
                    "generationCapabilities": ["transcription"],
                    "generationOnly": True, "generationModels": ["x-asr-zh-en"],
                }
                controller.store.data["providers"].append(plugin_provider)
                controller.store.save()

                # Reject enabling voice input when no transcription model is selected
                self.assertFalse(controller.saveMultimodalSettings(json.dumps({
                    "transcription": {"providerId": "", "model": "", "voiceInputEnabled": True}
                })))

                self.assertTrue(controller.saveMultimodalSettings(json.dumps({
                    "transcription": {
                        "providerId": "asr-plugin-1",
                        "model": "x-asr-zh-en",
                        "correctionProviderId": llm["providerId"],
                        "correctionModel": llm["model"],
                        "voiceInputEnabled": True,
                    }
                })))

                mics = []
                session = FakeStreamingSession(["你好", "你好 世界"], "你好 世界")
                voice = VoiceInputController(controller, capture_factory=lambda c, e: mics.append(FakeMic(c, e)) or mics[-1])
                self.assertTrue(voice.enabled)

                partials, finals, corrected = [], [], []
                voice.liveTextUpdated.connect(partials.append)
                voice.finalTextReady.connect(lambda t, uid: finals.append((t, uid)))
                voice.correctedTextReady.connect(lambda t, uid: corrected.append((t, uid)))

                from contextlib import contextmanager
                @contextmanager
                def fake_stream(provider_id, model, params):
                    try:
                        yield session
                    finally:
                        session.close()

                with patch.object(controller.gateway.plugins, "transcription_stream", side_effect=fake_stream), \
                        patch.object(controller.gateway, "complete", return_value=Completion(text="你好，世界！")) as complete:
                    # Click 1: start continuous transcription
                    voice.toggleClick()
                    self.assertTrue(voice.listening)
                    self.assertEqual(voice.mode, "toggle")
                    mics[-1].feed(tone_pcm16(0.24))
                    self.assertTrue(spin_until(lambda: len(partials) >= 2))
                    self.assertEqual(partials[-1], "你好 世界")

                    # Changing correction during an active chat and recording only
                    # affects the next recording. No Pi restart or idle wait.
                    controller._view.phase = "running"
                    with patch.object(controller, "_restart_pi") as restart:
                        self.assertTrue(controller.saveMultimodalSettings(json.dumps({
                            "transcription": {"correctionProviderId": "", "correctionModel": ""}
                        })))
                        restart.assert_not_called()
                    self.assertTrue(voice.listening)

                    # Click 2: stop & finalize + async correction
                    voice.toggleClick()
                    self.assertTrue(spin_until(lambda: len(finals) == 1 and len(corrected) == 1))
                    self.assertEqual(finals[0][0], "你好 世界")
                    self.assertEqual(corrected[0][0], "你好，世界！")
                    self.assertEqual(finals[0][1], corrected[0][1])
                    self.assertTrue(session.finished and session.closed)
                    self.assertFalse(voice.active)
                    self.assertEqual(complete.call_args.args[0], llm["model"])
                    session = FakeStreamingSession(["第二次"], "第二次")
                    voice.toggleClick()
                    mics[-1].feed(tone_pcm16(0.24))
                    voice.toggleClick()
                    self.assertTrue(spin_until(lambda: len(finals) == 2 and not voice.active))
                    self.assertEqual(finals[-1][0], "第二次")
                    complete.assert_called_once()
                    self.assertEqual(controller._view.phase, "running")
                    controller._view.phase = "idle"
                voice.close()
            finally:
                controller.close()

    def test_foreground_right_alt_hold_and_deactivate_guard(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"UMEKO_DATA_DIR": directory}), \
                patch("app.provider_plugins.BundledProviders.sync", return_value=[]):
            controller = Controller(ROOT)
            try:
                plugin_provider = {
                    "id": "asr-plugin-2", "api": "plugin", "name": "HAIDASS ASR",
                    "pluginId": "haidass-asr", "pluginVersion": "0.1.0",
                    "key": "", "baseUrl": "", "models": [],
                    "generationCapabilities": ["transcription"],
                    "generationOnly": True, "generationModels": ["x-asr-zh-en"],
                }
                controller.store.data["providers"].append(plugin_provider)
                controller.store.save()
                self.assertTrue(controller.saveMultimodalSettings(json.dumps({
                    "transcription": {"providerId": "asr-plugin-2", "model": "x-asr-zh-en", "voiceInputEnabled": True}
                })))

                mics = []
                session = FakeStreamingSession(["测试右Alt"], "测试右Alt松手停止")
                voice = VoiceInputController(controller, capture_factory=lambda c, e: mics.append(FakeMic(c, e)) or mics[-1])
                finals = []
                voice.finalTextReady.connect(lambda t, uid: finals.append(t))

                class FakeWindow:
                    def property(self, name):
                        return "chat" if name == "page" else None

                hk = VoiceHotkeyFilter(APP, FakeWindow(), voice)
                APP.removeEventFilter(hk)

                from contextlib import contextmanager
                @contextmanager
                def fake_stream(provider_id, model, params):
                    try:
                        yield session
                    finally:
                        session.close()

                with patch.object(controller.gateway.plugins, "transcription_stream", side_effect=fake_stream), \
                        patch.object(hk, "_is_foreground_chat", return_value=True), \
                        patch("app.voice_input._windows_right_alt_down", return_value=True):
                    # Left Alt must NOT trigger
                    left_press = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Alt, Qt.KeyboardModifier.NoModifier, 0x38, 0xA4, 0)
                    self.assertFalse(hk.eventFilter(APP, left_press))
                    self.assertFalse(voice.listening)

                    # Right Alt press triggers hold mode
                    right_press = right_alt_event(QEvent.Type.KeyPress)
                    self.assertTrue(hk.eventFilter(APP, right_press))
                    self.assertTrue(voice.listening)
                    self.assertEqual(voice.mode, "hold")
                    mics[-1].feed(tone_pcm16(0.18))

                    # Auto-repeat is swallowed without restarting
                    repeat = right_alt_event(QEvent.Type.KeyPress, auto_repeat=True)
                    self.assertTrue(hk.eventFilter(APP, repeat))
                    self.assertEqual(len(mics), 1)

                    # Right Alt release stops and finishes
                    right_release = right_alt_event(QEvent.Type.KeyRelease)
                    self.assertTrue(hk.eventFilter(APP, right_release))
                    self.assertTrue(spin_until(lambda: len(finals) == 1))
                    self.assertEqual(finals[0], "测试右Alt松手停止")
                    self.assertFalse(voice.active)

                # Background (not foreground) Right Alt must NOT trigger
                with patch.object(hk, "_is_foreground_chat", return_value=False):
                    right_press = right_alt_event(QEvent.Type.KeyPress)
                    self.assertFalse(hk.eventFilter(APP, right_press))
                    self.assertFalse(voice.listening)
                voice.close()
            finally:
                controller.close()

    def test_openai_http_continuous_transcription_route(self):
        calls = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = self.rfile.read(length)
                calls.append((self.path, self.headers.get("Content-Type", ""), len(body)))
                payload = json.dumps({"text": f"分段{len(calls)}"}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"UMEKO_DATA_DIR": directory}), \
                    patch("app.provider_plugins.BundledProviders.sync", return_value=[]):
                controller = Controller(ROOT)
                try:
                    self.assertTrue(controller.saveCustomMultimodalProvider("transcription", json.dumps({
                        "name": "Local Whisper", "baseUrl": f"http://127.0.0.1:{port}/v1",
                        "key": "sk-test", "model": "whisper-1",
                    })))
                    provider_id = controller.multimodalProviders[0]["id"]
                    self.assertTrue(controller.saveMultimodalSettings(json.dumps({
                        "transcription": {"providerId": provider_id, "model": "whisper-1", "voiceInputEnabled": True}
                    })))

                    mics = []
                    voice = VoiceInputController(controller, capture_factory=lambda c, e: mics.append(FakeMic(c, e)) or mics[-1])
                    partials, finals = [], []
                    voice.liveTextUpdated.connect(partials.append)
                    voice.finalTextReady.connect(lambda t, uid: finals.append(t))

                    voice.toggleClick()
                    # Segment 1 speech + 1.0s pause triggers continuous segment commit
                    mics[-1].feed(tone_pcm16(0.4) + silence_pcm16(1.0))
                    self.assertTrue(spin_until(lambda: len(partials) >= 1))
                    # Segment 2 speech + stop
                    mics[-1].feed(tone_pcm16(0.4))
                    voice.toggleClick()
                    self.assertTrue(spin_until(lambda: len(finals) == 1))
                    self.assertGreaterEqual(len(calls), 2)
                    self.assertEqual(finals[0].count("分段"), 2)
                    self.assertEqual(calls[0][0], "/v1/audio/transcriptions")
                    self.assertIn("multipart/form-data", calls[0][1])
                    voice.close()
                finally:
                    controller.close()
        finally:
            server.shutdown()
            server.server_close()

    def test_microphone_selection_live_test_and_permission_guard(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"UMEKO_DATA_DIR": directory}), \
                patch("app.provider_plugins.BundledProviders.sync", return_value=[]):
            controller = Controller(ROOT)
            try:
                toasts = []
                controller.toast.connect(toasts.append)
                mics = []
                fake_devices = [{"id": "bWljLTE=", "label": "USB Condenser Mic"}]
                voice = VoiceInputController(
                    controller,
                    capture_factory=lambda c, e: mics.append(FakeMic(c, e)) or mics[-1],
                    device_lister=lambda: fake_devices,
                )
                # Device list starts with system default + listed mics
                devices = voice.audioInputDevices
                self.assertEqual(devices[0]["id"], "")
                self.assertEqual(devices[1]["id"], "bWljLTE=")
                self.assertEqual(devices[1]["label"], "USB Condenser Mic")

                # Persist selected microphoneId even without transcription model
                self.assertTrue(controller.saveMultimodalSettings(json.dumps({
                    "transcription": {"microphoneId": "bWljLTE="}
                })))
                self.assertEqual(controller.multimodalPreferences["transcription"]["microphoneId"], "bWljLTE=")

                # Mic test works independently, receives selected device_id, and measures live audio level
                voice.toggleMicTest("bWljLTE=")
                self.assertTrue(voice.testingMic)
                self.assertEqual(mics[-1].device_id, "bWljLTE=")
                mics[-1].feed(tone_pcm16(0.12))
                self.assertGreater(voice.testLevel, 0.2)
                self.assertEqual(voice.testStatus, "已检测到声音输入")
                voice.toggleMicTest("bWljLTE=")
                self.assertFalse(voice.testingMic)
                self.assertEqual(voice.testLevel, 0.0)

                # Permission denial uses bound method callback and resets cleanly
                def request(permission, receiver, callback):
                    self.assertIs(callback.__self__, receiver)
                    callback(SimpleNamespace(status=lambda: Qt.PermissionStatus.Denied))

                fake_app = SimpleNamespace(
                    checkPermission=lambda _: Qt.PermissionStatus.Undetermined,
                    requestPermission=request,
                )
                with patch("app.voice_input.QApplication.instance", return_value=fake_app):
                    voice.toggleMicTest("bWljLTE=")
                self.assertFalse(voice.testingMic)
                self.assertTrue(any("麦克风" in t or "microphone" in t.lower() for t in toasts))
                voice.close()
            finally:
                controller.close()

    def test_truncated_correction_does_not_overwrite_transcript(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"UMEKO_DATA_DIR": directory}), \
                patch("app.provider_plugins.BundledProviders.sync", return_value=[]):
            controller = Controller(ROOT)
            try:
                self.assertTrue(controller.saveProvider("", "Chat LLM", "openai",
                                                        "https://llm.invalid", "fixture-key", "chat-model"))
                llm = controller.transcriptionCorrectionModels[0]
                controller.store.data["providers"].append({
                    "id": "asr-trunc", "api": "plugin", "name": "HAIDASS ASR",
                    "pluginId": "haidass-asr", "pluginVersion": "0.1.2",
                    "key": "", "baseUrl": "", "models": [],
                    "generationCapabilities": ["transcription"],
                    "generationOnly": True, "generationModels": ["haidass-asr-zh-en"],
                })
                controller.store.save()
                self.assertTrue(controller.saveMultimodalSettings(json.dumps({
                    "transcription": {
                        "providerId": "asr-trunc", "model": "haidass-asr-zh-en",
                        "correctionProviderId": llm["providerId"], "correctionModel": llm["model"],
                        "voiceInputEnabled": True,
                    }
                })))
                mics = []
                session = FakeStreamingSession(["完整原句"], "完整原句")
                voice = VoiceInputController(controller, capture_factory=lambda c, e: mics.append(FakeMic(c, e)) or mics[-1])
                finals, corrected = [], []
                voice.finalTextReady.connect(lambda t, uid: finals.append(t))
                voice.correctedTextReady.connect(lambda t, uid: corrected.append(t))

                from contextlib import contextmanager
                @contextmanager
                def fake_stream(provider_id, model, params):
                    yield session

                with patch.object(controller.gateway.plugins, "transcription_stream", side_effect=fake_stream), \
                        patch.object(controller.gateway, "complete", return_value=Completion(text="截断半", finish_reason="length")):
                    voice.toggleClick()
                    mics[-1].feed(tone_pcm16(0.18))
                    voice.toggleClick()
                    self.assertTrue(spin_until(lambda: len(finals) == 1 and not voice.statusText))
                self.assertEqual(finals[0], "完整原句")
                self.assertEqual(corrected, [])

                # Correction gateway failure preserves transcript and emits a light toast notice
                toasts = []
                controller.toast.connect(toasts.append)
                session2 = FakeStreamingSession(["保留原文"], "保留原文")
                @contextmanager
                def fake_stream2(provider_id, model, params):
                    yield session2

                with patch.object(controller.gateway.plugins, "transcription_stream", side_effect=fake_stream2), \
                        patch.object(controller.gateway, "complete", side_effect=RuntimeError("gateway down")):
                    voice.toggleClick()
                    mics[-1].feed(tone_pcm16(0.18))
                    voice.toggleClick()
                    self.assertTrue(spin_until(lambda: len(finals) == 2 and any(
                        "已保留原转写" in t or "kept original text" in t for t in toasts
                    )))
                self.assertEqual(finals[1], "保留原文")
                self.assertEqual(corrected, [])
                voice.close()
            finally:
                controller.close()


if __name__ == "__main__":
    unittest.main()
