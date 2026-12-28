"""Client for the persistent asynchronous Rust transcript scanner subprocess.

Runs JSONL reverse-tail seeking, incremental line scanning, SHA-256 tail
verification, and background prefetching in a separate Rust process outside
Python's GIL. Falls back cleanly to None when the native executable is absent.
"""
from __future__ import annotations

import atexit
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from . import native_diagnostics

EXECUTABLE = 'umeko-transcript-worker.exe' if sys.platform == 'win32' else 'umeko-transcript-worker'
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
MAX_CONSECUTIVE_FAILURES = 3
MAX_RECYCLES = 3
SCAN_TAIL_TIMEOUT = 3.0
SCAN_ENTRIES_TIMEOUT = 8.0
READ_COMPACT_TIMEOUT = 5.0


def find_executable() -> Path | None:
    if os.environ.get('UMEKO_DISABLE_TRANSCRIPT_WORKER') == '1':
        native_diagnostics.record_fallback(
            'transcript-worker',
            stage='disabled',
            reason='Disabled by environment variable UMEKO_DISABLE_TRANSCRIPT_WORKER=1',
            increment_failures=False,
        )
        return None
    override = os.environ.get('UMEKO_TRANSCRIPT_WORKER_BIN')
    if override:
        path = Path(override)
        if path.is_file():
            native_diagnostics.record_ok(
                'transcript-worker',
                path=path,
                detail='Executable found via UMEKO_TRANSCRIPT_WORKER_BIN',
                preserve_fallback=True,
            )
            return path
        native_diagnostics.record_fallback(
            'transcript-worker',
            stage='missing',
            path=path,
            reason='Native executable not found (UMEKO_TRANSCRIPT_WORKER_BIN)',
            detail=f'Expected path: {path}',
            increment_failures=False,
        )
        return None
    bundle = getattr(sys, '_MEIPASS', None)
    candidates = []
    if bundle:
        candidates.append(Path(bundle) / 'transcript-worker' / EXECUTABLE)
    root = Path(__file__).resolve().parents[1]
    candidates.extend([
        root / 'build' / 'transcript-worker' / EXECUTABLE,
        root / 'native' / 'transcript-worker' / 'target' / 'release' / EXECUTABLE,
    ])
    for candidate in candidates:
        if candidate.is_file():
            native_diagnostics.record_ok(
                'transcript-worker',
                path=candidate,
                detail='Executable present',
                preserve_fallback=True,
            )
            return candidate
    native_diagnostics.record_fallback(
        'transcript-worker',
        stage='missing',
        path=candidates[0],
        reason='Native executable not found',
        detail='Searched: ' + '; '.join(str(p) for p in candidates),
        increment_failures=False,
    )
    return None


