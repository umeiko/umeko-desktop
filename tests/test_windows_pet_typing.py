"""Exercise real Win32 registration separately from synthetic WM_INPUT routing."""
import os
from pathlib import Path
import subprocess
import sys
import unittest


@unittest.skipUnless(sys.platform == 'win32', 'requires native Windows Qt')
class WindowsPetTypingTests(unittest.TestCase):
    def test_keyboard_usage_registration_and_anonymous_notification(self):
        env = dict(os.environ, QT_QPA_PLATFORM='windows')
        subprocess.run([sys.executable, str(Path(__file__).resolve()), 'probe'],
                       env=env, cwd=Path(__file__).resolve().parents[1], check=True, timeout=30)

    def test_quick_wake_and_kurocat_share_keyboard_registration(self):
        env = dict(os.environ, QT_QPA_PLATFORM='windows')
        subprocess.run([sys.executable, str(Path(__file__).resolve()), 'shared'],
                       env=env, cwd=Path(__file__).resolve().parents[1], check=True, timeout=60)


def probe():
    import ctypes as C
    from ctypes import wintypes as W
    from PySide6.QtGui import QGuiApplication
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.quick_wake_native import WindowsRawKeyboard

    app = QGuiApplication([])
    source = WindowsRawKeyboard.for_app(app)
    pulses = []
    def pulse():
        pulses.append(True)
    assert source.subscribe(pulse)
    try:
        # Synthetic envelope with no readable keyboard payload. Only the event
        # class and receiving HWND are needed by the anonymous subscriber.
        event = W.MSG()
        event.hWnd = source.handle
        event.message = 0x00ff
        assert not source.nativeEventFilter(None, C.addressof(event))[0]
        event.message = 0x0200
        source.nativeEventFilter(None, C.addressof(event))
        assert pulses == [True]
    finally:
        source.unsubscribe(pulse)
    assert not source.clients and source.receiver is None


def shared_probe():
    import ctypes as C
    from ctypes import wintypes as W
    import tempfile
    from unittest.mock import patch
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.desktop_plugins import DesktopPlugins
    from app.quick_wake import QuickWake
    from app.quick_wake_native import RawInput, WindowsRawKeyboard
    from tests.test_desktop_plugins import Host

    app = QGuiApplication([])
    source = WindowsRawKeyboard.for_app(app)
    with tempfile.TemporaryDirectory() as directory:
        host = Host(Path(directory))
        manager = DesktopPlugins(host)
        wake = QuickWake(host)
        pet = manager.pet
        pulses = []
        pet.typingPulse.connect(lambda: pulses.append(True))
        try:
            with patch.object(source, 'register', wraps=source.register) as registration:
                wake.set_enabled(True)
                assert wake.state == 'ready' and registration.call_count == 1
                window = source.receiver
                event = W.MSG()
                event.hWnd = source.handle
                event.message = 0x00ff
                event.time = 123
                # Only Quick Wake decodes key details. Supply it a synthetic
                # left Alt, without generating an OS keystroke or reading one.
                def read_fixture(handle, command, dest, size, header_size):
                    packet = C.cast(dest, C.POINTER(RawInput)).contents
                    packet.header.kind = 1
                    packet.keyboard.key = 0xa4
                    return C.sizeof(packet)

                with patch.object(wake.listener, 'read', side_effect=read_fixture), \
                     patch.object(wake.listener, 'key_state', return_value=0), \
                     patch.object(wake, 'alt') as alt, \
                     patch.object(QGuiApplication, 'applicationState', return_value=Qt.ApplicationInactive):
                    def dispatch(expect_paw):
                        before = len(pulses)
                        alt.reset_mock()
                        assert not source.nativeEventFilter(None, C.addressof(event))[0]
                        alt.assert_called_once_with(0xa4, True, 123, False)
                        assert len(pulses) == before + int(expect_paw)

                    pet.configure({'appearance': 'kurocat'})
                    dispatch(True)
                    for stop, resume in [({'paused': True}, {'paused': False}),
                                         ({'visible': False}, {'visible': True}),
                                         ({'appearance': 'yanami'}, {'appearance': 'kurocat'})]:
                        pet.configure(stop)
                        assert source.receiver is window and len(source.clients) == 1
                        dispatch(False)
                        pet.configure(resume)
                        assert len(source.clients) == 2
                        dispatch(True)
                    pet.configure({'appearance': 'yanami'})
                    dispatch(False)
                assert registration.call_count == 1
                wake.set_enabled(False)
                assert registration.call_count == 2 and source.receiver is None and not source.clients
        finally:
            wake.set_enabled(False)
            manager.close()


if __name__ == '__main__':
    if sys.argv[1:] == ['probe']:
        probe()
    elif sys.argv[1:] == ['shared']:
        shared_probe()
    else:
        unittest.main()
