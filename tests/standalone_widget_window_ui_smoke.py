"""Native shell + real Widget worker, disposable data directory, no provider use."""
from __future__ import annotations
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'plugin-runtime')]
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
os.environ.setdefault('QT_QUICK_CONTROLS_STYLE', 'Basic')
# Windows can keep compiled qmlcache files locked past engine teardown.
# Disable disk cache only for this disposable-profile QA process.
os.environ.setdefault('QML_DISABLE_DISK_CACHE', '1')

from PySide6.QtCore import QCoreApplication, QEvent, QMetaObject, QProcess, Qt
from PySide6.QtGui import QGuiApplication, QKeyEvent
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest
from app.storage import Store
from main import create_application
from app.voice_input import VoiceHotkeyFilter
from unittest.mock import patch


def wait_until(predicate):
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        QTest.qWait(15)
        time.sleep(.003)
    raise AssertionError('Standalone Widget smoke operation did not complete')


def window_named(name):
    return next((w for w in QGuiApplication.topLevelWindows()
                 if w.objectName() == name and w.isVisible()), None)


def child_named(parent, name):
    stack = [parent.contentItem()]
    while stack:
        item = stack.pop()
        if item.objectName() == name:
            return item
        stack.extend(item.childItems())


def expect_hotkey_scope(app, main_window, foreign):
    class VoiceProbe:
        enabled = True
        active = False
        started = []
        stopped = 0

        def beginHold(self, target):
            self.started.append(target)
            self.active = True

        def endHold(self):
            self.stopped += 1
            self.active = False

    def send_key(target, event_type):
        native = (0x138, 0xA5) if sys.platform == 'win32' else (0, 0x3D) if sys.platform == 'darwin' else (108, 0xFFEA)
        QCoreApplication.sendEvent(target, QKeyEvent(event_type, Qt.Key_Alt,
                                   Qt.NoModifier, *native, 0))

    voice = VoiceProbe()
    hotkey = VoiceHotkeyFilter(app, main_window, voice)
    child = QQuickItem(foreign.contentItem())
    try:
        with patch('app.voice_input._windows_right_alt_down', return_value=True):
            foreign.requestActivate()
            wait_until(lambda: app.focusWindow() is foreign)
            send_key(foreign, QEvent.KeyPress)
            send_key(child, QEvent.KeyPress)
            assert not voice.started, 'Foreign window and child must not start voice chat'
            main_window.requestActivate()
            wait_until(lambda: app.focusWindow() is main_window)
            send_key(main_window, QEvent.KeyPress)
            assert voice.started and voice.active
            send_key(main_window, QEvent.KeyRelease)
            assert not voice.active and voice.stopped == 1
            send_key(main_window, QEvent.KeyPress)
            assert voice.active
            foreign.requestActivate()
            wait_until(lambda: app.focusWindow() is foreign)
            assert not voice.active and voice.stopped == 2, 'Changing focus must release an active hold'
    finally:
        main_window.removeEventFilter(hotkey)
        hotkey.deleteLater()


def main():
    with tempfile.TemporaryDirectory(prefix='standalone-widget-window-') as d:
        base = Path(d).resolve()
        for name in ('profile', 'pi', 'workspace', 'home'):
            (base / name).mkdir()
        os.environ.update(UMEKO_DATA_DIR=str(base / 'profile'), PI_CODING_AGENT_DIR=str(base / 'pi'),
                          HOME=str(base / 'home'), USERPROFILE=str(base / 'home'))
        store = Store(base / 'profile')
        store.data['workspace'] = str(base / 'workspace')
        store.data['agent']['agentDir'] = str(base / 'pi')
        store.save()
        config = base / 'profile/desktop-plugins/settings.json'
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(json.dumps({'enabled': {key: False for key in (
            'desktop-pet', 'global-agents', 'scheduled-tasks', 'change-review', 'terminal')}}),
            encoding='utf-8')
        demo = ROOT / 'plugin-runtime/examples/standalone-window'
        archive = base / 'demo.zip'
        with ZipFile(archive, 'w') as out:
            for file in demo.rglob('*'):
                if file.is_file():
                    out.write(file, file.relative_to(demo))
        app, engine, backend = create_application()
        app.setQuitOnLastWindowClosed(False)
        manager = backend.desktopPlugins
        main_window = engine.rootObjects()[0]
        identifier = 'standalone-window-demo'
        def launcher():
            item = child_named(main_window, 'standaloneWindowDemoOpen')
            return item if item and item.isEnabled() else None
        try:
            manager.importZip(archive.as_uri())
            wait_until(lambda: identifier in manager.entries)
            assert not manager.openPage(identifier)
            manager.setEnabled(identifier, True)
            assert manager.openPage(identifier)
            launch = wait_until(launcher)
            assert launch.isEnabled(), manager.page
            launch.clicked.emit()
            w = wait_until(lambda: window_named('standaloneWindowDemoView'))
            wait_until(lambda: w.property('message'))
            assert not w.property('boundToChat')
            expect_hotkey_scope(app, main_window, w)
            launch.clicked.emit()
            assert window_named('standaloneWindowDemoView') is w
            manager.closePage()
            assert w.isVisible()
            assert not manager.openStandaloneWindow(identifier, {})
            assert not manager.openStandaloneWindow('scheduled-tasks', {})
            # Simulate the app's actual session notification on a changed bound
            # WorkspaceRecord identity, then read again from the same Window.
            old = backend._view.key
            backend._view.key = 'identity-for-widget-smoke'
            try:
                manager.synchronize()
                assert w.isVisible()
                w.setProperty('message','')
                QMetaObject.invokeMethod(w, 'refresh')
                wait_until(lambda: w.property('message'))
                assert not w.property('boundToChat')
            finally:
                backend._view.key = old
                manager.synchronize()
            msg = {'event':'widget.event','arguments':{'topic':'demo.updated','data':{'message':'isolated push'}}}
            manager.host_event('scheduled-tasks', msg)
            assert w.property('lastUpdate') == ''
            manager.host_event(identifier, msg)
            assert w.property('lastUpdate') == 'isolated push'
            manager.setEnabled(identifier, False)
            assert not window_named('standaloneWindowDemoView')
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            manager.setEnabled(identifier, True)
            assert manager.openPage(identifier)
            wait_until(launcher).clicked.emit()
            w2 = wait_until(lambda: window_named('standaloneWindowDemoView'))
            w2.close()
            wait_until(lambda: not window_named('standaloneWindowDemoView'))
            child_named(main_window, 'standaloneWindowDemoOpen').clicked.emit()
            wait_until(lambda: window_named('standaloneWindowDemoView'))
            if len(sys.argv) > 1:
                view = window_named('standaloneWindowDemoView')
                wait_until(lambda: view.property('message'))
                assert view.grabWindow().save(sys.argv[1])
            assert manager.uninstall(identifier)
            assert not window_named('standaloneWindowDemoView')
            # Both immediate uninstall and an asynchronous retirement must
            # remove the installed package itself, not just its settings row.
            wait_until(lambda: identifier not in manager.entries)
            wait_until(lambda: not (base / 'profile/desktop-plugins/packages' / identifier).exists())
            print('Standalone demo: package, panel CTA, owner RPC, close/switch, push isolation, disable/reopen/uninstall passed.')
        finally:
            backend.close()
            wait_until(lambda: not any(
                p.state() != QProcess.NotRunning for p in manager.findChildren(QProcess)))
            for window in engine.rootObjects():
                window.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
            QTest.qWait(50)


if __name__ == '__main__':
    main()