class TranscriptWorker:
    """Multiplexed NDJSON client over a single persistent Rust subprocess."""

    def __init__(self, executable: Path):
        self.executable = executable
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._process: subprocess.Popen | None = None
        self._reader: threading.Thread | None = None
        self._pending: dict[int, tuple[threading.Event, list]] = {}
        self._recycling: set[subprocess.Popen] = set()
        self._next_id = 1
        self._closed = False
        self._consecutive_failures = 0
        self._recycles = 0

    def _ensure_started(self) -> bool:
        with self._lock:
            if (
                self._closed
                or self._consecutive_failures >= MAX_CONSECUTIVE_FAILURES
                or self._recycles >= MAX_RECYCLES
            ):
                return False
            if self._process is not None:
                if self._process.poll() is None:
                    return True
                # Exit can precede the reader draining buffered replies. Let EOF
                # detach this process before replacing it with requests in flight.
                if self._pending:
                    return False
            try:
                self._process = subprocess.Popen(
                    [str(self.executable)],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    bufsize=65536,
                    creationflags=CREATE_NO_WINDOW,
                )
            except OSError as exc:
                self._process = None
                self._consecutive_failures += 1
                native_diagnostics.record_fallback(
                    'transcript-worker',
                    stage='spawn',
                    path=self.executable,
                    reason=f'{type(exc).__name__}: {exc}',
                    detail=f'consecutive_failures={self._consecutive_failures}',
                )
                return False
            proc = self._process
            self._reader = threading.Thread(
                target=self._read_loop, args=(proc,), daemon=True, name='umeko-transcript-worker-io'
            )
            self._reader.start()
            native_diagnostics.record_ok(
                'transcript-worker',
                path=self.executable,
                detail=f'Running (pid={proc.pid})',
            )
            return True

    def _deliver_reply(self, proc: subprocess.Popen, raw: bytes) -> None:
        try:
            msg = json.loads(raw)
        except (ValueError, RecursionError):
            return
        if not isinstance(msg, dict):
            return
        req_id = msg.get('id')
        if type(req_id) is not int:
            return
        with self._lock:
            if self._process is not proc:
                return
            entry = self._pending.pop(req_id, None)
            if entry is None:
                return
            # Publish under the same lock that arbitrates timeout and cancellation.
            event, box = entry
            box.append(msg)
        event.set()

    def _read_loop(self, proc: subprocess.Popen):
        stdout = proc.stdout
        if stdout is None:
            return
        try:
            try:
                for raw in stdout:
                    if not raw:
                        break
                    try:
                        self._deliver_reply(proc, raw)
                    finally:
                        # The next read may block indefinitely. Only the waiter owns the reply now.
                        del raw
            except (OSError, ValueError):
                pass
        finally:
            try:
                stdout.close()
            except (OSError, ValueError):
                pass
            # Only the currently active process owns _process/_pending/_consecutive_failures.
            # An intentionally recycled older process must never wipe a replacement's state.
            with self._lock:
                was_current = self._process is proc
                closed = self._closed
                if was_current:
                    pending = list(self._pending.values())
                    self._pending.clear()
                    self._process = None
                    if not closed:
                        self._consecutive_failures += 1
                        failures = self._consecutive_failures
                    else:
                        failures = 0
                else:
                    pending = []
                    failures = 0
            for event, _ in pending:
                event.set()
            if was_current and not closed:
                code = proc.poll()
                if code not in (None, 0) or pending:
                    native_diagnostics.record_fallback(
                        'transcript-worker',
                        stage='runtime',
                        path=self.executable,
                        reason=f'Worker exited unexpectedly (code={code})',
                        detail=f'pending_requests={len(pending)}, consecutive_failures={failures}',
                    )

    def _send(self, payload: dict, *, proc: subprocess.Popen | None = None) -> bool:
        data = (json.dumps(payload, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
        try:
            with self._write_lock:
                target = proc if proc is not None else self._process
                if target is None or target.stdin is None or target.stdin.closed or target.poll() is not None:
                    return False
                target.stdin.write(data)
                target.stdin.flush()
            return True
        except (OSError, ValueError):
            return False

    def _terminate_proc(self, proc: subprocess.Popen) -> None:
        with self._write_lock:
            try:
                if proc.stdin is not None and not proc.stdin.closed:
                    proc.stdin.close()
            except (OSError, ValueError):
                pass
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=0.5)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    proc.kill()
                    proc.wait(timeout=0.5)
                except (OSError, subprocess.TimeoutExpired):
                    pass

    def _recycle_wedged(self, proc: subprocess.Popen | None) -> None:
        """Detach and kill an unresponsive worker off the caller's critical path."""
        if proc is None:
            return
        with self._lock:
            if self._process is not proc:
                return
            self._process = None
            self._recycles += 1
            # Reset consecutive failures on intentional recycle so a replacement can spawn;
            # persistent breakage is still bounded by MAX_RECYCLES.
            self._consecutive_failures = 0
            pending = list(self._pending.values())
            self._pending.clear()
            self._recycling.add(proc)
        for event, _ in pending:
            event.set()

        def stop():
            try:
                # Let _read_loop close stdout once process exit delivers EOF.
                self._terminate_proc(proc)
            finally:
                with self._lock:
                    self._recycling.discard(proc)

        threading.Thread(target=stop, daemon=True, name='umeko-transcript-worker-recycle').start()

    def _request(self, op: str, params: dict, *, cancelled=lambda: False, timeout: float = SCAN_ENTRIES_TIMEOUT):
        from .transcript_index import Cancelled
        req_id = None
        box: list = []
        try:
            if cancelled():
                raise Cancelled()
            if not self._ensure_started():
                return None
            event = threading.Event()
            with self._lock:
                proc = self._process
                if proc is None:
                    return None
                req_id = self._next_id
                self._next_id += 1
                self._pending[req_id] = (event, box)
            if not self._send({'id': req_id, 'op': op, **params}, proc=proc):
                return None
            params = None
            self._wait_for_reply(proc, req_id, event, op, cancelled, timeout)
            if not box:
                return None
            if box[0].get('cancelled'):
                raise Cancelled()
            if not box[0].get('ok'):
                return None
            with self._lock:
                if self._process is proc:
                    self._consecutive_failures = 0
                    self._recycles = 0
            return box[0].get('result')
        finally:
            # A Future can keep this frame via a cancellation or callback traceback.
            # Detach before clearing so a late delivery cannot refill the box.
            del params
            if req_id is not None:
                with self._lock:
                    self._pending.pop(req_id, None)
                box.clear()

    def _wait_for_reply(self, proc, req_id, event, op, cancelled, timeout) -> None:
        from .transcript_index import Cancelled
        deadline = time.monotonic() + max(0.05, float(timeout))
        step = 0.01
        while True:
            remaining = deadline - time.monotonic()
            if event.wait(min(step, max(0.0, remaining))):
                break
            if cancelled():
                with self._lock:
                    self._pending.pop(req_id, None)
                self._send({'id': 0, 'op': 'cancel', 'target': req_id}, proc=proc)
                raise Cancelled()
            if time.monotonic() >= deadline:
                with self._lock:
                    # A reply may have won after event.wait() returned False.
                    if self._pending.pop(req_id, None) is None:
                        return
                    is_current = self._process is proc
                    if is_current:
                        self._consecutive_failures += 1
                        failures = self._consecutive_failures
                    else:
                        failures = 0
                self._send({'id': 0, 'op': 'cancel', 'target': req_id}, proc=proc)
                native_diagnostics.record_fallback(
                    'transcript-worker',
                    stage='runtime',
                    path=self.executable,
                    reason=f'{op}: worker timed out after {timeout:.1f}s',
                    detail=f'consecutive_failures={failures}',
                )
                # Recycle a stalled worker so the next foreground click does not
                # pile onto a wedged pipe before hitting MAX_CONSECUTIVE_FAILURES.
                if is_current and failures >= 2:
                    self._recycle_wedged(proc)
                return

    def cancel_prefetch(self) -> bool:
        """Interrupt any running low-priority prefetch inside the worker without starting it."""
        with self._lock:
            proc = self._process
        if proc is None or proc.poll() is not None:
            return False
        return self._send({'id': 0, 'op': 'cancel', 'target': 0}, proc=proc)

    def scan_tail(
        self,
        file: str,
        *,
        messages: int,
        chunk: int,
        write_to: str | None = None,
        max_bytes: int | None = None,
        min_messages: int | None = None,
        cancelled=lambda: False,
        timeout: float = SCAN_TAIL_TIMEOUT,
    ):
        params = {'file': str(file), 'messages': int(messages), 'chunk': int(chunk)}
        if write_to is not None:
            params['write_to'] = str(write_to)
        if max_bytes is not None:
            params['max_bytes'] = int(max_bytes)
        if min_messages is not None:
            params['min_messages'] = int(min_messages)
        return self._request('scan_tail', params, cancelled=cancelled, timeout=timeout)

    def scan_entries(
        self,
        file: str,
        *,
        offset: int = 0,
        tail_hash: str = '',
        expected_size: int | None = None,
        expected_mtime_ns: int | None = None,
        initial_cwd: str = '',
        initial_latest: str = '',
        cancelled=lambda: False,
        timeout: float = SCAN_ENTRIES_TIMEOUT,
    ):
        params = {
            'file': str(file),
            'offset': int(offset),
            'tail_hash': tail_hash or '',
            'initial_cwd': initial_cwd or '',
            'initial_latest': initial_latest or '',
        }
        if expected_size is not None:
            params['expected_size'] = int(expected_size)
        if expected_mtime_ns is not None:
            params['expected_mtime_ns'] = int(expected_mtime_ns)
        return self._request('scan_entries', params, cancelled=cancelled, timeout=timeout)

    def read_compact(self, file: str, slices: list[tuple[int, int]], *, cancelled=lambda: False, timeout: float = READ_COMPACT_TIMEOUT):
        if not slices:
            return []
        try:
            return self._request(
                'read_compact',
                {'file': str(file), 'slices': [[int(off), int(ln)] for off, ln in slices]},
                cancelled=cancelled,
                timeout=timeout,
            )
        finally:
            # Do not retain the caller's original slice list on a cancelled Future.
            del slices

    def warmup(self):
        """Pre-spawn the persistent Rust worker asynchronously off the GUI thread."""
        with self._lock:
            if (
                self._closed
                or self._consecutive_failures >= MAX_CONSECUTIVE_FAILURES
                or self._recycles >= MAX_RECYCLES
                or (self._process is not None and self._process.poll() is None)
            ):
                return
        threading.Thread(target=self._ensure_started, daemon=True, name='umeko-transcript-worker-warmup').start()

    def prefetch(
        self,
        files: list[str],
        *,
        messages: int = 120,
        chunk: int = 256 * 1024,
        max_bytes: int | None = None,
        min_messages: int | None = None,
    ):
        """Fire-and-forget async prefetch inside the Rust worker process."""
        if not files or not self._ensure_started():
            return False
        with self._lock:
            proc = self._process
            req_id = self._next_id
            self._next_id += 1
        payload = {
            'id': req_id,
            'op': 'prefetch',
            'files': [str(f) for f in files],
            'messages': int(messages),
            'chunk': int(chunk),
        }
        if max_bytes is not None:
            payload['max_bytes'] = int(max_bytes)
        if min_messages is not None:
            payload['min_messages'] = int(min_messages)
        return self._send(payload, proc=proc)

    def close(self):
        with self._lock:
            self._closed = True
            proc = self._process
            reader = self._reader
            pending = list(self._pending.values())
            recycling = list(self._recycling)
            self._process = None
            self._reader = None
            self._pending.clear()
        for event, _ in pending:
            event.set()
        if proc is not None:
            with self._write_lock:
                if proc.poll() is None:
                    try:
                        if proc.stdin is not None and not proc.stdin.closed:
                            proc.stdin.write(b'{"id":0,"op":"shutdown"}\n')
                            proc.stdin.flush()
                    except (OSError, ValueError):
                        pass
                try:
                    if proc.stdin is not None and not proc.stdin.closed:
                        proc.stdin.close()
                except (OSError, ValueError):
                    pass
            if proc.poll() is None:
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    try:
                        proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=1.0)
            if reader is not None and reader.is_alive():
                reader.join(timeout=1.0)
            if reader is None or not reader.is_alive():
                try:
                    if proc.stdout is not None and not proc.stdout.closed:
                        proc.stdout.close()
                except (OSError, ValueError):
                    pass
        for stale in recycling:
            self._terminate_proc(stale)


_SHARED_LOCK = threading.Lock()
_SHARED_WORKER: TranscriptWorker | None = None
_SHARED_CHECKED = False


def shared_worker() -> TranscriptWorker | None:
    global _SHARED_WORKER, _SHARED_CHECKED
    if _SHARED_CHECKED:
        return _SHARED_WORKER
    with _SHARED_LOCK:
        if not _SHARED_CHECKED:
            exe = find_executable()
            if exe is not None:
                _SHARED_WORKER = TranscriptWorker(exe)
                atexit.register(_SHARED_WORKER.close)
            _SHARED_CHECKED = True
        return _SHARED_WORKER


def reset_worker() -> None:
    global _SHARED_WORKER, _SHARED_CHECKED
    with _SHARED_LOCK:
        worker = _SHARED_WORKER
        _SHARED_WORKER = None
        _SHARED_CHECKED = False
    if worker is not None:
        worker.close()
    native_diagnostics.reset('transcript-worker')
