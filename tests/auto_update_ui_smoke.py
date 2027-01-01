"""Background discovery and the header's direct download action during chat."""
import os
import time
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import Mock, patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ['UMEKO_DATA_DIR']=tempfile.mkdtemp(prefix='umeko-auto-update-')
os.environ['UMEKO_LANGUAGE']='zh'
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
os.environ.setdefault('QT_QUICK_BACKEND','software')
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from main import create_application

app,engine,backend=create_application()
window=engine.rootObjects()[0]
warnings=[]
engine.warnings.connect(lambda errors:warnings.extend(e.toString() for e in errors))
def find(name):
    pending=[window.contentItem()]
    while pending:
        item=pending.pop()
        if item.objectName()==name:return item
        pending.extend(item.childItems())
    raise AssertionError(name)
def find_visible(name):
    pending=[window.contentItem()]
    while pending:
        item=pending.pop()
        if item.objectName()==name and item.isVisible():return item
        pending.extend(item.childItems())
    return None
def wait(condition):
    for _ in range(100):
        if condition():return
        QTest.qWait(25)
    assert condition()
try:
    about=backend.appAbout
    QTest.qWait(100)
    button=find('headerUpdateReadyButton')
    version=find('sidebarAppVersion')
    def check_version():
        assert version.isVisible() and version.property('text') == 'v' + about.version
        assert find_visible('sidebarUpdateButton') is None
    check_version()
    window.openConversationSearch()
    wait(lambda:find_visible('sidebarSearchPane') is not None)
    search_pane = find('sidebarSearchPane')
    assert find_visible('searchAppVersion') is None
    assert search_pane.height() == search_pane.parentItem().height()
    assert not version.isVisible() and find_visible('sidebarUpdateButton') is None
    window.closeConversationSearch(True)
    check_version()
    assert not button.isVisible()
    release={'state':'available','version':'v99.0.0','message':'发现新版本 v99.0.0','asset':{'name':'fixture.zip','sha256':'a'*64}}
    about._release=release
    about.changed.emit()
    assert button.isVisible() and button.property('text') == '下载更新'
    check_version()
    with patch.object(about, '_start_download') as start_download:
        QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,button.mapToScene(button.boundingRect().center()).toPoint())
        start_download.assert_called_once_with(auto=False)
    about._release={}
    about.changed.emit()
    backend._view.phase='running'
    backend.chatChanged.emit()
    gate,started=threading.Event(),threading.Event()
    location=str(Path(os.environ['UMEKO_DATA_DIR'])/'downloaded.zip')
    def transfer(asset,directory,progress,cancelled):
        started.set();progress(50)
        assert gate.wait(5)
        return location
    timer=Mock(side_effect=lambda delay,context,call:call())
    with patch('app.app_about.fetch_latest_release',return_value=release) as check, \
         patch('app.app_about.download_asset',side_effect=transfer) as download, \
         patch('app.app_about.QTimer',singleShot=timer):
        about.startAutomaticChecks(); about.startAutomaticChecks()
        wait(started.is_set)
        timer.assert_called_once()
        check.assert_called_once()
        assert about._automatic.interval()==6*60*60*1000 and button.isVisible()
        about._automatic.stop()
        wait(lambda:about.download.get('progress')==50)
        check_version()
        assert button.property('text') == '50%'
        assert not button.isEnabled() and backend.running and window.property('page')=='chat'
        about.downloadUpdate();download.assert_called_once()
        with patch.object(about.updater,'prestage',return_value=True):
            gate.set()
            wait(lambda:about.download.get('state')=='preparing')
            assert button.property('text')=='正在准备更新…' and not button.isEnabled()
            check_version()
            about.updater.stagingFinished.emit(True)
        wait(lambda:about.download.get('state')=='ready')
    assert find('headerUpdateReadyButton').isVisible()
    check_version()
    assert button.property('text') == '重启更新'
    with patch.object(about.updater, 'install') as install:
        def click(item):
            QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,item.mapToScene(item.boundingRect().center()).toPoint())
            QTest.qWait(30)
        # While a task is running, clicking Restart to update opens the confirmation dialog.
        click(button)
        wait(lambda:find('confirmAppInstallButton').isVisible())
        install.assert_not_called()
        assert backend.running
        click(find('cancelAppInstallButton'))
        install.assert_not_called()
        click(button)
        wait(lambda:find('confirmAppInstallButton').isVisible())
        click(find('confirmAppInstallButton'))
        install.assert_called_once_with(release, about.download, confirmed=True)
        assert backend.running
    backend._view.phase='idle'
    backend.chatChanged.emit()
    QTest.qWait(30)
    # When idle, clicking Restart to update skips the confirmation modal and launches immediately.
    with patch.object(about.updater, 'install') as install:
        QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,button.mapToScene(button.boundingRect().center()).toPoint())
        QTest.qWait(30)
        install.assert_called_once_with(release, about.download, confirmed=False)
        assert find_visible('confirmAppInstallButton') is None
    updater=about.updater
    obsolete=Path(os.environ['UMEKO_DATA_DIR'])/'updates'/'old'
    obsolete.mkdir(parents=True,exist_ok=True)
    updater._staged=({},obsolete/'job.json')
    about.setUpdateChannel('custom')
    wait(lambda:not obsolete.exists())
    assert updater._staged is None and not about.download
    about.setUpdateChannel('release')
    about._release=release
    about._download={'state':'preparing','version':release['version'],'path':location}
    updater.stagingFinished.emit(False)
    assert button.property('text')=='重启更新' and button.isEnabled()
    with patch.object(updater,'install') as retry:
        click(button)
        retry.assert_called_once_with(release,about.download,confirmed=False)
        about.confirmationRequired.emit()
        wait(lambda:find_visible('confirmAppInstallButton') is not None)
        click(find_visible('cancelAppInstallButton'))
    updater.job_file=Path(os.environ['UMEKO_DATA_DIR'])/'job.json'
    updater.job_file.write_text('{"helperExe":"fixture"}')
    window.toggleSidebar()
    QTest.qWait(250)
    assert window.property('sidebarLayoutCollapsed') and button.isVisible()
    def check_collapsed():
        wait(lambda:not version.isVisible())
        assert find_visible('collapsedAppVersion') is None
        area = find('mainArea')
        assert abs(area.y() + area.height() - area.parentItem().height()) < 1
        assert not version.isVisible() and find_visible('sidebarUpdateButton') is None
    check_collapsed()
    window.setProperty('page','settings')
    QTest.qWait(60)
    check_collapsed()
    window.setProperty('page','chat')
    # On macOS the process inventory uses ps, which would also hit the installer mock.
    with patch('app.update.subprocess.check_output', return_value=''), patch('app.update.subprocess.Popen') as process:
        process.side_effect=OSError('launch failed')
        assert not updater.launch_installer()
        assert window.isVisible() and about.installation['state']=='error' and button.isEnabled()
        process.side_effect=None
        process.return_value.pid=42
        process.return_value.poll.return_value=None
        assert updater.launch_installer()
        assert window.isVisible() and about.busy and not button.isEnabled()
        assert button.property('text')=='正在启动安装器…'
        updater.deadline=0
        updater.wait_ready()
        assert window.isVisible() and button.isEnabled() and about.installation['state']=='error'
        updater.job_file=updater.job_file.with_name('retry.json')
        updater.job_file.write_text('{"helperExe":"fixture"}')
        assert updater.launch_installer()
        Path(str(updater.job_file)+'.ready').write_text('{"pid":42}')
        updater._ready_since=time.monotonic()-1
        with patch.object(backend,'close') as close, patch('app.update.QGuiApplication.instance') as app_instance, \
             patch.object(backend._pool,'records',{'active':Mock(busy=True,action='prompt',cancelled=False)}), \
             patch.object(backend,'_is_recoverable_record',return_value=True), \
             patch.object(backend,'_recovery_record_snapshot',return_value={'sessionId':'active'}), \
             patch.object(backend._task_recovery,'mark_shutdown',side_effect=OSError('disk full')) as mark:
            updater.wait_ready()
            mark.assert_called_once_with([{'sessionId':'active'}],reason='update_restart')
            close.assert_not_called()
            app_instance.return_value.quit.assert_not_called()
            assert window.isVisible() and not about.busy and button.isEnabled()
            assert Path(str(updater.job_file)+'.cancel').exists()
            assert not Path(str(updater.job_file)+'.commit').exists()
        updater.job_file=updater.job_file.with_name('success.json')
        updater.job_file.write_text('{"helperExe":"fixture"}')
        assert updater.launch_installer()
    Path(str(updater.job_file)+'.ready').write_text('{"pid":42}')
    updater._ready_since=time.monotonic()-1
    if app.platformName() == 'windows':
        import ctypes
        hwnd = ctypes.c_void_p(int(window.winId()))
        assert ctypes.windll.user32.IsWindowVisible(hwnd)
    def on_close(*, reason):
        if app.platformName() == 'windows':
            assert not ctypes.windll.user32.IsWindowVisible(hwnd)
        assert reason=='update_restart' and not window.isVisible()
        assert not any(w.isVisible() and w.objectName().startswith('desktopPet') for w in app.topLevelWindows())
        assert Path(str(updater.job_file)+'.commit').is_file()
    with patch.object(backend,'close',side_effect=on_close) as close, patch('app.update.QGuiApplication.instance') as application:
        updater.wait_ready()
        close.assert_called_once_with(reason='update_restart')
        application.return_value.quit.assert_called_once()
    assert not warnings,'\n'.join(warnings)
    print('AUTO_UPDATE_UI_OK',flush=True)
finally:
    backend.close()
    import shiboken6
    shiboken6.delete(engine)
