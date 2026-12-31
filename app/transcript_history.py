"""Complete the history of a conversation first shown from its latest messages.

A first visit to a long unindexed transcript shows a partial snapshot read
from the end of the file. This builds the complete index in the background.
When the complete index ends with the same rows, its earlier rows are inserted
above the ones on screen as soon as the reader is at the latest message or
reaches the top of the partial history. A complete index whose last rows
differ (a compaction that started before the partial history) replaces the
view when the reader reaches the top or leaves the conversation.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from PySide6.QtCore import QFileSystemWatcher, QObject, Qt, QTimer, Signal, Slot
from .transcript_index import Cancelled, Snapshot, StaleIndex, connect
from .session_preview import SyncPreview, adopt_external_leaf, display_source

# A hidden window may never receive the frame that calls ChatModel.finishOpen.
FRAME_TIMEOUT_MS = 1000
MAX_ERROR_RETRIES = 3


class RecentHistory(QObject):
    finished = Signal(object)
    refreshed = Signal(object)

    def __init__(self, controller):
        super().__init__(controller)
        self.controller = controller
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='transcript-history')
        self.building = {}
        self._error_counts = {}
        self.finished.connect(self._finished)
        self._ready_generation = -1
        self._waiting_start = None
        self._guard = QTimer(self)
        self._guard.setSingleShot(True)
        self._guard.timeout.connect(self._frame_timeout)
        # cancel() can run in the middle of activating a different view.
        controller._session_preview.historyResumed.connect(self._resume, Qt.QueuedConnection)
        controller.viewChanged.connect(self._resume)
        # Watch only the selected JSONL. A warm, idle Pi may still own this
        # session, but it does not publish changes made by another writer.
        self._watcher = QFileSystemWatcher(self)
        self._binding = None
        self._watcher.fileChanged.connect(self._changed)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(300)
        self._debounce.timeout.connect(self._refresh)
        self._refreshing = False
        self._dirty = False
        self._retries = 0
        self.refreshed.connect(self._refreshed)
        controller.viewChanged.connect(self.resumeRefresh)
        controller._session_preview.historyResumed.connect(self.resumeRefresh, Qt.QueuedConnection)

    def _watch(self, path):
        self._debounce.stop()
        self._dirty = False
        watched = self._watcher.files()
        if watched:
            self._watcher.removePaths(watched)
        if path:
            self._watcher.addPath(path)
            self._changed()  # Cover writes between preparing and displaying the view.

    def _changed(self):
        self._dirty = True
        self._retries = 0
        self._debounce.start()

    @Slot()
    def resumeRefresh(self):
        ctrl = self.controller
        if ctrl._closing:
            return
        # A fresh conversation receives its first durable index via
        # chatChanged, without a change of view. Compare in memory so Pi's
        # streaming notifications never repeatedly register the same file.
        snapshot = display_source(ctrl._view)
        path = (snapshot.origin or snapshot.source) if isinstance(snapshot, Snapshot) else (
            snapshot.source if isinstance(snapshot, SyncPreview) else '')
        binding = ctrl._view_open_generation, path
        if self._binding != binding:
            self._binding = binding
            self._watch(path)
        elif self._dirty and not self._debounce.isActive() and not self._refreshing and self._idle(ctrl._view):
            self._debounce.start()

    @staticmethod
    def _idle(record):
        from .pi_sessions import PiSessionPool
        # Pi events own the live tail and its subsequent durable handoff.
        return not ((record.messages and not isinstance(display_source(record), SyncPreview))
                    or record.index_running or record.index_pending
                    or record.compaction_running or record.optimistic_user
                    or PiSessionPool.protected(record))

    @Slot()
    def _refresh(self):
        ctrl = self.controller
        if ctrl._closing or self._refreshing or ctrl._session_preview.history_blocked:
            return
        record = ctrl._view
        previous = display_source(record)
        if previous is None or not self._idle(record):
            return
        self._dirty = False
        path = self._binding[1]
        if not self._watcher.files():
            self._watcher.addPath(path)
        if isinstance(previous, Snapshot) and previous.partial:
            # The initial history job already owns this index.
            pending = self._pending(record)
            if pending and pending['snapshot'].matches_source():
                self._resume()
            else:
                self.complete(record)
            return
        generation, request = ctrl._view_open_generation, record.index_request
        file, focus = record.file, -1 if record.follow_tail else record.scroll_index
        self._refreshing = True

        def obsolete():
            return (ctrl._closing or generation != ctrl._view_open_generation
                    or ctrl._view is not record or display_source(record) is not previous
                    or record.file != file or record.index_request != request or not self._idle(record))

        def build():
            current = None
            try:
                if not obsolete() and not previous.matches_source():
                    current = ctrl.transcripts.open(path, cancelled=obsolete, focus=focus)
                    # Multiple coalesced commits can skip the immediate parent.
                    if (isinstance(previous, Snapshot) and current.database == previous.database
                            and current.count >= previous.count
                            and current.prefix_revision != previous.revision):
                        with connect(current.database, readonly=True) as db:
                            db.execute('BEGIN')
                            try:
                                previous.require_prefix(db, previous.count)
                            except StaleIndex:
                                pass
                            else:
                                current = replace(current, prefix_revision=previous.revision,
                                                  prefix_rows=previous.count)
                retry = current is not None and not current.matches_source()
            except Cancelled:
                current = None
                retry = False
            except Exception:
                retry = True
            try:
                self.refreshed.emit((obsolete, current, retry))
            except RuntimeError:
                pass  # Controller destroyed during shutdown.

        self.pool.submit(build)

    @Slot(object)
    def _refreshed(self, result):
        self._refreshing = False
        obsolete, snapshot, retry = result
        if obsolete():
            self._dirty = bool(self._watcher.files())
            self.resumeRefresh()
            return
        if retry or self.controller._session_preview.history_blocked:
            if self._retries < MAX_ERROR_RETRIES:
                self._retries += 1
                self._dirty = True
        elif snapshot is not None:
            record = self.controller._view
            tiny = isinstance(display_source(record), SyncPreview)
            adopt_external_leaf(record, snapshot)
            if tiny:
                # Only the unchanged, file-backed preview can be consumed.
                record.messages, record.tree, record.history = [], [], []
                record.live_revision += 1
            record.transcript = snapshot
            record.body_dirty = True
            self.controller.chatChanged.emit()
        self.resumeRefresh()

    def _frame_timeout(self):
        self.frameReady(self.controller._view_open_generation)

    @Slot(int)
    def frameReady(self, generation):
        if generation == self.controller._view_open_generation:
            self._ready_generation = generation
            self._guard.stop()
            self._resume()

    def _pending(self, record):
        pending = getattr(record, 'history_pending', None)
        if pending is not None and pending['generation'] != self.controller._view_open_generation:
            record.history_pending = None
            return None
        return pending

    @Slot()
    def _resume(self):
        generation = self.controller._view_open_generation
        record = self.controller._view
        pending = self._pending(record)
        ready = generation == self._ready_generation and not self.controller._session_preview.history_blocked
        if self._waiting_start is not None:
            scheduled, _, start = self._waiting_start
            if scheduled == generation and not self.controller._closing and not ready:
                return
            self._waiting_start = None
            self._guard.stop()
            start()
        elif ready and pending is not None:
            self.apply(record)

    @staticmethod
    def _before_append(recent, snapshot):
        """Find the old display range, excluding rows appended during indexing."""
        from .chat_model import ChatModel
        with connect(recent.database, readonly=True) as db:
            first = db.execute('SELECT id FROM native WHERE pos=0').fetchone()
        if not first:
            return None
        shift = ChatModel.find_entry(snapshot, (), first[0])
        end = shift + recent.count
        if (shift < 0 or end >= snapshot.count
                or not snapshot.repository.same_tail(recent, snapshot, start=shift)):
            return None
        with connect(snapshot.database, readonly=True) as db:
            db.execute('BEGIN')
            if int(db.execute("SELECT value FROM meta WHERE key='revision'").fetchone()[0]) != snapshot.revision:
                return None
            native = db.execute('SELECT last_native + 1 FROM display WHERE seq=?', (end-1,)).fetchone()[0]
            questions = db.execute('SELECT COUNT(*) FROM questions WHERE row<?', (end,)).fetchone()[0]
        return replace(snapshot, count=end, native_count=native, question_count=questions,
                       focus_row=end-1, extends=recent)

    def complete(self, record):
        """Build the complete index for record's partial snapshot."""
        recent = record.transcript
        if recent is None or not recent.partial or self.controller._closing or record is not self.controller._view:
            return
        generation = self.controller._view_open_generation
        pending = self._pending(record)
        if pending is not None and pending['recent'] is recent and pending['snapshot'].matches_source():
            return
        record.history_pending = None
        if self._waiting_start is not None:
            scheduled, origin, _ = self._waiting_start
            if scheduled != generation or origin != recent.origin:
                self._waiting_start = None
                self._guard.stop()
                self.building.pop(origin, None)
        if recent.origin in self.building:
            return
        self.building[recent.origin] = generation
        session_id, repository = record.id, self.controller.transcripts
        preview = self.controller._session_preview
        position = getattr(record, 'pending_viewport', None)

        def obsolete():
            return (
                self.controller._closing
                or generation != self.controller._view_open_generation
            )

        def build(epoch, speculation_epoch):
            def should_yield():
                # Remember even a short gesture or click between checkpoints.
                return (obsolete() or preview.history_blocked or preview.epoch != epoch
                        or preview.speculation_epoch != speculation_epoch)

            result = {'id': session_id, 'recent': recent, 'generation': generation,
                      'epoch': epoch, 'speculation_epoch': speculation_epoch}
            if should_yield():
                result['cancelled'] = True
            else:
                try:
                    snapshot = repository.open(recent.origin, cancelled=should_yield)
                    if obsolete():
                        raise Cancelled()
                    result['snapshot'] = snapshot
                    result['same'] = repository.same_tail(recent, snapshot)
                    # Appending a turn moves the old tail into the middle.
                    # A metadata leaf is in branch even when absent from native.
                    if (not result['same'] and isinstance(recent, Snapshot)
                            and snapshot.size > recent.size and recent.leaf):
                        with connect(snapshot.database, readonly=True) as db:
                            result['grew'] = bool(db.execute(
                                'SELECT 1 FROM branch WHERE id=?', (recent.leaf,)).fetchone())
                        if result['grew']:
                            result['before_append'] = self._before_append(recent, snapshot)
                    if position and position.anchor_entry_id:
                        from .chat_model import ChatModel
                        entry = position.anchor_entry_id
                        result['located'] = (entry, ChatModel.find_entry(snapshot, (), entry))
                    # A gesture during finalization need not discard a valid index.
                    result['interrupted'] = should_yield()
                except Cancelled:
                    result['cancelled'] = True
                except Exception:
                    result['error'] = True
            try:
                self.finished.emit(result)
            except RuntimeError:
                pass  # The application closed while the index was being built.

        def start():
            if obsolete() or record.transcript is not recent:
                self._finished({'id': session_id, 'recent': recent, 'generation': generation, 'cancelled': True})
            else:
                self.pool.submit(build, preview.epoch, preview.speculation_epoch)

        # QML reports the frame after reveal, including reused panes and
        # restored positions where firstFrameRows is already zero.
        self._waiting_start = generation, recent.origin, start
        if generation != self._ready_generation:
            self._guard.start(FRAME_TIMEOUT_MS)
        self._resume()

    @Slot(object)
    def _finished(self, result):
        recent = result['recent']
        self.building.pop(recent.origin, None)
        if self.controller._closing:
            return
        record = self.controller._view
        if record.id != result['id'] or record.transcript is None or not record.transcript.partial:
            return
        if result['generation'] != self.controller._view_open_generation or record.transcript is not recent:
            self.complete(record)
            return
        if result.get('cancelled'):
            if recent.matches_source() or record.history_wanted or record.follow_tail:
                self.complete(record)
            return
        err_key = (recent.origin, result['generation'])
        if result.get('error') or not result['snapshot'].matches_source():
            retries = self._error_counts.get(err_key, 0) + 1
            self._error_counts[err_key] = retries
            # Growth during projection invalidates both snapshots. Resume from
            # the committed offset even before the reader requests older rows.
            if retries <= MAX_ERROR_RETRIES and (not result.get('error') or record.history_wanted
                                                 or recent.matches_source()):
                self.complete(record)
            return
        self._error_counts.pop(err_key, None)
        record.history_pending = result
        preview = self.controller._session_preview
        if (result.get('interrupted') or preview.history_blocked or preview.epoch != result['epoch']
                or preview.speculation_epoch != result['speculation_epoch']):
            if not preview.history_blocked:
                QTimer.singleShot(0, self, self._resume)
            return
        self.apply(record)

    def apply(self, record):
        result = record.history_pending
        if result is None:
            return
        recent, snapshot = result['recent'], result['snapshot']
        if (self.controller._closing or record is not self.controller._view or record.id != result['id']
                or result['generation'] != self.controller._view_open_generation
                or record.transcript is not recent or not snapshot.matches_source()):
            record.history_pending = None
            if record.history_wanted or record.follow_tail:
                self.complete(record)
            return
        prefix = result.get('before_append')
        if (not record.history_wanted and prefix is None
                and not (record.follow_tail and (result['same'] or result.get('grew')))):
            return
        if result.get('grew') and getattr(record, 'messages', None) is not None:
            if not self._idle(record):
                self._dirty = True
                return
            adopt_external_leaf(record, snapshot)
        record.history_pending = None
        if result['same']:
            # The view inserts the earlier rows above the ones on screen.
            snapshot = replace(snapshot, extends=recent)
        if not record.follow_tail and record.scroll_index >= 0:
            record.scroll_index += (prefix or snapshot).count - recent.count
        record.history_wanted = False
        record.body_dirty = True
        if prefix is not None:
            # Reuse the normal prepend and stable-prefix append notifications.
            # A single reset would discard the reader's measured row and selection.
            record.transcript = prefix
            try:
                self.controller.chatChanged.emit()
            finally:
                # Even a synchronous switch must not cache the intermediate
                # prefix as a complete, current transcript for this session.
                if record.transcript is prefix:
                    record.transcript = snapshot
            if (self.controller._closing or self.controller._view is not record
                    or record.transcript is not snapshot or result['generation'] != self.controller._view_open_generation):
                return
        else:
            record.transcript = snapshot
        if record is self.controller._view:
            self.controller.chatChanged.emit()
            position = getattr(record, 'pending_viewport', None)
            if position:
                record.pending_viewport = None
                from .chat_state import resolve_viewport
                decision = resolve_viewport(position, self.controller.messageModel, located=result.get('located'))
                if decision.row >= 0:
                    self.controller.saveViewport(decision.row, position.offset, False)
                    self.controller.readingPositionReady.emit(record.key, result['generation'])

    @Slot()
    def loadEarlier(self):
        """The reader reached the top of a partial history."""
        record = self.controller._view
        if record.transcript is None or not record.transcript.partial:
            return
        record.history_wanted = True
        if self._pending(record) is not None:
            self._resume()
        else:
            self.complete(record)

    def close(self):
        self._debounce.stop()
        watched = self._watcher.files()
        if watched:
            self._watcher.removePaths(watched)
        self._guard.stop()
        self._waiting_start = None
        self.pool.shutdown(wait=False, cancel_futures=True)
