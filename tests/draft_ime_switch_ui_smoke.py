"""Exercise the real composer, including a late IME commit and cancellation."""
import os
import sqlite3
from contextlib import closing
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                  UMEKO_PET_TEST_MUTE="1", PI_OFFLINE="1")

import shiboken6
from PySide6.QtCore import QCoreApplication, QObject, QEvent, QPoint, Qt
from PySide6.QtGui import QFocusEvent, QInputMethodEvent, QKeyEvent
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


def refocus(editor):
    # A synthetic FocusOut alone does not change Qt Quick's active focus.
    editor.setFocus(False)
    editor.forceActiveFocus()


def switch_while_composing(controller):
    # Cancelling preedit can defer navigation to the next event loop turn.
    source = controller._view
    changed = QSignalSpy(controller.viewChanged)
    controller.newSession()
    if controller._view is source:
        assert changed.wait(1000), "Session did not switch after cancelling preedit"


def exercise_late_echo(window, editor, controller):
    raw = "ni'hao"
    failures = []
    for action in ("blur", "outside", "new"):
        for delay in (30, 100):
            editor.forceActiveFocus()
            editor.setProperty("text", "A")
            evaluate(editor, "cursorPosition = length")
            source = controller._view
            QCoreApplication.sendEvent(editor, QInputMethodEvent(raw, []))
            assert editor.property("preeditText") == raw
            QCoreApplication.sendEvent(editor, QFocusEvent(QEvent.FocusOut))
            if action == "outside":
                point = QPoint(window.width() - 15, window.height() - 15)
                assert not editor.contains(editor.mapFromScene(point))
                QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
            elif action == "new":
                switch_while_composing(controller)
            QTest.qWait(delay)
            target = controller._view
            assert (target is not source) == (action == "new")
            commit_text(editor, raw)
            QTest.qWait(20)
            expected = "" if action == "new" else "A"
            actual = source.draft, target.draft, editor.property("text")
            if actual != ("A", expected, expected):
                failures.append((action, delay, actual))
            if action == "new":
                refocus(editor)
                commit_text(editor, "你好")
                if editor.property("text") != "你好" or target.draft != "你好":
                    failures.append(("candidate", delay, target.draft))
            controller.newSession()
            QTest.qWait(30)
    assert not failures, failures

    editor.forceActiveFocus()
    editor.setProperty("text", "A")
    previous = controller._view
    QCoreApplication.sendEvent(editor, QInputMethodEvent(raw, []))
    QCoreApplication.sendEvent(editor, QFocusEvent(QEvent.FocusOut))
    switch_while_composing(controller)
    assert controller._view is not previous
    refocus(editor)
    commit_text(editor, "你好")
    assert previous.draft == "A" and editor.property("text") == controller._view.draft == "你好"

    editor.forceActiveFocus()
    editor.setProperty("text", "A")
    evaluate(editor, "cursorPosition = length")
    QCoreApplication.sendEvent(editor, QInputMethodEvent(raw, []))
    commit_text(editor, "你好")
    assert editor.property("text") == controller._view.draft == "A你好"
    editor.setProperty("text", "A")
    evaluate(editor, "cursorPosition = length")
    for char in raw:
        QTest.keyClick(window, char)
    assert editor.property("text") == controller._view.draft == "A" + raw
    QCoreApplication.sendEvent(editor, QInputMethodEvent(raw, []))
    center = editor.mapToScene(editor.boundingRect().center()).toPoint()
    assert editor.contains(editor.mapFromScene(center))
    QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, center)
    commit_text(editor, raw)
    QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, center)
    QTest.qWait(30)
    assert editor.property("text") == controller._view.draft == "A" + raw * 2, editor.property("text")
    controller.newSession()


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
        refocus(editor)
        editor.setProperty("text", "B")
        evaluate(editor, "cursorPosition = length")
        QCoreApplication.sendEvent(editor, QInputMethodEvent(raw, []))
        commit_text(editor, "你好")
        target = controller._view
        assert editor.property("text") == target.draft == "B你好"
        controller.newSession()
        controller._draft_cache.repository.flush()
        assert controller._draft_cache.repository.get_draft(target.draft_scope)["text"] == "B你好"

    # The platform can deliver a dismissed composition long after rebinding.
    editor.forceActiveFocus()
    editor.setProperty("text", "original")
    source = controller._view
    QCoreApplication.sendEvent(editor, QInputMethodEvent(raw, []))
    controller.newSession()
    QTest.qWait(650)
    target = controller._view
    assert target is not source
    commit_text(editor, raw)
    QTest.qWait(60)
    cache = controller._draft_cache
    cache.flush()
    cache.repository.flush()
    assert source.draft == cache.repository.get_draft(source.draft_scope)["text"] == "original"
    assert editor.property("text") == target.draft == "", repr(target.draft)
    assert (cache.repository.get_draft(target.draft_scope) or {}).get("text", "") == ""
    refocus(editor)
    QCoreApplication.sendEvent(editor, QInputMethodEvent(raw, []))
    commit_text(editor, "你好")
    assert editor.property("text") == target.draft == "你好"
    controller.newSession()
    cache.repository.flush()
    assert cache.repository.get_draft(target.draft_scope)["text"] == "你好"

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
    refocus(editor)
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


