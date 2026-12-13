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


def remember(local_path, remote: dict, server_path: str, *, display: str, truncated: bool, size) -> None:
    info = {
        'remote': {key: remote.get(key, '') for key in ('environment', 'host', 'platform', 'remotePath')},
        'serverPath': server_path,
        'display': display,
        'truncated': bool(truncated),
        'size': int(size or 0),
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
