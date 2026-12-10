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

EXECUTABLE = 'umeko-transcript-worker.exe' if sys.platform == 'win32' else 'umeko-transcript-worker'
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def find_executable() -> Path | None:
    if os.environ.get('UMEKO_DISABLE_TRANSCRIPT_WORKER') == '1':
        return None
    override = os.environ.get('UMEKO_TRANSCRIPT_WORKER_BIN')
    if override:
        path = Path(override)
        return path if path.is_file() else None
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
            return candidate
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
        self._next_id = 1
        self._closed = False

    def _ensure_started(self) -> bool:
        with self._lock:
            if self._closed:
                return False
            if self._process is not None and self._process.poll() is None:
                return True
            try:
                self._process = subprocess.Popen(
                    [str(self.executable)],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    bufsize=65536,
                    creationflags=CREATE_NO_WINDOW,
                )
            except OSError:
                self._process = None
                return False
            proc = self._process
            self._reader = threading.Thread(
                target=self._read_loop, args=(proc,), daemon=True, name='umeko-transcript-worker-io'
            )
            self._reader.start()
            return True

    def _read_loop(self, proc: subprocess.Popen):
        stdout = proc.stdout
        if stdout is None:
            return
        try:
            for raw in stdout:
                if not raw:
                    break
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                req_id = msg.get('id')
                if not isinstance(req_id, int):
                    continue
                with self._lock:
                    entry = self._pending.pop(req_id, None)
                if entry is not None:
                    event, box = entry
                    box.append(msg)
                    event.set()
        finally:
            try:
                stdout.close()
            except OSError:
                pass
            # Wake any callers waiting on a crashed/closed process so they fall back.
            with self._lock:
                pending = list(self._pending.values())
                self._pending.clear()
                if self._process is proc:
                    self._process = None
            for event, _ in pending:
                event.set()

    def _send(self, payload: dict) -> bool:
        proc = self._process
        if proc is None or proc.stdin is None or proc.poll() is not None:
            return False
        data = (json.dumps(payload, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
        try:
            with self._write_lock:
                proc.stdin.write(data)
                proc.stdin.flush()
            return True
        except OSError:
            return False

    def _request(self, op: str, params: dict, *, cancelled=lambda: False, timeout: float = 30.0):
        from .transcript_index import Cancelled
        if cancelled():
            raise Cancelled()
        if not self._ensure_started():
            return None
        event = threading.Event()
        box: list = []
        with self._lock:
            req_id = self._next_id
            self._next_id += 1
            self._pending[req_id] = (event, box)
        payload = {'id': req_id, 'op': op, **params}
        if not self._send(payload):
            with self._lock:
                self._pending.pop(req_id, None)
            return None
        waited = 0.0
        step = 0.015
        while not event.wait(step):
            waited += step
            if cancelled():
                with self._lock:
                    self._pending.pop(req_id, None)
                self._send({'id': 0, 'op': 'cancel', 'target': req_id})
                raise Cancelled()
            if waited >= timeout:
                with self._lock:
                    self._pending.pop(req_id, None)
                self._send({'id': 0, 'op': 'cancel', 'target': req_id})
                return None
        if not box:
            return None
        reply = box[0]
        if reply.get('cancelled'):
            raise Cancelled()
        if not reply.get('ok'):
            return None
        return reply.get('result')

    def scan_tail(self, file: str, *, messages: int, chunk: int, write_to: str | None = None, cancelled=lambda: False):
        params = {'file': str(file), 'messages': int(messages), 'chunk': int(chunk)}
        if write_to is not None:
            params['write_to'] = str(write_to)
        return self._request('scan_tail', params, cancelled=cancelled)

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
        return self._request('scan_entries', params, cancelled=cancelled)

    def read_compact(self, file: str, slices: list[tuple[int, int]], *, cancelled=lambda: False):
        if not slices:
            return []
        return self._request(
            'read_compact',
            {'file': str(file), 'slices': [[int(off), int(ln)] for off, ln in slices]},
            cancelled=cancelled,
        )

    def warmup(self):
        """Pre-spawn the persistent Rust worker asynchronously off the GUI thread."""
        with self._lock:
            if self._closed or (self._process is not None and self._process.poll() is None):
                return
        threading.Thread(target=self._ensure_started, daemon=True, name='umeko-transcript-worker-warmup').start()

    def prefetch(self, files: list[str], *, messages: int = 120, chunk: int = 256 * 1024):
        """Fire-and-forget async prefetch inside the Rust worker process."""
        if not files or not self._ensure_started():
            return False
        with self._lock:
            req_id = self._next_id
            self._next_id += 1
        return self._send({
            'id': req_id,
            'op': 'prefetch',
            'files': [str(f) for f in files],
            'messages': int(messages),
            'chunk': int(chunk),
        })

    def close(self):
        with self._lock:
            self._closed = True
            proc = self._process
            reader = self._reader
            self._process = None
            self._reader = None
        if proc is not None:
            if proc.poll() is None:
                try:
                    if proc.stdin is not None:
                        proc.stdin.write(b'{"id":0,"op":"shutdown"}\n')
                        proc.stdin.flush()
                except OSError:
                    pass
                try:
                    if proc.stdin is not None:
                        proc.stdin.close()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    try:
                        proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=1.0)
            else:
                try:
                    if proc.stdin is not None:
                        proc.stdin.close()
                except OSError:
                    pass
            if reader is not None and reader.is_alive():
                reader.join(timeout=1.0)
            try:
                if proc.stdout is not None:
                    proc.stdout.close()
            except OSError:
                pass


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
