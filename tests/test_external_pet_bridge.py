"""Real socket, launch, shutdown and Job containment tests."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer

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


def _wait_for(bridge, signal):
    loop = QEventLoop()
    timer = QTimer(singleShot=True)
    timer.timeout.connect(loop.quit)
    signal.connect(loop.quit)
    timer.start(5000)
    loop.exec()
    if not timer.isActive():
        raise AssertionError(bridge.last_error or 'timed out waiting for signal')


def _received(tmp_path):
    return [json.loads(line) for line in (tmp_path / 'received').read_text(encoding='utf-8').splitlines()]


class ExternalPetBridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def _setup_bridge(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        tmp_path = Path(td.name)
        manager = DesktopPlugins(Host(tmp_path))
        self.addCleanup(manager.close)
        manager.reminders.start()
        pet = manager.pet
        bridge = pet.external_bridge
        (tmp_path / 'run_pet.py').write_text(CLIENT, encoding='utf-8')
        env_patch = patch.dict(os.environ, {
            'UMEKO_EXTERNAL_PET_PYTHON': sys.executable,
            'UMEKO_EXTERNAL_PET_ROOT': str(tmp_path),
            'UMEKO_EXTERNAL_PET_ENABLED': '1',
        })
        env_patch.start()
        self.addCleanup(env_patch.stop)
        pack_patch = patch.object(pet, 'register_external_voice_pack', lambda root: None)
        pack_patch.start()
        self.addCleanup(pack_patch.stop)
        return tmp_path, manager, pet, bridge

    def _launch(self, bridge, mode):
        env_patch = patch.dict(os.environ, {'CLIENT_MODE': mode})
        env_patch.start()
        self.addCleanup(env_patch.stop)
        bridge.start()
        self.assertIsNotNone(bridge.process, bridge.last_error)
        return bridge, bridge.process

    def test_hidden_start_then_show(self):
        _, _, pet, bridge = self._setup_bridge()
        with patch.dict(os.environ, {'CLIENT_MODE': 'normal'}):
            pet.stop()
            pet.configure({'visible': False})
            def forbid_spawn(*_a, **_kw):
                self.fail('hidden pet launched a subprocess')
            with patch('app.external_pet_bridge.subprocess.Popen', forbid_spawn):
                pet.start()
            self.assertEqual(bridge.phase, 'closed')
            self.assertIsNone(bridge.process)
            bridge._fail('prior failure')
            pet.configure({'visible': True})
            _wait_for(bridge, pet.externalActiveChanged)
            self.assertEqual(bridge.phase, 'active')
            self.assertEqual(pet.last_error, '')

    def test_handshake_delta_disconnect(self):
        tmp_path, _, _, bridge = self._setup_bridge()
        b, proc = self._launch(bridge, 'normal')
        _wait_for(b, b.pet.externalActiveChanged)
        self.assertTrue(b.pet.externalActive)
        self.assertEqual(b.pet.externalAnchor['x'], -800)
        b.refresh()
        b.pet.motion.state = 'working'
        b.refresh()
        b.refresh()
        _wait_for(b, b.pet.externalActiveChanged)
        self.assertFalse(b.pet.externalActive)
        self.assertEqual(b.last_error, 'disconnected')
        self.assertIsNotNone(proc.wait(1))
        messages = _received(tmp_path)
        self.assertEqual(messages[0]['type'], 'go')
        self.assertEqual(messages[0]['snapshot']['state'], 'auto')
        self.assertEqual([m['state'] for m in messages[1:] if 'state' in m], ['working'])

    def _run_fail_closed(self, mode):
        if mode == 'bind_failure' and sys.platform != 'win32':
            self.skipTest('Windows containment')
        tmp_path, _, _, bridge = self._setup_bridge()
        ctx = patch.object(DedicatedJob, 'assign_pid', lambda *a: False) if mode == 'bind_failure' else patch.dict(os.environ, {})
        with ctx:
            b, proc = self._launch(bridge, mode)
            if mode == 'timeout':
                b.timeout.start(500)
                _wait_for(b, b.timeout.timeout)
            else:
                _wait_for(b, b.server.newConnection)
                if b.process:
                    _wait_for(b, b.socket.disconnected)
                self.assertFalse((tmp_path / 'received').exists())
            self.assertTrue(bool(b.last_error))
            self.assertFalse(b.pet.externalActive)
            self.assertIsNotNone(proc.wait(1))

    def test_fail_closed_bad(self):
        self._run_fail_closed('bad')

    def test_fail_closed_timeout(self):
        self._run_fail_closed('timeout')

    def test_fail_closed_bind_failure(self):
        self._run_fail_closed('bind_failure')

    def _run_shutdown(self, mode):
        if mode == 'force' and sys.platform != 'win32':
            self.skipTest('Windows containment')
        tmp_path, _, _, bridge = self._setup_bridge()
        b, proc = self._launch(bridge, mode)
        _wait_for(b, b.pet.externalActiveChanged)
        b.pet.close()
        self.assertEqual(_received(tmp_path)[-1]['type'], 'shutdown')
        self.assertIsNotNone(proc.wait(1))
        self.assertFalse(b.pet.externalActive)
        if mode == 'force':
            from app.windows_job import open_process, close_handle, api, dword, handle
            child = open_process(0x100000, False, int((tmp_path / 'pid').read_text(encoding='utf-8')))
            if child:
                try:
                    self.assertEqual(api('WaitForSingleObject', dword, handle, dword)(child, 1000), 0)
                finally:
                    close_handle(child)

    def test_shutdown_normal(self):
        self._run_shutdown('normal')

    def test_shutdown_force(self):
        self._run_shutdown('force')

    def test_ui_preferences_volume_and_preview(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        tmp_path = Path(td.name)
        manager = DesktopPlugins(Host(tmp_path))
        self.addCleanup(manager.close)
        manager.reminders.start()
        pet = manager.pet
        pet.start()
        bridge = pet.external_bridge
        method = 'configureExternalCompanion'
        self.assertFalse(manager.call_for('desktop-pet', method, '{}', agent=True))
        for bad in ({'python': 'x'}, {'root': 'x'}, {'width': True}, {'enabled': 1},
                    {'soulExpressionEnabled': 'false'}):
            with self.assertRaises(ValueError):
                pet.handle(method, bad)
        prefs = dict(root=str(tmp_path), python=sys.executable, profile='lively',
                     autoMask=True, outfit='fixture', timeofday='evening')
        bridge.path.parent.mkdir(parents=True, exist_ok=True)
        bridge.path.write_text(json.dumps(prefs), encoding='utf-8')
        size = pet.config['size']
        for value, expected in ((23, 240), (900, 760)):
            ext = pet.handle(method, {'width': value, 'soulExpressionEnabled': False})['externalCompanion']
            self.assertEqual(ext['width'], expected)
            self.assertEqual(pet.config['size'], size)
            self.assertNotIn('python', ext)
            self.assertNotIn('root', ext)
            self.assertFalse(pet.external_snapshot()['soulExpressionEnabled'])
        pet.handle(method, {'soulExpressionEnabled': True})
        self.assertTrue(pet.external_snapshot()['soulExpressionEnabled'])
        self.assertEqual(json.loads(bridge.path.read_text(encoding='utf-8')),
                         dict(prefs, width=760, soulExpressionEnabled=True))
        pet.configure({'visible': False})
        pet.handle(method, {'enabled': True})
        self.assertEqual(bridge.phase, 'closed')
        self.assertFalse(bridge.last_error)
        reason = f"{tmp_path}/root/python/external-companion.json"
        def fail_launcher(cfg):
            raise OSError(reason)
        with patch.object(bridge, '_launcher', fail_launcher):
            pet.configure({'visible': True})
        self.assertEqual(bridge.phase, 'closed')
        self.assertIn(reason, bridge.last_error)
        self.assertFalse(pet.externalActive)
        status = pet.status()
        self.assertEqual(status['state']['error'], '连接异常，已回退内置形象')
        for error in (status['externalCompanion']['lastError'], status['state']['error']):
            for token in (str(tmp_path), 'root', 'python', 'external-companion.json'):
                self.assertNotIn(token, error)
        for kind in ('local_pref', 'configure'):
            bridge._action(dict(kind=kind, patch=[]))
            bridge._action(dict(kind=kind))
        pet.handle(method, {'enabled': False})
        self.assertFalse(bridge.status()['enabled'])
        self.assertFalse(pet.last_error)
        saved = []
        with patch.object(pet.b, 'saveDesktopSettings', saved.append, create=True):
            for pct in (True, -1, 101, 30):
                bridge._action(dict(kind='set_volume', volume=pct))
        self.assertEqual(list(map(json.loads, saved)), [{'soundVolume': 30}])
        pet.configure(dict(visible=True, speechSoundEnabled=True, speechVoiceMode='follow_pack'))
        pet._set_external_active(True)
        pet._external_voice_pack = object()
        events = []
        with patch.object(pet, 'active_voice_pack', lambda: None), \
                patch.object(pet, 'play_event', lambda name, **kw: events.append(name)):
            pet.handle('previewSpeech', {})
        self.assertEqual(events, ['boot'])


if __name__ == '__main__':
    unittest.main()
