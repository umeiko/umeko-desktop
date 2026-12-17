"""Optional zero-GIL Rust acceleration (`umeko-core`) loaded via ctypes.

Works identically on Windows (`umeko_core.dll`), macOS (`libumeko_core.dylib`),
and Linux (`libumeko_core.so`). Every ctypes CDLL call releases the Python GIL
while Rust executes. Falls back cleanly to None if the library is not built,
disabled, fails to load, or trips a runtime error.
"""
from __future__ import annotations

import ctypes
from functools import lru_cache
import json
import os
from pathlib import Path
import struct
import sys
import threading

from . import native_diagnostics


LIBRARY_NAME = ('umeko_core.dll' if sys.platform == 'win32' else
                'libumeko_core.dylib' if sys.platform == 'darwin' else 'libumeko_core.so')

HIGHLIGHT_GROUPS = (
    'keyword', 'string', 'comment', 'number', 'name', 'type', 'operator', 'deleted', 'inserted',
)
_KNOWN_LANGUAGES = frozenset((
    'python', 'javascript', 'typescript', 'json', 'yaml', 'bash', 'powershell',
    'c', 'cpp', 'csharp', 'java', 'go', 'rust', 'sql', 'html', 'xml', 'css', 'diff',
))
DIFF_KINDS = ('', 'add', 'del', 'hunk')
_HIGHLIGHT_SPAN_STRUCT = struct.Struct('<IIIB3x')
_LINK_SPAN_STRUCT = struct.Struct('<IIIIBB2x')
_FENCED_RANGE_STRUCT = struct.Struct('<IIII')
_DIFF_LINE_STRUCT = struct.Struct('<IB3x')

_FALLBACK_LOCK = threading.Lock()
_RUNTIME_DISABLED = False
_LOADED_PATH = ''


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


class _BytesView(ctypes.Structure):
    _fields_ = [
        ('handle', ctypes.c_void_p),
        ('data', ctypes.c_void_p),
        ('len', ctypes.c_size_t),
    ]


class _DiffView(ctypes.Structure):
    _fields_ = [
        ('handle', ctypes.c_void_p),
        ('lines', ctypes.c_void_p),
        ('count', ctypes.c_size_t),
    ]


def _library_path() -> Path:
    bundle = getattr(sys, '_MEIPASS', None)
    if bundle:
        directory = Path(bundle) / 'umeko-core'
    else:
        override = os.environ.get('UMEKO_CORE_RUNTIME_DIR')
        directory = Path(override) if override else Path(__file__).resolve().parents[1] / 'build/umeko-core'
    return directory / LIBRARY_NAME


def _trip_runtime_fallback(op: str, reason: str, detail: str = '') -> None:
    global _RUNTIME_DISABLED
    with _FALLBACK_LOCK:
        _RUNTIME_DISABLED = True
        path = _LOADED_PATH or str(_library_path())
    _library.cache_clear()
    native_diagnostics.record_fallback(
        'umeko-core',
        stage='runtime',
        path=path,
        reason=f'{op}: {reason}',
        detail=detail,
    )


def _encode_utf8(text: str) -> bytes | None:
    try:
        return text.encode('utf-8')
    except UnicodeEncodeError:
        return None


