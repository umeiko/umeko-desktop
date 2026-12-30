"""Progress updates must preserve the rendered release document and reading state."""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
profile = tempfile.TemporaryDirectory(prefix="umeko-update-notes-")
os.environ["UMEKO_DATA_DIR"] = profile.name
os.environ["PI_CODING_AGENT_DIR"] = str(Path(profile.name) / "agent")
os.environ.setdefault("UMEKO_LANGUAGE", "zh")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")

from PySide6.QtCore import Q_ARG, QMetaObject, QPointF, Qt
from PySide6.QtQuick import QQuickTextDocument
from PySide6.QtTest import QSignalSpy, QTest
from main import create_application

app, engine, backend = create_application()
window = engine.rootObjects()[0]
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))


def find(name):
    pending = [window.contentItem()]
    while pending:
        item = pending.pop()
        if item.objectName() == name:
            return item
        pending.extend(item.childItems())
    raise AssertionError(name)


try:
    about = backend.appAbout
    window.setProperty("page", "settings")
    window.setProperty("settingsTab", 6)
    # Open the settings-only sidebar before checking its update badge.
    assert window.property("sidebarLayoutCollapsed") is True
    window.toggleSidebar()
    notes = "# Release overview\n\n**Stable selection** with [release details](https://example.invalid/release).\n\n"
    notes += "| Feature | Result |\n| --- | --- |\n| Download | Stable<br>progress |\n\n"
    notes += "```python\nprint('release notes')\n```\n\n"
    notes += "\n\n".join(f"## Change {i}\n\nReading paragraph {i}." for i in range(30))
    about._release = {"state": "available", "version": "v99.0.0", "notes": notes}
    about.changed.emit()
    QTest.qWait(200)
    editor = find("appReleaseNotes")
    text_document = editor.property("textDocument")
    document = text_document.textDocument()
    plain = document.toPlainText()
    assert "Stable selection" in plain and "print('release notes')" in plain
    flick = editor.parentItem()
    while flick is not None and flick.property("contentY") is None:
        flick = flick.parentItem()
    assert flick is not None and flick.property("contentHeight") > flick.height()
    start = plain.index("Stable selection")
    assert QMetaObject.invokeMethod(editor, "select", Q_ARG(int, start), Q_ARG(int, start + len("Stable selection")))
    flick.setProperty("contentY", 120)
    QTest.qWait(50)
    selected, y = editor.property("selectedText"), flick.property("contentY")
    assert selected == "Stable selection" and y > 0
    changed = QSignalSpy(document.contentsChanged)
    for i in range(60):
        about._progress({"state": "downloading", "progress": i / 100, "received": i * 1024,
                         "total": 100 * 1024, "speed": 2048, "eta": 50 - i / 2})
        QTest.qWait(5)
    for state in ("paused", "downloading", "verifying", "ready", "error"):
        about._progress({"state": state, "message": state})
        QTest.qWait(10)
    about._install_changed({"state": "preparing", "message": "Preparing", "busy": True})
    QTest.qWait(10)
    about._install_changed({"busy": False})
    QTest.qWait(50)
    print(f"RELEASE_DOCUMENT_REBUILDS:{changed.count()} selection={editor.property('selectedText')!r} scroll={flick.property('contentY')}", flush=True)
    assert changed.count() == 0, "Download progress rebuilt the Markdown document"
    assert editor.property("selectedText") == selected
    assert abs(flick.property("contentY") - y) < 0.5
    assert document.toPlainText() == plain
    assert find("sidebarAppVersion").isVisible()
    assert find("appDownloadStatus").property("text") == "error"
    # New release content must still replace the document, and empty notes hide it.
    about._release = {**about._release, "notes": "# New release\n\nUpdated **overview**."}
    about.changed.emit()
    QTest.qWait(50)
    assert "New release" in document.toPlainText() and "Change 29" not in document.toPlainText()
    assert changed.count() > 0
    about._release = {**about._release, "notes": ""}
    about.changed.emit()
    QTest.qWait(30)
    assert not editor.isVisible()

    # Verify silent-update toggles, bilingual copy, and idle vs busy restart-to-update UX.
    def click_item(item):
        assert item.isVisible() and item.isEnabled(), item.objectName()
        flick_scroll = find("settingsScroll").property("contentItem")
        ancestor = item.parentItem()
        while ancestor is not None and ancestor != flick_scroll:
            ancestor = ancestor.parentItem()
        if ancestor is not None:
            pos_y = item.mapToItem(flick_scroll, QPointF(0, 0)).y()
            if pos_y < 0 or pos_y + item.height() > flick_scroll.height():
                flick_scroll.setProperty(
                    "contentY",
                    max(0, min(flick_scroll.property("contentY") + pos_y - flick_scroll.height() / 2,
                               max(0, flick_scroll.property("contentHeight") - flick_scroll.height()))),
                )
        QTest.qWait(25)
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, item.mapToScene(item.boundingRect().center()).toPoint())
        QTest.qWait(30)

    auto_toggle = find("autoDownloadUpdateToggle")
    delete_toggle = find("deleteUpdatePackageToggle")
    assert auto_toggle.isVisible() and auto_toggle.property("checked") is True
    assert delete_toggle.isVisible() and delete_toggle.property("checked") is True

    click_item(auto_toggle)
    assert about.autoDownload is False and auto_toggle.property("checked") is False
    click_item(auto_toggle)
    assert about.autoDownload is True and auto_toggle.property("checked") is True

    click_item(delete_toggle)
    assert about.deletePackageAfterInstall is False and delete_toggle.property("checked") is False
    click_item(delete_toggle)
    assert about.deletePackageAfterInstall is True and delete_toggle.property("checked") is True

    # Ready state exposes 1-click "重启更新" in AboutPage, sidebar badge, and top header.
    from unittest.mock import patch
    about._release = {
        "state": "available",
        "version": "v99.0.0",
        "notes": "",
        "asset": {"name": "fixture.zip", "sha256": "a" * 64},
    }
    about._download = {
        "state": "ready",
        "path": str(Path(profile.name) / "fixture.zip"),
        "progress": 100,
        "sha256": "a" * 64,
        "name": "fixture.zip",
        "version": "v99.0.0",
        "message": "新版本已就绪，重启即可更新",
    }
    about.changed.emit()
    QTest.qWait(60)
    install_btn = find("installAppUpdateButton")
    header_btn = find("headerUpdateReadyButton")
    version = find("sidebarAppVersion")
    assert install_btn.isVisible() and install_btn.property("text") == "重启更新"
    assert header_btn.isVisible()
    deadline = time.monotonic() + 5
    while not header_btn.isEnabled() and time.monotonic() < deadline:
        QTest.qWait(20)
    assert header_btn.isEnabled()
    assert version.isVisible() and version.property("text") == "v" + about.version

    # English bilingual check for toggles and restart button.
    def all_texts(root_item):
        out, stack = [], [root_item]
        while stack:
            item = stack.pop()
            text = item.property("text")
            if isinstance(text, str) and text:
                out.append(text)
            stack.extend(item.childItems())
        return out

    backend.setLanguage("en")
    QTest.qWait(40)
    assert install_btn.property("text") == "Restart to update"
    en_texts = all_texts(find("aboutPage"))
    assert "Download updates automatically" in en_texts, en_texts
    assert "Delete installer package after updating" in en_texts, en_texts
    backend.setLanguage("zh")
    QTest.qWait(40)
    assert install_btn.property("text") == "重启更新"
    zh_texts = all_texts(find("aboutPage"))
    assert "自动后台下载更新" in zh_texts, zh_texts
    assert "更新后自动删除安装包" in zh_texts, zh_texts

    # Verify narrow sidebar (200px) and scaled fonts (1.0..1.5) never overlap "设置"/"Settings" with the current version,
    # and headerUpdateReadyButton / workspacePageTitle never overflow at 1060px width.
    window.resize(1060, 700)
    window.setProperty("sidebarPreferredWidth", 200)
    QTest.qWait(80)
    settings_label = find("sidebarSettingsLabel")
    header_title = find("workspacePageTitle")
    for lang in ("zh", "en"):
        backend.setLanguage(lang)
        for scale in (1.0, 1.25, 1.5):
            backend.setFontScale(scale)
            QTest.qWait(50)
            label_right = settings_label.mapToScene(QPointF(settings_label.width(), 0)).x()
            badge_left = version.mapToScene(QPointF(0, 0)).x()
            assert label_right <= badge_left + 0.5, f"Sidebar overlap ({lang}, scale={scale}): label_right={label_right} > badge_left={badge_left}"
            assert version.isVisible() and version.width() >= version.implicitWidth() - 0.5
            assert header_btn.property("text") == ("重启更新" if lang == "zh" else "Restart to update")
            controls = find("minimizeWindowButton")
            right_limit = controls.mapToScene(QPointF()).x() if controls.isVisible() else window.width()
            assert header_btn.mapToScene(QPointF(header_btn.width(), 0)).x() <= right_limit
            title_right = header_title.mapToScene(QPointF(header_title.width(), 0)).x()
            header_left = header_btn.mapToScene(QPointF(0, 0)).x()
            assert title_right <= header_left + 0.5, f"Header overlap ({lang}, scale={scale}): title_right={title_right} > header_left={header_left}"
    backend.setFontScale(1.0)
    backend.setLanguage("zh")
    window.setProperty("sidebarPreferredWidth", 244)
    QTest.qWait(50)

    def find_visible(name):
        pending = [window.contentItem()]
        while pending:
            item = pending.pop()
            if item.objectName() == name and item.isVisible():
                return item
            pending.extend(item.childItems())
        return None

    assert find_visible("sidebarUpdateButton") is None
    for language, available, starting in (("zh", "下载更新", "正在准备更新…"), ("en", "Download update", "Preparing update…")):
        backend.setLanguage(language)
        ready = about._download
        for state, label in (("available", available), ("downloading", "37%"), ("preparing", starting)):
            about._download = {"state": state, "progress": 37}
            about.changed.emit()
            assert header_btn.isVisible() and header_btn.property("text") == label
            assert version.isVisible() and version.property("text") == "v" + about.version
        about._download = ready
        about._install_changed({"state": "preparing", "message": "正在准备更新…", "busy": True})
        assert header_btn.property("text") == starting and not header_btn.isEnabled()
        assert version.isVisible()
        if language == "en":
            for message in ("安装任务无效", "安装任务已存在，请重新下载", "更新操作失败，请重试。",
                            "准备更新失败，点击重启更新重试。", "无法保存任务恢复记录，当前程序保持运行。",
                            "无法确认安装交接，当前程序保持运行。", "正在停止所有 Agent 并保存工作记录…"):
                about._install_changed({"state": "preparing", "message": message, "busy": True})
                translated = header_btn.property("text")
                assert translated and translated.isascii() and translated != message, translated
        about._install_changed({"state": "", "busy": False})
    backend.setLanguage("zh")
    # Idle: clicking Restart to update skips confirmation dialog and calls updater.install directly.
    backend._view.busy, backend._view.phase = False, "idle"
    backend.chatChanged.emit()
    QTest.qWait(20)
    with patch.object(about.updater, "install") as install:
        click_item(install_btn)
        install.assert_called_once()
        assert find_visible("confirmAppInstallButton") is None

    # Busy: clicking Restart to update opens the confirmation modal instead of interrupting tasks.
    backend._view.busy, backend._view.phase = True, "running"
    backend.chatChanged.emit()
    QTest.qWait(20)
    with patch.object(about.updater, "install") as install:
        click_item(install_btn)
        QTest.qWait(30)
        install.assert_not_called()
        confirm_btn = find_visible("confirmAppInstallButton")
        assert confirm_btn is not None
        cancel_btn = find_visible("cancelAppInstallButton")
        assert cancel_btn is not None
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, cancel_btn.mapToScene(cancel_btn.boundingRect().center()).toPoint())
        QTest.qWait(30)
        assert find_visible("confirmAppInstallButton") is None
    backend._view.busy, backend._view.phase = False, "idle"
    backend.chatChanged.emit()

    assert not warnings, "\n".join(warnings)
    print("UPDATE_NOTES_UI_OK: progress, pause/resume, verification, ready/error, silent-update toggles, bilingual restart UX and installer preserve Markdown; new notes refresh")
finally:
    backend.close()
    import shiboken6
    shiboken6.delete(engine)
    profile.cleanup()
