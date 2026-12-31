"""Read cold transcripts off the UI thread with strict foreground priority.

Foreground clicks run on a dedicated channel that preempts speculative hover
and startup prefetch reads instead of queueing behind them. If a speculative
read is already loading the exact clicked session, it is promoted in-place.
"""
from collections import OrderedDict
from dataclasses import dataclass
import copy
from pathlib import Path
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal, Slot
from .chat_state import ScopeKey
from .legacy_history import is_history_only, read_history
from .session_diagnostics import SessionOpenTrace, diagnostics_enabled
from .transcript_index import (
    Cancelled,
    RECENT_MAX_BYTES,
    RECENT_MESSAGES as INDEX_RECENT_MESSAGES,
    RECENT_MIN_MESSAGES,
)


# Keep speculative reads away from a newly attached view. Its own history
# can start earlier, once the view has finished staging the first frame.
PREFETCH_GRACE_SECONDS = 0.8
RECENT_MESSAGES = INDEX_RECENT_MESSAGES
PREFETCH_SECONDS = 15
PREFETCH_SESSIONS = 10


@dataclass(frozen=True)
class SyncPreview:
    """File identity for a synchronous preview or a completed non-paged Pi state."""
    source: str
    size: int
    mtime_ns: int
    live_revision: int
    rows: tuple
    plain_rows: tuple
    from_bridge: bool = False

    @classmethod
    def capture(cls, record, stat=None, *, bridge_stat=None):
        # The non-paged Pi state republishes plain rows as new dictionaries.
        # Only those scalar fields have identical Python and bridge projections.
        plain = {'entryId', 'role', 'text', 'timestamp', 'error', 'stopReason'}
        comparable = all(row.keys() <= plain and row.get('entryId') and not row.get('error')
                         and row.get('role') in ('user', 'assistant') for row in record.messages)
        return cls(record.file, stat.st_size if stat else bridge_stat['size'],
                   stat.st_mtime_ns if stat else bridge_stat['modifiedMs'] * 1_000_000, record.live_revision,
                   tuple(map(id, record.messages)),
                   tuple(row.copy() for row in record.messages) if comparable else (),
                   from_bridge=bridge_stat is not None)

    @classmethod
    def from_pi_state(cls, record, event):
        """Only a complete, file-backed branch can supersede a live overlay."""
        if (not record.file or not record.messages or not event.get('leafId')
                or event['session'].get('file') != record.file):
            return None
        info = event.get('transcriptStat')
        if (not isinstance(info, dict) or type(info.get('size')) is not int or info['size'] <= 0
                or type(info.get('modifiedMs')) is not int or info['modifiedMs'] <= 0):
            return None
        # Bridge state can contain hidden system entries. Every visible row
        # must have a persisted identity, in branch order, with no extras.
        branch = [(row.get('id'), row.get('role')) for row in record.tree
                  if row.get('role') in ('user', 'assistant')]
        if branch != [(row.get('entryId'), row.get('role')) for row in record.messages]:
            return None
        source = cls.capture(record, bridge_stat=info)
        return source if source.plain_rows else None

    def matches_source(self):
        try:
            stat = Path(self.source).stat()
            if self.from_bridge:
                # runtime/bridge.mjs state() publishes Math.round(mtimeMs).
                return (stat.st_size == self.size and
                        (stat.st_mtime_ns + 500_000) // 1_000_000 == self.mtime_ns // 1_000_000)
            return (stat.st_size, stat.st_mtime_ns) == (self.size, self.mtime_ns)
        except OSError:
            return False


def display_source(record):
    if record.transcript is not None:
        return record.transcript
    preview = getattr(record, 'sync_preview', None)
    if preview and preview.from_bridge and (record.busy or preview.live_revision != record.live_revision):
        return None
    # A Pi handoff or an optimistic/live row takes ownership of the body.
    # Never discard that body to refresh an old synchronous preview.
    if preview and preview.source == record.file and len(preview.rows) == len(record.messages):
        if preview.plain_rows:
            if preview.plain_rows == tuple(record.messages):
                return preview
        elif preview.live_revision == record.live_revision and preview.rows == tuple(map(id, record.messages)):
            return preview
    return None


def current_body(record):
    source = display_source(record)
    return record.busy or source is None or source.matches_source()


def adopt_external_leaf(record, snapshot):
    """A resident kernel must not answer from an older branch on its next prompt."""
    old = display_source(record)
    if record.process and (old is None or old.size != snapshot.size or old.mtime_ns != snapshot.mtime_ns
                           or getattr(old, 'leaf', None) != snapshot.leaf):
        record.stale = True
    record.search_leaf = snapshot.leaf
    record.sync_preview = None


class _JobControl:
    """Thread-safe cancellation and lane-promotion state for one reader thread."""

    __slots__ = ('lock', 'lane', 'token', 'epoch', 'speculation_epoch', 'promoted', 'finished', 'trace')

    def __init__(self, *, lane, token, epoch, speculation_epoch, trace=None):
        self.lock = threading.Lock()
        self.lane = lane
        self.token = token
        self.epoch = epoch
        self.speculation_epoch = speculation_epoch
        self.promoted = False
        self.finished = False
        self.trace = trace


def _file_size(path) -> int:
    if not path:
        return 0
    try:
        return Path(path).stat().st_size
    except OSError:
        return 0


def _call_open_recent(repository, file, *, cancelled, messages, max_bytes, timings):
    try:
        return repository.open_recent(
            file, cancelled=cancelled, messages=messages, max_bytes=max_bytes, timings=timings,
        )
    except TypeError as exc:
        if 'unexpected keyword argument' not in str(exc):
            raise
        return repository.open_recent(file, cancelled=cancelled, messages=messages)


def _call_open(repository, file, *, cancelled, foreground, timings):
    try:
        return repository.open(file, cancelled=cancelled, foreground=foreground, timings=timings)
    except TypeError as exc:
        if 'unexpected keyword argument' not in str(exc):
            raise
        return repository.open(file, cancelled=cancelled)


class SessionPreview(QObject):
    historyResumed = Signal()
    ready = Signal(int, bool)
    completed = Signal(object)

    def __init__(self, controller):
        super().__init__(controller)
        self.controller = controller
        self.request = 0
        self.pending = None
        self.prepared = None
        self._fg_reading = False
        self._bg_reading = False
        self._fg_job = None
        self._bg_job = None
        # Background indexing yields to the conversation being opened.
        self.busy_until = 0.0
        self.direct_token = 0
        self._builder = None
        self.epoch = 0
        self.warm = OrderedDict()
        self._warm_sizes = {}
        self.speculative = OrderedDict()
        self.last_prefetch = OrderedDict()
        self.wheel_scrolling = False
        self.speculation_epoch = 0
        self.prefetch_timer = QTimer(self)
        self.prefetch_timer.setSingleShot(True)
        self.prefetch_timer.timeout.connect(self._start_bg)
        self.completed.connect(self._completed)
        scheduler = getattr(controller, '_startup_scheduler', None)
        if scheduler is not None:
            scheduler.schedule(2, 'transcript_worker_warmup', self._warmup_transcript_worker)
        else:
            self._warmup_transcript_worker()

    def _warmup_transcript_worker(self):
        if self.controller._closing:
            return
        from .transcript_worker import shared_worker
        worker = shared_worker()
        if worker is not None:
            worker.warmup()

    @property
    def reading(self):
        return self._fg_reading or self._bg_reading

    @property
    def foreground_active(self):
        return self._fg_reading or self.pending is not None

    @property
    def foreground_busy(self):
        return self.foreground_active or time.monotonic() < self.busy_until

    @property
    def history_blocked(self):
        return self.foreground_active or self.prepared is not None or self.wheel_scrolling

    def _resume_history(self):
        if not self.history_blocked:
            self.historyResumed.emit()

    def _interrupt_background(self):
        self.speculation_epoch += 1
        from .transcript_worker import shared_worker
        worker = shared_worker()
        if worker is not None:
            worker.cancel_prefetch()

    def _is_loaded_current(self, session_id):
        record = self.controller._pool.find(session_id)
        return bool(record and record.loaded and current_body(record))

    @Slot()
    def cancel(self):
        self.controller._cancel_pi_warmup()
        self.prefetch_timer.stop()
        self.epoch += 1
        self._interrupt_background()
        self.request = 0
        self.pending = self.prepared = None
        self._builder = None
        self._resume_history()

    @Slot(str)
    def prefetch(self, session_id):
        now = time.monotonic()
        if now - self.last_prefetch.get(session_id, -PREFETCH_SECONDS) < PREFETCH_SECONDS:
            return
        saved = next((row for row in self.controller._sessions if row['id'] == session_id), None)
        if not saved or not saved.get('file') or is_history_only(saved):
            return
        if self._is_loaded_current(session_id):
            return
        self.last_prefetch[session_id] = now
        self.last_prefetch.move_to_end(session_id)
        if len(self.last_prefetch) > 4 * PREFETCH_SESSIONS:
            self.last_prefetch.popitem(last=False)
        self.speculative[session_id] = dict(saved)
        self.speculative.move_to_end(session_id)
        if len(self.speculative) > PREFETCH_SESSIONS:
            self.speculative.popitem(last=False)
        self._start_bg()

    @Slot()
    def prefetchRecent(self):
        if self.foreground_busy or self.wheel_scrolling or self.controller._closing:
            return
        from .transcript_worker import shared_worker
        worker = shared_worker()
        if worker is not None:
            files = [row['file'] for row in self.controller._sessions[:PREFETCH_SESSIONS]
                     if row.get('file') and not is_history_only(row)]
            if files:
                worker.prefetch(
                    files,
                    messages=RECENT_MESSAGES,
                    max_bytes=RECENT_MAX_BYTES,
                    min_messages=RECENT_MIN_MESSAGES,
                )
        for row in self.controller._sessions[:PREFETCH_SESSIONS]:
            self.prefetch(row['id'])

    @Slot(bool)
    def setWheelScrolling(self, active):
        if self.wheel_scrolling == active:
            return
        self.wheel_scrolling = active
        if active:
            # Let the viewport's history reader and layout finish during
            # the gesture before reading unrelated transcripts.
            self._interrupt_background()
        else:
            self.prefetch_timer.start(0)
            self._resume_history()

    def _can_promote(self, bg_job, saved, *, recent):
        if not bg_job or is_history_only(saved):
            return False
        ctrl = bg_job.get('control')
        if ctrl is None or ctrl.speculation_epoch != self.speculation_epoch:
            return False
        bg_saved = bg_job.get('saved') or {}
        if bg_saved.get('id') != saved.get('id'):
            return False
        if not saved.get('file') or bg_saved.get('file') != saved.get('file'):
            return False
        # Do not promote a partial prefetch when the caller explicitly requested a full index.
        if not recent and bg_job.get('recent'):
            return False
        return True

    @Slot(str, int)
    def prepare(self, session_id, token, recent=True, *, builder=None, _trace=None):
        """Read a session for display. recent allows a long unindexed
        transcript to appear from its latest messages first."""
        trace = _trace if _trace is not None else SessionOpenTrace.begin(session_id)
        self.controller._cancel_pi_warmup()
        self.prefetch_timer.stop()
        self.epoch += 1
        self._builder = builder
        self.request = token
        self.pending = self.prepared = None
        self.busy_until = time.monotonic() + PREFETCH_GRACE_SECONDS
        saved = builder[0] if builder else next((row for row in self.controller._sessions if row['id'] == session_id), None)
        if not saved:
            self._interrupt_background()
            if trace is not None:
                trace.error = True
                trace.mode = 'missing'
                trace.emit()
            self.ready.emit(token, False)
            self._resume_history()
            return
        saved = dict(saved)
        size_bytes = _file_size(saved.get('file'))
        if trace is not None:
            trace.size_bytes = size_bytes
        cached = self.controller._pool.find(session_id)
        partial = bool(cached and cached.transcript and cached.transcript.partial and not recent)
        if cached and cached.loaded and not partial and current_body(cached):
            self._interrupt_background()
            if trace is not None:
                trace.mode = 'hot_cache'
            self.prepared = {'token': token, 'saved': saved, 'trace': trace, 'source': 'resident',
                             'key': cached.key, 'body_epoch': cached.body_epoch, 'recent': recent}
            self.ready.emit(token, True)
            return
        snapshot = self.warm.get(session_id)
        if snapshot is not None:
            position = self._reading_position(saved)
            # A live anchor needs a worker-side entry lookup even with a prefetched index.
            if not snapshot.matches_source() or (position and position.anchor_entry_id):
                self.warm.pop(session_id, None)
            elif recent or not snapshot.partial:
                self.warm.pop(session_id, None)
                self._interrupt_background()
                if trace is not None:
                    trace.mode = 'warm_prefetch'
                    trace.partial = bool(snapshot.partial)
                self.prepared = {'token': token, 'saved': saved, 'snapshot': snapshot, 'trace': trace, 'source': 'snapshot'}
                self.ready.emit(token, True)
                return
        self.speculative.pop(session_id, None)
        view = self.controller._conversation_views.models.get(cached.key) if cached else None
        indexed = bool(view and view.snapshot and not view.snapshot.partial)
        recent_allowed = bool(recent and not indexed)

        # If the low-priority lane is already reading this exact session and has
        # not been invalidated by an earlier cancel(), promote it in-place before
        # bumping speculation_epoch so no I/O or parsing is wasted.
        promoted = False
        bg = self._bg_job if (self._bg_reading and not self._fg_reading) else None
        if bg is not None and self._can_promote(bg, saved, recent=recent_allowed):
            ctrl = bg['control']
            with ctrl.lock:
                if not ctrl.finished and ctrl.speculation_epoch == self.speculation_epoch:
                    ctrl.lane = 'fg'
                    ctrl.token = token
                    ctrl.epoch = self.epoch
                    ctrl.promoted = True
                    ctrl.trace = trace
                    bg['saved'] = saved
                    self._fg_reading = True
                    self._fg_job = bg
                    self._bg_reading = False
                    self._bg_job = None
                    promoted = True
        self._interrupt_background()
        if promoted:
            return
        self.pending = {
            'token': token,
            'saved': saved,
            'recent': recent_allowed,
            'epoch': self.epoch,
            'trace': trace,
        }
        self._start_fg()

    def _start(self):
        self._start_fg()
        self._start_bg()

    def _reading_position(self, saved):
        meta = self.controller.store.data['sessionMeta'].get(saved['id'], {})
        external = 'external-pi' in (saved.get('runtime'), meta.get('runtime'))
        scope = ScopeKey('session', saved['id'], runtime='external_pi' if external else 'builtin')
        return self.controller._chat_state.get(scope)

    def _launch(self, job, lane):
        ctrl = _JobControl(
            lane=lane,
            token=job.get('token'),
            epoch=job['epoch'],
            speculation_epoch=job.get('speculation_epoch', self.speculation_epoch),
            trace=job.get('trace'),
        )
        job['control'] = ctrl
        if lane == 'fg':
            self._fg_reading = True
            self._fg_job = job
        else:
            self._bg_reading = True
            self._bg_job = job

        position = self._reading_position(job['saved'])

        def read():
            result = {
                'saved': job['saved'],
                'recent': job['recent'],
                'control': ctrl,
                'retried': bool(job.get('retried', False)),
            }
            timings = {} if diagnostics_enabled() else None
            try:
                saved = job['saved']
                file = saved.get('file')
                if is_history_only(saved):
                    t0 = time.monotonic()
                    result['messages'] = read_history(self.controller.store.directory, saved['id'])
                    if timings is not None:
                        timings['io_ms'] = (time.monotonic() - t0) * 1000.0
                        timings['mode'] = 'history_only'
                elif file:
                    repository = self.controller.transcripts

                    def cancelled():
                        if self.controller._closing:
                            return True
                        with ctrl.lock:
                            if ctrl.lane == 'fg':
                                return self.epoch != ctrl.epoch
                            return (
                                ctrl.speculation_epoch != self.speculation_epoch
                                or self._fg_reading
                                or self.pending is not None
                            )

                    def is_foreground():
                        with ctrl.lock:
                            return ctrl.lane == 'fg'

                    snapshot = None
                    if job['recent'] and repository.large(file) and not repository.current(file):
                        snapshot = _call_open_recent(
                            repository,
                            file,
                            cancelled=cancelled,
                            messages=RECENT_MESSAGES,
                            max_bytes=RECENT_MAX_BYTES,
                            timings=timings,
                        )
                    if snapshot is None:
                        snapshot = _call_open(
                            repository,
                            file,
                            cancelled=cancelled,
                            foreground=is_foreground,
                            timings=timings,
                        )
                    result['snapshot'] = snapshot
                    if position and position.anchor_entry_id and not position.source_id:
                        from .chat_model import ChatModel
                        entry = position.anchor_entry_id
                        result['located'] = (entry, ChatModel.find_entry(snapshot, (), entry))
                else:
                    result['messages'], result['tree'] = copy.deepcopy(saved.get('messages', [])), []
                    if timings is not None:
                        timings['mode'] = 'in_memory'
            except Cancelled:
                result['cancelled'] = True
            except Exception:
                result['error'] = True
            if timings is not None:
                result['timings'] = timings
            with ctrl.lock:
                ctrl.finished = True
                result['lane'] = ctrl.lane
                result['token'] = ctrl.token
                result['epoch'] = ctrl.epoch
                result['speculation_epoch'] = ctrl.speculation_epoch
                result['promoted'] = ctrl.promoted
                result['trace'] = ctrl.trace
            try:
                self.completed.emit(result)
            except RuntimeError:
                pass  # A closing window can release the QObject before disk I/O ends.

        threading.Thread(target=read, daemon=True, name=f'session-preview-{lane}').start()

    def _start_fg(self):
        if self._fg_reading or self.controller._closing or not self.pending:
            return
        job, self.pending = self.pending, None
        self._launch(job, 'fg')

    def _start_bg(self):
        if (
            self._bg_reading
            or self._fg_reading
            or self.pending is not None
            or self.wheel_scrolling
            or self.controller._closing
            or not self.speculative
        ):
            return
        remaining = self.busy_until - time.monotonic()
        if remaining > 0:
            self.prefetch_timer.start(max(1, int(remaining * 1000)))
            return
        saved = None
        while self.speculative:
            sid, candidate = self.speculative.popitem(last=False)
            if sid == self.controller._view.id or self._is_loaded_current(sid):
                continue
            existing = self.warm.get(sid)
            if existing is not None and existing.matches_source():
                continue
            saved = candidate
            break
        if saved is None:
            return
        job = {
            'token': None,
            'saved': saved,
            'recent': True,
            'epoch': self.epoch,
            'speculation_epoch': self.speculation_epoch,
            'trace': None,
        }
        self._launch(job, 'bg')

    def trim_warm(self, available):
        for key in list(self._warm_sizes):
            if key not in self.warm:
                self._warm_sizes.pop(key)
        total = sum(self._warm_sizes.values())
        while self.warm and (total > available or len(self.warm) > PREFETCH_SESSIONS):
            key, _ = self.warm.popitem(last=False)
            total -= self._warm_sizes.pop(key, 0)
        if available <= 0:
            self.speculative.clear()

    def _stash_warm(self, session_id, snapshot):
        if snapshot is not None and snapshot.matches_source():
            self.warm[session_id] = snapshot
            self.warm.move_to_end(session_id)
            from .transcript_index import memory_weight
            self._warm_sizes[session_id] = memory_weight((getattr(snapshot, 'row_metadata', ()),
                                                         getattr(snapshot, 'subagent_rows', ())))
            pool = self.controller._pool
            self.trim_warm(pool.body_limit - sum(r.body_bytes for r in pool.records.values()))

    @Slot(object)
    def _completed(self, result):
        lane = result.get('lane')
        ctrl = result.get('control')
        if lane == 'fg' and (self._fg_job is None or self._fg_job.get('control') is ctrl):
            self._fg_reading = False
            self._fg_job = None
        elif lane == 'bg' and (self._bg_job is None or self._bg_job.get('control') is ctrl):
            self._bg_reading = False
            self._bg_job = None
        if self.controller._closing:
            return
        if lane == 'bg':
            snapshot = result.get('snapshot')
            if snapshot is not None and snapshot.matches_source():
                self._stash_warm(result['saved']['id'], snapshot)
            elif (
                result.get('speculation_epoch') != self.speculation_epoch
                and len(self.speculative) < PREFETCH_SESSIONS
            ):
                saved = result['saved']
                sid = saved['id']
                if sid != self.controller._view.id and not self._is_loaded_current(sid):
                    self.speculative.setdefault(sid, saved)
        elif result['epoch'] == self.epoch and result['token'] == self.request:
            if result.get('cancelled'):
                # A promoted background job could observe its earlier cancellation right
                # before promotion landed; retry once cleanly on the foreground lane.
                if result.get('promoted') and not result.get('retried'):
                    self.pending = {
                        'token': result['token'],
                        'saved': result['saved'],
                        'recent': result['recent'],
                        'epoch': self.epoch,
                        'trace': result.get('trace'),
                        'retried': True,
                    }
                self._start_fg()
                self._start_bg()
                self._resume_history()
                return
            # A slow foreground read can outlast the quiet period established
            # at the click. Give its newly attached view the same idle window
            # before speculative transcript reads resume.
            self.busy_until = time.monotonic() + PREFETCH_GRACE_SECONDS
            trace = result.get('trace')
            if trace is not None:
                trace.apply_timings(result.get('timings'))
                trace.promoted = bool(result.get('promoted'))
                snapshot = result.get('snapshot')
                if snapshot is not None:
                    trace.partial = bool(snapshot.partial)
            if result.get('error'):
                if trace is not None:
                    trace.error = True
                    trace.emit()
                self.controller.toast.emit('聊天记录暂时无法读取，请稍后重试')
            else:
                result['source'] = 'snapshot' if 'snapshot' in result else 'messages'
                self.prepared = result
            self.ready.emit(result['token'], not result.get('error', False))
            if result['token'] == self.direct_token and not result.get('error', False):
                self.activate(result['token'])
        else:
            # Stale foreground completion: never touch the active view, only cache if valid.
            if not result.get('error') and not result.get('cancelled'):
                self._stash_warm(result['saved']['id'], result.get('snapshot'))
        self._start_fg()
        self._start_bg()
        if lane == 'fg':
            self._resume_history()

    def invalidate_record(self, key, epoch):
        result = self.prepared
        if result and result.get('key') == key and result['body_epoch'] != epoch:
            result['invalid'] = True

    @Slot(int, result=bool)
    def reloading(self, token):
        return self.request == token and self.prepared is None

    @Slot(int, result=bool)
    def activate(self, token, read_only=False):
        result = self.prepared
        if result and result['token'] != self.request:
            self.prepared = None
            self._resume_history()
            return False
        if not result or token != self.request:
            return False
        builder = self._builder
        saved = builder[0] if builder else next((row for row in self.controller._sessions if row['id'] == result['saved']['id']), None)
        if not saved:
            self.cancel()
            return False
        trace = result.get('trace')
        self.busy_until = time.monotonic() + PREFETCH_GRACE_SECONDS
        record = self.controller._pool.find(saved['id'])
        if result.get('source') == 'resident' and (
                result.get('invalid') or not record or not record.loaded or record.key != result['key']
                or record.body_epoch != result['body_epoch']):
            self.prepare(saved['id'], token, result['recent'], builder=builder, _trace=trace)
            return False
        if builder and (self.controller._view.cowork != saved['cowork']
                        or self.controller.cowork.profiles.get(saved['cowork'], {}).get('typeId') != builder[1]
                        or (record and record.cowork_builder != builder[1])):
            self.cancel()
            return False
        # Another Pi state or an optimistic send may have taken ownership
        # while the foreground reader was preparing the external snapshot.
        if record and (record.busy or (record.loaded and record.messages
                       and 'snapshot' in result and display_source(record) is None)):
            snapshot = result.get('snapshot')
            if not record.loaded and snapshot is not None:
                covered = snapshot.covered_ids([row.get('entryId') for row in record.messages])
                if covered:
                    record.messages = [row for row in record.messages if row.get('entryId') not in covered]
                record.transcript, record.loaded = snapshot, True
                record.body_dirty = True
                record.history_pending, record.history_wanted = None, False
        elif not record or not record.loaded or 'snapshot' in result or 'messages' in result:
            fresh = record is None
            record = record or self.controller._new_view(saved.get('workspace', ''))
            self.controller._apply_saved_session_meta(record, saved, fresh=fresh)
            if record.history_only:
                record.file = ''
            record.located_entry = result.get('located')
            if result.get('snapshot') is not None:
                adopt_external_leaf(record, result['snapshot'])
            record.live_revision += 1
            record.messages = [] if 'snapshot' in result else result['messages']
            record.tree = result.get('tree', [])
            record.transcript, record.loaded = result.get('snapshot'), True
            record.body_dirty = True
            # Register before activation; trimming it while the old view is
            # still pinned could immediately evict this prepared selection.
            self.controller._pool.records[record.key] = record
            record.history_pending, record.history_wanted = None, False
        if builder:
            record.cowork_builder = builder[1]
            record.cowork = saved['cowork']
        self.cancel()
        if trace is not None:
            self.controller._active_open_trace = trace
        if builder or read_only or record.history_only:
            self.controller._activate(record)
        else:
            self.controller.openSession(saved['id'])
        return True

    def activate_read_only(self, token):
        return self.activate(token, read_only=True)

    def open_direct(self, session_id, *, builder=None, _trace=None):
        self.direct_token -= 1
        self.prepare(session_id, self.direct_token, builder=builder, _trace=_trace)
        # A warm result is ready synchronously and never visits _completed.
        if self.prepared is not None:
            self.activate(self.direct_token)
