"""Independent native Pi processes, with an LRU of idle instances."""
from __future__ import annotations

import json
import os
import re
import secrets
import signal
import sys
import time
import uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from weakref import WeakValueDictionary, ref
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory

import shiboken6
from PySide6 import QtCore
from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal
from shiboken6 import isValid
from .npm_config import npm_overrides
from .pi_output import OUTPUT_FAILURE, PiOutput
from .subagent_admission import SubagentAdmission
from .batch import Batch


_DEFAULTS = {
    'SystemDrive': 'C:', 'SystemRoot': r'%SystemDrive%\Windows', 'WINDIR': '%SystemRoot%',
    'ComSpec': r'%SystemRoot%\System32\cmd.exe', 'ProgramData': r'%SystemDrive%\ProgramData',
    'USERPROFILE': r'%SystemDrive%\Users\Default', 'LOCALAPPDATA': r'%USERPROFILE%\AppData\Local',
    'APPDATA': r'%USERPROFILE%\AppData\Roaming', 'TEMP': r'%LOCALAPPDATA%\Temp', 'TMP': '%TEMP%',
}
_CORE = {name.upper(): name for name in _DEFAULTS}
_PATH_KEYS = set('PATH PATHEXT PSMODULEPATH PUBLIC ALLUSERSPROFILE COMMONPROGRAMFILES PROGRAMFILES '
                 'PROGRAMFILES(X86) COMMONPROGRAMFILES(X86) HOMEPATH HOMEDRIVE'.split())
_REFERENCE = re.compile(r'%([^%]+)%')
_PRIVATE = re.compile(r'(?:API_KEY|TOKEN|PASSWORD|SECRET|_AK|_SK|_SECRET_KEY)$', re.I)


def windows_environment(values, expandable=(), *, full=True, parent=None, resolved_base=()):
    """Repair core paths before expanding typed registry values and known path keys."""
    if parent is None:
        parent = os.environ
    base = {key.upper(): value for key, value in parent.items()}
    rows = {key.upper(): (key, value) for key, value in values.items()}
    merged = base | {key: value for key, (_, value) in rows.items()}
    resolving = set()

    remaining = 0

    def inherited(key):
        value = base.get(key, '')
        if key not in resolved_base and _REFERENCE.search(value):
            # Keep the override on the recursion stack while resolving its parent.
            value = resolve((key,), value)
            if _REFERENCE.search(value):
                raise ValueError
        if not value or len(value) > 32767:
            raise ValueError
        return value

    def resolve(key, raw):
        nonlocal remaining
        remaining -= 1
        if remaining < 0:
            raise ValueError
        if key in resolving or len(resolving) >= 16 or len(raw) > 32767:
            raise ValueError
        resolving.add(key)
        try:
            size = len(raw)

            def replace(match):
                nonlocal size
                ref = match[1].upper()
                if _PRIVATE.search(ref) or ref not in merged:
                    return match[0]
                if ref == key or (ref in resolved_base and ref not in rows):
                    value = inherited(ref)
                else:
                    value = resolve(ref, merged[ref])
                size += len(value) - len(match[0])
                if size > 32767:
                    raise ValueError
                return value

            return _REFERENCE.sub(replace, raw)
        finally:
            resolving.remove(key)

    def expand(key, raw):
        nonlocal remaining
        remaining = 32767
        try:
            return resolve(key, raw)
        except ValueError:
            try:
                resolving.add(key)
                return inherited(key)
            except ValueError:
                return raw
            finally:
                resolving.discard(key)

    short = {}
    for key, name in _CORE.items():
        pattern = (r'^[A-Za-z]:\Z' if key == 'SYSTEMDRIVE' else
                   r'^(?:[A-Za-z]:[\\/]|\\\\[^\\/?:*"><|\r\n]+\\[^\\/?:*"><|\r\n]+(?:[\\/].*)?\Z)')
        # Build a bounded chain independent of oversized profile and root paths.
        short[key] = _REFERENCE.sub(lambda m: short[m[1].upper()], _DEFAULTS[name])
        for raw in (merged.get(key, ''), base.get(key, ''), _DEFAULTS[name]):
            value = expand(key, raw)
            if re.match(pattern, value) and not _REFERENCE.search(value) and len(value) <= 32767:
                merged[key] = value
                break
        else:
            merged[key] = short[key]
        if key == 'SYSTEMDRIVE':
            short[key] = merged[key]
        if full:
            rows.setdefault(key, (name, merged.get(key, short[key])))

    allowed = _PATH_KEYS.union(key.upper() for key in expandable)
    return {_CORE.get(key, name): (expand(key, raw) if key not in _CORE and key in allowed
                                   and not _PRIVATE.search(key) else merged[key])
            for key, (name, raw) in rows.items()}


def windows_process_environment(environment):
    values = windows_environment({key: environment.value(key) for key in environment.keys()})
    result = QProcessEnvironment()
    for key, value in values.items():
        result.insert(key, value)
    return result


def windows_registry_environment():
    """Mirror .NET Machine then User, retaining both PATH segments."""
    import winreg

    layers = []
    try:
        for hive, key in ((winreg.HKEY_LOCAL_MACHINE,
                           r'SYSTEM\CurrentControlSet\Control\Session Manager\Environment'),
                          (winreg.HKEY_CURRENT_USER, 'Environment')):
            values, expandable = {}, set()
            layers.append((values, expandable))
            with winreg.OpenKey(hive, key) as handle:
                for i in range(winreg.QueryInfoKey(handle)[1]):
                    name, value, kind = winreg.EnumValue(handle, i)
                    if (not name or kind not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ)
                            or name.upper() in ('NODE_PATH', 'NODE_OPTIONS')
                            or name.upper().endswith(('API_KEY', 'ACCESS_TOKEN', '_AK', '_SK', '_SECRET_KEY', '_SECURITY_TOKEN'))):
                        continue
                    if kind == winreg.REG_EXPAND_SZ:
                        expandable.add(name.upper())
                    folded = name.upper()
                    values[folded] = ('Path' if folded == 'PATH' else name, value)
    except OSError:
        return None  # Allow the bridge to use its original probe.
    (machine, machine_types), (user, user_types) = layers
    # Machine folders can depend on user-only paths such as USERPROFILE.
    context = dict(os.environ)
    context.update({k: v for k, (_, v) in user.items() if k in _CORE and k not in machine})
    resolved = windows_environment(dict(machine.values()), machine_types, parent=context, full=False)
    prior = dict(os.environ)
    prior.update({k.upper(): v for k, v in resolved.items()})
    if resolved.get('Path') and 'PATH' in user and not re.search(r'%PATH%', user['PATH'][1], re.I):
        user['PATH'] = ('Path', '%PATH%;' + user['PATH'][1])
    overrides = windows_environment(dict(user.values()), user_types, parent=prior, full=False,
                                    resolved_base=machine)
    return {k: v for k, v in resolved.items() if k.upper() not in user} | overrides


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


