"""Independent native Pi processes, with an LRU of idle instances."""
from __future__ import annotations

import json
import os
import secrets
import sys
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal
from .npm_config import npm_overrides
from .subagent_admission import SubagentAdmission


# A single valid JSON line is still dispatched atomically.
_PI_OUTPUT_LINES = 48
_PI_OUTPUT_SECONDS = 0.003
_PI_OUTPUT_BYTES = 128 * 1024


@dataclass
class _PiOutput:
    timer: QTimer
    data: bytearray = field(default_factory=bytearray)
    start: int = 0
    scanned: int = 0
    draining: bool = False
    eof: bool = False
    after: list = field(default_factory=list)

    def line(self):
        end = self.data.find(b"\n", self.scanned)
        if end == -1:
            self.scanned = len(self.data)
            return None
        line = self.data[self.start:end]
        self.start = self.scanned = end + 1
        return line

    def compact(self):
        if self.start:
            del self.data[:self.start]
            self.scanned -= self.start
            self.start = 0

    def pending(self):
        return self.data.find(b"\n", self.scanned) != -1


def clean_blocked_tools(value):
    if not isinstance(value, list): return []
    return list(dict.fromkeys(name for name in value if isinstance(name,str) and 0 < len(name) <= 256 and not any(ch.isspace() or ch in "*?\x00" for ch in name)))[:4096]


def clean_extension_modes(value):
    if not isinstance(value, dict): return {}
    return {path:mode for path,mode in value.items() if isinstance(path,str) and 0 < len(path) <= 4096 and mode in ("session","disabled")}


def clean_skill_modes(value):
    if not isinstance(value, dict): return {}
    return {path: enabled for path, enabled in value.items()
            if isinstance(path, str) and 0 < len(path) <= 4096 and type(enabled) is bool}


def saved_viewport(meta):
    value = meta.get('viewport', {})
    if not isinstance(value, dict): return -1, -1, True
    index, offset, follow = value.get('row', -1), value.get('offset', 0), value.get('follow', True)
    if type(index) is not int or not -1 <= index <= 2147483647 or type(offset) not in (int, float) or not 0 <= offset < 10000000 or type(follow) is not bool:
        return -1, -1, True
    if index == -1: return -1, -1, True
    return index, float(offset), follow


@dataclass(eq=False)
class SessionState:
    search_leaf: str = ""
    terminal_owned: bool = False
    terminal_clients: int = 0
    global_agent: str = ""
    im_channel: str = ""
    cowork: str = ""
    key: str = field(default_factory=lambda: uuid.uuid4().hex)
    id: str = ""
    file: str = ""
    workspace: str = ""
    bus_task: str = ""
    bus_read_only: bool = False
    model: str = ""
    provider: str = ""
    pending_selection: tuple[str, str] | None = None
    pending_reasoning_effort: str | None = None
    title: str = "新会话"
    initial_title: str = ""
    messages: list = field(default_factory=list)
    history: list = field(default_factory=list)
    tree: list = field(default_factory=list)
    resources: dict = field(default_factory=lambda: {"tools": [], "skills": [], "extensions": [], "diagnostics": []})
    context_usage: dict = field(default_factory=dict)
    network_retry: dict = field(default_factory=dict)
    network_activity_start: int | None = None
    extension_modes: dict = field(default_factory=dict)
    skill_modes: dict = field(default_factory=dict)
    known_skills: dict = field(default_factory=dict)
    blocked_tools: list = field(default_factory=list)
    pi_capabilities: dict = field(default_factory=dict)
    reasoning_effort: str = "off"
    attachments: list = field(default_factory=list)
    approval: dict = field(default_factory=dict)
    draft: str = ""
    greeting: str = ""
    phase: str = "idle"
    action: str = ""
    prompt_started: float | None = None
    prepared_task: str = ""
    task_attempt: int = 0
    task_record_error: bool = False
    tool_status: str = ""
    pet_activity: str = "thinking"
    process: QProcess | None = None
    draining_finished: bool = False
    ready: bool = False
    prewarming: bool = False
    speculative: bool = False
    warm_command: dict | None = None
    failed: bool = False
    cancelled: bool = False
    stop_state: str = ""
    stop_detail: str = ""
    stop_token: str = ""
    prompt_after_stop: tuple[str, bool] | None = None
    stale: bool = False
    crashed: bool = False
    operation: bool = False
    queue: list = field(default_factory=list)
    background_jobs: list = field(default_factory=list)
    background_jobs_session: str = ""
    background_job_reporting: bool = False
    auto_compaction_serial: int = 0
    compaction_running: bool = False
    compaction_event_id: str = ""
    async_compaction_running: bool = False
    async_compaction_event_id: str = ""
    async_compaction_notice: dict | None = None
    portrait: int = 0
    optimistic_user: bool = False
    scroll_y: float = -1
    scroll_index: int = -1
    follow_tail: bool = True
    loaded: bool = True
    transcript: object = None
    index_request: int = 0
    body_bytes: int = 0
    body_dirty: bool = True
    index_running: bool = False
    index_pending: object = None
    history_pending: object = None
    history_wanted: bool = False
    tail_characters: int = 0
    projection_dirty_from: int | None = None
    subagents: dict = field(default_factory=dict)
    subagents_active: bool = False
    side_running: bool = False

    @property
    def background_jobs_active(self):
        return bool(self.background_jobs or self.background_job_reporting)

    @property
    def busy(self):
        return self.phase != "idle" or self.operation

    @busy.setter
    def busy(self, value):
        self.phase = (self.phase if self.phase != "idle" else "working") if value else "idle"


