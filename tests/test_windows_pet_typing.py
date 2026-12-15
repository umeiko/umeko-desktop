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


if __name__ == '__main__':
    if sys.argv[1:] == ['probe']:
        probe()
    else:
        unittest.main()