def clear_test_drafts(controller, source, target):
    controller.newSession()
    cache = controller._draft_cache
    cache.delete_scope(source.draft_scope)
    cache.delete_scope(target.draft_scope)
    # Finish the asynchronous deletes before the next case reads a new draft.
    cache.flush(wait=True)


def exercise_rebound_composition(window, editor, controller):
    raw = "ni'hao"
    cache = controller._draft_cache
    for typed, key, preedit, candidate, expected in (
            ("b", None, "", "你好", "b"),
            ("b", None, raw, "你好", "b"),
            ("", None, raw, "你好", ""),
            ("", None, "zhong", "中", "中"),
            ("", Qt.Key_Z, "zhong", "中", "中"),
            ("", Qt.Key_N, raw, "你好", "你好")):
        editor.forceActiveFocus()
        editor.setProperty("text", "original")
        source = controller._view
        QCoreApplication.sendEvent(editor, QInputMethodEvent(raw, []))
        assert editor.property("preeditText") == raw
        switch_while_composing(controller)
        target = controller._view
        assert target is not source and editor.hasActiveFocus()
        if typed:
            QTest.keyClick(window, typed)
            assert editor.property("text") == typed
        stale = expected == typed
        if stale:
            QTest.qWait(650)
        if key:
            QCoreApplication.sendEvent(editor, QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier, ""))
        if preedit:
            QCoreApplication.sendEvent(editor, QInputMethodEvent(preedit, []))
            assert editor.property("preeditText") == ("" if stale else preedit)
        commit_text(editor, candidate)
        cache.flush(wait=True)
        assert editor.property("text") == target.draft == expected, (preedit, target.draft)
        assert source.draft == "original"
        with closing(sqlite3.connect(cache.repository.path)) as db:
            row = db.execute("SELECT json_extract(payload_json, '$.text') FROM drafts WHERE scope_key=?",
                             (target.draft_scope.encode(),)).fetchone()
            assert (row[0] if row else "") == expected, row
        clear_test_drafts(controller, source, target)


def exercise(window, controller):
    window.setProperty("page", "chat")
    QTest.qWait(100)
    editor = window.findChild(QObject, "promptInput")
    assert editor and editor.property("boundScopeKey")
    exercise_rebound_composition(window, editor, controller)
    for late_preedit in (False, True):
        editor.forceActiveFocus()
        editor.setProperty("text", "original")
        source = controller._view
        QCoreApplication.sendEvent(editor, QInputMethodEvent("ni'hao", []))
        controller.newSession()
        QTest.qWait(680)
        target = controller._view
        assert target is not source
        if late_preedit:
            QCoreApplication.sendEvent(editor, QInputMethodEvent("ni'hao", []))
            assert not editor.property("preeditText")
        commit_text(editor, "你好")
        cache = controller._draft_cache
        cache.flush(wait=True)
        assert source.draft == "original"
        assert editor.property("text") == target.draft == ""
        with closing(sqlite3.connect(cache.repository.path)) as db:
            row = db.execute("SELECT json_extract(payload_json, '$.text') FROM drafts WHERE scope_key=?",
                             (target.draft_scope.encode(),)).fetchone()
            assert row is None or row == ("",)
        QTest.keyClick(window, "b")
        QCoreApplication.sendEvent(editor, QInputMethodEvent("ni'hao", []))
        commit_text(editor, "你好")
        assert editor.property("text") == target.draft == "b你好"
        clear_test_drafts(controller, source, target)
    exercise_late_echo(window, editor, controller)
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
    window.startChat()  # The workspace picker is loaded on demand.
    picker = window.findChild(QObject, "workspacePicker")
    assert picker and picker.property("newConversation")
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
