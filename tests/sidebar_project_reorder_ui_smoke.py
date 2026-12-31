"""Drag project folders in the sidebar to reorder them and keep the order on restart."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
RESTORE = "--check-restore" in sys.argv
if not RESTORE:
    os.environ["UMEKO_DATA_DIR"] = tempfile.mkdtemp(prefix="umeko-project-reorder-")
os.environ.setdefault("UMEKO_LANGUAGE", "zh")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
from PySide6.QtCore import QMetaObject, QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from app.storage import Store
from main import create_application

NAMES = ("合成甲项目", "合成乙项目", "合成丙项目")
PROFILE = Path(os.environ["UMEKO_DATA_DIR"])
FIXTURES = PROFILE / "fixture-projects"
SESSIONS = (
    ("fixture-a1", NAMES[0], "整理季度报表"),
    ("fixture-a2", NAMES[0], "补充数据来源"),
    ("fixture-b1", NAMES[1], "重构导入脚本"),
)


def seed():
    store = Store()
    for name in NAMES:
        folder = FIXTURES / name
        folder.mkdir(parents=True, exist_ok=True)
        path = str(folder.resolve())
        store.data["projects"].append({
            "id": hashlib.sha256(os.path.normcase(path).encode()).hexdigest()[:16],
            "name": name, "path": path})
    store.save()
    session_dir = store.directory / "pi" / "sessions"
    session_dir.mkdir(parents=True, exist_ok=True)
    sessions = []
    for identifier, project, title in SESSIONS:
        history = session_dir / (identifier + ".jsonl")
        history.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in [
            {"type": "session", "id": identifier, "cwd": str((FIXTURES / project).resolve())},
            {"type": "message", "id": identifier + "-u", "message": {"role": "user", "content": [{"type": "text", "text": title}]}},
            {"type": "message", "id": identifier + "-a", "parentId": identifier + "-u", "message": {"role": "assistant", "content": [{"type": "text", "text": "已完成。"}]}},
        ]) + "\n", encoding="utf-8")
        sessions.append({"id": identifier, "title": title, "file": str(history),
                         "workspace": str((FIXTURES / project).resolve()), "backend": "pi"})
    (store.directory / "sessions.json").write_text(json.dumps(sessions, ensure_ascii=False), encoding="utf-8")


if not RESTORE:
    seed()

app, engine, backend = create_application()
window = engine.rootObjects()[0]
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))


def find(name):
    stack = [window.contentItem()]
    while stack:
        item = stack.pop()
        if item.objectName() == name and item.isVisible(): return item
        stack.extend(item.childItems())
    return None


def wait(predicate, label):
    for _ in range(400):
        value = predicate()
        if value: return value
        QTest.qWait(10)
    raise AssertionError(label + "\n" + "\n".join(warnings))


def rows():
    return [row for row in backend.projectRows if row["kind"] == "project"]


def names():
    return [row["name"] for row in rows()]


def stored_names():
    return [row["name"] for row in Store(backend.store.directory).data["projects"]]


def row_item(name):
    row = next(item for item in rows() if item["name"] == name)
    return wait(lambda: find("sidebarRow_" + row["id"]), "missing sidebar row " + name)


def row_point(name, height=None):
    item = row_item(name)
    y = item.height() / 2 if height is None else height
    return item.mapToScene(QPointF(item.width() / 2, y)).toPoint()


def drag(source, destination, before_release=None, steps=6):
    start = row_point(source) if isinstance(source, str) else source
    QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, start)
    QTest.qWait(30)
    for step in range(1, steps + 1):
        QTest.mouseMove(window, QPoint(round(start.x() + (destination.x() - start.x()) * step / steps),
                                       round(start.y() + (destination.y() - start.y()) * step / steps)))
        QTest.qWait(20)
    if before_release: before_release()
    QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, destination)
    QTest.qWait(120)


def session_order():
    return [row["id"] for row in backend.projectRows if row["kind"] == "session"
            and row["id"] in ("fixture-a1", "fixture-a2")]


def session_point(identifier, y):
    item = wait(lambda: find("sidebarRow_" + identifier), "missing session " + identifier)
    return item.mapToScene(QPointF(item.width() / 2, y)).toPoint()


def test_session_drag():
    window.requestActivate()
    wait(window.isActive, "acceptance window did not receive focus")
    original = session_order()
    first, last = original
    def assert_pending():
        assert session_order() == original
        assert window.property("draggedSession") is not None
        capture("sidebar-session-order-dragging")
    capture("sidebar-session-order-before")
    drag(session_point(last, 16), session_point(first, 3),
         lambda: QTest.keyClick(window, Qt.Key_Escape))
    assert session_order() == original
    def assert_cross_project():
        assert find("sessionDropIndicator")
        assert session_order() == original
    drag(session_point(last, 16), session_point("fixture-b1", 3), assert_cross_project)
    cancel = wait(lambda: find("cancelSessionTransfer"), "missing cross-project confirmation")
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, cancel.mapToScene(cancel.boundingRect().center()).toPoint())
    wait(lambda: not find("cancelSessionTransfer"), "dialog did not close")
    assert session_order() == original
    drag(session_point(last, 16), session_point(first, 3), assert_pending)
    wait(lambda: session_order() == [last, first], "session drop did not reorder")
    capture("sidebar-session-order-after")
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, session_point(first, 16))
    wait(lambda: backend.activeSession == first, "session click did not select")
    assert session_order() == [last, first]
    item = find("sidebarRow_" + first)
    drag(session_point(last, 16), session_point(first, item.height() + 1))
    wait(lambda: session_order() == original, "session drop in the row gap was lost")
    drag(session_point(last, 16), session_point(first, 3))
    wait(lambda: session_order() == [last, first], "session order before restart")
    (PROFILE / "session-order.json").write_text(json.dumps(session_order()), encoding="utf-8")


def capture(name):
    path = ROOT / "artifacts/screenshots" / (name + ".png")
    path.parent.mkdir(parents=True, exist_ok=True)
    assert window.grabWindow().save(str(path))


def settle(expected):
    wait(lambda: names() == list(expected), "sidebar order did not settle: %r" % (names(),))


try:
    QTest.qWait(200)
    window.resize(1360, 860)
    QTest.qWait(300)

    if RESTORE:
        expected = json.loads((PROFILE / "reorder.json").read_text(encoding="utf-8"))
        settle(expected)
        assert session_order() == json.loads((PROFILE / "session-order.json").read_text())
        assert stored_names() == expected, stored_names()
        first, last = session_order()
        backend.store.data["sessionMeta"][first]["lastRunAt"] = 1766640000000
        backend.store.data["sessionMeta"][last]["lastRunAt"] = 1766650000000
        backend.chatChanged.emit()
        assert session_order() == [first, last]
        QTest.mouseClick(window, Qt.RightButton, Qt.NoModifier, row_point(NAMES[0]))
        action = wait(lambda: find("contextSortProjectByRecent"), "missing recent order action")
        QTest.qWait(140)
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, action.mapToScene(action.boundingRect().center()).toPoint())
        wait(lambda: session_order() == [last, first], "recent order was not restored")
        assert stored_names() == expected
        assert not warnings, "\n".join(warnings)
        print("PROJECT_REORDER_RESTORE_OK")
    else:
        settle(NAMES)
        test_session_drag()
        capture("sidebar-project-order-before")
        # Dragging a folder above the first folder inserts it at the top.
        def first_drag_state():
            source = next(row["id"] for row in rows() if row["name"] == NAMES[2])
            assert window.property("draggingProjectId") == source, window.property("draggingProjectId")
            visual = find("sidebarRowVisual_" + source)
            preview = find("sidebarSessionDragPreview")
            assert visual.parentItem() == preview and visual.size() == row_item(NAMES[2]).size()
            assert find("newProjectSession_" + source).parentItem() == visual
            assert find("toggleProject_" + source).parentItem() == visual
            center = visual.mapToScene(QPointF(visual.width() / 2, visual.height() / 2)).toPoint()
            assert (center - row_point(NAMES[0], 3)).manhattanLength() <= 2
            line = window.property("projectDropLine")
            target = row_item(NAMES[0])
            assert abs(line - target.y()) < 1, (line, target.y())
            assert find("projectDropIndicator") is not None, "Drop indicator did not show"
            assert names() == list(NAMES), "Dragging reordered folders before release"
            assert stored_names() == list(NAMES), "Dragging persisted before release"
            capture("sidebar-project-order-dragging")
        drag(NAMES[2], row_point(NAMES[0], 3), lambda: QTest.keyClick(window, Qt.Key_Escape))
        assert not window.property("draggingProjectId") and stored_names() == list(NAMES)
        drag(NAMES[2], row_point(NAMES[0], 3) + QPoint(500, 0))
        assert not window.property("draggingProjectId") and stored_names() == list(NAMES)
        drag(NAMES[2], row_point(NAMES[0], 3), first_drag_state)
        settle((NAMES[2], NAMES[0], NAMES[1]))
        assert stored_names() == [NAMES[2], NAMES[0], NAMES[1]], stored_names()
        assert find("projectDropIndicator") is None, "Drop indicator stayed after release"
        capture("sidebar-project-order-after")

        # Dropping between two folders inserts at the pointer position.
        drag(NAMES[1], row_point(NAMES[0], 3))
        settle((NAMES[2], NAMES[1], NAMES[0]))
        assert stored_names() == [NAMES[2], NAMES[1], NAMES[0]], stored_names()

        # Dragging below the last folder moves it to the end of the list.
        drag(NAMES[1], row_point(NAMES[0], 35))
        settle((NAMES[2], NAMES[0], NAMES[1]))
        assert stored_names() == [NAMES[2], NAMES[0], NAMES[1]], stored_names()

        # QTest's drag starts after a 10px move, so every real gesture reorders
        # at most once; a plain click still selects without writing.
        before = stored_names()
        click = row_point(NAMES[1])
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, click)
        QTest.qWait(120)
        assert stored_names() == before, "Clicking a folder reordered it"
        assert backend._view.workspace == str((FIXTURES / NAMES[1]).resolve()), backend._view.workspace

        # Pinned folders stay in their own group: dragging above the block
        # clamps to the head of the unpinned group instead of reordering across.
        pinned = next(row["id"] for row in rows() if row["name"] == NAMES[1])
        backend.togglePinned("project", pinned)
        settle((NAMES[1], NAMES[2], NAMES[0]))
        # Drag against the new on-screen positions after the Qt Quick layout.
        wait(lambda: row_point(NAMES[1]).y() < row_point(NAMES[2]).y() < row_point(NAMES[0]).y(),
             "pinned folder did not reach the top onscreen")
        drag(NAMES[0], row_point(NAMES[1], 3))
        settle((NAMES[1], NAMES[0], NAMES[2]))
        assert names()[0] == NAMES[1], "Pinned folder did not stay above the unpinned group"
        assert stored_names() == [NAMES[0], NAMES[2], NAMES[1]], stored_names()
        QTest.mouseMove(window, QPoint(900, 700))
        QTest.qWait(120)
        capture("sidebar-project-order-pinned")
        backend.togglePinned("project", pinned)
        settle((NAMES[0], NAMES[2], NAMES[1]))

        # A long list keeps scrolling while the pointer rests on an edge, so
        # folders below the viewport stay reachable in one gesture.
        extras = []
        for index in range(24):
            name = "附加项目%02d" % (index + 1)
            folder = FIXTURES / "extra" / name
            folder.mkdir(parents=True, exist_ok=True)
            path = str(folder.resolve())
            extras.append({"id": hashlib.sha256(os.path.normcase(path).encode()).hexdigest()[:16],
                           "name": name, "path": path})
        backend.store.data["projects"].extend(extras)
        backend.chatChanged.emit()
        wait(lambda: len(rows()) == len(NAMES) + len(extras), "extra folders did not load")
        listing = find("projectList")
        wait(lambda: listing.property("contentHeight") > listing.height() + 100, "long sidebar did not lay out")

        # A session can cross multiple screens without losing the drag or its destination.
        listing.positionViewAtBeginning()
        QTest.qWait(100)
        start = session_point("fixture-a2", 16)
        end = listing.mapToScene(QPointF(listing.width() / 2, listing.height() - 8)).toPoint()
        def check_session_edge():
            wait(lambda: listing.property("atYEnd"), "session drag did not reach last project")
            wait(lambda: find("sessionDropIndicator"), "missing indicator at bottom")
        drag(start, end, check_session_edge)
        cancel = wait(lambda: find("cancelSessionTransfer"), "session drop lost during scrolling")
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, cancel.mapToScene(cancel.boundingRect().center()).toPoint())
        wait(lambda: not find("cancelSessionTransfer"), "dialog did not close")

        def position_at_end():
            # ListView refines the scroll extent as it lays out the new delegates.
            assert QMetaObject.invokeMethod(listing, "forceLayout")
            assert QMetaObject.invokeMethod(listing, "positionViewAtEnd")
            return listing.property("atYEnd")

        wait(position_at_end, "sidebar did not reach the end")
        bottom = listing.property("contentY")
        edge = listing.mapToScene(QPointF(listing.width() / 2, 6)).toPoint()
        start = row_point(extras[-1]["name"])
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, start)
        QTest.qWait(30)
        QTest.mouseMove(window, QPoint(start.x(), start.y() - 22))
        QTest.qWait(40)
        QTest.mouseMove(window, edge)
        wait(lambda: listing.property("contentY") < bottom - 40, "edge drag did not scroll the list")
        wait(lambda: listing.property("atYBeginning"), "auto-scroll stopped before the top")
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, edge)
        QTest.qWait(200)
        assert names()[0] == extras[-1]["name"], names()[:3]
        capture("sidebar-project-order-long-list")

        expected = names()
        (PROFILE / "reorder.json").write_text(json.dumps(expected, ensure_ascii=False), encoding="utf-8")
        assert not warnings, "\n".join(warnings)
        backend.close()
        result = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--check-restore"],
                                capture_output=True, text=True, timeout=60, cwd=ROOT)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "PROJECT_REORDER_RESTORE_OK" in result.stdout
        print("PROJECT_REORDER_OK: pointer drag, no write before drop, click-only selection, pinned grouping, edge scroll and restart")
finally:
    backend.close()
    import shiboken6
    shiboken6.delete(engine)
