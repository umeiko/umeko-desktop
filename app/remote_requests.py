"""Run blocking remote workspace calls off the UI thread.

``WorkspaceExecutor`` calls for a remote project block for up to a minute, so a
Qt slot must never make them directly. This helper runs the call on a worker
thread and delivers the result on the UI thread through ``finished``, the same
way ``widget_host.WidgetHost`` (worker thread + ``_workspaceReply`` signal) and
``Controller._start_remote_op`` (request id + ``_remoteOpCompleted``) do.

How a slot uses it::

    # submit: show a loading state and remember the id
    self._pending_preview = self._requests.submit('chatPreview', view.key, lambda: executor.preview_server_file(remote, path))
    self.previewLoading.emit(True)

    # finish: apply only the answer you are still waiting for
    def _on_finished(self, kind, request_id, session_key, result):
        if kind != 'chatPreview' or request_id != self._pending_preview or session_key != self._view.key:
            return  # superseded, or the user switched to another session
        ...

A newer request of the same ``(kind, session_key)`` supersedes the older one:
the older answer is dropped here and never reaches ``finished``. Requests of
different session keys run independently, so switching sessions and back does
not cancel the first session's work; the caller still compares the session key
with the session it is showing.
"""
from __future__ import annotations

import threading
import uuid
from typing import Callable

from PySide6.QtCore import QObject, Signal, Slot


class RemoteRequests(QObject):
    #: kind, request id, session key, result dict
    finished = Signal(str, str, str, object)
    _arrived = Signal(str, str, str, object)

    def __init__(self, parent: QObject | None = None, *, executor=None):
        super().__init__(parent)
        self._executor = executor
        self._latest: dict[tuple[str, str], str] = {}
        self._lock = threading.Lock()
        self._closed = False
        # Emitted from worker threads; Qt queues it to this object's (UI) thread.
        self._arrived.connect(self._deliver)

    def submit(self, kind: str, session_key: str, fn: Callable[[], dict]) -> str:
        """Run ``fn`` on a worker thread; return the request id."""
        request_id = uuid.uuid4().hex
        key = (str(kind), str(session_key or ''))
        with self._lock:
            self._latest[key] = request_id

        def run():
            try:
                result = fn()
                if not isinstance(result, dict):
                    result = {'ok': False, 'error': 'Remote request returned no result'}
            except Exception as error:  # delivered to the caller as an ordinary error result
                result = {'ok': False, 'error': str(error) or error.__class__.__name__}
            if not self._closed:
                self._arrived.emit(key[0], request_id, key[1], result)

        threading.Thread(target=run, daemon=True, name=f'umeko-remote-request-{key[0]}').start()
        return request_id

    def execute(self, kind: str, session_key: str, session: dict, operation: str, args: dict | None = None) -> str:
        """Shorthand for ``WorkspaceExecutor.execute`` on a worker thread."""
        if self._executor is None:
            raise RuntimeError('RemoteRequests has no executor')
        executor = self._executor
        snapshot = dict(session or {})
        return self.submit(kind, session_key, lambda: executor.execute(snapshot, operation, dict(args or {})))

    def latest(self, kind: str, session_key: str) -> str:
        with self._lock:
            return self._latest.get((str(kind), str(session_key or '')), '')

    def pending(self, kind: str, session_key: str) -> bool:
        return bool(self.latest(kind, session_key))

    def cancel(self, kind: str, session_key: str | None = None) -> None:
        """Drop the waiting request(s) of ``kind`` (one session or all); late answers are discarded."""
        with self._lock:
            for key in [key for key in self._latest if key[0] == kind and (session_key is None or key[1] == session_key)]:
                self._latest.pop(key, None)

    def close(self) -> None:
        self._closed = True
        with self._lock:
            self._latest.clear()

    @Slot(str, str, str, object)
    def _deliver(self, kind: str, request_id: str, session_key: str, result) -> None:
        if self._closed:
            return
        key = (kind, session_key)
        with self._lock:
            if self._latest.get(key) != request_id:
                return
            self._latest.pop(key, None)
        self.finished.emit(kind, request_id, session_key, result)
