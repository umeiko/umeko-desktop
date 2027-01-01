"""Check section links, the integrated pet editors and both settings palettes."""
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
profile = tempfile.TemporaryDirectory(prefix="umeko-sections-")
os.environ.update(
    QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software", UMEKO_LANGUAGE="zh",
    UMEKO_PET_TEST_MUTE="1", UMEKO_DATA_DIR=str(Path(profile.name) / "profile"),
    PI_CODING_AGENT_DIR=str(Path(profile.name) / "agent"),
)

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from main import create_application

app, engine, backend = create_application()
window = engine.rootObjects()[0]
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))


def descendants(root):
    pending = [root]
    while pending:
        item = pending.pop()
        yield item
        pending.extend(item.childItems())


def find(name):
    return next((item for item in descendants(window.contentItem()) if item.objectName() == name), None)


def check_typography():
    # The settings chrome uses only title, body and secondary text sizes.
    # Qt rounds positive fractional pixels to the nearest integer, with ties up.
    sizes = [max(1, int(size * backend.fontScale + 0.5)) for size in (20, 13, 12)]
    seen = set()
    for item in descendants(find("settingsPage")):
        if not item.isVisible() or not item.width() or not item.height():
            continue
        if not any(item.inherits(t) for t in ("QQuickText", "QQuickTextInput", "QQuickTextEdit")):
            continue
        if not (item.property("text") or item.property("placeholderText")):
            continue
        actual = item.property("font").pixelSize()
        assert actual in sizes, (window.property("settingsTab"), item.objectName(), item.property("text"), actual)
        seen.add(actual)
    assert sizes[0] in seen and sizes[1] in seen, seen


def check_switches():
    count = 0
    for switch in descendants(find("settingsPage")):
        if not switch.isVisible() or not switch.inherits("QQuickSwitch"):
            continue
        parts = {item.objectName(): item for item in descendants(switch)}
        assert "umekoSoftSwitchIndicator" in parts and "umekoSoftSwitchThumb" in parts, switch.objectName()
        assert parts["umekoSwitchOnMark"].isVisible() == switch.property("checked"), switch.objectName()
        count += 1
    return count


def check_single_column(appearance, speech):
    top = appearance.mapToScene(appearance.boundingRect().topRight())
    below = speech.mapToScene(speech.boundingRect().topRight())
    assert below.y() > top.y() + 200 and abs(top.x() - below.x()) < 4, (top, below)



def wait_for(check, description):
    deadline = time.monotonic() + 6
    while time.monotonic() < deadline:
        QTest.qWait(30)
        if check():
            return
    raise AssertionError(description + "\n" + "\n".join(warnings))


def click(name):
    item = find(name)
    assert item and item.isVisible() and item.isEnabled(), name
    center = item.mapToScene(item.boundingRect().center()).toPoint()
    assert 0 < center.x() < window.width() and 0 < center.y() < window.height(), (name, center)
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, center)
    QTest.qWait(125)


