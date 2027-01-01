"""Exercise the real bundled CUA package in a disposable Desktop profile."""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
work = tempfile.TemporaryDirectory(prefix="umeko-cua-settings-")
os.environ.update(UMEKO_DATA_DIR=work.name, PI_CODING_AGENT_DIR=str(Path(work.name) / "agent"),
                  UMEKO_LANGUAGE="zh", QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software")
from PySide6.QtCore import Qt
from PySide6.QtTest import QSignalSpy, QTest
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
    assert "沙箱" in find("cuaScopeHelp").property("help")
    click("cuaApprovalHelp")
    assert find("cuaApprovalHelp").property("pinned")
    assert "发送给模型" in find("cuaApprovalHelp").property("help")
    click("cuaApprovalHelp")
    QTest.qWait(150)
    if os.environ.get("UMEKO_CUA_TEST_PREVIEW"):
        window.grabWindow().save(str(ROOT / "build/cua-missing.png"))
    # Browser control is independent of CUA installation and desktop consent.
    click("globalSettingsSearch")
    find("globalSettingsSearch").setProperty("text", "浏览器操纵")
    QTest.keyClick(window, Qt.Key_Return)
    QTest.qWait(200)
    assert not find("globalSettingsSearch").property("text")
    assert find("browserUseEnabled").property("checked")
    assert not find("browserUseReadOnly").property("checked")
    if os.environ.get("UMEKO_CUA_TEST_PREVIEW"):
        window.grabWindow().save(str(ROOT / "build/browser-control.png"))
    click("browserUseReadOnly")
    assert backend.desktopSettings["browserUseReadOnly"] is True
    assert find("browserUseStatus").property("text") == ("只读" if backend.webviewAvailable else "未就绪")
    click("browserUseEnabled")
    assert backend.desktopSettings["browserUseEnabled"] is False
    assert find("browserUseStatus").property("text") == "已关闭"
    assert not find("browserUseReadOnly").isEnabled()
    assert backend.saveDesktopSettings('{"webDisplay":"external"}')
    click("browserUseEnabled")
    assert backend.desktopSettings["browserUseEnabled"] is True
    assert find("browserUseReadOnly").property("checked")
    assert find("browserUseStatus").property("text") == "未就绪"
    assert "内置网页预览" in find("browserUseHint").property("text")
    with patch("app.webview._configuration", {"available": False}):
        assert backend.saveDesktopSettings('{"webDisplay":"embedded"}')
        assert "网页预览组件" in find("browserUseHint").property("text")
    backend.desktopSettingsChanged.emit()
    find("settingsPage").scrollToObjectName("computerUseSettings", 0)
    QTest.qWait(150)
    click("cuaInstall")
    idle()
    assert not manager.error, manager.error
    assert Path(manager.paths("umeko-cua")["entry"]).is_file()
    assert not find("cuaInstall").isVisible()
    assert find("cuaEnabled").property("checked")
    QTest.qWait(350)
    if os.environ.get("UMEKO_CUA_TEST_PREVIEW"):
        window.grabWindow().save(str(ROOT / "build/cua-installed.png"))
    if sys.platform == "darwin":
        from app import computer_use_permissions as permissions
        def refresh_permissions():
            # The permission probe completes asynchronously.
            checked = QSignalSpy(backend.computerUsePermissionsChecked)
            click("cuaPermissionsRefresh")
            assert checked.count() or checked.wait(5000)

        with patch.object(permissions, "check_permissions") as probe, patch.object(permissions, "open_settings") as open_pane:
            probe.return_value = {"accessibility": "granted", "screenCapture": "missing"}
            open_pane.return_value = True
            refresh_permissions()
            assert find("cuaPermissionState_accessibility").property("text") == "已授权"
            assert find("cuaPermissionState_screenCapture").property("text") == "未授权"
            click("cuaPermissionOpen_accessibility")
            open_pane.assert_called_with("accessibility")
            open_pane.return_value = False
            click("cuaPermissionOpen_screenCapture")
            open_pane.assert_called_with("screenCapture")
            assert find("cuaPermissions").property("openFailed")
            probe.return_value = {"accessibility": "unknown", "screenCapture": "unsupported"}
            refresh_permissions()
            assert find("cuaPermissionState_accessibility").property("text") == "无法检测"
            assert not find("cuaPermissionOpen_screenCapture").isVisible()
            assert probe.call_count == 2
    assert not find("cuaAutoApprove").property("checked")
    click("cuaAutoApprove")
    assert backend.desktopSettings["computerUseAutoApprove"] is True
    assert backend.desktopSettings["browserUseReadOnly"] is True
    click("cuaAutoApprove")
    assert backend.desktopSettings["computerUseAutoApprove"] is False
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
    assert "Screenshots" in find("cuaApprovalHelp").property("help")
    assert "Remote" in find("cuaScopeHelp").property("help")
    assert find("browserUseStatus").property("text") == ("Read-only" if backend.webviewAvailable else "Not ready")
    click("cuaManage")
    idle()
    assert find("verifyLocalAsset_umeko-cua").isVisible()
    # Exercise the dedicated Check updates action without contacting a live service.
    installed = manager.paths("umeko-cua")["entry"]
    request = manager._request
    checks = []

    def release(root, operation, **arguments):
        if operation == "check-cua":
            checks.append(operation)
            return {"latest": "99.0.0", "updates": {"umeko-cua": {
                "version": "99.0.0", "bytes": 1024, "url": "https://github.com/umeiko/umeko-cua"
            }}}
        assert operation != "check-updates"
        return request(root, operation, **arguments)

    manager._request = release
    click("checkLocalCapabilityUpdates")
    idle()
    QTest.qWait(150)
    assert checks == ["check-cua"] and manager.cuaLatest == "99.0.0", manager.error
    assert find("updateLocalCapabilityPackage").isVisible()
    assert find("updateLocalAsset_umeko-cua").isVisible()
    assert find("openAssetDownload_umeko-cua").isVisible()
    assert find("verifyLocalAsset_umeko-cua").isVisible()
    assert not find("restoreBundledCua").isVisible()
    assert manager.paths("umeko-cua")["entry"] == installed
    print("PASS CUA navigation, install, verify, preferences, language, independent updates and browser controls")
finally:
    backend.close()
    window.hide()
