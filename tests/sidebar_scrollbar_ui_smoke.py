"""The sidebar list shows a draggable scroll bar only when its rows overflow."""
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["UMEKO_DATA_DIR"] = tempfile.mkdtemp(prefix="umeko-sidebar-scrollbar-")
os.environ.setdefault("UMEKO_LANGUAGE", "zh")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
from PySide6.QtCore import Q_ARG, QCoreApplication, QMetaObject, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from app.storage import Store
from main import create_application

PROFILE = Path(os.environ["UMEKO_DATA_DIR"])
FIXTURES = PROFILE / "fixture-projects"
INITIAL = ("项目甲", "项目乙", "项目丙")


def project_id(name):
    return hashlib.sha256(os.path.normcase(str((FIXTURES / name).resolve())).encode()).hexdigest()[:16]


def add_projects(target, names):
    entries = []
    for name in names:
        folder = FIXTURES / name
        folder.mkdir(parents=True, exist_ok=True)
        entries.append({"id": project_id(name), "name": name, "path": str(folder.resolve())})
    target.data["projects"].extend(entries)
    return entries


store = Store()
add_projects(store, INITIAL)
store.save()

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


def wait_for(predicate, message):
    for _ in range(400):
        if predicate():
            return
        QCoreApplication.processEvents()
        time.sleep(0.01)  # Let the Python transcript reader run between UI events.
    raise AssertionError(message)


def capture(name):
    path = ROOT / "artifacts/screenshots" / (name + ".png")
    path.parent.mkdir(parents=True, exist_ok=True)
    assert window.grabWindow().save(str(path))


def scene(item, x, y):
    return item.mapToScene(QPointF(x, y)).toPoint()


def drag_scrollbar(bar, thumb, target_y):
    start = scene(thumb, thumb.width() / 2, thumb.height() / 2)
    QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, start)
    QTest.qWait(30)
    for step in range(1, 7):
        y = round(start.y() + (target_y - start.y()) * step / 6)
        QTest.mouseMove(window, QPoint(start.x(), y))
        QTest.qWait(20)
    QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, QPoint(start.x(), target_y))
    QTest.qWait(150)


