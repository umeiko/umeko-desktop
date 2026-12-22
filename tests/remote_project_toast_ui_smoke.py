"""Actual Main.qml toast when switching away from a remote project that is still connecting.

Fake executor and connection state only; no SSH, no remote server.
"""
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT))
temporary = tempfile.TemporaryDirectory(prefix='umeko-remote-toast-'); base = Path(temporary.name)
os.environ.update(UMEKO_DATA_DIR=str(base / 'profile'), PI_CODING_AGENT_DIR=str(base / 'agent'), UMEKO_LANGUAGE='zh',
                  QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software')
from PySide6.QtTest import QTest
from app.storage import Store
from main import create_application

local = base / 'work' / 'local-app'; local.mkdir(parents=True)
mirror = base / 'profile' / 'remote-workspaces' / 'devbox' / 'app-1234abcd'; mirror.mkdir(parents=True)
store = Store()
store.data['remoteEnvironments'] = [{'name': 'devbox', 'host': 'dev-linux', 'platform': 'linux'}]
store.data['projects'] = [
    {'id': 'local1', 'name': 'local-app', 'path': str(local.resolve())},
    {'id': 'remote1', 'name': 'dev-linux:/srv/app', 'path': str(mirror.resolve()),
     'environment': 'devbox', 'remotePath': '/srv/app', 'remoteHost': 'dev-linux', 'remotePlatform': 'linux'},
]
store.save()

app, engine, backend = create_application(); window = engine.rootObjects()[0]
warnings = []; engine.warnings.connect(lambda values: warnings.extend(v.toString() for v in values))
CONNECTING = '正在连接服务器：dev-linux'


class GateExecutor:
    """Holds every workspace.stat until released, like a first connection that is still uploading."""
    def __init__(self):
        self.gate = threading.Event()

    def execute(self, session, operation, args):
        self.gate.wait(10)
        return {'ok': True, 'exists': True, 'isDirectory': True}


def wait(predicate, message):
    until = time.monotonic() + 10
    while time.monotonic() < until:
        QTest.qWait(20)
        if predicate(): return
    raise AssertionError(message + '\n' + '\n'.join(warnings))


def notification():
    return window.property('notification')


# The store assigns its own project ids on load; find them by folder.
ids = {Path(p['path']).name: p['id'] for p in backend.store.data['projects']}
LOCAL, REMOTE = ids['local-app'], ids['app-1234abcd']
assert backend.store.data['projects'][[p['id'] for p in backend.store.data['projects']].index(REMOTE)].get('remotePath') == '/srv/app'
executor = GateExecutor()
backend._workspace_executor = executor
rows = patch.object(backend._remote_environments, 'rows', lambda: [{'name': 'devbox', 'state': 'connecting'}])
rows.start()
try:
    # 1. The connecting status is cleared as soon as a local project is opened.
    assert backend.openProject(LOCAL)
    assert backend.openProject(REMOTE)
    wait(lambda: notification() == CONNECTING, 'connecting status did not appear')
    assert backend.openProject(LOCAL)
    app.processEvents()
    assert notification() == '', f'connecting status stayed after switching to a local project: {notification()!r}'

    # 2. A message that replaced the status (copy) stays when the project changes.
    assert backend.openProject(REMOTE)
    wait(lambda: notification() == CONNECTING, 'connecting status did not appear the second time')
    backend.copy('dev-linux:/srv/app')
    assert notification() == '已复制到剪贴板'
    assert backend.openProject(LOCAL)
    app.processEvents()
    assert notification() == '已复制到剪贴板', f'switching projects replaced another message: {notification()!r}'

    assert not [w for w in warnings if 'Main.qml' in w], warnings
    print('REMOTE_PROJECT_TOAST_UI_OK: switching to a local project clears the connecting status at once and keeps other messages')
finally:
    rows.stop()
    executor.gate.set()
    backend.close()
    import shiboken6
    shiboken6.delete(engine); app.processEvents(); temporary.cleanup()
