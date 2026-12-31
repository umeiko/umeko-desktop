"""Assistive press on the real sidebar rows of the actual application window.

Discovery starts one hidden child process that loads ``Main.qml`` through
``create_application()`` with a temporary profile and agent directory. Tray,
notifications, model execution and outgoing network are stubbed. Rows are
pressed only through Qt's accessibility action interface, as Windows UI
Automation ``Invoke`` does; no mouse or keyboard input is injected.
"""
from __future__ import annotations
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
CURRENT, TARGET = 'fixture-current', 'fixture-target'


def remove_tree(path):
    for attempt in range(20):
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except OSError as error:
            # Windows may briefly report a closing child's files as a non-empty directory.
            if getattr(error, 'winerror', None) != 145 or attempt == 19: raise
            time.sleep(0.25)


def seed(base):
    from app.storage import Store
    for name in ('profile', 'agent', 'workspace', 'home', 'local'):
        (base / name).mkdir()
    store = Store(base / 'profile')
    store.data.update(workspace=str(base / 'workspace'))
    store.data['agent'].update(agentDir=str(base / 'agent'))
    store.save()
    sessions_dir = store.directory / 'pi' / 'sessions'
    sessions_dir.mkdir(parents=True, exist_ok=True)
    sessions = []
    for identifier, title in ((CURRENT, 'Current fixture session'), (TARGET, 'Target fixture session')):
        transcript = sessions_dir / (identifier + '.jsonl')
        transcript.write_text('\n'.join(json.dumps(row) for row in [
            {'type': 'session', 'id': identifier, 'cwd': str(base / 'workspace')},
            {'type': 'message', 'id': identifier + '-u', 'message': {'role': 'user', 'content': [{'type': 'text', 'text': title}]}},
            {'type': 'message', 'id': identifier + '-a', 'parentId': identifier + '-u',
             'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': 'Done.'}]}},
        ]) + '\n', encoding='utf-8')
        # No workspace: the sidebar lists these under its "ungrouped" label row.
        sessions.append({'id': identifier, 'title': title, 'file': str(transcript), 'backend': 'pi'})
    store.save_sessions(sessions)


def run_probe():
    from PySide6.QtCore import QObject, Signal, Slot
    from PySide6.QtGui import QAccessible, QAccessibleActionInterface
    from PySide6.QtTest import QTest
    import shiboken6

    class QuietTray(QObject):
        quitRequested = Signal()
        notificationRequested = Signal(str)
        remindersRequested = Signal()
        def __init__(self, window, icon, parent):
            super().__init__(parent); self.tray = None
        def set_language(self, language): pass
        def restore(self): pass

    class QuietNotifications(QObject):
        activated = Signal(str)
        reminderActivated = Signal(str)
        def __init__(self, window, tray, root, parent): super().__init__(parent)
        def reminders_due(self, items): pass
        @Slot(str, str, bool, bool)
        def task_finished(self, *args): pass

    def no_model_execution(*args, **kwargs):
        raise AssertionError('No model execution is permitted')

    base = Path(os.environ['UMEKO_DATA_DIR']).parent
    seed(base)
    patches = ExitStack()
    engine = backend = None
    try:
        patches.enter_context(patch('app.tray.TrayController', QuietTray))
        patches.enter_context(patch('app.notifications.TaskNotifications', QuietNotifications))
        patches.enter_context(patch('app.controller.Controller.loadNativeIndex', lambda self: None))
        patches.enter_context(patch('app.controller.Controller.send', no_model_execution))
        patches.enter_context(patch.object(socket.socket, 'connect', side_effect=AssertionError('No outgoing network is permitted')))
        from main import create_application
        app, engine, backend = create_application()
        app.setQuitOnLastWindowClosed(False)
        window = engine.rootObjects()[0]
        warnings = []
        engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))

        def wait_for(predicate, message, seconds=20):
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                QTest.qWait(10)
                if predicate(): return
            raise AssertionError(message() if callable(message) else message)

        def find(name):
            stack = [window.contentItem()]
            while stack:
                item = stack.pop()
                if item.objectName() == name and item.isVisible(): return item
                stack.extend(item.childItems())
            return None

        def press(item):
            interface = QAccessible.queryAccessibleInterface(item)
            assert interface is not None, 'No accessible interface for ' + item.objectName()
            actions = interface.actionInterface()
            assert actions is not None, 'No accessible actions for ' + item.objectName()
            name = QAccessibleActionInterface.pressAction()
            assert name in actions.actionNames(), item.objectName() + ' does not expose ' + name
            actions.doAction(name)

        QAccessible.setActive(True)
        backend.openSession(CURRENT)
        wait_for(lambda: backend.activeSession == CURRENT and not window.property('pendingSidebarId'),
                 lambda: 'Fixture session did not open: ' + repr(backend.activeSession))
        wait_for(lambda: find('sidebarRow_ungrouped') and find('sidebarRow_' + TARGET),
                 lambda: 'Sidebar rows missing\n' + '\n'.join(warnings))
        label = find('sidebarRow_ungrouped')

        # The section label is not selectable; pressing it must keep the session.
        press(label)
        QTest.qWait(300)
        assert backend.activeSession == CURRENT, 'Label press changed the session to ' + repr(backend.activeSession)
        assert not window.property('pendingSidebarId'), 'Label press queued ' + repr(window.property('pendingSidebarId'))

        # Selection is asynchronous: background prepare, ready, then a queued commit.
        # Background timestamp resolution may have reordered the ungrouped
        # sessions and recycled their delegates during the label check.
        target = find('sidebarRow_' + TARGET)
        assert target is not None
        press(target)
        wait_for(lambda: backend.activeSession == TARGET,
                 lambda: 'Accessible press did not switch to the target session; active session is '
                 + repr(backend.activeSession) + ', pending ' + repr(window.property('pendingSidebarId')))
        wait_for(lambda: not window.property('pendingSidebarId'), 'Target selection stayed pending')
        assert warnings == [], '\n'.join(warnings)
        print('SIDEBAR_ACCESSIBLE_PRESS_OK: label kept ' + CURRENT + ', target opened ' + TARGET)
    finally:
        if backend is not None: backend.close()
        if engine is not None: shiboken6.delete(engine)
        patches.close()


class SidebarAccessibleActivationTests(unittest.TestCase):
    def test_accessible_press_on_real_sidebar_rows(self):
        base = Path(tempfile.mkdtemp(prefix='umeko-sidebar-a11y-')).resolve()
        try:
            home = str(base / 'home')
            env = dict(os.environ, PYTHONUTF8='1', QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software',
                       PI_OFFLINE='1', UMEKO_LANGUAGE='en',
                       UMEKO_DATA_DIR=str(base / 'profile'), PI_CODING_AGENT_DIR=str(base / 'agent'),
                       HOME=home, USERPROFILE=home, LOCALAPPDATA=str(base / 'local'))
            result = subprocess.run([sys.executable, '-X', 'faulthandler', str(Path(__file__).resolve()), '--probe'],
                cwd=ROOT, env=env, capture_output=True, text=True, encoding='utf-8', timeout=120,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('SIDEBAR_ACCESSIBLE_PRESS_OK', result.stdout)
        finally:
            remove_tree(base)


if __name__ == '__main__':
    if sys.argv[1:] == ['--probe']:
        sys.path.insert(0, str(ROOT))
        run_probe()
    else:
        unittest.main()
