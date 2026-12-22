"""Move IMBot's staged files into the bound agent workspace and validate IM_reply paths."""

from pathlib import Path
import re
import stat
from unicodedata import normalize

from .message_attachments import attachment_prompt

DIRECT_WIDGET_ID = 'im-bot'
MAX_FILES = 8
MAX_BYTES = 32 * 1024 * 1024
IMAGE_MIME = {'png': 'image/png', 'jpg': 'image/jpeg', 'gif': 'image/gif', 'webp': 'image/webp'}


def _check_file(path, root, remaining):
    if not path.is_relative_to(root) or path.resolve(strict=True) != path:
        raise ValueError('附件必须在当前全局智能体工作区内，不能使用链接。')
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('附件必须是普通文件。')
    if not 0 < info.st_size <= remaining:
        raise ValueError('不能发送空文件，附件合计不能超过 32 MiB。')
    return remaining - info.st_size


def reply_paths(workspace, items):
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_FILES:
        raise ValueError('每次可发送 1 到 8 个附件。')
    root = Path(workspace).resolve(strict=True)
    paths, remaining = [], MAX_BYTES
    for item in items:
        if not isinstance(item, dict) or set(item) != {'path'}:
            raise ValueError('每个附件只接受 path 参数。')
        name = item['path']
        if (not isinstance(name, str) or not name.strip() or len(name) > 4096 or '\0' in name
                or name.startswith(('//', '\\\\')) or '..' in Path(name).parts or ':' in Path(name).name):
            raise ValueError('请使用当前全局智能体工作区中的文件路径。')
        path = root / name
        remaining = _check_file(path, root, remaining)
        paths.append(str(path))
    return str(root), paths


def receive_attachments(manager, record, turn, items, text, widget=DIRECT_WIDGET_ID):
    """The builtin transport stages a flat directory in its private state.
    Rename it on the same volume only after the turn can start. Never copy
    file contents through the GUI thread or the Widget protocol.
    """
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_FILES:
        raise ValueError('Invalid IM attachments')
    if not isinstance(widget, str) or not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,63}', widget):
        raise ValueError('Invalid IM widget')
    state_root = (manager.root / 'state').resolve(strict=True)
    state = (state_root / widget / 'application').resolve(strict=True)
    if not state.is_relative_to(state_root) or state != state_root / widget / 'application':
        raise ValueError('Invalid IM widget state')
    source = state / ('incoming-' + turn)
    dest = Path(record.workspace).resolve(strict=True) / ('received-' + turn)
    if source.resolve(strict=True) != source or dest.exists() or dest.is_symlink():
        raise ValueError('Invalid IM staging directory')
    attachments, images, remaining, names = [], [], MAX_BYTES, set()
    for item in items:
        if not isinstance(item, dict) or set(item) != {'name', 'kind', 'format'}:
            raise ValueError('Invalid IM attachment')
        name, kind, fmt = item['name'], item['kind'], item['format']
        if (not isinstance(name, str) or not name or name in names or name.startswith('.')
                or any(c in name for c in '/\\:\0\r\n') or Path(name).name != name
                or not isinstance(fmt, str) or fmt and fmt not in IMAGE_MIME
                or kind != ('image' if fmt else 'file')):
            raise ValueError('Invalid IM attachment metadata')
        remaining = _check_file(source / name, source, remaining)
        names.add(name)
        attachments.append({'kind': kind, 'path': str(dest / name)})
        if fmt:
            images.append({'name': name, 'mimeType': IMAGE_MIME[fmt]})
    # macOS filesystems can enumerate a decomposed spelling of a staged name.
    if sorted(normalize('NFC', n) for n in names) != sorted(normalize('NFC', p.name) for p in source.iterdir()):
        raise ValueError('Unexpected staged files')
    source.rename(dest)
    return attachment_prompt(text, attachments), images
