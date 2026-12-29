"""Exercise the running composer controls in isolated offscreen Qt Quick views."""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QAccessible, QAccessibleActionInterface, QInputMethodEvent
from PySide6.QtQuick import QQuickView
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication

from app.controller import Controller
from app.syntax_highlight import register_text_types


def load(name):
    view = QQuickView()
    view.engine().addImportPath(str(ROOT / "app/qml"))
    view.rootContext().setContextProperty("backend", backend)
    view.setSource(QUrl.fromLocalFile(str(ROOT / "app/qml" / name)))
    assert view.rootObject(), view.errors()
    view.setResizeMode(QQuickView.SizeRootObjectToView)
    view.resize(360, 300)
    view.show()
    app.processEvents()
    return view


def find(item, name):
    pending = [item]
    while pending:
        child = pending.pop()
        if child.objectName() == name:
            return child
        pending.extend(child.childItems())
    raise AssertionError(name)


def click(button):
    app.processEvents()
    QTest.mouseClick(button.window(), Qt.LeftButton, Qt.NoModifier,
                     button.mapToScene(button.boundingRect().center()).toPoint())


def invoke(button):
    interface = QAccessible.queryAccessibleInterface(button)
    interface.actionInterface().doAction(QAccessibleActionInterface.pressAction())


def label(button):
    return QAccessible.queryAccessibleInterface(button).text(QAccessible.Text.Name)


def main_chat():
    view = load("Composer.qml")
    root = view.rootObject()
    edit = find(root, "promptInput")
    primary = find(root, "sendButton")
    glyph = find(root, "sendGlyph")
    backend._view.phase = "running"
    backend.chatChanged.emit()
    edit.setProperty("text", "请继续")
    assert glyph.property("name") != "stop", "a running draft still shows Stop"
    secondary = find(root, "secondaryStopButton")

    with patch.object(backend, "_send", return_value=True) as send, patch.object(backend, "_stop") as stop:
        for text, attached in [("", False), (" \n ", False), ("继续", False), ("", True), ("继续", True)]:
            backend._view.attachments = [{"id": "a", "name": "a.txt"}] if attached else []
            backend.attachmentsChanged.emit()
            edit.setProperty("text", text)
            primary.parentItem().forceLayout()
            app.processEvents()
            draft = bool(text.strip() or attached)
            assert glyph.property("name") == ("send" if draft else "stop")
            assert label(primary) == ("发送消息" if draft else "停止当前会话任务")
            assert secondary.isVisible() == draft
            if draft:
                assert secondary.x() + secondary.width() + secondary.parentItem().property("spacing") == primary.x()
                assert secondary.width() == primary.width()
                model = root.property("modelAnchor")
                assert model.mapToScene(model.boundingRect().topRight()).x() <= primary.parentItem().mapToScene(
                    primary.parentItem().boundingRect().topLeft()).x()
                assert label(secondary) == secondary.property("hint") == "停止当前会话任务"
                click(secondary)
                stop.assert_called_once()
                send.assert_not_called()
                assert edit.property("text") == text and bool(backend.attachments) == attached
            for action in (click, invoke):
                send.reset_mock()
                stop.reset_mock()
                action(primary)
                if draft:
                    send.assert_called_once_with(text)
                    stop.assert_not_called()
                else:
                    stop.assert_called_once()
                    send.assert_not_called()
            stop.reset_mock()
            send.reset_mock()

        backend._view.attachments = []
        backend.attachmentsChanged.emit()
        with patch.object(backend.subagents.activeModel, "rowCount", return_value=1):
            backend.subagents.activeCountChanged.emit()
            assert label(secondary) == "仅停止主智能体，子智能体将继续运行"
            edit.setProperty("text", "")
            assert label(primary) == label(secondary)
            assert not secondary.isVisible() and glyph.property("name") == "stop"
        backend.subagents.activeCountChanged.emit()
        app.sendEvent(edit, QInputMethodEvent("拼音", []))
        assert glyph.property("name") == "stop" and not secondary.isVisible()
        app.sendEvent(edit, QInputMethodEvent("", []))
        for command in ("/compact", "/btw x"):
            edit.setProperty("text", command)
            assert label(primary) == "发送消息"
        edit.setProperty("text", "继续")
        backend._view.action = "prompt"
        backend._view.prompt_started = 1
        # During startup a draft can be queued and Stop remains available.
        for phase in ("loading", "working"):
            backend._view.phase = phase
            backend._kernel_busy = False
            backend.chatChanged.emit()
            backend.changed.emit()
            assert backend.running and backend.loading and not primary.property("disabled")
            primary.parentItem().forceLayout()
            assert secondary.isVisible() and secondary.isEnabled()
            send.reset_mock()
            stop.reset_mock()
            invoke(primary)
            send.assert_called_once_with("继续")
            stop.assert_not_called()
            edit.setProperty("text", "继续")
            primary.parentItem().forceLayout()
            send.reset_mock()
            click(secondary)
            stop.assert_called_once()
            send.assert_not_called()
            edit.setProperty("text", "")
            assert not primary.property("disabled") and glyph.property("name") == "stop"
            stop.reset_mock()
            click(primary)
            stop.assert_called_once()
            edit.setProperty("text", "继续")
        # Slash commands remain disabled while loading so sendButton matches sendMessage().
        edit.setProperty("text", "/compact")
        primary.parentItem().forceLayout()
        app.processEvents()
        assert primary.property("disabled"), "slash command must stay disabled during loading"
        invoke(primary)
        send.assert_not_called()

        # When kernelBusy is true, both Send and Stop stay disabled.
        edit.setProperty("text", "继续")
        backend._view.phase = "running"
        backend._kernel_busy = True
        backend.chatChanged.emit()
        backend.changed.emit()
        assert backend.running and primary.property("disabled")
        primary.parentItem().forceLayout()
        assert secondary.isVisible() and not secondary.isEnabled()
        send.reset_mock()
        stop.reset_mock()
        click(secondary)
        invoke(primary)
        send.assert_not_called()
        stop.assert_not_called()
        backend._view.phase = "idle"
        backend._kernel_busy = False
        backend.changed.emit()
        backend.chatChanged.emit()
        edit.setProperty("text", "")
        backend.composerAssist._set_suggestion("继续吗？")
        assert not primary.property("disabled")
        invoke(primary)
        send.assert_called_once_with("继续吗？")
    print("PASS main")


