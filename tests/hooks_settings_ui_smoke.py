"""Render the Event Hooks settings route offscreen and exercise its review boundary."""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
DATA_DIR = Path(tempfile.mkdtemp(prefix="umeko-hooks-ui-"))
(DATA_DIR / "scripts").mkdir()
(DATA_DIR / "workspace").mkdir()
(DATA_DIR / "workspace" / ".umeko").mkdir()
(DATA_DIR / "workspace" / ".umeko" / "hooks.json").write_text("{ malformed", encoding="utf-8", newline="\n")
(DATA_DIR / "scripts" / "check.sh").write_text("#!/bin/sh\nprintf hook-fixture\n", encoding="utf-8", newline="\n")
(DATA_DIR / "hooks.json").write_text(
    '{"version":1,"hooks":[{"id":"fixture_after_tool","event":"PostToolUse",'
    '"type":"command","command":"printf hook-fixture","shell":"bash",'
    '"tool":"bash","timeout":5,"scripts":["scripts/check.sh"]},'
    '{"id":"fixture_user_prompt","event":"UserPromptSubmit","type":"command",'
    '"command":"printf prompt-fixture"},'
    '{"id":"fixture_session_end","event":"SessionEnd","type":"command",'
    '"command":"printf end-fixture"}]}\n',
    encoding="utf-8",
    newline="\n",
)
os.environ.update(
    UMEKO_DATA_DIR=str(DATA_DIR),
    UMEKO_LANGUAGE="zh",
    QT_QPA_PLATFORM="offscreen",
    QT_QUICK_BACKEND="software",
    UMEKO_PET_TEST_MUTE="1",
)

from PySide6.QtCore import QObject, QMetaObject, QPointF, Qt
from PySide6.QtQml import QQmlExpression, QQmlEngine
from PySide6.QtTest import QTest
from main import create_application


app, engine, backend = create_application()
window = engine.rootObjects()[0]
warnings = []
engine.warnings.connect(lambda values: warnings.extend(value.toString() for value in values))


def find(name):
    pending = [window.contentItem()]
    while pending:
        item = pending.pop()
        if item.objectName() == name:
            return item
        pending.extend(item.childItems())
    return None


def wait_for(predicate, message):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        QTest.qWait(20)
        if predicate():
            return
    raise AssertionError(message + "\n" + "\n".join(warnings))


def click(name):
    item = find(name)
    assert item and item.isVisible() and item.isEnabled(), name
    center = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, center.toPoint())
    QTest.qWait(150)


