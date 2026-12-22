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

    start.bridge = bridge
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


def test_hidden_start_then_show(launch, monkeypatch):
    bridge = launch.bridge
    pet = bridge.pet
    monkeypatch.setenv('CLIENT_MODE', 'normal')
    pet.stop()
    pet.configure({'visible': False})
    with monkeypatch.context() as guard:
        guard.setattr('app.external_pet_bridge.subprocess.Popen',
                      lambda *a, **kw: pytest.fail('hidden pet launched a subprocess'))
        pet.start()
    assert bridge.phase == 'closed' and bridge.process is None
    bridge._fail('prior failure')
    pet.configure({'visible': True})
    wait_for(bridge, pet.externalActiveChanged)
    assert bridge.phase == 'active' and pet.last_error == ''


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


def test_ui_preferences_volume_and_preview(tmp_path, monkeypatch):
    app = QCoreApplication.instance() or QCoreApplication([])
    manager = DesktopPlugins(Host(tmp_path))
    manager.reminders.start()
    pet = manager.pet
    try:
        pet.start()
        bridge = pet.external_bridge
        method = 'configureExternalCompanion'
        assert not manager.call_for('desktop-pet', method, '{}', agent=True)
        for bad in ({'python': 'x'}, {'root': 'x'}, {'width': True}, {'enabled': 1},
                    {'soulExpressionEnabled': 'false'}):
            with pytest.raises(ValueError):
                pet.handle(method, bad)
        prefs = dict(root=str(tmp_path), python=sys.executable, profile='lively',
                     autoMask=True, outfit='fixture', timeofday='evening')
        bridge.path.parent.mkdir(parents=True, exist_ok=True)
        bridge.path.write_text(json.dumps(prefs), encoding='utf8')
        size = pet.config['size']
        for value, expected in ((23, 240), (900, 760)):
            ext = pet.handle(method, {'width': value, 'soulExpressionEnabled': False})['externalCompanion']
            assert ext['width'] == expected and pet.config['size'] == size
            assert 'python' not in ext and 'root' not in ext
            assert not pet.external_snapshot()['soulExpressionEnabled']
        pet.handle(method, {'soulExpressionEnabled': True})
        assert pet.external_snapshot()['soulExpressionEnabled']
        assert json.loads(bridge.path.read_text()) == dict(prefs, width=760, soulExpressionEnabled=True)
        pet.configure({'visible': False})
        pet.handle(method, {'enabled': True})
        assert bridge.phase == 'closed' and not bridge.last_error
        reason = f"{tmp_path}/root/python/external-companion.json"
        def fail_launcher(cfg):
            raise OSError(reason)
        monkeypatch.setattr(bridge, '_launcher', fail_launcher)
        pet.configure({'visible': True})
        assert bridge.phase == 'closed' and bridge.last_error and not pet.externalActive
        assert reason in bridge.last_error
        status = pet.status()
        assert status['state']['error'] == '连接异常，已回退内置形象'
        for error in (status['externalCompanion']['lastError'], status['state']['error']):
            assert all(token not in error for token in (str(tmp_path), 'root', 'python', 'external-companion.json'))
        for kind in ('local_pref', 'configure'):
            bridge._action(dict(kind=kind, patch=[]))
            bridge._action(dict(kind=kind))
        pet.handle(method, {'enabled': False})
        assert not bridge.status()['enabled'] and not pet.last_error
        saved = []
        monkeypatch.setattr(pet.b, 'saveDesktopSettings', saved.append, raising=False)
        for pct in (True, -1, 101, 30):
            bridge._action(dict(kind='set_volume', volume=pct))
        assert list(map(json.loads, saved)) == [{'soundVolume': 30}]
        pet.configure(dict(visible=True, speechSoundEnabled=True, speechVoiceMode='follow_pack'))
        pet._set_external_active(True)
        pet._external_voice_pack = object()
        monkeypatch.setattr(pet, 'active_voice_pack', lambda: None)
        events = []
        monkeypatch.setattr(pet, 'play_event', lambda name, **kw: events.append(name))
        pet.handle('previewSpeech', {})
        assert events == ['boot']
    finally:
        manager.close()
