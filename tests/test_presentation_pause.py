"""Exercise the session/display classifier, the pause state machine, and the controller gate."""
import ctypes
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QTimer

from app.controller import Controller
from app.presentation_pause import (
    PresentationPause,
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
    _GUID,
    _MONITOR_POWER_ON,
    _CONSOLE_DISPLAY_STATE,
    _PowerBroadcastSetting,
)

ROOT = Path(__file__).resolve().parents[1]
APP = QCoreApplication.instance() or QCoreApplication([])


def _display_setting(guid, state):
    setting = _PowerBroadcastSetting()
    setting.PowerSetting = guid
    setting.DataLength = 4
    setting.Data[:4] = int(state).to_bytes(4, "little")
    _display_setting.keepalive = setting
    return ctypes.addressof(setting)


class ClassifierTests(unittest.TestCase):
    def test_session_lock_and_unlock(self):
        self.assertEqual(classify(WM_WTSSESSION_CHANGE, WTS_SESSION_LOCK, 0), "lock")
        self.assertEqual(classify(WM_WTSSESSION_CHANGE, WTS_SESSION_UNLOCK, 0), "unlock")
        self.assertIsNone(classify(WM_WTSSESSION_CHANGE, 0x99, 0))

    def test_suspend_and_resume(self):
        self.assertEqual(classify(WM_POWERBROADCAST, PBT_APMSUSPEND, 0), "suspend")
        self.assertEqual(classify(WM_POWERBROADCAST, PBT_APMRESUMESUSPEND, 0), "resume")
        # Automatic resume is not a user-present resume.
        self.assertIsNone(classify(WM_POWERBROADCAST, PBT_APMRESUMEAUTOMATIC, 0))

    def test_display_off_and_on_for_both_guids(self):
        for guid in (_MONITOR_POWER_ON, _CONSOLE_DISPLAY_STATE):
            with self.subTest(guid=guid.Data1):
                self.assertEqual(classify(WM_POWERBROADCAST, PBT_POWERSETTINGCHANGE, _display_setting(guid, 0)), "display_off")
                self.assertEqual(classify(WM_POWERBROADCAST, PBT_POWERSETTINGCHANGE, _display_setting(guid, 1)), "display_on")

    def test_ignores_other_power_settings_and_bad_pointers(self):
        other = _display_setting(_GUID(0, 0, 0, (0, 0, 0, 0, 0, 0, 0, 0)), 0)
        self.assertIsNone(classify(WM_POWERBROADCAST, PBT_POWERSETTINGCHANGE, other))
        self.assertIsNone(classify(WM_POWERBROADCAST, PBT_POWERSETTINGCHANGE, 0))
        self.assertIsNone(classify(WM_POWERBROADCAST, 0x0A, 0))


class NativeFilterTests(unittest.TestCase):
    def test_parses_msg_and_dispatches(self):
        dispatch = Mock()
        native = _NativeFilter(dispatch)
        msg = _MSG()
        msg.message = WM_WTSSESSION_CHANGE
        msg.wParam = WTS_SESSION_LOCK
        msg.lParam = 0
        with patch("app.presentation_pause.sys.platform", "win32"):
            result = native.nativeEventFilter(b"windows_generic_MSG", ctypes.addressof(msg))
        dispatch.assert_called_once_with(WM_WTSSESSION_CHANGE, WTS_SESSION_LOCK, 0)
        self.assertEqual(result, (False, 0))

    def test_ignores_non_windows_events_and_null_pointers(self):
        dispatch = Mock()
        native = _NativeFilter(dispatch)
        with patch("app.presentation_pause.sys.platform", "win32"):
            native.nativeEventFilter(b"xcb_generic_event_t", 0)
            native.nativeEventFilter(b"windows_generic_MSG", 0)
        dispatch.assert_not_called()


class StateMachineTests(unittest.TestCase):
    def _paused(self, handler):
        handler._apply()
        return handler.paused

    def test_any_flag_keeps_paused_until_all_clear(self):
        handler = PresentationPause(Mock(app=None, platformName=lambda: "windows"))
        changes = []
        handler.pausedChanged.connect(changes.append)
        handler._pending += ["lock", "display_off", "suspend"]
        self.assertTrue(self._paused(handler))
        handler._pending += ["unlock"]
        self.assertTrue(self._paused(handler))
        handler._pending += ["display_on"]
        self.assertTrue(self._paused(handler))
        handler._pending += ["resume"]
        self.assertFalse(self._paused(handler))
        self.assertEqual(changes, [True, False])

    def test_unrelated_message_is_ignored(self):
        handler = PresentationPause(Mock(app=None, platformName=lambda: "windows"))
        changes = []
        handler.pausedChanged.connect(changes.append)
        handler._dispatched(WM_WTSSESSION_CHANGE, 0x99, 0)
        handler._apply()
        self.assertFalse(handler.paused)
        self.assertEqual(changes, [])


class ControllerGateTests(unittest.TestCase):
    def _controller(self, temp):
        with patch.dict(os.environ, {"UMEKO_DATA_DIR": temp}):
            return Controller(ROOT)

    def test_pausing_defers_streaming_signals_and_resumes_with_catch_up(self):
        with tempfile.TemporaryDirectory() as temp:
            controller = self._controller(temp)
            try:
                chats = []
                transcripts = []
                controller.chatChanged.connect(lambda: chats.append(1))
                controller.transcriptChanged.connect(lambda: transcripts.append(1))
                controller.setPresentationPaused(True)
                self.assertTrue(controller.presentationPaused)
                # Updates while paused are recorded but not emitted.
                controller._publish_stream()
                controller._refresh_chat()
                controller._refresh_transcript()
                self.assertEqual(chats, [])
                self.assertEqual(transcripts, [])
                self.assertTrue(controller._presentation_pending)
                controller.setPresentationPaused(False)
                self.assertFalse(controller.presentationPaused)
                # One catch-up refresh of both.
                self.assertEqual(len(chats), 1)
                self.assertEqual(len(transcripts), 1)
                self.assertFalse(controller._presentation_pending)
            finally:
                controller.close()

    def test_pause_stops_streaming_timer_and_restarts_it_on_resume(self):
        with tempfile.TemporaryDirectory() as temp:
            controller = self._controller(temp)
            try:
                controller._streaming_timer.start()
                self.assertTrue(controller._streaming_timer.isActive())
                controller.setPresentationPaused(True)
                self.assertFalse(controller._streaming_timer.isActive())
                controller.setPresentationPaused(False)
                self.assertTrue(controller._streaming_timer.isActive())
            finally:
                controller._streaming_timer.stop()
                controller.close()

    def test_idempotent_and_no_emit_without_pending(self):
        with tempfile.TemporaryDirectory() as temp:
            controller = self._controller(temp)
            try:
                chats = []
                controller.chatChanged.connect(lambda: chats.append(1))
                controller.setPresentationPaused(True)
                controller.setPresentationPaused(True)
                self.assertTrue(controller.presentationPaused)
                controller.setPresentationPaused(False)
                controller.setPresentationPaused(False)
                self.assertFalse(controller.presentationPaused)
                # No pending work -> no catch-up emit.
                self.assertEqual(chats, [])
            finally:
                controller.close()


if __name__ == "__main__":
    unittest.main()
