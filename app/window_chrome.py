"""Native Windows DWM window chrome attributes (rounded corners and dark frame)."""

import ctypes as C
import sys

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtGui import QGuiApplication


def _configure_windows_dwm(window, dark=False):
    if sys.platform != "win32":
        return False
    instance = QGuiApplication.instance()
    if instance is None or instance.platformName() != "windows":
        return False
    hwnd = int(window.winId())
    if not hwnd:
        return False
    try:
        dwmapi = C.WinDLL("dwmapi")
        dwm_set = dwmapi.DwmSetWindowAttribute
        dwm_set.argtypes = [C.c_void_p, C.c_uint32, C.c_void_p, C.c_uint32]
        dwm_set.restype = C.c_long
        # DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2 (Windows 11+)
        corner = C.c_int(2)
        dwm_set(C.c_void_p(hwnd), 33, C.byref(corner), C.sizeof(corner))
        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20
        dark_val = C.c_int(1 if dark else 0)
        dwm_set(C.c_void_p(hwnd), 20, C.byref(dark_val), C.sizeof(dark_val))
        return True
    except OSError:
        return False


class NativeWindowChrome(QObject):
    """Keeps Windows DWM attributes applied across show and theme changes."""

    def __init__(self, window, controller=None, parent=None):
        super().__init__(parent)
        self.window = window
        self.controller = controller
        self._last_dark = None
        window.installEventFilter(self)
        if controller is not None:
            if hasattr(controller, "appearanceChanged"):
                controller.appearanceChanged.connect(self.apply)
            if hasattr(controller, "changed"):
                controller.changed.connect(self.apply)
        window.destroyed.connect(self._on_destroyed)
        self.apply(force=True)
        QTimer.singleShot(0, lambda: self.apply(force=True))

    def _on_destroyed(self):
        self.window = None

    def _is_dark(self):
        if self.controller is None:
            return False
        style = getattr(self.controller, "themeStyle", None)
        if isinstance(style, dict) and style.get("base"):
            if style.get("activeVariant") in ("light", "dark"):
                return style["activeVariant"] == "dark"
            return style.get("base") == "dark"
        config = getattr(self.controller, "config", None)
        return isinstance(config, dict) and config.get("theme") == "dark"

    def apply(self, force=False):
        if self.window is None:
            return
        dark = self._is_dark()
        if not force and dark == self._last_dark:
            return
        self._last_dark = dark
        if sys.platform == "win32":
            _configure_windows_dwm(self.window, dark=dark)

    def eventFilter(self, watched, event):
        if watched is self.window and event.type() in (QEvent.Show, QEvent.PlatformSurface):
            QTimer.singleShot(0, lambda: self.apply(force=True))
        return super().eventFilter(watched, event)