@lru_cache(maxsize=1)
def _library():
    global _LOADED_PATH
    if _RUNTIME_DISABLED:
        return None
    path = _library_path()
    if os.environ.get('UMEKO_DISABLE_NATIVE_CORE') == '1':
        native_diagnostics.record_fallback(
            'umeko-core',
            stage='disabled',
            path=path,
            reason='Disabled by environment variable UMEKO_DISABLE_NATIVE_CORE=1',
            increment_failures=False,
        )
        return None
    if not path.is_file():
        native_diagnostics.record_fallback(
            'umeko-core',
            stage='missing',
            path=path,
            reason='Native library not found',
            detail=f'Expected path: {path}',
            increment_failures=False,
        )
        return None
    resolved = path.resolve()
    try:
        lib = ctypes.CDLL(str(resolved))
    except OSError as exc:
        native_diagnostics.record_fallback(
            'umeko-core',
            stage='load',
            path=resolved,
            reason=f'{type(exc).__name__}: {exc}',
            detail=f'Failed to load shared library from {resolved}',
        )
        return None
    try:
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

        has_markdown = hasattr(lib, 'umeko_core_split_blocks')
        if has_markdown:
            lib.umeko_core_split_blocks.argtypes = [
                ctypes.c_char_p, ctypes.c_size_t, ctypes.c_bool, ctypes.c_bool, ctypes.POINTER(_BytesView),
            ]
            lib.umeko_core_split_blocks.restype = ctypes.c_bool
            lib.umeko_core_render_markdown_html.argtypes = [
                ctypes.c_char_p, ctypes.c_size_t, ctypes.c_bool, ctypes.c_uint32, ctypes.POINTER(_BytesView),
            ]
            lib.umeko_core_render_markdown_html.restype = ctypes.c_bool
            if hasattr(lib, 'umeko_core_title'):
                lib.umeko_core_title.argtypes = [
                    ctypes.c_char_p, ctypes.c_size_t, ctypes.c_bool, ctypes.POINTER(_BytesView),
                ]
                lib.umeko_core_title.restype = ctypes.c_bool
            lib.umeko_core_bytes_free.argtypes = [ctypes.c_void_p]
            lib.umeko_core_bytes_free.restype = None
            lib.umeko_core_is_code_path.argtypes = [ctypes.c_char_p, ctypes.c_size_t]
            lib.umeko_core_is_code_path.restype = ctypes.c_bool
            lib.umeko_core_classify_diff_lines.argtypes = [
                ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(_DiffView),
            ]
            lib.umeko_core_classify_diff_lines.restype = ctypes.c_bool
            lib.umeko_core_diff_free.argtypes = [ctypes.c_void_p]
            lib.umeko_core_diff_free.restype = None
    except AttributeError as exc:
        native_diagnostics.record_fallback(
            'umeko-core',
            stage='symbol',
            path=resolved,
            reason=f'Missing FFI symbol: {exc}',
            detail='Library ABI does not match expected umeko-core exports',
        )
        return None
    _LOADED_PATH = str(resolved)
    native_diagnostics.record_ok(
        'umeko-core',
        path=resolved,
        detail='Loaded (all FFI symbols bound)' if has_markdown else 'Loaded (core symbols bound; markdown exports absent)',
    )
    return lib


def available() -> bool:
    return _library() is not None


def reset_cache() -> None:
    global _RUNTIME_DISABLED, _LOADED_PATH
    with _FALLBACK_LOCK:
        _RUNTIME_DISABLED = False
        _LOADED_PATH = ''
    _library.cache_clear()
    native_diagnostics.reset('umeko-core')


def highlight(text: str, language: str, max_spans: int):
    """Return `(lines_dict, span_count, utf8_len)` or `None` if unavailable/unsupported."""
    lib = _library()
    if lib is None:
        return None
    src = _encode_utf8(text)
    if src is None:
        return None
    lang = language.encode('ascii', 'ignore')
    view = _HighlightView()
    try:
        ok = lib.umeko_core_highlight(src, len(src), lang, len(lang), max_spans, ctypes.byref(view))
    except (OSError, ValueError, TypeError, ctypes.ArgumentError) as exc:
        _trip_runtime_fallback('highlight', f'{type(exc).__name__}: {exc}', f'lang={language}, text_len={len(text)}')
        return None
    if not ok:
        if language in _KNOWN_LANGUAGES:
            _trip_runtime_fallback('highlight', 'Rust FFI call returned false', f'lang={language}, text_len={len(text)}')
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
    except (OSError, ValueError, IndexError, struct.error) as exc:
        _trip_runtime_fallback('highlight', f'{type(exc).__name__}: {exc}', f'lang={language}, text_len={len(text)}')
        return None
    finally:
        if view.handle:
            try:
                lib.umeko_core_highlight_free(view.handle)
            except OSError:
                pass


