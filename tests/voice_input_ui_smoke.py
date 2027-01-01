"""End-to-end QML voice input for settings, main chat and side chat."""
from __future__ import annotations

import array
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import threading
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ["UMEKO_LANGUAGE"] = "zh"

from PySide6.QtCore import QEvent, QEventLoop, QMetaObject, QObject, QPointF, QTimer, Qt
from PySide6.QtGui import QKeyEvent, QKeySequence
from PySide6.QtTest import QTest
from app.integration import Completion
from app.voice_input import CHUNK_SAMPLES, TARGET_SAMPLE_RATE

ART_DIR = Path(os.environ.get("UMEKO_VOICE_ARTIFACT_DIR", ROOT / "build" / "voice-input-ui"))
ART_DIR.mkdir(parents=True, exist_ok=True)


def find(window, name, *, required=True):
    stack = [window.contentItem()]
    while stack:
        item = stack.pop()
        if item.objectName() == name:
            return item
        stack.extend(item.childItems())
    if required:
        raise AssertionError("Missing QML item: " + name)


def transcription_visible(window):
    # The settings shortcut first navigates, then loads the transcription controls.
    toggle = find(window, "transcriptionVoiceInputToggle", required=False)
    return toggle is not None and toggle.isVisible()


def until(predicate, timeout_ms=10000):
    if predicate():
        return
    loop = QEventLoop()
    tick = QTimer()
    tick.setInterval(10)
    tick.timeout.connect(lambda: loop.quit() if predicate() else None)
    deadline = QTimer()
    deadline.setSingleShot(True)
    deadline.timeout.connect(loop.quit)
    tick.start()
    deadline.start(timeout_ms)
    loop.exec()
    tick.stop()
    deadline.stop()
    assert predicate(), "Condition timed out"


def snap(window, path: Path):
    loop = QEventLoop()
    QTimer.singleShot(250, loop.quit)
    window.requestUpdate()
    loop.exec()
    assert window.grabWindow().save(str(path)), f"Failed to save {path}"


def tone_pcm16(seconds=0.24):
    n = int(TARGET_SAMPLE_RATE * seconds)
    samples = array.array("h", (int(8000 * math.sin(2.0 * math.pi * 440.0 * i / TARGET_SAMPLE_RATE)) for i in range(n)))
    if sys.byteorder == "big":
        samples.byteswap()
    return samples.tobytes()


def right_alt_event(event_type):
    if sys.platform == "win32":
        scancode, virtual_key = 0x138, 0xA5
    elif sys.platform == "darwin":
        scancode, virtual_key = 0, 0x3D
    else:
        scancode, virtual_key = 108, 0xFFEA
    return QKeyEvent(event_type, Qt.Key.Key_Alt, Qt.KeyboardModifier.NoModifier,
                     scancode, virtual_key, 0)


class FakeMic:
    def __init__(self, on_chunk, on_err):
        self.on_chunk = on_chunk
        self.stopped = False

    def start(self):
        pass

    def feed(self, pcm16: bytes):
        step = CHUNK_SAMPLES * 2
        for off in range(0, len(pcm16), step):
            self.on_chunk(pcm16[off : off + step])

    def stop(self):
        self.stopped = True


class FakeStream:
    def __init__(self, partials, final_text):
        self.partials = list(partials)
        self.final_text = final_text
        self.idx = 0

    def start(self, sample_rate=16000):
        pass

    def push(self, pcm16: bytes):
        i = self.idx
        self.idx += 1
        if i < len(self.partials):
            return {"text": self.partials[i], "revision": i + 1}
        return None

    def finish(self):
        return self.final_text

    def cancel(self):
        pass

    def close(self):
        pass


