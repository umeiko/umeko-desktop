"""Pause window presentation while the Windows session suspends or the display is off.

When the session locks or the monitor powers down, DWM stops compositing and Qt
Quick's render thread can block inside vsync/present, which stalls the GUI thread
at the next scene-graph sync (issue #198). Hiding the top-level windows parks the
render loop cleanly before the display goes dark; the same windows are shown again
on unlock, resume, or when the monitor wakes.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys

from PySide6.QtCore import QAbstractNativeEventFilter, QObject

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


def _same_guid(first, second):
    return (first.Data1, first.Data2, first.Data3, bytes(first.Data4)) == \
           (second.Data1, second.Data2, second.Data3, bytes(second.Data4))


def classify(message, wParam, lParam):
    """Map a native session/power message to 'off', 'on', or None."""
    if message == WM_WTSSESSION_CHANGE:
        if wParam == WTS_SESSION_LOCK:
            return "off"
        if wParam == WTS_SESSION_UNLOCK:
            return "on"
    elif message == WM_POWERBROADCAST:
        if wParam == PBT_APMSUSPEND:
            return "off"
        if wParam in (PBT_APMRESUMESUSPEND, PBT_APMRESUMEAUTOMATIC):
            return "on"
        if wParam == PBT_POWERSETTINGCHANGE and lParam:
            try:
                setting = _PowerBroadcastSetting.from_address(lParam)
            except (ValueError, TypeError, OSError):
                return None
            if _same_guid(setting.PowerSetting, _MONITOR_POWER_ON) and setting.DataLength >= 1:
                state = int.from_bytes(bytes(setting.Data)[:setting.DataLength], "little")
                return "off" if state == 0 else "on"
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


class SessionPowerHandler(QObject):
    """Hide windows while the display is off/locked; restore them on wake.

    Only windows that were visible when the display went dark are shown again,
    so a window already minimized to the tray stays hidden.
    """

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self._app = app
        self._filter = _NativeFilter(self._dispatched)
        self._power_handle = None
        self._suspended = False
        self._restore = []
        app.installNativeEventFilter(self._filter)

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
            self._power_handle = user32.RegisterPowerSettingNotification(
                hwnd, ctypes.byref(_MONITOR_POWER_ON), DEVICE_NOTIFY_WINDOW_HANDLE)
        except OSError:
            self._power_handle = None

    def close(self):
        if self._power_handle:
            try:
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                user32.UnregisterPowerSettingNotification.argtypes = [ctypes.c_void_p]
                user32.UnregisterPowerSettingNotification(self._power_handle)
            except OSError:
                pass
            self._power_handle = None

    def _dispatched(self, message, wParam, lParam):
        action = classify(message, wParam, lParam)
        if action == "off":
            self._suspend()
        elif action == "on":
            self._resume()

    def _suspend(self):
        if self._suspended:
            return
        self._suspended = True
        self._restore = []
        for window in self._app.topLevelWindows():
            try:
                if window.isVisible():
                    window.setVisible(False)
                    self._restore.append(window)
            except (RuntimeError, AttributeError):
                continue

    def _resume(self):
        if not self._suspended:
            return
        self._suspended = False
        for window in self._restore:
            try:
                if not window.isVisible():
                    window.setVisible(True)
            except (RuntimeError, AttributeError):
                continue
        self._restore = []
