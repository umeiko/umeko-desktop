"""Detect a double tap of Alt through the desktop's passive input API."""

import os
import sys

from PySide6.QtCore import QObject, Property, Signal, Slot, QTimer, QUrl, Qt
from PySide6.QtGui import QDesktopServices, QGuiApplication


class DoubleAlt:
    def __init__(self):
        self.held = set()
        self.interrupt()

    def interrupt(self):
        self.pressed = self.first = None
        self.paired = False

    def alt(self, key, down, timestamp, modified=False):
        if modified:
            self.interrupt()
        if down:
            if key in self.held:
                return False
            self.held.add(key)
            if len(self.held) > 1:
                self.interrupt()
                return False
            if not modified:
                self.pressed = timestamp
                self.paired = self.first is not None and ((timestamp - self.first) & 0xffffffff) <= 350
            return False
        if key not in self.held:
            self.interrupt()
            return False
        self.held.remove(key)
        if self.held:
            self.interrupt()
            return False
        tap = self.pressed is not None and ((timestamp - self.pressed) & 0xffffffff) <= 300
        activate = tap and self.paired
        self.interrupt()
        if tap and not activate:
            self.first = timestamp
        return activate


class QuickWake(QObject):
    stateChanged = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self._state = 'disabled'
        self._enabled = False
        self.listener = None
        self.gesture = DoubleAlt()
        self.tray = None
        self.app = QGuiApplication.instance()
        if sys.platform == 'darwin':
            self.app.applicationStateChanged.connect(self._application_state_changed)
        self.app.aboutToQuit.connect(lambda: self.set_enabled(False))

    @Property(str, notify=stateChanged)
    def state(self):
        return self._state

    def set_enabled(self, enabled):
        if self._enabled == enabled:
            return
        self._enabled = enabled
        self._refresh()

    def _application_state_changed(self, state):
        if state == Qt.ApplicationActive and self._enabled and not self.listener:
            self._refresh()

    def _refresh(self):
        platform = self.app.platformName()
        state = 'unavailable'
        if not self._enabled:
            if self.listener:
                self.listener.close()
                self.listener = None
            self.gesture = DoubleAlt()
            state = 'disabled'
        elif sys.platform == 'linux' and (
                platform.startswith('wayland') or os.environ.get('XDG_SESSION_TYPE', '').lower() == 'wayland'):
            state = 'wayland'
        elif platform in ('windows', 'cocoa', 'xcb'):
            from .quick_wake_native import MacKeyboard, WindowsKeyboard, X11Keyboard
            if not self.listener:
                keyboard = {'cocoa': MacKeyboard, 'windows': WindowsKeyboard, 'xcb': X11Keyboard}[platform]
                try:
                    candidate = keyboard(self)
                    if platform == 'cocoa' and not candidate.has_permission():
                        state = 'permission'
                    elif candidate.start():
                        self.listener = candidate
                    else:
                        candidate.close()
                except OSError:
                    pass
            if self.listener:
                state = 'ready'
        if self._state != state:
            self._state = state
            self.stateChanged.emit()

    @Slot()
    def requestPermission(self):
        if sys.platform != 'darwin' or self._state != 'permission':
            return
        from .quick_wake_native import MacKeyboard
        if not MacKeyboard(self).request_permission():
            QDesktopServices.openUrl(QUrl('x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent'))
        self._refresh()

    def alt(self, key, down, timestamp, modified=False):
        if self.gesture.alt(key, down, timestamp, modified):
            listener = self.listener
            QTimer.singleShot(0, self, lambda: self._activate(listener, timestamp))

    def _activate(self, listener, timestamp):
        if listener is None or self.listener is not listener or not self.tray:
            return
        self.tray.restore()
        if self.tray.window is not None and self.tray.window.isVisible() and not self.tray.quitting:
            listener.activate(self.tray.window, timestamp)
