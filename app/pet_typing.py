"""Optional anonymous typing pulses for the visible KuroCat. Never consumes input."""
import time
from PySide6.QtCore import QEvent, QObject, Signal, Qt
from PySide6.QtGui import QGuiApplication


class PetTyping(QObject):
    pulse = Signal()

    def __init__(self, parent):
        super().__init__(parent)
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
        if event.type() == QEvent.KeyPress:
            self._activity()
        return False

    def _activity(self):
        now = time.monotonic()
        if self.active and now - self.last >= .095:
            self.last = now
            self.pulse.emit()
