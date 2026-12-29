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

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from .transcript_index import Cancelled

# A hidden window may never receive the frame that calls ChatModel.finishOpen.
FRAME_TIMEOUT_MS = 1000
MAX_ERROR_RETRIES = 3


class RecentHistory(QObject):
    finished = Signal(object)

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
            if recent.matches_source() or record.history_wanted:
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
        if record.history_wanted or (result['same'] and record.follow_tail):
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
            if record.history_wanted:
                self.complete(record)
            return
        if not record.history_wanted and not (result['same'] and record.follow_tail):
            return
        record.history_pending = None
        if result['same']:
            # The view inserts the earlier rows above the ones on screen.
            snapshot = replace(snapshot, extends=recent)
        if not record.follow_tail and record.scroll_index >= 0:
            # Partial rows are the last rows of the complete index.
            record.scroll_index += snapshot.count - recent.count
        record.transcript, record.history_wanted = snapshot, False
        record.body_dirty = True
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
        self._guard.stop()
        self._waiting_start = None
        self.pool.shutdown(wait=False, cancel_futures=True)