def panes():
    view = load("PaneChatComposer.qml")
    root = view.rootObject()
    sent = QSignalSpy(root.sendRequested)
    stopped = QSignalSpy(root.stopRequested)
    for name, send_hint, stop_hint in [
        ("sendSideQuestionButton", "发送", "停止生成"),
        ("sendSubagentButton", "继续子代理", "停止这个子代理"),
        ("sendGlobalAgentButton", "发送", "停止生成"),
    ]:
        root.setProperty("sendObjectName", name)
        root.setProperty("sendHint", send_hint)
        root.setProperty("stopHint", stop_hint)
        primary = find(root, name)
        for text, attached, can_send in [
            ("继续", False, True), ("", False, True), (" \n", False, True),
            ("", True, True), ("继续", True, True), ("继续", False, False),
        ]:
            root.setProperty("text", text)
            root.setProperty("attachments", [{"id": "a", "name": "a.txt"}] if attached else [])
            root.setProperty("running", can_send)
            root.setProperty("stoppable", True)
            root.setProperty("canSend", can_send)
            primary.parentItem().forceLayout()
            app.processEvents()
            draft = bool(text.strip() or attached)
            submit = draft and can_send
            assert primary.property("glyph") == ("arrow-up" if submit else "stop"), (name, text, attached, can_send)
            assert primary.isEnabled()
            assert label(primary) == primary.property("hint") == (send_hint if submit else stop_hint)
            secondary = find(root, "paneSecondaryStopButton")
            assert secondary.isVisible() == submit
            if submit:
                assert label(secondary) == secondary.property("hint") == stop_hint
                assert secondary.x() + secondary.width() + secondary.parentItem().property("spacing") == primary.x()
                before = stopped.count()
                click(secondary)
                assert stopped.count() == before + 1 and root.property("text") == text
            for action in (click, invoke):
                before = sent.count(), stopped.count()
                action(primary)
                assert sent.count() == before[0] + int(submit)
                assert stopped.count() == before[1] + int(not submit)
                if submit:
                    assert sent.at(before[0]) == [text, False]
        root.setProperty("stoppable", False)
        assert not secondary.isVisible() and not primary.isEnabled()
        print("PASS", name)


with tempfile.TemporaryDirectory() as folder:
    os.environ.update(UMEKO_DATA_DIR=folder, PI_CODING_AGENT_DIR=folder + "/pi",
                      QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software", UMEKO_LANGUAGE="zh")
    app = QApplication([])
    register_text_types()
    backend = Controller(ROOT)
    try:
        panes() if sys.argv[1:] == ["panes"] else main_chat()
    finally:
        backend._view.phase = "idle"
        backend.close()
