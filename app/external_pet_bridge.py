"""Authenticated, single-client Live2D session owned by DesktopPet."""
from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

from PySide6.QtCore import QObject, QTimer
from PySide6.QtNetwork import QLocalServer

from .terminal_ipc import MAX_FRAME, encode, frames
from .windows_job import DedicatedJob


BRIDGE_ERROR = '连接异常，已回退内置形象'
PREFERENCES = dict(width=420, outfit='adv_casual_spring_01', profile='poised',
                   timeofday='auto', autoMask=False)
DEFAULTS = dict(enabled=False, python='', root='', soulExpressionEnabled=True, **PREFERENCES)


def _preferences(values, defaults):
    result = {k: v for k, v in values.items() if k in defaults and type(v) is type(defaults[k])}
    if 'width' in result:
        result['width'] = max(240, min(760, result['width']))
    return result


def _peer_pid(socket, pid, launcher):
    # On Windows a venv redirector can run the interpreter in a second
    # process. Bind the authenticated pipe client, never an arbitrary PID.
    if type(pid) is not int or pid <= 0:
        return False
    if sys.platform != 'win32':
        return pid == launcher
    client = ctypes.c_ulong()
    return (ctypes.windll.kernel32.GetNamedPipeClientProcessId(
        ctypes.c_void_p(socket.socketDescriptor()), ctypes.byref(client)) and client.value == pid)


