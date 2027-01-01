"""Exercise window-wide font shortcuts in a real window and reopen the saved profile."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from main import create_application
from app.terminal_view import TerminalView


def windows_key(window, virtual_key, shift=False):
    """Deliver a Windows keyboard message to this HWND with its native scan code."""
    import ctypes
    from ctypes import wintypes

    user = ctypes.WinDLL('user32', use_last_error=True)
    user.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user.SendMessageW.restype = ctypes.c_ssize_t
    saved = (ctypes.c_ubyte * 256)()
    assert user.GetKeyboardState(saved)
    state = type(saved).from_buffer_copy(saved)
    state[0x11] = state[0xA2] = 0x80  # VK_CONTROL and VK_LCONTROL
    if shift:
        state[0x10] = state[0xA0] = 0x80  # VK_SHIFT and VK_LSHIFT
    scan = user.MapVirtualKeyW(virtual_key, 0)
    assert scan and user.SetKeyboardState(state)
    try:
        flags = 1 | (scan << 16)
        user.SendMessageW(int(window.winId()), 0x100, virtual_key, flags)
        user.SendMessageW(int(window.winId()), 0x101, virtual_key, flags | (3 << 30))
    finally:
        assert user.SetKeyboardState(saved)
    QTest.qWait(50)


def exercise(directory, restore):
    os.environ.update(UMEKO_DATA_DIR=str(directory / 'profile'), PI_CODING_AGENT_DIR=str(directory / 'agent'))
    app, engine, backend = create_application()
    window = engine.rootObjects()[0]

    def find(name):
        items = [window.contentItem()]
        while items:
            item = items.pop()
            if item.isVisible() and item.objectName() == name:
                return item
            items.extend(item.childItems())

    def capture(name):
        output = os.environ.get('UMEKO_SHORTCUT_CAPTURES')
        if output:
            path = Path(output)
            path.mkdir(parents=True, exist_ok=True)
            assert window.grabWindow().save(str(path / (name + '.png')))

    def press(key, modifiers=Qt.ControlModifier):
        QTest.keyClick(window, key, modifiers)
        QTest.qWait(50)

    try:
        if restore:
            assert backend.fontScale == 1.25, backend.fontScale
            return
        window.resize(1060, 760)
        window.requestActivate()
        backend.newSession()
        backend._view.messages = [
            dict(role='user', text='整理今天的阅读笔记', error=False),
            dict(role='assistant', text='阅读笔记 · Reading notes\n\n在主窗口内按快捷键，即可调整阅读字号。'
                 '\n\nKeep the window in place while comparing the text size.', error=False),
        ]
        backend.chatChanged.emit()
        for _ in range(200):
            QTest.qWait(25)
            if find('selectText_1_0'):
                break
        QTest.qWait(400)
        edit = find('selectText_1_0')
        normal = edit.property('font').pixelSize()
        point = edit.mapToScene(QPointF(12, 8)).toPoint()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
        size = window.size()
        capture('before')
        press(Qt.Key_Equal)
        assert backend.fontScale == 1.25 and find('selectText_1_0').property('font').pixelSize() > normal
        capture('larger')
        press(Qt.Key_Minus)
        press(Qt.Key_Minus, Qt.ControlModifier | Qt.KeypadModifier)
        assert backend.fontScale == .75
        capture('smaller')
        assert window.size() == size
        for _ in range(4):
            press(Qt.Key_Minus)
        assert backend.fontScale == .3
        for _ in range(8):
            press(Qt.Key_Plus, Qt.ControlModifier | Qt.KeypadModifier)
        assert backend.fontScale == 2
        backend.setFontScale(1)
        prompt = find('promptInput')
        prompt.forceActiveFocus()
        press(Qt.Key_Equal, Qt.NoModifier)
        press(Qt.Key_Minus, Qt.NoModifier)
        assert '=-' in prompt.property('text')
        press(Qt.Key_Equal, Qt.ControlModifier | Qt.ShiftModifier)
        assert backend.fontScale == 1.25
        press(Qt.Key_Minus, Qt.AltModifier | Qt.ControlModifier)
        assert backend.fontScale == 1.25
        terminal = TerminalView(window.contentItem())
        terminal.forceActiveFocus()
        sent = []
        terminal.input.connect(sent.append)
        press(Qt.Key_Plus, Qt.ControlModifier | Qt.ShiftModifier)
        assert backend.fontScale == 1.5 and not sent
        press(Qt.Key_Minus)
        assert backend.fontScale == 1.25 and not sent
        find('settingsButton').forceActiveFocus()
        press(Qt.Key_Plus)
        assert backend.fontScale == 1.5
        window.setProperty('page', 'settings')
        window.setProperty('settingsTab', 5)
        QTest.qWait(300)
        find('fontScaleDetails').setProperty('checked', True)
        find('fontScaleValue').forceActiveFocus()
        press(Qt.Key_Minus)
        assert backend.fontScale == 1.25
        if app.platformName() == 'windows':
            for key, shift, expected in [
                (0xBB, False, 1.5), (0xBB, True, 1.75),  # physical = and Shift+=
                (0xBD, False, 1.5), (0x6B, False, 1.75), (0x6D, False, 1.5),
                (0xBD, False, 1.25),
            ]:
                windows_key(window, key, shift)
                assert backend.fontScale == expected, (hex(key), shift, backend.fontScale, expected)
            print('WINDOWS_NATIVE_FONT_KEYS_OK')
        capture('settings')
        terminal.timer.stop()
    finally:
        backend.close()
        import shiboken6
        shiboken6.delete(engine)


if __name__ == '__main__':
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    os.environ.setdefault('QT_QUICK_BACKEND', 'software')
    if len(sys.argv) > 1:
        exercise(Path(sys.argv[1]), True)
    else:
        with tempfile.TemporaryDirectory(prefix='umeko-shortcut-') as temp:
            exercise(Path(temp), False)
            subprocess.run([sys.executable, __file__, temp], check=True, timeout=60)
        print('CHAT_FONT_SHORTCUTS_OK')
