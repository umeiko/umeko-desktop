"""Remember which server file a local preview copy came from.

Remote previews are copies in ``<data dir>/cache/remote-previews/<digest>/``.
The digest cannot be turned back into the server path, so the executor records
each copy here when it writes one. The preview pane then shows
``host:server path`` and the truncation state instead of the cache path, and
"open the full file" downloads the server file instead of opening the copy.
"""
from __future__ import annotations

import os
import threading

_lock = threading.Lock()
_copies: dict[str, dict] = {}
_LIMIT = 2000


def _key(path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def preview_limit(name: str) -> int:
    """Bytes to fetch for previewing ``name`` in the document pane.

    The pane reads plain text, logs and code (except HTML/SVG, which it may
    render) only up to ``document_preview.READ_LIMIT`` of a local file, so
    fetching more of a server file only makes the user wait. Markdown, HTML,
    PDF, sheets and images are shown from the whole file: up to the 10 MiB
    preview limit (VS Code uses 10 MB as its remote large-file limit).
    """
    from pathlib import Path
    from .document_preview import READ_LIMIT, document_kind
    from .workspace_executor import MAX_PREVIEW_BYTES
    kind = document_kind(str(name or ''), '')
    suffix = Path(str(name or '')).suffix.lower()
    if kind == 'text' or (kind == 'code' and suffix not in ('.html', '.htm', '.svg')):
        return READ_LIMIT
    return MAX_PREVIEW_BYTES


def size_text(value) -> str:
    """``256 KiB`` / ``10 MiB`` for the truncation note."""
    size = max(0, int(value or 0))
    if size >= 1024 * 1024:
        number = size / (1024 * 1024)
        return (f'{number:.0f}' if number == int(number) else f'{number:.1f}') + ' MiB'
    number = size / 1024
    return (f'{number:.0f}' if number == int(number) else f'{number:.1f}') + ' KiB'


def remember(local_path, remote: dict, server_path: str, *, display: str, truncated: bool, size) -> None:
    try:
        shown = os.path.getsize(local_path)
    except OSError:
        shown = 0
    info = {
        'remote': {key: remote.get(key, '') for key in ('environment', 'host', 'platform', 'remotePath')},
        'serverPath': server_path,
        'display': display,
        'truncated': bool(truncated),
        'size': int(size or 0),
        'shown': size_text(shown),
    }
    with _lock:
        _copies.pop(_key(local_path), None)
        _copies[_key(local_path)] = info
        while len(_copies) > _LIMIT:
            _copies.pop(next(iter(_copies)))


def lookup(local_path) -> dict | None:
    if not local_path:
        return None
    with _lock:
        info = _copies.get(_key(local_path))
    return {**info, 'remote': dict(info['remote'])} if info else None
