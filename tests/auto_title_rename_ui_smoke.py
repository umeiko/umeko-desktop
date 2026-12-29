"""Offscreen QML UI smoke for Issue #540: independent autoTitleEnabled toggle and running-session rename UX."""
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
temporary = tempfile.TemporaryDirectory(prefix='umeko-auto-title-rename-')
base = Path(temporary.name)
os.environ.update(
    UMEKO_DATA_DIR=str(base / 'profile'),
    PI_CODING_AGENT_DIR=str(base / 'agent'),
    UMEKO_LANGUAGE='zh',
    QT_QPA_PLATFORM='offscreen',
    QT_QUICK_BACKEND='software',
    UMEKO_PET_TEST_MUTE='1',
)

from PySide6.QtCore import QObject, Qt
from PySide6.QtTest import QTest
from shiboken6 import delete

from app.storage import Store
from main import create_application

app, engine, backend = create_application()
window = engine.rootObjects()[0]
window.resize(1200, 860)
warnings = []
engine.warnings.connect(lambda values: warnings.extend(v.toString() for v in values))


def find(name):
    pending = [window.contentItem()]
    while pending:
        item = pending.pop()
        if item.objectName() == name:
            return item
        pending.extend(item.childItems())
    return None


def wait(predicate, label):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        QTest.qWait(20)
        if predicate():
            return
    raise AssertionError(label + ('\n' + '\n'.join(warnings) if warnings else ''))


def click(name):
    wait(lambda: find(name) is not None and find(name).isVisible(), name + ' did not appear')
    item = find(name)
    scroll = find('settingsScroll')
    if scroll and scroll.isVisible():
        center = item.mapToItem(scroll, item.boundingRect().center()).y()
        if not 0 <= center < scroll.height():
            flick = scroll.property('contentItem')
            flick.setProperty('contentY', max(0, min(
                flick.property('contentHeight') - flick.height(),
                flick.property('contentY') + center - scroll.height() / 2,
            )))
            QTest.qWait(80)
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, item.mapToScene(item.boundingRect().center()).toPoint())
    QTest.qWait(100)


