"""Exercise the ordinary sidebar action and search jumps in the real Qt window."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ.update(PI_OFFLINE="1", UMEKO_LANGUAGE="zh")

from PySide6.QtCore import QObject, QPoint, QPointF, Qt
from PySide6.QtGui import QAccessible, QAccessibleActionInterface
from PySide6.QtTest import QTest
from shiboken6 import delete

from app.storage import Store
from main import create_application


def run(base):
    os.environ.update(UMEKO_DATA_DIR=str(base / "profile"), PI_CODING_AGENT_DIR=str(base / "agent"))
    store = Store()
    store.data["ui"]["providerWelcomeDismissed"] = True
    store.data["agent"]["agentDir"] = str(base / "agent")
    store.save()
    app, engine, backend = create_application()
    window = engine.rootObjects()[0]
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))

    def find(name):
        stack = [window.contentItem()]
        while stack:
            item = stack.pop()
            if item.objectName() == name and item.isVisible():
                return item
            stack.extend(item.childItems())

    def wait(predicate, label):
        end = time.monotonic() + 15
        while time.monotonic() < end:
            QTest.qWait(20)
            time.sleep(.003)
            if predicate():
                return
        raise AssertionError((label, warnings))

    def center(item):
        return item.mapToScene(item.boundingRect().center()).toPoint()

    def click(name, button=Qt.LeftButton):
        wait(lambda: find(name) and find(name).isEnabled(), name)
        QTest.mouseClick(window, button, Qt.NoModifier, center(find(name)))
        QTest.qWait(90)

    def session(project, sid):
        path = base / (sid + ".jsonl")
        path.write_text("\n".join(json.dumps(row) for row in [
            {"type": "session", "id": sid, "cwd": project["path"]},
            {"type": "message", "id": "entry-" + sid, "parentId": None,
             "message": {"role": "user", "content": "unique-marker-" + sid, "timestamp": 1760000000000}},
        ]) + "\n", encoding="utf-8")
        return dict(id=sid, workspace=project["path"], title=sid, file=str(path), backend="pi")

    def children(project):
        return [r["id"] for r in backend.projectRows if r["kind"] == "session" and r["projectId"] == project["id"]]

    def more(project):
        return "sidebarRow_project-more:" + project["id"]

    def search_last():
        click("searchChatsButton")
        find("conversationSearchInput").setProperty("text", "unique-marker-a12")
        find("conversationSearch").execute()
        wait(lambda: not backend.chatSearch.busy and backend.chatSearch.count == 1, "hidden search result")
        click("searchResult_1")
        wait(lambda: not window.property("searchVisible") and backend.activeSession == "a12"
             and listing.property("selectedRowId") == "a12" and find("sidebarRow_a12"), "selected result")
        QTest.qWait(180)
        item = find("sidebarRow_a12")
        top = item.mapToItem(listing, QPointF()).y()
        assert -.5 <= top <= listing.height() - item.height() + .5, (top, listing.height())
        assert listing.property("currentItem") is item
        highlight = find("sidebarHighlight").mapToItem(listing, QPointF()).y()
        assert abs(highlight - top) < .5, (top, highlight, listing.property("originY"))

    try:
        window.resize(1320, 800)
        window.requestActivate()
        QTest.qWait(600)
        for name in ("alpha", "beta"):
            (base / name).mkdir()
        a, b = [backend._ensure_project(str(base / name), reopen=True) for name in ("alpha", "beta")]
        backend._sessions = [session(a, f"a{i}") for i in range(1, 13)] + [session(b, f"b{i}") for i in range(1, 6)]
        backend.openSession("b1")
        wait(lambda: find(more(a)) and backend.activeSession == "b1", "two projects")
        listing = find("projectList")
        assert children(a) == ["a1", "a2", "a3", "a4", "a5"]
        assert children(b) == ["b1", "b2", "b3", "b4", "b5"] and not find(more(b))
        current = backend._view
        title = find("sidebarTitle_project-more:" + a["id"])
        assert title.property("text") == "Show more" and title.x() == find("sidebarTitle_a5").x()
        item = find(more(a))
        background = find("sidebarRowVisual_project-more:" + a["id"]).childItems()[0]
        assert background.property("color").alpha() == 0
        QTest.mouseMove(window, center(item))
        wait(lambda: background.property("color").alpha() > 0, "hover highlight")
        click(more(a), Qt.RightButton)
        assert not window.findChild(QObject, "sessionContextMenu").property("visible")
        assert not window.findChild(QObject, "projectContextMenu").property("visible")
        QTest.mouseMove(window, QPoint(850, 340))
        wait(lambda: background.property("color").alpha() == 0, "hover exit")
        item.nextItemInFocusChain(False).forceActiveFocus()
        QTest.keyClick(window, Qt.Key_Tab)
        wait(lambda: item.hasActiveFocus() and background.property("color").alpha() > 0, "tab highlight")
        QTest.keyClick(window, Qt.Key_Return)
        wait(lambda: len(children(a)) == 12 and not find(more(a)), "keyboard activation")
        assert backend._view is current and len(children(b)) == 5
        backend._sessions.append(session(b, "b6"))
        backend.chatChanged.emit()
        wait(lambda: find(more(b)), "independent second action")
        assert len(children(a)) == 12 and len(children(b)) == 5
        QAccessible.setActive(True)
        actions = QAccessible.queryAccessibleInterface(find(more(b))).actionInterface()
        actions.doAction(QAccessibleActionInterface.pressAction())
        wait(lambda: len(children(b)) == 6 and not find(more(b)), "accessible activation")
        assert backend._view is current and not window.property("sidebarSwitching")
        click("toggleProject_" + a["id"])
        assert not children(a) and not find(more(a))
        click("toggleProject_" + a["id"])
        assert len(children(a)) == 5 and len(children(b)) == 6

        # Start far from the top; expanding above the active chat must not
        # scroll back to that chat or the beginning, even for one frame.
        projects = backend.store.data["projects"]
        projects[:0] = [dict(id=f"prefix-{i}", path=str(base / f"extra-{i}"), name=str(i)) for i in range(28)]
        backend.chatChanged.emit()
        QTest.qWait(150)
        listing.positionViewAtEnd()
        QTest.qWait(180)
        before = listing.property("contentY")
        assert before - listing.property("originY") > 300
        offsets = [before]
        listing.contentYChanged.connect(lambda: offsets.append(listing.property("contentY")))
        click(more(a))
        wait(lambda: len(children(a)) == 12, "pointer activation")
        assert max(abs(y - before) for y in offsets) < 1, offsets
        assert backend._view is current and len(children(b)) == 6
        backend.toggleProject(a["id"])
        backend.toggleProject(a["id"])
        listing.positionViewAtBeginning()
        QTest.qWait(160)
        search_last()
        assert len(children(a)) == 12 and len(children(b)) == 6
        backend.toggleProject(a["id"])
        listing.positionViewAtBeginning()
        QTest.qWait(160)
        search_last()
        assert not warnings, warnings
        print("SIDEBAR_SHOW_MORE_OK: limit, hover, Tab, Return, accessibility, click, scroll, cold and warm search")
    finally:
        backend.close()
        delete(engine)
        app.processEvents()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="umeko-sidebar-more-") as directory:
        run(Path(directory).resolve())