def is_stopping(record):
    """Cancellation remains visible after done, but only a live stop blocks new input."""
    return bool(getattr(record, 'stop_token', '') or
                (record.busy and (getattr(record, 'cancelled', False)
                                  or getattr(record, 'stop_state', '') in ('stop_requested', 'stopping'))))


def can_receive_during_turn(record):
    """Only a live prompt can take a notification at the next Pi tool boundary."""
    return bool(record.phase == 'running' and record.ready and record.process
                and record.action in ('prompt', 'widget-notify', 'resume-model', 'staged-continue')
                and not is_stopping(record))


@dataclass(eq=False)
class SessionState:
    search_leaf: str = ""
    terminal_owned: bool = False
    terminal_hooks: bool = False
    active_hook_owner: object | None = None
    acp_session: bool = False
    terminal_clients: int = 0
    global_agent: str = ""
    im_channel: str = ""
    coordinator_reload_pending: bool = False
    history_only: bool = False
    history_only: bool = False
    cowork: str = ""
    workbench: dict = field(default_factory=dict)
    workbench_starter: str = ''
    # Only assigned by the private builder session opener. Never imported from session metadata.
    cowork_builder: str = ""
    external_pi: bool = False
    external_models: list = field(default_factory=list)
    external_thinking_levels: list = field(default_factory=list)
    external_version: str = ""
    key: str = field(default_factory=lambda: uuid.uuid4().hex)
    id: str = ""
    file: str = ""
    workspace: str = ""
    agent_task_id: str = ""
    agent_task_read_only: bool = False
    model: str = ""
    provider: str = ""
    pending_selection: tuple[str, str] | None = None
    # Per-chat Database preference. ``None`` means inherit the desktop default.
    # Keeping this on the draft is important because a first send promotes the
    # temporary ``pending-*`` id to Pi's real UUID.
    database_enabled: bool | None = None
    staged_starter: tuple[str, str, str] | None = None
    # Legacy per-session home id. DatabaseManager migrates this value while
    # preserving old private data during the transition from data_qa.
    data_qa_id: str = ""
    draft_compaction_model: dict = field(default_factory=dict)
    pending_reasoning_effort: str | None = None
    title: str = "新会话"
    initial_title: str = ""
    home_fallback: bool = False
    pending_manual_title: str = ""
    previous_manual_title: str = ""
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
    deferred_approvals: list = field(default_factory=list)
    approval_notices: list = field(default_factory=list)
    draft: str = ""
    draft_scope: object = None
    draft_loaded: bool = False
    draft_read_failed: bool = False
    draft_deleted: bool = False
    greeting: str = ""
    phase: str = "idle"
    action: str = ""
    fork_source_id: str = ""
    prompt_started: float | None = None
    prompt_started_at: int = 0
    prepared_task: str = ""
    hooks_available: bool = False
    task_attempt: int = 0
    task_record_error: bool = False
    tool_status: str = ""
    preparing_tools: list = field(default_factory=list)
    pet_activity: str = "thinking"
    process: QProcess | None = None
    retiring_process: QProcess | None = None
    buffer: bytes = b""
    ready: bool = False
    prewarming: bool = False
    speculative: bool = False
    warm_command: dict | None = None
    failed: bool = False
    cancelled: bool = False
    stop_state: str = ""
    stop_detail: str = ""
    stop_token: str = ""
    terminal_completion: int = 0
    terminal_acp_owner: object | None = None
    terminal_assistant_error: str | None = None
    stop_requested_at: float = 0.0
    prompt_after_stop: tuple[str, bool] | tuple[str, bool, dict] | None = None
    pending_prompts: list = field(default_factory=list)
    stale: bool = False
    mcp_reload_pending: bool = False
    crashed: bool = False
    operation: bool = False
    queue: list = field(default_factory=list)
    inflight_sends: dict = field(default_factory=dict)
    recovery_pending_queue: list = field(default_factory=list)
    resume_queued_inputs: list = field(default_factory=list)
    resume_inflight_queue: dict = field(default_factory=dict)
    resume_followup_after_done: list = field(default_factory=list)
    active_tool_ids: set = field(default_factory=set)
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
    optimistic_composer_prompt: bool = False
    scroll_y: float = -1
    scroll_index: int = -1
    scroll_body: tuple | None = None
    body_epoch: int = 0
    live_revision: int = 0
    scroll_revision: int = -1
    scroll_source: int = 0
    pending_viewport: object = None
    located_entry: tuple | None = None
    scroll_native: int = -1
    scroll_message: int = 0
    scroll_entry: str = ''
    scroll_segment: int = 0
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
    # Opaque task-scoped multimodal configuration snapshot.  The value is
    # intentionally only an identifier.  Snapshot data and credentials stay
    # in the Python gateway registry and never enter the Pi command payload.
    generation_context_id: str = ""
    generation_children: dict = field(default_factory=dict)

    def update_generation_children(self, registry, *, done=False):
        """Retain a command only for children it started, through final reporting."""
        from .subagents import ACTIVE
        remaining = {('agent', key) for key, row in self.subagents.items() if row.get('status') in ACTIVE}
        remaining.update(('job', job['id']) for job in self.background_jobs)
        for token, children in list(self.generation_children.items()):
            # Finished jobs can still trigger a model turn to report their results.
            active = children & remaining
            remaining -= children
            if self.background_job_reporting:
                active.update(child for child in children if child[0] == 'job')
            if active:
                self.generation_children[token] = active
            else:
                registry.release(token)
                del self.generation_children[token]
        if done and self.generation_context_id:
            if remaining or self.background_job_reporting:
                self.generation_children[self.generation_context_id] = remaining or {('job', None)}
            else:
                registry.release(self.generation_context_id)
            self.generation_context_id = ""

    @property
    def background_jobs_active(self):
        return bool(self.background_jobs or self.background_job_reporting)

    @property
    def busy(self):
        return self.phase != "idle" or self.operation

    @busy.setter
    def busy(self, value):
        self.phase = (self.phase if self.phase != "idle" else "working") if value else "idle"


@dataclass
class _Standby:
    key: tuple
    process: QProcess
    output: PiOutput | None
    discarding: bool = False


