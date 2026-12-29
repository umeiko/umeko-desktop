"""Exercise the standard conversation entry points with the shared workspace picker."""
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update(QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software')

import shiboken6
from PySide6.QtCore import Qt, QMetaObject, Q_ARG
from PySide6.QtTest import QTest
from main import create_application


def test():
    with tempfile.TemporaryDirectory(prefix='umeko-session-workspace-') as temporary:
        base = Path(temporary).resolve()
        first, second = base / 'Folder A', base / 'Folder B #'
        first.mkdir()
        second.mkdir()
        os.environ.update(UMEKO_DATA_DIR=str(base / 'profile'), PI_CODING_AGENT_DIR=str(base / 'agent'), UMEKO_LANGUAGE='zh')
        app, engine, backend = create_application()
        window = engine.rootObjects()[0]
        window.resize(1320, 860)

        def find(name):
            pending = [window.contentItem()]
            while pending:
                item = pending.pop()
                if item.objectName() == name and item.isVisible():
                    return item
                pending.extend(item.childItems())
            return None

        def wait(predicate, detail):
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                QTest.qWait(25)
                if predicate():
                    return
            raise AssertionError(detail)

        def click(name):
            wait(lambda: find(name) and find(name).isEnabled(), name)
            item = find(name)
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, item.mapToScene(item.boundingRect().center()).toPoint())
            QTest.qWait(110)

        try:
            # Fresh profile: New conversation pre-fills default workspace and enables confirm.
            with patch.object(Path, 'home', return_value=base), \
                    patch('app.platform_support._windows_workspace_roots', return_value=[]):
                click('newChatButton')
            default_workspace = str(base / ('umeko_workspace' if sys.platform in ('win32', 'darwin') else 'profile/workspace'))
            wait(lambda: find('localPathInput') and find('localPathInput').property('text') == default_workspace, 'default local workspace')
            assert Path(default_workspace).is_dir()
            assert find('localChooseButton').isEnabled()
            click('localChooseButton')
            wait(lambda: not find('localPathInput'), 'picker closes after choosing default workspace')
            assert backend._view.workspace == default_workspace

            assert backend.setWorkspace(first.as_uri()) and backend.setWorkspace(second.as_uri())
            existing_view = backend._view
            target = backend._remote_environments.add('test-host', 'test-host', 'linux')
            click('newChatButton')
            wait(lambda: find('workspaceRecentLocal'), 'recent folders')
            assert find('localPathInput').property('text') == str(second)
            assert find('localChooseButton').isEnabled()
            assert backend._view is existing_view
            assert find('workspaceTabRemote').isVisible()
            click('workspaceTabRemote')
            wait(lambda: find('remoteHostCombo'), 'remote host picker')
            # The home request can fail while a startup download is already running.
            assets = backend.localCapabilities
            wait(lambda: not assets.busy, 'asset catalog')
            key = 'remote-engine-linux-x64'
            with patch.object(backend, '_start_remote_op', return_value='test-home') as remote:
                click('remoteHomeButton')
                remote.assert_called_once()
                assets._download_active = key
                assets.downloadsChanged.emit()
                backend._remote_environments.observe('test', dict(target, state='error', missingEngine={
                    'assetId': key, 'label': 'Linux x64'}))
                backend.remoteHomeFinished.emit('test-home', {'ok': False, 'code': 'REMOTE_ENGINE_REQUIRED'})
                wait(lambda: find('remotePickerDownloadEngineButton'), 'in-progress remote download')
                assert not find('remotePickerDownloadEngineButton').isEnabled()
                assets._download_active = ''
                assets.downloadsChanged.emit()
                assets._rows[key] = {'id': key, 'capability': 'remote-engine', 'state': 'installed'}
                assets.assetsChanged.emit()
                wait(lambda: remote.call_count == 2, 'resume opening the selected home once the engine is ready')
                assets.assetsChanged.emit()
                assert remote.call_count == 2 and remote.call_args.args[0] == 'home'
            assert backend.saveDesktopSettings('{"remoteWorkspaceEnabled":false}')
            wait(lambda: find('workspaceRecentLocal') and not find('workspaceTabRemote'), 'local-only picker after disabling remote')
            chooser = find('workspaceRecentLocal')
            assert chooser.property('count') == 4
            first_index = next(i for i, row in enumerate(backend.projectRows) if row.get('path') == str(first))
            # Find 'Folder A' in chooser model (index 0 is placeholder)
            model = chooser.property('model')
            folder_a_index = next(i for i, label in enumerate(model) if 'Folder A' in label)
            assert QMetaObject.invokeMethod(chooser, 'activated', Qt.DirectConnection, Q_ARG(int, folder_a_index))
            wait(lambda: not find('workspaceRecentLocal'), 'picker closes on selection')
            assert backend._view.workspace == str(first) and backend._view is not existing_view
            project = next(row for row in backend.projectRows if row.get('path') == str(second))
            click('newProjectSession_' + project['id'])
            assert backend._view.workspace == str(second) and not find('workspaceTabLocal')
            print('SESSION_WORKSPACE_UI_OK: shared picker, recent folders, SSH entry and project plus')
        finally:
            window.hide()
            backend.close()
            # Destroy QML bindings while their Python context objects still exist.
            shiboken6.delete(engine)
            app.quit()


if __name__ == '__main__':
    test()
