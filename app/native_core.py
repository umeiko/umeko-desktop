"""Optional zero-GIL Rust acceleration (`umeko-core`) loaded via ctypes.

Works identically on Windows (`umeko_core.dll`), macOS (`libumeko_core.dylib`),
and Linux (`libumeko_core.so`). Every ctypes CDLL call releases the Python GIL
while Rust executes. Falls back cleanly to None if the library is not built.
"""
from __future__ import annotations

import ctypes
from functools import lru_cache
import os
from pathlib import Path
import struct
import sys


LIBRARY_NAME = ('umeko_core.dll' if sys.platform == 'win32' else
                'libumeko_core.dylib' if sys.platform == 'darwin' else 'libumeko_core.so')

HIGHLIGHT_GROUPS = (
    'keyword', 'string', 'comment', 'number', 'name', 'type', 'operator', 'deleted', 'inserted',
)
_HIGHLIGHT_SPAN_STRUCT = struct.Struct('<IIIB3x')
_LINK_SPAN_STRUCT = struct.Struct('<IIIIBB2x')
_FENCED_RANGE_STRUCT = struct.Struct('<IIII')


class _HighlightView(ctypes.Structure):
    _fields_ = [
        ('handle', ctypes.c_void_p),
        ('spans', ctypes.c_void_p),
        ('count', ctypes.c_size_t),
        ('overflow', ctypes.c_bool),
    ]


class _LinkView(ctypes.Structure):
    _fields_ = [
        ('handle', ctypes.c_void_p),
        ('spans', ctypes.c_void_p),
        ('count', ctypes.c_size_t),
    ]


class _FencedView(ctypes.Structure):
    _fields_ = [
        ('handle', ctypes.c_void_p),
        ('ranges', ctypes.c_void_p),
        ('count', ctypes.c_size_t),
    ]


@lru_cache(maxsize=1)
def _library():
    if os.environ.get('UMEKO_DISABLE_NATIVE_CORE') == '1':
        return None
    bundle = getattr(sys, '_MEIPASS', None)
    if bundle:
        directory = Path(bundle) / 'umeko-core'
    else:
        override = os.environ.get('UMEKO_CORE_RUNTIME_DIR')
        directory = Path(override) if override else Path(__file__).resolve().parents[1] / 'build/umeko-core'
    path = directory / LIBRARY_NAME
    if not path.is_file():
        return None
    try:
        lib = ctypes.CDLL(str(path.resolve()))
        lib.umeko_core_highlight.argtypes = [
            ctypes.c_char_p, ctypes.c_size_t,
            ctypes.c_char_p, ctypes.c_size_t,
            ctypes.c_size_t, ctypes.POINTER(_HighlightView),
        ]
        lib.umeko_core_highlight.restype = ctypes.c_bool
        lib.umeko_core_highlight_free.argtypes = [ctypes.c_void_p]
        lib.umeko_core_highlight_free.restype = None

        lib.umeko_core_scan_links.argtypes = [
            ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(_LinkView),
        ]
        lib.umeko_core_scan_links.restype = ctypes.c_bool
        lib.umeko_core_links_free.argtypes = [ctypes.c_void_p]
        lib.umeko_core_links_free.restype = None

        lib.umeko_core_fenced_ranges.argtypes = [
            ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(_FencedView),
        ]
        lib.umeko_core_fenced_ranges.restype = ctypes.c_bool
        lib.umeko_core_fenced_free.argtypes = [ctypes.c_void_p]
        lib.umeko_core_fenced_free.restype = None
        return lib
    except (AttributeError, OSError):
        return None


def available() -> bool:
    return _library() is not None


def reset_cache() -> None:
    _library.cache_clear()


def highlight(text: str, language: str, max_spans: int):
    """Return `(lines_dict, span_count, utf8_len)` or `None` if unavailable/unsupported."""
    lib = _library()
    if lib is None:
        return None
    src = text.encode('utf-8')
    lang = language.encode('ascii', 'ignore')
    view = _HighlightView()
    if not lib.umeko_core_highlight(src, len(src), lang, len(lang), max_spans, ctypes.byref(view)):
        return None
    try:
        if view.overflow or view.count == 0:
            return {}, 0, len(src)
        raw = ctypes.string_at(view.spans, view.count * _HIGHLIGHT_SPAN_STRUCT.size)
        groups = HIGHLIGHT_GROUPS
        lines: dict[int, list[tuple[int, int, str]]] = {}
        for line, start, length, group_id in _HIGHLIGHT_SPAN_STRUCT.iter_unpack(raw):
            bucket = lines.get(line)
            item = (start, length, groups[group_id])
            if bucket is None:
                lines[line] = [item]
            else:
                bucket.append(item)
        return lines, view.count, len(src)
    finally:
        lib.umeko_core_highlight_free(view.handle)


def fenced_ranges(text: str):
    """Return list of `(char_start, char_end, utf16_start, utf16_end)` or `None`."""
    lib = _library()
    if lib is None:
        return None
    src = text.encode('utf-8')
    view = _FencedView()
    if not lib.umeko_core_fenced_ranges(src, len(src), ctypes.byref(view)):
        return None
    try:
        if view.count == 0:
            return []
        raw = ctypes.string_at(view.ranges, view.count * _FENCED_RANGE_STRUCT.size)
        return list(_FENCED_RANGE_STRUCT.iter_unpack(raw))
    finally:
        lib.umeko_core_fenced_free(view.handle)


def scan_links(text: str):
    """Return list of `(char_start, char_end, utf16_start, utf16_end, implicit_https, needs_idna)` or `None`."""
    lib = _library()
    if lib is None:
        return None
    src = text.encode('utf-8')
    view = _LinkView()
    if not lib.umeko_core_scan_links(src, len(src), ctypes.byref(view)):
        return None
    try:
        if view.count == 0:
            return []
        raw = ctypes.string_at(view.spans, view.count * _LINK_SPAN_STRUCT.size)
        return list(_LINK_SPAN_STRUCT.iter_unpack(raw))
    finally:
        lib.umeko_core_links_free(view.handle)
