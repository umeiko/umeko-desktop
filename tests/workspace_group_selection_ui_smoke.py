"""Select and copy a message through the Projects sidebar group chat button."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")

from PySide6.QtCore import QObject, QPointF, Qt
from PySide6.QtGui import QFontMetricsF
from PySide6.QtTest import QTest
from main import create_application


def run(profile):
    os.environ.update(UMEKO_DATA_DIR=str(profile), PI_CODING_AGENT_DIR=str(profile / "pi"))
    app, engine, backend = create_application()
    window = engine.rootObjects()[0]
    window.resize(1320, 950)

    def find(name):
        stack = [window.contentItem()]
        while stack:
            item = stack.pop()
            if item.objectName() == name and item.isVisible():
                return item
            stack.extend(item.childItems())

    def visible(name):
        for _ in range(300):
            item = find(name)
            if item is not None:
                return item
            QTest.qWait(20)
        raise AssertionError(f"Missing visible control: {name}")

    def click(name, button=Qt.LeftButton):
        item = visible(name)
        point = item.mapToScene(item.boundingRect().center()).toPoint()
        QTest.mouseClick(window, button, Qt.NoModifier, point)

    try:
        click("workspaceGroupChatButton")
        visible("workspaceGroupChat")
        assert window.property("page") == "sessionGroup"
        group = backend.sessionGroup
        store = group.group_chat_store()
        neighbor = group.chat.append(store, "user", "all", "Neighbor message")
        prefix, word = "合成消息 Alpha ", "Bravo"
        message = group.chat.append(store, "user", "all", prefix + word + " Charlie 用于拖选")
        body = visible(f'groupChatMessageText_{message["id"]}')
        metrics = QFontMetricsF(body.property("font"))

        def point(text):
            local = QPointF(metrics.horizontalAdvance(text) + 0.1, body.height() / 2)
            return body.mapToScene(local).toPoint()

        start, end = point(prefix), point(prefix + word)
        app.clipboard().setText("untouched")
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, start)
        for step in range(1, 11):
            QTest.mouseMove(window, start + (end - start) * (step / 10))
            QTest.qWait(10)
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, end)
        QTest.keyClick(window, Qt.Key_C, Qt.ControlModifier)
        assert body.property("selectedText") == word
        assert app.clipboard().text() == word
        assert not visible(f'groupChatMessageText_{neighbor["id"]}').property("selectedText")
        click(f'groupChatBubble_{message["id"]}', Qt.RightButton)
        menu = window.findChild(QObject, "groupChatMessageMenu")
        for _ in range(100):
            if menu.property("opened") and not menu.property("animating"):
                break
            QTest.qWait(20)
        click("groupChatCopyMessage")
        assert app.clipboard().text() == message["text"]
        click("groupChatComposer")
        for key in "normal draft":
            QTest.keyClick(window, key)
        assert visible("groupChatComposer").property("text") == "normal draft"
        print("WORKSPACE_GROUP_SELECTION_OK: partial copy, adjacent message, full copy and composer")
    finally:
        app.clipboard().clear()
        backend.close()
        window.close()
        app.processEvents()


if __name__ == "__main__":
    with TemporaryDirectory(prefix="umeko-workspace-group-selection-") as folder:
        run(Path(folder))