try:
    QTest.qWait(400)
    window.resize(1360, 860)
    QTest.qWait(400)
    listing, bar = find("projectList"), find("sidebarScrollBar")
    divider, more = find("sidebarFooterDivider"), find("sidebarMoreBelow")
    header = find("sidebarHeaderDivider")
    assert header.isVisible() and header.width() == divider.width()
    assert scene(find("sidebarSectionLabel"), 0, find("sidebarSectionLabel").height()).y() <= scene(header, 0, 0).y()
    assert header.y() + header.height() < listing.y()
    api = find("apiProxySidebarStatus")
    footer = find("openCoworkButton") if find("openCoworkButton").isVisible() else find("settingsButton")
    assert not api.isVisible() and api.height() == 0
    assert divider.y() == listing.y() + listing.height() and 0 < footer.y() - divider.y() <= 10
    assert not more.isVisible()
    assert listing.property("contentHeight") <= listing.height(), "short fixture overflowed the sidebar"
    assert not bar.isVisible(), "A scroll bar showed for a list that fits"
    capture("sidebar-scrollbar-short")

    extras = add_projects(backend.store, tuple("附加项目%02d" % (index + 1) for index in range(30)))
    backend.chatChanged.emit()
    wait_for(lambda: listing.property("contentHeight") > listing.height() + 100, "long fixture did not overflow")
    QTest.qWait(120)

    assert bar.isVisible(), "No scroll bar for an overflowing sidebar"
    assert more.isVisible(), "Missing cue for rows below the viewport"
    assert not warnings, "\n".join(warnings)
    # The bar stays invisible until the pointer is inside the panel.
    QTest.mouseMove(window, QPoint(900, 400))
    QTest.qWait(350)
    assert bar.property("opacity") < .05, ("Scroll bar showed without hovering the sidebar", bar.property("opacity"))
    QTest.mouseMove(window, QPoint(40, 110))
    wait_for(lambda: bar.property("opacity") > .9, "Scroll bar did not fade in while hovering the sidebar")
    assert abs(bar.height() - listing.height()) < .5, (bar.height(), listing.height())
    assert 0 < bar.property("size") < 1, bar.property("size")
    handle = find("sidebarResizeHandle")
    bar_right = bar.mapToScene(QPointF(bar.width(), 0)).x()
    handle_left = handle.mapToScene(QPointF(0, 0)).x()
    assert bar_right <= handle_left + .5, ("Scroll bar overlaps the width handle", bar_right, handle_left)
    assert bar.property("x") >= listing.width() - 8, ("Scroll bar is not at the list edge", bar.property("x"))

    thumb = bar.property("contentItem")
    assert thumb is not None and thumb.width() <= 6, "Scroll bar is too wide"
    assert abs(thumb.height() - bar.property("size") * bar.height()) < 3, (thumb.height(), bar.property("size"))
    assert thumb.y() <= 2, (thumb.y(), bar.property("position"))
    capture("sidebar-scrollbar-long")

    # Rapid notches accumulate, reversing drops the pending travel.
    center = scene(listing, listing.width() / 2, listing.height() / 2)
    def notch(delta):
        event = QWheelEvent(QPointF(center), QPointF(window.mapToGlobal(center)), QPoint(), QPoint(0, delta),
                            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        event.setTimestamp(int(time.monotonic() * 1000))
        QCoreApplication.sendEvent(window, event)

    row = listing.property('sessionRowHeight') + listing.property('spacing')
    lines = app.styleHints().wheelScrollLines()
    step = lines * row if lines >= 0 else listing.height() - row
    start = listing.property('contentY')
    if 0 < step < (listing.property('contentHeight') - listing.height()) / 3:
        notch(-120)
        QTest.qWait(160)
        assert abs(listing.property('contentY') - start - step) < 2
        notch(-120)
        notch(-120)
        QTest.qWait(160)
        assert abs(listing.property('contentY') - start - 3 * step) < 2
        notch(-120)
        notch(120)
        QTest.qWait(160)
        assert abs(listing.property('contentY') - start - 2 * step) < 2
        notch(1200)
        QTest.qWait(160)
        assert listing.property('atYBeginning') and thumb.y() <= 2

    # Dragging the handle to the bottom must reach the last project.
    bottom = listing.property("contentHeight") - listing.height()
    drag_scrollbar(bar, thumb, bar.mapToScene(QPointF(bar.width() / 2, bar.height() - 1)).y())
    assert abs(listing.property("contentY") - bottom) < 1, (listing.property("contentY"), bottom)
    assert abs(bar.property("position") - (1 - bar.property("size"))) < .01, bar.property("position")
    assert thumb.y() + thumb.height() >= bar.height() - 2, (thumb.y(), thumb.height())
    assert thumb.isVisible(), "Handle disappeared while scrolled to the bottom"
    assert not more.isVisible(), "The last project must not be shaded"
    assert header.isVisible() and header.y() + header.height() < listing.y()
    capture("sidebar-scrollbar-dragged")

    # Wheel scrolling keeps the handle in sync with the list.
    position = bar.property("position")
    center = scene(listing, listing.width() / 2, listing.height() / 2)
    wheel = QWheelEvent(QPointF(center), QPointF(window.mapToGlobal(center)), QPoint(), QPoint(0, 120),
                        Qt.NoButton, Qt.NoModifier, Qt.ScrollUpdate, False)
    QCoreApplication.sendEvent(window, wheel)
    QTest.qWait(200)
    assert listing.property("contentY") < bottom - 1, "Wheel did not scroll the sidebar"
    assert more.isVisible()
    assert bar.property("position") < position, (bar.property("position"), position)

    # The bar must not block the row it sits next to.
    drag_scrollbar(bar, thumb, bar.mapToScene(QPointF(bar.width() / 2, bar.height() - 1)).y())
    last = extras[-1]
    row = find("sidebarRow_" + last["id"])
    click = scene(row, row.width() / 2, row.height() / 2)
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, click)
    QTest.qWait(150)
    assert backend._view.workspace == last["path"], backend._view.workspace

    # Populate one expanded project with native histories and switch among
    # visible rows well below the top, including a return to a cached chat.
    histories = PROFILE / "sidebar-history"
    histories.mkdir()
    for index in range(240):
        identifier = f"scroll-chat-{index:03}"
        path = histories / (identifier + ".jsonl")
        entries = [{"type": "session", "version": 3, "id": identifier, "cwd": last["path"]}]
        parent = None
        for turn in range(12):
            for role, text in (("user", f"查看第 {turn} 项记录"), ("assistant", f"## 第 {turn} 项\n\n| 状态 |\n| --- |\n| 完成 |")):
                entry = f"{identifier}-{turn}-{role}"
                entries.append({"type": "message", "id": entry, "parentId": parent,
                                "message": {"role": role, "content": [{"type": "text", "text": text}]}})
                parent = entry
        path.write_text("\n".join(json.dumps(entry, ensure_ascii=False) for entry in entries) + "\n", encoding="utf-8")
        backend._sessions.append({"id": identifier, "title": f"会话 {index:03}", "workspace": last["path"],
                                  "file": str(path), "backend": "pi"})
    backend.chatChanged.emit()
    backend.showMoreProjectSessions(last["id"])
    wait_for(lambda: listing.property("count") >= 270, "session fixture did not populate")
    assert QMetaObject.invokeMethod(listing, "positionViewAtIndex", Q_ARG(int, 195), Q_ARG(int, 0))
    QTest.qWait(250)
    rows = sorted((child for child in listing.property("contentItem").childItems()
                   if child.objectName().startswith("sidebarRow_scroll-chat-")
                   and 1 < child.mapToItem(listing, QPointF()).y() < listing.height() - child.height()),
                  key=lambda child: child.mapToItem(listing, QPointF()).y())
    assert len(rows) >= 4, (listing.property("contentY"), listing.property("contentHeight"), warnings)
    chosen = (rows[2].objectName(), rows[3].objectName(), rows[2].objectName())
    for name in chosen:
        row = find(name)
        before = listing.property("contentY")
        row_y = row.mapToItem(listing, QPointF()).y()
        offsets = [before]

        def record_offset():
            offsets.append(listing.property("contentY"))

        listing.contentYChanged.connect(record_offset)
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, scene(row, row.width() / 2, row.height() / 2))
        target_id = name.removeprefix("sidebarRow_")
        wait_for(lambda: backend.activeSession == target_id and not window.property("sidebarSwitching"),
                 "deep sidebar row did not open")
        QTest.qWait(180)
        listing.contentYChanged.disconnect(record_offset)
        print(f"SIDEBAR_SWITCH {target_id} start={before:.2f} minimum={min(offsets):.2f} "
              f"end={listing.property('contentY'):.2f}", flush=True)
        assert max(abs(value - before) for value in offsets) < 1, (name, before, min(offsets), max(offsets))
        assert abs(find(name).mapToItem(listing, QPointF()).y() - row_y) < 1
    capture("sidebar-scrollbar-session-switch")

    # Searching replaces the list, so the bar must hide with it.
    search_button = find("searchChatsButton")
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                     scene(search_button, search_button.width() / 2, search_button.height() / 2))
    wait_for(lambda: window.property("searchVisible"), "conversation search did not open")
    QTest.qWait(300)
    wait_for(lambda: not bar.isVisible(), "Scroll bar leaked into conversation search")
    back = find("searchBackButton")
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, scene(back, back.width() / 2, back.height() / 2))
    wait_for(lambda: not window.property("searchVisible"), "conversation search did not close")
    wait_for(lambda: bar.isVisible(), "Scroll bar did not return after searching")

    # Leaving the panel starts the fade-out right away.
    QTest.mouseMove(window, QPoint(900, 400))
    wait_for(lambda: bar.property("opacity") < .05, "Scroll bar did not fade out when leaving the sidebar")

    # A collapsed sidebar must not leave the bar behind.
    window.setProperty("sidebarCollapsed", True)
    wait_for(lambda: not bar.isVisible(), "Scroll bar stayed visible while the sidebar collapsed")
    QTest.qWait(300)
    window.setProperty("sidebarCollapsed", False)
    wait_for(lambda: bar.isVisible(), "Scroll bar did not return after expanding the sidebar")

    assert not warnings, "\n".join(warnings)
    print("SIDEBAR_SCROLLBAR_OK: hover fade, drag/wheel sync, last row reachable, hides on search/collapse")
finally:
    backend.close()
    import shiboken6
    shiboken6.delete(engine)
