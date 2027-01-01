"""Settings stays unloaded at idle, prewarms on intent and survives navigation."""
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
profile = tempfile.TemporaryDirectory(prefix="umeko-settings-loading-")
os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software",
                  UMEKO_PET_TEST_MUTE="1", UMEKO_DATA_DIR=profile.name,
                  PI_CODING_AGENT_DIR=str(Path(profile.name) / "agent"))

import shiboken6
from PySide6.QtCore import QPoint, Qt
from PySide6.QtQml import QQmlEngine, QQmlExpression
from PySide6.QtTest import QTest
from main import create_application

app, engine, backend = create_application()
window = engine.rootObjects()[0]
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))


def find(name):
    stack = [window.contentItem()]
    while stack:
        item = stack.pop()
        if item.objectName() == name:
            return item
        stack.extend(item.childItems())
    return None


def wait_for(condition, label):
    for _ in range(500):
        QTest.qWait(10)
        if condition():
            return
    raise AssertionError(label)


try:
    loader = find("settingsPageLoader")
    button = find("settingsButton")
    wait_for(lambda: backend.startupPhase2Ready, "startup warmups")
    QTest.qWait(1800)  # Past the former 1200 ms idle timer.
    assert not loader.property("active") and find("settingsPage") is None

    center = button.mapToScene(button.boundingRect().center()).toPoint()
    QTest.mouseMove(window, center)
    wait_for(lambda: find("settingsPage") is not None, "hover prewarm")
    assert not find("settingsPage").isVisible()
    QTest.mouseMove(window, QPoint(10, 10))
    wait_for(lambda: find("settingsPage") is None, "abandoned prewarm")

    button.forceActiveFocus(Qt.TabFocusReason)
    wait_for(lambda: loader.property("active"), "keyboard prewarm")
    find("promptInput").forceActiveFocus(Qt.TabFocusReason)
    wait_for(lambda: not loader.property("active"), "keyboard focus left")

    # A click can arrive before asynchronous incubation completes.
    loading = QQmlExpression(QQmlEngine.contextForObject(loader), loader, "status === Loader.Loading")
    QTest.mouseMove(window, center)
    assert loading.evaluate()[0] and loader.property("asynchronous")
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, center)
    assert not loader.property("asynchronous")
    page = find("settingsPage")
    assert page.isVisible() and page.property("tab") == 0
    wait_for(lambda: not find("sidebar").isVisible(), "settings collapse")
    back = find("settingsBackButton")
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, back.mapToScene(back.boundingRect().center()).toPoint())
    QTest.mouseMove(window, QPoint(10, 10))
    assert not page.isVisible()
    wait_for(lambda: find("sidebar").width() == backend.sidebarWidth, "restore chat sidebar")
    QTest.keyClick(window, Qt.Key_Comma, Qt.ControlModifier)
    assert page.isVisible() and page.property("tab") == 0

    for tab in range(17):
        window.setProperty("page", "chat")
        window.settings(tab)
        expected = 1 if tab == 2 else tab  # Legacy mapping link.
        assert find("settingsPage") is page and page.isVisible()
        assert page.property("tab") == expected, tab
        QTest.qWait(60)
        assert find(f"settingsTab_{expected}").isVisible(), tab

    # Deferred deep links must never override a newer destination.
    window.openVoiceInputSettings()
    window.settings(6)
    QTest.qWait(100)
    assert page.property("tab") == 6
    window.openSpeechSettings(False)
    window.setProperty("page", "chat")
    QTest.qWait(100)
    assert not page.isVisible() and find("multimodalSettings").parentItem().property("kind") == ""
    window.openVoiceInputSettings()
    wait_for(lambda: find("multimodalSettings").parentItem().property("kind") == "transcription",
             "voice input deep link")
    assert not warnings, "\n".join(warnings)
    print("SETTINGS_LOADING_UI_OK")
finally:
    backend.close()
    shiboken6.delete(engine)
    profile.cleanup()
