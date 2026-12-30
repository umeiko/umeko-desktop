"""Small Win32 splash with its own message pump, independent of Qt startup."""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes as w
from contextlib import ExitStack
import math
import time


def _api(library, name, result, *args):
    function = getattr(library, name)
    function.restype = result
    function.argtypes = args
    return function


def display(icon, finished):
    user = ct.WinDLL('user32', use_last_error=True)
    gdi = ct.WinDLL('gdi32', use_last_error=True)
    handle, integer, string = w.HANDLE, ct.c_int, w.LPCWSTR
    create = _api(user, 'CreateWindowExW', handle, w.DWORD, string, string, w.DWORD,
                  integer, integer, integer, integer, handle, handle, handle, w.LPVOID)
    load = _api(user, 'LoadImageW', handle, handle, string, w.UINT, integer, integer, w.UINT)
    font = _api(gdi, 'CreateFontW', handle, *([integer] * 5), *([w.DWORD] * 8), string)
    select = _api(gdi, 'SelectObject', handle, handle, handle)
    delete = _api(gdi, 'DeleteObject', w.BOOL, handle)
    region = _api(gdi, 'CreateRoundRectRgn', handle, *([integer] * 6))
    rounded = _api(gdi, 'RoundRect', w.BOOL, handle, *([integer] * 6))
    brush = _api(gdi, 'SetDCBrushColor', w.DWORD, handle, w.DWORD)
    copy = _api(gdi, 'BitBlt', w.BOOL, handle, integer, integer, integer, integer,
                handle, integer, integer, w.DWORD)

    # Don't change the process DPI mode that Qt will select on the main thread.
    _api(user, 'SetThreadDpiAwarenessContext', handle, handle)(-4)
    dpi = user.GetDpiForSystem()

    def px(value):
        return round(value * dpi / 96)

    area = w.RECT()
    if not user.SystemParametersInfoW(0x0030, 0, ct.byref(area), 0):  # SPI_GETWORKAREA
        return
    width, height, radius = px(280), px(132), px(28)
    x, y = (area.left + area.right - width) // 2, (area.top + area.bottom - height) // 2

    with ExitStack() as cleanup:
        def owned(value, release):
            if not value:
                raise ct.WinError(ct.get_last_error())
            cleanup.callback(release, value)
            return value

        # A non-activating tool window stays out of Alt+Tab and the taskbar.
        hwnd = owned(create(0x08000080, 'STATIC', 'Umeko', 0x80000000, x, y, width, height,
                            None, None, None, None), _api(user, 'DestroyWindow', w.BOOL, handle))
        clip = region(0, 0, width + 1, height + 1, radius, radius)
        if clip and not _api(user, 'SetWindowRgn', integer, handle, handle, w.BOOL)(hwnd, clip, False):
            delete(clip)  # On success the system takes ownership.
        target = owned(_api(user, 'GetDC', handle, handle)(hwnd),
                       lambda dc: _api(user, 'ReleaseDC', integer, handle, handle)(hwnd, dc))
        dc = owned(_api(gdi, 'CreateCompatibleDC', handle, handle)(target),
                   _api(gdi, 'DeleteDC', w.BOOL, handle))
        bitmap = owned(_api(gdi, 'CreateCompatibleBitmap', handle, handle, integer, integer)(
            target, width, height), delete)
        cleanup.callback(select, dc, select(dc, bitmap))
        logo = owned(load(None, str(icon), 1, px(64), px(64), 0x10),  # IMAGE_ICON, LR_LOADFROMFILE
                     _api(user, 'DestroyIcon', w.BOOL, handle))
        title = owned(font(-px(34), 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 5, 0, 'Segoe UI'), delete)
        cleanup.callback(select, dc, select(dc, title))
        stock = _api(gdi, 'GetStockObject', handle, integer)
        select(dc, stock(8))   # NULL_PEN
        select(dc, stock(18))  # DC_BRUSH
        # GDI COLORREF values are BGR.
        brush(dc, 0xF1E6DC)
        rounded(dc, 0, 0, width + 1, height + 1, radius, radius)
        brush(dc, 0xFFFFFF)
        rounded(dc, 1, 1, width, height, radius, radius)
        _api(user, 'DrawIconEx', w.BOOL, handle, integer, integer, handle, integer, integer,
             w.UINT, handle, w.UINT)(dc, px(43), px(21), logo, px(64), px(64), 0, None, 3)
        _api(gdi, 'SetTextColor', w.DWORD, handle, w.DWORD)(dc, 0x392316)
        label = w.RECT(px(118), px(21), width, px(85))
        _api(user, 'DrawTextW', integer, handle, string, integer, w.LPRECT, w.UINT)(
            dc, 'Umeko', -1, ct.byref(label), 0x24)  # DT_SINGLELINE | DT_VCENTER

        show = _api(user, 'ShowWindow', w.BOOL, handle, integer)
        message = w.MSG()
        start = time.monotonic()
        if finished.is_set():
            return
        show(hwnd, 4)  # SW_SHOWNOACTIVATE
        while not finished.is_set():
            while user.PeekMessageW(ct.byref(message), None, 0, 0, 1):
                if message.message in (0x0010, 0x0012):  # WM_CLOSE, WM_QUIT
                    return
                user.DispatchMessageW(ct.byref(message))
            # Indeterminate: no estimate of the remaining load time.
            offset = px(67 * (1 - math.cos((time.monotonic() - start) * math.tau / 1.8)))
            brush(dc, 0xFDEFE9)
            rounded(dc, px(50), px(99), px(230), px(103), px(4), px(4))
            brush(dc, 0xF66C3B)
            rounded(dc, px(50) + offset, px(99), px(96) + offset, px(103), px(4), px(4))
            copy(target, 0, 0, width, height, dc, 0, 0, 0x00CC0020)  # SRCCOPY
            finished.wait(1 / 30)
