"""Exercise the session/monitor-power classifier and the hide/restore state machine."""
import ctypes
import unittest
from unittest.mock import Mock

from PySide6.QtCore import QCoreApplication

from app.session_power import (
    SessionPowerHandler,
    _NativeFilter,
    _MSG,
    WM_POWERBROADCAST,
    WM_WTSSESSION_CHANGE,
    PBT_APMSUSPEND,
    PBT_APMRESUMEAUTOMATIC,
    PBT_APMRESUMESUSPEND,
    PBT_POWERSETTINGCHANGE,
    WTS_SESSION_LOCK,
    WTS_SESSION_UNLOCK,
    classify,
    _MONITOR_POWER_ON,
    _PowerBroadcastSetting,
)


class _FakeWindow:
    def __init__(self, visible=True, deleted=False):
        self._visible = visible
        self._deleted = deleted
        self.set_visible = []

    def isVisible(self):
        if self._deleted:
            raise RuntimeError("wrapped C/C++ object deleted")
        return self._visible

    def setVisible(self, value):
        if self._deleted:
            raise RuntimeError("wrapped C/C++ object deleted")
        self._visible = bool(value)
        self.set_visible.append(value)


class SessionPowerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def test_classifies_session_lock_and_unlock(self):
        self.assertEqual(classify(WM_WTSSESSION_CHANGE, WTS_SESSION_LOCK, 0), "off")
        self.assertEqual(classify(WM_WTSSESSION_CHANGE, WTS_SESSION_UNLOCK, 0), "on")
        self.assertIsNone(classify(WM_WTSSESSION_CHANGE, 0x99, 0))

    def test_classifies_suspend_and_resume(self):
        self.assertEqual(classify(WM_POWERBROADCAST, PBT_APMSUSPEND, 0), "off")
        self.assertEqual(classify(WM_POWERBROADCAST, PBT_APMRESUMEAUTOMATIC, 0), "on")
        self.assertEqual(classify(WM_POWERBROADCAST, PBT_APMRESUMESUSPEND, 0), "on")
        self.assertIsNone(classify(WM_POWERBROADCAST, 0x0A, 0))  # status change

    def test_classifies_monitor_power_setting(self):
        setting = _PowerBroadcastSetting()
        setting.PowerSetting = _MONITOR_POWER_ON
        setting.DataLength = 4
        address = ctypes.addressof(setting)
        setting.Data[:4] = (0).to_bytes(4, "little")
        self.assertEqual(classify(WM_POWERBROADCAST, PBT_POWERSETTINGCHANGE, address), "off")
        setting.Data[:4] = (1).to_bytes(4, "little")
        self.assertEqual(classify(WM_POWERBROADCAST, PBT_POWERSETTINGCHANGE, address), "on")

    def test_ignores_other_power_settings(self):
        setting = _PowerBroadcastSetting()
        setting.PowerSetting = _GUID_ZERO()
        setting.DataLength = 4
        setting.Data[:4] = (0).to_bytes(4, "little")
        address = ctypes.addressof(setting)
        self.assertIsNone(classify(WM_POWERBROADCAST, PBT_POWERSETTINGCHANGE, address))

    def _handler(self, windows):
        app = Mock()
        app.topLevelWindows.return_value = windows
        return SessionPowerHandler(app)

    def test_native_filter_parses_msg_and_dispatches(self):
        dispatch = Mock()
        native = _NativeFilter(dispatch)

        msg = _MSG()
        msg.message = WM_WTSSESSION_CHANGE
        msg.wParam = WTS_SESSION_LOCK
        msg.lParam = 0
        address = ctypes.addressof(msg)

        result = native.nativeEventFilter(b"windows_generic_MSG", address)
        dispatch.assert_called_once_with(WM_WTSSESSION_CHANGE, WTS_SESSION_LOCK, 0)
        self.assertEqual(result, (False, 0))

        # Non-Windows event types are ignored entirely.
        dispatch.reset_mock()
        native.nativeEventFilter(b"xcb_generic_event_t", address)
        dispatch.assert_not_called()

    def test_native_filter_ignores_invalid_message_pointers(self):
        dispatch = Mock()
        native = _NativeFilter(dispatch)
        result = native.nativeEventFilter(b"windows_generic_MSG", 0)
        self.assertEqual(result, (False, 0))
        dispatch.assert_not_called()

    def test_suspend_hides_only_visible_windows_and_resume_restores_them(self):
        visible = _FakeWindow(visible=True)
        hidden = _FakeWindow(visible=False)
        handler = self._handler([visible, hidden])

        handler._suspend()
        self.assertEqual(visible.set_visible, [False])
        self.assertEqual(hidden.set_visible, [])

        handler._resume()
        self.assertEqual(visible.set_visible, [False, True])
        self.assertEqual(hidden.set_visible, [])

    def test_suspend_is_idempotent(self):
        window = _FakeWindow(visible=True)
        handler = self._handler([window])

        handler._suspend()
        handler._suspend()
        self.assertEqual(window.set_visible, [False])

    def test_deleted_windows_do_not_raise(self):
        broken = _FakeWindow(visible=True, deleted=True)
        good = _FakeWindow(visible=True)
        handler = self._handler([broken, good])

        handler._suspend()
        self.assertEqual(good.set_visible, [False])


def _GUID_ZERO():
    from app.session_power import _GUID
    return _GUID(0, 0, 0, (0, 0, 0, 0, 0, 0, 0, 0))
