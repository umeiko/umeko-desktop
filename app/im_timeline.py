"""Project the shared Super Agent transcript and read older IMBot previews.

New messages live only in the primary Pi session. Read historical channel
files on a worker for display, without starting a second session or agent.
"""
from datetime import datetime
import json
from pathlib import Path

from PySide6.QtCore import QObject, Signal, Slot

from .im_widget_channel import DIRECT_CHANNELS
from .message_attachments import ATTACHMENT_HEADER
from .transcripts import preview


def timestamp(value):
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value).timestamp() * 1000
        except (ValueError, OSError, OverflowError):
            pass
    return 0


# Only untagged user rows from older Super Agent transcripts used a text prefix.
_LEGACY_PET_PREFIX = '(input from pet)\n'


def legacy_pet_input(message, text):
    return (message.get('role') == 'user' and 'fromPet' not in message
            and not message.get('origin') and not message.get('scheduledWake')
            and text.startswith(_LEGACY_PET_PREFIX))


def pet_input_text(message, text):
    return text[len(_LEGACY_PET_PREFIX):] if legacy_pet_input(message, text) else text


_SOURCES = {f'【IMBot · {name}私聊】': 'IM_' + key for key, name in DIRECT_CHANNELS.items()}


_SOURCES['【IM 私聊】'] = 'IM_custom'


def display_rows(messages, workspace, *, legacy=False, cleared=0):
    """Hide transport metadata in the UI. This projection grants no permissions."""
    rows = []
    include = not legacy
    source = ''
    for message in messages:
        row = message
        if row.get('role') == 'user':
            include = not legacy
            text = row.get('text', '')
            source = '' if row.get('fromPet') else next((value for prefix, value in _SOURCES.items() if text.startswith(prefix)), '')
            if legacy and text.startswith('【外部私聊】'):
                source = 'IM_weixin'
            if source:
                body, marker, files = text.partition(ATTACHMENT_HEADER)
                try:
                    data = json.loads(body.rpartition('\n')[2])
                except ValueError:
                    data = None
                if isinstance(data, dict) and isinstance(data.get('message'), str):
                    when = timestamp(data.get('timestamp')) or timestamp(row.get('timestamp'))
                    include = not legacy or not cleared or when > cleared
                    row = dict(message, text=data['message'] + marker + files,
                               timestamp=when, imSource=source)
            elif not legacy and legacy_pet_input(message, text):
                row = dict(message, text=text[len(_LEGACY_PET_PREFIX):], fromPet=True)
        if not include:
            continue
        if any(tool.get('name') == 'IM_reply' for tool in row.get('tools', ())):
            row = dict(row, imSource=source, tools=[
                reply_tool(tool, workspace) if tool.get('name') == 'IM_reply' else tool
                for tool in row['tools']])
        rows.append(row)
    return rows


def reply_tool(tool, workspace):
    """Only confirmed deliveries get an inline text or media result."""
    args = tool.get('arguments')
    if tool.get('state') != 'done' or not isinstance(args, dict):
        return tool
    result = dict(tool)
    if isinstance(args.get('text'), str):
        result['imText'] = args['text'].strip()
    items = []
    for item in args.get('items') or []:
        name = item.get('path') if isinstance(item, dict) else None
        if not isinstance(name, str) or not name:
            continue
        path = workspace / name
        if not path.is_relative_to(workspace) or '..' in path.parts:
            continue
        kind = 'image' if path.suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp', '.gif') else 'file'
        items.append({'kind': kind, 'path': str(path)})
    if items:
        result['media'] = items
    return result


class WeixinTimeline(QObject):
    loaded = Signal(object)

    def __init__(self, agents):
        super().__init__(agents)
        self.agents = agents
        self.key = None
        self.job = None
        self.history = []
        self.loaded.connect(self._loaded)

    def select(self, identifier):
        agent = self.agents.agents.get(identifier, {})
        token = agent.get('weixinChannel', '')
        cleared = agent.get('weixinClearedAt', 0)
        key = (identifier, token, cleared)
        if key == self.key:
            return
        if self.job:
            self.job.cancel()
        if key != self.key:
            self.history = []
        self.key = key
        if not token:
            return
        folder = self.agents.root / 'im-channels' / token
        request = object()
        self.request = request

        def read():
            try:
                sessions = folder / 'sessions'
                if folder.is_symlink() or sessions.is_symlink():
                    return
                paths = (p for p in sessions.glob('*.jsonl') if not p.is_symlink() and p.is_file())
                latest = max(paths, key=lambda p:p.stat().st_mtime_ns, default=None)
                if not latest:
                    return
                messages, _ = preview(latest, tail_bytes=16 * 1024 * 1024)
                rows = display_rows(messages[-256:], folder / 'workspace', legacy=True, cleared=cleared)
            except (OSError, ValueError):
                return
            if self.key == key and self.request is request:
                self.loaded.emit((key, request, rows))

        self.job = self.agents.presentation._file_reader.submit(read)

    @Slot(object)
    def _loaded(self, result):
        key, request, rows = result
        if key == self.key and self.request is request:
            self.history = rows
            self.agents.presentation.refresh()

    def merge(self, desktop):
        if not self.key or not self.key[0]:
            return desktop
        workspace = self.agents.root / 'workspaces' / self.key[0]
        return self.history + display_rows(desktop, workspace)