def fenced_ranges(text: str):
    """Return list of `(char_start, char_end, utf16_start, utf16_end)` or `None`."""
    lib = _library()
    if lib is None:
        return None
    src = _encode_utf8(text)
    if src is None:
        return None
    view = _FencedView()
    try:
        ok = lib.umeko_core_fenced_ranges(src, len(src), ctypes.byref(view))
    except (OSError, ValueError, TypeError, ctypes.ArgumentError) as exc:
        _trip_runtime_fallback('fenced_ranges', f'{type(exc).__name__}: {exc}', f'text_len={len(text)}')
        return None
    if not ok:
        _trip_runtime_fallback('fenced_ranges', 'Rust FFI call returned false', f'text_len={len(text)}')
        return None
    try:
        if view.count == 0:
            return []
        raw = ctypes.string_at(view.ranges, view.count * _FENCED_RANGE_STRUCT.size)
        return list(_FENCED_RANGE_STRUCT.iter_unpack(raw))
    except (OSError, ValueError, struct.error) as exc:
        _trip_runtime_fallback('fenced_ranges', f'{type(exc).__name__}: {exc}', f'text_len={len(text)}')
        return None
    finally:
        if view.handle:
            try:
                lib.umeko_core_fenced_free(view.handle)
            except OSError:
                pass


def scan_links(text: str):
    """Return list of `(char_start, char_end, utf16_start, utf16_end, implicit_https, needs_idna)` or `None`."""
    lib = _library()
    if lib is None:
        return None
    src = _encode_utf8(text)
    if src is None:
        return None
    view = _LinkView()
    try:
        ok = lib.umeko_core_scan_links(src, len(src), ctypes.byref(view))
    except (OSError, ValueError, TypeError, ctypes.ArgumentError) as exc:
        _trip_runtime_fallback('scan_links', f'{type(exc).__name__}: {exc}', f'text_len={len(text)}')
        return None
    if not ok:
        _trip_runtime_fallback('scan_links', 'Rust FFI call returned false', f'text_len={len(text)}')
        return None
    try:
        if view.count == 0:
            return []
        raw = ctypes.string_at(view.spans, view.count * _LINK_SPAN_STRUCT.size)
        return list(_LINK_SPAN_STRUCT.iter_unpack(raw))
    except (OSError, ValueError, struct.error) as exc:
        _trip_runtime_fallback('scan_links', f'{type(exc).__name__}: {exc}', f'text_len={len(text)}')
        return None
    finally:
        if view.handle:
            try:
                lib.umeko_core_links_free(view.handle)
            except OSError:
                pass


def split_blocks(text: str, markdown: bool = True, compact: bool = False):
    """Split Markdown into prose & fenced code blocks in Rust, or None if unavailable."""
    lib = _library()
    if lib is None or not hasattr(lib, 'umeko_core_split_blocks'):
        return None
    src = _encode_utf8(text)
    if src is None:
        return None
    view = _BytesView()
    try:
        ok = lib.umeko_core_split_blocks(src, len(src), bool(markdown), bool(compact), ctypes.byref(view))
    except (OSError, ValueError, TypeError, ctypes.ArgumentError) as exc:
        _trip_runtime_fallback('split_blocks', f'{type(exc).__name__}: {exc}', f'text_len={len(text)}')
        return None
    if not ok:
        _trip_runtime_fallback('split_blocks', 'Rust FFI call returned false', f'text_len={len(text)}')
        return None
    try:
        if view.len == 0:
            return []
        raw = ctypes.string_at(view.data, view.len).decode('utf-8')
        return json.loads(raw)
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        _trip_runtime_fallback('split_blocks', f'{type(exc).__name__}: {exc}', f'text_len={len(text)}')
        return None
    finally:
        if view.handle:
            try:
                lib.umeko_core_bytes_free(view.handle)
            except OSError:
                pass