class PiSessionPool(QObject):
    event = Signal(object, object)
    bodyDiscarded = Signal(str)

    def __init__(self, parent=None, limit=3, body_limit=32 * 1024 * 1024, *, command_log_profile=None):
        super().__init__(parent)
        self.limit = limit
        self.body_limit = body_limit
        self.records = OrderedDict()
        self.current = None
        self.retiring = set()
        self.closing = False
        self.catalog_requests = {}
        self.subagent_admission = SubagentAdmission(self._send_admission)
        self._admission_broken = set()
        self._outputs = {}
        self._command_host = None
        self._command_host_directory = None
        self._command_host_auth = secrets.token_hex(32)
        self._command_log_profile = Path(command_log_profile).resolve() if command_log_profile else None

    def query_catalog(self, record, kind, callback, **arguments):
        """Read the owning live Pi without changing its turn, model or busy state."""
        if self.closing or not record.process or not record.ready or record.stale or record.global_agent:
            return False
        if len(self.catalog_requests) >= 16:
            return False
        identifier = uuid.uuid4().hex
        timer = QTimer(self)
        timer.setSingleShot(True)
        self.catalog_requests[identifier] = (record, record.process, callback, timer)
        timer.timeout.connect(lambda: self._catalog_reply(record, {'id': identifier, 'ok': False, 'error': 'Pi directory read timed out'}))
        timer.start(10000)
        self.write(record, {'type': 'widget_catalog', 'id': identifier, 'kind': kind, **arguments})
        return True

    def _catalog_reply(self, record, event):
        request = self.catalog_requests.get(event.get('id'))
        if not request or request[0] is not record:
            return
        self.catalog_requests.pop(event['id'])
        _, _, callback, timer = request
        timer.stop()
        timer.deleteLater()
        if not self.closing:
            callback({'ok': bool(event.get('ok')), 'value': event.get('value') if event.get('ok') else event.get('error', 'Pi directory read failed')})

    def _cancel_catalogs(self, record):
        for identifier, request in list(self.catalog_requests.items()):
            if request[0] is record:
                self._catalog_reply(record, {'id': identifier, 'ok': False, 'error': 'Pi instance changed; refresh the directory'})

    def touch(self, record, current=False, dirty=True):
        if dirty:
            record.body_dirty = True
        self.records[record.key] = record
        self.records.move_to_end(record.key)
        if current:
            self.current = record
        self.trim()

    def find(self, session_id):
        return next((record for record in self.records.values() if record.id == session_id), None) if session_id else None

    def write(self, record, payload):
        if record.process:
            record.process.write((json.dumps(payload, ensure_ascii=False) + "\n").encode())

    def _send_admission(self, process, payload):
        if process in self._admission_broken or process.state() == QProcess.NotRunning:
            return False
        data = (json.dumps(payload, ensure_ascii=False) + "\n").encode()
        if process.write(data) != len(data):
            self._break_admission(process)
        # An attempted grant may have reached the worker. Hold its lease until
        # finished, even when a buffered or partial write fails.
        return True

    def _break_admission(self, process):
        if process in self._admission_broken or process.state() == QProcess.NotRunning:
            return
        self._admission_broken.add(process)
        self.subagent_admission.remove_waiters(process, notify=False)
        # Defer the kill to avoid reentering the broker during a reply.
        def stop():
            if process in self._admission_broken and process.state() != QProcess.NotRunning:
                process.kill()
        QTimer.singleShot(0, stop)

    def start_command_host(self):
        if self.closing:
            return
        bundle = getattr(sys, "_MEIPASS", None)
        directory = Path(bundle) / "command-host" if bundle else Path(__file__).resolve().parents[1] / "build/command-host"
        executable = directory / ("umeko-command-host.exe" if os.name == "nt" else "umeko-command-host")
        if not executable.is_file():
            return
        if self._command_host_directory is None:
            self._command_host_directory = TemporaryDirectory(prefix="umeko-command-host-")
        endpoint = Path(self._command_host_directory.name) / "endpoint"
        if self._command_host is None or self._command_host.state() == QProcess.NotRunning:
            if self._command_host is not None:
                self._command_host.deleteLater()
            endpoint.unlink(missing_ok=True)
            host = QProcess(self)
            host_environment = QProcessEnvironment()
            if os.name == "nt":
                host_environment.insert("SystemRoot", os.environ.get("SystemRoot", r"C:\Windows"))
            host_environment.insert("UMEKO_COMMAND_HOST_AUTH", self._command_host_auth)
            host.setProcessEnvironment(host_environment)
            host.setStandardOutputFile(QProcess.nullDevice())
            host.setStandardErrorFile(QProcess.nullDevice())
            arguments = ["--serve", str(endpoint)]
            if self._command_log_profile is not None:
                arguments.extend(["--log-profile", str(self._command_log_profile)])
            host.start(str(executable), arguments)
            self._command_host = host
        return executable, endpoint

    def _configure_command_host(self, environment):
        address = self.start_command_host()
        if address is None:
            return
        executable, endpoint = address
        environment.insert("UMEKO_COMMAND_HOST", str(executable))
        environment.insert("UMEKO_COMMAND_HOST_ENDPOINT", str(endpoint))
        environment.insert("UMEKO_COMMAND_HOST_AUTH", self._command_host_auth)
        if self._command_log_profile is not None:
            environment.insert("UMEKO_COMMAND_HOST_LOG_PROFILE", str(self._command_log_profile))

    def start(self, record, program, bridge, payload):
        from .windows_job import manage_qprocess
        process = manage_qprocess(QProcess(self))
        record.process, record.ready, record.draining_finished = process, False, False
        timer = QTimer(process)
        timer.setSingleShot(True)
        timer.setInterval(1)
        self._outputs[process] = _PiOutput(timer)
        timer.timeout.connect(lambda: self._drain_output(record, process))
        record.crashed = False
        payload = {**payload, "desktopSubagentAdmission": True}
        environment = QProcessEnvironment.systemEnvironment()
        for key in environment.keys():
            if key.upper() in ("NODE_OPTIONS", "NODE_PATH") or key.upper().endswith(("API_KEY", "ACCESS_TOKEN", "_AK", "_SK", "_SECRET_KEY", "_SECURITY_TOKEN")):
                environment.remove(key)
        environment.remove("PI_OFFLINE")
        for key, value in npm_overrides(payload.get("agent") or {}).items():
            for existing in environment.keys():
                if existing.lower() == key: environment.remove(existing)
            environment.insert(key, value)
        environment.insert("PATH", os.path.dirname(program) + os.pathsep + environment.value("PATH"))
        if os.name == "nt":
            frozen = getattr(sys, "frozen", False)
            # The venv redirector starts a second process on Windows. The
            # stdlib-only command host can run directly under the base Python.
            executable = sys.executable if frozen else getattr(sys, "_base_executable", sys.executable)
            environment.insert("UMEKO_BASH_JOB_HOST", executable)
            if not frozen:
                environment.insert("UMEKO_BASH_JOB_SCRIPT", str(Path(__file__).resolve().parents[1] / "main.py"))
        self._configure_command_host(environment)
        process.setProcessEnvironment(environment)
        process.setProgram(program)
        process.setArguments([str(bridge)])
        if payload.get("agent", {}).get("automaticWorktrees"):
            process.setWorkingDirectory(payload.get("workspace") or payload["defaultCwd"])
        process.started.connect(lambda: self.write(record, payload) if record.process is process else None)
        process.readyReadStandardOutput.connect(lambda: self._read(record, process))
        process.readyReadStandardError.connect(lambda: process.readAllStandardError())
        process.finished.connect(lambda *_: self._finished(record, process))
        process.errorOccurred.connect(lambda error: self._error(record, process, error))
        process.start()
        self.touch(record, dirty=False)

    def _read(self, record, process):
        output = self._outputs.get(process)
        if (output is not None and record.process is process and not self.closing
                and not output.draining and not output.timer.isActive()):
            output.timer.start()

    def _drain_output(self, record, process):
        output = self._outputs.get(process)
        if output is None or output.draining:
            return
        output.draining = True
        deadline = time.monotonic() + _PI_OUTPUT_SECONDS
        read_budget, count = _PI_OUTPUT_BYTES, 0
        try:
            while (record.process is process and not self.closing and count < _PI_OUTPUT_LINES
                    and (count == 0 or time.monotonic() < deadline)):
                line = output.line()
                if line is None:
                    size = min(read_budget, process.bytesAvailable())
                    if size <= 0:
                        break
                    chunk = process.read(size)
                    if not chunk:
                        break
                    read_budget -= len(chunk)
                    output.data.extend(chunk)
                    continue
                count += 1
                try:
                    event = json.loads(line)
                except (ValueError, UnicodeDecodeError):
                    continue
                if not isinstance(event, dict):
                    continue
                kind = event.get('type')
                if kind == 'widget_catalog':
                    self._catalog_reply(record, event)
                elif kind == 'subagent_admission':
                    if process not in self._admission_broken:
                        self.subagent_admission.event(process, event)
                else:
                    self.event.emit(record, event)
        finally:
            output.compact()
            output.draining = False
            # A callback can synchronously close the pool or retire this owner.
            if self._outputs.get(process) is output:
                if (record.process is process and not self.closing
                        and (output.pending() or process.bytesAvailable() > 0)):
                    self._read(record, process)
                elif output.eof:
                    # EOF may leave a partial line, but no complete receipt.
                    self._finalize_output(record, process)

    def _error(self, record, process, error):
        if error == QProcess.WriteError:
            self._break_admission(process)
        if error == QProcess.FailedToStart:
            self._finalize_output(record, process, "Pi 内核启动失败，请检查 Node.js 和内核设置")

    def _finished(self, record, process):
        output = self._outputs.get(process)
        if output is None or output.eof:
            return
        output.eof = True
        if self.closing or record.process is not process:
            self._finalize_output(record, process)
        else:
            record.draining_finished = True
            self._read(record, process)

    def after_finished_output(self, record, callback):
        """Defer stop follow-up until the old process has emitted its own tail."""
        output = self._outputs.get(record.process)
        if output is not None and output.eof:
            output.after.append(callback)
        else:
            QTimer.singleShot(0, callback)

    def _finalize_output(self, record, process, message=None):
        output = self._outputs.pop(process, None)
        if output is None:
            return
        output.timer.stop()
        try:
            if record.process is process:
                try:
                    self._cancel_catalogs(record)
                finally:
                    record.process = None
                    record.draining_finished = False
                    if not self.closing:
                        record.crashed = True
                        event = {"type": "exit"}
                        if message is not None:
                            event["message"] = message
                        self.event.emit(record, event)
        finally:
            self.subagent_admission.owner_exited(process)
            self._admission_broken.discard(process)
            self.retiring.discard(process)
            process.deleteLater()
            if not self.closing:
                for callback in output.after:
                    QTimer.singleShot(0, callback)

    def retire(self, record):
        """Dispose an idle instance without blocking navigation on process exit."""
        process = record.process
        record.crashed = False
        record.ready, record.stale = False, False
        record.prewarming, record.speculative, record.warm_command = False, False, None
        record.async_compaction_running = False
        record.async_compaction_event_id = ""
        record.async_compaction_notice = None
        if not process:
            return
        self._cancel_catalogs(record)
        self.subagent_admission.remove_waiters(process)
        self.write(record, {"type": "shutdown"})
        record.process, record.ready, record.stale = None, False, False
        record.draining_finished = False
        if (output := self._outputs.get(process)) is not None:
            output.timer.stop()
            if not output.draining:
                output.data.clear()
                output.start = output.scanned = 0
        if record.background_jobs_active:
            self.event.emit(record, {"type": "background_jobs", "jobs": []})
        if output is not None and output.eof:
            self._finalize_output(record, process)
            return
        self.retiring.add(process)
        timer = QTimer(process)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: process.kill() if process.state() != QProcess.NotRunning else None)
        timer.start(2500)

    @staticmethod
    def protected(record, side=True):
        # A running side question keeps its process; it is cancelled only by
        # clearing the side history or deleting the session.
        return (getattr(record, 'draining_finished', False) is True or record.busy or record.subagents_active or record.background_jobs_active
                or bool(record.approval) or record.async_compaction_running
                or (side and record.side_running))

    @staticmethod
    def _has_resources(record):
        return record.process is not None

    def _evict(self, record):
        """Release the kernel; loaded history has its own byte budget."""
        self.retire(record)

    def _clear_body(self, record):
        """Release a replayable body for its byte budget or explicit removal."""
        self._evict(record)
        if not record.file:
            return  # Unsaved messages are authoritative, not a replayable cache.
        self.bodyDiscarded.emit(record.key)
        record.messages, record.history, record.tree = [], [], []
        record.resources = {"tools": [], "skills": [], "extensions": [], "diagnostics": [], "toolCatalog":record.resources.get("toolCatalog",[])}
        record.transcript, record.loaded, record.body_bytes = None, False, 0
        record.body_dirty = False
        record.tail_characters = 0
        record.projection_dirty_from = None

    def trim(self):
        def idle():
            return [record for record in self.records.values()
                    if self._has_resources(record) and not self.protected(record)]
        while len(idle()) > max(0, self.limit):
            oldest = next((record for record in idle() if record is not self.current), None)
            if not oldest:
                break  # The current session is retained even when capacity is zero.
            self._evict(oldest)
        self.trim_bodies()

    def trim_bodies(self):
        from .transcript_index import memory_weight
        for record in self.records.values():
            if record.body_dirty:
                record.body_bytes = memory_weight((record.messages, record.history, record.tree, record.resources))
                record.body_dirty = False
        total = sum(record.body_bytes for record in self.records.values())
        for record in self.records.values():
            if total <= self.body_limit:
                break
            if record is self.current or record.terminal_clients or self.protected(record) or not record.file or not record.loaded:
                continue
            released = record.body_bytes
            self._clear_body(record)
            total -= released

    def invalidate(self):
        for record in self.records.values():
            if self.protected(record):
                record.stale = True
            else:
                self.retire(record)

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.subagent_admission.close()
        for record in self.records.values():
            self._cancel_catalogs(record)
        processes = set(self.retiring)
        for record in self.records.values():
            if record.process:
                self.write(record, {"type": "shutdown"})
                processes.add(record.process)
        deadline = time.monotonic() + 2.5
        for process in processes:
            if process.state() != QProcess.NotRunning:
                process.waitForFinished(max(1, int((deadline - time.monotonic()) * 1000)))
        for process in processes:
            if process.state() != QProcess.NotRunning:
                process.kill()
                process.waitForFinished(5000)
        if self._command_host is not None:
            self._command_host.closeWriteChannel()
            if self._command_host.state() != QProcess.NotRunning and not self._command_host.waitForFinished(800):
                self._command_host.kill()
                self._command_host.waitForFinished(200)
        if self._command_host_directory is not None:
            self._command_host_directory.cleanup()
        for record in self.records.values():
            record.process = None
