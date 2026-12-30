"""Run the real standalone installer UI and worker with isolated tiny bundles."""
import hashlib
import json
import os
import platform
import subprocess
import sys
import tempfile
import time
import zipfile
from unittest.mock import patch
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
os.environ.setdefault('QT_QUICK_CONTROLS_STYLE', 'Basic')
from PySide6.QtCore import QProcess, Qt, QTimer, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow
from PySide6.QtTest import QTest
from app.update import AppUpdater, UpdateInstaller, update_environment

app = QGuiApplication([])
app.setQuitOnLastWindowClosed(False)

def run_case(bad_hash, blocked=False, exit_action='launch', delete_archive=True, auto_launch=False, launch_fails_first=False):
    with tempfile.TemporaryDirectory(prefix='umeko-installer-ui-') as temp:
        base = Path(temp); target = base / 'installed'; target.mkdir()
        exe = 'Umeko.exe' if os.name == 'nt' else 'Umeko'
        executable = target / exe; executable.write_bytes(b'old app')
        archive = base / 'update.zip'
        metadata = dict(version='0.3.0',system=platform.system(),architecture=platform.machine())
        with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
            for name, body in {exe:b'new app', '_internal/build-info.json':json.dumps(metadata).encode(),
                              '_internal/runtime/update-engine.mjs':b'// worker',
                              '_internal/runtime/node/' + ('node.exe' if os.name == 'nt' else 'bin/node'):b'node'}.items():
                z.writestr('Umeko/' + name, body)
        # Keep the parent alive until the UI has acknowledged the handoff.
        flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
        child = subprocess.Popen([sys.executable, '-c', 'import sys; sys.stdin.read()'],
                                 stdin=subprocess.PIPE, creationflags=flags)
        job = dict(installDir=str(target),executable=str(executable),archive=str(archive),
                   sha256='0'*64 if bad_hash else hashlib.sha256(archive.read_bytes()).hexdigest(),
                   version='v0.3.0',payloadRelative='Umeko',resourceRelative='_internal',parentPid=child.pid,
                   matchUmekoNames=False,autoLaunch=auto_launch,autoLaunchDelayMs=120)
        job_file = base / 'job.json'; job_file.write_text(json.dumps(job))
        ready = Path(str(job_file)+'.ready')
        commit = Path(str(job_file)+'.commit')
        lock = base / '.installed.update-lock'
        environment = update_environment()
        held = base / 'held'
        if blocked:
            held.touch()
            preload = f"""
                import fs from 'node:fs';
                import fsp from 'node:fs/promises';
                const rename = fsp.rename;
                fsp.rename = (source, target) => {{
                    if (target.includes('.previous-') && fs.existsSync({json.dumps(str(held))})) {{
                        throw Object.assign(Error('busy'), {{code:'EBUSY'}});
                    }}
                    return rename(source,target);
                }};
            """
            environment.insert('NODE_OPTIONS', '--import=data:text/javascript,' + quote(preload, safe=''))
        with patch('app.update.update_environment', return_value=environment):
            installer = UpdateInstaller(ROOT, str(job_file))
        engine = QQmlApplicationEngine(); warnings = []
        engine.warnings.connect(lambda errors: warnings.extend(str(e) for e in errors))
        engine.rootContext().setContextProperty('installer', installer)
        engine.load(QUrl.fromLocalFile(str(ROOT / 'app/qml/Installer.qml')))
        assert engine.rootObjects()
        window = engine.rootObjects()[0]
        window.frameSwapped.connect(installer.windowRendered, Qt.QueuedConnection)
        QTest.qWait(100)
        def find(name):
            stack=[window.contentItem()]
            while stack:
                item=stack.pop()
                if item.objectName()==name:return item
                stack.extend(item.childItems())
            raise AssertionError(name)
        assert find('installerMascot').property('source').toString().endswith('yanami-installing.png')
        assert window.property('statusText') == '正在准备更新…'
        initial = installer._status
        for state, zh, en in (
            ('preparing', '正在准备更新…', 'Preparing update…'),
            ('cleaning', '正在清理后台 Umeko 及相关进程…', 'Stopping background Umeko processes…'),
            ('waiting', '正在等待主程序保存并退出…', 'Waiting for Umeko to save and exit…'),
            ('verifying', '正在校验安装包…', 'Verifying the package…'),
            ('extracting', '正在解压安装包…', 'Extracting the package…'),
            ('installing', '正在安装新版本…', 'Installing the new version…'),
        ):
            installer._status = dict(state=state)
            for language, expected in (('zh', zh), ('en', en)):
                installer.job['language'] = language
                installer.changed.emit()
                assert window.property('statusText') == expected
        installer.job.pop('language')
        installer._status = initial
        installer.changed.emit()
        assert not window.close(), 'Closing during installation must be blocked'
        retry = find('retryInstallationButton')
        assert not retry.isVisible()
        delete_package = find('deleteInstallerPackage')
        reveal_package = find('revealInstallerPackage')
        assert not delete_package.isVisible() and not reveal_package.isVisible()

        def wait_for(*states):
            for _ in range(500):
                QTest.qWait(20)
                if installer.status['state'] in states:
                    return
            raise AssertionError(installer.status)

        def click(item):
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                             item.mapToScene(item.boundingRect().center()).toPoint())

        assert not ready.exists() and installer._window_rendered
        installer.begin()
        assert installer.status['state'] == 'preparing' and not ready.exists()
        wait_for('waiting', 'error')
        assert installer.status['state'] == 'waiting' and ready.exists(), installer.status
        assert installer.process.state() == QProcess.Running and lock.is_dir()
        commit.write_text('{}')
        child.stdin.close()
        child.wait(timeout=5)
        if auto_launch and not bad_hash:
            with patch('app.update.QProcess') as process, patch('app.update.QGuiApplication.instance') as application:
                process.NormalExit = QProcess.NormalExit
                process.return_value.startDetached.return_value = not launch_fails_first
                wait_for('complete', 'error')
                assert installer.status['state'] == 'complete', installer.status
                assert delete_package.property('checked') is True
                for _ in range(100):
                    QTest.qWait(20)
                    if process.return_value.startDetached.called:
                        break
                process.return_value.startDetached.assert_called_once()
                if launch_fails_first:
                    assert 'launchError' in installer.status
                    application.return_value.quit.assert_not_called()
                    assert archive.is_file()
                    finish = find('finishInstallationButton')
                    assert finish.isVisible() and finish.property('text') == '打开 Umeko'
                    process.return_value.startDetached.return_value = True
                    click(finish)
                    application.return_value.quit.assert_called_once()
                else:
                    application.return_value.quit.assert_called_once()
                assert archive.exists() == (not delete_archive)
            assert lock.is_dir()
            installer.cleanupOnQuit()
            assert not lock.exists()
            assert not warnings, warnings
            assert window.close()
            import shiboken6
            shiboken6.delete(engine)
            return

        if blocked:
            wait_for('blocked', 'error')
            assert installer.status['state'] == 'blocked', installer.status
            assert retry.isVisible() and find('finishInstallationButton').isVisible()
            if os.name == 'nt':
                stop = find('stopBlockersButton')
                assert stop.isVisible() and stop.property('text') == '停止这些程序'
            assert executable.read_bytes() == b'old app'
            held.unlink()
            QTest.qWait(50)
            click(retry)
        wait_for('complete', 'error')
        assert installer.status['state'] == ('error' if bad_hash else 'complete'), installer.status
        if bad_hash:
            assert installer.status['message'] == '安装包已改变，SHA-256 校验失败'
            assert window.property('statusText') == installer.status['message']
            installer.job['language'] = 'en'
            installer.changed.emit()
            message = window.property('statusText')
            assert message == 'The installation package has changed. SHA-256 verification failed.', message
            assert not any('\u3400' <= char <= '\u9fff' for char in message), message
            installer.job.pop('language')
            installer.changed.emit()
        assert not retry.isVisible()
        expected_icon = 'yanami-installer-error.png' if bad_hash else 'yanami-installer.png'
        assert find('installerMascot').property('source').toString().endswith(expected_icon)
        assert Path(str(job_file)+'.ready').is_file()
        assert executable.read_bytes() == (b'old app' if bad_hash else b'new app')
        QTest.qWait(100)
        assert delete_package.isVisible() == (not bad_hash)
        assert reveal_package.isVisible() == (not bad_hash)
        out = ROOT / 'artifacts/screenshots'; out.mkdir(parents=True, exist_ok=True)
        shot_name = 'installer-error.png' if bad_hash else 'installer-complete.png'
        assert window.grabWindow().save(str(out / shot_name))
        if not bad_hash:
            assert (base / 'job.json.result').is_file()
            assert delete_package.property('checked') is True and archive.is_file()
            finish = find('finishInstallationButton')
            assert finish.property('text') == '打开 Umeko'

            with patch('app.update.reveal_file', return_value=True) as reveal:
                click(reveal_package)
                reveal.assert_called_once_with(archive.resolve())
            assert archive.is_file()
            if not delete_archive:
                click(delete_package)
                assert not delete_package.property('checked')

            if exit_action == 'close':
                with patch('app.update.QProcess') as process:
                    assert window.close(), 'The completed installer should close'
                    process.assert_not_called()
            elif exit_action == 'quit':
                app.aboutToQuit.connect(installer.cleanupOnQuit)
                QTimer.singleShot(0, app.quit)
                assert app.exec() == 0
                app.aboutToQuit.disconnect(installer.cleanupOnQuit)
            elif sys.platform == 'linux':
                # Finish launches the actual installed executable and exits the helper.
                launched = base / 'launched'
                executable.write_text('#!/bin/sh\nprintf launched > ' + str(launched) + '\n')
                executable.chmod(0o755)
                with patch('app.update.QGuiApplication.instance') as application:
                    click(finish)
                    application.return_value.quit.assert_called_once()
                for _ in range(100):
                    QTest.qWait(10)
                    if launched.exists(): break
                assert launched.read_text() == 'launched'
            else:
                with patch('app.update.QProcess') as process, patch('app.update.QGuiApplication.instance') as application:
                    process.return_value.startDetached.return_value = True
                    click(finish)
                    process.return_value.startDetached.assert_called_once()
                    application.return_value.quit.assert_called_once()
            assert archive.exists() == (not delete_archive)
        if exit_action != 'quit':
            installer.cleanupOnQuit()
        assert not lock.exists()
        assert not warnings, warnings
        assert window.close()
        import shiboken6
        shiboken6.delete(engine)

