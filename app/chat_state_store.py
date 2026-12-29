"""Profile-local, coalesced reading positions. No transcript or editor content."""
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

from PySide6.QtCore import QObject, QTimer
from .chat_state import ViewportState

_MISS = object()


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

    def delete_owner(self, owner):
        if self.closed:
            return
        with self._lock:
            for key in self.cache.keys() | self.pending.keys():
                if isinstance(key, str):
                    kind, identifier, *_ = json.loads(key)
                    if identifier == owner and kind in ('session', 'side', 'subagent'):
                        self._drop(key)
                        self.pending.pop(key, None)
            self._queue((owner,), owner, None)
        self.submit()

    def _write(self, batch):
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
            return True
        except sqlite3.Error:
            logging.warning('Could not save reading positions')
            return False

    def _drain(self):
        while True:
            with self._lock:
                batch = self.pending.copy()
                generation = self._generation
            success = self._write(batch)
            with self._lock:
                if success:
                    for key, entry in batch.items():
                        if self.pending.get(key) == entry:
                            del self.pending[key]
                # Never spin retrying a failed batch. A new save, flush or
                # shutdown can retry even when the position has not changed.
                if not self.pending or self._generation == generation:
                    self._running = False
                    return

    def submit(self):
        self.timer.stop()
        with self._lock:
            if self.pending and not self._running and not self.closed:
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
