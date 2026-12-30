"""Bounded, coalesced persistence for composer drafts.

The coordinator owns the short debounce window.  The repository remains the
single writer for the profile-local SQLite state file, so settings and chat
history are never rewritten for ordinary editor input.
"""

from __future__ import annotations

import copy
import json
import logging
import time

from PySide6.QtCore import QObject, QTimer, Signal

from .chat_state import ScopeKey, DraftSnapshot
from .draft_attachments import MAX_ATTACHMENTS, persistable_attachment
from .chat_state_store import MAX_DRAFT_ATTACHMENT_BYTES, MAX_DRAFT_TEXT_BYTES, RECOVERY_PREFIX


def fits_draft(text, attachments):
    # The row budget already includes worst-case escaping and all descriptors.
    return len(attachments) <= MAX_ATTACHMENTS and len(text.encode("utf-8")) <= MAX_DRAFT_TEXT_BYTES


def recovery_chunks(text):
    """Split only oversized submissions, always at a UTF-8 character boundary."""
    data = text.encode("utf-8")
    start = 0
    while len(data) - start > MAX_DRAFT_TEXT_BYTES:
        end = start + MAX_DRAFT_TEXT_BYTES
        while data[end] & 0xc0 == 0x80:
            end -= 1
        yield data[start:end].decode("utf-8")
        start = end
    yield data[start:].decode("utf-8")


def _now_ms():
    return time.time_ns() // 1_000_000


def _clean_attachments(value):
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        return None
    if len(value) > MAX_ATTACHMENTS:
        return None
    result = []
    for item in value:
        item = persistable_attachment(item, strict_local=True)
        if item is None or len(json.dumps(item, ensure_ascii=False).encode()) > MAX_DRAFT_ATTACHMENT_BYTES:
            logging.getLogger(__name__).warning("Skipped malformed draft attachment")
            continue
        result.append(item)
    return result