try:
    QTest.qWait(250)

    # 1. Verify autoTitleEnabled toggle in DesktopSettings.qml is independent of composerSuggestions.
    window.setProperty('settingsTab', 10)
    window.setProperty('page', 'settings')
    wait(lambda: find('desktopAutoTitleEnabled') is not None and find('desktopAutoTitleEnabled').isVisible(),
         'desktopAutoTitleEnabled toggle did not appear')
    auto_toggle = find('desktopAutoTitleEnabled')
    comp_toggle = find('desktopComposerSuggestions')
    assert auto_toggle.property('checked') is True
    assert comp_toggle.property('checked') is True
    # Header rename must be disabled on Settings page.
    assert find('headerTitleRenameArea').property('enabled') is False

    # Turn off composerSuggestions -> autoTitleEnabled must stay True!
    click('desktopComposerSuggestions')
    assert comp_toggle.property('checked') is False
    assert auto_toggle.property('checked') is True
    assert Store(backend.store.directory).data['desktop']['composerSuggestions'] is False
    assert Store(backend.store.directory).data['desktop']['autoTitleEnabled'] is True

    # Toggle autoTitleEnabled off and back on, verifying both zh and en labels & persistence.
    click('desktopAutoTitleEnabled')
    assert auto_toggle.property('checked') is False
    assert Store(backend.store.directory).data['desktop']['autoTitleEnabled'] is False
    backend.setLanguage('en')
    QTest.qWait(100)
    assert find('desktopAutoTitleEnabled').property('checked') is False
    click('desktopAutoTitleEnabled')
    assert find('desktopAutoTitleEnabled').property('checked') is True
    assert Store(backend.store.directory).data['desktop']['autoTitleEnabled'] is True
    backend.setLanguage('zh')
    QTest.qWait(100)

    # 2. Switch back to chat; on empty draft header rename must stay disabled.
    window.setProperty('page', 'chat')
    wait(lambda: not window.property('sidebarLayoutCollapsed')
         and not window.findChild(QObject, 'sidebarWidthMotion').property('moving'), 'chat sidebar did not finish expanding')
    assert backend.activeSession == ''
    assert find('headerTitleRenameArea').property('enabled') is False

    # 3. Create an active RUNNING session and test double-click header rename, Esc cancel, F2, and sidebar right-click!
    workspace = base / 'workspace'
    workspace.mkdir()
    backend._ensure_project(workspace)
    record = backend._new_view(str(workspace))
    record.id = 'running-session-ui'
    record.file = str(base / 'running-session-ui.jsonl')
    record.title = 'Initial raw 28-char prefix'
    record.messages = [{'role': 'user', 'text': 'Initial raw 28-char prefix', 'error': False}]
    record.phase = 'running'
    record.process = Mock()
    backend._pool.touch(record)
    backend._index_record(record)
    backend._activate(record)
    wait(lambda: find('sidebarRow_running-session-ui') is not None, 'sidebar row did not appear')
    assert find('headerRenameSessionButton') is None
    assert find('workspacePageTitle').property('text') == 'Initial raw 28-char prefix'

    writes = []
    with patch.object(backend, '_write_pi', side_effect=lambda p, r=None: writes.append(p)):
        # 3a. Double-click header title while running -> opens renamePopup, saves via Enter!
        title_area = find('headerTitleRenameArea')
        assert title_area is not None and title_area.property('enabled') is True
        title_center = title_area.mapToScene(title_area.boundingRect().center()).toPoint()
        QTest.mouseDClick(window, Qt.LeftButton, Qt.NoModifier, title_center)
        popup = window.findChild(QObject, 'renamePopup')
        wait(lambda: popup is not None and popup.property('visible') is True, 'header double-click did not open renamePopup')
        rename_input = window.findChild(QObject, 'renameInput')
        assert rename_input.property('text') == 'Initial raw 28-char prefix'
        rename_input.setProperty('text', 'Header Double Click Title')
        QTest.keyClick(window, Qt.Key_Return)
        wait(lambda: popup.property('visible') is False, 'Enter did not close renamePopup')
        assert record.busy is True
        assert find('workspacePageTitle').property('text') == 'Header Double Click Title'
        assert backend.sessionTitle == 'Header Double Click Title'
        assert Store(backend.store.directory).data['sessionMeta']['running-session-ui']['titleManual'] is True
        assert writes[-1]['type'] == 'rename' and writes[-1]['title'] == 'Header Double Click Title'

        # 3b. Reopen from the title and cancel with Esc.
        QTest.mouseDClick(window, Qt.LeftButton, Qt.NoModifier, title_center)
        wait(lambda: popup.property('visible') is True, 'header double-click did not reopen renamePopup')
        rename_input.setProperty('text', 'Should Be Cancelled')
        QTest.keyClick(window, Qt.Key_Escape)
        wait(lambda: popup.property('visible') is False, 'Esc did not close renamePopup')
        assert backend.sessionTitle == 'Header Double Click Title'

        # 3c. Sidebar right-click menu on BUSY session -> contextRenameSession is enabled and works!
        row_item = find('sidebarRow_running-session-ui')
        # Returning from Settings reveals the row before the sidebar accepts input.
        wait(lambda: row_item.isVisible() and row_item.isEnabled(), 'sidebar row did not become interactive')
        QTest.mouseClick(window, Qt.RightButton, Qt.NoModifier, row_item.mapToScene(row_item.boundingRect().center()).toPoint())
        menu = window.findChild(QObject, 'sessionContextMenu')
        wait(lambda: menu is not None and menu.property('visible') is True, 'sessionContextMenu did not open')
        rename_action = window.findChild(QObject, 'contextRenameSession')
        assert rename_action is not None and rename_action.property('enabled') is True
        rename_action.triggered.emit()
        wait(lambda: popup.property('visible') is True, 'sidebar rename action did not open renamePopup')
        rename_input.setProperty('text', 'Sidebar Running Rename')
        confirm_btn = window.findChild(QObject, 'confirmRenameButton')
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, confirm_btn.mapToScene(confirm_btn.boundingRect().center()).toPoint())
        wait(lambda: popup.property('visible') is False, 'confirmRenameButton did not close renamePopup')
        assert record.busy is True
        assert find('workspacePageTitle').property('text') == 'Sidebar Running Rename'
        assert writes[-1]['title'] == 'Sidebar Running Rename'

        # 3d. Press F2 shortcut while running -> opens renamePopup, shows inline error if backend rejects (M5), then saves!
        title_text = find('workspacePageTitle')
        QTest.keyClick(window, Qt.Key_F2)
        wait(lambda: popup.property('visible') is True, 'F2 shortcut did not open renamePopup')
        with patch.object(backend, 'renameSession', return_value=False):
            rename_input.setProperty('text', 'Will Fail Backend')
            QTest.keyClick(window, Qt.Key_Return)
            QTest.qWait(60)
            assert popup.property('visible') is True
            assert popup.property('errorText') == '未能重命名会话，请重试'
        rename_input.setProperty('text', 'F2')
        QTest.keyClick(window, Qt.Key_Return)
        wait(lambda: popup.property('visible') is False, 'F2 rename save did not close renamePopup')
        QTest.qWait(40)
        plain_width = title_text.property('implicitWidth')

        # I7: Header title must render HTML markup literally as Text.PlainText (much wider than plain "F2").
        QTest.keyClick(window, Qt.Key_F2)
        wait(lambda: popup.property('visible') is True, 'second F2 shortcut did not open renamePopup')
        rename_input.setProperty('text', '<b><i><u>F2</u></i></b>')
        QTest.keyClick(window, Qt.Key_Return)
        wait(lambda: popup.property('visible') is False, 'second F2 rename save did not close renamePopup')
        QTest.qWait(40)
        assert title_text.property('text') == '<b><i><u>F2</u></i></b>'
        assert title_text.property('implicitWidth') > plain_width * 3, (title_text.property('implicitWidth'), plain_width)
        assert writes[-1]['title'] == '<b><i><u>F2</u></i></b>'

        # I5: F2 shortcut must be disabled when a modal (e.g. deletePopup) or search overlay is open!
        shortcut = window.findChild(QObject, 'renameSessionShortcut')
        assert shortcut is not None and shortcut.property('enabled') is True
        delete_popup = window.findChild(QObject, 'deleteSessionPopup')
        delete_popup.open()
        wait(lambda: delete_popup.property('visible') is True, 'deleteSessionPopup did not open')
        assert shortcut.property('enabled') is False
        delete_popup.close()
        wait(lambda: delete_popup.property('visible') is False, 'deleteSessionPopup did not close')
        assert shortcut.property('enabled') is True

        # M1: Narrow window keeps header title & controls non-overlapping.
        window.resize(1060, 720)
        QTest.qWait(80)
        controls = find('windowControls')
        title_right = title_text.mapToScene(title_text.boundingRect().topRight()).x()
        if controls and controls.isVisible():
            controls_left = controls.mapToScene(controls.boundingRect().topLeft()).x()
            assert title_right <= controls_left + 1, (title_right, controls_left)

    # M6: Shortcuts settings tab lists F2 rename conversation shortcut.
    window.setProperty('settingsTab', 12)
    window.setProperty('page', 'settings')
    wait(lambda: find('shortcutsSettings') is not None and find('shortcutsSettings').isVisible(), 'shortcutsSettings did not appear')
    shortcut_texts = []
    pending = [find('shortcutsSettings')]
    while pending:
        item = pending.pop()
        txt = item.property('text')
        if isinstance(txt, str) and txt:
            shortcut_texts.append(txt)
        pending.extend(item.childItems())
    assert 'F2' in shortcut_texts and '重命名会话' in shortcut_texts, shortcut_texts

    assert not warnings, 'Unexpected QML warnings:\n' + '\n'.join(warnings)
    print('AUTO_TITLE_RENAME_UI_OK: independent autoTitleEnabled toggle, header double-click/Esc/F2/PlainText/modal-guards/narrow-layout and sidebar rename while running, zero warnings')
finally:
    if 'record' in locals():
        record.process = None
    backend.close()
    delete(window)
    delete(engine)
    app.processEvents()
    temporary.cleanup()
