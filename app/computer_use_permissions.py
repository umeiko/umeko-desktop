"""Read the current Umeko host's CUA permissions without prompting or capturing."""
import ctypes
import sys

from PySide6.QtCore import QOperatingSystemVersion, QUrl
from PySide6.QtGui import QDesktopServices


_PANES = {
    'accessibility': 'Privacy_Accessibility',
    'screenCapture': 'Privacy_ScreenCapture',
}


def _preflight(framework, symbol):
    try:
        library = ctypes.CDLL(f'/System/Library/Frameworks/{framework}.framework/{framework}')
        check = getattr(library, symbol)
        check.argtypes = []
        check.restype = ctypes.c_bool
        return 'granted' if check() else 'missing'
    except (AttributeError, OSError):
        # A missing API is not evidence that the user refused permission.
        return 'unknown'


def check_permissions():
    if sys.platform != 'darwin':
        return {}
    # Use the same checks as the native CUA adapter, in the responsible host
    # process. Never launch a probe from an unrelated shell or read the TCC DB.
    return {
        'accessibility': _preflight('ApplicationServices', 'AXIsProcessTrusted'),
        'screenCapture': (_preflight('CoreGraphics', 'CGPreflightScreenCaptureAccess')
                          if QOperatingSystemVersion.current().majorVersion() >= 14 else 'unsupported'),
    }


def open_settings(permission):
    pane = _PANES.get(permission)
    if sys.platform != 'darwin' or not pane:
        return False
    return QDesktopServices.openUrl(QUrl('x-apple.systempreferences:com.apple.preference.security?' + pane))
