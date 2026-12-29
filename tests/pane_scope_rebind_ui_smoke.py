"""Offscreen regression for pane scope rebinding during an IME composition."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                  UMEKO_PET_TEST_MUTE="1", PI_OFFLINE="1")

from PySide6.QtCore import QCoreApplication, QObject
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtQml import QQmlExpression, QQmlEngine
from PySide6.QtTest import QTest

from main import create_application


def find(item, name):
    pending = [item.contentItem()] if hasattr(item, "contentItem") else [item]
    while pending:
        current = pending.pop()
        if current.objectName() == name:
            return current
        pending.extend(current.childItems())
    raise AssertionError(name)


def evaluate(item, source):
    expression = QQmlExpression(QQmlEngine.contextForObject(item), item, source)
    expression.evaluate()
    assert not expression.hasError(), expression.error().toString()


def wait(predicate, label):
    for _ in range(300):
        QTest.qWait(10)
        if predicate():
            return
    raise AssertionError(label)


with tempfile.TemporaryDirectory(prefix="umeko-pane-scope-") as folder, patch.dict(os.environ, {
        "UMEKO_DATA_DIR": str(Path(folder) / "profile"),
        "PI_CODING_AGENT_DIR": str(Path(folder) / "agent"),
}), patch("app.provider_plugins.BundledProviders.sync", return_value=[]):
    app, engine, controller = create_application()
    try:
        window = engine.rootObjects()[0]
        window.setProperty("page", "chat")
        QTest.qWait(150)

        record = controller._view
        record.id = "pending-pane"
        record.action = "prompt"
        controller.sideChat.open()
        wait(lambda: find(window, "sidePromptInput").isVisible(), "side pane did not open")
        side_editor = find(window, "sidePromptInput")
        side_pane = find(window, "sideComposer")
        side_editor.forceActiveFocus()
        side_editor.setProperty("text", "draft")
        evaluate(side_editor, "cursorPosition = length")
        QCoreApplication.sendEvent(side_editor, QInputMethodEvent("zhong", []))
        assert side_editor.property("inputMethodComposing")

        controller._record_info(record, {"id": "promoted-pane", "file": "",
                                         "title": "Pane", "workspace": record.workspace})
        scope_key = controller.sideChat.state["scopeKey"]
        assert side_pane.property("boundScopeKey") == scope_key
        assert side_editor.property("boundScopeKey") == scope_key
        assert side_editor.property("text") == "draft"
        assert side_editor.property("preeditText") == "zhong"
        commit = QInputMethodEvent()
        commit.setCommitString("中")
        QCoreApplication.sendEvent(side_editor, commit)
        assert side_editor.property("text") == "draft中"

        QCoreApplication.sendEvent(side_editor, QInputMethodEvent("ni'hao", []))
        assert controller.deferPaneDismiss()
        echo = QInputMethodEvent()
        echo.setCommitString("ni'hao")
        QCoreApplication.sendEvent(side_editor, echo)
        wait(lambda: not controller._composing, "side composition did not end")
        assert controller.sideChat._state(record).draft == "draft中"
        controller.sideChat.closeView()
        controller.newSession()
        record = controller._view
        record.id = "pending-child"
        record.action = "prompt"
        controller.subagents.merge(record, {"id": "child", "status": "running",
                                            "type": "Explore", "task": "child"})
        controller.chatChanged.emit()
        controller.subagents.open("child")
        wait(lambda: find(window, "subagentPromptInput").isVisible(),
             "subagent pane did not open")
        child_editor = find(window, "subagentPromptInput")
        child_pane = find(window, "subagentComposer")
        child_editor.forceActiveFocus()
        child_editor.setProperty("text", "child draft")
        evaluate(child_editor, "cursorPosition = length")
        QCoreApplication.sendEvent(child_editor, QInputMethodEvent("zhong", []))
        assert child_editor.property("inputMethodComposing")
        controller._record_info(record, {"id": "promoted-child", "file": "",
                                         "title": "Child", "workspace": record.workspace})
        child_key = controller.subagents.context["scopeKey"]
        assert "promoted-child" in child_key
        assert child_pane.property("boundScopeKey") == child_key
        assert child_editor.property("boundScopeKey") == child_key
        assert child_editor.property("text") == "child draft"
        assert child_editor.property("preeditText") == "zhong"
        QCoreApplication.sendEvent(child_editor, QInputMethodEvent())
        controller.newSession()
        from app.chat_state import ScopeKey
        scope = ScopeKey.for_workspace(controller, folder, "saved")
        child = ScopeKey("subagent", scope.encode(), "saved-child")
        controller._draft_cache.update(child, text="only-child")
        controller._draft_cache.flush(wait=True)
        assert controller.openDraft(folder, scope.child, scope.runtime)
        wait(lambda: find(window, "subagentPromptInput").property("text") == "only-child",
             "opening the workspace draft did not show the recovered child editor")
        recovered = find(window, "subagentPromptInput")
        assert recovered.isVisible()
        recovered.setProperty("text", "edited")
        assert controller._draft_cache.get(child)["text"] == "edited"
        print("PANE_SCOPE_REBIND_UI_OK")
    finally:
        controller.close()
        import shiboken6
        shiboken6.delete(engine)
