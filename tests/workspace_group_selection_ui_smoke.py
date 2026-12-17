"""Select and copy a message through the Projects sidebar group chat button."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")

from PySide6.QtCore import QObject, QPointF, Qt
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
        listing = visible("groupChatMessages")

        def point(position):
            caret = body.positionToRectangle(position)
            return body.mapToScene(QPointF(caret.x(), caret.center().y())).toPoint()

        # Delegate visibility can become true before ListView's deferred
        # follow-to-end layout. Wait for the actual mouse hit points to settle
        # inside the clipped viewport, using TextEdit's own font/line layout.
        first, last = len(prefix), len(prefix + word)
        previous = None
        for _ in range(300):
            start, end = point(first), point(last)
            in_view = all(listing.boundingRect().contains(listing.mapFromScene(QPointF(pos)))
                          for pos in (start, end))
            if in_view and not listing.property("moving") and listing.property("atYEnd"):
                if previous == (start, end):
                    break
                previous = (start, end)
            else:
                previous = None
            QTest.qWait(20)
        else:
            raise AssertionError(f"Message text never settled in viewport: {start}, {end}")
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

        def open_bubble_menu():
            click(f'groupChatBubble_{message["id"]}', Qt.RightButton)
            menu = window.findChild(QObject, "groupChatMessageMenu")
            for _ in range(100):
                if menu.property("opened") and not menu.property("animating"):
                    return menu
                QTest.qWait(20)
            raise AssertionError("groupChatMessageMenu did not open")

        # Right-click while partial text is selected -> copy selection copies only the selected span.
        app.clipboard().setText("untouched-2")
        open_bubble_menu()
        assert visible("groupChatCopySelection").isVisible()
        click("groupChatCopySelection")
        assert app.clipboard().text() == word

        # Double-click selects the entire message body, and right-click menu can copy it.
        body.deselect()
        QTest.qWait(30)
        assert not body.property("selectedText")
        QTest.mouseDClick(window, Qt.LeftButton, Qt.NoModifier, point(len(prefix) + 2))
        for _ in range(50):
            if body.property("selectedText") == message["text"]:
                break
            QTest.qWait(20)
        assert body.property("selectedText") == message["text"], f"Double-click selected: {body.property('selectedText')!r}"
        app.clipboard().setText("untouched-3")
        open_bubble_menu()
        click("groupChatCopySelection")
        assert app.clipboard().text() == message["text"]

        # Right-click copy full message and select-all menu action also work cleanly.
        body.deselect()
        QTest.qWait(30)
        open_bubble_menu()
        click("groupChatSelectAllMessage")
        for _ in range(50):
            if body.property("selectedText") == message["text"]:
                break
            QTest.qWait(20)
        assert body.property("selectedText") == message["text"]
        open_bubble_menu()
        click("groupChatCopyMessage")
        assert app.clipboard().text() == message["text"]
        click("groupChatComposer")
        for key in "normal draft":
            QTest.keyClick(window, key)
        assert visible("groupChatComposer").property("text") == "normal draft"
        print("WORKSPACE_GROUP_SELECTION_OK: partial copy, double-click select all, selection menu, full copy and composer")
    finally:
        app.clipboard().clear()
        backend.close()
        window.close()
        app.processEvents()


if __name__ == "__main__":
    with TemporaryDirectory(prefix="umeko-workspace-group-selection-") as folder:
        run(Path(folder))
