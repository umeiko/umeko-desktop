"""Stable message rows: streaming updates never reset the conversation list."""
import copy
import json
import re
import sys
from bisect import bisect_left, bisect_right
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from PySide6.QtCore import QAbstractListModel, QJsonValue, QModelIndex, Qt, Property, Signal, Slot
from .text_limits import clip_text
from .message_attachments import split_attachments
from .chatbox import media_view
from .transcripts import desktop_mcp

RENDER_ROWS = 1
MAX_PREPARED_ROWS = 8
MAX_CACHED_ROWS = 16
# ListView spacing between rows; the content hints exclude it.
ROW_SPACING = 27
# Upper bound on the rows one viewport request may keep prepared.
MAX_GROUP_ROWS = 512
ACTIVITY_BATCH_SIZE = 16
BACKGROUND_RESULT = 'umeko-background-job-result'
OPEN_ROWS = 20


def fork_entry_id(message):
    """Return the native Pi boundary for a visible question or reply."""
    if (message.get('segmentLast') is False or message.get('_loading') or message.get('customType')
            or message.get('scheduledWake') or message.get('origin')):
        return ''
    if message.get('role') == 'user':
        return message.get('entryId') or ''
    if (message.get('role') != 'assistant' or not message.get('text') or message.get('error')
            or message.get('stopReason') in ('aborted', 'error', 'toolUse')):
        return ''
    # Indexed history contains only persisted IDs, including in older caches.
    # Live _entries can also contain temporary search IDs, never fork on those.
    if '_logical' in message and message.get('_entries'):
        return message['_entries'][-1]
    return message.get('_lastEntryId', message.get('entryId')) or ''


def _qml_tools(entry):
    tools = entry.get('tools', ())
    if not any('mcp' in tool for tool in tools):
        return entry

    def project(tool):
        if 'mcp' not in tool:
            return tool
        mcp = desktop_mcp(tool['mcp'])
        # An invalid QVariant (Python None) becomes undefined in JavaScript.
        # Convert only the bounded JSON payload, leaving stored rows untouched.
        if 'structuredContent' in mcp:
            mcp['structuredContent'] = QJsonValue.fromVariant(mcp['structuredContent'])
        return {**tool, 'mcp': mcp}

    return {**entry, 'tools': [project(tool) for tool in tools]}


