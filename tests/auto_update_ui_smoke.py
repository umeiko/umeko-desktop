"""Background discovery and the header's direct download action during chat."""
import os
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
        gate.set();wait(lambda:about.download.get('state')=='ready')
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
        install.assert_called_once()
        assert backend.running
    backend._view.phase='idle'
    backend.chatChanged.emit()
    QTest.qWait(30)
    # When idle, clicking Restart to update skips the confirmation modal and launches immediately.
    with patch.object(about.updater, 'install') as install:
        QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,button.mapToScene(button.boundingRect().center()).toPoint())
        QTest.qWait(30)
        install.assert_called_once()
        assert find_visible('confirmAppInstallButton') is None
    updater=about.updater
    updater.job_file=Path(os.environ['UMEKO_DATA_DIR'])/'job.json'
    updater.job_file.write_text('{"helperExe":"fixture"}')
    window.toggleSidebar()
    QTest.qWait(250)
    assert window.property('sidebarLayoutCollapsed') and button.isVisible()
    with patch('app.update.QProcess') as process:
        process.return_value.startDetached.return_value=False
        assert not updater.launch_installer()
        assert window.isVisible() and about.installation['state']=='error' and button.isEnabled()
        process.return_value.startDetached.return_value=True
        assert updater.launch_installer()
        assert window.isVisible() and about.busy and not button.isEnabled()
        assert button.property('text')=='正在启动安装器…'
        updater.deadline=0
        updater.wait_ready()
        assert window.isVisible() and button.isEnabled() and about.installation['state']=='error'
        updater.job_file=updater.job_file.with_name('retry.json')
        updater.job_file.write_text('{"helperExe":"fixture"}')
        assert updater.launch_installer()
    Path(str(updater.job_file)+'.ready').touch()
    def on_close(*, reason):
        assert reason=='update_restart' and not window.isVisible()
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