try:
    window.resize(1180, 800)
    window.settings(10)
    wait_for(lambda: find("generalStartup"), "General did not load")
    viewport = find("settingsScroll").property("contentItem")
    assert check_switches() > 0
    assert find("collapsedAppVersion") is None
    for name in ("runningInputDescription", "desktopSoundVolumeHelp"):
        button = find(name)
        assert button.property("help") and not button.property("pinned")
        assert not find("helpText_" + name)
        click(name)
        assert button.property("pinned") and find("helpText_" + name).isVisible()
        QTest.keyClick(window, Qt.Key_Escape)
        wait_for(lambda: not button.property("pinned"), "Could not dismiss " + name)
    delivery = find("runningInputDeliveryPicker")
    assert delivery.property("currentValue") == "afterTask"
    click("runningInputDeliveryPicker")
    QTest.keyClick(window, Qt.Key_Home)
    QTest.keyClick(window, Qt.Key_Return)
    wait_for(lambda: backend.desktopSettings["runningInputDelivery"] == "afterTools", "Selection not saved")
    assert delivery.property("currentValue") == "afterTools"
    settings = find("settingsPage")
    assert abs(settings.mapToScene(settings.boundingRect().bottomLeft()).y() - window.height()) <= 1
    for index in (0, 6, 15):
        group = find(f"settingsGroup_{index}")
        assert group and group.isVisible()
    find("settingsTab_9").forceActiveFocus()
    QTest.keyClick(window, Qt.Key_Down)
    assert window.property("settingsTab") == 0 and find("settingsTab_0").hasActiveFocus()
    QTest.keyClick(window, Qt.Key_Up)
    assert window.property("settingsTab") == 9 and find("settingsTab_9").hasActiveFocus()
    window.settings(10)
    wait_for(lambda: find("settingsJump_generalStartup"), "Missing general section links")
    click("settingsJump_generalStartup")
    assert viewport.property("contentY") > 0
    click("settingsJump_top")
    assert viewport.property("contentY") == 0
    search = find("globalSettingsSearch")
    search.forceActiveFocus()
    search.setProperty("text", "声线")
    QTest.qWait(100)
    QTest.keyClick(window, Qt.Key_Return)
    wait_for(lambda: find("desktopPetSpeechEngine") and viewport.property("contentY") > 0,
             "Search did not reveal the audio settings")
    audio = find("desktopPetSpeechEngine")
    assert 0 < audio.mapToScene(audio.boundingRect().center()).y() < window.height()
    search.forceActiveFocus()
    search.setProperty("text", "睡眠整理")
    QTest.qWait(100)
    QTest.keyClick(window, Qt.Key_Return)
    wait_for(lambda: find("desktopPetSoulPanel"), "No embedded pet editor")
    page = find("petCompanionSettings")
    panel = find("desktopPetSoulPanel")
    assert page.property("section") == 4 and panel.property("sleepOnly")
    assert not find("petSoulAddHookButton").isVisible()
    check_typography()
    click("petSection_3")
    assert find("petSoulAddHookButton").isVisible()
    check_typography()
    QTest.keyClick(window, Qt.Key_Left)
    assert page.property("section") == 2
    editor = find("petSoulUserEditor")
    editor.forceActiveFocus()
    editor.setProperty("text", "unsaved memory draft")
    click("petSection_1")
    assert find("desktopPetSoulEnabledSwitch").isVisible()
    check_typography()
    click("petPersonaSection_1")
    assert find("petSoulMarkdownEditor").isVisible()
    click("petSection_0")
    wait_for(lambda: find("desktopPetSpeechEngine").isVisible(), "No speech engine")
    appearance, speech = find("desktopPetAppearancePicker"), find("desktopPetSpeechEngine")
    check_single_column(appearance, speech)
    assert check_switches() > 0
    backend.setTheme("dark")
    window.resize(800, 700)
    QTest.qWait(150)
    check_single_column(appearance, speech)
    click("petSection_2")
    assert editor.isVisible() and editor.property("text") == "unsaved memory draft"
    check_typography()

    window.settings(5)
    wait_for(lambda: find("appearancePetPicker") and find("appearancePetPicker").isVisible(), "No companion picker")
    pet = backend.desktopPlugins.pet
    current = pet.config["appearance"]
    alternate = next(pack["id"] for pack in pet.appearances if pack["id"] != current)
    for choice in (alternate, alternate, current):
        click("appearancePetPicker")
        click("appearancePet_" + choice)
        assert pet.config["appearance"] == choice
    click("appearancePetPicker")
    assert find("appearancePet_" + current).property("checked")
    click("appearanceOpenPetSettings")
    wait_for(lambda: window.property("settingsTab") == 8, "Companion settings link failed")
    window.settings(5)
    QTest.qWait(120)
    find("manageThemesButton").forceActiveFocus()
    QTest.keyClick(window, Qt.Key_Down)
    wait_for(lambda: find("importThemeButton") and find("importThemeButton").isVisible(), "No theme actions")
    QTest.keyClick(window, Qt.Key_Escape)
    wait_for(lambda: not find("importThemeButton") or not find("importThemeButton").isVisible(), "Theme actions stayed open")

    for theme in ("white", "dark"):
        backend.setTheme(theme)
        backend.setFontScale(1.25 if theme == "dark" else 1.0)
        window.resize(1098, 700)
        for tab in (10, 5, 12, 8, 9, 0, 13, 14, 15, 16, 11, 1, 3, 7, 17, 4, 6):
            window.settings(tab)
            QTest.qWait(120)
            check_switches()
            check_typography()
            assert find(f"settingsTab_{tab}").isVisible()
            assert find("settingsSectionTitle").isVisible() == (tab not in (8, 9, 7, 17))
            assert viewport.property("contentHeight") > 0, (tab, theme)
    window.settings(4)
    QTest.qWait(160)
    for name in ("piFold_npm", "piFold_sessionCache", "piFold_management", "piFold_recovery"):
        find(name).setProperty("expanded", True)
    QTest.qWait(160)
    check_typography()
    assert not warnings, "\n".join(warnings)
    print("SETTINGS_SECTIONS_OK")
finally:
    backend.close()
    shiboken6.delete(engine)
    profile.cleanup()
