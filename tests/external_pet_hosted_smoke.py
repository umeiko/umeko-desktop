"""Opt-in two-venv, offscreen WebEngine smoke using the real hosted launcher."""
import ctypes
import os
from pathlib import Path
import sys
import tempfile

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.desktop_plugins import DesktopPlugins
from tests.test_desktop_plugins import Host
from app.windows_job import api, handle, dword, pointer, boolean, open_process, close_handle

assert os.environ.get('QT_QPA_PLATFORM') == 'offscreen'
assert os.environ.get('UMEKO_PET_TEST_MUTE') == '1'
app = QCoreApplication([])
with tempfile.TemporaryDirectory() as tmp:
    manager = DesktopPlugins(Host(Path(tmp)))
    manager.reminders.start()
    pet = manager.pet
    pet.start()
    b = pet.external_bridge
    os.environ.update(UMEKO_EXTERNAL_PET_ENABLED='1',
                      UMEKO_EXTERNAL_PET_ROOT=str(Path(__file__).resolve().parents[2] / 'sakiko-live2d'),
                      UMEKO_EXTERNAL_PET_PYTHON=str(Path.home() / 'sakiko-vtuber-pet/.venv/Scripts/python.exe'))
    loop = QEventLoop()
    pet.externalActiveChanged.connect(loop.quit)
    b.timeout.timeout.connect(loop.quit)
    handles = []
    try:
        b.start()
        proc = b.process
        assert proc, b.last_error
        guard = QTimer(singleShot=True)
        guard.timeout.connect(loop.quit)
        guard.start(22000)
        loop.exec()
        assert pet.externalActive, (b.phase, b.last_error, proc.poll())
        assert len(pet.event_voice_pack().items) == 88
        pet.externalAnchorChanged.connect(loop.quit)
        def wait_bubble(show):
            guard.start(6000)
            while guard.isActive() and bool(pet.externalAnchor.get('bubbleRect')) != show:
                loop.exec()
            assert guard.isActive(), (show, b.phase, b.last_error, pet.externalAnchor)

        wait_bubble(True)
        assert pet._voice.item_id and pet._voice.is_busy()
        pet.stopSpeechSound()
        wait_bubble(False)
        pet.speakReply('Hello from Umeko', pet.speechBoundaries('Hello from Umeko'))
        wait_bubble(True)
        assert pet._voice.source == 'bibibobo'
        pet.stopSpeechSound()
        wait_bubble(False)
        query = api('QueryInformationJobObject', boolean, handle, ctypes.c_int, pointer, dword, pointer)
        raw = (ctypes.c_size_t * 128)()
        assert query(b.job._handle, 3, raw, ctypes.sizeof(raw), None)
        count = ctypes.cast(raw, ctypes.POINTER(dword))[1]
        assert count > 1, count
        for pid in raw[1:count+1]:
            h = open_process(0x100000, False, pid)
            if h:
                handles.append(h)
        assert len(handles) > 1
        b.close()
        wait = api('WaitForSingleObject', dword, handle, dword)
        assert all(wait(h, 2000) == 0 for h in handles)
        print('ready, studio pack loaded, job processes exited:', len(handles))
    finally:
        for h in handles:
            close_handle(h)
        manager.close()