class ExternalPetBridge(QObject):
    def __init__(self, pet):
        super().__init__(pet)
        self.pet = pet
        self.path = pet.directory / 'external-companion.json'
        self.config = DEFAULTS.copy()
        self._ui_enabled = None
        self.root = Path()
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        self.server.newConnection.connect(self._accept)
        self.timeout = QTimer(self, singleShot=True)
        self.timeout.timeout.connect(lambda: self._fail('startup timeout'))
        self.process = self.job = self.socket = None
        self.phase = 'closed'
        self.last_error = ''
        self.session = self._token = ''
        self._last = {}

    def _local(self):
        if not self.path.is_file():
            return {}
        data = json.loads(self.path.read_text(encoding='utf-8-sig'))
        if not isinstance(data, dict):
            raise ValueError('Invalid external-companion.json')
        return data

    def _settings(self):
        cfg = {**DEFAULTS, **_preferences(self._local(), DEFAULTS)}
        for key in ('enabled', 'python', 'root'):
            value = os.getenv('UMEKO_EXTERNAL_PET_' + key.upper())
            if value is not None and (key != 'enabled' or self._ui_enabled is None):
                cfg[key] = value == '1' if key == 'enabled' else value
        return cfg

    @staticmethod
    def _launcher(cfg):
        root = Path(cfg['root']).resolve()
        script = root / 'run_pet.py'
        if not cfg['root'] or not script.is_file():
            raise ValueError('Missing external pet root/run_pet.py')
        python = cfg['python'] or next((str(p) for base in (root, root.parent)
                                        if (p := base / '.venv/Scripts/python.exe').is_file()), '')
        if not python or not Path(python).is_file():
            raise ValueError('Missing external pet interpreter')
        return root, script, python

    def status(self):
        configured = False
        cfg = self.config
        try:
            if self.phase == 'closed':
                cfg = self._settings()
            self._launcher(cfg)
            configured = True
        except (OSError, ValueError):
            pass
        return dict(configured=configured, enabled=cfg['enabled'], active=self.phase == 'active',
                    phase=self.phase, lastError='Connection failed' if self.last_error else '',
                    width=cfg['width'], soulExpressionEnabled=cfg['soulExpressionEnabled'])

    def _save(self, prefs):
        data = {**self._local(), **prefs}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix('.json.tmp')
        temp.write_text(json.dumps(data, indent=2), encoding='utf-8')
        temp.replace(self.path)
        self.config.update(prefs)

    def configure_ui(self, patch):
        allowed = {k: DEFAULTS[k] for k in ('enabled', 'width', 'soulExpressionEnabled')}
        prefs = _preferences(patch, allowed) if isinstance(patch, dict) else None
        if prefs is None or len(prefs) != len(patch):
            raise ValueError('Invalid companion settings')
        self._save(prefs)
        if 'enabled' in patch:
            self._ui_enabled = patch['enabled']
            if not self._ui_enabled:
                self.close()
                self._clear_error()
            elif self.pet.visible:
                self.start()
        self.refresh()

    def start(self):
        if self.phase != 'closed':
            return
        try:
            self.config = cfg = self._settings()
            if not cfg['enabled']:
                return
            self.root, script, python = self._launcher(cfg)
            root = self.root
            self.last_error = ''
            self.session = secrets.token_hex(16)
            self._token = secrets.token_hex(32)
            self._rx = self._tx = 0
            self.phase = 'hello'
            pipe = 'umeko-pet-' + self.session
            if not self.server.listen(pipe):
                raise OSError(self.server.errorString())
            env = dict(os.environ, UMEKO_EXTERNAL_PET_PIPE=pipe,
                       UMEKO_EXTERNAL_PET_SESSION=self.session, UMEKO_EXTERNAL_PET_TOKEN=self._token)
            self.job = DedicatedJob()
            self.process = subprocess.Popen(
                [python, '-B', '-X', 'utf8', str(script), '--hosted'], cwd=root, env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.timeout.start(20000)
        except (OSError, ValueError) as error:
            self._fail(str(error))

    def _accept(self):
        while self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            if self.socket is not None or self.phase != 'hello':
                sock.abort()
                sock.deleteLater()
                continue
            self.socket = sock
            sock.setReadBufferSize(MAX_FRAME + 1)
            sock.disconnected.connect(lambda s=sock: self._lost(s))
            sock.readyRead.connect(lambda s=sock: self._read(s))
            self._read(sock)

    def _lost(self, sock):
        if self.socket is sock:
            self._fail('disconnected')

    def _read(self, sock):
        if sock is not self.socket:
            return
        try:
            for msg in frames(sock):
                seq = msg.get('seq')
                if (msg.get('session') != self.session or type(seq) is not int or seq <= self._rx):
                    raise ValueError('Invalid session or sequence')
                self._rx = seq
                self._receive(msg)
                if sock is not self.socket:
                    return
        except (KeyError, ValueError, OSError, TypeError, OverflowError, RecursionError) as error:
            self._fail(str(error))

    def _receive(self, msg):
        kind = msg['type']
        if self.phase == 'hello' and kind == 'hello':
            token = msg.get('token')
            if (msg.get('protocol') != 1 or not isinstance(token, str)
                    or not secrets.compare_digest(token, self._token)
                    or not _peer_pid(self.socket, msg.get('pid'), self.process.pid)):
                raise ValueError('Invalid companion hello')
            self._token = ''
            if sys.platform == 'win32' and not self.job.assign_pid(msg['pid']):
                raise OSError('DedicatedJob assignment failed')
            self.phase = 'loading'
            self._last = self._snapshot()
            config = {k: self.config[k] for k in (*PREFERENCES, 'soulExpressionEnabled')}
            self.send('go', config=config, snapshot=self._last)
        elif self.phase == 'loading' and kind == 'ready':
            self._anchor(msg['geometry'])
            self.pet.register_external_voice_pack(self.root)
            self.timeout.stop()
            self.phase = 'active'
            self._clear_error()
            self.pet._set_external_active(True)
            self.refresh()
            if self.pet.event_voice_pack() and not self.pet._voice.is_busy():
                self.pet.play_event('boot', auto=True)
        elif self.phase == 'active' and kind == 'geometry':
            self._anchor(msg)
        elif self.phase == 'active' and kind == 'action':
            self._action(msg)
        else:
            raise ValueError('Unexpected companion message')

    def send(self, kind, **fields):
        if not self.socket or (self.phase != 'active' and kind not in ('go', 'shutdown')):
            return False
        self._tx += 1
        data = encode(dict(fields, type=kind, session=self.session, seq=self._tx))
        if (len(data) > MAX_FRAME or self.socket.bytesToWrite() > MAX_FRAME
                or self.socket.write(data) != len(data)):
            self._fail('Companion write failed')
            return False
        return True

    def _snapshot(self):
        value = self.pet.external_snapshot()
        target = value.get('state', value.get('action'))
        value['state'] = target if target in ('thinking', 'working', 'waiting', 'done', 'error') else 'auto'
        value['width'] = self.config['width']
        return value

    def refresh(self):
        if self.phase != 'active':
            return
        snapshot = self._snapshot()
        if snapshot != self._last:
            delta = {k: v for k, v in snapshot.items() if self._last.get(k) != v}
            self._last = snapshot
            if delta:
                self.send('snapshot', **delta)

    def _anchor(self, geometry):
        frame = geometry['frame']
        self.pet._set_external_anchor(dict(
            x=int(frame['x']), y=int(frame['y']), width=int(frame['w']), height=int(frame['h']),
            headTop=int(geometry['headTop']), screenName=str(geometry.get('screenName', '')),
            dpr=float(geometry.get('dpr', 1)), bubbleRect=dict(geometry.get('bubbleRect') or {})))

    def _action(self, msg):
        pet, kind = self.pet, msg['kind']
        if kind in ('configure', 'local_pref') and not isinstance(msg.get('patch'), dict):
            return
        if kind in ('open_composer', 'drop_files'):
            if not pet.assistantStatus.get('bound'):
                return
            if isinstance(msg.get('anchor'), dict) and 'frame' in msg['anchor']:
                self._anchor(msg['anchor'])
            if kind == 'drop_files' and not pet.addTaskAttachments(msg.get('urls')):
                return
            pet.externalComposerRequested.emit()
        elif kind == 'open_main':
            pet.restoreRequested.emit()
        elif kind == 'open_settings':
            pet.settingsRequested.emit()
        elif kind == 'open_persona':
            pet.openPersonaManager()
        elif kind == 'open_reminders':
            pet.openReminders('', False)
        elif kind == 'dismiss_reminders':
            pet.dismissReminders()
        elif kind == 'complete_reminder':
            pet.completeReminder(msg['id'], msg['revision'])
        elif kind == 'hide':
            pet.configure({'visible': False})
        elif kind == 'set_volume':
            pct = msg.get('volume')
            if type(pct) is not int or not 0 <= pct <= 100:
                return
            if hasattr(pet.b, 'saveDesktopSettings'):
                pet.b.saveDesktopSettings(json.dumps({'soundVolume': pct}))
            else:
                pet._voice.set_volume(pct / 100.0)
            self.refresh()
        elif kind == 'configure':
            patch = msg['patch']
            if patch.keys() <= {
                    'alwaysOnTop', 'paused', 'speechSoundEnabled', 'speechVoiceMode'}:
                pet.configure(patch)
        elif kind == 'interact':
            interaction = msg['interaction']
            if interaction == 'drag_return':
                pet.notifyDragReturn()
            elif interaction in ('tap', 'hover', 'drag', 'poke'):
                pet.interact('tap' if interaction == 'poke' else interaction)
        elif kind == 'audition_clip':
            pet.audition_clip(msg['itemId'])
        elif kind == 'local_pref':
            prefs = _preferences(msg['patch'], PREFERENCES)
            if prefs:
                self._save(prefs)
                self.refresh()

    def _clear_error(self):
        self.last_error = ''
        if self.pet.last_error == BRIDGE_ERROR:
            self.pet.last_error = ''

    def _fail(self, reason):
        self.last_error = reason
        self.pet.last_error = BRIDGE_ERROR
        self._dispose()

    def close(self):
        if self.phase in ('active', 'loading') and self.send('shutdown'):
            sock = self.socket
            sock.flush()
            if sock.bytesToWrite():
                sock.waitForBytesWritten(100)
            if self.process:
                try:
                    self.process.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    pass
        self._dispose()

    def _dispose(self):
        if self.phase == 'closed':
            return
        self.phase = 'closed'
        self.timeout.stop()
        self.server.close()
        self._token = ''
        sock, self.socket = self.socket, None
        if sock:
            sock.abort()
            sock.deleteLater()
        if self.job:
            self.job.close()
            self.job = None
        process, self.process = self.process, None
        if process and process.poll() is None:
            process.kill()
            process.wait(timeout=1)
        self.pet._set_external_active(False)
        self.pet.clear_external_voice_pack()
