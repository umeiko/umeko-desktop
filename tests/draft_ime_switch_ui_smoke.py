"""Exercise the real composer, including a late IME commit and cancellation."""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                  UMEKO_PET_TEST_MUTE="1", PI_OFFLINE="1")

import shiboken6
from PySide6.QtCore import QCoreApplication, QObject, QEvent
from PySide6.QtGui import QFocusEvent, QInputMethodEvent
from PySide6.QtQml import QQmlExpression, QQmlEngine
from PySide6.QtTest import QSignalSpy, QTest
from main import create_application


def evaluate(item, source):
    expression = QQmlExpression(QQmlEngine.contextForObject(item), item, source)
    expression.evaluate()
    assert not expression.hasError(), expression.error().toString()


def commit_text(editor, value):
    event = QInputMethodEvent()
    event.setCommitString(value)
    QCoreApplication.sendEvent(editor, event)


def exercise_navigation(editor, controller):
    raw = "ni'hao"
    for focus_first, delay in ((False, 0), (True, 0), (True, 30), (True, 100)):
        editor.forceActiveFocus()
        editor.setProperty("text", "订单对账草稿。")
        evaluate(editor, "cursorPosition = length")
        source = controller._view
        QCoreApplication.sendEvent(editor, QInputMethodEvent(raw, []))
        if focus_first:
            QCoreApplication.sendEvent(editor, QFocusEvent(QEvent.FocusOut))
            commit_text(editor, raw)
            if delay:
                QTest.qWait(delay)
                assert editor.property("text") == source.draft == "订单对账草稿。"
            controller.newSession()
        else:
            controller.newSession()
            commit_text(editor, raw)
        QTest.qWait(60)
        assert controller._view is not source and editor.property("text") == ""
        controller._draft_cache.repository.flush()
        saved = controller._draft_cache.repository.get_draft(source.draft_scope)
        assert source.draft == saved["text"] == "订单对账草稿。", (source.draft, saved)
        editor.forceActiveFocus()
        editor.setProperty("text", "B")
        evaluate(editor, "cursorPosition = length")
        QCoreApplication.sendEvent(editor, QInputMethodEvent(raw, []))
        commit_text(editor, "你好")
        target = controller._view
        assert editor.property("text") == target.draft == "B你好"
        controller.newSession()
        controller._draft_cache.repository.flush()
        assert controller._draft_cache.repository.get_draft(target.draft_scope)["text"] == "B你好"

    # Reset must also unblock navigation if the platform sends nothing.
    editor.forceActiveFocus()
    editor.setProperty("text", "原文")
    source = controller._view
    QCoreApplication.sendEvent(editor, QInputMethodEvent(raw, []))
    controller.newSession()
    QTest.qWait(60)
    assert controller._view is not source and source.draft == "原文"
    assert not editor.property("inputMethodComposing") and not editor.property("text")

    # Losing focus without navigation must not resurrect a raw composition.
    editor.forceActiveFocus()
    QCoreApplication.sendEvent(editor, QInputMethodEvent(raw, []))
    QCoreApplication.sendEvent(editor, QFocusEvent(QEvent.FocusOut))
    commit_text(editor, raw)
    QTest.qWait(50)
    editor.forceActiveFocus()
    assert editor.property("text") == controller._view.draft == ""
    assert not editor.property("inputMethodComposing")

    # Explicit raw commit while focused, then literal input without preedit.
    editor.forceActiveFocus()
    editor.setProperty("text", "")
    QCoreApplication.sendEvent(editor, QInputMethodEvent(raw, []))
    commit_text(editor, raw)
    assert controller._view.draft == raw
    QCoreApplication.sendEvent(editor, QInputMethodEvent(raw, []))
    QCoreApplication.sendEvent(editor, QFocusEvent(QEvent.FocusOut))
    commit_text(editor, raw)
    QTest.qWait(50)
    assert editor.property("text") == controller._view.draft == raw
    editor.forceActiveFocus()
    evaluate(editor, "cursorPosition = length")
    commit_text(editor, raw)
    assert controller._view.draft == raw * 2
    controller.newSession()


