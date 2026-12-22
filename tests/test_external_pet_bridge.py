"""Real socket, launch, shutdown and Job containment tests."""
import json
import sys

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer
import pytest

from app.desktop_plugins import DesktopPlugins
from app.external_pet_bridge import DedicatedJob
from tests.test_desktop_plugins import Host

CLIENT = r"""
import json, os, subprocess, sys
from pathlib import Path
from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtNetwork import QLocalSocket

app = QCoreApplication([])
env = os.environ
mode = env['CLIENT_MODE']
s = QLocalSocket()
s.connectToServer(env['UMEKO_EXTERNAL_PET_PIPE'])
assert s.waitForConnected(3000)
seq = 0
def send(kind, **fields):
    global seq
    seq += 1
    fields.update(type=kind, seq=seq, session=env['UMEKO_EXTERNAL_PET_SESSION'])
    s.write((json.dumps(fields)+'\n').encode())
    s.flush()

token = env['UMEKO_EXTERNAL_PET_TOKEN']
assert token not in sys.argv
send('hello', token='wrong' if mode=='bad' else token, protocol=1, pid=os.getpid())
def read():
    while s.canReadLine():
        msg=json.loads(bytes(s.readLine()))
        with open('received','a') as f:
            print(json.dumps(msg),file=f)
        if msg['type']=='go' and mode!='timeout':
            if mode=='force':
                child = subprocess.Popen([sys.executable, '-c', 'import time;time.sleep(30)'],
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                Path('pid').write_text(str(child.pid))
            send('ready', geometry=dict(frame=dict(x=-800,y=12,w=420,h=600), headTop=40), capabilities={})
        if msg['type']=='snapshot' and msg.get('state')=='working':
            s.disconnectFromServer()
            app.quit()
        if msg['type']=='shutdown' and mode!='force':
            app.quit()
s.readyRead.connect(read)
read()
QTimer.singleShot(10000, app.quit)
app.exec()
"""


@pytest.fixture
def launch(tmp_path, monkeypatch):
    app = QCoreApplication.instance() or QCoreApplication([])
    manager = DesktopPlugins(Host(tmp_path))
    manager.reminders.start()
    pet = manager.pet
    bridge = pet.external_bridge
    (tmp_path / 'run_pet.py').write_text(CLIENT, encoding='utf8')
    monkeypatch.setenv('UMEKO_EXTERNAL_PET_PYTHON', sys.executable)
    monkeypatch.setenv('UMEKO_EXTERNAL_PET_ROOT', str(tmp_path))
    monkeypatch.setenv('UMEKO_EXTERNAL_PET_ENABLED', '1')
    monkeypatch.setattr(pet, 'register_external_voice_pack', lambda root: None)

    def start(mode):
        monkeypatch.setenv('CLIENT_MODE', mode)
        bridge.start()
        assert bridge.process, bridge.last_error
        return bridge, bridge.process

    yield start
    manager.close()


def wait_for(bridge, signal):
    loop = QEventLoop()
    timer = QTimer(singleShot=True)
    timer.timeout.connect(loop.quit)
    signal.connect(loop.quit)
    timer.start(5000)
    loop.exec()
    assert timer.isActive(), bridge.last_error


def received(tmp_path):
    return [json.loads(line) for line in (tmp_path / 'received').read_text().splitlines()]


def test_handshake_delta_disconnect(launch, tmp_path):
    b, proc = launch('normal')
    wait_for(b, b.pet.externalActiveChanged)
    assert b.pet.externalActive and b.pet.externalAnchor['x'] == -800
    b.refresh()
    b.pet.motion.state = 'working'
    b.refresh()
    b.refresh()
    wait_for(b, b.pet.externalActiveChanged)
    assert not b.pet.externalActive and b.last_error == 'disconnected'
    assert proc.wait(1) is not None
    messages = received(tmp_path)
    assert messages[0]['type'] == 'go' and messages[0]['snapshot']['state'] == 'auto'
    assert [m['state'] for m in messages[1:] if 'state' in m] == ['working']


@pytest.mark.parametrize('mode', ['bad', 'timeout', 'bind_failure'])
def test_fail_closed(launch, tmp_path, mode, monkeypatch):
    if mode == 'bind_failure':
        if sys.platform != 'win32':
            pytest.skip('Windows containment')
        monkeypatch.setattr(DedicatedJob, 'assign_pid', lambda *a: False)
    b, proc = launch(mode)
    if mode == 'timeout':
        b.timeout.start(500)
        wait_for(b, b.timeout.timeout)
    else:
        wait_for(b, b.server.newConnection)
        if b.process:
            wait_for(b, b.socket.disconnected)
        assert not (tmp_path / 'received').exists()
    assert b.last_error and not b.pet.externalActive
    assert proc.wait(1) is not None


@pytest.mark.parametrize('mode', ['normal', 'force'])
def test_shutdown(launch, tmp_path, mode):
    if mode == 'force' and sys.platform != 'win32':
        pytest.skip('Windows containment')
    b, proc = launch(mode)
    wait_for(b, b.pet.externalActiveChanged)
    b.pet.close()
    assert received(tmp_path)[-1]['type'] == 'shutdown'
    assert proc.wait(1) is not None and not b.pet.externalActive
    if mode == 'force':
        from app.windows_job import open_process, close_handle, api, dword, handle
        child = open_process(0x100000, False, int((tmp_path / 'pid').read_text()))
        if child:
            try:
                assert api('WaitForSingleObject', dword, handle, dword)(child, 1000) == 0
            finally:
                close_handle(child)
