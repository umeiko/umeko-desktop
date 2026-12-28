"""Route real offscreen reply clicks through selection, controller and document pane."""
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software", UMEKO_PET_TEST_MUTE="1")

from PySide6.QtCore import QObject, QPointF, Qt, QMetaObject, Q_ARG, Q_RETURN_ARG, QRectF
from PySide6.QtTest import QTest
import shiboken6
from main import create_application


def run(base):
    os.environ["UMEKO_DATA_DIR"] = str(base / "profile")
    project = base / "示例 项目"
    project.mkdir()
    source = project / "sample.py"
    source.write_text("answer = 42\n", encoding="utf-8")
    with patch("app.webview.configure"):
        app, engine, backend = create_application()
    engine.setIncubationController(None)
    window = engine.rootObjects()[0]
    window.resize(1400, 900)
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
    record = backend._view
    record.workspace = str(project)

    def find(name, parent=None):
        stack = [parent or window.contentItem()]
        while stack:
            item = stack.pop()
            if item.objectName() == name and item.isVisible():
                return item
            stack.extend(item.childItems())

    def wait(predicate):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            QTest.qWait(20)
            time.sleep(.005)
            if result := predicate():
                return result
        raise AssertionError((warnings, window.property("notification"), backend.documentPreview.state))

    def preview(name, parent=None):
        editor = wait(lambda: find(name, parent))
        links = editor.findChild(QObject, "conversationLinks")
        wait(lambda: links.linkInfo("umeko-conversation:0"))
        rect = QMetaObject.invokeMethod(editor, "positionToRectangle", Qt.DirectConnection,
                                        Q_RETURN_ARG(QRectF), Q_ARG(int, 1))
        point = editor.mapToScene(QPointF(rect.x() + 1, rect.center().y())).toPoint()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
        pane = wait(lambda: find("webPane"))
        wait(lambda: pane.property("mode") == "document" and not pane.property("moving")
             and not backend.documentPreview.state.get("busy"))
        state = backend.documentPreview.state
        assert Path(state["path"]) == source and "answer = 42" in state["text"], state
        assert pane.property("replyFile") and not find("openDocumentFileButton", pane)
        QMetaObject.invokeMethod(pane, "returnFromDocument")

    try:
        with patch("app.controller.QDesktopServices.openUrl") as launch, patch("app.plugin_file_actions.reveal_file") as reveal:
            for cowork, body in (("", "sample.py:12"), ("test", "`" + str(source) + "`")):
                record.cowork = cowork
                backend.cowork.changed.emit()
                record.messages = [{"role": "assistant", "text": body}]
                backend.chatChanged.emit()
                backend.transcriptChanged.emit()
                backend.viewChanged.emit()
                preview("selectText_0_0")
                wait(lambda: not find("webPane"))
            record.cowork = ""
            backend.cowork.changed.emit()
            side = backend.sideChat
            side._state(record).items.append({"id": "1", "state": "done", "question": "File?",
                                              "answer": "[Source](./sample.py)"})
            side.open()
            pane = wait(lambda: find("webPane"))
            wait(lambda: pane.property("mode") == "side" and not pane.property("moving"))
            preview("selectText_1_0", wait(lambda: find("sideConversation")))
            wait(lambda: pane.property("mode") == "side")
            launch.assert_not_called()
            reveal.assert_not_called()
    finally:
        backend.close()
        window.hide()
        shiboken6.delete(engine)
    assert not warnings, warnings
    print("REPLY_FILE_UI_OK: coding, Cowork, side chat and return")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        run(Path(directory))
