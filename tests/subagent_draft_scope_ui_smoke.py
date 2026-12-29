"""Real offscreen QML check for independent subagent composer scopes."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                  UMEKO_PET_TEST_MUTE="1", PI_OFFLINE="1")

from PySide6.QtCore import QObject, QPointF
from PySide6.QtQml import QQmlExpression, QQmlEngine
from PySide6.QtTest import QTest

from main import create_application


def wait(predicate, label):
    for _ in range(300):
        QTest.qWait(10)
        if predicate():
            return
    raise AssertionError(label)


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


with tempfile.TemporaryDirectory(prefix="umeko-subagent-draft-scope-") as folder, patch.dict(os.environ, {
        "UMEKO_DATA_DIR": str(Path(folder) / "profile"),
        "PI_CODING_AGENT_DIR": str(Path(folder) / "agent"),
}), patch("app.provider_plugins.BundledProviders.sync", return_value=[]):
    app, engine, controller = create_application()
    try:
        window = engine.rootObjects()[0]
        window.setProperty("page", "chat")
        QTest.qWait(150)
        record = controller._view
        record.id, record.title = "scope-parent", "Scope parent"
        for identifier in ("scope-a", "scope-b"):
            controller.subagents.merge(record, {"id": identifier, "status": "running",
                                                "type": "Explore", "task": identifier})
        controller.chatChanged.emit()

        controller.subagents.open("scope-a")
        wait(lambda: controller.subagents.selected.get("id") == "scope-a"
             and find(window, "subagentPromptInput").isVisible(), "subagent A did not open")
        editor = find(window, "subagentPromptInput")
        editor.setProperty("text", "甲🙂乙𠮷")
        evaluate(editor, "cursorPosition = length; select(6, 1)")
        pane = find(window, "subagentComposer")
        evaluate(pane, "editor.scrollView.contentItem.contentY = 18")
        QTest.qWait(80)
        a_snapshot = dict(controller.subagents.context)
        assert a_snapshot["draft"] == "甲🙂乙𠮷"

        controller.subagents.open("scope-b")
        wait(lambda: controller.subagents.selected.get("id") == "scope-b"
             and editor.property("text") == "", "subagent B reused A's editor text")
        editor.setProperty("text", "B scope")
        QTest.qWait(80)

        controller.subagents.open("scope-a")
        wait(lambda: controller.subagents.selected.get("id") == "scope-a"
             and editor.property("text") == "甲🙂乙𠮷", "subagent A draft was not restored")
        assert editor.property("selectionStart") == 1
        assert editor.property("selectionEnd") == 6
        assert editor.property("cursorPosition") == 1
        assert controller.subagents.context["draft"] == "甲🙂乙𠮷"
        controller._draft_cache.flush()
        print("SUBAGENT_DRAFT_SCOPE_UI_OK")
    finally:
        controller.close()
        import shiboken6
        shiboken6.delete(engine)
