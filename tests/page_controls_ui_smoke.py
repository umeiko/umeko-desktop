"""Exercise whole-page unregister and immediate reuse with real Qt delegates."""
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                  UMEKO_PET_TEST_MUTE="1", PI_OFFLINE="1")

import shiboken6
from PySide6.QtCore import QObject
from PySide6.QtQml import QQmlEngine, QQmlExpression
from PySide6.QtTest import QTest
from main import create_application


def wait(check):
    deadline = time.monotonic() + 5
    while not check():
        assert time.monotonic() < deadline, check.__code__.co_firstlineno
        QTest.qWait(10)


def exercise(app, engine, backend):
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
    window = engine.rootObjects()[0]
    host = window.findChild(QObject, "conversationHost")

    def qml(code):
        expr = QQmlExpression(QQmlEngine.contextForObject(host), host, code)
        value, _ = expr.evaluate()
        assert not expr.hasError(), expr.error().toString()
        return value

    backend._view.messages = [dict(role="assistant", error=False, text=(
        "Read https://example.org/guide\n\n```python\nvalue = '" + "x" * 250 + "'\n```"))]
    backend.chatChanged.emit()
    backend.transcriptChanged.emit()

    def ready():
        return qml("""currentPane.selection.editors.some(e => e.conversationLinks)
                   && currentPane.selection.editors.some(e => e.objectName.startsWith('codeBlock_'))
                   && currentPane.selection.interactions.some(i => i.interactionPriority === 10)""")

    wait(ready)
    selection = qml("currentPane.selection")
    changes = []
    selection.editorsChanged.connect(lambda: changes.append("editors"))
    selection.interactionsChanged.connect(lambda: changes.append("interactions"))
    for _ in range(5):
        prose = qml("currentPane.selection.editors.find(e => e.conversationLinks)")
        code = qml("currentPane.selection.editors.find(e => e.objectName.startsWith('codeBlock_'))")
        links = prose.findChild(QObject, "conversationLinks")
        syntax = code.findChild(QObject, "syntax_0_1")
        assert links and syntax
        owners = [prose, code, links, syntax, links._timer, syntax.timer, syntax.native,
                  links.document.textDocument(), syntax.document.textDocument()]
        lifetime = links._lifetime
        deliveries = []
        links.resolved.connect(lambda *args, log=deliveries: log.append("links"))
        syntax.changed.connect(lambda log=deliveries: log.append("syntax"))
        changes.clear()
        qml("""{
            const s = currentPane.selection
            s.selectAll()
            s.pressedLink = {editor: s.editors[0], href: "stale"}
            s.dragging = true
            s.pointerMoved = true
            s.refreshSoon()
            Qt.callLater(s.extend)
            Qt.callLater(s.copy)
            releaseBodies(currentPane)
        }""")
        assert sorted(changes) == ["editors", "interactions"], changes
        assert qml("""!currentPane.selection.editors.length && !currentPane.selection.interactions.length
                   && !currentPane.selection.pressedLink && !currentPane.selection.dragging
                   && !currentPane.selection.hasSelection && !currentPane.selection.hoveredTarget""")
        # Reactivate before deferred deletes and queued selection callbacks run.
        app.clipboard().setText("unchanged")
        qml("{ currentPane.renderReady = true; currentPane.activate() }")
        wait(lambda: all(not shiboken6.isValid(obj) for obj in owners))
        assert not lifetime["alive"]
        deliveries.clear()
        wait(ready)
        QTest.qWait(40)
        assert not deliveries and app.clipboard().text() == "unchanged"
        assert qml("currentPane.selection.cursor === null && currentPane.selection.anchor === null")
        assert qml("""currentPane.selection.editors.every(e => e && e.visible)
                   && currentPane.selection.interactions.every(i => !!i)""")
    fresh = qml("currentPane.selection.editors.find(e => e.conversationLinks)")
    observer = fresh.findChild(QObject, "conversationLinks")
    wait(lambda: not observer.pending)
    assert observer.linkInfo("umeko-conversation:0")["target"] == "https://example.org/guide"
    qml("{ currentPane.selection.selectAll(); currentPane.selection.copy() }")
    assert "guide" in app.clipboard().text() and "value =" in app.clipboard().text()

    # A structural reset also destroys the delegates, but keeps the pane.
    model = backend.messageModel
    changes.clear()
    model.beginResetModel()
    try:
        assert sorted(changes) == ["editors", "interactions"], changes
    finally:
        model.endResetModel()
    wait(lambda: not shiboken6.isValid(observer) and ready())
    assert not selection.property("hasSelection")

    changes.clear()
    qml("evict(currentPane.viewKey)")
    assert sorted(changes) == ["editors", "interactions"], changes
    wait(lambda: not shiboken6.isValid(selection))
    assert not warnings, warnings


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="umeko-page-controls-") as folder:
        os.environ.update(UMEKO_DATA_DIR=str(Path(folder) / "profile"),
                          PI_CODING_AGENT_DIR=str(Path(folder) / "agent"))
        app, engine, backend = create_application()
        try:
            exercise(app, engine, backend)
        finally:
            backend.close()
            shiboken6.delete(engine)
    print("PAGE_CONTROLS_UI_OK")
