"""Windows desktop launch handoff, before importing Qt or loading the profile."""
from __future__ import annotations

import ctypes
from ctypes import wintypes as w
import hashlib
import os
import threading
import time


SLOW_START_SECONDS = 0.30
_SMOKE = {'--smoke', '--remote-environments-smoke', '--remote-workdir-smoke'}


def _claim(directory, foreground):
    """An auto-reset event coalesces double-clicks, including before Qt exists."""
    key = hashlib.sha256(os.path.normcase(str(directory)).encode('utf-8')).hexdigest()
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateEventW.argtypes = w.LPVOID, w.BOOL, w.BOOL, w.LPCWSTR
    kernel.CreateEventW.restype = w.HANDLE
    kernel.SetEvent.argtypes = kernel.CloseHandle.argtypes = (w.HANDLE,)
    handle = kernel.CreateEventW(None, False, False, 'Local\\Umeko.Desktop.' + key)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
        return handle
    try:
        if foreground and not kernel.SetEvent(handle):
            raise ctypes.WinError(ctypes.get_last_error())
        return None
    finally:
        kernel.CloseHandle(handle)


class WindowsStartup:
    def __init__(self, handle):
        self.handle = handle
        self.finished = threading.Event()

    def show(self, icon, delay):
        threading.Thread(target=self._display, args=(icon, delay), name='UmekoSplash', daemon=True).start()

    def _display(self, icon, delay):
        if self.finished.wait(delay):
            return
        try:
            from .windows_splash import display
            display(icon, self.finished)
        except Exception:
            # A cosmetic failure must never prevent the desktop from opening.
            import logging
            logging.getLogger(__name__).exception('Windows startup display unavailable')

    def attach(self, app, controller):
        import _winapi
        from PySide6.QtCore import QMetaObject, Qt

        # PySide 6.10 cannot construct QWinEventNotifier from a Windows HANDLE.
        # Sleep in the kernel instead of polling the UI thread or opening a
        # second desktop while the first one is still loading.
        stopping = threading.Event()

        def wait_for_launch():
            while _winapi.WaitForSingleObject(self.handle, _winapi.INFINITE) == 0:
                if stopping.is_set():
                    return
                QMetaObject.invokeMethod(controller._system_tray, 'restore', Qt.QueuedConnection)

        def stop():
            stopping.set()
            ctypes.windll.kernel32.SetEvent(w.HANDLE(self.handle))

        threading.Thread(target=wait_for_launch, name='UmekoLaunch', daemon=True).start()
        app.aboutToQuit.connect(stop)
        scheduler = controller._startup_scheduler
        scheduler.firstFrameReadyChanged.connect(self.finished.set)
        if scheduler.firstFrameReady:
            self.finished.set()
        app.aboutToQuit.connect(self.finished.set)


def begin(root, directory, arguments, started):
    if _SMOKE.intersection(arguments):
        return None
    foreground = not {'--login-startup', '--cli-host'}.intersection(arguments)
    try:
        handle = _claim(directory, foreground)
    except OSError:
        # Let the regular profile lock and terminal IPC handle restricted hosts.
        return None
    if handle is None:
        raise SystemExit(0)
    startup = WindowsStartup(handle)
    if foreground and os.environ.get('QT_QPA_PLATFORM', 'windows').split(':')[0] == 'windows':
        delay = 0
        if (directory / 'settings.json').is_file():
            delay = max(0, started + SLOW_START_SECONDS - time.monotonic())
        startup.show(root / 'app/icons/app.ico', delay)
    return startup