class ChatModel(QAbstractListModel):
    MessageRole = Qt.UserRole + 1
    questionsChanged = Signal()
    sourceChanged = Signal()
    pageReady = Signal(object)
    viewportAboutToChange = Signal()
    viewportChanged = Signal()
    historyAboutToPrepend = Signal(int)
    historyPrepended = Signal(int)

    def __init__(self, parent=None, *, reader=None, presentation=None):
        super().__init__(parent)
        self.rows = []
        self._questions = []
        self._source_starts = []
        self._source_count = 0
        self._source = None
        self._preparing_index = None
        self.snapshot = None
        self._generation = 0
        self._pending, self._failed = set(), set()
        self._wanted, self._prepared, self._job = [], OrderedDict(), None
        from .chat_presentation import HistoryPresentation
        self._presentation = presentation or HistoryPresentation()
        self._metadata, self._heights = OrderedDict(), OrderedDict()
        self._height_keys = {}
        self._content_heights = OrderedDict()
        self._indexed_content_keys = OrderedDict()
        self._layout = ''
        self._closed = False
        self._owns_reader = reader is None
        self._reader = reader or ThreadPoolExecutor(max_workers=1, thread_name_prefix='chat-pages')
        self._suspended = False
        # Display groups: runs of consecutive rows whose content hints add up
        # to about groupHeight pixels. The view loads, shows and recycles whole
        # groups. Hints do not change when a row is measured, so groups stay
        # put while the user scrolls; only edited live rows are regrouped.
        self._group_height = 0.0
        self._group_starts, self._group_next, self._group_open = [], 0, None
        self._live_hints = []
        self._previous_open = -1
        self._open_generation = 0
        self._first_frame = False
        self._retry = None
        self._inflight_snapshot = None
        # View state, not part of the immutable index snapshot: the session's
        # queued or running children, and the indexed rows that store them.
        self._live_subagents = frozenset()
        self._subagent_index = (None, {})
        self._snapshot_weight = None
        self.pageReady.connect(self._page_ready)

    def suspend(self, value):
        if value and not self._suspended:
            # A -> B -> A must not make A's old worker current again. Keep the
            # job occupied until its completion, but reject its result by epoch.
            self._generation += 1
            self._pending.clear()
        self._suspended = value
        if not value:
            self._pump()

    @Slot()
    def trimRetainedHistory(self):
        if not self._suspended or self._closed:
            return
        # Native delegates still using prepared data keep their rows. When
        # their pane is evicted, retain only its hot tail and measured heights.
        first = max(0, self.base_count - MAX_PREPARED_ROWS)
        for row in list(self._prepared):
            if row < first:
                del self._prepared[row]
        self._metadata.clear()
        self._indexed_content_keys.clear()

    def begin_open(self, generation, cold=True):
        """Identify the current attachment without changing public row numbers."""
        self._previous_open = self._open_generation
        self._open_generation = int(generation)
        self._generation += 1
        self._pending.clear()
        self._first_frame = bool(cold)
        self.sourceChanged.emit()

    @Property(int, notify=sourceChanged)
    def previousOpenGeneration(self):
        return self._previous_open

    @Property(int, notify=sourceChanged)
    def openGeneration(self):
        return self._open_generation

    @Property(int, notify=sourceChanged)
    def firstFrameRows(self):
        return OPEN_ROWS if self._first_frame else 0

    @Slot(int)
    def finishOpen(self, generation):
        """Allow older delegates after the first frame of the current view."""
        if self._closed or not self._first_frame or generation != self._open_generation:
            return
        self._first_frame = False
        self.sourceChanged.emit()

    @Property(bool, notify=sourceChanged)
    def paged(self):
        return self.snapshot is not None

    @Property(bool, notify=sourceChanged)
    def partialHistory(self):
        return bool(self.snapshot is not None and self.snapshot.partial)

    @property
    def base_count(self):
        return self.snapshot.count if self.snapshot else 0

    @Property(int, notify=questionsChanged)
    def questionCount(self):
        # The question list of a partial history appears with its complete index.
        if self.snapshot and self.snapshot.partial:
            return 0
        return (self.snapshot.question_count if self.snapshot else 0) + len(self._questions)

    @Slot(int, result='QVariantMap')
    def question(self, index):
        base = self.snapshot.question_count if self.snapshot else 0
        if index < base:
            return self.snapshot.question(index)
        return self._questions[index - base] if 0 <= index - base < len(self._questions) else {}

    @Slot(int, result=int)
    def questionIndexForRow(self, row):
        # A queued navigator update can run between detaching the old list
        # and populating the new one, when the last visible row is -1.
        if row < 0:
            return -1
        base = self.snapshot.question_count if self.snapshot else 0
        if row < self.base_count:
            return self.snapshot.question_index(row)
        selected = bisect_right([value['row'] for value in self._questions], row) - 1
        return base + selected if selected >= 0 else max(0, base - 1)

    def _clear_live_rows(self):
        self.rows, self._questions, self._source_starts = [], [], []
        self._live_hints = []
        self._source, self._source_count = None, 0
        self._preparing_index = None

    def set_snapshot(self, snapshot, *, keep_live=False):
        if self.snapshot is snapshot:
            return
        if snapshot is not None and self.snapshot is not None and snapshot.extends is self.snapshot:
            self._prepend(snapshot)
            return
        self.beginResetModel()
        if self.snapshot:
            self.snapshot.repository.cache.pin(())
        self._generation += 1
        self._pending.clear()
        self._failed.clear()
        self._prepared.clear()
        self._wanted = []
        self._metadata.clear()
        self._heights.clear()
        self._height_keys.clear()
        if keep_live:
            shift = snapshot.count - self.base_count
            self._questions = [{**value, 'row': value['row'] + shift} for value in self._questions]
        else:
            self._clear_live_rows()
        self.snapshot = snapshot
        self._subagent_index = (None, {})
        self._snapshot_weight = None
        self._reset_groups()
        if snapshot and snapshot.count:
            focus = snapshot.focus_row if snapshot.focus_row >= 0 else snapshot.count - 1
            self.requestRange(focus, focus)
        self.endResetModel()
        self.sourceChanged.emit()
        self.questionsChanged.emit()

    def _subagent_rows(self):
        """Indexed rows of the current snapshot -> children stored unfinished in them."""
        snapshot = self.snapshot
        if self._subagent_index[0] is not snapshot:
            rows = {}
            for seq, child in snapshot.subagent_rows if snapshot else ():
                row = seq - snapshot.row_offset
                if 0 <= row < snapshot.count:
                    rows.setdefault(row, set()).add(child)
            self._subagent_index = snapshot, {row: frozenset(children) for row, children in rows.items()}
        return self._subagent_index[1]

    def set_live_subagents(self, live):
        """Re-read only the indexed rows whose children started or stopped running."""
        live = frozenset(live)
        changed = live ^ self._live_subagents
        if not changed:
            return
        self._live_subagents = live
        if not self.snapshot or self._closed:
            return
        rows = sorted(row for row, children in self._subagent_rows().items() if children & changed)
        if not rows:
            return
        # Pages read with the previous children are dropped, then re-read.
        self._generation += 1
        self._pending.clear()
        for row in rows:
            self._prepared.pop(row, None)
        self.viewportAboutToChange.emit()
        for row in rows:
            self.dataChanged.emit(self.index(row), self.index(row), [self.MessageRole])
        self.viewportChanged.emit()
        self._pump()

    def _prepend(self, snapshot):
        """Complete a partial history by inserting its earlier rows above.

        The complete snapshot ends with the partial snapshot's rows, so rows
        already prepared or measured keep their content under new numbers.
        """
        shift = snapshot.count - self.snapshot.count
        if shift <= 0:
            self._generation += 1
            self._pending.clear()
            self.snapshot = snapshot
            self._snapshot_weight = None
            self._height_keys = {row: self._height_key(row) for row in self._heights}
            self.sourceChanged.emit()
            self.questionsChanged.emit()
            self._set_wanted(self._wanted)
            return
        self.historyAboutToPrepend.emit(shift)
        self.beginInsertRows(QModelIndex(), 0, shift - 1)
        self.snapshot.repository.cache.pin(())
        self._generation += 1
        move = lambda values: OrderedDict((row + shift, value) for row, value in values.items())
        self._prepared, self._heights, self._metadata = move(self._prepared), move(self._heights), move(self._metadata)
        self._failed = {row + shift for row in self._failed}
        self._pending.clear()
        self._wanted = [row + shift for row in self._wanted]
        self._questions = [{**value, 'row': value['row'] + shift} for value in self._questions]
        self.snapshot = snapshot
        self._snapshot_weight = None
        self._height_keys = {row: self._height_key(row) for row in self._heights}
        self._reset_groups()
        self.endInsertRows()
        self.sourceChanged.emit()
        self.questionsChanged.emit()
        self.historyPrepended.emit(shift)
        if self._wanted:
            self._set_wanted(self._wanted)

    def reconcile_snapshot(self, snapshot, stable_prefix, *, consume_live=False):
        """Apply an indexed tail refresh whose unchanged prefix the reader proved.

        stable_prefix is a display-row count, never a native-message count.
        The controller owns that proof; this method does no transcript reads.
        If there are live rows the caller has established that the new
        snapshot replaces the entire live tail.
        """
        if self.snapshot is None or snapshot is None or (self.rows and not consume_live):
            self.set_snapshot(snapshot)
            return False
        if snapshot is self.snapshot:
            return True
        old_count, new_count = self.rowCount(), snapshot.count
        stable_prefix = max(0, min(int(stable_prefix), self.base_count, new_count))
        self.snapshot.repository.cache.pin(())
        self._generation += 1
        self._pending.clear()
        self._failed.clear()
        for values in (self._prepared, self._metadata, self._heights, self._height_keys):
            for row in list(values):
                if row >= stable_prefix:
                    values.pop(row, None)
        self._wanted = [row for row in self._wanted if row < new_count]
        self.viewportAboutToChange.emit()
        if new_count > old_count:
            self.beginInsertRows(QModelIndex(), old_count, new_count - 1)
        elif new_count < old_count:
            self.beginRemoveRows(QModelIndex(), new_count, old_count - 1)
        self._clear_live_rows()
        self.snapshot = snapshot
        self._snapshot_weight = None
        self._height_keys = {row: self._height_key(row) for row in self._heights}
        self._invalidate_groups(stable_prefix)
        if new_count > old_count:
            self.endInsertRows()
        elif new_count < old_count:
            self.endRemoveRows()
        last = min(old_count, new_count) - 1
        if stable_prefix <= last:
            self.dataChanged.emit(self.index(stable_prefix), self.index(last), [self.MessageRole])
        self.sourceChanged.emit()
        self.questionsChanged.emit()
        self.viewportChanged.emit()
        self._set_wanted(self._wanted)
        return True

    @Slot(int, int)
    def requestRange(self, first, last):
        if not self.snapshot or self._closed:
            return
        first, last = max(0, first), min(self.base_count - 1, max(first, last))
        if first > last:
            return
        if self._group_height > 0:
            rows = list(range(first, last + 1))
            rows += [row for row in range(self.groupFirst(self.groupOf(first)), self.groupLast(self.groupOf(last)) + 1)
                     if not first <= row <= last and row < self.base_count]
            self._set_wanted(rows[:MAX_GROUP_ROWS])
            return
        last = min(last, first + MAX_PREPARED_ROWS - 1)
        self._set_wanted(list(range(first // RENDER_ROWS, last // RENDER_ROWS + 1)))

    @Slot(int, int, int)
    def requestGroups(self, first, last, keep):
        """Prepare the groups of the on-screen rows first, then keep groups on each side."""
        self.requestScrollGroups(first, last, keep, keep, 0)

    @Slot(int, int, int, int, int)
    def requestScrollGroups(self, first, last, before, after, direction):
        if not self.snapshot or self._closed:
            return
        if self._group_height <= 0:
            self.requestViewport(list(range(first, last + 1)), [])
            return
        first, last = max(0, first), min(self.base_count - 1, max(first, last))
        if first > last:
            return
        g0, g1 = self.groupOf(first), self.groupOf(last)
        rows = list(range(first, last + 1))
        rows += [row for row in range(self.groupFirst(g0), self.groupLast(g1) + 1) if not first <= row <= last]
        count = len(self._partition())
        for step in range(1, max(0, before, after) + 1):
            sides = ((g0 - step, before), (g1 + step, after)) if direction < 0 else ((g1 + step, after), (g0 - step, before))
            for group, keep in sides:
                if step <= keep and 0 <= group < count:
                    rows.extend(range(self.groupFirst(group), self.groupLast(group) + 1))
        rows = [row for row in dict.fromkeys(rows) if row < self.base_count]
        self._set_wanted(rows[:MAX_GROUP_ROWS])

    @Slot('QVariantList', 'QVariantList')
    def requestViewport(self, visible, nearby):
        if not self.snapshot or self._closed:
            return
        def valid(values):
            return list(dict.fromkeys(int(row) for row in values if isinstance(row, (int, float)) and 0 <= row < self.base_count))
        # Every on-screen row must load, including dense views with more than
        # eight short messages. Only speculative rows share the usual budget.
        rows = valid(visible)
        limit = max(MAX_PREPARED_ROWS, len(rows))
        rows += [row for row in valid(nearby) if row not in rows][:max(0, limit - len(rows))]
        self._set_wanted(rows)

    def _set_wanted(self, pages):
        self._wanted = pages
        for row in pages:
            if row in self._prepared:
                self._prepared.move_to_end(row)
        self._trim_prepared()
        self.snapshot.repository.cache.pin(self.snapshot.key(row) for row in pages)
        self._pump()

    def _trim_prepared(self):
        # Keep a small LRU across viewport-boundary changes. Immediately
        # discarding the previous range made edge rows oscillate into placeholders.
        limit = max(MAX_CACHED_ROWS, len(self._wanted))
        for row in list(self._prepared):
            if len(self._prepared) <= limit:
                break
            if row not in self._wanted:
                self._prepared.pop(row)

    def _request(self, page):
        if page not in self._wanted:
            return
        self._pump()

    def _pump(self):
        if self._closed or self._suspended or self._job is not None or not self.snapshot:
            return
        page = next((p for p in self._wanted if p not in self._failed and not all(
            row in self._prepared for row in range(p * RENDER_ROWS, min(self.base_count, (p + 1) * RENDER_ROWS)))), None)
        if page is None:
            return
        # One job prepares every wanted row of a display group, so the group's
        # rows change from placeholders to content in a single dataChanged.
        pages = [page]
        if self._group_height > 0:
            group = self.groupOf(page)
            members = range(self.groupFirst(group), self.groupLast(group) + 1)
            pages = [p for p in self._wanted if p in members and p not in self._failed and p not in self._prepared]
        snapshot, generation, first_frame = self.snapshot, self._generation, self._first_frame
        retry = self._retry == (generation, page)
        if retry:
            self._retry = None
        live = self._live_subagents
        self._inflight_snapshot = snapshot
        self._job = generation, page
        self._pending.update(pages)
        def read():
            from .chat_presentation import FIRST_FRAME_FORMULA_WAIT, FORMULA_WAIT
            from .transcript_index import PAGE_ROWS
            cancelled = lambda: (self._closed or self._suspended or generation != self._generation
                                 or not any(p in self._wanted for p in pages))
            if cancelled(): return {}
            if retry:
                current = snapshot.for_retry(page * RENDER_ROWS)
                if current is not snapshot:
                    # Rebind on the model thread before preparing any new rows.
                    return current
            rows = {}
            for number in sorted({p * RENDER_ROWS // PAGE_ROWS for p in pages}):
                if cancelled():
                    return {}
                rows.update(snapshot.page(number, live))
            wanted = {row for p in pages for row in range(p * RENDER_ROWS, (p + 1) * RENDER_ROWS)}
            rows = {row:value for row,value in rows.items() if row in wanted}
            if cancelled():
                return {}
            wait = FIRST_FRAME_FORMULA_WAIT if first_frame else FORMULA_WAIT
            try:
                return self._presentation.prepare(rows, cancelled, formula_wait=wait)
            except TypeError as exc:
                if 'unexpected keyword argument' not in str(exc):
                    raise
                return self._presentation.prepare(rows, cancelled)
        future = self._reader.submit(read)
        def complete(job):
            try:
                prepared = job.result()
                error = False
            except Exception:
                prepared = {}
                error = True
            try:
                if not self._closed:
                    self.pageReady.emit((generation, pages, error, prepared))
            except RuntimeError:
                pass
        future.add_done_callback(complete)

    @Slot(object)
    def _page_ready(self, value):
        generation, pages, error, prepared = value
        self._job = None
        self._inflight_snapshot = None
        if generation == self._generation:
            self._pending.difference_update(pages)
        if self._closed or generation != self._generation or not self.snapshot:
            self._pump()
            return
        if not any(page in self._wanted for page in pages):
            self._pump()
            return
        from .transcript_index import Snapshot
        if isinstance(prepared, Snapshot):
            self.set_snapshot(prepared, keep_live=True)
            return
        if not error and not prepared:
            self._pump()
            return
        if error:
            self._failed.update(pages)
        self._prepared.update(prepared)
        self._trim_prepared()
        first = min(pages) * RENDER_ROWS
        last = min(self.base_count - 1, (max(pages) + 1) * RENDER_ROWS - 1)
        self.viewportAboutToChange.emit()
        self.dataChanged.emit(self.index(first), self.index(last), [self.MessageRole])
        self.viewportChanged.emit()
        self._pump()

    @Slot(int)
    def retryPage(self, row):
        self._retry = (self._generation, row // RENDER_ROWS)
        if self._group_height > 0:
            group = self.groupOf(row)
            self._failed.difference_update(range(self.groupFirst(group), self.groupLast(group) + 1))
        self._failed.discard(row // RENDER_ROWS)
        self.requestRange(row, row)

    @Slot(int, result=bool)
    def isReady(self, row):
        if not self.snapshot or row >= self.base_count or row < 0:
            return True
        return row in self._prepared or row // RENDER_ROWS in self._failed

    @Slot(int, float)
    def recordHeight(self, row, height):
        # ListView destroys delegates outside its cache and recreates them from
        # this estimate. Live rows (unindexed sessions and the streaming tail)
        # need the same memory as indexed pages: a forgotten tall row comes back
        # as a short guess, its real height then pushes the tail out of view,
        # and following the tail recreates the same rows again (issue #95).
        if not 0 <= row < self.rowCount() or not 0 < height < 10000000:
            return
        self._heights[row] = height
        self._height_keys[row] = self._height_key(row)
        key = self._content_height_key(row)
        if key is not None:
            self._content_heights[key] = height
            self._content_heights.move_to_end(key)
            if len(self._content_heights) > 2048:
                self._content_heights.popitem(last=False)
        self._heights.move_to_end(row)
        while len(self._heights) > 2048:
            expired, _ = self._heights.popitem(last=False)
            self._height_keys.pop(expired, None)

    def _height_key(self, row):
        if self.snapshot and row < self.base_count:
            return ('indexed', *self.snapshot.key(row))
        index = row - self.base_count
        if 0 <= index < len(self.rows):
            message = self.rows[index]
            # update replaces the row object exactly when its content changes.
            # Entry IDs identify the message; object identity distinguishes its
            # successive immutable display revisions without another digest.
            return ('live', tuple(message.get('_entries', ())), id(message))
        return None

    def _content_height_key(self, row):
        if not 0 <= row < self.rowCount():
            return None
        indexed = row < self.base_count
        message = self._prepared.get(row) if indexed else self.rows[row - self.base_count]
        if not message:
            return None
        if indexed:
            children = self._subagent_rows().get(row, frozenset())
            revision_key = self.snapshot.key(row), self.snapshot.active_compactions, children & self._live_subagents
            value = self._indexed_content_keys.get(revision_key)
            if value is not None:
                self._indexed_content_keys.move_to_end(revision_key)
                return (*value, self._layout)
        entry_key = (tuple(message.get('_entries', ())), message.get('_logical', ''),
                     message.get('entryId', ''), message.get('timestamp', ''))
        # In-memory only. Use the content that determines the body, excluding
        # cached conversion products and never persist or emit this hash.
        body = {key: value for key, value in message.items() if key != '_rendered'}
        body['activity'] = [{key: value for key, value in step.items() if key != '_rendered'}
                            for step in body.get('activity', ())]
        content_key = entry_key, hash(json.dumps(body, sort_keys=True, ensure_ascii=False))
        if indexed:
            # An indexed revision is immutable. Scroll geometry can look up
            # the same body many times before or after it enters the viewport.
            self._indexed_content_keys[revision_key] = content_key
            if len(self._indexed_content_keys) > 2048:
                self._indexed_content_keys.popitem(last=False)
        return (*content_key, self._layout)

    @Slot(str)
    def setLayout(self, key):
        if key != self._layout:
            self._layout = key
            self._heights.clear()
            self._height_keys.clear()
            self._content_heights.clear()

    @Slot(int)
    def invalidateHeight(self, row):
        self._heights.pop(row, None)
        self._height_keys.pop(row, None)
        self._content_heights.pop(self._content_height_key(row), None)

    def _reset_groups(self):
        self._group_starts, self._group_next, self._group_open = [], 0, None

    def _invalidate_groups(self, row):
        """Regroup from the group containing row; earlier groups stay as they are."""
        if row >= self._group_next:
            return
        group = bisect_right(self._group_starts, row) - 1
        if group < 0:
            self._reset_groups()
            return
        self._group_next = self._group_starts[group]
        del self._group_starts[group:]
        self._group_open = None

    def _row_hint(self, row):
        if row < self.base_count:
            return float(self.snapshot.metadata(row).get('hint', 100))
        index = row - self.base_count
        hint = self._live_hints[index] if index < len(self._live_hints) else None
        if hint is None:
            from .transcript_index import estimated_height
            hint = float(estimated_height(self.rows[index]))
            if index < len(self._live_hints):
                self._live_hints[index] = hint
        return hint

    def _partition(self):
        """Greedy groups over the content hints, continued as rows are appended."""
        total = self.rowCount()
        if self._group_next < total:
            starts, limit, used = self._group_starts, self._group_height, self._group_open
            for row in range(self._group_next, total):
                # Indexed and live rows never share a group: Pi re-sends the
                # live part, the indexed part does not change.
                if used is None or used >= limit or row == self.base_count:
                    starts.append(row)
                    used = 0.0
                used += self._row_hint(row) + ROW_SPACING
            self._group_next, self._group_open = total, used
        return self._group_starts

    @Slot(float)
    def setGroupHeight(self, height):
        height = max(0.0, float(height))
        if abs(height - self._group_height) >= 1:
            self._group_height = height
            self._reset_groups()

    @Slot(int, result=int)
    def groupOf(self, row):
        starts = self._partition()
        if not starts or row < 0:
            return 0
        return max(0, bisect_right(starts, min(row, self.rowCount() - 1)) - 1)

    @Slot(int, result=int)
    def groupFirst(self, group):
        starts = self._partition()
        return starts[max(0, min(group, len(starts) - 1))] if starts else 0

    @Slot(int, result=int)
    def groupLast(self, group):
        starts = self._partition()
        if not starts:
            return -1
        group = max(0, min(group, len(starts) - 1))
        return starts[group + 1] - 1 if group + 1 < len(starts) else self.rowCount() - 1

    @Slot(result=int)
    def groupCount(self):
        return len(self._partition())

    @Slot(int, int, result=float)
    def spanHeight(self, first, last):
        """Estimated pixels of rows first..last, measured heights preferred."""
        first, last = max(0, first), min(self.rowCount() - 1, last)
        return sum(self.estimatedHeight(row) + ROW_SPACING for row in range(first, last + 1))

    @Slot(int, result=float)
    def estimatedHeight(self, row):
        if row in self._heights:
            if row not in self._height_keys or self._height_keys[row] == self._height_key(row):
                return self._heights[row]
            self._heights.pop(row, None)
            self._height_keys.pop(row, None)
        if self._content_heights:
            height = self._content_heights.get(self._content_height_key(row))
            if height is not None:
                return height
        if self.snapshot and 0 <= row < self.base_count:
            return float(self.snapshot.metadata(row).get('hint', 100))
        if 0 <= row - self.base_count < len(self.rows):
            # The same visible-content hint the index stores for paged rows.
            from .transcript_index import estimated_height
            return float(estimated_height(self.rows[row - self.base_count]))
        return 100.0

    def message(self, row, synchronous=False):
        if row >= self.base_count:
            return self.rows[row - self.base_count] if 0 <= row - self.base_count < len(self.rows) else {}
        if not self.snapshot or row < 0:
            return {}
        value = self._prepared.get(row)
        if value is not None:
            return value
        if synchronous:
            return self.snapshot.row(row, self._live_subagents)
        self._request(row // RENDER_ROWS)
        meta = self._metadata.get(row)
        if meta is None:
            meta = self.snapshot.metadata(row)
            self._metadata[row] = meta
            while len(self._metadata) > 192:
                self._metadata.popitem(last=False)
        return {'role': meta.get('role', 'assistant'), 'text': '', 'error': False, '_loading': True,
                '_loadError': row // RENDER_ROWS in self._failed, '_estimatedHeight': self._heights.get(row, meta.get('hint', 100))}

    def close(self):
        self._closed = True
        self._generation += 1
        if self._owns_reader:
            self._reader.shutdown(wait=False, cancel_futures=True)

    @Property('QVariantList', notify=questionsChanged)
    def questions(self):
        return self._questions

    def roleNames(self):
        return {self.MessageRole: b"modelData"}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self.base_count + len(self.rows)

    def data(self, index, role=Qt.DisplayRole):
        if index.isValid() and role == self.MessageRole and index.row() < self.rowCount():
            message = self.message(index.row())
            value = {**message, 'forkEntryId': fork_entry_id(message)}
            activity = message.get('activity', ())
            # A long collapsed run needs only the preview, counts and status.
            # Avoid transferring every command/result twice through QVariant
            # on each streamed change. The original steps remain in the model.
            if len(activity) > ACTIVITY_BATCH_SIZE:
                value.pop('tools', None)
                value.pop('thinking', None)
                value['activity'] = [self._activity_preview(step) for step in activity]
            elif activity:
                value['activity'] = [_qml_tools(step) for step in activity]
            return _qml_tools(value)

    @staticmethod
    def _activity_preview(step):
        kind = step['kind']
        if kind == 'thinking':
            preview = {'text': clip_text(step['text'], 513)}
        elif kind == 'tools' and not step.get('imReply'):
            preview = {'tools': [{'state': t.get('state')} for t in step['tools']]}
        elif kind == 'backgroundJobs':
            preview = {'jobs': [{'status': j.get('status')} for j in step['jobs']]}
        else:
            return step
        return dict(preview, kind=kind, blockOffset=step['blockOffset'], deferred=True)

    @Slot(int, int, result='QVariantMap')
    def activityDetail(self, row, step):
        # Never read a transcript synchronously for a QML delegate.
        message = self._prepared.get(row, {}) if row < self.base_count else self.message(row)
        activity = message.get('activity', ())
        if not 0 <= step < len(activity):
            return {}
        return _qml_tools(activity[step])

    def update(self, messages, dirty_from=None, preparing_tools=()):
        source = messages
        first = start = 0
        preparing_index = next((index for index in range(len(source) - 1, -1, -1)
                                if source[index].get('role') == 'assistant' and not source[index].get('customType')), None) if preparing_tools else None
        if dirty_from is not None and self._source is source and self._source_starts and len(source) >= self._source_count:
            dirty_from = min(index for index in (dirty_from, self._preparing_index, preparing_index) if index is not None)
            # An appended terminal transition belongs to the event's first row,
            # even if ordinary conversation now separates those transitions.
            events = {value.get('compaction', {}).get('eventId') for value in source[dirty_from:]
                      if value.get('customType') == 'umeko-compaction' and value.get('compaction', {}).get('version') == 2}
            if events:
                dirty_from = min(dirty_from, next((index for index, value in enumerate(source[:dirty_from])
                    if value.get('customType') == 'umeko-compaction' and value.get('compaction', {}).get('eventId') in events), dirty_from))
            first = max(0, bisect_right(self._source_starts, min(dirty_from, self._source_count - 1)) - 1)
            start = self._source_starts[first]
            first = bisect_left(self._source_starts, start)
        visible_source = source[start:]
        # A dirty tail can start in the middle of a bounded assistant chain.
        # Keep the join to the untouched prefix without re-projecting it.
        if (first and visible_source and self.rows[first].get('continuation')
                and (visible_source[0].get('role') == 'assistant'
                     or visible_source[0].get('customType') == BACKGROUND_RESULT)):
            visible_source[0] = {**visible_source[0], 'continuation': True,
                                 '_chain_tools': self.rows[first].get('_chain_tools', False)}
        if preparing_index is not None:
            relative = preparing_index - start
            row = visible_source[relative]
            actual = row.get('tools', ())
            # Project one live batch into the tool history. The source rows
            # contain actual calls only, including when the history is saved.
            preparing = {'state': 'preparing', 'calls': preparing_tools, 'handoff': bool(actual)}
            visible_source[relative] = {**row, 'tools': [*actual, preparing]}
        from .transcript_index import GROUP_MESSAGES, display_fragments, estimated_height
        projected, native_starts = self.project(visible_source, with_starts=True, max_group=GROUP_MESSAGES)
        self._preparing_index = preparing_index
        messages, starts = [], []
        for row, native in zip(projected, native_starts):
            pieces = list(display_fragments(row))
            for part, piece in enumerate(pieces):
                if len(pieces) > 1:
                    piece = {**piece, '_chunked':True, 'continuation':bool(row.get('continuation')) or part > 0,
                             'segmentLast':part == len(pieces) - 1 and row.get('segmentLast', True)}
                messages.append(piece)
                starts.append(native)
        del self._source_starts[first:]
        self._source_starts.extend(start + value for value in starts)
        self._source, self._source_count = source, len(source)
        total = first + len(messages)
        questions_dirty = total != len(self.rows)
        self._live_hints.extend([None] * (len(self.rows) - len(self._live_hints)))
        for row in range(first, min(total, len(self.rows))):
            value = messages[row - first]
            if self.rows[row] != value:
                questions_dirty |= self.rows[row].get('role') == 'user' or value.get('role') == 'user'
                self.rows[row] = copy.deepcopy(value)
                # The identity is unchanged, but its content no longer has the
                # previously measured layout (streaming/tool completion/edit).
                self._heights.pop(self.base_count + row, None)
                self._height_keys.pop(self.base_count + row, None)
                # Only an edited row's own group and later groups regroup.
                hint = float(estimated_height(self.rows[row]))
                if hint != self._live_hints[row]:
                    self._live_hints[row] = hint
                    self._invalidate_groups(self.base_count + row)
                self.dataChanged.emit(self.index(self.base_count + row), self.index(self.base_count + row), [self.MessageRole])
        if total > len(self.rows):
            self.beginInsertRows(QModelIndex(), self.base_count + len(self.rows), self.base_count + total - 1)
            self.rows.extend(copy.deepcopy(messages[len(self.rows) - first:]))
            self._live_hints.extend([None] * (len(self.rows) - len(self._live_hints)))
            self.endInsertRows()
        elif total < len(self.rows):
            self.beginRemoveRows(QModelIndex(), self.base_count + total, self.base_count + len(self.rows) - 1)
            for row in range(self.base_count + total, self.base_count + len(self.rows)):
                self._heights.pop(row, None)
                self._height_keys.pop(row, None)
            del self.rows[total:]
            del self._live_hints[total:]
            self._invalidate_groups(self.base_count + total)
            self.endRemoveRows()
        if questions_dirty:
            self._refresh_questions()

    def _refresh_questions(self):
        questions = []
        for row, message in enumerate(self.rows):
            if message.get('role') != 'user' or message.get('continuation'):
                continue
            title = message.get('text', '').strip() or '、'.join(a.get('name', '') for a in message.get('attachments', [])) or '…'
            questions.append({'row': self.base_count + row, 'title': re.sub(r'\s+', ' ', clip_text(title, 500))})
        if questions != self._questions:
            self._questions = questions
            self.questionsChanged.emit()

    def native_row(self, row):
        local = row - self.base_count
        return self._source_starts[local] if 0 <= local < len(self._source_starts) else -1

    def live_anchor(self, row):
        local = row - self.base_count
        if not 0 <= local < len(self.rows):
            return '', 0
        entry = self.rows[local].get('entryId') or ''
        first = bisect_left(self._source_starts, self._source_starts[local])
        return entry, local - first

    def row_for_entry(self, entry_id):
        return self.find_entry(self.snapshot, self.rows, entry_id)

    @staticmethod
    def find_entry(snapshot, rows, entry_id):
        if snapshot:
            import sqlite3
            from .transcript_index import connect
            try:
                with connect(snapshot.database, readonly=True) as db:
                    revision = db.execute("SELECT value FROM meta WHERE key='revision'").fetchone()
                    if revision is None or int(revision[0]) != snapshot.revision:
                        return -1
                    row = db.execute('''SELECT d.seq FROM native n JOIN display d
                        ON n.pos BETWEEN d.first_native AND d.last_native WHERE n.id=? ORDER BY d.seq LIMIT 1''', (entry_id,)).fetchone()
                    if row is not None:
                        local = row[0] - snapshot.row_offset
                        return local if 0 <= local < snapshot.count else -1
            except sqlite3.Error:
                return -1
        for row, message in enumerate(rows):
            if entry_id in message.get('_entries', []) or entry_id == message.get('entryId'):
                return (snapshot.count if snapshot else 0) + row
        return -1

    @Slot(result='qlonglong')
    def retainedBytes(self):
        """Model-owned Python data; shared caches and QML images are separate."""
        seen = set()
        def weight(value):
            identity = id(value)
            if identity in seen:
                return 0
            seen.add(identity)
            size = sys.getsizeof(value)
            if isinstance(value, dict):
                size += sum(weight(key) + weight(item) for key, item in value.items())
            elif isinstance(value, (list, tuple, set, frozenset)):
                size += sum(weight(item) for item in value)
            return size
        values = (self.rows, self._questions, self._source, self._source_starts,
                  self._live_hints,
                  self._wanted, self._pending, self._failed, self._prepared,
                  self._metadata, self._heights, self._height_keys, self._content_heights,
                  self._indexed_content_keys, self._group_starts, self._layout)
        size = weight(values)
        for snapshot in (self.snapshot, self._inflight_snapshot):
            if snapshot is None:
                continue
            sid = id(snapshot)
            if sid not in seen:
                seen.add(sid)
                cached = self._snapshot_weight
                if cached is not None and cached[0] == sid:
                    size += cached[1]
                else:
                    snap_size = sys.getsizeof(snapshot) + sum(
                        weight(value) for key, value in vars(snapshot).items() if key != 'repository'
                    )
                    if snapshot is self.snapshot:
                        self._snapshot_weight = (sid, snap_size)
                    size += snap_size
        return size

    @staticmethod
    def recent_compaction_interval(messages):
        boundaries, seen = [], set()
        for index in range(len(messages) - 1, -1, -1):
            row = messages[index]
            event = row.get('compaction', {})
            identifier = event.get('eventId')
            if row.get('customType') == 'umeko-compaction' and event.get('state', 'success') == 'success' and identifier and identifier not in seen:
                boundaries.append(index); seen.add(identifier)
                if len(boundaries) == 2:
                    first = index
                    while first and messages[first-1].get('compaction', {}).get('eventId') == identifier:
                        first -= 1
                    return messages[first:]
        return messages

    @staticmethod
    def project(messages, with_starts=False, max_group=None):
        """Keep ordered process steps under one assistant, leaving Pi's log intact."""
        rows, starts, compactions = [], [], {}
        for source_index, message in enumerate(messages):
            current = dict(message)
            current['_entries'] = [value for value in (message.get('entryId'), message.get('_searchId')) if value]
            if current.get('customType') == 'umeko-compaction':
                current.pop('activity', None)
                details = current.get('compaction', {})
                if details.get('version') == 2:
                    current['text'] = ''
                    previous = compactions.get(details.get('eventId'))
                    if previous is not None:
                        previous['compaction'] = dict(details)
                        continue
                    compactions[details.get('eventId')] = current
            if current.get("role") == "user" and not current.get('scheduledWake') and not current.get('origin'):
                current["text"], attachments = split_attachments(current.get("text", ""))
                if attachments:
                    current["attachments"] = attachments
            # Results arrive as Pi notices, not additional calls. Treat them as
            # steps only in the display projection, keeping the native log intact.
            receipt = current.get('customType') == BACKGROUND_RESULT and bool(current.get('backgroundJobs'))
            if receipt:
                current['role'] = 'assistant'
                current['_chain_tools'] = True
                current['activity'] = [{'kind': 'backgroundJobs', 'jobs': current.pop('backgroundJobs')}]
            elif current.get("role") == "assistant" and current.get("customType") != "umeko-compaction":
                # Native failures can contain both partial output and a separate
                # errorMessage. Keep both; the report ID belongs to the failure.
                # The error is projected into activity below. Keeping its raw
                # copy on the display row duplicates the entire failure in every
                # bounded fragment (and every serialized index/cache payload).
                raw_failure = current.pop('errorMessage', '')
                failure = raw_failure if current.get('stopReason') != 'aborted' else ''
                if not failure and current.get('error'):
                    failure = current['error'] if isinstance(current['error'], str) else current.get('text', '')
                marker = re.search(r'\[Umeko:([a-f0-9-]{36})\]', failure)
                if marker:
                    current['diagnosticId'] = marker[1]
                if marker:
                    from .provider_errors import diagnostic_notice, is_staged_continue_failure
                    notice = diagnostic_notice(failure)
                else:
                    from .provider_errors import is_staged_continue_failure
                    notice = failure
                body = current.get('text', '')
                if body == failure:
                    body = ''
                if notice:
                    current['text'] = body or notice
                    current['error'] = True
                    if is_staged_continue_failure(failure) or is_staged_continue_failure(notice):
                        current['stagedContinueAvailable'] = True
                        if body:
                            current['partialIncomplete'] = True
                steps = []
                if current.get("thinking"):
                    steps.append({"kind": "thinking", "text": current["thinking"]})
                    if current.get("thinkingSummary"):
                        steps[-1]["summary"] = True
                if body:
                    steps.append({"kind": "text", "text": body, "error": False})
                if current.get("tools"):
                    current["tools"] = [dict(tool) for tool in current["tools"]]
                    batch = []
                    for tool in current["tools"]:
                        child = tool.get("subagent")
                        if child and not child.get("resumeCall"):
                            if batch:
                                steps.append({"kind": "tools", "tools": batch})
                                batch = []
                            if steps and steps[-1]["kind"] == "subagents":
                                steps[-1]["agents"].append(dict(child))
                            else:
                                steps.append({"kind": "subagents", "agents": [dict(child)]})
                            continue
                        if (tool.get("name") in ("image_gen", "voice_gen") and tool.get("state") == "running"
                                and tool.get("generationPending") is True and not tool.get("media")):
                            if batch:
                                steps.append({"kind": "tools", "tools": batch})
                                batch = []
                            steps.append({"kind": "generation", "toolName": tool["name"], "toolId": tool["id"]})
                            continue
                        if current.get('imSource') and tool.get('name') == 'IM_reply':
                            if batch:
                                steps.append({"kind": "tools", "tools": batch})
                                batch = []
                            steps.append({"kind": "tools", "tools": [tool], "imReply": True})
                            if tool.get('imText'):
                                steps.append({"kind": "text", "text": tool['imText'], "error": False})
                                current['text'] = '\n\n'.join(filter(None, [current.get('text'), tool['imText']]))
                            if tool.get('media'):
                                steps.append({"kind": "media", "items": media_view(tool['media']), "toolId": tool["id"]})
                            continue
                        batch.append(tool)
                        if tool.get("name") in ("submit_to_chatbox", "image_gen", "voice_gen", "video_gen") and tool.get("media"):
                            steps.append({"kind": "tools", "tools": batch})
                            steps.append({"kind": "media", "items": media_view(tool["media"]), "toolId": tool["id"]})
                            batch = []
                    if batch: steps.append({"kind": "tools", "tools": batch})
                if notice:
                    steps.append({"kind": "text", "text": notice, "error": True})
                current["activity"] = steps
            continuing = bool(rows and rows[-1].get('stopReason') == 'length' and not current.get('error'))
            merging = bool(rows and current.get("role") == rows[-1].get("role") == "assistant"
                    and current.get("customType") != "umeko-compaction" and rows[-1].get("customType") != "umeko-compaction"
                    and not rows[-1].get("error")
                    and not (receipt and rows[-1].get('stopReason') in ('stop', 'aborted', 'error'))
                    and (receipt or continuing or rows[-1].get("tools") or rows[-1].get('_chain_tools') or current.get("tools")))
            if merging and (max_group is None or source_index - starts[-1] < max_group):
                group = rows[-1]
                group['_entries'] = group.get('_entries', []) + current['_entries']
                if receipt:
                    group['activity'].extend(current['activity'])
                    group['_chain_tools'] = True
                    continue
                if group.get('customType') == BACKGROUND_RESULT:
                    group.pop('customType')
                # The first entry identifies the group, the last includes the full reply.
                group['_lastEntryId'] = current.get('entryId')
                if current.get('diagnosticId'): group['diagnosticId'] = current['diagnosticId']
                if current.get('stagedContinueAvailable'): group['stagedContinueAvailable'] = True
                if current.get('partialIncomplete'): group['partialIncomplete'] = True
                steps = current["activity"]
                if continuing:
                    # Keep a code fence/table/word continuous across output limits.
                    # Only join prose after the last completed tool/media step.
                    tail, head = [], []
                    while group['activity'] and group['activity'][-1]['kind'] in ('thinking', 'text'):
                        tail.insert(0, group['activity'].pop())
                    while steps and steps[0]['kind'] in ('thinking', 'text'):
                        head.append(steps.pop(0))
                    for kind in ('thinking', 'text'):
                        parts = [step for step in tail + head if step['kind'] == kind]
                        text = ''.join(step['text'] for step in parts)
                        if text:
                            group['activity'].append({'kind':kind, 'text':text, **({'error':False} if kind == 'text' else {})})
                            if kind == 'thinking' and all(step.get('summary') for step in parts):
                                group['activity'][-1]['summary'] = True
                # Adjacent operations with no intervening prose share a batch.
                if (group["activity"] and steps and group["activity"][-1]["kind"] == steps[0]["kind"]
                        and steps[0]["kind"] in ("tools", "subagents")
                        and not group["activity"][-1].get('imReply') and not steps[0].get('imReply')):
                    field = "tools" if steps[0]["kind"] == "tools" else "agents"
                    group["activity"][-1][field] = group["activity"][-1][field] + steps[0][field]
                    steps = steps[1:]
                group["activity"].extend(steps)
                group["tools"] = group.get("tools", []) + current.get("tools", [])
                group["text"] = (group.get('text', '') if continuing else '') + current.get("text", "")
                group["error"] = group.get("error", False) or current.get("error", False)
                group["stopReason"] = current.get("stopReason", "")
                if current.get("timestamp"): group["timestamp"] = current["timestamp"]
            else:
                if merging:
                    current['continuation'] = True
                    current['_chain_tools'] = bool(receipt or rows[-1].get('tools') or rows[-1].get('_chain_tools') or current.get('tools'))
                    rows[-1]['segmentLast'] = False
                rows.append(current)
                starts.append(source_index)
        for row in rows:
            if row.get('customType') == BACKGROUND_RESULT:
                row['role'] = 'notice'
            for index, step in enumerate(row.get("activity", [])):
                step["blockOffset"] = index * 10000
        return (rows, starts) if with_starts else rows
