"""Persist real indexed positions, then open them in a fresh offscreen application."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
seeding = len(sys.argv) == 3 and sys.argv[1] == "--seed"
base = Path(sys.argv[2]) if seeding else Path(tempfile.mkdtemp(prefix="umeko-restart-"))
os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                  UMEKO_PET_TEST_MUTE="1", PI_OFFLINE="1", UMEKO_DATA_DIR=str(base / "profile"),
                  PI_CODING_AGENT_DIR=str(base / "agent"))
if not seeding:
    subprocess.run([sys.executable, __file__, "--seed", str(base)], check=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

import shiboken6
from PySide6.QtCore import QObject
from PySide6.QtTest import QTest
from app.chat_state import ScopeKey, ViewportState
from main import create_application

app, engine, c = create_application()
c._pi_warmup.timeout.disconnect(c._warm_active_pi)
window = engine.rootObjects()[0]
window.resize(1920, 1032)
host = window.findChild(QObject, "conversationHost")
cover = window.findChild(QObject, "chatLoadingOverlay")
offset = 94.14375000000018
sessions = [dict(id=name, title=name, file=str(base / (name + ".jsonl")), workspace=str(base))
            for name in ("row", "entry", "tail")]


def seed():
    for session in sessions:
        name = session["id"]
        with open(session["file"], "w", encoding="utf8", newline="\n") as stream:
            print(json.dumps(dict(type="session", version=3, id=name, cwd=str(base))), file=stream)
            for i in range(72):
                body = f"问题 {i}" if i % 2 == 0 else f"### {name} 回答 {i}\n\n" + "中文正文\n\n" * 6
                message = dict(role="assistant" if i % 2 else "user", content=[dict(type="text", text=body)])
                print(json.dumps(dict(type="message", id=f"m{i}", parentId=f"m{i-1}" if i else None,
                                      message=message), ensure_ascii=False), file=stream)
        snapshot = c.transcripts.open(session["file"])
        assert snapshot.count == 72
        if name == "row":
            state = ViewportState(False, row=33, offset=offset, source_id=str(snapshot.database),
                                  body_revision=snapshot.body_revision, row_count=72)
        elif name == "entry":
            state = ViewportState(False, "m33", row=1, offset=offset)
        else:
            continue
        c._chat_state.put(ScopeKey("session", name), state)
    c._chat_state.flush()


def select(name):
    window.selectSidebar(dict(kind="session", id=name, title=name, selected=False), None, False)
    deadline = time.monotonic() + 15
    while c.activeSession != name or host.property("revealPending"):
        assert time.monotonic() < deadline, name
        QTest.qWait(5)
    QTest.qWait(120)
    return host.property("currentPane")


def check_anchor(pane):
    view = pane.findChild(QObject, "conversation")
    assert not pane.property("restoreTimedOut") and not view.property("restoring")
    assert not c.followTail and c.scrollAnchor == 33
    item = next(i for i in view.property("contentItem").childItems() if i.property("index") == 33)
    assert item.property("bodyReady") and abs(view.property("contentY") - item.y() - offset) < 2


def warm(name, target):
    previous = host.property("currentPane")
    frames, masks = [], []
    view = target.findChild(QObject, "cachedConversation_" + target.property("viewKey"))
    start = time.perf_counter()

    def mask():
        masks.append((cover.isVisible(), target.opacity(), view.property("restoring")))

    def frame():
        pane = host.property("currentPane")
        if pane is None and previous is None and c.activeSession != name:
            return  # Welcome screen before the switch.
        visible = pane in (previous, target) and pane and pane.isVisible() and pane.opacity() == 1
        if visible:
            listing = pane.findChild(QObject, "conversation")
            top = listing.property("contentY")
            visible = any(row.property("bodyReady") and row.isVisible()
                          and row.y() < top + listing.height() and row.y() + row.height() > top
                          for row in listing.property("contentItem").childItems())
        frames.append((pane is target, bool(visible), cover.isVisible(), (time.perf_counter() - start) * 1000))

    signals = [cover.visibleChanged, target.opacityChanged, view.restoringChanged]
    for signal in signals:
        signal.connect(mask)
    window.frameSwapped.connect(frame)
    try:
        assert select(name) is target
    finally:
        window.frameSwapped.disconnect(frame)
        for signal in signals:
            signal.disconnect(mask)
    assert frames and frames[-1][0] and all(f[1] and not f[2] for f in frames), frames
    assert not masks, masks
    assert not target.property("concealed") and not cover.property("loading")
    print(name, "first visible frame (ms)", next(round(f[3], 2) for f in frames if f[0]))


def exercise():
    toasts = []
    c.toast.connect(toasts.append)
    c._sessions = sessions
    c.chatChanged.emit()
    for name in ("entry", "row"):
        pane = select(name)
        check_anchor(pane)
        QTest.qWait(3500)
        check_anchor(pane)
        assert not toasts, toasts
    tail = select("tail")
    warm("row", pane)
    check_anchor(pane)
    warm("tail", tail)
    for _ in range(4):
        c.newSession()
        QTest.qWait(40)
        assert host.property("currentPane") is None
    warm("row", pane)
    warm("tail", tail)
    c._pool._expire_idle(c._pool.find("row").key)
    warm("row", pane)
    check_anchor(pane)
    print("VIEWPORT_RESTART_UI_OK")


try:
    if seeding:
        seed()
    else:
        exercise()
finally:
    c.close()
    shiboken6.delete(engine)
