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

from PySide6.QtCore import QCoreApplication, QObject, QPoint, QPointF, Qt
from PySide6.QtGui import QAccessible, QAccessibleActionInterface, QWheelEvent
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
        return dict(id=sid, workspace=project["path"], title=sid, file=str(path), backend="pi", lastRunAt=1760000000000)

    def children(project):
        return [r["id"] for r in backend.projectRows if r["kind"] == "session" and r["projectId"] == project["id"]]

    def more(project):
        return "sidebarRow_project-more:" + project["id"]

    def picker_wheel():
        view = find("sidebarPickerList")
        origin = view.property("originY")
        point = center(view)
        row = view.property("contentHeight") / view.property("count")
        lines = app.styleHints().wheelScrollLines()
        page = view.height() - row
        step = page if lines < 0 else min(lines * row, page)

        def notch(angle):
            event = QWheelEvent(QPointF(point), QPointF(window.mapToGlobal(point)), QPoint(), QPoint(0, angle),
                                Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
            event.setTimestamp(int(time.monotonic() * 1000))
            QCoreApplication.sendEvent(window, event)

        if step > 0:
            notch(-120)
            wait(lambda: abs(view.property("contentY") - origin - step) < 1, "one notch uses the picker row height")
            notch(-120)
            notch(-120)
            wait(lambda: abs(view.property("contentY") - origin - 3 * step) < 1, "rapid notches")
            notch(-120)
            notch(120)
            QTest.qWait(200)
            assert abs(view.property("contentY") - origin - 2 * step) < 1
        view.positionViewAtBeginning()
        QTest.qWait(80)
        # The narrow thumb retains its own mouse grab.
        bar = find("sidebarPickerScrollBar")
        thumb = bar.property("contentItem")
        start = center(thumb)
        end = start + QPoint(0, 45)
        drag(start, end)
        assert view.property("contentY") > origin and not find("pickerInsertionLine")
        view.positionViewAtBeginning()
        QTest.qWait(80)

    def drag(start, end, during=None):
        QTest.mouseMove(window, start)
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, start)
        for step in range(1, 9):
            QTest.mouseMove(window, start + (end - start) * step / 8)
            QTest.qWait(15)
        if during:
            during()
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, end)
        QTest.qWait(120)

    def picker_drag(a, b):
        backend._sessions.extend(session(a, f"a{i}") for i in range(13, 71))
        backend.chatChanged.emit()
        QTest.qWait(120)
        click(more(a))
        picker_wheel()
        view = find("sidebarPickerList")
        before, top = children(a), view.property("contentY")
        source = center(find("sidebarPickerRow_a7"))
        target = center(find("sidebarPickerRow_a3")) - QPoint(0, 6)

        def pending():
            assert children(a) == before and view.property("contentY") == top
            assert find("pickerInsertionLine") and find("sidebarPickerRow_a7").opacity() == 0
            assert find("sidebarPickerDragPreview").property("active")

        drag(source, target, lambda: QTest.keyClick(window, Qt.Key_Escape))
        assert find("sidebarPickerList") and children(a) == before
        drag(source, target, pending)
        assert children(a) == ["a1", "a2", "a7", "a3", "a4"], children(a)
        assert backend.activeSession == "b6" and view.property("contentY") == top
        # Edge scrolling must keep tracking even after the source is recycled.
        edge = view.mapToScene(QPointF(65, view.height() - 6)).toPoint()
        def edge_scroll():
            wait(lambda: view.property("contentY") > top + view.height(), "picker edge scrolling")
        drag(center(find("sidebarPickerRow_a3")), edge, edge_scroll)
        assert next(i for i in range(70) if backend.sidebarPicker.at(i)["id"] == "a3") > 10
        click("closeSidebarPicker")
        click("recentSessionsButton")
        picker_wheel()
        find("sidebarPickerSearch").setProperty("text", "a7")
        wait(lambda: find("sidebarPickerRow_a7"), "recent session source")
        drag(center(find("sidebarPickerRow_a7")), center(find("sidebarRow_" + b["id"])))
        wait(lambda: find("cancelSessionTransfer"), "move or clone from recent")
        dialog = window.findChild(QObject, "sessionTransferDialog")
        assert dialog.property("projectId") == b["id"] and not find("sidebarPickerSearch")
        click("cancelSessionTransfer")
        assert backend.activeSession == "b6" and "a7" in children(a)

        chat = find("sessionAttachmentDrop")
        destination = chat.mapToScene(QPointF(chat.width() - 110, chat.height() / 2)).toPoint()
        def check_hint():
            assert find("sessionAttachmentHint") and not find("sessionDropIndicator")
        click("recentSessionsButton")
        find("sidebarPickerSearch").setProperty("text", "a7")
        wait(lambda: find("sidebarPickerRow_a7"), "recent attachment source")
        drag(center(find("sidebarPickerRow_a7")), destination, check_hint)
        wait(lambda: backend.attachments and not find("sidebarPickerSearch"), "attach from recent")
        item, = backend.attachments
        assert item["kind"] == "session" and item["name"] == "a7" and item["sessionId"] == "a7"
        assert "unique-marker-a7" in Path(item["path"]).read_text(encoding="utf-8")
        assert backend.activeSession == "b6" and "a7" in children(a)
        drag(center(find("sidebarRow_a7")), destination)
        assert not backend.selectionAttachmentBusy and len(backend.attachments) == 1
        # Opening an attachment uses its stable ID even after a rename and a project collapse.
        source = next(s for s in backend._sessions if s["id"] == "a7")
        source["title"] = "a2"
        backend.toggleProject(a["id"])
        wait(lambda: not find("sidebarRow_a7"), "collapse source project")
        click("previewComposerAttachment")
        wait(lambda: backend.activeSession == "a7" and find("sidebarRow_a7"), "jump from draft attachment")
        assert not backend.attachments
        backend.openSession("b6")
        wait(lambda: backend.activeSession == "b6" and backend.attachments, "attachment draft restored")
        assert backend.attachments[0]["sessionId"] == "a7"
        backend.removeAttachment(item["id"])
        drag(center(find("sidebarRow_a1")), destination, check_hint)
        wait(lambda: len(backend.attachments) == 1, "attach from project")
        assert backend.attachments[0]["name"] == "a1"
        backend.removeAttachment(backend.attachments[0]["id"])

        # A cold native history projection must keep the ID. The snapshot is not needed to navigate.
        from app.message_attachments import attachment_prompt
        saved = session(b, "b7")
        file = Path(saved["file"])
        lines = file.read_text(encoding="utf-8").splitlines()
        message = json.loads(lines[1])
        message["message"]["content"] = attachment_prompt("reference", [item])
        file.write_text(lines[0] + "\n" + json.dumps(message) + "\n", encoding="utf-8")
        Path(item["path"]).unlink()
        backend._sessions.append(saved)
        backend.chatChanged.emit()
        backend.openSession("b7")
        wait(lambda: backend.activeSession == "b7" and find("openUserAttachment_0_0"), "replayed attachment")
        click("openUserAttachment_0_0")
        wait(lambda: backend.activeSession == "a7", "jump from sent attachment without snapshot")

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
        assert title.property("text") == "查看全部 12 条" and title.x() == find("sidebarTitle_a5").x()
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
        wait(lambda: find("sidebarPickerSearch") and find("sidebarPickerSearch").hasActiveFocus(), "keyboard activation")
        assert backend._view is current and len(children(a)) == len(children(b)) == 5
        assert find("sidebarPickerList").property("count") == 12
        assert find("sidebarPickerList").mapToScene(QPointF()).x() > item.mapToScene(QPointF()).x() + item.width()
        QTest.keyClick(window, Qt.Key_Escape)
        wait(lambda: not find("sidebarPickerSearch") and backend.sidebarPicker.rowCount() == 0, "escape")
        assert backend._view is current
        backend._sessions.append(session(b, "b6"))
        backend.chatChanged.emit()
        wait(lambda: find(more(b)), "independent second action")
        assert len(children(a)) == len(children(b)) == 5
        QAccessible.setActive(True)
        actions = QAccessible.queryAccessibleInterface(find(more(b))).actionInterface()
        actions.doAction(QAccessibleActionInterface.pressAction())
        wait(lambda: find("sidebarPickerSearch") and backend.sidebarPicker.rowCount() == 6, "accessible activation")
        click("closeSidebarPicker")
        wait(lambda: not find("sidebarPickerSearch"), "closed")
        assert backend._view is current and not window.property("sidebarSwitching")
        click("toggleProject_" + a["id"])
        assert not children(a) and not find(more(a))
        click("toggleProject_" + a["id"])
        assert len(children(a)) == len(children(b)) == 5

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
        wait(lambda: find("sidebarPickerSearch") and backend.sidebarPicker.rowCount() == 12, "pointer activation")
        find("sidebarPickerSearch").setProperty("text", "A12")
        wait(lambda: backend.sidebarPicker.rowCount() == 1, "case insensitive filter")
        assert max(abs(y - before) for y in offsets) < 1, offsets
        assert backend._view is current and len(children(b)) == 5
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, QPoint(890, 420))
        wait(lambda: not find("sidebarPickerSearch"), "outside click")
        assert backend._view is current
        backend.toggleProject(a["id"])
        backend.toggleProject(a["id"])
        listing.positionViewAtBeginning()
        QTest.qWait(160)
        search_last()
        assert len(children(a)) == len(children(b)) == 5
        assert children(a)[-1] == "a12" and find(more(a))
        backend.toggleProject(a["id"])
        listing.positionViewAtBeginning()
        QTest.qWait(160)
        search_last()
        click(more(a))
        find("sidebarPickerSearch").setProperty("text", "a1")
        wait(lambda: backend.sidebarPicker.rowCount() == 4, "matching project titles")
        QTest.keyClick(window, Qt.Key_Down)
        QTest.keyClick(window, Qt.Key_Return)
        wait(lambda: backend.activeSession == "a10" and not find("sidebarPickerSearch"), "select older row")
        assert children(a)[-1] == "a10" and len(children(a)) == 5
        click("sidebarRow_" + a["id"], Qt.RightButton)
        click("contextExpandProjectSessions")
        wait(lambda: len(children(a)) == 12 and not find(more(a)), "inline drag and drop view")
        click("sidebarRow_" + a["id"], Qt.RightButton)
        click("contextExpandProjectSessions")
        wait(lambda: len(children(a)) == 5 and find(more(a)), "compact view")
        backend.toggleProject(b["id"])
        click("recentSessionsButton")
        wait(lambda: find("sidebarPickerSearch") and backend.sidebarPicker.rowCount() == 18, "recent conversations")
        find("sidebarPickerSearch").setProperty("text", "beta")
        wait(lambda: backend.sidebarPicker.rowCount() == 6, "filter by project name")
        click("sidebarPickerRow_b6")
        wait(lambda: backend.activeSession == "b6" and "b6" in children(b) and find("sidebarRow_b6"), "navigate across projects")
        assert len(children(a)) == len(children(b)) == 5
        picker_drag(a, b)
        backend.toggleArchived()
        QTest.qWait(80)
        assert not find("recentSessionsButton")
        assert not warnings, warnings
        print("SIDEBAR_PICKER_OK: compact, accessibility, search, wheel, thumb, reorder, edge scroll, transfer and archive")
    finally:
        backend.close()
        delete(engine)
        app.processEvents()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="umeko-sidebar-more-") as directory:
        run(Path(directory).resolve())
