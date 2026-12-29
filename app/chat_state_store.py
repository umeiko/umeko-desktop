"""Profile-local, coalesced reading positions. No transcript or editor content."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict, replace
import json
import logging
import math
import sqlite3
import time

from PySide6.QtCore import QObject, QTimer
from .chat_state import ViewportState


class ChatStateRepository(QObject):
    def __init__(self, directory, parent=None):
        super().__init__(parent)
        self.path = directory / 'chat-state.sqlite3'
        self.cache = OrderedDict()
        self.pending = {}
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
        self.pending.pop(key, None)

    def get(self, scope):
        if not scope:
            return None
        key = scope.encode()
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key]
        try:
            if not self.path.exists() or not self.path.stat().st_size:
                return None
            with closing(sqlite3.connect(self.path, timeout=0.01)) as db:
                if db.execute('PRAGMA user_version').fetchone()[0] != 1:
                    return None
                row = db.execute('SELECT payload_json FROM viewports WHERE scope_key=?', (key,)).fetchone()
            if row:
                data = json.loads(row[0])
                state = ViewportState(**data)
                if (type(state.row) is int and isinstance(state.offset, (float, int))
                        and math.isfinite(state.offset) and type(state.follow_tail) is bool
                        and type(state.anchor_segment) is int and state.anchor_segment >= 0
                        and isinstance(state.source_id, str) and isinstance(state.anchor_entry_id, str)):
                    self._remember(key, state)
                    return state
        except (OSError, sqlite3.Error, TypeError, ValueError, OverflowError):
            logging.warning('Reading position unavailable')
        return None

    def put(self, scope, state):
        if not scope or self.closed:
            return
        key = scope.encode()
        if len(key) + len(state.source_id) + len(state.anchor_entry_id) > 1200:
            return
        if state.follow_tail and key not in self.cache and not self.path.exists():
            return
        if state == self.cache.get(key):
            return
        self._remember(key, state)
        self.pending[key] = (scope.owner, state)
        if len(self.pending) >= 256:
            self.submit()
        elif not self.timer.isActive():
            self.timer.start(800)

    def forget(self, scope):
        if scope and not self.closed:
            key = scope.encode()
            self._drop(key)
            self.writer.submit(self._write, {}, key)

    def delete_owner(self, owner):
        for key in list(self.cache):
            kind, identifier, *_ = json.loads(key)
            if identifier == owner and kind in ('session', 'side', 'subagent'):
                self._drop(key)
        self.submit()
        self.writer.submit(self._write, {}, None, owner)

    def _write(self, batch, key=None, owner=None):
        try:
            with closing(sqlite3.connect(self.path)) as db, db:
                if db.execute('PRAGMA user_version').fetchone()[0] > 1:
                    return
                db.execute('CREATE TABLE IF NOT EXISTS viewports (scope_key TEXT PRIMARY KEY, '
                           'owner_id TEXT NOT NULL, updated_ms INTEGER NOT NULL, payload_json TEXT NOT NULL)')
                db.execute('PRAGMA user_version=1')
                if key:
                    db.execute('DELETE FROM viewports WHERE scope_key=?', (key,))
                if owner:
                    db.execute("DELETE FROM viewports WHERE owner_id=? AND json_extract(scope_key,'$[0]') "
                               "IN ('session','side','subagent')", (owner,))
                for scope, (identifier, state) in batch.items():
                    now = time.time_ns() // 1000000
                    payload = asdict(replace(state, live_revision=0, updated_ms=now))
                    db.execute('INSERT OR REPLACE INTO viewports VALUES (?,?,?,?)',
                               (scope, identifier, now, json.dumps(payload)))
                db.execute('DELETE FROM viewports WHERE rowid IN (SELECT rowid FROM viewports '
                           'ORDER BY updated_ms DESC, rowid DESC LIMIT -1 OFFSET 2000)')
        except sqlite3.Error:
            logging.warning('Could not save reading positions')

    def submit(self):
        self.timer.stop()
        if self.pending:
            self.writer.submit(self._write, self.pending)
            self.pending = {}

    def flush(self):
        if not self.closed:
            self.submit()
            self.writer.submit(lambda: None).result()

    def close(self):
        if not self.closed:
            self.submit()
            self.closed = True
            self.writer.shutdown()