def check_startup(mode):
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp)
        target = base / 'installed'
        target.mkdir()
        job = base / 'job.json'
        data = dict(parentPid=os.getpid(), installDir=str(target))
        if mode == 'migration':
            data.update(operation='data-migration', anchor=str(base.resolve()))
        job.write_text(json.dumps(data))
        if mode == 'locked':
            (base / '.installed.update-lock').mkdir()
        program = '''
import runpy, sys
from PySide6.QtCore import QProcess
from PySide6.QtQml import QQmlApplicationEngine
from app.update import UpdateInstaller
class Engine(QQmlApplicationEngine):
    def load(self, url):
        installer = self.rootContext().contextProperty("installer")
        if mode != "migration":
            assert installer.process.state() != QProcess.NotRunning
        if mode == "early":
            assert installer.process.waitForReadyRead(5000)
            assert installer.status["state"] == "waiting"
            assert not installer._ready_sent
        super().load(url)
        if mode in ("migration", "normal", "early"):
            window = self.rootObjects()[0]
            assert window.isVisible() and not window.close()
            window.visibleChanged.connect(lambda visible: closed.append(window.property("state")) if not visible else None)
        if mode == "crash":
            installer.process.waitForFinished(5000)
            assert installer.closing
import PySide6.QtQml
PySide6.QtQml.QQmlApplicationEngine = Engine
mode = sys.argv.pop()
closed = []
if mode == "crash":
    begin = UpdateInstaller.begin
    def crash(self):
        self.root = self.job_file.parent
        (self.root / 'runtime').mkdir()
        (self.root / 'runtime/update-engine.mjs').write_text('process.exit(1)')
        begin(self)
    UpdateInstaller.begin = crash
try:
    runpy.run_path("main.py", run_name="__main__")
except SystemExit:
    if mode in ("migration", "normal", "early"):
        expected = "cancelled" if mode == "migration" else "error"
        assert closed == [expected], closed
    raise
'''
        ready = Path(str(job)+'.ready')
        failed = Path(str(job)+'.failed')
        started = time.monotonic()
        with subprocess.Popen([sys.executable, '-c', program, '--install-update', str(job), mode],
                              cwd=ROOT, env=dict(os.environ, UMEKO_DATA_DIR=str(base)),
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as child:
            try:
                if mode in ('early', 'normal', 'migration'):
                    while not ready.exists() and child.poll() is None and time.monotonic()-started < 5:
                        QTest.qWait(5)
                    assert ready.is_file() and not failed.exists()
                    print(mode, 'launch to ready (ms)', round((time.monotonic()-started)*1000))
                    updater = AppUpdater(app)
                    updater.job_file = job
                    updater.timer = QTimer(updater)
                    updater._installer = child
                    lock = base / '.installed.update-lock'
                    if mode == 'migration':
                        from app.data_location import migration_lock_path
                        lock = migration_lock_path(base.resolve())
                        assert lock.is_file()
                    else:
                        assert lock.is_dir()
                    cancelled = time.monotonic()
                    updater._abort_handoff('cancel')
                    assert updater._installer is None
                    while child.poll() is None and time.monotonic()-cancelled < 2:
                        QTest.qWait(10)
                    assert child.poll() == 0 and not lock.exists()
                    print(mode, 'cancel to exit (ms)', round((time.monotonic()-cancelled)*1000))
                else:
                    code = child.wait(timeout=6)
                    assert code == 1 if mode == 'crash' else code in (0, 1)
                if mode in ('locked', 'crash'):
                    message = json.loads(failed.read_text())['message']
                    assert message and not ready.exists()
                    if mode == 'locked':
                        assert '正在使用安装目录' in message, message
            finally:
                if child.poll() is None:
                    child.kill()

for mode in ('migration', 'normal', 'early', 'locked', 'crash'):
    check_startup(mode)

run_case(False)
run_case(False, auto_launch=True)
run_case(False, auto_launch=True, launch_fails_first=True)
run_case(False, exit_action='close')
run_case(False, exit_action='close', delete_archive=False)
run_case(True)
run_case(False, blocked=True, delete_archive=False)
run_case(False, exit_action='quit')
print('INSTALLER_UI_OK: worker handshake, ZIP installation, auto-relaunch, fallback open, reveal, default delete cleanup on launch, close and app quit, SHA failure and folder lock retry')