def exercise(window, controller):
    window.setProperty("page", "chat")
    QTest.qWait(100)
    editor = window.findChild(QObject, "promptInput")
    assert editor and editor.property("boundScopeKey")
    exercise_navigation(editor, controller)
    editor.forceActiveFocus()
    editor.setProperty("text", "甲🙂乙𠮷")
    evaluate(editor, "cursorPosition = length")
    source = controller._view
    QCoreApplication.sendEvent(editor, QInputMethodEvent("zhong", []))
    assert editor.property("inputMethodComposing")
    controller.newSession()
    assert controller._view is source and source.draft == "甲🙂乙𠮷"
    commit = QInputMethodEvent()
    commit.setCommitString("中")
    QCoreApplication.sendEvent(editor, commit)
    QTest.qWait(50)
    target = controller._view
    assert source.draft == "甲🙂乙𠮷中", repr(source.draft)
    assert target is not source and editor.property("text") == ""
    editor.setProperty("text", "B")
    evaluate(editor, "cursorPosition = length")
    QCoreApplication.sendEvent(editor, QInputMethodEvent("guo", []))
    scope = source.draft_scope
    assert controller.openDraft(source.workspace, scope.child, scope.runtime)
    assert controller._view is target
    QCoreApplication.sendEvent(editor, QInputMethodEvent())
    QTest.qWait(50)
    assert target.draft == "B" and controller._view is source
    assert editor.property("text") == "甲🙂乙𠮷中"
    evaluate(editor, "select(6, 1)")
    controller.newSession()
    assert controller.openDraft(source.workspace, scope.child, scope.runtime)
    QTest.qWait(50)
    assert (editor.property("cursorPosition"), editor.property("selectionStart"),
            editor.property("selectionEnd")) == (1, 1, 6), controller.composerSnapshot()
    editor.setProperty("text", "\n".join("line %d" % n for n in range(60)))
    QTest.qWait(100)
    evaluate(editor, "select(30, 0); scrollView.contentItem.contentY = 120")
    QTest.qWait(50)
    expected = controller.composerSnapshot()
    assert expected["scrollY"] > 0, expected["scrollY"]
    controller.newSession()
    assert controller.openDraft(source.workspace, scope.child, scope.runtime)
    QTest.qWait(100)
    assert editor.property("selectionEnd") == 30
    assert abs(controller.composerSnapshot()["scrollY"] - expected["scrollY"]) < 1
    picker = window.findChild(QObject, "workspacePicker")
    controller.store.data["desktop"]["externalPiEnabled"] = True
    controller._external_pi_status.update(healthy=True)
    controller.externalPiChanged.emit()
    folder = controller.store.directory.parent / "project"
    folder.mkdir()
    with patch.object(controller, "_command_pi"):
        changes = QSignalSpy(controller.viewChanged)
        evaluate(picker, "newConversation = true; useExternalPi = true")
        evaluate(picker, "chooseLocalUrl('" + folder.as_uri() + "')")
        assert controller.activeExternalPi and changes.count() == 1
        editor.setProperty("text", "external")
        picker.findChild(QObject, "localPathInput").setProperty("text", str(folder))
        evaluate(picker, "chooseTypedLocal(false)")
        assert controller.activeExternalPi and changes.count() == 2
        assert editor.property("text") == ""
        assert controller.workspaceDrafts(str(folder))[0]["title"] == "external"
    controller.newSession()
    QTest.qWait(50)
    editor.forceActiveFocus()
    editor.setProperty("text", "first")
    controller._pending_kernel_candidate = object()
    with patch.object(controller, "_begin_startup_kernel_verification"):
        assert controller.send("first")
    record = controller._view
    editor.setProperty("text", "next")
    evaluate(editor, "cursorPosition = length")
    QCoreApplication.sendEvent(editor, QInputMethodEvent("zhong", []))
    with patch.object(controller, "_start_pi", side_effect=RuntimeError("startup failure")):
        controller._resume_pi_start(*controller._pending_pi_starts.pop())
    assert record.draft == "next\n\nfirst", repr(record.draft)
    assert editor.property("preeditText") == "zhong"
    commit = QInputMethodEvent()
    commit.setCommitString("中")
    QCoreApplication.sendEvent(editor, commit)
    QTest.qWait(50)
    expected = "next中\n\nfirst"
    assert editor.property("text") == record.draft == expected, repr(record.draft)
    controller._draft_cache.repository.flush()
    assert controller._draft_cache.repository.get_draft(record.draft_scope)["text"] == expected
    print("DRAFT_IME_SWITCH_OK")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {
        "UMEKO_DATA_DIR": str(Path(folder) / "profile"),
        "PI_CODING_AGENT_DIR": str(Path(folder) / "agent"),
    }), patch("app.provider_plugins.BundledProviders.sync", return_value=[]):
        app, engine, controller = create_application()
        warnings = []
        engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))
        try:
            exercise(engine.rootObjects()[0], controller)
            assert not warnings, warnings
        finally:
            controller.close()
            shiboken6.delete(engine)
