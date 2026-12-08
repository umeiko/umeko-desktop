"""Expose a presentationPaused flag while the Windows session is locked, the display is off, or the system suspends.

Qt 6.10's QDxgiVSyncService rebuilds its DXGI factory on the first frame after a
lock/display change while its vblank worker still waits inside WaitForVBlank,
which can deadlock the render sync or corrupt the heap (issues #198/#297). The
compatibility setting QT_D3D_NO_VBLANK_THREAD removes that path. This filter is
the second half: it tells the app when nothing can be presented, so the streaming
timer and QML animations can stop requesting frames instead of rendering to a
locked screen.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, QTimer, Signal

WM_POWERBROADCAST = 0x0218
PBT_APMSUSPEND = 0x0004
PBT_APMRESUMESUSPEND = 0x0007
PBT_APMRESUMEAUTOMATIC = 0x0012
PBT_POWERSETTINGCHANGE = 0x8013
WM_WTSSESSION_CHANGE = 0x02B1
WTS_SESSION_LOCK = 0x7
WTS_SESSION_UNLOCK = 0x8
NOTIFY_FOR_THIS_SESSION = 0
DEVICE_NOTIFY_WINDOW_HANDLE = 0x00000000


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD), ("Data4", wintypes.BYTE * 8)]


class _PowerBroadcastSetting(ctypes.Structure):
    _fields_ = [("PowerSetting", _GUID), ("DataLength", wintypes.DWORD),
                ("Data", wintypes.BYTE * 16)]


class _MSG(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("message", wintypes.UINT),
                ("wParam", wintypes.WPARAM), ("lParam", wintypes.LPARAM),
                ("time", wintypes.DWORD), ("pt", wintypes.POINT)]


# GUID_MONITOR_POWER_ON {02731015-4510-4526-99E6-E5A17EBD1AEA}
_MONITOR_POWER_ON = _GUID(0x02731015, 0x4510, 0x4526,
                          (0x99, 0xE6, 0xE5, 0xA1, 0x7E, 0xBD, 0x1A, 0xEA))
# GUID_CONSOLE_DISPLAY_STATE {6FE69556-704A-47A0-8F24-C28D936FDA47}
_CONSOLE_DISPLAY_STATE = _GUID(0x6FE69556, 0x704A, 0x47A0,
                               (0x8F, 0x24, 0xC2, 0x8D, 0x93, 0x6F, 0xDA, 0x47))


def _same_guid(first, second):
    return (first.Data1, first.Data2, first.Data3, bytes(first.Data4)) == \
           (second.Data1, second.Data2, second.Data3, bytes(second.Data4))


def classify(message, wParam, lParam):
    """Map a native session/power message to 'lock', 'unlock', 'suspend', 'resume', 'display_off', 'display_on', or None."""
    if message == WM_WTSSESSION_CHANGE:
        if wParam == WTS_SESSION_LOCK:
            return "lock"
        if wParam == WTS_SESSION_UNLOCK:
            return "unlock"
    elif message == WM_POWERBROADCAST:
        if wParam == PBT_APMSUSPEND:
            return "suspend"
        # PBT_APMRESUMEAUTOMATIC wakes without user presence; only a real resume
        # or an explicit display/session event clears the suspended flag.
        if wParam == PBT_APMRESUMESUSPEND:
            return "resume"
        if wParam == PBT_POWERSETTINGCHANGE and lParam:
            try:
                setting = _PowerBroadcastSetting.from_address(lParam)
            except (ValueError, TypeError, OSError):
                return None
            if not (_same_guid(setting.PowerSetting, _MONITOR_POWER_ON)
                    or _same_guid(setting.PowerSetting, _CONSOLE_DISPLAY_STATE)):
                return None
            if setting.DataLength < 1:
                return None
            state = int.from_bytes(bytes(setting.Data)[:setting.DataLength], "little")
            return "display_off" if state == 0 else "display_on"
    return None


class _NativeFilter(QAbstractNativeEventFilter):
    def __init__(self, dispatch):
        super().__init__()
        self._dispatch = dispatch

    def nativeEventFilter(self, eventType, message):
        if sys.platform != "win32" or bytes(eventType) not in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            return False, 0
        try:
            address = int(message)
            if not address:
                return False, 0
            msg = _MSG.from_address(address)
        except (ValueError, TypeError, OSError):
            return False, 0
        self._dispatch(msg.message, int(msg.wParam), int(msg.lParam))
        return False, 0


class PresentationPause(QObject):
    """Expose one presentationPaused flag derived from session, display, and suspend state.

    Native messages arrive inside Qt's message dispatch; flag updates are deferred
    with a single-shot timer so the scene graph is never touched mid-dispatch.
    """

    pausedChanged = Signal(bool)

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self._app = app
        self._filter = _NativeFilter(self._dispatched)
        self._power_handles = []
        self._locked = False
        self._display_off = False
        self._suspended = False
        self._last_paused = False
        self._pending = []
        app.installNativeEventFilter(self._filter)

    @property
    def paused(self):
        return self._locked or self._display_off or self._suspended

    def attach(self, window):
        """Register a window handle for session and monitor-power notifications."""
        if sys.platform != "win32" or self._app.platformName() != "windows":
            return
        try:
            hwnd = int(window.winId())
        except (ValueError, TypeError, RuntimeError):
            return
        try:
            wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)
            wtsapi32.WTSRegisterSessionNotification.argtypes = [wintypes.HWND, wintypes.DWORD]
            wtsapi32.WTSRegisterSessionNotification.restype = wintypes.BOOL
            wtsapi32.WTSRegisterSessionNotification(hwnd, NOTIFY_FOR_THIS_SESSION)
        except OSError:
            pass
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.RegisterPowerSettingNotification.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.DWORD]
            user32.RegisterPowerSettingNotification.restype = ctypes.c_void_p
            for guid in (_MONITOR_POWER_ON, _CONSOLE_DISPLAY_STATE):
                handle = user32.RegisterPowerSettingNotification(
                    hwnd, ctypes.byref(guid), DEVICE_NOTIFY_WINDOW_HANDLE)
                if handle:
                    self._power_handles.append(handle)
        except OSError:
            self._power_handles = []

    def close(self):
        if self._power_handles:
            try:
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                user32.UnregisterPowerSettingNotification.argtypes = [ctypes.c_void_p]
                for handle in self._power_handles:
                    user32.UnregisterPowerSettingNotification(handle)
            except OSError:
                pass
            self._power_handles = []

    def _dispatched(self, message, wParam, lParam):
        event = classify(message, wParam, lParam)
        if event is None:
            return
        self._pending.append(event)
        QTimer.singleShot(0, self._apply)

    def _apply(self):
        if not self._pending:
            return
        pending, self._pending = self._pending, []
        for event in pending:
            if event == "lock":
                self._locked = True
            elif event == "unlock":
                self._locked = False
            elif event == "suspend":
                self._suspended = True
            elif event == "resume":
                self._suspended = False
            elif event == "display_off":
                self._display_off = True
            elif event == "display_on":
                self._display_off = False
        paused = self.paused
        if paused == self._last_paused:
            return
        self._last_paused = paused
        self.pausedChanged.emit(paused)