def main():
    with tempfile.TemporaryDirectory() as profile, patch.dict(os.environ, {"UMEKO_DATA_DIR": profile}), \
            patch("app.provider_plugins.BundledProviders.sync", return_value=[]):
        from main import create_application
        app, engine, backend = create_application()
        window = engine.rootObjects()[0]
        try:
            window.resize(1320, 900)
            window.setProperty("page", "chat")
            until(lambda: find(window, "voiceInputButton").isVisible())
            prompt = find(window, "promptInput")
            prompt.setProperty("text", "原有草稿")
            assert find(window, "voiceUnavailableBadge").isVisible()
            microphone = find(window, "voiceInputArea")
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                             microphone.mapToScene(microphone.boundingRect().center()).toPoint())
            deploy = find(window, "openVoiceSetup")
            until(deploy.isVisible)
            snap(window, ART_DIR / "umeko_voice_setup_popup.png")
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                             deploy.mapToScene(deploy.boundingRect().center()).toPoint())
            dialog = window.findChild(QObject, "localCapabilitiesDialog")
            assert dialog is not None
            until(lambda: dialog.property("opened"))
            assert dialog.property("packageId") == "speech-input"
            draft = prompt.property("text")
            assert draft == "原有草稿"
            snap(window, ART_DIR / "umeko_voice_setup_capabilities.png")
            assert QMetaObject.invokeMethod(dialog, "close")
            until(lambda: not dialog.property("visible"))
            assert not deploy.isVisible() and not backend.voiceInput.active and not backend.busy
            backend.sideChat.open()
            side_pane = find(window, "webPane")
            until(lambda: side_pane.property("opened") and not side_pane.property("moving"))
            side_mic = find(window, "sideVoiceInputArea")
            assert find(window, "sideVoiceUnavailableBadge").isVisible()
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                             side_mic.mapToScene(side_mic.boundingRect().center()).toPoint())
            side_setup = find(window, "sideVoiceSettings")
            until(side_setup.isVisible)
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                             side_setup.mapToScene(side_setup.boundingRect().center()).toPoint())
            until(lambda: window.property("page") == "settings" and transcription_visible(window))
            window.setProperty("page", "chat")
            if side_pane.property("opened"):
                assert QMetaObject.invokeMethod(find(window, "closeSidePaneButton"), "clicked")
            until(lambda: not side_pane.property("opened"))
            assert prompt.property("text") == draft
            prompt.setProperty("text", "")
            # Configure a chat LLM for optional correction + a plugin transcription model
            assert backend.saveProvider("", "Chat LLM", "openai", "http://127.0.0.1:9/v1", "sk-test", "gpt-test")
            llm = backend.transcriptionCorrectionModels[0]
            backend.store.data["providers"].append({
                "id": "haidass-asr-local", "api": "plugin", "name": "HAIDASS ASR (Local)",
                "pluginId": "haidass-asr", "pluginVersion": "0.1.0",
                "key": "", "baseUrl": "", "models": [],
                "generationCapabilities": ["transcription"],
                "generationOnly": True, "generationModels": ["x-asr-zh-en-480ms"],
            })
            backend.store.save()
            backend.changed.emit()

            # 1. Open Multimodal -> Transcription settings, select model & toggle voice input ON
            window.setProperty("page", "settings")
            window.setProperty("settingsTab", 13)
            until(lambda: find(window, "multimodalCategory_transcription").isVisible())
            assert QMetaObject.invokeMethod(find(window, "multimodalCategory_transcription"), "clicked")
            until(lambda: transcription_visible(window))

            # A running chat must not block voice settings or shortcut recording.
            backend._view.phase = "running"
            backend.chatChanged.emit()
            key_button = find(window, "voiceShortcutButton")
            assert QMetaObject.invokeMethod(key_button, "clicked")
            until(lambda: key_button.property("recordingVoiceShortcut"))
            QTest.keyClick(window, Qt.Key_N, Qt.ControlModifier)
            assert window.property("page") == "settings" and key_button.property("recordingVoiceShortcut")
            assert backend.desktopSettings["voiceInputShortcut"] == "RightAlt"
            hint = find(window, "voiceShortcutHint")
            shortcut = QKeySequence.fromString("Ctrl+N").toString(QKeySequence.NativeText)
            assert shortcut in hint.property("text") and "新建会话" in hint.property("text")
            QTest.keyClick(window, Qt.Key_A)
            assert "输入文字" in hint.property("text") and "保留" not in hint.property("text")
            QTest.keyClick(window, Qt.Key_Shift)
            assert "搭配" in hint.property("text") and key_button.property("recordingVoiceShortcut")
            QTest.keyClick(window, Qt.Key_M, Qt.ControlModifier | Qt.ShiftModifier)
            until(lambda: backend.desktopSettings["voiceInputShortcut"] == "Ctrl+Shift+M")
            assert not key_button.property("recordingVoiceShortcut")
            assert not key_button.property("shortcutError")
            assert key_button.property("text") == backend.voiceInput.shortcutLabel
            assert QMetaObject.invokeMethod(key_button, "clicked")
            QTest.keyClick(window, Qt.Key_Escape)
            assert window.property("page") == "settings" and not key_button.property("recordingVoiceShortcut")
            assert backend.desktopSettings["voiceInputShortcut"] == "Ctrl+Shift+M"
            assert QMetaObject.invokeMethod(find(window, "voiceShortcutReset"), "clicked")
            until(lambda: backend.desktopSettings["voiceInputShortcut"] == "RightAlt")

            def right_ctrl(kind):
                key, scan, vk = (Qt.Key_Control, 0x11D, 0x11) if sys.platform == "win32" else (
                    (Qt.Key_Meta, 0, 0x3E) if sys.platform == "darwin" else (Qt.Key_Control, 105, 0xFFE4))
                return QKeyEvent(kind, key, Qt.NoModifier, scan, vk, 0)

            assert QMetaObject.invokeMethod(key_button, "clicked")
            for kind in (QEvent.KeyPress, QEvent.KeyRelease):
                app.sendEvent(window, right_ctrl(kind))
            assert backend.desktopSettings["voiceInputShortcut"] == "RightCtrl"
            assert key_button.property("text") == "Right Ctrl"
            assert QMetaObject.invokeMethod(key_button, "clicked")
            for kind in (QEvent.KeyPress, QEvent.KeyRelease):
                app.sendEvent(window, right_alt_event(kind))
            assert not key_button.property("recordingVoiceShortcut")
            assert backend.desktopSettings["voiceInputShortcut"] == "RightAlt"

            assert backend.saveMultimodalSettings(json.dumps({
                "transcription": {
                    "providerId": "haidass-asr-local",
                    "model": "x-asr-zh-en-480ms",
                    "correctionProviderId": llm["providerId"],
                    "correctionModel": llm["model"],
                    "voiceInputEnabled": True,
                }
            }))
            until(lambda: find(window, "transcriptionVoiceInputToggle").property("checked") is True)
            assert backend._view.phase == "running"
            backend._view.phase = "idle"
            backend.chatChanged.emit()
            until(lambda: find(window, "transcriptionMicrophonePicker").isVisible())
            until(lambda: find(window, "transcriptionMicTestButton").isVisible())
            until(lambda: find(window, "transcriptionMicLevelBar").isVisible())

            # Exercise live mic test in settings UI so the level bar & status render cleanly in the screenshot
            test_mics = []
            backend.voiceInput._device_lister = lambda: [{"id": "dXNiLW1pYw==", "label": "USB Studio Microphone"}]
            backend.voiceInput.refreshAudioDevices()
            backend.voiceInput._capture_factory = lambda c, e: test_mics.append(FakeMic(c, e)) or test_mics[-1]
            backend.voiceInput.toggleMicTest("dXNiLW1pYw==")
            until(lambda: backend.voiceInput.testingMic)
            test_mics[-1].feed(tone_pcm16(0.12))
            until(lambda: backend.voiceInput.testLevel > 0.2)
            snap(window, ART_DIR / "umeko_transcription_settings.png")
            backend.voiceInput.stopMicTest()
            until(lambda: not backend.voiceInput.testingMic)

            # 2. Switch to chat page and verify mic button is visible
            window.setProperty("page", "chat")
            until(lambda: find(window, "voiceInputButton").isVisible())
            assert not find(window, "voiceUnavailableBadge").isVisible()
            snap(window, ART_DIR / "umeko_chat_voice_idle.png")

            # 3. Route 1: Click mic -> stream partials -> capture recording UI -> click stop -> verify final + correction
            mics = []
            backend.voiceInput._capture_factory = lambda c, e: mics.append(FakeMic(c, e)) or mics[-1]
            stream1 = FakeStream(["今天下午三点", "今天下午三点开会"], "今天下午三点开会")

            @contextmanager
            def fake_stream1(provider_id, model, params):
                yield stream1

            prompt = find(window, "promptInput")
            prompt.setProperty("text", "请帮我记录：")
            prompt.setProperty("cursorPosition", len("请帮我记录："))

            with patch.object(backend.gateway.plugins, "transcription_stream", side_effect=fake_stream1), \
                    patch.object(backend.gateway, "complete", return_value=Completion(text="今天下午三点开会。")):
                backend.voiceInput.toggleClick()
                until(lambda: backend.voiceInput.listening)
                mics[-1].feed(tone_pcm16(0.24))
                until(lambda: prompt.property("text") == "请帮我记录：今天下午三点开会")
                snap(window, ART_DIR / "umeko_chat_voice_recording.png")

                backend.voiceInput.toggleClick()
                until(lambda: not backend.voiceInput.active and prompt.property("text") == "请帮我记录：今天下午三点开会。")

            # Send before any partial text, wait for correction, and send exactly once.
            stream1 = FakeStream([], "本周五开会")
            correcting, resume = threading.Event(), threading.Event()
            def correct(*args, **kwargs):
                correcting.set()
                assert resume.wait(8)
                return Completion(text="本周五开会。")

            prompt.setProperty("text", "")
            with patch.object(backend.gateway.plugins, "transcription_stream", side_effect=fake_stream1), \
                    patch.object(backend.gateway, "complete", side_effect=correct), \
                    patch.object(backend, "_send", return_value=True) as sent:
                backend.voiceInput.toggleClick()
                mics[-1].feed(tone_pcm16())
                button = find(window, "sendArea")
                QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                                 button.mapToScene(button.boundingRect().center()).toPoint())
                assert mics[-1].stopped and not backend.voiceInput.listening
                until(lambda: correcting.is_set() and prompt.property("text") == "本周五开会")
                assert backend.voiceInput.processing
                prompt.forceActiveFocus()
                QTest.keyClick(window, Qt.Key_Return)
                sent.assert_not_called()
                resume.set()
                until(lambda: not backend.voiceInput.active and sent.called)
                sent.assert_called_once_with("本周五开会。")

            # A draft edited during correction belongs to the user. Late results
            # must neither overwrite nor send it, even if Send came first.
            correcting.clear()
            resume.clear()
            stream1 = FakeStream(["周五"], "周五开会")
            prompt.setProperty("text", "")
            with patch.object(backend.gateway.plugins, "transcription_stream", side_effect=fake_stream1), \
                    patch.object(backend.gateway, "complete", side_effect=correct), \
                    patch.object(backend, "_send", return_value=True) as sent:
                backend.voiceInput.toggleClick()
                mics[-1].feed(tone_pcm16())
                until(lambda: prompt.property("text") == "周五")
                QTest.keyClick(window, Qt.Key_Return)
                until(lambda: correcting.is_set() and prompt.property("text") == "周五开会")
                prompt.setProperty("text", "改到周六")
                resume.set()
                until(lambda: not backend.voiceInput.active)
                assert prompt.property("text") == "改到周六"
                sent.assert_not_called()

            # Escape cancels the pending send even if the model replies late.
            correcting.clear()
            resume.clear()
            stream1 = FakeStream([], "周五开会")
            prompt.setProperty("text", "")
            with patch.object(backend.gateway.plugins, "transcription_stream", side_effect=fake_stream1), \
                    patch.object(backend.gateway, "complete", side_effect=correct), \
                    patch.object(backend, "_send", return_value=True) as sent:
                backend.voiceInput.toggleClick()
                mics[-1].feed(tone_pcm16())
                QTest.keyClick(window, Qt.Key_Return)
                until(lambda: correcting.is_set() and prompt.property("text") == "周五开会")
                QTest.keyClick(window, Qt.Key_Escape)
                resume.set()
                until(lambda: not backend.voiceInput._worker_thread.is_alive())
                assert not backend.voiceInput.active and prompt.property("text") == "周五开会"
                sent.assert_not_called()

            # A failed correction keeps a draft and never sends the raw words.
            stream1 = FakeStream([], "请人工确认")
            prompt.setProperty("text", "")
            with patch.object(backend.gateway.plugins, "transcription_stream", side_effect=fake_stream1), \
                    patch.object(backend.gateway, "complete", side_effect=RuntimeError("fixture error")), \
                    patch.object(backend, "_send", return_value=True) as sent:
                backend.voiceInput.toggleClick()
                mics[-1].feed(tone_pcm16())
                QTest.keyClick(window, Qt.Key_Return)
                until(lambda: not backend.voiceInput.active)
                assert prompt.property("text") == "请人工确认"
                sent.assert_not_called()

            # Right Ctrl works while held, with no correction and a pre-existing draft.
            assert backend.saveDesktopSettings('{"voiceInputShortcut":"RightCtrl"}')
            assert backend.saveMultimodalSettings('{"transcription":{"correctionProviderId":"","correctionModel":""}}')
            stream1 = FakeStream(["测试"], "测试结束")
            prompt.setProperty("text", "前缀：")
            prompt.setProperty("cursorPosition", 3)
            with patch.object(backend.gateway.plugins, "transcription_stream", side_effect=fake_stream1), \
                    patch.object(backend._voice_hotkey, "_is_foreground_chat", return_value=True), \
                    patch("app.voice_input._windows_key_down", return_value=True), \
                    patch.object(backend, "_send", return_value=True) as sent:
                app.sendEvent(window, right_ctrl(QEvent.KeyPress))
                until(lambda: backend.voiceInput.listening)
                mics[-1].feed(tone_pcm16())
                until(lambda: prompt.property("text") == "前缀：测试")
                QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                                 button.mapToScene(button.boundingRect().center()).toPoint())
                app.sendEvent(window, right_ctrl(QEvent.KeyRelease))
                until(lambda: not backend.voiceInput.active and sent.called)
                sent.assert_called_once_with("前缀：测试结束")
            assert backend.saveDesktopSettings('{"voiceInputShortcut":"RightAlt"}')
            assert backend.saveMultimodalSettings(json.dumps({"transcription": {
                "correctionProviderId": llm["providerId"], "correctionModel": llm["model"]}}))

            # 4. Right Alt still transcribes with the button hidden.
            assert backend.saveDesktopSettings('{"showVoiceInputButton":false}')
            until(lambda: not find(window, "voiceInputButton").isVisible())
            stream2 = FakeStream(["右Alt语音测试"], "右Alt语音测试完成")

            @contextmanager
            def fake_stream2(provider_id, model, params):
                yield stream2

            prompt.setProperty("text", "")
            hk = backend._voice_hotkey
            with patch.object(backend.gateway.plugins, "transcription_stream", side_effect=fake_stream2), \
                    patch.object(hk, "_is_foreground_chat", return_value=True), \
                    patch("app.voice_input._windows_right_alt_down", return_value=True):
                press = right_alt_event(QEvent.Type.KeyPress)
                assert hk.eventFilter(app, press) is True
                until(lambda: backend.voiceInput.listening and backend.voiceInput.mode == "hold")
                mics[-1].feed(tone_pcm16(0.18))
                until(lambda: prompt.property("text") == "右Alt语音测试")

                release = right_alt_event(QEvent.Type.KeyRelease)
                assert hk.eventFilter(app, release) is True
                until(lambda: not backend.voiceInput.active and prompt.property("text") == "右Alt语音测试完成")

                assert backend.saveDesktopSettings('{"voiceInputShortcut":"Ctrl+Shift+M"}')
                assert not hk.eventFilter(app, press)
                stream2 = FakeStream(["自定义快捷键"], "自定义快捷键完成")
                prompt.setProperty("text", "")
                chord = Qt.ControlModifier | Qt.ShiftModifier
                QTest.keyPress(window, Qt.Key_M, chord)
                until(lambda: backend.voiceInput.listening)
                mics[-1].feed(tone_pcm16(0.18))
                until(lambda: prompt.property("text") == "自定义快捷键")
                QTest.keyRelease(window, Qt.Key_M, chord)
                until(lambda: not backend.voiceInput.active and prompt.property("text") == "自定义快捷键完成")
                assert backend.saveDesktopSettings('{"voiceInputShortcut":"RightAlt"}')

            backend.sideChat.open()
            until(lambda: find(window, "sidePromptInput").hasActiveFocus() if find(window, "webPane").property("opened") else False)
            pane = find(window, "webPane")
            until(lambda: not pane.property("moving"))
            assert not find(window, "sideVoiceInputButton").isVisible()
            assert backend.saveDesktopSettings('{"showVoiceInputButton":true}')
            until(lambda: find(window, "voiceInputButton").isVisible() and find(window, "sideVoiceInputButton").isVisible())
            window.grabWindow()  # Resolve the footer layout before clicking the restored button.
            side_prompt = find(window, "sidePromptInput")
            side_mic = find(window, "sideVoiceInputArea")

            def click_side_mic():
                QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                                 side_mic.mapToScene(side_mic.boundingRect().center()).toPoint())

            prompt.setProperty("text", "主会话草稿")
            side_prompt.setProperty("text", "侧边草稿：替换这里")
            side_prompt.select(len("侧边草稿："), len("侧边草稿：替换这里"))
            side_stream = FakeStream(["侧边识别"], "侧边识别完成")

            @contextmanager
            def fake_side_stream(provider_id, model, params):
                yield side_stream

            with patch.object(backend.gateway.plugins, "transcription_stream", side_effect=fake_side_stream), \
                    patch.object(backend.gateway, "complete", return_value=Completion(text="侧边识别完成。")):
                click_side_mic()
                until(lambda: backend.voiceInput.listening and backend.voiceInput.destination == "side")
                assert find(window, "sideVoiceGlyph").property("name") == "stop"
                assert find(window, "voiceGlyph").property("name") == "mic"
                prompt.forceActiveFocus()
                mics[-1].feed(tone_pcm16())
                until(lambda: side_prompt.property("text") == "侧边草稿：侧边识别")
                assert prompt.property("text") == "主会话草稿"
                snap(window, ART_DIR / "umeko_side_voice_recording.png")
                click_side_mic()
                until(lambda: not backend.voiceInput.active and side_prompt.property("text") == "侧边草稿：侧边识别完成。")
                assert backend.sideChat.state["draft"] == "侧边草稿：侧边识别完成。"
                assert prompt.property("text") == "主会话草稿"
                assert not backend.sideChat.state["count"] and not backend.busy

            side_stream = FakeStream(["旁问"], "旁问内容")
            side_prompt.setProperty("text", "")
            with patch.object(backend.gateway.plugins, "transcription_stream", side_effect=fake_side_stream), \
                    patch.object(backend.gateway, "complete", return_value=Completion(text="旁问内容。")), \
                    patch.object(backend.sideChat, "_submit", return_value=True) as side_sent, \
                    patch.object(backend, "_send", return_value=True) as main_sent:
                click_side_mic()
                mics[-1].feed(tone_pcm16())
                until(lambda: side_prompt.property("text") == "旁问")
                assert QMetaObject.invokeMethod(find(window, "sendSideQuestionButton"), "clicked")
                until(lambda: not backend.voiceInput.active and side_sent.called)
                side_sent.assert_called_once_with("旁问内容。", priority=False)
                main_sent.assert_not_called()

            side_stream = FakeStream(["临时识别"], "收起后不应插入")
            side_prompt.setProperty("text", "保留侧边草稿")
            side_prompt.setProperty("cursorPosition", len("保留侧边草稿"))
            side_prompt.forceActiveFocus()
            with patch.object(backend.gateway.plugins, "transcription_stream", side_effect=fake_side_stream), \
                    patch.object(hk, "_is_foreground_chat", return_value=True), \
                    patch("app.voice_input._windows_right_alt_down", return_value=True):
                assert hk.eventFilter(app, right_alt_event(QEvent.Type.KeyPress))
                until(lambda: backend.voiceInput.listening and backend.voiceInput.destination == "side")
                mics[-1].feed(tone_pcm16())
                until(lambda: side_prompt.property("text") == "保留侧边草稿临时识别")
                assert QMetaObject.invokeMethod(find(window, "closeSidePaneButton"), "clicked")
                until(lambda: not backend.voiceInput.active and not pane.property("opened"))
                assert backend.sideChat.state["draft"] == "保留侧边草稿"
                assert prompt.property("text") == "主会话草稿"
                hk.eventFilter(app, right_alt_event(QEvent.Type.KeyRelease))

            backend.sideChat.open()
            until(lambda: pane.property("opened") and not pane.property("moving"))
            side_prompt = find(window, "sidePromptInput")
            side_prompt.setProperty("text", "原会话侧边草稿")
            original = backend._view
            next_view = backend._new_view()
            next_view.draft = "另一会话主草稿"
            backend.sideChat._state(next_view).draft = "另一会话侧边草稿"
            side_stream = FakeStream(["切换前的转写"], "不应写入新会话")
            with patch.object(backend.gateway.plugins, "transcription_stream", side_effect=fake_side_stream):
                backend.voiceInput.toggleClick("side")
                until(lambda: backend.voiceInput.listening)
                mics[-1].feed(tone_pcm16())
                until(lambda: "切换前的转写" in side_prompt.property("text"))
                backend._activate(next_view)
                until(lambda: not backend.voiceInput.active and not pane.property("opened"))
                assert prompt.property("text") == "另一会话主草稿"
                assert backend.sideChat.state["draft"] == "另一会话侧边草稿"
                assert backend.sideChat._state(original).draft == "原会话侧边草稿"

            backend._activate(original)
            backend.sideChat.open()
            window.setProperty("webPreferredWidth", 320)
            backend.setFontScale(2.)
            until(lambda: not pane.property("moving"))
            model_row = find(window, "sideModelControls")
            send_row = find(window, "sideSendControls")
            assert model_row.y() + model_row.height() <= send_row.y() + .5
            mic = find(window, "sideVoiceInputButton")
            composer = find(window, "sideComposer")
            assert mic.mapToItem(composer, QPointF(mic.width(), 0)).x() <= composer.width()
            assert find(window, "sideModelSelector").width() > 0

            print("VOICE_INPUT_UI_SMOKE_OK")
        finally:
            backend.close()
            app.quit()


if __name__ == "__main__":
    main()
