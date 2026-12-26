"""Exercise the real bundled CUA package in a disposable Desktop profile."""
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
work = tempfile.TemporaryDirectory(prefix="umeko-cua-settings-")
os.environ.update(UMEKO_DATA_DIR=work.name, PI_CODING_AGENT_DIR=str(Path(work.name) / "agent"),
                  UMEKO_LANGUAGE="zh", QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from main import create_application

app, engine, backend = create_application()
window = engine.rootObjects()[0]
manager = backend.localCapabilities


def find(name):
    stack = [window.contentItem()]
    while stack:
        item = stack.pop()
        if item.objectName() == name:
            return item
        stack.extend(item.childItems())
    raise AssertionError(name)


def click(name):
    item = find(name)
    assert item.isVisible() and item.isEnabled(), name
    pos = item.mapToScene(item.boundingRect().center()).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, pos)
    QTest.qWait(150)


def idle():
    for _ in range(600):
        QTest.qWait(50)
        if not manager.busy:
            return
    raise AssertionError("Capability manager timeout")


try:
    assert Path(manager.root).resolve().is_relative_to(Path(work.name).resolve())
    window.resize(1080, 840)
    window.setProperty("page", "settings")
    QTest.qWait(400)
    click("settingsTab_16")
    assert window.property("settingsTab") == 16
    idle()
    assert not manager.error, manager.error
    assert find("cuaInstallHint").isVisible()
    # Simulate a build without the offline archive, then restore the actual catalog.
    actual = manager._rows.pop("umeko-cua")
    manager.changed.emit()
    QTest.qWait(100)
    assert find("cuaInstallHint").isVisible() and not find("cuaInstall").isVisible()
    assert find("cuaRefresh").isVisible()
    manager._rows["umeko-cua"] = actual
    manager.changed.emit()
    QTest.qWait(550)
    assert not find("cuaEnabled").isEnabled()
    if os.environ.get("UMEKO_CUA_TEST_PREVIEW"):
        window.grabWindow().save(str(ROOT / "build/cua-missing.png"))
    click("cuaInstall")
    idle()
    assert not manager.error, manager.error
    assert Path(manager.paths("umeko-cua")["entry"]).is_file()
    assert not find("cuaInstall").isVisible()
    assert find("cuaEnabled").property("checked")
    QTest.qWait(350)
    if os.environ.get("UMEKO_CUA_TEST_PREVIEW"):
        window.grabWindow().save(str(ROOT / "build/cua-installed.png"))
    click("cuaVerify")
    idle()
    assert not manager.error, manager.error
    click("cuaEnabled")
    assert backend.desktopSettings["computerUseEnabled"] is False
    window.setProperty("settingsTab", 0)
    QTest.qWait(150)
    assert not find("computerUseTabLoader").property("active")
    window.setProperty("settingsTab", 16)
    QTest.qWait(150)
    assert not find("cuaEnabled").property("checked")
    click("cuaEnabled")
    assert backend.desktopSettings["computerUseEnabled"] is True
    backend.setLanguage("en")
    QTest.qWait(150)
    assert find("settingsTab_16").property("text") == "Computer use"
    click("cuaManage")
    assert find("verifyLocalAsset_umeko-cua").isVisible()
    print("PASS CUA navigation, install, verify, preference, language and management")
finally:
    backend.close()
    window.hide()
