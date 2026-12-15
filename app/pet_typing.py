"""Drive the visible cat from window key events and anonymous desktop activity."""
import time

from shiboken6 import isValid
from PySide6.QtCore import QEvent, QObject, Signal, Qt
from PySide6.QtGui import QGuiApplication, QWindow


class PetTyping(QObject):
    pulse = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.canvas = None
        self.active = False
        self.native = None
        self.last = 0.

    def set_active(self, active):
        app = QGuiApplication.instance()
        if self.active == active or not isinstance(app, QGuiApplication):
            return
        self.active = active
        if active:
            if app.platformName() == 'windows':
                from .quick_wake_native import WindowsRawKeyboard
                source = WindowsRawKeyboard.for_app(app)
                if source.subscribe(self._native_activity):
                    self.native = source
            app.installEventFilter(self)
        else:
            app.removeEventFilter(self)
            if self.native:
                self.native.unsubscribe(self._native_activity)
                self.native = None
            self.last = 0.

    def _native_activity(self):
        # Receiver registered only for keyboard usage. No raw header or payload read.
        if QGuiApplication.applicationState() != Qt.ApplicationActive:
            self._activity()

    def eventFilter(self, target, event):
        if not self.canvas or not isValid(self.canvas):
            return False
        if event.type() == QEvent.ApplicationDeactivate:
            self.canvas.reset()
        if isinstance(target, QWindow) and event.type() in (QEvent.KeyPress, QEvent.KeyRelease):
            # This handles only events delivered to Umeko. Never request the event text.
            key = event.key()
            position = event.nativeVirtualKey() if QGuiApplication.platformName() == 'windows' else 0
            if not position:
                position = _QT_POSITIONS.get(key, key if 0x30 <= key <= 0x39 or 0x41 <= key <= 0x5a else 0)
            if position:
                self.canvas.key(position, event.type() == QEvent.KeyPress, event.isAutoRepeat())
        return False

    def _activity(self):
        now = time.monotonic()
        if self.active and now - self.last >= .095:
            self.last = now
            self.pulse.emit()


_QT_POSITIONS = {
    **{Qt.Key_F1 + offset: 0x70 + offset for offset in range(12)},
    Qt.Key_Insert: 0x2d, Qt.Key_Space: 0x20, Qt.Key_Return: 0x0d, Qt.Key_Enter: 0x0d,
    Qt.Key_Escape: 0x1b, Qt.Key_Tab: 9, Qt.Key_Backspace: 8,
    Qt.Key_Shift: 0x10, Qt.Key_Control: 0x11, Qt.Key_Alt: 0x12,
    Qt.Key_Meta: 0x5b, Qt.Key_CapsLock: 0x14, Qt.Key_Delete: 0x2e,
    Qt.Key_Left: 0x25, Qt.Key_Up: 0x26, Qt.Key_Right: 0x27, Qt.Key_Down: 0x28,
    Qt.Key_Home: 0x24, Qt.Key_End: 0x23, Qt.Key_PageUp: 0x21, Qt.Key_PageDown: 0x22,
    Qt.Key_Minus: 0xbd, Qt.Key_Equal: 0xbb, Qt.Key_BracketLeft: 0xdb,
    Qt.Key_BracketRight: 0xdd, Qt.Key_Backslash: 0xdc, Qt.Key_Semicolon: 0xba,
    Qt.Key_Apostrophe: 0xde, Qt.Key_Comma: 0xbc, Qt.Key_Period: 0xbe,
    Qt.Key_Slash: 0xbf, Qt.Key_QuoteLeft: 0xc0,
}
