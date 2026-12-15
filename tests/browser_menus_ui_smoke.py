"""Exercise real Qt input and popup actions without touching the desktop clipboard."""
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
base = Path(tempfile.mkdtemp(prefix="umeko-browser-menus-"))
os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                  UMEKO_DATA_DIR=str(base / "profile"), PI_CODING_AGENT_DIR=str(base / "pi"))
from PySide6.QtCore import QObject, QPointF, Qt, QUrl
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from app import webview
from main import create_application

# No URL is submitted here. The native renderer is checked by the Windows smoke.
with patch("app.webview.configure"):
    webview._configuration["available"] = True
    app, engine, backend = create_application()
window = engine.rootObjects()[0]
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))


def find(name):
    stack = [window.contentItem()]
    while stack:
        item = stack.pop()
        if item.objectName() == name:
            return item
        stack.extend(item.childItems())
    raise AssertionError(name)


def wait(check):
    for _ in range(300):
        QTest.qWait(15)
        time.sleep(.005)
        if check():
            return
    raise AssertionError((warnings, browser.property("live"), browser.property("available"),
                          window.activeFocusItem(), field.property("selectedText")))


def click(item, button=Qt.LeftButton, target=window):
    point = item.mapToScene(item.boundingRect().center()).toPoint()
    QTest.mouseClick(target, button, Qt.NoModifier, point)
    QTest.qWait(90)


def text_menu(field):
    point = field.mapToScene(QPointF(30, 13)).toPoint()
    app.sendEvent(window, QContextMenuEvent(QContextMenuEvent.Mouse, point, window.mapToGlobal(point)))
    QTest.qWait(180)
    menu = field.findChild(QObject, field.objectName() + "ContextMenu")
    assert menu and menu.property("opened"), field.objectName()
    return menu


def choose(menu, name):
    action = menu.findChild(QObject, name)
    assert action and action.property("enabled") and action.property("visible"), name
    click(action, target=action.window())
    assert not menu.property("opened"), name


def tab_menu(index):
    current = browser.property("currentIndex")
    click(find("webTab_" + str(index)), Qt.RightButton)
    menu = window.findChild(QObject, "webTabMenu")
    wait(lambda: menu.property("opened"))
    assert browser.property("currentIndex") == current
    assert menu.property("index") == index
    return menu


try:
    assert app.platformName() == "offscreen"
    backend.dismissProviderWelcome()
    backend.setWorkspace(QUrl.fromLocalFile(str(base)).toString())
    window.resize(1540, 920)
    window.setProperty("webPreferredWidth", 690)
    QTest.qWait(250)
    assert backend.desktopPlugins.openPage("web-browser")
    browser, field = find("webBrowser"), find("webAddress")
    wait(lambda: browser.property("live") and field.hasActiveFocus())
    url = "https://example.org/files/alpha/index.html"
    field.setProperty("text", url)
    prompt = find("promptInput")
    prompt.forceActiveFocus()
    QTest.qWait(60)

    def at(index):
        rect = field.positionToRectangle(index)
        return field.mapToScene(QPointF(rect.x() + field.property("leftPadding"), field.height() / 2)).toPoint()

    point = at(url.index("alpha") + 2)
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
    QTest.qWait(60)
    assert field.property("selectedText") == url, field.property("selectedText")
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
    QTest.qWait(60)
    assert not field.property("selectedText") and 0 < field.property("cursorPosition") < len(url)
    QTest.qWait(app.styleHints().mouseDoubleClickInterval() + 60)
    QTest.mouseDClick(window, Qt.LeftButton, Qt.NoModifier, point)
    QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, point)
    assert field.property("selectedText") == "alpha", field.property("selectedText")
    prompt.forceActiveFocus()
    start, end = at(url.index("files")), at(url.index("files") + 5)
    QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, start)
    QTest.qWait(40)
    QTest.mouseMove(window, end)
    QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, end)
    assert field.property("selectedText") == "files", field.property("selectedText")
    choose(text_menu(field), "webAddressCopy")
    assert app.clipboard().text() == "files"
    choose(text_menu(field), "webAddressCut")
    assert field.property("text") == url.replace("files", "")
    choose(text_menu(field), "webAddressPaste")
    assert field.property("text") == url
    choose(text_menu(field), "webAddressSelectAll")
    assert field.property("selectedText") == url
    assert browser.property("current").property("draft") == url
    # The offscreen platform leaves its hidden popup window active.
    window.requestActivate()
    wait(field.hasActiveFocus)
    QTest.keyClick(window, Qt.Key_Escape)
    assert not field.property("text")

    for _ in range(4):
        click(find("newWebTab"))
        wait(field.hasActiveFocus)
    assert browser.property("count") == 5
    last = browser.property("current")
    menu = tab_menu(0)
    assert not menu.findChild(QObject, "webCloseLeftTabs").property("enabled")
    choose(menu, "webCloseTab")
    assert browser.property("count") == 4 and browser.property("current") is last
    choose(tab_menu(1), "webCloseLeftTabs")
    assert browser.property("count") == 3 and browser.property("current") is last
    menu = tab_menu(1)
    keep = menu.property("target")
    choose(menu, "webCloseRightTabs")
    assert browser.property("count") == 2 and browser.property("current") is keep
    menu = tab_menu(1)
    assert not menu.findChild(QObject, "webCloseRightTabs").property("enabled")
    choose(menu, "webCloseOtherTabs")
    assert browser.property("count") == 1 and browser.property("current") is keep
    menu = tab_menu(0)
    assert not menu.findChild(QObject, "webCloseOtherTabs").property("enabled")
    choose(menu, "webCloseTab")
    assert browser.property("count") == 0

    for kind, name in [("text", "sample.txt"), ("code", "sample.py")]:
        path = base / name
        content = "hello = '中文 " + kind + "'"
        path.write_text(content, encoding="utf8")
        backend._handle_pi_event(backend._view, {"type": "tool", "id": name, "name": "submit_to_chatbox",
            "state": "done", "args": {"items": [{"path": str(path)}]},
            "media": [{"path": str(path), "title": name, "kind": kind}]})
        wait(lambda: backend.documentPreview.state.get("text") == content and not find("webPane").property("moving"))
        editor = find("documentPreviewText")
        wait(lambda: editor.property("text") == content)
        editor.forceActiveFocus()
        editor.select(0, 5)
        menu = text_menu(editor)
        assert not menu.findChild(QObject, "documentPreviewTextCut").property("visible")
        assert not menu.findChild(QObject, "documentPreviewTextPaste").property("visible")
        choose(menu, "documentPreviewTextCopy")
        assert app.clipboard().text() == "hello"
        choose(text_menu(editor), "documentPreviewTextSelectAll")
        assert editor.property("selectedText") == content
    choose(text_menu(editor), "attachDocumentSelection")
    wait(lambda: bool(backend.attachments))
    assert Path(backend.attachments[-1]["path"]).read_text(encoding="utf8") == content
    assert not warnings, warnings
    print("BROWSER_MENUS_OK: click, double click, drag, address edits, tab close groups, text and code menus")
finally:
    backend.close()
    import shiboken6
    shiboken6.delete(engine)
