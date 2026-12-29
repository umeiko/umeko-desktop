"""Optional zero-GIL Rust acceleration (`umeko-core`) loaded via ctypes.

Works identically on Windows (`umeko_core.dll`), macOS (`libumeko_core.dylib`),
and Linux (`libumeko_core.so`). Every ctypes CDLL call releases the Python GIL
while Rust executes. Falls back cleanly to None if the library is not built,
disabled, fails to load, or trips a runtime error.
"""
from __future__ import annotations

from array import array
import ctypes
from functools import lru_cache, wraps
import json
import os
from pathlib import Path
import re
import struct
import sys
import threading
import unicodedata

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
        if hasattr(lib, 'umeko_core_highlight_window'):
            lib.umeko_core_highlight_window.argtypes = [
                *lib.umeko_core_highlight.argtypes[:-1], ctypes.c_uint32, ctypes.POINTER(_HighlightView),
            ]
            lib.umeko_core_highlight_window.restype = ctypes.c_bool
        lib.umeko_core_highlight_free.argtypes = [ctypes.c_void_p]
        lib.umeko_core_highlight_free.restype = None
        # Older packaged libraries still provide the lexer but not paging.
        if hasattr(lib, 'umeko_core_source_pages'):
            lib.umeko_core_source_pages.argtypes = [
                ctypes.c_char_p, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t,
                ctypes.c_size_t, ctypes.POINTER(ctypes.c_uint32), ctypes.c_size_t,
            ]
            lib.umeko_core_source_pages.restype = ctypes.c_size_t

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


def _optional_text_operation(operation):
    """Fail over in this request, before a worker can cache a blank result."""
    @wraps(operation)
    def guarded(text, *args, **kwargs):
        if _RUNTIME_DISABLED:
            return None
        try:
            return operation(text, *args, **kwargs)
        except Exception as exc:
            _trip_runtime_fallback(operation.__name__, f'{type(exc).__name__}: {exc}', f'text_len={len(text)}')
            return None
    return guarded


