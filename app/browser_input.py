"""Input for the embedded WebView2 surface only, independent of DOM origin."""
import ctypes
from ctypes import wintypes
import sys


_KEYS = {
    'Enter': 0x0D, 'Escape': 0x1B, 'Tab': 0x09, 'Backspace': 0x08, 'Delete': 0x2E,
    'ArrowLeft': 0x25, 'ArrowRight': 0x27, 'ArrowUp': 0x26, 'ArrowDown': 0x28,
    'Home': 0x24, 'End': 0x23, 'PageUp': 0x21, 'PageDown': 0x22, 'Space': 0x20,
}


def send_input(view, params):
    if sys.platform != 'win32':
        raise ValueError('Viewport input requires Windows WebView2. Use DOM refs or authorized computer_use.')
    # As in PageCapture, WindowContainer.window is this tab's native surface.
    # Never use the desktop cursor, system keyboard, clipboard or foreground HWND.
    window = view.property('window')
    if not window or not window.isVisible():
        raise ValueError('Browser surface unavailable.')
    user = ctypes.WinDLL('user32')
    user.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
    user.FindWindowExW.restype = wintypes.HWND
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    user.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
    hwnd = wintypes.HWND(int(window.winId()))
    if not hwnd:
        raise ValueError('Browser surface unavailable.')
    # WebView2 hosts the renderer under these two child windows. A missing
    # parent must never be passed to FindWindowExW (that searches the desktop).
    for name in ('Chrome_WidgetWin_0', 'Chrome_WidgetWin_1'):
        child = user.FindWindowExW(hwnd, None, name, None)
        if not child:
            raise ValueError('WebView2 input surface unavailable.')
        hwnd = wintypes.HWND(child)
    rect = wintypes.RECT()
    if not user.IsWindowVisible(hwnd) or not user.GetClientRect(hwnd, ctypes.byref(rect)):
        raise ValueError('WebView2 input surface unavailable.')

    def post(message, wparam, lparam):
        if not user.PostMessageW(hwnd, message, wparam, lparam):
            raise ValueError('WebView2 input interrupted. Check the current page.')

    action = params.get('action')
    if action == 'click':
        x, y = params.get('x'), params.get('y')
        if (type(x) is not int or type(y) is not int or not 0 <= x < min(rect.right, 32768)
                or not 0 <= y < min(rect.bottom, 32768)):
            raise ValueError('Use viewport PNG pixel coordinates inside the embedded browser.')
        point = x | (y << 16)
        post(0x0007, 0, 0)  # WM_SETFOCUS
        post(0x0200, 0, point)  # WM_MOUSEMOVE
        post(0x0201, 1, point)  # WM_LBUTTONDOWN
        post(0x0202, 0, point)  # WM_LBUTTONUP
        return dict(x=x, y=y, width=rect.right, height=rect.bottom)
    if action == 'type':
        text = params.get('text')
        if not isinstance(text, str) or not 0 < len(text) <= 2048 or '\0' in text:
            raise ValueError('Use 1–2048 characters for browser typing.')
        # WebView2 can retain DOM focus in a frame while Qt owns keyboard
        # focus. Notify the renderer locally without activating a window.
        post(0x0007, 0, 0)  # WM_SETFOCUS
        for unit in memoryview(text.replace('\r\n', '\n').replace('\n', '\r').encode('utf-16-le')).cast('H'):
            post(0x0102, unit, 1)  # WM_CHAR
    elif action == 'press' and params.get('key') in _KEYS:
        key = _KEYS[params['key']]
        flags = 1 | (user.MapVirtualKeyW(key, 0) << 16)
        if 0x21 <= key <= 0x2E:
            flags |= 1 << 24
        post(0x0007, 0, 0)  # WM_SETFOCUS
        post(0x0100, key, flags)  # WM_KEYDOWN
        post(0x0101, key, flags | 0xC0000000)  # WM_KEYUP
    else:
        raise ValueError('Unsupported browser input.')
    return None