class DraftCoordinator(QObject):
    """Debounce editor snapshots and provide scope-safe lifecycle methods."""

    failed = Signal(str)

    def __init__(self, repository, parent=None):
        super().__init__(parent)
        self.repository = repository
        if hasattr(repository, 'failed'):
            repository.failed.connect(self._write_failed)
        self._memory = {}
        self._dirty = {}
        self._unread = set()
        self._closed = False
        self._idle = QTimer(self)
        self._idle.setSingleShot(True)
        self._idle.setInterval(500)
        self._idle.timeout.connect(self.flush)
        self._maximum = QTimer(self)
        self._maximum.setSingleShot(True)
        self._maximum.setInterval(3000)
        self._maximum.timeout.connect(self.flush)

    def _write_failed(self, reason):
        if not self._closed:
            self.failed.emit(reason)
            if reason == 'write' and not self._maximum.isActive():
                self._maximum.start()

    @staticmethod
    def _key(scope):
        return scope.encode() if isinstance(scope, ScopeKey) else str(scope)

    @staticmethod
    def _empty():
        return DraftSnapshot().as_dict()

    def get(self, scope, *, for_update=False):
        if not scope or self._closed:
            return {}
        key = self._key(scope)
        if key not in self._memory:
            value = self.repository.get_draft(scope, for_update=for_update)
            if value == {}:
                self._unread.add(key)
                return dict(self._empty(), loadFailed=True)
            self._unread.discard(key)
            value = copy.deepcopy(value) if value else self._empty()
        else:
            value = copy.deepcopy(self._memory[key])
        # Short aliases are kept for existing QML adapters. Canonical names
        # remain in the persisted payload.
        value['cursor'] = value.get('cursorPosition', 0)
        value['anchor'] = value.get('selectionStart', 0)
        value['scrollY'] = value.get('composerScrollY', 0.0)
        return value

    def save_submission(self, scope, text, attachments, *, recovery_save=False):
        """Admit a complete failed submission or leave the existing row untouched."""
        if not fits_draft(text, attachments):
            return 0
        cleaned = _clean_attachments(attachments)
        if cleaned is None or len(cleaned) != len(attachments):
            return 0
        return self.update(scope, text=text, attachments=cleaned, immediate=True, recovery_save=recovery_save)

    def update(self, scope, *, immediate=False, recovery_save=False, acknowledge_unchanged=False, **fields):
        if not scope or self._closed:
            return 0
        # Only an explicit read may re-enable writes after a failed restore.
        if self._key(scope) in self._unread:
            return 0
        state = self.get(scope, for_update=True)
        if state.get('loadFailed'):
            return 0
        state.pop('cursor', None)
        state.pop('anchor', None)
        state.pop('scrollY', None)
        previous = state.copy()
        aliases = {
            'cursor': 'cursorPosition', 'anchor': 'selectionStart',
            'scrollY': 'composerScrollY', 'scroll': 'composerScrollY',
        }
        for key, value in fields.items():
            key = aliases.get(key, key)
            if key == 'attachments':
                value = _clean_attachments(value)
                if value is None:
                    self.failed.emit('attachments')
                    continue
            if key == 'text':
                if not isinstance(value, str):
                    self.failed.emit('text')
                    continue
            if key in ('cursorPosition', 'selectionStart', 'selectionEnd'):
                if type(value) is not int or value < 0:
                    continue
            if key == 'composerScrollY':
                try:
                    value = float(value)
                except (TypeError, ValueError):
                    continue
            if key in ('text', 'attachments', 'cursorPosition', 'selectionStart',
                       'selectionEnd', 'composerScrollY'):
                state[key] = value
        if 'anchor' in fields and 'selectionEnd' not in fields:
            state['selectionEnd'] = state['cursorPosition']
        if 'text' in fields and fields['text'] != previous['text'] and not any(
                key in fields for key in ('cursor', 'cursorPosition', 'anchor', 'selectionStart')):
            end = len(state['text'].encode('utf-16-le')) // 2
            state.update(cursorPosition=end, selectionStart=end, selectionEnd=end, composerScrollY=0.0)
        # Do not manufacture revisions for duplicate QML notifications.
        comparable = ('text', 'attachments', 'cursorPosition', 'selectionStart',
                      'selectionEnd', 'composerScrollY')
        if all(state.get(key) == previous.get(key) for key in comparable):
            # Callers needing an acknowledgement must distinguish a pristine
            # duplicate (revision zero) from refused reads and writes.
            if acknowledge_unchanged:
                return True
            return int(previous.get('revision', 0))
        state['version'] = 1
        state['updatedAt'] = _now_ms()
        state['revision'] = int(state.get('revision', 0)) + 1
        if len(state['text'].encode('utf-8')) > MAX_DRAFT_TEXT_BYTES:
            self.failed.emit('text')
        # A failed merge or recovery-row edit must never become a dirty
        # snapshot that can overwrite the previous draft on a later flush.
        if immediate or recovery_save or (scope.kind == 'workspace_draft' and scope.child.startswith(RECOVERY_PREFIX)):
            key = self._key(scope)
            if self.repository.put_draft(scope, state, recovery_save=recovery_save):
                self._memory.pop(key, None)
                self._dirty.pop(key, None)
                return state['revision']
            if immediate or not recovery_save:
                if not immediate:
                    self.failed.emit('write')
                return 0
            # Keep an unsaved overflow submission visible if storage failed.
        self._memory[self._key(scope)] = state
        self._dirty[self._key(scope)] = (scope, state)
        self._idle.start()
        if not self._maximum.isActive():
            self._maximum.start()
        return state['revision']

    def flush(self, wait=False):
        self._idle.stop()
        self._maximum.stop()
        if self._closed:
            return
        dirty = self._dirty
        self._dirty = {}
        failed = []
        for key, (scope, state) in dirty.items():
            if not self.repository.put_draft(scope, state):
                failed.append(key)
                self._dirty[key] = (scope, state)
            else:
                self._memory.pop(key, None)
        if failed:
            self.failed.emit('write')
        self.repository.submit()
        if wait:
            self.repository.flush()

    def migrate(self, source, target):
        if not source or not target or self._closed:
            return False
        self.flush()
        if source.encode() in self._dirty or target.encode() in self._dirty:
            return False
        return self.repository.migrate_drafts(source, target)

    def pending(self, scope):
        return scope.encode() in self._dirty or scope.encode() in self.repository.draft_pending

    def delete_scope(self, scope):
        if not scope or self._closed:
            return
        key = self._key(scope)
        self._memory.pop(key, None)
        self._dirty.pop(key, None)
        self.repository.delete_draft(scope)

    def delete_owner(self, owner: str, *, drafts_only=False):
        if self._closed:
            return
        self._memory = {
            key: value for key, value in self._memory.items()
            if not self._owned_by(key, owner)
        }
        self._dirty = {
            key: value for key, value in self._dirty.items()
            if not self._owned_by(key, owner)
        }
        self._unread = {key for key in self._unread if not self._owned_by(key, owner)}
        self.repository.delete_owner(owner, drafts_only=drafts_only)

    @staticmethod
    def _owned_by(key, owner):
        try:
            value = json.loads(key)
            return value[1] == owner and value[0] in ('session', 'side', 'subagent')
        except (TypeError, ValueError, json.JSONDecodeError, IndexError):
            return False

    def has_session(self, owner):
        return any(self._owned_by(key, owner) for key in self._dirty) or self.repository.has_session(owner)

    def occupied_workspaces(self):
        scopes = self.repository.workspace_scopes()
        for scope, state in self._dirty.values():
            if scope.workspace_parent():
                if state.get('text') or state.get('attachments'):
                    scopes.add(scope)
                else:
                    scopes.discard(scope)
        return {scope.workspace_parent() for scope in scopes}

    def workspace_entries(self, owner, runtime=None):
        # Overlay unsaved edits (including clears) before grouping children.
        snapshots = {scope: state for scope, state, _ in self.repository.list_drafts(owner, runtime)}
        for scope, state in self._dirty.values():
            parent = scope.workspace_parent()
            if parent and (owner is None or parent.owner == owner) and (runtime is None or parent.runtime == runtime):
                snapshots[scope] = state
        entries = {}
        for scope, state in snapshots.items():
            if not (state.get('text') or state.get('attachments')):
                continue
            parent = scope.workspace_parent()
            previous, updated = entries.get(parent, (None, 0))
            stamp = state.get('updatedAt', 0)
            preview = state if scope == parent or previous is None else previous
            entries[parent] = (preview, max(updated, stamp))
        return sorted(entries.items(), key=lambda item: item[1][1], reverse=True)

    def list_workspace(self, owner, runtime=None):
        return [scope for scope, _ in self.workspace_entries(owner, runtime)]

    def close(self):
        if self._closed:
            return
        self.flush(wait=True)
        self._closed = True
        self._idle.stop()
        self._maximum.stop()