@_optional_text_operation
def source_pages(text: str, page_chars: int, page_lines: int, line_chars: int):
    """Return validated exclusive character offsets, or None for Python paging."""
    lib = _library()
    if not text or lib is None or not hasattr(lib, 'umeko_core_source_pages'):
        return None
    src = _encode_utf8(text)
    if src is None:
        return None
    # Even when a short page ends just before an oversized line, two
    # adjacent pages cover at least one full page of single-character lines.
    capacity = min(len(text), 2 * (len(text) // min(page_lines, line_chars) + 1))
    buffer = (ctypes.c_uint32 * capacity)()
    count = lib.umeko_core_source_pages(src, len(src), page_chars, page_lines, line_chars, buffer, capacity)
    if not 0 < count <= capacity or buffer[count - 1] != len(text):
        raise ValueError('Incomplete source page index')
    ends = array('I')
    previous = 0
    for i in range(count):
        end = buffer[i]
        if not previous < end <= previous + page_chars:
            raise ValueError('Invalid source page offset')
        ends.append(end)
        previous = end
    return ends


@_optional_text_operation
def highlight(text: str, language: str, max_spans: int, skip_lines: int = 0):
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
        args = (src, len(src), lang, len(lang), max_spans)
        if skip_lines and hasattr(lib, 'umeko_core_highlight_window'):
            ok = lib.umeko_core_highlight_window(*args, skip_lines, ctypes.byref(view))
        else:
            ok = lib.umeko_core_highlight(*args, ctypes.byref(view))
        if not ok:
            if language in _KNOWN_LANGUAGES:
                raise RuntimeError(f'Rust FFI call returned false (lang={language})')
            return None
        if view.overflow:
            return None  # Retry this block in Python without disabling other blocks.
        if view.count == 0:
            return {}, 0, len(src)
        if not view.spans or view.count > max_spans:
            raise ValueError('Invalid highlight span buffer')
        raw = ctypes.string_at(view.spans, view.count * _HIGHLIGHT_SPAN_STRUCT.size)
        groups = HIGHLIGHT_GROUPS
        source = text.split('\n')[skip_lines:]
        widths = [len(row) if row.isascii() else len(row.encode('utf-16-le')) // 2 for row in source]
        lines: dict[int, list[tuple[int, int, str]]] = {}
        count = 0
        for line, start, length, group_id in _HIGHLIGHT_SPAN_STRUCT.iter_unpack(raw):
            if line < skip_lines:  # Older libraries return the context too.
                continue
            line -= skip_lines
            count += 1
            if not length or start + length > widths[line]:
                raise ValueError('Invalid highlight span range')
            bucket = lines.get(line)
            item = (start, length, groups[group_id])
            if bucket is None:
                lines[line] = [item]
            else:
                bucket.append(item)
        return lines, count, len(src)
    finally:
        if view.handle:
            lib.umeko_core_highlight_free(view.handle)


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


_TITLE_QUOTE_CHARS = frozenset('"\'\u201c\u201d\u2018\u2019\u300c\u300d')
_TITLE_FORBIDDEN = frozenset('<>`{}[]。？?')
_THINK_BLOCK_RE = re.compile(r'<think>.*?</think>', re.ASCII | re.IGNORECASE | re.DOTALL)
_THINK_OPEN_RE = re.compile(r'<think>', re.ASCII | re.IGNORECASE)
_TITLE_REFUSAL_PREFIXES = (
    'sorry',
    'i cannot',
    'i can\u2019t',
    "i can't",
    'i am unable',
    'as an ai',
    'sure',
    'here is',
    "here's",
    'ignore ',
    '抱歉',
    '对不起',
    '我无法',
    '我不能',
    '无法生成',
    '好的',
    '当然',
    '以下是',
    '忽略',
)


def _strip_title_quotes_and_ws(value: str) -> str:
    start = 0
    end = len(value)
    while start < end and (value[start].isspace() or value[start] in _TITLE_QUOTE_CHARS):
        start += 1
    while end > start and (value[end - 1].isspace() or value[end - 1] in _TITLE_QUOTE_CHARS):
        end -= 1
    return value[start:end]


def _python_conversation_title(text: str, *, output: bool = False) -> str:
    if not isinstance(text, str):
        return ''
    if not output:
        trimmed = text.strip()
        if trimmed.startswith('!'):
            return ''
        if trimmed.startswith('/'):
            rest = trimmed[1:]
            parts = rest.split()
            name = parts[0] if parts else ''
            if rest.startswith(name) and name and all(
                ch.isascii() and (ch.isalnum() or ch in '_-') for ch in name
            ):
                return ''
        return ' '.join(trimmed[:1000].split())

    cleaned = _THINK_BLOCK_RE.sub('', text)
    if _THINK_OPEN_RE.search(cleaned):
        return ''
    value = cleaned.strip()
    if not value or '\n' in value:
        return ''
    value = _strip_title_quotes_and_ws(value)
    colon_idx = min(
        (idx for sep in (':', '：') if (idx := value.find(sep)) >= 0),
        default=-1,
    )
    if colon_idx >= 0:
        label = value[:colon_idx].strip()
        if label.isascii() and label.lower() == 'title' or label == '标题':
            value = _strip_title_quotes_and_ws(value[colon_idx + 1:])
    lower = value.lower()
    if (
        not any(ch.isalnum() for ch in value)
        or any(unicodedata.category(ch) == 'Cc' for ch in value)
        or value.startswith(('/', '!', '#', '-', '*'))
        or any(ch in _TITLE_FORBIDDEN for ch in value)
        or len(value.split()) > 7
        or lower in ('none', 'null', 'yes', 'no', 'ok')
        or any(lower.startswith(prefix) for prefix in _TITLE_REFUSAL_PREFIXES)
    ):
        return ''
    return value.rstrip('.')[:100]


def conversation_title(text, *, output=False):
    if not isinstance(text, str):
        return ''
    lib = _library()
    src = _encode_utf8(text)
    if src is None:
        return ''
    if lib is None or not hasattr(lib, 'umeko_core_title'):
        return _python_conversation_title(text, output=output)
    view = _BytesView()
    try:
        if lib.umeko_core_title(src, len(src), output, ctypes.byref(view)):
            return ctypes.string_at(view.data, view.len).decode('utf-8')
        return ''
    except (OSError, ValueError, TypeError, ctypes.ArgumentError, UnicodeDecodeError) as exc:
        _trip_runtime_fallback('conversation_title', f'{type(exc).__name__}: {exc}', f'text_len={len(text)}')
        return _python_conversation_title(text, output=output)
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