def conversation_title(text, *, output=False):
    lib = _library()
    src = _encode_utf8(text)
    if src is None or lib is None or not hasattr(lib, 'umeko_core_title'):
        return ''
    view = _BytesView()
    try:
        if lib.umeko_core_title(src, len(src), output, ctypes.byref(view)):
            return ctypes.string_at(view.data, view.len).decode('utf-8')
        return ''
    finally:
        if view.handle:
            lib.umeko_core_bytes_free(view.handle)


def render_markdown_html(text: str, dark: bool = False, base_px: int = 13):
    """Compile CommonMark/GFM Markdown directly to Qt RichText HTML in Rust, or None."""
    lib = _library()
    if lib is None or not hasattr(lib, 'umeko_core_render_markdown_html'):
        return None
    src = _encode_utf8(text)
    if src is None:
        return None
    view = _BytesView()
    try:
        ok = lib.umeko_core_render_markdown_html(src, len(src), bool(dark), max(10, int(base_px)), ctypes.byref(view))
    except (OSError, ValueError, TypeError, ctypes.ArgumentError) as exc:
        _trip_runtime_fallback('render_markdown_html', f'{type(exc).__name__}: {exc}', f'text_len={len(text)}')
        return None
    if not ok:
        _trip_runtime_fallback('render_markdown_html', 'Rust FFI call returned false', f'text_len={len(text)}')
        return None
    try:
        return ctypes.string_at(view.data, view.len).decode('utf-8')
    except (OSError, UnicodeDecodeError) as exc:
        _trip_runtime_fallback('render_markdown_html', f'{type(exc).__name__}: {exc}', f'text_len={len(text)}')
        return None
    finally:
        if view.handle:
            try:
                lib.umeko_core_bytes_free(view.handle)
            except OSError:
                pass


def is_code_path(text: str):
    """Pure syntax check for workspace file paths inside inline code in Rust, or None."""
    lib = _library()
    if lib is None or not hasattr(lib, 'umeko_core_is_code_path'):
        return None
    src = _encode_utf8(text)
    if src is None:
        return None
    try:
        return bool(lib.umeko_core_is_code_path(src, len(src)))
    except (OSError, ValueError, TypeError, ctypes.ArgumentError) as exc:
        _trip_runtime_fallback('is_code_path', f'{type(exc).__name__}: {exc}', f'text_len={len(text)}')
        return None


def classify_diff_lines(text: str):
    """Return list of `(line_index, kind_str)` for diff blocks in Rust, or None."""
    lib = _library()
    if lib is None or not hasattr(lib, 'umeko_core_classify_diff_lines'):
        return None
    src = _encode_utf8(text)
    if src is None:
        return None
    view = _DiffView()
    try:
        ok = lib.umeko_core_classify_diff_lines(src, len(src), ctypes.byref(view))
    except (OSError, ValueError, TypeError, ctypes.ArgumentError) as exc:
        _trip_runtime_fallback('classify_diff_lines', f'{type(exc).__name__}: {exc}', f'text_len={len(text)}')
        return None
    if not ok:
        _trip_runtime_fallback('classify_diff_lines', 'Rust FFI call returned false', f'text_len={len(text)}')
        return None
    try:
        if view.count == 0:
            return []
        raw = ctypes.string_at(view.lines, view.count * _DIFF_LINE_STRUCT.size)
        kinds = DIFF_KINDS
        return [(line, kinds[k]) for line, k in _DIFF_LINE_STRUCT.iter_unpack(raw)]
    except (OSError, ValueError, IndexError, struct.error) as exc:
        _trip_runtime_fallback('classify_diff_lines', f'{type(exc).__name__}: {exc}', f'text_len={len(text)}')
        return None
    finally:
        if view.handle:
            try:
                lib.umeko_core_diff_free(view.handle)
            except OSError:
                pass
