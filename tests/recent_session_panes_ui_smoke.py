"""Exercise the native pane LRU independently of the longer-lived model LRU."""
import gc
import json
import os
from pathlib import Path
from statistics import median
import sys
import tempfile
import time
import weakref
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
base = Path(tempfile.mkdtemp(prefix="umeko-recent-panes-"))
os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                  UMEKO_PET_TEST_MUTE="1", PI_OFFLINE="1",
                  UMEKO_DATA_DIR=str(base / "profile"), PI_CODING_AGENT_DIR=str(base / "agent"))

import shiboken6
from PySide6.QtCore import QObject, QEvent, QEventLoop, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QKeyEvent, QWheelEvent
from app.text_links import TextLinks
from main import create_application

app, engine, c = create_application()
window = engine.rootObjects()[0]
window.resize(1300, 1000)
host = window.findChild(QObject, "conversationHost")
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
counts = []
host.retainedCountChanged.connect(lambda: counts.append(host.property("retainedCount")))


def drain(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def wait(predicate, label):
    deadline = time.monotonic() + 20
    while not predicate():
        assert time.monotonic() < deadline, (label, c.activeSession, warnings[:3])
        drain(3)


def seed(name):
    directory = c.store.directory / "pi/sessions"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (name + ".jsonl")
    stamp = "2026-11-12T12:00:00Z"
    with path.open("w", encoding="utf8", newline="\n") as stream:
        print(json.dumps(dict(type="session", version=3, id=name, cwd=str(base), timestamp=stamp)), file=stream)
        for i in range(500):
            text = f"{name} row {i}\n\n" + ("A paragraph of text. " * 16 + "\n\n~~~python\nprint(123)\n~~~" if i % 2 else "Question")
            message = dict(role="assistant" if i % 2 else "user", content=[dict(type="text", text=text)], timestamp=i)
            print(json.dumps(dict(type="message", id=str(i), parentId=str(i-1) if i else None,
                                  timestamp=stamp, message=message)), file=stream)
    return dict(id=name, title=name, file=str(path), workspace=str(base))


def visual_tree(pane):
    pending = [pane]
    while pending:
        item = pending.pop()
        yield item
        pending.extend(item.childItems())


def editors(pane):
    return [item for item in visual_tree(pane) if item.objectName().startswith("selectText_")]


def tail(pane, text):
    return next((e for e in editors(pane) if e.isVisible() and text in e.property("text")), None)


def switch(name, expected=None):
    start = time.perf_counter()
    c.openSession(name)
    wait(lambda: c.activeSession == name and not host.property("revealPending"), "reveal")
    pane = host.property("currentPane")
    view = pane.findChild(QObject, "conversation")
    wait(lambda: not view.property("restoring") and view.property("atYEnd")
         and tail(pane, expected or f"{name} row 499"), "latest body")
    elapsed = (time.perf_counter() - start) * 1000
    assert c.messageModel.paged and view.property("followTail")
    assert pane.property("messageModel") is c.messageModel
    assert not pane.findChild(QObject, "chatSelection").property("hasSelection")
    drain(80)
    return pane, elapsed


def destroyed(objects):
    wait(lambda: not any(map(shiboken6.isValid, objects)), "pane or child still alive")


def shortcut(key):
    for kind in (QEvent.KeyPress, QEvent.KeyRelease):
        app.sendEvent(window, QKeyEvent(kind, key, Qt.ControlModifier))


def browse(pane):
    view = pane.findChild(QObject, "conversation")
    point = view.mapToScene(view.boundingRect().center())
    app.sendEvent(window, QWheelEvent(point, QPointF(window.mapToGlobal(point.toPoint())),
                                     QPoint(), QPoint(0, 720), Qt.NoButton, Qt.NoModifier,
                                     Qt.ScrollUpdate, False))
    wait(lambda: not view.property("followTail") and not view.property("atYEnd"), "wheel")
    drain(350)
    return view


def check_cached_input(a):
    view = browse(a)
    anchor, offset = c.scrollAnchor, c.scrollPosition
    selection = a.findChild(QObject, "chatSelection")
    selection.selectAll()
    d, _ = switch("d")
    assert not selection.isEnabled() and not selection.property("hasSelection")
    other = d.findChild(QObject, "chatSelection")
    other.selectAll()
    shortcut(Qt.Key_C)
    wait(lambda: "d row 499" in app.clipboard().text(), "copy active history")
    assert "a row" not in app.clipboard().text()
    shortcut(Qt.Key_F)
    assert not selection.hasActiveFocus() and not selection.property("hasSelection")
    other.clear()
    browse(d).jumpToLatest()
    wait(lambda: c.followTail and not d.findChild(QObject, "conversation").property("restoring"), "latest")
    c.openSession("a")
    wait(lambda: c.activeSession == "a" and not host.property("revealPending"), "resume reading")
    assert host.property("currentPane") is a and not view.property("followTail")
    assert c.scrollAnchor == anchor and abs(c.scrollPosition - offset) < 2
    view.jumpToLatest()
    wait(lambda: view.property("atYEnd") and not view.property("restoring"), "active tail")


def check_lifecycle():
    # Use the local Pi bridge for the fork. No inference is needed.
    class Offline:
        ready = True

        def complete(self, *args, **kwargs):
            raise AssertionError("unexpected inference")

    c.gateway.adapter = Offline()
    c.store.data["desktop"].update(composerSuggestions=False, autoTitleEnabled=False)
    c.store.data.update(selectedProvider="internal", selectedModel="umeko-default",
                        providers=[dict(id="internal", name="Fixture", api="internal", baseUrl="", key="",
                                        models=[dict(upstream="default", alias="umeko-default")])])
    source = host.property("currentPane")
    project = c.store.data["activeProject"]
    c.cowork.toggle()
    wait(lambda: c.cowork.active and not host.property("revealPending"), "CoWork home")
    assert not source.isVisible() and not source.isEnabled()
    assert host.property("currentPane").property("officeMode")
    c.cowork.leave()
    wait(lambda: c.activeSession == "b" and not host.property("revealPending"), "coding")
    assert tail(source, "b row 499") and not source.property("officeMode")
    c.forkSession()
    wait(lambda: c.activeSession and c.activeSession != "b" and not c.busy
         and c.messageCount == 500 and not host.property("revealPending"), "fork")
    fork = host.property("currentPane")
    assert fork is not source and fork.property("messageModel") is not source.property("messageModel")
    other = base / "other"
    other.mkdir()
    assert c.setWorkspace(str(other))
    wait(lambda: not host.property("revealPending"), "workspace")
    assert not fork.isVisible() and not fork.isEnabled() and c.messageCount == 0
    current, _ = switch("b")
    c.sessionFiles.clearProjectSessions(project)
    wait(lambda: not c.sessionFiles.busy, "clear")
    assert "b" in c.sessionFiles.deleted and not c.messageCount
    destroyed([current, fork])


def exercise():
    assert c.blankConversation()
    assert not host.property("revealPending")
    assert not window.findChild(QObject, "chatLoadingOverlay").isVisible()
    assert window.findChild(QObject, "composer").isEnabled()
    c._sessions = [seed(name) for name in "abcd"]
    c.chatChanged.emit()
    panes = {}
    for name in "abc":
        panes[name] = switch(name)[0]
        # Let the initial tail finish asynchronous page and delegate loading
        # before counting editors created by a switch.
        drain(300)
    # Interrupt a cold attachment before its first frame, with the returning
    # viewport invalidated so it cannot take the synchronous reuse shortcut.
    host.releaseBodies(panes["b"])
    c.openSession("b")
    assert host.property("revealPending") and panes["c"].property("holding")
    panes["c"].setProperty("layoutDirty", True)
    c.openSession("c")
    assert panes["c"].isVisible() and panes["c"].opacity() == 1
    wait(lambda: not host.property("revealPending"), "interrupted return")
    switch("b")
    switch("c")
    original = {name: editors(pane) for name, pane in panes.items()}
    assert all(original.values())
    selection = panes["c"].findChild(QObject, "chatSelection")
    selection.selectAll()
    assert selection.property("hasSelection")

    # Each SelectableText owns exactly one TextLinks. Count even editors that
    # disappear between frames, without adding a counter to production QML.
    created = 0
    init = TextLinks.__init__

    def count_init(self, *args, **kwargs):
        nonlocal created
        created += 1
        init(self, *args, **kwargs)

    warm, rebuild = [], []
    with patch.object(TextLinks, "__init__", count_init):
        for name in "abcabc":
            pane, ms = switch(name)
            warm.append(ms)
            assert pane is panes[name], name
            assert set(editors(pane)) == set(original[name]), (name, created)
            assert not selection.property("hasSelection")
        assert created == 0, created

        # All four models fit. Touch A again so the next victim must be B.
        switch("a")
        oldest = panes["b"]
        switch("d")
        destroyed([oldest, *original["b"]])
        assert created > 0 and shiboken6.isValid(panes["a"])
    assert max(counts) == 3

    # Compare with a model hit that requires new controls. Keep references to
    # each outgoing pane and its editors until Qt drains deferred deletes.
    order = [panes["c"], panes["a"], host.property("currentPane")]
    del original, selection, panes, oldest
    helpers = []

    def observe(self, *args, **kwargs):
        init(self, *args, **kwargs)
        helpers.append(weakref.ref(self))

    retired = []
    with patch.object(TextLinks, "__init__", observe):
        for name in "bcad" * 9:
            victim = order.pop(0)
            objects = [victim, *editors(victim)]
            assert c.cachedConversationToken(name)
            first = len(helpers)
            pane, ms = switch(name)
            retired.append(helpers[first:])
            order.append(pane)
            rebuild.append(ms)
            destroyed(objects)
            del objects, victim
            assert host.property("retainedCount") == 3
    drain(100)
    engine.collectGarbage()
    gc.collect()
    assert all(retired), "no editor helpers observed on a rebuild"
    assert all(ref() is None for group in retired[:-3] for ref in group), "evicted editor helpers retained"
    assert median(warm) < median(rebuild), (warm, rebuild)
    print(f"warm={median(warm):.2f}ms rebuild={median(rebuild):.2f}ms warm_editors=0 evictions={len(rebuild)}")

    a = order[1]
    editor = next(e for e in editors(a) if "a row 499" in e.property("text"))
    size, color = editor.property("font").pixelSize(), editor.property("color")
    c.setDark(not c.store.data["dark"])
    c.setFontScale(1.25)
    current, _ = switch("a")
    assert current is a
    updated = tail(a, "a row 499")
    assert updated.property("font").pixelSize() > size and updated.property("color") != color
    check_cached_input(a)

    record = c._view
    record.phase, record.action = "running", "prompt"
    c._handle_pi_event(record, {"type": "user_start", "text": "continue"})
    c._handle_pi_event(record, {"type": "delta", "text": "only in A"})
    wait(lambda: tail(a, "only in A"), "active stream")
    d, _ = switch("d")
    c._handle_pi_event(record, {"type": "delta", "text": " while away"})
    drain(100)
    assert not tail(d, "only in A") and c.messageCount == 500
    assert switch("a", "only in A while away")[0] is a
    switch("d")
    c._handle_pi_event(record, {"type": "user_start", "text": "background question"})
    c._handle_pi_event(record, {"type": "delta", "text": "new background answer"})
    assert c.messageCount == 500 and not tail(d, "new background answer")
    assert switch("a", "new background answer")[0] is a
    assert c.messageCount == 504
    browse(a)
    switch("d")
    for state in ("running", "done"):
        c._handle_pi_event(record, dict(type="tool", id="away", name="read", state=state,
                                        args={"path": "only-a.txt"}, result="A tool result"))
    c._handle_pi_event(record, dict(type="assistant_start"))
    c._handle_pi_event(record, dict(type="message", role="assistant", text="A final response"))
    c._handle_pi_event(record, dict(type="done"))
    drain(100)
    assert not record.busy and not tail(d, "A final response")
    assert not any(i.objectName() == "toolHistorySummary" for i in visual_tree(d))
    assert switch("a", "A final response")[0] is a
    assert tail(a, "new background answer")
    header = next(i for i in visual_tree(a) if i.objectName() == "toolHistoryHeader" and i.isVisible())
    group = header.parentItem()
    tool, = group.property("actualTools").toVariant()
    assert not group.property("running") and tool["state"] == "done"
    assert tool["id"] == "away" and tool["result"] == "A tool result"
    switch("d")
    c.archiveSession("a", True)
    destroyed([a])
    assert c.renameSession("c", "Renamed history")
    wait(lambda: "c" not in c._management_jobs, "rename")
    assert c._pool.find("c").title == "Renamed history"
    destroyed([order[0]])
    switch("b")
    c.deleteSession("d")
    wait(lambda: not c.sessionFiles.busy, "delete")
    assert "d" in c.sessionFiles.deleted
    destroyed([d])
    # Interrupt a staged activation before the next frame.
    c.openSession("c")
    c.openSession("b")
    wait(lambda: not host.property("revealPending"), "rapid switch")
    assert tail(host.property("currentPane"), "b row 499")
    assert c.activeSession == "b" and max(counts) == 3
    check_lifecycle()
    c._sessions = [seed(name) for name in "xyz"]
    c.chatChanged.emit()
    panes = {name: switch(name)[0] for name in "xyz"}
    host.releaseBodies(panes["x"])
    cover = window.findChild(QObject, "chatLoadingOverlay")
    frames = []

    def sample():
        if c.activeSession == "x":
            frames.append((panes["x"].property("renderReady"), host.property("revealPending"),
                           cover.isVisible(), cover.opacity(), cover.property("shown")))

    c.viewChanged.connect(sample)
    window.afterAnimating.connect(sample)
    try:
        window.selectSidebar(dict(kind="session", id="x", title="x"), None, False)
        assert cover.property("loading")
        wait(lambda: c.activeSession == "x" and not host.property("revealPending"), "cold reattach")
        assert panes["x"].property("firstPaintReady")
        wait(lambda: not cover.isVisible(), "mask removed")
    finally:
        window.afterAnimating.disconnect(sample)
        c.viewChanged.disconnect(sample)
    assert any(not ready and pending and not shown for ready, pending, _, _, shown in frames), frames
    assert all(visible and opacity == 1 for ready, pending, visible, opacity, _ in frames
               if pending or not ready), frames
    for _ in range(4):
        c.newSession()
        drain(30)
        assert host.property("currentPane") is None
        assert host.property("retainedCount") == 3 and all(map(shiboken6.isValid, panes.values()))
    for name in "xyz":
        assert switch(name)[0] is panes[name]
    # A parked target is prepared synchronously but committed on the next
    # turn. Drop its resident body in that gap and require a fresh first paint.
    target = c._pool.find("x")
    host.releaseBodies(panes["x"])
    window.selectSidebar(dict(kind="session", id="x", title="x"), None, False)
    assert c.sessionPreview.prepared["source"] == "resident"
    c._pool._clear_body(target)
    assert not target.loaded and target.key not in c._conversation_views.models
    wait(lambda: c.activeSession == "x" and not host.property("revealPending")
         and tail(host.property("currentPane"), "x row 499"), "discarded preview reloaded")
    assert c.messageCount == 500 and not window.property("sidebarSwitching")
    assert not shiboken6.isValid(panes["x"])
    assert not warnings, warnings[:5]
    print("RECENT_SESSION_PANES_UI_OK")


try:
    exercise()
finally:
    c.close()
    shiboken6.delete(engine)