@dataclass
class _Activation:
    expected: bytes
    timer: QTimer
    restart: tuple
    queued: list[bytes] = field(default_factory=list)


@dataclass
class _WorkerStart:
    timer: QTimer
    restart: tuple
    retried: bool
    replay_safe: bool = True
    pid: int = 0
    timed_out: bool = False
    job: object = None


class PiSessionPool(QObject):
    event = Signal(object, object)
    batchReply = Signal(object, object, object)
    bodyDiscarded = Signal(str, int)
    recordRetiring = Signal(str)
    idleViewExpired = Signal(object)
    IDLE_TIMEOUT_MS = 30_000
    BACKGROUND_IDLE_MS = 8_000
    WORKER_READY_TIMEOUT_MS = 60_000
    STANDBY_TIMEOUT_MS = 75_000
    _blank_process = None

    def __init__(self, parent=None, limit=3, body_limit=32 * 1024 * 1024, *, command_log_profile=None):
        super().__init__(parent)
        self.limit = limit
        self.body_limit = body_limit
        self.trim_prefetch = None
        self.records = OrderedDict()
        self.current = None
        self._warm_previous = None
        self.retiring = set()
        self._starting = {}
        self._idle_timers = {}
        self.has_pending_input = None
        self.closing = False
        self._standby = None
        self._activations = {}
        self._standby_timer = QTimer(self)
        self._standby_timer.setSingleShot(True)
        self._standby_timer.timeout.connect(self.discard_standby)
        self.catalog_requests = {}
        self.subagent_admission = SubagentAdmission(self._send_admission)
        self._batch_io = ThreadPoolExecutor(thread_name_prefix="batch-git")
        self._batch_locks = WeakValueDictionary()
        self._batches = {}
        self.batchReply.connect(self._batch_reply)
        self._admission_broken = set()
        self._command_host = None
        self._command_host_directory = None
        self._command_host_auth = secrets.token_hex(32)
        self._command_log_profile = Path(command_log_profile).resolve() if command_log_profile else None
        self._spool_timer = QTimer(self)
        self._spool_timer.setInterval(25)
        self._spool_timer.timeout.connect(self._pump_spools)
        self._spools = OrderedDict()
        self._trim_timer = QTimer(self)
        self._trim_timer.setSingleShot(True)
        self._trim_timer.timeout.connect(self.trim)

    def _generation_contexts(self):
        """Return the controller-owned snapshot registry, when available.

        Keeping this lookup lazy avoids coupling the process pool to Gateway's
        construction order and keeps the pool usable in the existing tests.
        """
        controller = self.parent()
        gateway = getattr(controller, "gateway", None)
        return getattr(gateway, "generation_contexts", None)

    def _release_generation_contexts(self, record):
        registry = self._generation_contexts()
        if registry is not None:
            registry.release_session(record.key)
            record.generation_children.clear()

    def query_catalog(self, record, kind, callback, **arguments):
        """Read the owning live Pi without changing its turn, model or busy state."""
        if record.stale or record.global_agent:
            return False
        return self._query_live(record, {'type': 'widget_catalog', 'kind': kind, **arguments}, callback)

    def query_job_output(self, record, session_id, job_id, offsets, callback):
        return self._query_live(record, {
            'type': 'background_job_output', 'sessionId': session_id, 'jobId': job_id,
            **{key: offsets[key] for key in ('stdoutOffset', 'stderrOffset', 'stdinRevision', 'initial') if key in offsets},
        }, callback)

    def _query_live(self, record, request, callback):
        if self.closing or not record.process or not record.ready:
            return False
        if len(self.catalog_requests) >= 16:
            return False
        identifier = uuid.uuid4().hex
        timer = QTimer(self)
        timer.setSingleShot(True)
        self.catalog_requests[identifier] = (record, record.process, callback, timer)
        timer.timeout.connect(lambda: self._catalog_reply(record, {'id': identifier, 'ok': False, 'error': 'Pi directory read timed out'}))
        timer.start(10000)
        self.write(record, {**request, 'id': identifier})
        return True

    def _catalog_reply(self, record, event):
        request = self.catalog_requests.get(event.get('id'))
        if not request or request[0] is not record or request[1] is not record.process:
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
            if record.process or record.file:
                self.discard_standby()
            previous = self.current
            self.current = record
            self._cancel_idle(record.key)
            if previous is not None and previous is not record:
                older = self.records.get(self._warm_previous)
                self._warm_previous = previous.key
                # Keep the last switch warm. Don't extend an earlier deadline
                # or shorten the independent transcript retention window.
                if older is not None and older is not record and older.process and older.file:
                    timer = self._idle_timers.get(older.key)
                    if (timer is not None and shiboken6.isValid(timer)
                            and (remaining := timer.remainingTime()) > self.BACKGROUND_IDLE_MS):
                        timer.setProperty('viewDeadline', time.monotonic() + remaining / 1000)
                        timer.start(self.BACKGROUND_IDLE_MS)
                self._schedule_idle(previous)
        elif record is not self.current and record.process:
            self._schedule_idle(record)
        self.trim()

    def _cancel_idle(self, key):
        timer = self._idle_timers.pop(key, None)
        if timer is not None and shiboken6.isValid(timer):
            timer.stop()
            timer.timeout.disconnect(self._idle_timeout)
            timer.deleteLater()

    def _idle_candidate(self, record):
        return (not self.closing and shiboken6.isValid(self) and record is not None and record is not self.current
                and not (record.global_agent or record.im_channel or getattr(record, "terminal_owned", False))
                and not record.id.startswith('pending-')
                and (record.transcript is not None or (record.process is not None and bool(record.file))))

    def _schedule_idle(self, record, *, view_deadline=None):
        if not self._idle_candidate(record):
            return
        key = record.key
        timer = self._idle_timers.get(key)
        if timer is None or not shiboken6.isValid(timer):
            timer = self._idle_timers[key] = QTimer(self)
            timer.setTimerType(QtCore.Qt.PreciseTimer)
            timer.setSingleShot(True)
            timer.setProperty('sessionKey', key)
            timer.timeout.connect(self._idle_timeout)
        if timer.property('viewDeadline') and key != self._warm_previous and record.process and record.file:
            # New activity restarts both grace periods.
            timer.setProperty('viewDeadline', time.monotonic() + self.IDLE_TIMEOUT_MS / 1000)
            timer.start(self.BACKGROUND_IDLE_MS)
        else:
            timer.setProperty('viewDeadline', None)
            timer.start(self.IDLE_TIMEOUT_MS if view_deadline is None
                        else max(0, round((view_deadline - time.monotonic()) * 1000)))

    def _idle_timeout(self):
        timer = self.sender()
        if self.closing or timer is None or not shiboken6.isValid(timer):
            return
        key = timer.property('sessionKey')
        if self._idle_timers.get(key) is timer and not timer.isActive():
            if (deadline := timer.property('viewDeadline')) is not None:
                record = self.records.get(key)
                self._cancel_idle(key)
                if self._idle_candidate(record):
                    self.retire_if_idle(record)
                    self._schedule_idle(record, view_deadline=deadline)
            else:
                self._expire_idle(key)

    def retire_if_idle(self, record):
        # Retiring revokes Database access. Leave active owners to normal eviction.
        if getattr(record, 'data_grant', None) or getattr(record, 'data_lease', None):
            return False
        if (not self.closing and self.records.get(record.key) is record and record is not self.current
                and record.process and record.ready and not getattr(record, "terminal_owned", False) and not record.im_channel
                and not record.agent_task_id and not record.acp_session and not self._eviction_blocked(record)):
            self.retire(record)
            return True
        return False

    def _eviction_blocked(self, record):
        if (self.protected(record) or record.terminal_clients or record.compaction_running
                or record.prewarming or record.speculative or record.warm_command or record.queue or record.active_tool_ids
                or record.pending_prompts or record.preparing_tools
                or record.pending_manual_title or record.index_running or record.index_pending
                or record.recovery_pending_queue or record.resume_queued_inputs or record.resume_inflight_queue
                or record.resume_followup_after_done or record.optimistic_user or record.stop_token
                or record.prompt_after_stop or record.buffer or getattr(record, 'data_starting', False)
                or getattr(record, 'data_learning', None) or getattr(record, 'database_clarification', '')):
            return True
        if self.has_pending_input and self.has_pending_input(record):
            return True
        if any(request[0] is record for request in self.catalog_requests.values()):
            return True
        # An admission may already be granted before the first progress event.
        process = record.process
        admission = self.subagent_admission
        if process is None:
            return False
        if (any(owner is process for owner, _ in admission.active)
                or any(owner is process for owner, _ in admission.waiting)):
            return True
        if isinstance(process, QProcess) and (not shiboken6.isValid(process) or not record.ready
                                             or process.bytesToWrite() or process.bytesAvailable()):
            return True
        output = self._spools.get(process)
        if output is None:
            return False
        # The deadline can precede the next spool pump. Leave any new bytes
        # queued for normal dispatch, including a partial final event.
        try:
            return bool(output.exit_code is not None or output.pending or output.partial or output.fill())
        except OSError:
            return True  # The spool pump owns error reporting and cleanup.

    def _expire_idle(self, key):
        record = self.records.get(key)
        if not self._idle_candidate(record):
            self._cancel_idle(key)
            return
        if (record.process and not record.ready) or self._eviction_blocked(record):
            self._schedule_idle(record)
            return
        self._cancel_idle(key)
        if record.process and record.file:
            self.retire(record)
        if record.transcript is not None:
            self.idleViewExpired.emit(record)

    def find(self, session_id):
        return next((record for record in self.records.values() if record.id == session_id), None) if session_id else None

    def write(self, record, payload):
        if record.process:
            if isinstance(record.process, QProcess) and record.process in self._spools:
                if not self.closing and self._spool_timer.interval() > 25:
                    self._spool_timer.start(25)
            if record.key in self._idle_timers:
                self._schedule_idle(record)
            data = (json.dumps(payload, ensure_ascii=False) + "\n").encode()
            if isinstance(record.process, QProcess) and (claim := self._activations.get(record.process)):
                claim.queued.append(data)
            else:
                record.process.write(data)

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
        from . import native_diagnostics
        if os.environ.get("UMEKO_DISABLE_COMMAND_HOST") == "1":
            native_diagnostics.record_fallback(
                "command-host",
                stage="disabled",
                reason="Disabled by environment variable UMEKO_DISABLE_COMMAND_HOST=1",
                increment_failures=False,
            )
            return
        bundle = getattr(sys, "_MEIPASS", None)
        directory = Path(bundle) / "command-host" if bundle else Path(__file__).resolve().parents[1] / "build/command-host"
        executable = directory / ("umeko-command-host.exe" if os.name == "nt" else "umeko-command-host")
        if not executable.is_file():
            native_diagnostics.record_fallback(
                "command-host",
                stage="missing",
                path=executable,
                reason="Native executable not found",
                detail=f"Expected path: {executable}",
                increment_failures=False,
            )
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
                root = windows_environment({'SystemRoot': os.environ.get('SystemRoot', '')})
                host_environment.insert("SystemRoot", root.get('SystemRoot', r'C:\Windows'))
            host_environment.insert("UMEKO_COMMAND_HOST_AUTH", self._command_host_auth)
            host.setProcessEnvironment(host_environment)
            host.setStandardOutputFile(QProcess.nullDevice())
            host.setStandardErrorFile(QProcess.nullDevice())
            host.started.connect(
                lambda exe=executable: native_diagnostics.record_ok("command-host", path=exe, detail="Running")
            )
            host.errorOccurred.connect(
                lambda err, exe=executable: native_diagnostics.record_fallback(
                    "command-host",
                    stage="spawn",
                    path=exe,
                    reason=f"QProcess error: {err}",
                ) if err == QProcess.FailedToStart else None
            )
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

    @staticmethod
    def _launch_key(program, bridge, agent, spool_events):
        return (str(program), str(bridge), tuple(sorted(npm_overrides(agent).items())),
                spool_events, bool(agent.get("automaticWorktrees")))

    def _launch_environment(self, program, agent):
        environment = QProcessEnvironment.systemEnvironment()
        for key in environment.keys():
            if (key.upper() in ("NODE_OPTIONS", "NODE_PATH", "NODE_COMPILE_CACHE", "PI_OFFLINE",
                                "UMEKO_PI_OUTPUT_DIR", "UMEKO_PI_OUTPUT_WAKE", "UMEKO_SCRATCH_DIR",
                                "PI_SESSION_ID", "PI_SESSION_FILE")
                    or key.upper().startswith("UMEKO_COMMAND_HOST")
                    or key.upper().endswith(("API_KEY", "ACCESS_TOKEN", "_AK", "_SK", "_SECRET_KEY", "_SECURITY_TOKEN"))):
                environment.remove(key)
        for key, value in npm_overrides(agent).items():
            for existing in environment.keys():
                if existing.lower() == key: environment.remove(existing)
            environment.insert(key, value)
        environment.insert("PATH", os.path.dirname(program) + os.pathsep + environment.value("PATH"))
        if os.name == "nt":
            environment = windows_process_environment(environment)
            frozen = getattr(sys, "frozen", False)
            # Avoid the extra venv redirector process for the command host.
            executable = sys.executable if frozen else getattr(sys, "_base_executable", sys.executable)
            environment.insert("UMEKO_BASH_JOB_HOST", executable)
            if not frozen:
                environment.insert("UMEKO_BASH_JOB_SCRIPT", str(Path(__file__).resolve().parents[1] / "main.py"))
        bundle = getattr(sys, "_MEIPASS", None)
        native_root = Path(bundle) if bundle else Path(__file__).resolve().parents[1] / "build"
        helper = "umeko-code-intel.exe" if os.name == "nt" else "umeko-code-intel"
        environment.insert("UMEKO_CODE_INTEL", str(native_root / "code-intel" / helper))
        self._configure_command_host(environment)
        return environment

    @staticmethod
    def _configure_process(process, program, bridge, environment, output, data_dir, *, standby=False):
        # A standby can be claimed after started. Establish its process group
        # at launch, before it can create any session-owned children.
        if os.name != "nt":
            process.setUnixProcessParameters(QProcess.UnixProcessFlag.CreateNewSession)
        if data_dir and Path(bridge).name == "bridge.mjs":
            # Node creates the directory and falls back to uncached execution
            # on read-only profiles. V8 adds its own Node/architecture scope.
            cache = Path(data_dir) / "cache/node-compile" / Path(bridge).parent.name
            environment.insert("NODE_COMPILE_CACHE", str(cache))
        if output:
            environment.insert("UMEKO_PI_OUTPUT_DIR", str(output.path))
            environment.insert("UMEKO_PI_OUTPUT_WAKE", "1")
        process.setStandardErrorFile(QProcess.nullDevice())
        process.setProcessEnvironment(environment)
        process.setProgram(program)
        process.setArguments([str(bridge), "--standby"] if standby else [str(bridge)])

    def warm_blank(self, program, bridge, agent, data_dir, *, spool_events=False):
        """Import the bridge without a record, command channel credentials or user environment."""
        from .windows_job import manage_qprocess
        key = self._launch_key(program, bridge, agent, spool_events)
        if self._standby and self._standby.key != key:
            self.discard_standby()
        other = PiSessionPool._blank_process
        if len(self._idle_records()) >= self.limit:
            self.discard_standby()
            return
        if self.closing or key[-1] or self._standby or (other and other() and isValid(other())):
            return
        output = PiOutput(None) if spool_events else None
        process = manage_qprocess(QProcess(self))
        # Never inherit a caller's cwd, auth, session variables or shell hooks.
        process.setWorkingDirectory(str(Path(bridge).parent))
        environment = QProcessEnvironment()
        for name in ("SystemRoot", "WINDIR", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE",
                     "LANG", "TZ", "NODE_DISABLE_COMPILE_CACHE"):
            if name in os.environ:
                environment.insert(name, os.environ[name])
        if os.name == 'nt':
            environment = windows_process_environment(environment)
        self._configure_process(process, program, bridge, environment, output, data_dir, standby=True)
        self._standby = _Standby(key, process, output)
        PiSessionPool._blank_process = ref(process)
        process.finished.connect(lambda *_: self._standby_exited(process))
        process.errorOccurred.connect(lambda error: self._standby_exited(process)
                                     if error == QProcess.FailedToStart else None)
        self._standby_timer.start(self.STANDBY_TIMEOUT_MS)
        process.start()

    def _standby_exited(self, process):
        if self._standby and self._standby.process is process:
            self._standby_timer.stop()
            if self._standby.output:
                self._standby.output.close()
            self._standby = PiSessionPool._blank_process = None
            process.deleteLater()

    def discard_standby(self):
        blank = self._standby
        if blank and not blank.discarding:
            blank.discarding = True
            self._standby_timer.stop()
            blank.process.kill()

    def _claim_standby(self, record, key):
        blank = self._standby
        if not blank or blank.discarding:
            return None
        process = blank.process
        # Drain an already signalled exit before transferring event ownership.
        if process.state() == QProcess.Running:
            process.waitForFinished(0)
        if self._standby is not blank:
            return None
        try:
            dirty = blank.output.fill() if blank.output else process.bytesAvailable()
        except OSError:
            dirty = True
        if (dirty or process.state() == QProcess.NotRunning or record.external_pi or record.file
                or key != blank.key or key[-1]):
            self.discard_standby()
            return None
        self._standby_timer.stop()
        self._standby = PiSessionPool._blank_process = None
        return blank

    def _activate(self, process, data):
        # Both transports must begin with the exact private ACK. Check even
        # partial bytes before normal JSON parsing or spool delta unpacking.
        claim = self._activations[process]
        if not claim.timer.isActive() or not claim.expected.startswith(data) or process.state() != QProcess.Running:
            claim.timer.stop()
            process.kill()
            return
        claim.expected = claim.expected[len(data):]
        if not claim.expected:
            self._activations.pop(process)
            claim.timer.stop()
            # ACK only accepts the private launch frame. The worker hasn't
            # received the session command yet and still owes a real ready.
            start = self._starting[process]
            # Extra queued commands may have independent effects. Once handed
            # to the worker they cannot be safely replayed as a batch.
            if len(claim.queued) != 1:
                start.replay_safe = False
            start.timer.start(self.WORKER_READY_TIMEOUT_MS)
            for frame in claim.queued:
                process.write(frame)

    def _retry_activation(self, record, process):
        claim = self._activations.pop(process)
        claim.timer.stop()
        if start := self._cancel_start(process):
            self._kill_start_group(start)
        self._batches.pop(process, None)  # FailedToStart has no finished signal.
        self._cleanup_spool(process)
        if self.closing or record.process is not process or record.cancelled or is_stopping(record):
            self._finish_record(record, process)
            return
        # No session command has reached the worker. Keep the record and
        # leases intact, and never claim a second standby on this retry.
        process.deleteLater()
        program, bridge, payload, spool_events = claim.restart
        self.start(record, program, bridge, payload, spool_events=spool_events, _retry=claim.queued, _retried=True)

    def _cancel_start(self, process):
        start = self._starting.pop(process, None)
        if start:
            start.timer.stop()
            start.timer.deleteLater()
        return start

    @staticmethod
    def _kill_start_group(start):
        if start.job:
            try:
                start.job.terminate()
            except OSError:
                start.job.close()
        elif os.name != "nt":
            # CreateNewSession makes the worker PID its PGID. Descendants can
            # outlive the leader, so use the saved ID even after finished.
            pgid = start.pid
            if pgid <= 0 or pgid == os.getpgrp():
                return
            try:
                os.killpg(pgid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            start.pid = 0

    def _watch_start(self, record, process, restart, retried):
        from .windows_job import DedicatedJob

        timer = QTimer(process)
        timer.setSingleShot(True)
        timer.setTimerType(QtCore.Qt.PreciseTimer)
        start = self._starting[process] = _WorkerStart(timer, restart, retried)

        def started():
            if self.closing or record.process is not process or self._starting.get(process) is not start:
                process.kill()
                return
            start.pid = process.processId()
            if os.name == "nt":
                # Assign before writing the first command. The shared desktop
                # job cannot terminate one worker independently of its peers.
                try:
                    job = DedicatedJob()
                    process.finished.connect(job.close)
                    if job.assign_pid(start.pid):
                        start.job = job
                        return
                except OSError:
                    pass
                process.kill()

        def expired():
            if (self.closing or record.process is not process or self._starting.get(process) is not start
                    or process.state() == QProcess.NotRunning):
                return
            # The wake notification and timer may be queued in either order.
            # Only drain this worker, including ready behind a full dispatch batch.
            output = self._spools.get(process)
            if output is None and process.bytesAvailable():
                self._read(record, process)
                if self._starting.get(process) is not start or self.closing or record.process is not process:
                    return
            while output is not None:
                # A pending batch skips the file read, so check disk once it drains.
                had_pending = bool(output.pending)
                self._read_spool(output, process)
                if (record.ready or self.closing or record.process is not process
                        or self._starting.get(process) is not start or process.state() == QProcess.NotRunning
                        or output.read_failed or self._spools.get(process) is not output):
                    return
                if not had_pending and not output.pending and not output.may_have_more:
                    break
            start.timed_out = True
            self._kill_start_group(start)
            process.kill()  # Restart only from finished, after the old worker exits.

        if process.state() == QProcess.Running:
            started()
        else:
            process.started.connect(started, QtCore.Qt.SingleShotConnection)
        timer.timeout.connect(expired)
        if process not in self._activations:
            timer.start(self.WORKER_READY_TIMEOUT_MS)

    def start(self, record, program, bridge, payload, *, spool_events=False, _retry=None, _retried=False):
        from .windows_job import manage_qprocess
        agent = payload.get("agent") or {}
        environment = self._launch_environment(program, agent)
        blank = None if _retried or _retry is not None else self._claim_standby(
            record, self._launch_key(program, bridge, agent, spool_events))
        if blank:
            process, output = blank.process, blank.output
            token = secrets.token_hex(16)
            ack = {"type": "standbyActivated", "claimToken": token}
            timer = QTimer(process)
            timer.setSingleShot(True)
            timer.timeout.connect(process.kill)
            self._activations[process] = _Activation(
                (json.dumps(ack, separators=(",", ":")) + "\n").encode(), timer,
                (program, bridge, payload, spool_events))
            timer.start(self.STANDBY_TIMEOUT_MS)
            if output:
                output.record = record
        else:
            output = PiOutput(record) if spool_events else None
            process = manage_qprocess(QProcess(self))
            self._configure_process(process, program, bridge, environment, output,
                                    None if record.external_pi else payload.get("dataDir"))
            if agent.get("automaticWorktrees"):
                process.setWorkingDirectory(payload.get("workspace") or payload["defaultCwd"])
        record.process, record.buffer, record.ready = process, b"", False
        record.crashed = False
        payload = {**payload, "desktopSubagentAdmission": True}
        if sys.platform == 'win32' and not record.external_pi and Path(bridge).name == 'bridge.mjs':
            payload['desktopRegistryProbe'] = True
        if (payload.get("workspace") and payload.get("dataDir") and not record.global_agent
                and not record.external_pi and not record.cowork and not record.agent_task_id
                and not payload.get("remoteWorkspace")
                and not payload.get("pluginSessionPolicy") and not payload.get("terminalOwned")):
            alive = Event()
            alive.set()
            self._batches[process] = Batch(payload["workspace"], Path(payload["dataDir"]) / "batch-worktrees",
                                           self._batch_locks, lambda: alive.is_set() and not self.closing)

            def release_batch():
                alive.clear()
                self._batches.pop(process, None)

            process.finished.connect(release_batch)
            payload["desktopBatch"] = True
        if output:
            self._spools[process] = output
            process.readyReadStandardOutput.connect(lambda: self._spool_signal(process))
        else:
            process.readyReadStandardOutput.connect(lambda: self._read(record, process))

        def initialize():
            if record.process is not process:
                return
            if blank:
                # Private first frame, never part of the session or event stream.
                bindings = {key: environment.value(key) for key in environment.keys()}
                frame = (json.dumps([os.getcwd(), bindings, token]) + "\n").encode()
                if process.write(frame) != len(frame):
                    process.kill()
            elif _retry is not None:
                for frame in _retry:
                    process.write(frame)
            else:
                self.write(record, payload)

        if blank:
            self.write(record, payload)
        process.finished.connect(lambda code, _: self._finished(record, process, code))
        process.errorOccurred.connect(lambda error: self._error(record, process, error))
        # Replay only the original startup frames. Later replies (registry,
        # admissions, etc.) belong exclusively to this process.
        queued = self._activations[process].queued if blank else _retry
        self._watch_start(record, process, (program, bridge, payload, spool_events, queued), _retried)
        # A snapshot fork creates its new transcript inside init(), before ready.
        if payload.get("type") == "fork" and payload.get("targetFile"):
            self._starting[process].replay_safe = False
        if process.state() == QProcess.Running:
            initialize()
        else:
            process.started.connect(initialize)
            if not blank:
                process.start()
        if output and (not self._spool_timer.isActive() or self._spool_timer.interval() > 25):
            self._spool_timer.start(25)
        self.touch(record, dirty=False)

    def _read(self, record, process):
        if record.process is not process or self.closing:
            return
        data = bytes(process.readAllStandardOutput())
        if process in self._activations:
            self._activate(process, data)
        else:
            self._consume(record, process, data)

    def _consume(self, record, process, data):
        *lines, record.buffer = (record.buffer + data).split(b"\n")
        self._dispatch(record, process, lines)

    def _batch_reply(self, record, process, reply):
        if record.process is process and not self.closing:
            self.write(record, reply)

    def _batch_request(self, record, process, event):
        batch = self._batches.get(process)

        def work():
            reply = dict(type="batch-reply", id=event.get("id"))
            try:
                if batch is None:
                    raise ValueError("Batch requires a local session")
                reply["value"] = batch.request(event)
            except Exception as error:
                reply["error"] = str(error)[:1500] or "Batch operation failed"
            self.batchReply.emit(record, process, reply)
        self._batch_io.submit(work)

    def _dispatch(self, record, process, lines):
        if lines and record.process is process and record.key in self._idle_timers:
            self._schedule_idle(record)
        for line in lines:
            if record.process is not process or self.closing:
                return
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if (start := self._starting.get(process)) and start.timed_out:
                return
            if event.get("type") in ("ready", "warm_error", "done"):
                self._cancel_start(process)
            elif start and event.get("type") in ("error", "batch-request", "subagent_admission", "session"):
                start.replay_safe = False
            if event.get('type') in ('widget_catalog', 'background_job_output'):
                self._catalog_reply(record, event)
            elif event.get('type') == 'batch-request':
                self._batch_request(record, process, event)
            elif event.get('type') == 'shell-registry' and sys.platform == 'win32' and not record.external_pi:
                # Return only over the private input pipe, never the event spool.
                self.write(record, {'type': 'shell-registry-result', 'id': event.get('id'),
                                    'values': windows_registry_environment()})
            elif event.get('type') == 'subagent_admission':
                if process not in self._admission_broken and process.state() != QProcess.NotRunning:
                    self.subagent_admission.event(process, event)
            else:
                self.event.emit(record, event)

    def _spool_signal(self, process):
        # stdout is only a doorbell. Never parse it as a second event stream.
        data = bytes(process.readAllStandardOutput())
        output = self._spools.get(process)
        if output is not None and output.wake_received(data):
            self._wake_spools()

    def _wake_spools(self):
        if not self.closing and (not self._spool_timer.isActive() or self._spool_timer.interval() != 0):
            self._spool_timer.start(0)

    def _pump_spools(self):
        # Rotate through live workers so a busy session cannot starve the others.
        deadline = time.monotonic() + .008
        for process in tuple(self._spools):
            output = self._spools.get(process)
            if output is None:
                continue
            self._spools.move_to_end(process)
            self._read_spool(output, process, deadline=deadline)
            if time.monotonic() >= deadline:
                break
        if not self._spools:
            self._spool_timer.stop()
        elif not self.closing:
            # Old runtimes never signal. Preserve their polling cadence and
            # always drain backlog, partial lines and exit tails promptly.
            active = time.monotonic() >= deadline or any(
                not out.notifies or out.pending or out.partial or out.may_have_more
                or out.exit_code is not None or out.record.busy
                for out in self._spools.values())
            interval = 25 if active else 250
            if self._spool_timer.interval() != interval:
                self._spool_timer.setInterval(interval)

    def _read_spool(self, output, process, *, deadline=None):
        record = output.record
        if self.closing or record.process is not process:
            if output.exit_code is not None:
                self._finish_record(record, process)
            return
        try:
            if process in self._activations:
                if data := output.read_chunk():
                    self._activate(process, data)
                return
            progress = bool(output.pending)
            if not progress:
                # Drain large single-line payloads (e.g. multi-MB state + done)
                # within the tick budget instead of stalling one chunk per tick.
                while not output.pending:
                    if not output.fill():
                        break
                    progress = True
                    if deadline is not None and time.monotonic() >= deadline:
                        break
        except OSError:
            output.read_failed = True
            if output.exit_code is None and process.state() != QProcess.NotRunning:
                process.kill()
            else:
                self._finish_record(record, process, "无法读取 Pi 输出暂存，内核已停止。")
            return
        if progress:
            self._dispatch(record, process, output.take())
        elif output.exit_code is not None:
            message = "Pi 输出暂存已满或无法写入，内核已停止。" if output.exit_code == OUTPUT_FAILURE else ""
            self._finish_record(record, process, message)

    def _cleanup_spool(self, process):
        output = self._spools.pop(process, None)
        if output:
            output.close()

    def _error(self, record, process, error):
        if process in self._activations:
            if error == QProcess.FailedToStart:
                self._retry_activation(record, process)
            elif error in (QProcess.WriteError, QProcess.ReadError):
                process.kill()
            return
        if error == QProcess.WriteError:
            self._break_admission(process)
        if error == QProcess.FailedToStart:
            self._cancel_start(process)
            self._batches.pop(process, None)
        if record.process is process and error == QProcess.FailedToStart:
            self.subagent_admission.owner_exited(process)
            self._admission_broken.discard(process)
            self._release_runtime_owner(record)
            record.process = None
            self._release_generation_contexts(record)
            record.crashed = True
            self._cleanup_spool(process)
            self.event.emit(record, {"type": "exit", "message": "Pi 内核启动失败，请检查 Node.js 和内核设置"})
            process.deleteLater()

    def _finished(self, record, process, code=0):
        if process in self._activations:
            self._retry_activation(record, process)
            return
        self.subagent_admission.owner_exited(process)
        self._admission_broken.discard(process)
        start = self._starting.get(process)
        if start:
            start.timer.stop()
            if os.name != "nt":
                self._kill_start_group(start)
            if start.timed_out:
                self._cancel_start(process)
                if (start.replay_safe and not start.retried and not self.closing and record.process is process
                        and not record.cancelled and not is_stopping(record)):
                    self._cleanup_spool(process)
                    process.deleteLater()
                    program, bridge, payload, spool, queued = start.restart
                    self.start(record, program, bridge, payload, spool_events=spool, _retry=queued, _retried=True)
                else:
                    self._finish_record(record, process, "Pi 内核启动超时，未能就绪，请重试。")
                return
        output = self._spools.get(process)
        if output and record.process is process and not self.closing and not output.read_failed:
            # The OS child has exited. Deliver the tail across timer ticks
            # before emitting the session's exit event.
            output.exit_code = code
            self._wake_spools()
            return
        if not output:
            self._read(record, process)
        message = "无法读取 Pi 输出暂存，内核已停止。" if output and output.read_failed else ""
        self._finish_record(record, process, message)

    def _finish_record(self, record, process, message=""):
        from .database import release
        start = self._cancel_start(process)
        if start and start.retried and not message:
            message = "Pi 内核启动失败，就绪前已退出。"
        if record.retiring_process is process:
            record.retiring_process = None
        if record.process is process:
            self._release_runtime_owner(record)
            self._release_generation_contexts(record)
            record.generation_context_id = ""
            release(record)
            self._cancel_catalogs(record)
            record.process, record.buffer = None, b""
            if not self.closing:
                record.crashed = True
                self.event.emit(record, {"type": "exit", **({"message": message} if message else {})})
        self.retiring.discard(process)
        self._cleanup_spool(process)
        process.deleteLater()

    def retire(self, record):
        """Dispose an idle instance without blocking navigation on process exit."""
        self.recordRetiring.emit(record.key)
        # An unclaimed worker has no draft resources. Retiring a draft (e.g.
        # after editing skills) leaves its original idle deadline intact.
        from .database import release
        self._release_runtime_owner(record)
        self._release_generation_contexts(record)
        record.generation_context_id = ""
        release(record)
        if getattr(record, 'database_clarification', '') and (daemon := getattr(record, 'database_turn_daemon', None)):
            record.database_clarification = ''
            record.database_turn_daemon = None
            if not daemon.closed.is_set():
                daemon.worker.submit(daemon.cleanup_documents, record.data_qa_id)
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
        if isinstance(process, QProcess) and (start := self._cancel_start(process)):
            if claim := self._activations.pop(process, None):
                claim.timer.stop()
            self._kill_start_group(start)
            process.kill()
        else:
            self.write(record, {"type": "shutdown"})
        record.process, record.ready, record.stale = None, False, False
        if record.background_jobs_active:
            self.event.emit(record, {"type": "background_jobs", "jobs": []})
        self.retiring.add(process)
        if isinstance(process, QProcess) and process.state() != QProcess.NotRunning:
            record.retiring_process = process
        timer = QTimer(process)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: process.kill() if not self.closing and shiboken6.isValid(process)
                              and process in self.retiring and process.state() != QProcess.NotRunning else None)
        timer.start(2500)

    def _release_runtime_owner(self, record):
        """Drop short-lived capability leases whenever a Pi process leaves."""
        manager = getattr(self.parent(), 'localCapabilities', None)
        release = getattr(manager, 'release_runtime_owner', None)
        if callable(release):
            release(getattr(record, 'key', ''))

    @staticmethod
    def protected(record, side=True):
        # A running side question keeps its process; it is cancelled only by
        # clearing the side history or deleting the session.
        return (record.busy or record.subagents_active or record.background_jobs_active
                or bool(record.approval) or record.async_compaction_running
                or bool(getattr(record, 'inflight_sends', None))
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
        if not (record.file or record.history_only):
            return  # Unsaved messages are authoritative, not a replayable cache.
        record.pending_viewport = None
        record.body_epoch += 1
        record.index_request += 1
        record.index_pending = record.history_pending = None
        record.messages, record.history, record.tree = [], [], []
        record.resources = {"tools": [], "skills": [], "extensions": [], "diagnostics": [], "toolCatalog":record.resources.get("toolCatalog",[])}
        record.transcript, record.loaded, record.body_bytes = None, False, 0
        record.body_dirty = False
        record.tail_characters = 0
        record.projection_dirty_from = None
        self.bodyDiscarded.emit(record.key, record.body_epoch)

    def request_trim(self):
        """Share one capacity check across a burst, using live LRU and protection state."""
        if not self.closing and isValid(self) and not self._trim_timer.isActive():
            self._trim_timer.start(0)

    def _idle_records(self):
        return [record for record in self.records.values()
                if self._has_resources(record) and not self.protected(record)]

    def trim(self):
        if self.closing or not isValid(self):
            return
        # A synchronous check (e.g. touch) also satisfies a pending request.
        self._trim_timer.stop()

        if self._standby and len(self._idle_records()) >= self.limit:
            self.discard_standby()
        # A temporarily pinned kernel still occupies a cache slot. Only check
        # for unread spool data when we actually need to evict a candidate.
        while len(candidates := self._idle_records()) > max(0, self.limit):
            oldest = next((record for record in candidates
                           if record is not self.current and not self._eviction_blocked(record)), None)
            if not oldest:
                break
            self._evict(oldest)
        self.trim_bodies()

    def trim_bodies(self):
        from .transcript_index import memory_weight
        for record in self.records.values():
            if record.body_dirty:
                record.body_bytes = memory_weight((
                    record.messages, record.history, record.tree, record.resources, record.attachments,
                    getattr(record.transcript, 'row_metadata', ()), getattr(record.transcript, 'subagent_rows', ())))
                record.body_dirty = False
        total = sum(record.body_bytes for record in self.records.values())
        if self.trim_prefetch:
            self.trim_prefetch(self.body_limit - total)
        for record in self.records.values():
            if total <= self.body_limit:
                break
            if (record is self.current or self._eviction_blocked(record)
                    or not (record.file or record.history_only) or not record.loaded):
                continue
            released = record.body_bytes
            self._clear_body(record)
            total -= released

    def invalidate(self):
        self.discard_standby()
        deferred = 0
        for record in self.records.values():
            if self.protected(record):
                record.stale = True
                deferred += 1
            else:
                self.retire(record)
        return deferred

    def close(self):
        if self.closing or not isValid(self):
            return
        if not shiboken6.isValid(self):
            return
        self.closing = True
        self._trim_timer.stop()
        self._spool_timer.stop()
        for key in tuple(self._idle_timers):
            self._cancel_idle(key)
        self.subagent_admission.close()
        self._batch_io.shutdown(wait=False, cancel_futures=True)
        for record in self.records.values():
            self._cancel_catalogs(record)
        processes = set(self.retiring)
        for process in tuple(self._starting):
            start = self._cancel_start(process)
            if claim := self._activations.pop(process, None):
                claim.timer.stop()
            self._kill_start_group(start)
            process.kill()
            processes.add(process)
        if self._standby:
            processes.add(self._standby.process)
            self.discard_standby()
        for record in self.records.values():
            if record.process:
                if isinstance(record.process, QProcess) and record.process in processes:
                    continue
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
        for process in tuple(self._spools):
            if process.state() == QProcess.NotRunning:
                self._cleanup_spool(process)
        if self._command_host is not None:
            self._command_host.closeWriteChannel()
            if self._command_host.state() != QProcess.NotRunning and not self._command_host.waitForFinished(800):
                self._command_host.kill()
                self._command_host.waitForFinished(200)
        if self._command_host_directory is not None:
            self._command_host_directory.cleanup()
        for record in self.records.values():
            self._release_runtime_owner(record)
            record.process = None
            self._release_generation_contexts(record)