try:
    window.resize(1320, 880)
    backend.dismissProviderWelcome()
    window.setProperty("settingsTab", 17)
    window.setProperty("page", "settings")
    wait_for(lambda: find("hookSettings") is not None and find("hookSettings").isVisible(), "Hooks settings did not load")
    assert find("refreshHooksButton") is not None
    assert find("disableAllHooksButton") is not None
    assert find("hookCard_fixture_after_tool") is not None
    assert find("hookSourceError_workspace") is not None and find("hookSourceError_workspace").isVisible()
    assert callable(getattr(backend, "hooksView", None)), "backend.hooksView is missing"
    view = backend.hooksView()
    assert isinstance(view, dict) and isinstance(view.get("hooks", []), list)
    assert any(row.get("id") == "fixture_after_tool" and row.get("source") == "user" for row in view["hooks"])
    assert "30s" in find("hookTimeout_fixture_user_prompt").property("text")
    assert "1.5s" in find("hookTimeout_fixture_session_end").property("text")
    backend.setLanguage("en")
    QTest.qWait(100)
    assert find("eventHooksTitle").property("text") == "Event hooks"
    help_button = find("eventHooksHelp")
    assert help_button.property("help").startswith("Run reviewed commands")
    assert "Safety:" in help_button.property("help")
    assert not help_button.property("pinned")
    click("eventHooksHelp")
    wait_for(lambda: help_button.property("pinned"), "Hook help did not open")
    QTest.keyClick(window, Qt.Key_Escape)
    wait_for(lambda: not help_button.property("pinned"), "Hook help did not close")
    assert window.property("page") == "settings"
    assert find("workspacePageTitle").property("text") == "Event hooks"
    assert find("refreshHooksButton").property("hint") == "Refresh hooks"
    assert find("disableAllHooksButton").property("text") == "Disable all"
    card = find("hookSettings")
    review = QQmlExpression(QQmlEngine.contextForObject(card), card, "requestEnable(view.hooks[0], null)")
    review.evaluate()
    assert not review.hasError(), review.error().toString()
    dialog = card.findChild(QObject, "hookApprovalDialog")
    assert dialog is not None
    wait_for(lambda: dialog.property("visible"), "Review did not open")
    assert QMetaObject.invokeMethod(dialog, "reject")
    assert not backend.hooksView()["hooks"][0]["enabled"]
    backend.setLanguage("zh")
    QTest.qWait(100)
    # Clear only the isolated fixtures. No configuration should be created by browsing.
    personal = DATA_DIR / "hooks.json"
    workspace = DATA_DIR / "workspace" / ".umeko" / "hooks.json"
    personal.unlink()
    workspace.unlink()
    click("refreshHooksButton")
    for event in ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop", "PreCompact", "SessionEnd"):
        assert find("newHook_" + event).isVisible()
    assert not find("disableAllHooksButton").isVisible()
    if card.property("sourcesExpanded"):
        click("hookSourcesButton")
    assert not card.property("sourcesExpanded")
    assert not personal.exists() and not workspace.exists()
    click("newHook_PostToolUse")
    assert find("hookDraftTrigger").property("currentIndex") == 3
    assert find("hookDraftTool").isVisible()
    submit = "hookDraftDialogSubmit"
    assert not find(submit).isEnabled()
    find("hookDraftId").setProperty("text", "bad id")
    find("hookDraftCommand").setProperty("text", "printf reviewed")
    assert not find(submit).isEnabled()
    find("hookDraftId").setProperty("text", "check-edits")
    find("hookDraftTool").setProperty("text", "[")
    click(submit)
    assert find("hookDraftError").isVisible() and not workspace.exists()
    find("hookDraftTool").setProperty("text", "^(edit|write)$")
    click(submit)
    assert not personal.exists() and workspace.is_file()
    assert find("hookCard_check-edits").isVisible()
    draft, = backend.hooksView()["hooks"]
    assert draft["event"] == "PostToolUse" and draft["tool"] == "^(edit|write)$" and not draft["enabled"]
    original = workspace.read_bytes()
    config = dict(id="check-edits", event="SessionStart", type="command", command="echo duplicate")
    assert backend.createHook("workspace", config)
    assert backend.createHook("widget:fixture@1", config)
    assert original == workspace.read_bytes()
    click("addHookButton")
    assert find("hookDraftTrigger").property("currentIndex") == 0
    assert not find("hookDraftTool").isVisible()
    find("hookDraftId").setProperty("text", "check-edits")
    find("hookDraftCommand").setProperty("text", "echo duplicate")
    assert not find(submit).isEnabled()
    QTest.keyClick(window, Qt.Key_Escape)
    QTest.qWait(150)
    click("hookEnabled_check-edits")
    click("hookApprovalDialogSubmit")
    assert backend.hooksView()["hooks"][0]["enabled"]
    assert find("disableAllHooksButton").isVisible()
    click("disableAllHooksButton")
    assert backend.hooksView()["hasApprovals"]
    click("hookConfirmDialogSubmit")
    assert not backend.hooksView()["hasApprovals"]
    assert original == workspace.read_bytes()
    click("hookDetails_check-edits")
    click("hookRemove_check-edits")
    assert original == workspace.read_bytes()
    click("hookConfirmDialogSubmit")
    assert not backend.hooksView()["hooks"] and find("newHook_PostToolUse").isVisible()
    assert not warnings, "QML warnings:\n" + "\n".join(warnings)
    print("HOOKS_SETTINGS_UI_OK: offscreen route rendered with no QML warnings")
finally:
    backend.close()
    window.hide()
    import shiboken6

    shiboken6.delete(engine)
