"""Structured monotonic phase timings for session switches (zero overhead when unset)."""
from __future__ import annotations

import os
import re
import sys
import time

_SAFE_ID_RE = re.compile(r'[^A-Za-z0-9._:-]+')
_DISABLED_VALUES = frozenset({'', '0', 'false', 'no', 'off'})
_STDERR_VALUES = frozenset({'1', 'true', 'yes', 'stderr'})


def diagnostics_enabled() -> bool:
    value = os.environ.get('UMEKO_DIAGNOSTICS')
    return bool(value) and value.strip().lower() not in _DISABLED_VALUES


def sanitize_token(value: str, default: str = 'unknown', limit: int = 64) -> str:
    if not isinstance(value, str):
        return default
    cleaned = _SAFE_ID_RE.sub('_', value.strip())[:limit]
    return cleaned or default


def write_diagnostic_line(line: str) -> None:
    target = os.environ.get('UMEKO_DIAGNOSTICS')
    if not target or target.strip().lower() in _DISABLED_VALUES:
        return
    try:
        if target.strip().lower() in _STDERR_VALUES:
            if sys.stderr is not None:
                sys.stderr.write(line + '\n')
                sys.stderr.flush()
        else:
            with open(target, 'a', encoding='utf-8', errors='backslashreplace') as stream:
                stream.write(line + '\n')
    except OSError:
        pass


class SessionOpenTrace:
    """Per-switch monotonic phase timer, allocated only when UMEKO_DIAGNOSTICS is set."""

    __slots__ = (
        'session_id', 'start', 'io_ms', 'parse_ms', 'lock_wait_ms', 'model_ms',
        'mode', 'size_bytes', 'contended', 'promoted', 'partial', 'error', 'emitted',
    )

    def __init__(self, session_id: str, *, mode: str = 'unknown', size_bytes: int = 0):
        self.session_id = sanitize_token(session_id)
        self.start = time.monotonic()
        self.io_ms = 0.0
        self.parse_ms = 0.0
        self.lock_wait_ms = 0.0
        self.model_ms = 0.0
        self.mode = sanitize_token(mode)
        self.size_bytes = max(0, int(size_bytes))
        self.contended = False
        self.promoted = False
        self.partial = False
        self.error = False
        self.emitted = False

    @classmethod
    def begin(cls, session_id: str, *, mode: str = 'unknown', size_bytes: int = 0) -> SessionOpenTrace | None:
        if not diagnostics_enabled():
            return None
        return cls(session_id, mode=mode, size_bytes=size_bytes)

    def apply_timings(self, timings: dict | None) -> None:
        if not timings:
            return
        self.io_ms += float(timings.get('io_ms', 0.0))
        self.parse_ms += float(timings.get('parse_ms', 0.0))
        self.lock_wait_ms += float(timings.get('lock_wait_ms', 0.0))
        if timings.get('contended'):
            self.contended = True
        if timings.get('mode'):
            self.mode = sanitize_token(str(timings['mode']))
        if 'size_bytes' in timings and timings['size_bytes'] is not None:
            self.size_bytes = max(0, int(timings['size_bytes']))

    def emit(self) -> str | None:
        if self.emitted or not diagnostics_enabled():
            return None
        self.emitted = True
        total_ms = max(0.0, (time.monotonic() - self.start) * 1000.0)
        parts = [
            'SESSION_OPEN_PHASE',
            f'id={self.session_id}',
            f'total_ms={total_ms:.2f}',
            f'io_ms={self.io_ms:.2f}',
            f'parse_ms={self.parse_ms:.2f}',
            f'lock_wait_ms={self.lock_wait_ms:.2f}',
            f'model_ms={self.model_ms:.2f}',
            f'mode={sanitize_token(self.mode)}',
            f'size_bytes={self.size_bytes}',
        ]
        if self.partial:
            parts.append('partial=1')
        if self.contended:
            parts.append('contended=1')
        if self.promoted:
            parts.append('promoted=1')
        if self.error:
            parts.append('error=1')
        line = ' '.join(parts)
        write_diagnostic_line(line)
        return line
