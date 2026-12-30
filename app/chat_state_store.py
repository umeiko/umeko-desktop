"""Profile-local reading positions and composer snapshots, without transcripts."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict, replace
import json
import logging
import math
import sqlite3
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal
from .chat_state import ViewportState, ScopeKey
from .draft_attachments import MAX_ATTACHMENTS, persistable_attachment

MAX_DRAFT_TEXT_BYTES = 512 * 1024
MAX_DRAFT_ATTACHMENT_BYTES = 64 * 1024
# JSON may encode each ASCII control byte as a six-byte escape.
MAX_DRAFT_ROW_BYTES = 6 * MAX_DRAFT_TEXT_BYTES + MAX_ATTACHMENTS * MAX_DRAFT_ATTACHMENT_BYTES + 1024
RECOVERY_PREFIX = 'recovery-'


_MISS = object()
_DRAFT_MISS = object()

_DRAFT_FIELDS = frozenset({
    'version', 'text', 'attachments', 'cursorPosition', 'selectionStart',
    'selectionEnd', 'composerScrollY', 'updatedAt', 'revision',
})


def _decode_draft(payload):
    """Decode a bounded draft payload and reject malformed values."""
    try:
        value = json.loads(payload) if isinstance(payload, str) else payload
    except (TypeError, ValueError, json.JSONDecodeError):
        return None
    if (not isinstance(value, dict) or type(value.get('version')) is not int
            or value['version'] != 1):
        return None
    if set(value) - _DRAFT_FIELDS:
        return None
    text = value.get('text', '')
    attachments = value.get('attachments', [])
    if not isinstance(text, str) or len(text.encode('utf-8')) > MAX_DRAFT_TEXT_BYTES:
        return None
    if not isinstance(attachments, list) or len(attachments) > 256:
        return None
    clean = []
    for item in attachments:
        try:
            ref = persistable_attachment(item, strict_local=True)
            if ref is not None and (set(item) - set(ref)
                                    or len(json.dumps(item, ensure_ascii=False).encode()) > MAX_DRAFT_ATTACHMENT_BYTES):
                ref = None
        except (TypeError, ValueError, RecursionError):
            ref = None
        if ref is None:
            logging.getLogger(__name__).warning('Skipped malformed draft attachment')
            continue
        clean.append(ref)
        if len(clean) > MAX_ATTACHMENTS:
            return None
    values = {}
    end = len(text.encode('utf-16-le')) // 2
    for key in ('cursorPosition', 'selectionStart', 'selectionEnd', 'updatedAt', 'revision'):
        number = value.get(key, 0)
        if type(number) is not int:
            return None
        if key in ('updatedAt', 'revision'):
            if not 0 <= number <= 2**63 - 1:
                return None
            values[key] = number
        else:
            values[key] = max(0, min(number, end))
    scroll = value.get('composerScrollY', 0.0)
    # Scroll position is cosmetic.  A corrupt value must not invalidate the
    # useful text and attachment payload in the same row.
    if type(scroll) not in (int, float) or not 0 <= scroll <= 10_000_000:
        scroll = 0.0
    return {
        'version': 1,
        'text': text,
        'attachments': clean,
        'cursorPosition': values['cursorPosition'],
        'selectionStart': values['selectionStart'],
        'selectionEnd': values['selectionEnd'],
        'composerScrollY': float(scroll),
        'updatedAt': values['updatedAt'],
        'revision': values['revision'],
    }


def _decode(payload):
    state = ViewportState(**json.loads(payload))
    for value, minimum, maximum in (
        (state.row, -1, 2**31 - 1), (state.anchor_segment, 0, 2**31 - 1),
        (state.row_count, 0, 2**31 - 1), (state.row_offset, 0, 2**63 - 1),
        (state.body_revision, -1, 2**63 - 1), (state.live_revision, 0, 2**63 - 1),
        (state.updated_ms, 0, 2**63 - 1),
    ):
        if type(value) is not int or not minimum <= value <= maximum:
            return None
    if (type(state.follow_tail) is not bool or type(state.offset) not in (float, int)
            or not math.isfinite(state.offset) or abs(state.offset) >= 10000000
            or not isinstance(state.source_id, str) or not isinstance(state.anchor_entry_id, str)):
        return None
    return state


class ChatStateRepository(QObject):
    limit = 2000
    failed = Signal(str)

    def __init__(self, directory, parent=None):
        super().__init__(parent)
        self.path = directory / 'chat-state.sqlite3'
        self.cache = OrderedDict()
        # Entries remain dirty until their exact generation commits. An owner
        # tombstone uses a tuple key distinct from encoded scope strings.
        self.pending = OrderedDict()
        self._lock = threading.Lock()
        self._generation = 0
        self._running = False
        self._future = None
        self.cache_bytes = 0
        self.sizes = {}
        self._index = None
        self.draft_cache = OrderedDict()
        self.draft_pending = OrderedDict()
        self.draft_cache_bytes = 0
        self.draft_sizes = {}
        # The hot cache is deliberately much smaller than the on-disk store.
        # Evicting a hot entry never deletes its persisted row or a pending
        # write, so an editor snapshot remains recoverable.
        self.draft_limit = 32
        self.draft_bytes_limit = 2 * 1024 * 1024
        self.writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix='reading-state')
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.submit)
        self.closed = False

    def _remember(self, key, state):
        size = len(key.encode()) + len(json.dumps(asdict(state)).encode())
        self.cache_bytes += size - self.sizes.get(key, 0)
        self.sizes[key] = size
        self.cache[key] = state
        self.cache.move_to_end(key)
        while len(self.cache) > 256 or self.cache_bytes > 512 * 1024:
            old, _ = self.cache.popitem(last=False)
            self.cache_bytes -= self.sizes.pop(old)

    def _drop(self, key):
        self.cache.pop(key, None)
        self.cache_bytes -= self.sizes.pop(key, 0)

    def _remember_draft(self, key, state):
        if state is None:
            self._drop_draft(key)
            return
        payload = json.dumps(state, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
        size = len(key.encode('utf-8')) + len(payload)
        self.draft_cache_bytes += size - self.draft_sizes.get(key, 0)
        self.draft_sizes[key] = size
        self.draft_cache[key] = state
        self.draft_cache.move_to_end(key)
        while len(self.draft_cache) > self.draft_limit or self.draft_cache_bytes > self.draft_bytes_limit:
            old, _ = next(iter(self.draft_cache.items()))
            self._drop_draft(old)

    def _drop_draft(self, key):
        self.draft_cache.pop(key, None)
        self.draft_cache_bytes -= self.draft_sizes.pop(key, 0)

    def _queue_draft(self, key, state):
        self._generation += 1
        self.draft_pending[key] = (self._generation, state)
        self.draft_pending.move_to_end(key)

    def _queue(self, key, owner, state):
        self._generation += 1
        self.pending[key] = (self._generation, owner, state)
        self.pending.move_to_end(key)
        if len(self.pending) > self.limit:
            old, _ = self.pending.popitem(last=False)
            self._drop(old)

    def _latest(self, scope, key):
        if key in self.pending:
            return self.pending[key][2]
        if scope.kind in ('session', 'side', 'subagent') and (scope.owner,) in self.pending:
            return None
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key]
        return _MISS  # Distinct from a pending deletion.

    def get(self, scope):
        if not scope:
            return None
        key = scope.encode()
        with self._lock:
            latest = self._latest(scope, key)
            if latest is not _MISS:
                return latest
            generation = self._generation
        state = None
        try:
            if self.path.exists() and self.path.stat().st_size:
                with closing(sqlite3.connect(self.path, timeout=0.01)) as db:
                    if db.execute('PRAGMA user_version').fetchone()[0] == 1:
                        row = db.execute('SELECT payload_json FROM viewports WHERE scope_key=?', (key,)).fetchone()
                        if row:
                            state = _decode(row[0])
        except (OSError, sqlite3.Error, TypeError, ValueError, OverflowError, RecursionError):
            logging.warning('Reading position unavailable')
        with self._lock:
            if generation != self._generation:
                latest = self._latest(scope, key)
                return None if latest is _MISS else latest
            if state is not None:
                self._remember(key, state)
            return state

    def get_draft(self, scope):
        """Return a validated draft mapping or None for a miss. An empty mapping signals a failed read."""
        if not scope or self.closed:
            return None
        key = scope.encode()
        with self._lock:
            if ('draft-owner', scope.owner) in self.draft_pending and scope.kind in ('session', 'side', 'subagent'):
                return None
            pending = self.draft_pending.get(key, _DRAFT_MISS)
            if pending is not _DRAFT_MISS:
                return None if pending[1] is None else dict(pending[1])
            cached = self.draft_cache.get(key, _DRAFT_MISS)
            if cached is not _DRAFT_MISS:
                self.draft_cache.move_to_end(key)
                return dict(cached)
            if self._index is not None and scope not in self._index:
                return None
            generation = self._generation
        state = None
        try:
            if self.path.exists() and self.path.stat().st_size:
                with closing(sqlite3.connect(self.path, timeout=0.05)) as db:
                    if db.execute('PRAGMA user_version').fetchone()[0] == 1:
                        row = db.execute('SELECT payload_json FROM drafts WHERE scope_key=?', (key,)).fetchone()
                        if row:
                            state = _decode_draft(row[0])
        except (OSError, sqlite3.Error, TypeError, ValueError, OverflowError, RecursionError):
            logging.warning('Draft state unavailable')
            self.failed.emit('read')
            return {}
        with self._lock:
            if generation != self._generation:
                pending = self.draft_pending.get(key, _DRAFT_MISS)
                if pending is not _DRAFT_MISS:
                    return None if pending[1] is None else dict(pending[1])
            if state is not None:
                self._remember_draft(key, state)
            return dict(state) if state is not None else None

    def _draft_index(self):
        """Read metadata once per profile. Queued mutations update it under the writer lock."""
        if self._index is None:
            rows = {}
            if self.path.exists() and self.path.stat().st_size:
                with closing(sqlite3.connect(self.path, timeout=0.02)) as db:
                    if db.execute("SELECT 1 FROM sqlite_master WHERE name='drafts'").fetchone():
                        for key, size, updated in db.execute(
                                'SELECT scope_key,payload_bytes,updated_ms FROM drafts ORDER BY rowid'):
                            try:
                                fields = json.loads(key)
                                if (isinstance(fields, list) and len(fields) == 4
                                        and all(isinstance(x, str) for x in fields)
                                        and isinstance(size, int) and isinstance(updated, int)):
                                    rows[ScopeKey(*fields)] = (size, updated)
                            except (ValueError, TypeError, RecursionError):
                                continue
            self._index = rows
        return self._index

    def put_draft(self, scope, state, *, recovery_save=False):
        """Queue one draft snapshot. The snapshot is immediately visible in memory."""
        if not scope or self.closed:
            return False
        key = scope.encode()
        try:
            state = _decode_draft(state)
        except (TypeError, ValueError, OverflowError):
            state = None
        if state is None:
            return False
        if not state['text'] and not state['attachments']:
            self.delete_draft(scope)
            return True
        size = len(json.dumps(state, ensure_ascii=False, separators=(',', ':')).encode())
        with self._lock:
            try:
                index = self._draft_index()
            except (OSError, sqlite3.Error):
                return False
            if scope not in index:
                if len(index) >= 256:
                    return False
                # Recovery rows must not consume the original composer's last slot.
                if (scope.kind == 'workspace_draft' and not scope.child.startswith(RECOVERY_PREFIX)
                        and sum(s.kind == scope.kind and s.owner == scope.owner
                                and not s.child.startswith(RECOVERY_PREFIX) for s in index) >= 20):
                    return False
            # Overflow submissions retain the row and count limits, but must
            # neither compete with nor exhaust the editable draft budget.
            def recovery(row):
                return row.kind == 'workspace_draft' and row.child.startswith(RECOVERY_PREFIX)

            if size > MAX_DRAFT_ROW_BYTES:
                return False
            if not (recovery_save and recovery(scope)) and size + sum(
                    v[0] for s, v in index.items() if s != scope and not recovery(s)) > 16 * 1024 * 1024:
                return False
            index.pop(scope, None)
            index[scope] = (size, state['updatedAt'])
            self._remember_draft(key, state)
            self._queue_draft(key, state)
            full = len(self.draft_pending) >= 64
        if full:
            self.submit()
        elif not self.timer.isActive():
            self.timer.start(500)
        return True

    def delete_draft(self, scope):
        if not scope or self.closed:
            return
        key = scope.encode()
        with self._lock:
            if self._index is not None:
                self._index.pop(scope, None)
            self._drop_draft(key)
            self._queue_draft(key, None)
        self.submit()

    def has_session(self, owner):
        try:
            with self._lock:
                return any(scope.owner == owner and scope.kind in ('session', 'side', 'subagent')
                           for scope in self._draft_index())
        except (OSError, sqlite3.Error):
            self.failed.emit('read')
            return True

    def workspace_scopes(self):
        """Return keys only so pruning inactive editors never hydrates unrelated drafts."""
        try:
            with self._lock:
                return {scope for scope in self._draft_index() if scope.workspace_parent()}
        except (OSError, sqlite3.Error):
            self.failed.emit('read')
            return set()

    def list_drafts(self, owner=None, runtime=None):
        try:
            with self._lock:
                rows = [(scope, updated) for scope, (_, updated) in reversed(self._draft_index().items())
                        if (parent := scope.workspace_parent()) and (owner is None or parent.owner == owner)
                        and (runtime is None or scope.runtime == runtime)]
        except (OSError, sqlite3.Error):
            self.failed.emit('read')
            return []
        rows.sort(key=lambda pair: pair[1], reverse=True)
        return [(scope, state, updated) for scope, updated in rows if (state := self.get_draft(scope))]

    def migrate_drafts(self, source, target):
        """Queue all old-key deletions and replacements in one SQLite transaction."""
        if not source or not target or self.closed or source == target:
            return False
        parent = source.encode() if source.kind == 'workspace_draft' else source.owner
        try:
            with self._lock:
                index = self._draft_index()
                moves = {scope: target if scope == source else replace(scope, owner=target.owner)
                         for scope in index if scope == source or (
                             scope.kind in ('subagent', 'side') and scope.runtime == source.runtime
                             and scope.owner in (parent, source.encode()))}
                if target in index or any(new in index for new in moves.values()):
                    return False
        except (OSError, sqlite3.Error):
            return False
        snapshots = {scope: self.get_draft(scope) for scope in moves}
        if not all(snapshots.values()):
            return False
        with self._lock:
            for old, new in moves.items():
                value = snapshots[old]
                index[new] = index.pop(old)
                self._drop_draft(old.encode())
                self._queue_draft(old.encode(), None)
                self._remember_draft(new.encode(), value)
                self._queue_draft(new.encode(), value)
            self._queue_draft(('migrate-viewport', parent, source.encode(), target.encode()), None)
        self.submit()
        return True

    def put(self, scope, state):
        if not scope or self.closed:
            return
        key = scope.encode()
        if len(key) + len(state.source_id) + len(state.anchor_entry_id) > 1200:
            return
        with self._lock:
            if key in self.pending and state == self.pending[key][2]:
                # Schedule a retry without invalidating an identical in-flight write.
                if self._running:
                    return
            else:
                if state == self.cache.get(key):
                    return
                if (state.follow_tail and key not in self.cache and key not in self.pending
                        and not self.path.exists()):
                    return
                self._remember(key, state)
                self._queue(key, scope.owner, state)
            full = len(self.pending) >= 256
        if full:
            self.submit()
        elif not self.timer.isActive():
            self.timer.start(800)

    def forget(self, scope):
        if scope and not self.closed:
            key = scope.encode()
            with self._lock:
                self._drop(key)
                self._queue(key, scope.owner, None)
            self.submit()

    def delete_owner(self, owner, *, drafts_only=False):
        if self.closed:
            return
        with self._lock:
            for key in (() if drafts_only else self.cache.keys() | self.pending.keys()):
                if isinstance(key, str):
                    kind, identifier, *_ = json.loads(key)
                    if identifier == owner and kind in ('session', 'side', 'subagent'):
                        self._drop(key)
                        self.pending.pop(key, None)
            if not drafts_only:
                self._queue((owner,), owner, None)
            if self._index is not None:
                for scope in list(self._index):
                    if scope.owner == owner and scope.kind in ('session', 'side', 'subagent'):
                        del self._index[scope]
            draft_keys = set(self.draft_cache) | set(self.draft_pending)
            for key in draft_keys:
                if not isinstance(key, str):
                    continue
                try:
                    kind, identifier, *_ = json.loads(key)
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue
                if identifier == owner and kind in ('session', 'side', 'subagent'):
                    self._drop_draft(key)
                    self._queue_draft(key, None)
            self._queue_draft(('draft-owner', owner), None)
        self.submit()

    def _write(self, batch, draft_batch=None):
        draft_batch = draft_batch or {}
        try:
            with closing(sqlite3.connect(self.path)) as db, db:
                if db.execute('PRAGMA user_version').fetchone()[0] > 1:
                    return
                db.execute('CREATE TABLE IF NOT EXISTS viewports (scope_key TEXT PRIMARY KEY, '
                           'owner_id TEXT NOT NULL, updated_ms INTEGER NOT NULL, payload_json TEXT NOT NULL)')
                db.execute('PRAGMA user_version=1')
                for scope, (_, identifier, state) in batch.items():
                    if isinstance(scope, tuple):
                        db.execute("DELETE FROM viewports WHERE owner_id=? AND json_extract(scope_key,'$[0]') "
                                   "IN ('session','side','subagent')", (identifier,))
                        continue
                    if state is None:
                        db.execute('DELETE FROM viewports WHERE scope_key=?', (scope,))
                        continue
                    now = time.time_ns() // 1000000
                    payload = asdict(replace(state, live_revision=0, updated_ms=now))
                    db.execute('INSERT OR REPLACE INTO viewports VALUES (?,?,?,?)',
                               (scope, identifier, now, json.dumps(payload)))
                db.execute('DELETE FROM viewports WHERE rowid IN (SELECT rowid FROM viewports '
                           'ORDER BY updated_ms DESC, rowid DESC LIMIT -1 OFFSET ?)', (self.limit,))
                db.execute('CREATE TABLE IF NOT EXISTS drafts ('
                           'scope_key TEXT PRIMARY KEY, scope_kind TEXT NOT NULL, owner_id TEXT NOT NULL, '
                           'child_id TEXT NOT NULL DEFAULT \'\', runtime TEXT NOT NULL, draft_id TEXT NOT NULL DEFAULT \'\', '
                           'revision INTEGER NOT NULL, updated_ms INTEGER NOT NULL, payload_bytes INTEGER NOT NULL, '
                           'payload_json TEXT NOT NULL)')
                db.execute('CREATE INDEX IF NOT EXISTS drafts_owner ON drafts(scope_kind, owner_id, updated_ms DESC)')
                for key, entry in draft_batch.items():
                    _, value = entry
                    if isinstance(key, tuple) and key and key[0] == 'draft-owner':
                        owner = key[1]
                        db.execute("DELETE FROM drafts WHERE owner_id=? AND scope_kind IN "
                                   "('session','side','subagent')", (owner,))
                        continue
                    if isinstance(key, tuple) and key[0] == 'migrate-viewport':
                        _, parent, source, target = key
                        new_parent = ScopeKey(*json.loads(target))
                        rows = db.execute('SELECT scope_key FROM viewports WHERE owner_id IN (?,?) OR scope_key=?',
                                          (parent, source, source)).fetchall()
                        for (old_key,) in rows:
                            old = ScopeKey(*json.loads(old_key))
                            if old_key == source:
                                new = new_parent
                            elif old.kind in ('side', 'subagent') and old.runtime == new_parent.runtime:
                                new = replace(old, owner=new_parent.owner)
                            else:
                                continue
                            db.execute('UPDATE OR IGNORE viewports SET scope_key=?,owner_id=? WHERE scope_key=?',
                                       (new.encode(), new.owner, old_key))
                        continue
                    if not isinstance(key, str):
                        continue
                    try:
                        values = json.loads(key)
                        scope = ScopeKey(*values)
                    except (TypeError, ValueError, json.JSONDecodeError):
                        continue
                    if value is None:
                        db.execute('DELETE FROM drafts WHERE scope_key=?', (key,))
                        continue
                    now = int(value.get('updatedAt') or time.time_ns() // 1000000)
                    encoded = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
                    db.execute('INSERT OR REPLACE INTO drafts VALUES (?,?,?,?,?,?,?,?,?,?)',
                               (key, scope.kind, scope.owner, scope.child, scope.runtime, scope.child,
                                int(value.get('revision', 0)), now, len(encoded.encode('utf-8')), encoded))
            return True
        except (sqlite3.Error, TypeError, ValueError, RecursionError):
            logging.warning('Could not save chat state')
            self.failed.emit('write')
            return False

    def _drain(self):
        while True:
            with self._lock:
                batch = self.pending.copy()
                draft_batch = self.draft_pending.copy()
                generation = self._generation
            success = self._write(batch, draft_batch)
            with self._lock:
                if success:
                    for key, entry in batch.items():
                        if self.pending.get(key) == entry:
                            del self.pending[key]
                    for key, entry in draft_batch.items():
                        if self.draft_pending.get(key) == entry:
                            del self.draft_pending[key]
                # Never spin retrying a failed batch. A new save, flush or
                # shutdown can retry even when the position has not changed.
                if (not self.pending and not self.draft_pending) or self._generation == generation:
                    self._running = False
                    return

    def submit(self):
        self.timer.stop()
        with self._lock:
            if (self.pending or self.draft_pending) and not self._running and not self.closed:
                self._running = True
                self._future = self.writer.submit(self._drain)
            return self._future

    def flush(self):
        if not self.closed:
            future = self.submit()
            if future:
                future.result()

    def close(self):
        if not self.closed:
            # Let an outstanding attempt finish before the final retry.
            if self._future:
                self._future.result()
            self.flush()
            self.closed = True
            self.writer.shutdown()
