"""Capture only the current embedded WebView. Never sample desktop pixels."""
import ctypes
from ctypes import wintypes
import math
import os
from pathlib import Path
import sys
import uuid

from PySide6.QtCore import QRect, QRunnable, QThreadPool
from PySide6.QtGui import QImage, QPainter


def _webview2_pixels(window):
    if not window or not window.isVisible():
        raise ValueError('Browser surface unavailable.')
    hwnd = wintypes.HWND(int(window.winId()))
    user, gdi = ctypes.WinDLL('user32'), ctypes.WinDLL('gdi32')
    rect = wintypes.RECT()
    pid = wintypes.DWORD()
    user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if (pid.value != os.getpid() or not user.IsWindowVisible(hwnd)
            or not user.GetClientRect(hwnd, ctypes.byref(rect)) or not user.GetParent(hwnd)):
        raise ValueError('Browser surface unavailable.')
    w, h = rect.right, rect.bottom
    if min(w, h) <= 0 or w * h > 16_000_000:
        raise ValueError('Invalid browser viewport size.')
    # All handles in the Win32 GDI API must survive 64-bit Python.
    for func in (user.GetDC, gdi.CreateCompatibleDC, gdi.CreateCompatibleBitmap, gdi.SelectObject):
        func.restype = ctypes.c_void_p
    handle = ctypes.c_void_p
    source = handle(user.GetDC(hwnd))
    dc = handle(gdi.CreateCompatibleDC(source))
    bitmap = handle(gdi.CreateCompatibleBitmap(source, w, h))
    old = handle(gdi.SelectObject(dc, bitmap))
    try:
        if not source or not dc or not bitmap or not old or not user.PrintWindow(hwnd, dc, 3):
            raise ValueError('WebView2 could not capture this page.')
        gdi.SelectObject(dc, old)
        image = QImage.fromHBITMAP(bitmap.value)
        if image.isNull():
            raise ValueError('Empty browser capture.')
        return image
    finally:
        if old:
            gdi.SelectObject(dc, old)
        gdi.DeleteObject(bitmap)
        gdi.DeleteDC(dc)
        user.ReleaseDC(hwnd, source)


if sys.platform == 'darwin':
    from functools import cache
    from itertools import count
    from weakref import WeakValueDictionary

    # WebKit completes on the main thread. Keep the native callback alive but
    # never keep a cancelled capture (or its tab) alive for a late completion.
    _pending = WeakValueDictionary()
    _tokens = count(1)
    _callback = ctypes.CFUNCTYPE(None, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t)

    @_callback
    def _snapshot_ready(token, data, width, height):
        capture = _pending.pop(token, None)
        if capture is not None:
            # Core Graphics owns these bytes only until the callback returns.
            image = QImage()
            if data:
                pixels = (ctypes.c_ubyte * (4 * width * height)).from_address(data)
                image = QImage(pixels, width, height, width * 4, QImage.Format_ARGB32_Premultiplied).copy()
            capture.deliver(image)

    @cache
    def _snapshot_api():
        root = Path(__file__).resolve().parents[1]
        if not getattr(sys, 'frozen', False):
            root /= 'build'
        lib = ctypes.CDLL(str(root / 'webview-support/lib/libumeko_snapshot.dylib'))
        lib.umeko_web_snapshot.argtypes = [ctypes.c_void_p, ctypes.c_uint64, _callback]
        lib.umeko_web_snapshot.restype = ctypes.c_int
        return lib.umeko_web_snapshot


class PageCapture:
    """All coordinates originate in the untrusted page. Bound memory before allocation."""
    def __init__(self):
        self.image = None
        self.tiles = 0

    def grab(self, view, ready):
        if not view or not view.isVisible():
            raise ValueError('Browser surface unavailable.')
        window = view.property('window')
        scale = window.devicePixelRatio() if window else 1
        if min(view.width(), view.height()) <= 0 or view.width() * view.height() * scale ** 2 > 16_000_000:
            raise ValueError('Invalid browser viewport size.')
        self._ready = ready
        # QQuickItem.window() is the app window. Only the WindowContainer
        # property refers to the child native browser surface.
        if sys.platform == 'win32':
            self.deliver(_webview2_pixels(window))
        elif sys.platform == 'darwin':
            if not window or not window.isVisible():
                raise ValueError('Browser surface unavailable.')
            token = next(_tokens)
            _pending[token] = self
            if not _snapshot_api()(int(window.winId()), token, _snapshot_ready):
                _pending.pop(token, None)
                raise ValueError('WebKit could not capture this page.')
        elif sys.platform.startswith('linux'):
            # The Linux plugin renders WebEngine as a child item in the Qt scene.
            self._grab = view.grabToImage()
            if not self._grab:
                raise ValueError('WebEngine could not capture this page.')
            self._grab.data().ready.connect(self._webengine_ready)
        else:
            raise ValueError('Unsupported browser surface.')

    def _webengine_ready(self):
        result, self._grab = self._grab, None
        self.deliver(result.data().image())

    def deliver(self, image):
        ready, self._ready = self._ready, None
        ready(self, image)

    def append(self, image, spec):
        x, y, w, h, left, top, vw, vh = (spec.get(k) for k in
            ('x', 'y', 'width', 'height', 'scrollX', 'scrollY', 'vw', 'vh'))
        if (not all(type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 10_000_000
                    for v in (x, y, w, h, left, top, vw, vh)) or min(vw, vh, w, h) <= 0):
            raise ValueError('Invalid page geometry.')
        sx, sy = image.width() / vw, image.height() / vh
        if not (0.1 <= sx <= 10 and 0.1 <= sy <= 10):
            raise ValueError('Invalid viewport scale.')
        width, height = round(w * sx), round(h * sy)
        if min(width, height) < 1 or max(width, height) > 60000 or width * height > 32000000:
            raise ValueError('Capture exceeds 32 MP or 60000 px. Select a smaller region.')
        geometry = (x, y, w, h, vw, vh, image.size())
        if self.image is None:
            self.geometry = geometry
            self.image = QImage(width, height, QImage.Format_RGB32)
            if self.image.isNull():
                raise ValueError('Failed to allocate browser image.')
            self.image.fill(0xffffff)
            self.col = self.row = 0
        elif self.geometry != geometry:
            raise ValueError('Browser resized during capture.')
        self.tiles += 1
        dx, dy = round((left - x) * sx), round((top - y) * sy)
        if (self.tiles > 48 or dx > self.col + 1 or dy > self.row + 1 or
                dx + image.width() <= self.col or dy + image.height() <= self.row):
            raise ValueError('Page did not scroll to the requested region. Select a smaller area.')
        # Paint only the as-yet uncovered area on a clamped final scroll.
        with QPainter(self.image) as painter:
            painter.setClipRect(QRect(self.col, self.row, width - self.col, height - self.row))
            painter.drawImage(dx, dy, image)
        self.col = dx + image.width()
        if self.col >= width:
            self.col = 0
            self.row = dy + image.height()
        if self.row >= height:
            return {}
        return dict(left=x + self.col / sx, top=y + self.row / sy)

    def save(self, directory, done):
        path = Path(directory) / 'attachments' / 'browser' / (uuid.uuid4().hex + '.png')
        image = self.image

        def write():
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                if image.save(str(path), 'PNG'):
                    done(dict(ok=True, path=str(path), width=image.width(), height=image.height()))
                    return
            except OSError:
                pass
            path.unlink(missing_ok=True)
            done(dict(ok=False, error='Could not save screenshot.'))
        QThreadPool.globalInstance().start(QRunnable.create(write))
