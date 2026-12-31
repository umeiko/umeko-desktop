"""Restore a reading anchor through Pi's metadata writes and native pane eviction."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
base = Path(tempfile.mkdtemp(prefix="umeko-scroll-restore-"))
os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                  UMEKO_PET_TEST_MUTE="1", PI_OFFLINE="1", UMEKO_DATA_DIR=str(base / "profile"),
                  PI_CODING_AGENT_DIR=str(base / "agent"))

import shiboken6
from PySide6.QtCore import QObject, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from main import create_application

app, engine, c = create_application()
window = engine.rootObjects()[0]
window.resize(1320, 860)
host = window.findChild(QObject, "conversationHost")
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))


def wait(predicate, label):
    deadline = time.monotonic() + 20
    while not predicate():
        assert time.monotonic() < deadline, (label, c.activeSession, warnings[:3])
        QTest.qWait(10)


def seed(name):
    path = base / f"{name}.jsonl"
    stamp = "2026-12-27T22:23:00Z"
    with path.open("w", encoding="utf-8", newline="\n") as out:
        print(json.dumps(dict(type="session", version=3, id=name, cwd=str(base), timestamp=stamp)), file=out)
        for i in range(120):
            n = i // 2 + 1
            body = (f"### Document {name} {n}\n\n- **任务** {n}\n- 列表与中文正文\n\n"
                    f"```python\nprint({n})\n```\n\n[查看文档](README.md)")
            message = (dict(role="assistant", content=[dict(type="text", text=body)], stopReason="stop")
                       if i % 2 else dict(role="user", content=f"问题 {name} {n}"))
            print(json.dumps(dict(type="message", id=f"m{i+1}", parentId=f"m{i}" if i else None,
                                  timestamp=stamp, message=message), ensure_ascii=False), file=out)
    return dict(id=name, title="Dense " + name, file=str(path), workspace=str(base))


def select(name):
    window.selectSidebar(dict(kind="session", id=name, title="Dense " + name, selected=False), None, False)
    wait(lambda: c.activeSession == name and not host.property("revealPending"), name)
    pane = host.property("currentPane")
    view = pane.findChild(QObject, "conversation")
    wait(lambda: view.property("count") and not view.property("restoring"), "positioned")
    QTest.qWait(180)
    return pane, view


def distance(view):
    return view.property("bottomY") - view.property("contentY")


def read(view, ticks):
    point = QPointF(620, 350)
    for _ in range(ticks):
        app.sendEvent(window, QWheelEvent(point, QPointF(window.mapToGlobal(point.toPoint())),
                                         QPoint(), QPoint(0, 120), Qt.NoButton, Qt.NoModifier,
                                         Qt.NoScrollPhase, False))
        QTest.qWait(12)
    wait(lambda: not view.property("pendingWheelPixels") and not c.followTail, "wheel")
    QTest.qWait(350)
    assert not view.property("nearBottom") and not view.property("atYEnd")
    return c.scrollAnchor, c.scrollPosition


def restored(view, anchor):
    index, offset = anchor
    assert not view.property("followTail") and not view.property("atYEnd")
    assert c.scrollAnchor == index and abs(c.scrollPosition - offset) < 2, (anchor, c.scrollAnchor, c.scrollPosition)
    # ListView may rebase contentY as estimates change. Check the rendered row too.
    item = next(i for i in view.property("contentItem").childItems() if i.property("index") == index)
    assert item.property("bodyReady") and abs(view.property("contentY") - item.y() - offset) < 2


def exercise():
    # Replay the two Pi writes at deterministic points, independent of Node startup.
    c._pi_warmup.timeout.disconnect(c._warm_active_pi)
    c._sessions = [seed(name) for name in "ABCD"]
    c.chatChanged.emit()
    a, view = select("A")
    model = c.messageModel
    original = model.snapshot
    anchor = read(view, 5)
    gap = distance(view)
    assert abs(gap - 300) < 2 and anchor[0] in (115, 116, 117), (gap, anchor)
    path = Path(c._view.file)
    with path.open("a", encoding="utf-8", newline="\n") as out:
        print(json.dumps(dict(type="custom", customType="umeko-archive-quota-base", id="quota",
                              parentId="m120", data=dict(version=1, baselineCalls=0, sessionId="A"))), file=out)
    _, other = select("B")
    assert not a.isVisible() and other.property("atYEnd") and c.followTail
    assert select("A")[0] is a and c.messageModel is model
    assert model.snapshot.prefix_revision == original.revision and model.snapshot.prefix_rows == 120
    restored(view, anchor)
    assert abs(distance(view) - gap) < 2
    print("warm", anchor, gap, distance(view), flush=True)

    anchor = read(view, 12)
    with path.open("a", encoding="utf-8", newline="\n") as out:
        print(json.dumps(dict(type="thinking_level_change", id="thinking", parentId="quota",
                              thinkingLevel="off")), file=out)
    for name in "BCD":
        _, other = select(name)
        assert other.property("atYEnd") and c.followTail
    assert not shiboken6.isValid(a) and host.property("retainedCount") == 3
    window.resize(1240, 790)
    a, view = select("A")
    assert c.messageModel is model
    restored(view, anchor)

    record = c._view
    record.phase, record.action = "running", "prompt"
    c._handle_pi_event(record, dict(type="user_start", text="continue"))
    c._handle_pi_event(record, dict(type="delta", text="streaming"))
    # user_start creates the assistant placeholder before the batched delta
    # is displayed. Switch after the foreground text has actually arrived.
    wait(lambda: c.messageCount == 122 and "streaming" in c.displayMessage(121)["text"], "foreground stream")
    wait(lambda: record.projection_dirty_from is None, "foreground projection")
    restored(view, anchor)
    select("B")
    window.resize(1320, 860)
    assert select("A")[0] is a
    restored(view, anchor)
    view.jumpToLatest()
    wait(lambda: c.followTail and view.property("atYEnd") and not view.property("restoring"), "latest")
    select("B")
    c._handle_pi_event(record, dict(type="delta", text=" while hidden"))
    assert select("A")[0] is a and view.property("atYEnd") and c.followTail
    assert "while hidden" in c.displayMessage(121)["text"]
    record.phase, record.action = "idle", ""

    # A replacement answer has the same row count but invalidates the old view.
    _, other = select("B")
    read(other, 5)
    path = Path(c._view.file)
    select("C")
    with path.open("a", encoding="utf-8", newline="\n") as out:
        print(json.dumps(dict(type="message", id="replacement", parentId="m119",
                              message=dict(role="assistant", content="replacement answer"))), file=out)
    _, other = select("B")
    assert c.messageCount == 120 and "replacement answer" in c.displayMessage(119)["text"]
    assert c.followTail and other.property("atYEnd")
    # Live rows have no transcript index. Check the rendered offset after
    # switching away and appending a background message.
    from app.pi_sessions import SessionState
    live = SessionState(id="live", messages=[dict(role="user", text=f"Question {i}") for i in range(120)])
    c._sessions.append(dict(id="live", title="Live", file="", workspace=str(base)))
    c._pool.touch(live)
    _, view = select("live")
    anchor = read(view, 6)
    select("C")
    live.messages.append(dict(role="user", text="Later"))
    _, view = select("live")
    restored(view, anchor)
    assert not warnings, warnings[:5]
    print("SCROLL_RESTORE_UI_OK")


try:
    exercise()
finally:
    c.close()
    shiboken6.delete(engine)
