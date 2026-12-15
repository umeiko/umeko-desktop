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
from pathlib import Path

_lock = threading.Lock()
_copies: dict[str, dict] = {}
_LIMIT = 2000

# Same suffixes the chat treats as images (group_chat.IMAGE_SUFFIXES).
IMAGE_SUFFIXES = frozenset(('.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp'))
# Names workspace_executor.MAX_PREVIEW_BYTES; a fixed text so the English UI can translate it.
TRUNCATED_IMAGE_TEXT = '图片超过 10 MiB，无法在查看器中预览'


def _key(path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def is_image_name(name) -> bool:
    return Path(str(name or '')).suffix.lower() in IMAGE_SUFFIXES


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


def chatbox_fields(local_path, kind: str) -> dict:
    """Server identity of a preview copy for ``Controller.chatboxFileInfo``; ``{}`` for other files.

    Same fields as the chat rows of server files (``source``, ``environment``,
    ``host``, ``platform``, ``serverPath``, ``display``), so the image viewer
    shows ``host:server path`` and its menu acts on the server file. A cut
    image copy is never handed to the viewer.
    """
    info = lookup(local_path)
    if not info:
        return {}
    from . import remote_paths
    fields = remote_paths.source_fields(info['remote'], info['serverPath'])
    fields.update(display=info['display'], truncated=info['truncated'], serverBytes=info['size'],
                  copyPath=remote_paths.native_separators(info['serverPath'], fields['platform']))
    if info['truncated'] and (kind == 'image' or is_image_name(info['serverPath'])):
        fields.update(kind='image', preview=False, previewNote=TRUNCATED_IMAGE_TEXT)
    return fields
