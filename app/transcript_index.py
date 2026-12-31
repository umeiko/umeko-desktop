"""Disposable, incremental presentation index for Pi's append-only transcripts.

Only Pi writes the original JSONL. This index contains offsets, the selected
branch, and bounded display fragments. No live Qt objects enter the cache.
"""
from __future__ import annotations

import bisect
import hashlib
import io
import json
import math
import os
import re
import sqlite3
import sys
import threading
import time
import uuid
import weakref
import zlib
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from .text_limits import clip_text, text_chunks
from .chat_model import ACTIVITY_BATCH_SIZE, ChatModel
from .message_attachments import split_attachments
from .transcripts import content_text, content_thinking, present, compaction_view, compaction_status, subagent_status, automatic_vision_view, background_job_view, widget_message_view

# Both the old display encoding and the subagent projection used version 14.
SCHEMA = 16
INDEX_TABLES = ('entries', 'native', 'branch', 'display', 'questions', 'subagents', 'meta')
LARGE_FILE = 256 * 1024
# Direct openSession() parses only tiny files inline; anything larger loads off the UI thread.
SYNC_PREVIEW_MAX_BYTES = 16 * 1024
PAGE_ROWS = 24
# Bound native replay separately from the much smaller visible QML budget.
# A single continuous tool run may contain hundreds of small native entries.
GROUP_MESSAGES = 256
GROUP_BYTES = 1024 * 1024
PROJECTION_BATCH_ROWS = 128
FRAGMENT_CHARS = 24000
# Each fence creates a selectable editor and a highlighter synchronously.
# Short examples can exhaust a frame long before reaching the character cap.
FRAGMENT_FENCES = 8
FOLDED_CHARS = 1024 * 1024
FOLDED_STEPS = 2 * GROUP_MESSAGES
CACHE_BYTES = 64 * 1024 * 1024
# A first visit shows about this many of the latest messages before the
# whole transcript is indexed.
RECENT_MESSAGES = 60
RECENT_BYTES = 256 * 1024
RECENT_MAX_BYTES = 512 * 1024
RECENT_MIN_MESSAGES = 12
READONLY_BUSY_TIMEOUT_MS = 150
FOREGROUND_LOCK_TIMEOUT_MS = 80
WRITE_BUSY_TIMEOUT_MS = 2000

_SCHEMA_SQL = '''
    CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT);
    CREATE TABLE IF NOT EXISTS entries(num INTEGER PRIMARY KEY,id TEXT UNIQUE,parent TEXT,offset INTEGER,length INTEGER,kind TEXT,role TEXT,tool TEXT,omitted TEXT,eligible INTEGER,tools INTEGER,stop TEXT,error INTEGER,title TEXT);
    CREATE INDEX IF NOT EXISTS entries_tool ON entries(tool);
    CREATE TABLE IF NOT EXISTS branch(id TEXT PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS native(pos INTEGER PRIMARY KEY,id TEXT UNIQUE);
    CREATE TABLE IF NOT EXISTS display(seq INTEGER PRIMARY KEY,first_native INTEGER,last_native INTEGER,role TEXT,hint REAL,body BLOB,logical TEXT,continuation INTEGER,last INTEGER);
    CREATE INDEX IF NOT EXISTS display_logical ON display(logical);
    CREATE TABLE IF NOT EXISTS questions(seq INTEGER PRIMARY KEY,row INTEGER,title TEXT);
    CREATE INDEX IF NOT EXISTS questions_row ON questions(row);
    CREATE TABLE IF NOT EXISTS subagents(seq INTEGER,id TEXT,PRIMARY KEY(seq,id));
'''


def _display_context(file):
    """Only Super Agent display caches need rebuilding for the desktop chat label."""
    agent_dir = file.parent
    agent_root = agent_dir.parent.parent
    if agent_root.name == 'global-agents' and agent_dir.parent.name == 'sessions':
        return f'{SCHEMA}-agent-2', agent_root / 'workspaces' / agent_dir.name
    return str(SCHEMA), None


class Cancelled(Exception):
    pass


class StaleIndex(Exception):
    pass


def _read_prefix(source, offset, cancelled=lambda: False):
    """Stream the indexed bytes and retain the digest state for an append."""
    digest = hashlib.sha256()
    while offset:
        if cancelled():
            raise Cancelled()
        block = source.read(min(offset, 256 * 1024))
        if not block:
            raise StaleIndex('Transcript truncated during prefix read')
        digest.update(block)
        offset -= len(block)
    return digest


def _prefix_digest(digest):
    # The legacy tail field held only the last 4096 bytes.
    return 'prefix:' + digest.hexdigest()


def memory_weight(value, seen=None):
    seen = set() if seen is None else seen
    identity = id(value)
    if identity in seen:
        return 0
    seen.add(identity)
    size = sys.getsizeof(value)
    if isinstance(value, dict):
        size += sum(memory_weight(k, seen) + memory_weight(v, seen) for k, v in value.items())
    elif isinstance(value, (list, tuple)):
        size += sum(memory_weight(item, seen) for item in value)
    return size


class WeightedLRU:
    def __init__(self, limit=CACHE_BYTES):
        self.limit, self.weight = limit, 0
        self.items, self.pinned = OrderedDict(), set()
        self.lock = threading.RLock()

    def get(self, key):
        with self.lock:
            entry = self.items.get(key)
            if entry is not None:
                self.items.move_to_end(key)
                return entry[0]

    def put(self, key, value):
        weight = memory_weight(value)
        with self.lock:
            previous = self.items.pop(key, None)
            if previous:
                self.weight -= previous[1]
            # Oversized objects can be used by the caller without poisoning LRU.
            if weight <= self.limit:
                self.items[key] = value, weight
                self.weight += weight
            self._trim()
        return value

    def pin(self, keys):
        with self.lock:
            self.pinned = set(keys)
            self._trim()

    def discard(self, database):
        with self.lock:
            for key in list(self.items):
                if key[0] == database:
                    _, weight = self.items.pop(key)
                    self.weight -= weight
                    self.pinned.discard(key)

    def _trim(self):
        while self.weight > self.limit:
            key = next((key for key in self.items if key not in self.pinned), None)
            if key is None:
                break
            _, weight = self.items.pop(key)
            self.weight -= weight


# Display formula delimiters; an escaped dollar is not one.
DISPLAY_MATH = re.compile(r'\\\\|\\\$|(\$\$|\\\[|\\\])')


def text_fragments(text, limit=FRAGMENT_CHARS, with_metadata=False):
    """Keep fences balanced and table headers available across large blocks."""
    if len(text) <= limit:
        yield (text, '', False) if with_metadata else text
        return
    pending, count, fence, table, previous = [], 0, '', (), ''
    math = False  # inside a $$ or \[ display formula: split after it closes
    fence_has_text = False
    copy_prefix, copy_join = '', False
    fence_pattern = re.compile(r'^ {0,3}(`{3,}|~{3,})([^\r\n]*)')
    diagram_start = re.compile(r'^ {0,3}(?:`{3,}|~{3,})\s*mermaid(?:\s|$)', re.I)
    separator = re.compile(r'^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)+\|?\s*$')
    for original in io.StringIO(text):
        # A single very long paragraph also has a finite rendering cost.
        for line in text_chunks(original, limit):
            # Give a diagram its own fragment budget in a long reply.
            if pending and not fence and not math and diagram_start.match(line):
                chunk = ''.join(pending)
                yield (chunk, copy_prefix, copy_join) if with_metadata else chunk
                pending, count, table, copy_prefix, copy_join = [], 0, (), '', ''
            overhead = len(fence) + 1 if fence else sum(map(len, table))
            if count + len(line) > limit and pending and count > overhead and (not math or count + len(line) > 2 * limit):
                # Move an opening fence with its first code line, so a prose
                # preface never produces a separate empty code card.
                trailing_header = bool(fence and not fence_has_text)
                chunk = ''.join(pending[:-1] if trailing_header else pending)
                if fence and not trailing_header:
                    if diagram_start.match(fence):
                        # A synthetic closing fence must not render a partial graph.
                        chunk = chunk.removesuffix('\n')
                        fence = fence.split(' ', 1)[0]
                    else:
                        chunk += ('' if chunk.endswith('\n') else '\n') + fence.split(' ', 1)[0]
                yield (chunk, copy_prefix, copy_join) if with_metadata else chunk
                pending = [fence + '\n'] if fence else list(table)
                copy_prefix = ''.join(table) if not fence else ''
                copy_join = ''
                if not trailing_header and (fence or table or not previous.endswith('\n')):
                    copy_join = 'line' if previous.endswith('\n') else 'direct'
                count = sum(map(len, pending))
            match = fence_pattern.match(line)
            if match:
                marker = match[1]
                if not fence:
                    fence = marker + (' ' + match[2].strip() if match[2].strip() else '')
                    fence_has_text = False
                elif marker[0] == fence[0] and len(marker) >= len(fence.split(' ', 1)[0]) and not match[2].strip():
                    fence = ''
                else:
                    fence_has_text = True
            elif fence:
                fence_has_text = True
            if not fence:
                for token in DISPLAY_MATH.findall(line):
                    if token:
                        math = not math if token == '$$' else token == '\\['
                if separator.match(line) and '|' in previous:
                    table = (previous, line)
                elif not line.strip() or '|' not in line:
                    table = ()
            pending.append(line)
            count += len(line)
            previous = line
    if pending:
        chunk = ''.join(pending)
        yield (chunk, copy_prefix, copy_join) if with_metadata else chunk


def _process_step(step):
    # Same boundaries as ActivityHistory.expandableStep. In particular an IM
    # reply, a delivered file or a visible error must stay in the normal flow.
    return step['kind'] in ('thinking', 'backgroundJobs') or (step['kind'] == 'tools' and not step.get('imReply'))


def _activity_pieces(activity):
    for step in activity:
        if step['kind'] == 'thinking' and len(step['text']) > FRAGMENT_CHARS:
            # ThinkingHistory is plain text. Never synthesize Markdown fences.
            for part in text_chunks(step['text'], FRAGMENT_CHARS):
                yield {**step, 'text': part}
        elif step['kind'] == 'text' and len(step['text']) > FRAGMENT_CHARS:
            for text, prefix, join in text_fragments(step['text'], with_metadata=True):
                yield {**step, 'text': text, '_copyPrefix': prefix, '_copyJoin': join}
        elif step['kind'] == 'tools' and len(step['tools']) > ACTIVITY_BATCH_SIZE:
            for i in range(0, len(step['tools']), ACTIVITY_BATCH_SIZE):
                yield {**step, 'tools': step['tools'][i:i + ACTIVITY_BATCH_SIZE]}
        else:
            yield step


def _detail_size(step):
    size = len(step.get('text', '')) + sum(len(t.get('result') or '') for t in step.get('tools', ()))
    for job in step.get('jobs', ()):
        output = job.get('output') or {}
        size += len(job.get('command') or '') + len(output.get('stdout') or '') + len(output.get('stderr') or '')
    return size


# fenced_ranges handles plain fences. Stay on the original path for quote
# and list prefixes, invalid backtick info strings, or line separators that
# Python splitlines() and markdown.js (LF only) interpret differently.
_AMBIGUOUS_FENCE = re.compile(
    r'^[ \t>]+(?:`{3,}|~{3,})|^`{3,}[^`\n]+`|\r(?!\n)|[\v\f\x1c-\x1e\x85\u2028\u2029]', re.M)


def _text_pages(step):
    """Yield display steps and their code card counts, never splitting a fence."""
    text = step['text']
    if (step.get('error') or ('```' not in text and '~~~' not in text)
            or _AMBIGUOUS_FENCE.search(text)):
        yield step, 0
        return
    from .conversation_links import fenced_ranges
    fences = fenced_ranges(text)
    if len(fences) <= FRAGMENT_FENCES:
        yield step, len(fences)
        return
    # A character fragment may begin inside a table or a long code block.
    # Its copy metadata applies only to the first page of that fragment.
    continuation = {k: v for k, v in step.items() if k not in ('_copyPrefix', '_copyJoin')}
    for index in range(0, len(fences), FRAGMENT_FENCES):
        start = fences[index][0] if index else 0
        stop = index + FRAGMENT_FENCES
        # markdown.js splits on LF. Consume that separator here, otherwise
        # adjacent fences acquire an empty prose editor and extra copy breaks.
        # Whole-message copy uses the original native entries, not these pages.
        end = fences[stop][0] - 1 if stop < len(fences) else len(text)
        page = step if not index else continuation
        yield {**page, 'text': text[start:end]}, min(FRAGMENT_FENCES, len(fences) - index)


def _activity_runs(activity):
    """Pack a whole expandable run before deciding where to page the reply."""
    run, size = [], 0
    for step in _activity_pieces(activity):
        process = _process_step(step)
        cost = _detail_size(step)
        if run and (not process or len(run) >= FOLDED_STEPS or size + cost > FOLDED_CHARS):
            yield True, run, size, 0
            run, size = [], 0
        if process:
            run.append(step)
            size += cost
        elif step['kind'] == 'text':
            for page, count in _text_pages(step):
                yield False, [page], len(page['text']), count
        else:
            yield False, [step], cost, 0
    if run:
        yield True, run, size, 0


def display_fragments(row):
    activity = row.get('activity', [])
    if not activity:
        text = row.get('text', '')
        user = row.get('role') == 'user'
        chunks = ((part, '', 'direct' if i else '') for i, part in enumerate(text_chunks(text, FRAGMENT_CHARS))) \
            if user and len(text) > FRAGMENT_CHARS else text_fragments(text, with_metadata=True)
        consumed = 0
        for index, (fragment, prefix, join) in enumerate(chunks):
            value = {**row, 'text':fragment}
            if prefix or join:
                value.update(_copyPrefix=prefix, _copyJoin=join)
            consumed += len(fragment)
            if user and row.get('attachments') and consumed < len(text):
                value['attachments'] = []
            yield value
        return
    # Hidden output has its own limit. Keep the old layout budget for multiple
    # sections, but allow one long folded run beside its intro and answer.
    steps = []
    prose = items = details = fences = 0
    has_process = fragmented = False
    def fragment():
        result = {**row, 'activity': [{**step, 'blockOffset': i * 10000} for i, step in enumerate(steps)]}
        result['text'] = '\n\n'.join(step['text'] for step in steps if step['kind'] == 'text')
        result['thinking'] = '\n\n'.join(step['text'] for step in steps if step['kind'] == 'thinking')
        result['tools'] = [tool for step in steps if step['kind'] == 'tools' for tool in step['tools']]
        return result
    for process, run, size, blocks in _activity_runs(activity):
        if process:
            full = has_process and (len(steps) + len(run) > ACTIVITY_BATCH_SIZE or details + size > FOLDED_CHARS)
        else:
            full = prose + size > FRAGMENT_CHARS or fences + blocks > FRAGMENT_FENCES
        if steps and (full or items >= ACTIVITY_BATCH_SIZE):
            yield fragment()
            fragmented = True
            steps = []
            prose = items = details = fences = 0
            has_process = False
        items += 1
        if process:
            details += size
            has_process = True
        else:
            prose += size
            fences += blocks
        steps.extend(run)
    if steps:
        yield fragment() if fragmented or len(steps) != len(activity) else row


def estimated_height(row):
    """Estimate the initially visible body, excluding folded reasoning/output.

    A fragment can contain only a collapsed thinking block. Counting its hidden
    lines as prose made a short header reserve tens of thousands of pixels;
    asynchronous body creation then invalidated ListView's entire visible range.
    Include every visible text step, rather than only the last reply in a group.
    Measured, layout-specific heights still replace these initial hints.
    """
    activity = row.get('activity', [])
    if activity:
        text = '\n'.join(step.get('text', '') for step in activity if step['kind'] == 'text')
        headers = sum(1 for i, step in enumerate(activity) if step['kind'] != 'text'
                      and not (i and _process_step(step) and _process_step(activity[i - 1])))
    else:
        text, headers = row.get('text', ''), 0
        if row.get('role') == 'user' and (len(text) > 512 or text.count('\n') >= 8):
            text, headers = '\n'.join(clip_text(text, 240).split('\n')[:5]), 1
    return max(80, min(50000, 70 + headers * 24 +
                       max(text.count('\n'), len(text) / 70) * 22))


def unfinished_children(row):
    """IDs of the children a display row stores as queued or running."""
    agents = [tool.get('subagent') for tool in row.get('tools', ()) if isinstance(tool, dict)]
    agents += [agent for step in row.get('activity', ()) if isinstance(step, dict) and step.get('kind') == 'subagents'
               for agent in step.get('agents', ())]
    return {agent['id'] for agent in agents if isinstance(agent, dict) and isinstance(agent.get('id'), str)
            and not agent.get('resumeCall') and agent.get('status') in ('queued', 'running')}


class Database(sqlite3.Connection):
    def __exit__(self, *args):
        try:
            return super().__exit__(*args)
        finally:
            self.close()


def _is_locked_error(error):
    if not isinstance(error, sqlite3.OperationalError):
        return False
    text = str(error).lower()
    return 'locked' in text or 'busy' in text


def connect(path, *, readonly=False, timeout_ms=None):
    if readonly and not Path(path).is_file():
        raise sqlite3.OperationalError(f'database file does not exist: {path}')
    ms = (READONLY_BUSY_TIMEOUT_MS if readonly else WRITE_BUSY_TIMEOUT_MS) if timeout_ms is None else max(0, int(timeout_ms))
    db = sqlite3.connect(str(path), timeout=max(0.05, ms / 1000.0), factory=Database)
    db.row_factory = sqlite3.Row
    db.execute(f'PRAGMA busy_timeout={ms}')
    db.execute('PRAGMA cache_size=-2048')
    if readonly:
        db.execute('PRAGMA query_only=ON')
    return db


_default_connect = connect


def _open_connection(path, *, readonly=False, timeout_ms=None):
    if readonly and not Path(path).is_file():
        raise sqlite3.OperationalError(f'database file does not exist: {path}')
    if connect is _default_connect:
        return _default_connect(path, readonly=readonly, timeout_ms=timeout_ms)
    try:
        return connect(path, readonly=readonly, timeout_ms=timeout_ms)
    except TypeError as exc:
        if 'unexpected keyword argument' not in str(exc) and 'positional argument' not in str(exc):
            raise
    db = connect(path)
    ms = (READONLY_BUSY_TIMEOUT_MS if readonly else WRITE_BUSY_TIMEOUT_MS) if timeout_ms is None else max(0, int(timeout_ms))
    try:
        db.execute(f'PRAGMA busy_timeout={ms}')
        if readonly:
            db.execute('PRAGMA query_only=ON')
    except BaseException:
        db.close()
        raise
    return db


def _unlink_quiet(path):
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass


def _acquire_lock(lock, cancelled, *, timings=None, timeout=None, fg_predicate=None, fg_timeout=None):
    """Acquire a per-file lock with frequent cancellation checks and optional/dynamic deadline."""
    started = time.monotonic()
    deadline = None if timeout is None else started + max(0.0, float(timeout))
    while True:
        if cancelled():
            raise Cancelled()
        if deadline is None and fg_predicate is not None and fg_timeout is not None and fg_predicate():
            deadline = time.monotonic() + max(0.0, float(fg_timeout))
        step = 0.015
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                waited = (time.monotonic() - started) * 1000.0
                if timings is not None:
                    timings['lock_wait_ms'] = timings.get('lock_wait_ms', 0.0) + waited
                    timings['contended'] = True
                return False
            step = min(step, remaining)
        if lock.acquire(timeout=step):
            waited = (time.monotonic() - started) * 1000.0
            if timings is not None and waited > 1.0:
                timings['lock_wait_ms'] = timings.get('lock_wait_ms', 0.0) + waited
                timings['contended'] = True
            return True


def _add_timing(timings, key, delta_seconds):
    if timings is not None:
        timings[key] = timings.get(key, 0.0) + max(0.0, delta_seconds * 1000.0)


@dataclass(frozen=True)
class Snapshot:
    repository: object
    source: str
    database: str
    revision: int
    count: int
    native_count: int
    question_count: int
    leaf: str
    parsed_entries: int = 0
    size: int = 0
    mtime_ns: int = 0
    active_compactions: frozenset = frozenset()
    # (display seq, child id) of children stored as queued or running.
    subagent_rows: tuple = ()
    focus_row: int = -1
    row_metadata: tuple = ()
    row_offset: int = 0
    question_offset: int = 0
    # A partial snapshot holds only the latest messages of origin, read from
    # its end; the complete index replaces it once built.
    partial: bool = False
    origin: str = ''
    # The partial snapshot whose rows this complete snapshot ends with.
    extends: object = None
    prefix_revision: int = -1
    prefix_rows: int = 0
    body_revision: int = -1

    def __post_init__(self):
        repo = self.repository
        if repo is not None and isinstance(self.database, str) and '-fg-' in self.database:
            track = getattr(repo, '_track_scratch', None)
            if track is not None:
                track(self, self.database)

    def matches_source(self):
        try:
            stat = Path(self.origin or self.source).stat()
            return stat.st_size == self.size and stat.st_mtime_ns == self.mtime_ns
        except OSError:
            return False

    def key(self, row):
        return self.database, self.revision, row + self.row_offset

    def cached(self, row, live_subagents=frozenset()):
        """A cached row resolved with the given live children (a cold read by default).

        None for live_subagents keeps stored child states without reading child files.
        """
        return self.resolve(self.repository.cache.get(self.key(row)), live_subagents)

    def resolve(self, value, live_subagents=frozenset()):
        # The index keeps stored states; live identities apply only when read.
        return subagent_status(compaction_status(value, self.active_compactions), live_subagents)

    def page(self, page, live_subagents=frozenset()):
        return {row:self.resolve(value, live_subagents) for row, value in self.warm(page).items()}

    def for_retry(self, row):
        """Read the committed branch without selecting a different leaf or rebuilding."""
        from dataclasses import replace
        with _open_connection(self.database, readonly=True) as db:
            db.execute('BEGIN')
            meta = dict(db.execute('SELECT key,value FROM meta'))
            if int(meta['revision']) == self.revision:
                return self
            current = self.repository._snapshot_from_db(self.source, self.database, meta, 0, db)
        if self.row_offset:
            current = current.recent_compaction_interval()
        return replace(current, focus_row=min(row, current.count - 1),
                       active_compactions=self.active_compactions, partial=self.partial, origin=self.origin)

    def require_prefix(self, db, end):
        """Check an exclusive snapshot-relative end inside the caller's read transaction."""
        revision = int(db.execute("SELECT value FROM meta WHERE key='revision'").fetchone()[0])
        if revision == self.revision:
            return
        if revision > self.revision:
            # Later suffix replacements supersede every boundary to their right.
            # The rightmost boundary therefore has the newest revision in range.
            boundary = db.execute(
                'SELECT revision FROM display_changes WHERE seq < ? ORDER BY seq DESC LIMIT 1',
                (self.row_offset + end,)).fetchone()
            if boundary and boundary[0] <= self.revision:
                return
        raise StaleIndex('Transcript index has been refreshed')

    def warm(self, page):
        """One page with its stored states, read into the shared cache when missing.

        Warming never reads child transcripts; page() resolves for the reader.
        """
        cached = {row:self.repository.cache.get(self.key(row)) for row in range(page * PAGE_ROWS, min(self.count, (page + 1) * PAGE_ROWS))}
        if all(value is not None for value in cached.values()):
            return cached
        with _open_connection(self.database, readonly=True) as db:
            db.execute('BEGIN')
            self.require_prefix(db, min(self.count, (page + 1) * PAGE_ROWS))
            result = {}
            for row in db.execute('SELECT seq,body,logical,continuation,last FROM display WHERE seq>=? AND seq<?', (self.row_offset + page * PAGE_ROWS, min(self.row_offset + self.count, self.row_offset + (page + 1) * PAGE_ROWS))):
                value = json.loads(zlib.decompress(row['body']))
                value.update(_logical=row['logical'], continuation=bool(row['continuation']), segmentLast=bool(row['last']))
                self.repository.cache.put(self.key(row['seq'] - self.row_offset), value)
                result[row['seq'] - self.row_offset] = value
        return result

    def row(self, row, live_subagents=frozenset()):
        return self.page(row // PAGE_ROWS, live_subagents).get(row, {})

    def metadata(self, row):
        if self.row_metadata:
            if not 0 <= row < len(self.row_metadata): return {}
            role, hint, continuation = self.row_metadata[row]
            return {'role':role, 'hint':hint, 'continuation':continuation}
        with _open_connection(self.database, readonly=True) as db:
            value = db.execute('SELECT role,hint,continuation FROM display WHERE seq=?', (row + self.row_offset,)).fetchone()
            return dict(value) if value else {}

    def question(self, index):
        rows, titles = self.repository.questions(self.database, self.revision)
        index += self.question_offset
        return {'row':rows[index] - self.row_offset, 'title':titles[index]} if 0 <= index < len(rows) else {}

    def composer_messages(self, limit, *, users_only=False):
        """Return recent text in chronological order without loading the display cache."""
        start, end = self.row_offset, self.row_offset + self.count
        with _open_connection(self.database, readonly=True) as db:
            db.execute('BEGIN')
            self.require_prefix(db, self.count)
            if users_only:
                rows = db.execute('''WITH recent AS (
                        SELECT d.logical FROM questions q JOIN display d ON d.seq=q.row
                        WHERE q.row>=? AND q.row<? ORDER BY q.row DESC LIMIT ?
                    )
                    SELECT d.logical,d.body FROM recent JOIN display d ON d.logical=recent.logical
                    WHERE d.seq>=? AND d.seq<? ORDER BY d.seq''', (start, end, limit, start, end))
            else:
                rows = list(db.execute('''SELECT logical,body FROM display
                    WHERE seq>=? AND seq<? AND role IN ('user','assistant')
                    ORDER BY seq DESC LIMIT ?''', (start, end, limit)))[::-1]
            messages = []
            previous = None
            for row in rows:
                body = json.loads(zlib.decompress(row['body']))
                if users_only and body.get('origin'):
                    continue
                if users_only and row['logical'] == previous:
                    messages[-1]['text'] += body.get('text', '')
                else:
                    messages.append({key: body[key] for key in ('role', 'text', 'error', 'customType') if key in body})
                previous = row['logical']
        return messages

    def question_index(self, row):
        rows, _ = self.repository.questions(self.database, self.revision)
        position = bisect.bisect_right(rows, row + self.row_offset) - 1
        return max(0, position - self.question_offset) if position >= 0 else 0

    def contains(self, entry_id):
        with _open_connection(self.database, readonly=True) as db:
            return bool(db.execute('SELECT 1 FROM native WHERE id=?', (entry_id,)).fetchone())

    def covered_ids(self, identifiers):
        identifiers = [value for value in identifiers if value]
        result = set()
        with _open_connection(self.database, readonly=True) as db:
            for start in range(0, len(identifiers), 500):
                values = identifiers[start:start + 500]
                result.update(row[0] for row in db.execute('SELECT id FROM native WHERE id IN (' + ','.join('?' for _ in values) + ')', values))
        return result

    def recent_compaction_interval(self):
        """A view onto the last completed interval and its live successor."""
        from dataclasses import replace
        boundaries, seen = [], set()
        with _open_connection(self.database, readonly=True) as db:
            receipts = db.execute("""SELECT d.seq,d.body FROM display d JOIN native n ON n.pos=d.first_native
                JOIN entries e ON e.id=n.id WHERE e.tool LIKE 'umeko-compaction:%' ORDER BY d.seq DESC""")
            for item in receipts:
                event = json.loads(zlib.decompress(item['body'])).get('compaction', {})
                identifier = event.get('eventId')
                if event.get('state', 'success') == 'success' and identifier and identifier not in seen:
                    boundaries.append(item['seq']); seen.add(identifier)
                    if len(boundaries) == 2:
                        break
            if len(boundaries) < 2:
                return self
            start = boundaries[-1]
            questions = db.execute('SELECT COUNT(*) FROM questions WHERE row<?', (start,)).fetchone()[0]
        # Derived bodies from older intervals no longer occupy the shared LRU.
        cache = self.repository.cache
        with cache.lock:
            for key in list(cache.items):
                if key[0] == self.database and key[2] < start:
                    cache.weight -= cache.items.pop(key)[1]
                    cache.pinned.discard(key)
        return replace(self, count=self.count-start, row_offset=start, question_offset=questions,
                       question_count=self.question_count-questions, row_metadata=self.row_metadata[start:],
                       focus_row=max(0, self.count-start-1))

    def copy_text(self, row):
        with _open_connection(self.database, readonly=True) as db, Path(self.source).open('rb') as source:
            db.execute('BEGIN')
            bounds = db.execute('''SELECT MIN(first_native),MAX(last_native),MAX(seq) FROM display
                WHERE logical=(SELECT logical FROM display WHERE seq=?)''', (row + self.row_offset,)).fetchone()
            self.require_prefix(db, (bounds[2] - self.row_offset if bounds[2] is not None else row) + 1)
            if bounds[0] is None:
                return ''
            # The source can change before its next index transaction commits.
            # Only seek into a changed file after proving its indexed bytes.
            stat = os.fstat(source.fileno())
            meta = dict(db.execute("SELECT key,value FROM meta WHERE key IN ('size','mtime','offset','tail')"))
            if stat.st_size != int(meta['size']) or stat.st_mtime_ns != int(meta['mtime']):
                if _prefix_digest(_read_prefix(source, int(meta['offset']))) != meta['tail']:
                    raise StaleIndex('Transcript changed before copy')
            entries = db.execute('SELECT e.offset,e.length FROM native n JOIN entries e ON e.id=n.id WHERE n.pos>=? AND n.pos<=? ORDER BY n.pos', bounds[:2])
            pieces, previous = [], ''
            for value in entries:
                source.seek(value['offset'])
                entry = json.loads(source.read(value['length']))
                receipt = compaction_view(entry)
                message = entry.get('message', {})
                projected = receipt or widget_message_view(entry)
                text = projected['text'] if projected else content_text(message.get('content', ''))
                if message.get('role') == 'user':
                    if _display_context(Path(self.origin or self.source))[1] is not None:
                        from .im_timeline import pet_input_text
                        text = pet_input_text(message, text)
                    text, attachments = split_attachments(text)
                    text = '\n'.join([text, *(item.get('name', '') for item in attachments)]).strip()
                if text:
                    if previous == 'length' and pieces:
                        pieces[-1] += text
                    else:
                        pieces.append(text)
                previous = message.get('stopReason', '')
            return '\n\n'.join(pieces)


class TranscriptRepository:
    def __init__(self, directory, cache_bytes=CACHE_BYTES):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.cache = WeightedLRU(cache_bytes)
        self._locks, self._lock = {}, threading.Lock()
        self._questions = OrderedDict()
        self._live_scratches = {}
        self._inflight_scratches = set()
        self._cleanup_fg_scratches()

    def _track_scratch(self, snapshot, db_path):
        normalized = str(Path(db_path))
        with self._lock:
            self._live_scratches[normalized] = self._live_scratches.get(normalized, 0) + 1
        weakref.finalize(snapshot, self._release_scratch, normalized)

    def _release_scratch(self, db_path):
        should_unlink = False
        with self._lock:
            remaining = self._live_scratches.get(db_path, 0) - 1
            if remaining > 0:
                self._live_scratches[db_path] = remaining
            else:
                self._live_scratches.pop(db_path, None)
                should_unlink = db_path not in self._inflight_scratches
        if should_unlink:
            for suffix in ('', '-wal', '-shm', '-journal'):
                _unlink_quiet(db_path + suffix)

    def questions(self, database, revision):
        """Question rows and titles of one index revision, read in one query.

        The question navigator asks for every visible title; one cached list
        replaces a SQLite connection per delegate.
        """
        key = (database, revision)
        with self._lock:
            value = self._questions.get(key)
            if value is not None:
                self._questions.move_to_end(key)
                return value
        with _open_connection(database, readonly=True) as db:
            values = db.execute('SELECT row,title FROM questions ORDER BY seq').fetchall()
        value = ([row['row'] for row in values], [row['title'] for row in values])
        with self._lock:
            self._questions[key] = value
            while len(self._questions) > 8:
                self._questions.popitem(last=False)
        return value

    @staticmethod
    def large(file):
        try:
            return Path(file).stat().st_size >= LARGE_FILE
        except OSError:
            return False

    @staticmethod
    def needs_async_open(file):
        try:
            return Path(file).stat().st_size > SYNC_PREVIEW_MAX_BYTES
        except OSError:
            return False

    def _try_fast_unchanged_readonly(self, file, database, target_leaf, *, origin=None, timings=None, cancelled=lambda: False):
        """Return an existing Snapshot using only a single-transaction short-timeout read-only check."""
        if not database.is_file():
            return None
        schema, _ = _display_context(origin or file)
        t_io = time.monotonic()
        try:
            stat = file.stat()
            signature = str(getattr(stat, 'st_ino', 0))
            with _open_connection(database, readonly=True, timeout_ms=50) as db:
                # Hold one read transaction across meta + display so both come from the same WAL snapshot.
                db.execute('BEGIN')
                meta = dict(db.execute('SELECT key,value FROM meta'))
                offset = int(meta.get('offset', 0))
                if (
                    meta.get('schema') != schema
                    or meta.get('identity') != signature
                    or offset <= 0
                    or offset != stat.st_size
                    or meta.get('size') != str(stat.st_size)
                    or meta.get('mtime') != str(stat.st_mtime_ns)
                ):
                    return None
                leaf = target_leaf or meta.get('latest', '')
                if meta.get('leaf') != leaf:
                    return None
                with file.open('rb') as source:
                    if _prefix_digest(_read_prefix(source, offset, cancelled)) != meta.get('tail'):
                        return None
                snapshot = self._snapshot_from_db(file, database, meta, 0, db)
            _add_timing(timings, 'io_ms', time.monotonic() - t_io)
            if timings is not None:
                timings['size_bytes'] = stat.st_size
                timings.setdefault('mode', 'cold_large_indexed' if stat.st_size >= LARGE_FILE else 'cold_small_async')
            return snapshot
        except (OSError, sqlite3.Error, ValueError):
            return None

    def _cleanup_fg_scratches(self, key=None, *, keep=None):
        with self._lock:
            protected = set(self._live_scratches) | set(self._inflight_scratches)
        pattern = (key + '-fg-*') if key else '*-fg-*'
        try:
            for item in self.directory.glob(pattern):
                if keep is not None and item.name.startswith(keep):
                    continue
                base = str(item)
                for suffix in ('-wal', '-shm', '-journal'):
                    if base.endswith(suffix):
                        base = base[:-len(suffix)]
                        break
                if base in protected:
                    continue
                _unlink_quiet(item)
        except OSError:
            pass

    def _build_foreground_fallback(
        self,
        file,
        key,
        leaf,
        cancelled,
        *,
        pre_scan=None,
        pre_py_scan=None,
        timings=None,
    ):
        """Build an isolated lock-free snapshot when the canonical DB is write-locked."""
        if timings is not None:
            timings['contended'] = True
            timings['mode'] = 'cold_lock_fallback'
        nonce = uuid.uuid4().hex[:10]
        stem = f'{key}-fg-{nonce}.sqlite'
        scratch = self.directory / stem
        scratch_str = str(scratch)
        with self._lock:
            self._inflight_scratches.add(scratch_str)
        self._cleanup_fg_scratches(key, keep=stem)
        try:
            return self._build(
                file, scratch, leaf, cancelled,
                pre_scan=pre_scan, pre_py_scan=pre_py_scan,
                origin=file, foreground=True, ephemeral=True, timings=timings,
            )
        except BaseException:
            with self._lock:
                self._inflight_scratches.discard(scratch_str)
            for suffix in ('', '-wal', '-shm', '-journal'):
                _unlink_quiet(scratch_str + suffix)
            raise
        finally:
            with self._lock:
                self._inflight_scratches.discard(scratch_str)

    def open(self, file, leaf=None, cancelled=lambda: False, focus=-1, *, foreground=False, timings=None):
        file = Path(file).resolve()
        key = hashlib.sha256(str(file).encode()).hexdigest()
        database = self.directory / (key + '.sqlite')
        is_fg = foreground if callable(foreground) else (lambda: bool(foreground))
        if is_fg():
            if cancelled():
                raise Cancelled()
            fast = self._try_fast_unchanged_readonly(file, database, leaf, timings=timings, cancelled=cancelled)
            if fast is not None:
                try:
                    if fast.count:
                        target = min(fast.count - 1, focus) if focus >= 0 else fast.count - 1
                        t_pg = time.monotonic()
                        fast.page(target // PAGE_ROWS)
                        _add_timing(timings, 'io_ms', time.monotonic() - t_pg)
                        from dataclasses import replace
                        fast = replace(fast, focus_row=target)
                    return fast
                except StaleIndex:
                    pass
        with self._lock:
            lock = self._locks.setdefault(key, threading.Lock())
        fg_timeout = FOREGROUND_LOCK_TIMEOUT_MS / 1000.0
        timeout = fg_timeout if is_fg() else None
        acquired = _acquire_lock(
            lock, cancelled, timings=timings, timeout=timeout,
            fg_predicate=is_fg, fg_timeout=fg_timeout,
        )
        if acquired:
            canonical_ok = False
            scan_out = {}
            try:
                try:
                    snapshot = self._build(
                        file, database, leaf, cancelled,
                        foreground=is_fg, timings=timings, scan_out=scan_out,
                    )
                    canonical_ok = True
                except sqlite3.OperationalError as exc:
                    if is_fg() and _is_locked_error(exc):
                        snapshot = self._build_foreground_fallback(
                            file, key, leaf, cancelled,
                            pre_scan=scan_out.get('scan'),
                            pre_py_scan=scan_out.get('py_scan'),
                            timings=timings,
                        )
                    elif cancelled():
                        raise Cancelled() from exc
                    else:
                        raise
            finally:
                lock.release()
            if canonical_ok:
                self._cleanup_fg_scratches(key)
        else:
            # Foreground could not take the per-file lock quickly (e.g. a background
            # indexer has not finished unwinding). Bypass the locked canonical DB.
            fast = self._try_fast_unchanged_readonly(file, database, leaf, timings=timings, cancelled=cancelled)
            if fast is not None:
                try:
                    if fast.count:
                        target = min(fast.count - 1, focus) if focus >= 0 else fast.count - 1
                        t_pg = time.monotonic()
                        fast.page(target // PAGE_ROWS)
                        _add_timing(timings, 'io_ms', time.monotonic() - t_pg)
                        from dataclasses import replace
                        fast = replace(fast, focus_row=target)
                    return fast
                except StaleIndex:
                    fast = None
            snapshot = self._build_foreground_fallback(file, key, leaf, cancelled, timings=timings)
        if cancelled():
            raise Cancelled()
        # Warm the requested page before handing the model to the UI thread.
        if snapshot.count:
            target = min(snapshot.count - 1, focus) if focus >= 0 else snapshot.count - 1
            t_pg = time.monotonic()
            snapshot.warm(target // PAGE_ROWS)
            _add_timing(timings, 'io_ms', time.monotonic() - t_pg)
            from dataclasses import replace
            snapshot = replace(snapshot, focus_row=target)
        return snapshot

    def current(self, file):
        """True when the stored index already matches the file on disk."""
        file = Path(file).resolve()
        database = self.directory / (hashlib.sha256(str(file).encode()).hexdigest() + '.sqlite')
        if not database.exists():
            return False
        try:
            stat = file.stat()
            with _open_connection(database, readonly=True, timeout_ms=50) as db:
                meta = dict(db.execute('SELECT key,value FROM meta'))
        except (OSError, sqlite3.Error):
            return False
        return (meta.get('schema') == _display_context(file)[0] and meta.get('identity') == str(getattr(stat, 'st_ino', 0))
                and meta.get('size') == str(stat.st_size) and meta.get('mtime') == str(stat.st_mtime_ns))

    def open_recent(
        self,
        file,
        cancelled=lambda: False,
        messages=RECENT_MESSAGES,
        chunk=RECENT_BYTES,
        *,
        max_bytes=None,
        min_messages=RECENT_MIN_MESSAGES,
        timings=None,
    ):
        """The latest messages of a transcript, read from its end.

        The tail starts at a user message on the current branch, so its rows
        are the same rows the complete index ends with. Returns None when the
        tail would be the whole file.
        """
        file = Path(file).resolve()
        key = hashlib.sha256(str(file).encode()).hexdigest()
        stat = file.stat()
        if timings is not None:
            timings['size_bytes'] = stat.st_size
        recent = self.directory / (key + '-recent.jsonl')
        database = self.directory / (key + '-recent.sqlite')
        with self._lock:
            lock = self._locks.setdefault(key + '-recent', threading.Lock())
        from .transcript_worker import shared_worker
        worker = shared_worker()
        if worker is not None:
            _acquire_lock(lock, cancelled, timings=timings)
            try:
                t_io = time.monotonic()
                tail_info = worker.scan_tail(
                    str(file),
                    messages=messages,
                    chunk=chunk,
                    write_to=str(recent),
                    max_bytes=max_bytes,
                    min_messages=min_messages if max_bytes is not None else None,
                    cancelled=cancelled,
                )
                _add_timing(timings, 'io_ms', time.monotonic() - t_io)
                if tail_info is not None:
                    if tail_info.get('full'):
                        return None
                    for suffix in ('', '-wal', '-shm', '-journal'):
                        _unlink_quiet(str(database) + suffix)
                    snapshot = self._build(
                        recent, database, None, cancelled,
                        origin=file, pre_scan=tail_info.get('recent_scan'),
                        foreground=True, ephemeral=True, timings=timings,
                    )
                    from dataclasses import replace
                    snapshot = replace(
                        snapshot, partial=True, origin=str(file),
                        size=int(tail_info.get('size', stat.st_size)),
                        mtime_ns=int(tail_info.get('mtime_ns', stat.st_mtime_ns)),
                    )
                    if snapshot.count:
                        t_pg = time.monotonic()
                        snapshot.warm((snapshot.count - 1) // PAGE_ROWS)
                        _add_timing(timings, 'io_ms', time.monotonic() - t_pg)
                        snapshot = replace(snapshot, focus_row=snapshot.count - 1)
                    if timings is not None:
                        timings['mode'] = 'cold_large_partial'
                    return snapshot
            finally:
                lock.release()
        t_tail = time.monotonic()
        with file.open('rb') as source:
            header = source.readline()
            start, size = None, stat.st_size
            chunk = min(size, chunk)
            while start is None:
                if cancelled():
                    raise Cancelled()
                if chunk >= size:
                    return None
                source.seek(size - chunk)
                data = source.read(chunk)
                first = data.find(b'\n') + 1
                entries, at = {}, size - chunk + first
                latest = None
                for line in data[first:].splitlines(keepends=True):
                    if line.endswith(b'\n'):
                        try:
                            entry = json.loads(line)
                        except ValueError:
                            entry = None
                        if isinstance(entry, dict) and isinstance(entry.get('id'), str) and entry['id']:
                            entries[entry['id']] = (at, entry)
                            latest = entry['id']
                    at += len(line)
                counted, current, visited = 0, latest, set()
                while current in entries and current not in visited:
                    visited.add(current)
                    offset, entry = entries[current]
                    if entry.get('type') == 'message':
                        counted += 1
                        span = size - offset
                        byte_capped = bool(
                            max_bytes
                            and (
                                (counted >= min_messages and span >= max_bytes)
                                or (counted >= 4 and span >= max_bytes * 2)
                            )
                        )
                        raw_message = entry.get('message')
                        is_user = isinstance(raw_message, dict) and raw_message.get('role') == 'user'
                        if (counted >= messages or byte_capped) and is_user:
                            start = offset
                            break
                    current = entry.get('parentId')
                next_chunk = chunk * 4
                if next_chunk >= size and chunk * 2 < size:
                    next_chunk = chunk * 2
                chunk = min(size, next_chunk)
            _add_timing(timings, 'io_ms', time.monotonic() - t_tail)
            _acquire_lock(lock, cancelled, timings=timings)
            try:
                t_slice = time.monotonic()
                source.seek(start)
                with recent.open('wb') as target:
                    target.write(header if header.endswith(b'\n') else header + b'\n')
                    target.write(source.read(size - start))
                for suffix in ('', '-wal', '-shm', '-journal'):
                    _unlink_quiet(str(database) + suffix)
                _add_timing(timings, 'io_ms', time.monotonic() - t_slice)
                snapshot = self._build(
                    recent, database, None, cancelled,
                    origin=file, foreground=True, ephemeral=True, timings=timings,
                )
            finally:
                lock.release()
        from dataclasses import replace
        snapshot = replace(snapshot, partial=True, origin=str(file), size=stat.st_size, mtime_ns=stat.st_mtime_ns)
        if snapshot.count:
            t_pg = time.monotonic()
            snapshot.warm((snapshot.count - 1) // PAGE_ROWS)
            _add_timing(timings, 'io_ms', time.monotonic() - t_pg)
            snapshot = replace(snapshot, focus_row=snapshot.count - 1)
        if timings is not None:
            timings['mode'] = 'cold_large_partial'
        return snapshot

    @staticmethod
    def same_tail(recent, complete, *, start=None):
        """Compare recent with the tail, or its original position after a concurrent append."""
        if start is None:
            start = complete.count - recent.count
        if start < 0:
            return False
        def rows(snapshot, first):
            with _open_connection(snapshot.database, readonly=True, timeout_ms=250) as db:
                return [(row['body'], row['logical'], row['continuation'], row['last']) for row in db.execute(
                    'SELECT body,logical,continuation,last FROM display WHERE seq>=? ORDER BY seq LIMIT ?',
                    (first, recent.count))]
        try:
            ours, theirs = rows(recent, 0), rows(complete, start)
        except sqlite3.Error:
            return False
        return len(ours) == len(theirs) == recent.count and all(
            json.loads(zlib.decompress(a[0])) == json.loads(zlib.decompress(b[0])) and a[1:] == b[1:] for a, b in zip(ours, theirs))

    def discard(self, file):
        """Remove only derived data after its original session is deleted."""
        key = hashlib.sha256(str(Path(file).resolve()).encode()).hexdigest()
        database = self.directory / (key + '.sqlite')
        fg_prefix = str(self.directory / (key + '-fg-'))
        with self._lock:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:
            self.cache.discard(str(database))
            with self.cache.lock:
                for ckey in [ckey for ckey in self.cache.items if ckey[0].startswith(fg_prefix)]:
                    _, weight = self.cache.items.pop(ckey)
                    self.cache.weight -= weight
                    self.cache.pinned.discard(ckey)
            with self._lock:
                for qkey in [qkey for qkey in self._questions if qkey[0] == str(database) or qkey[0].startswith(fg_prefix)]:
                    del self._questions[qkey]
            for suffix in ('', '-wal', '-shm', '-journal', '-recent.jsonl', '-recent.sqlite', '-recent.sqlite-wal', '-recent.sqlite-shm', '-recent.sqlite-journal'):
                _unlink_quiet(str(database).removesuffix('.sqlite') + suffix if suffix.startswith('-recent') else str(database) + suffix)
            self._cleanup_fg_scratches(key)

    def _scan_python(self, file, offset, meta, reset, stat, cancelled, timings=None):
        """Scan JSONL entries into memory without holding a SQLite write lock."""
        t0 = time.monotonic()
        with file.open('rb') as source:
            if offset and not reset:
                digest = _read_prefix(source, offset, cancelled)
                reset = _prefix_digest(digest) != meta.get('tail')
                if stat.st_size == int(meta.get('size', -1)) and str(stat.st_mtime_ns) != meta.get('mtime'):
                    reset = True
            if reset:
                offset = 0
            if not offset:
                digest = hashlib.sha256()
            source.seek(offset)
            limit_bytes = stat.st_size
            parsed = 0
            latest = '' if reset else meta.get('latest', '')
            cwd = str(file.parent) if reset else meta.get('cwd', str(file.parent))
            rows, subagent_owners, compaction_events = [], set(), set()
            while True:
                if cancelled():
                    raise Cancelled()
                at = source.tell()
                if at >= limit_bytes:
                    break
                line = source.readline()
                if not line:
                    break
                if at + len(line) > limit_bytes:
                    # Leave bytes appended after the pre-scan stat for the next open.
                    source.seek(at)
                    break
                try:
                    entry = json.loads(line)
                except ValueError:
                    # Retry a partial append the next time the file changes.
                    if not line.endswith(b'\n'):
                        source.seek(at)
                        break
                    digest.update(line)
                    continue
                digest.update(line)
                if not isinstance(entry, dict):
                    continue
                parsed += 1
                if entry.get('type') == 'session':
                    raw_cwd = entry.get('cwd')
                    if isinstance(raw_cwd, str) and raw_cwd:
                        cwd = raw_cwd
                elif isinstance(entry.get('id'), str) and entry['id']:
                    raw_msg = entry.get('message')
                    message = raw_msg if isinstance(raw_msg, dict) else {}
                    content = message.get('content', '')
                    raw_role = message.get('role', '')
                    role = raw_role if isinstance(raw_role, str) else ''
                    text, thinking = content_text(content), content_thinking(content)
                    raw_stop = message.get('stopReason', '')
                    stop_reason = raw_stop if isinstance(raw_stop, str) else ''
                    raw_err = message.get('errorMessage', '')
                    error_message = raw_err if isinstance(raw_err, str) else ('' if raw_err is None else str(raw_err))
                    text = text or ('' if stop_reason == 'aborted' else error_message)
                    wake = widget_message_view(entry)
                    if wake:
                        role, text = 'user', wake['text']
                    receipt = compaction_view(entry)
                    vision = automatic_vision_view(entry) or background_job_view(entry)
                    if receipt:
                        role, text = 'assistant', receipt['text']
                    tools = any(isinstance(c, dict) and c.get('type') == 'toolCall' for c in content) if isinstance(content, list) else False
                    if vision:
                        role, tools = vision['role'], True
                    title = ''
                    if role == 'user':
                        title, attachments = split_attachments(text)
                        title = re.sub(r'\s+', ' ', clip_text(title.strip(), 500)) or '、'.join(a.get('name', '') for a in attachments) or '…'
                    raw_data = entry.get('data')
                    data = raw_data if isinstance(raw_data, dict) else {}
                    raw_tool = message.get('toolCallId', '') if role == 'toolResult' else data.get('toolCallId', '') if entry.get('customType') in ('umeko-chatbox', 'umeko-subagent', 'umeko-subagent-link', 'umeko-batch') else ''
                    tool = raw_tool if isinstance(raw_tool, str) else ''
                    if receipt and data.get('version') == 2:
                        tool = 'umeko-compaction:' + data['eventId']
                        compaction_events.add(tool)
                    if entry.get('customType') == 'umeko-subagent' and isinstance(data.get('ownerEntryId'), str) and data['ownerEntryId']:
                        subagent_owners.add(data['ownerEntryId'])
                    raw_omitted = entry.get('targetId', '') if entry.get('type') == 'context_edit' and entry.get('replacement') is None else ''
                    omitted = raw_omitted if isinstance(raw_omitted, str) else ''
                    raw_parent = entry.get('parentId')
                    parent_id = raw_parent if isinstance(raw_parent, str) else None
                    raw_kind = entry.get('type', '')
                    entry_kind = 'operation' if vision else (raw_kind if isinstance(raw_kind, str) else '')
                    rows.append((
                        entry['id'], parent_id, at, len(line), entry_kind, role, tool, omitted,
                        int(bool(receipt or vision) or role in ('user', 'assistant') and bool(text or thinking or tools)),
                        int(tools), stop_reason, int(bool(error_message)), title,
                    ))
                    latest = entry['id']
            offset = source.tell()
            tail = _prefix_digest(digest)
        _add_timing(timings, 'parse_ms', time.monotonic() - t0)
        return {
            'reset': reset,
            'parsed': parsed,
            'offset': offset,
            'tail': tail,
            'cwd': cwd,
            'latest': latest,
            'rows': rows,
            'subagent_owners': subagent_owners,
            'compaction_events': compaction_events,
            'size': stat.st_size,
            'mtime_ns': stat.st_mtime_ns,
        }

    def _build(
        self,
        file,
        database,
        target_leaf,
        cancelled,
        *,
        pre_scan=None,
        pre_py_scan=None,
        origin=None,
        foreground=False,
        ephemeral=False,
        timings=None,
        scan_out=None,
    ):
        schema, workspace = _display_context(origin or file)
        if pre_scan is None and pre_py_scan is None and not ephemeral:
            fast = self._try_fast_unchanged_readonly(file, database, target_leaf, origin=origin, timings=timings, cancelled=cancelled)
            if fast is not None:
                return fast
        # Inspect existing meta read-only so scanning happens BEFORE taking any SQLite write lock.
        ro_meta = {}
        if database.is_file() and not ephemeral:
            try:
                with _open_connection(database, readonly=True, timeout_ms=50) as ro_db:
                    ro_meta = dict(ro_db.execute('SELECT key,value FROM meta'))
            except sqlite3.Error:
                ro_meta = {}
        stat = file.stat()
        if timings is not None and 'size_bytes' not in timings:
            timings['size_bytes'] = stat.st_size
        signature = str(getattr(stat, 'st_ino', 0))
        ro_offset = int(ro_meta.get('offset', 0))
        ro_reset = ro_meta.get('schema') != schema or ro_meta.get('identity') != signature or stat.st_size < ro_offset
        from .transcript_worker import shared_worker
        scan = pre_scan
        py_scan = pre_py_scan
        if scan is None and py_scan is None:
            worker = shared_worker()
            if worker is not None:
                t_scan = time.monotonic()
                expected_size = int(ro_meta['size']) if 'size' in ro_meta and not ro_reset else None
                expected_mtime = int(ro_meta['mtime']) if 'mtime' in ro_meta and not ro_reset else None
                scan = worker.scan_entries(
                    str(file),
                    offset=0 if ro_reset else ro_offset,
                    tail_hash='' if ro_reset else ro_meta.get('tail', ''),
                    expected_size=expected_size,
                    expected_mtime_ns=expected_mtime,
                    initial_cwd='' if ro_reset else ro_meta.get('cwd', str(file.parent)),
                    initial_latest='' if ro_reset else ro_meta.get('latest', ''),
                    cancelled=cancelled,
                )
                if scan is not None and not scan.get('tail', '').startswith('prefix:'):
                    # A previous worker cannot certify an unchanged prefix.
                    scan = None
                _add_timing(timings, 'parse_ms', time.monotonic() - t_scan)
            if scan is None:
                py_scan = self._scan_python(file, ro_offset, ro_meta, ro_reset, stat, cancelled, timings=timings)
        # Preserve a completed full scan from offset 0 so lock fallback avoids re-scanning disk.
        if scan_out is not None:
            if scan is not None and (ro_reset or ro_offset == 0 or scan.get('reset')):
                scan_out['scan'] = scan
            elif py_scan is not None and (ro_reset or ro_offset == 0 or py_scan.get('reset')):
                scan_out['py_scan'] = py_scan

        if cancelled():
            raise Cancelled()

        fg_now = foreground() if callable(foreground) else bool(foreground)
        write_timeout = FOREGROUND_LOCK_TIMEOUT_MS if fg_now else WRITE_BUSY_TIMEOUT_MS
        db = _open_connection(database, readonly=False, timeout_ms=write_timeout)
        try:
            # Recursive branch selection and native inserts can run for many
            # rows before the next Python projection checkpoint.
            if not ephemeral and connect is _default_connect:
                db.set_progress_handler(cancelled, 4096)
            if ephemeral:
                db.execute('PRAGMA journal_mode=OFF')
                db.execute('PRAGMA synchronous=OFF')
                db.execute('PRAGMA temp_store=MEMORY')
            else:
                mode_row = db.execute('PRAGMA journal_mode').fetchone()
                if not mode_row or str(mode_row[0]).lower() != 'wal':
                    db.execute('PRAGMA journal_mode=WAL')
                db.execute('PRAGMA synchronous=NORMAL')
            has_meta = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone()
            if not has_meta or db.execute("SELECT 1 FROM meta WHERE key='schema' AND value=?", (schema,)).fetchone() is None:
                db.executescript(_SCHEMA_SQL)
            meta = dict(db.execute('SELECT key,value FROM meta'))
            previous_revision = int(meta.get('revision', 0))
            body_revision = int(meta.get('body_revision', previous_revision))
            offset = int(meta.get('offset', 0))
            reset = meta.get('schema') != schema or meta.get('identity') != signature or stat.st_size < offset
            # If on-disk meta diverged from our pre-write read-only snapshot, rescan cleanly.
            if pre_scan is None and pre_py_scan is None and (meta.get('revision') != ro_meta.get('revision') or offset != ro_offset or reset != ro_reset):
                stat = file.stat()
                signature = str(getattr(stat, 'st_ino', 0))
                reset = meta.get('schema') != schema or meta.get('identity') != signature or stat.st_size < offset
                scan = None
                py_scan = self._scan_python(file, offset, meta, reset, stat, cancelled, timings=timings)

            if scan is not None:
                if reset or scan.get('reset'):
                    reset = True
                    for table in INDEX_TABLES:
                        db.execute('DELETE FROM ' + table)
                    meta = {}
                rows = scan.get('entries', ())
                if rows:
                    db.executemany(
                        'INSERT OR REPLACE INTO entries(id,parent,offset,length,kind,role,tool,omitted,eligible,tools,stop,error,title) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        (
                            (
                                r['id'], r['parent'], r['offset'], r['length'], r['kind'],
                                r['role'], r['tool'], r['omitted'], r['eligible'], r['tools'],
                                r['stop'], r['error'], r['title'],
                            )
                            for r in rows
                        ),
                    )
                parsed = int(scan.get('parsed', 0))
                latest = scan.get('latest', '')
                cwd = scan.get('cwd', str(file.parent))
                offset = int(scan.get('offset', 0))
                tail = scan.get('tail', '')
                subagent_owners = set(scan.get('subagent_owners', ()))
                compaction_events = set(scan.get('compaction_events', ()))
                persisted_size = int(scan.get('size', stat.st_size))
                persisted_mtime = int(scan.get('mtime_ns', stat.st_mtime_ns))
            else:
                if reset or py_scan['reset']:
                    reset = True
                    for table in INDEX_TABLES:
                        db.execute('DELETE FROM ' + table)
                    meta = {}
                if py_scan['rows']:
                    db.executemany(
                        'INSERT OR REPLACE INTO entries(id,parent,offset,length,kind,role,tool,omitted,eligible,tools,stop,error,title) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        py_scan['rows'],
                    )
                parsed = py_scan['parsed']
                latest = py_scan['latest']
                cwd = py_scan['cwd']
                offset = py_scan['offset']
                tail = py_scan['tail']
                subagent_owners = py_scan['subagent_owners']
                compaction_events = py_scan['compaction_events']
                persisted_size = int(py_scan.get('size', stat.st_size))
                persisted_mtime = int(py_scan.get('mtime_ns', stat.st_mtime_ns))
            leaf = target_leaf or latest
            if meta and not parsed and meta.get('leaf') == leaf:
                return self._snapshot_from_db(file, database, meta, 0, db)
            old_leaf = meta.get('leaf')
            append = False
            if old_leaf and not reset:
                append = bool(db.execute('''WITH RECURSIVE path(id) AS (
                    SELECT ? UNION SELECT e.parent FROM entries e JOIN path p ON e.id=p.id WHERE e.id!=? AND e.parent IS NOT NULL)
                    SELECT 1 FROM path WHERE id=?''', (leaf, old_leaf, old_leaf)).fetchone())
            if append:
                new = list(db.execute('''WITH RECURSIVE path(id) AS (
                    SELECT ? UNION SELECT e.parent FROM entries e JOIN path p ON e.id=p.id WHERE e.id!=? AND e.parent IS NOT NULL)
                    SELECT e.id,e.omitted FROM entries e JOIN path p ON p.id=e.id WHERE e.id!=? ORDER BY e.num''', (leaf, old_leaf, old_leaf)))
                if any(row['omitted'] for row in new) or db.execute(
                        "SELECT 1 FROM entries WHERE id=? AND omitted!=''", (old_leaf,)).fetchone():
                    append = False
            if append:
                db.executemany('INSERT OR IGNORE INTO branch(id) VALUES(?)', ((row['id'],) for row in new))
                old_count = int(meta.get('native_count', 0))
                for first in range(0, len(new), 500):
                    identifiers = [row['id'] for row in new[first:first + 500]]
                    additions = db.execute('''SELECT e.id FROM entries e LEFT JOIN native n ON n.id=e.id WHERE e.eligible=1 AND n.id IS NULL
                        AND NOT(e.tool LIKE 'umeko-compaction:%' AND EXISTS(
                            SELECT 1 FROM entries prior JOIN branch b ON b.id=prior.id WHERE prior.tool=e.tool AND prior.num<e.num))
                        AND e.id IN (''' + ','.join('?' for _ in identifiers) + ') ORDER BY e.num', identifiers).fetchall()
                    db.executemany('INSERT INTO native(pos,id) VALUES(?,?)', ((old_count + i, row[0]) for i, row in enumerate(additions)))
                    old_count += len(additions)
                last = db.execute('SELECT first_native FROM display ORDER BY seq DESC LIMIT 1').fetchone()
                rebuild = last[0] if last else 0
                # Rebuild every fragment of the last bounded message group.
                value = db.execute('SELECT MIN(first_native) FROM display WHERE last_native>=?', (rebuild,)).fetchone()[0]
                rebuild = value if value is not None else rebuild
                # Background completions and resumed children update their original
                # launch row, which may precede the most recent message group.
                for owner in subagent_owners:
                    native = db.execute('SELECT pos FROM native WHERE id=?', (owner,)).fetchone()
                    if native:
                        value = db.execute('SELECT MIN(first_native) FROM display WHERE last_native>=?', (native[0],)).fetchone()[0]
                        if value is not None:
                            rebuild = min(rebuild, value)
                for event in compaction_events:
                    native = db.execute('''SELECT n.pos FROM native n JOIN entries e ON e.id=n.id WHERE e.tool=?''', (event,)).fetchone()
                    if native:
                        value = db.execute('SELECT MIN(first_native) FROM display WHERE last_native>=?', (native[0],)).fetchone()[0]
                        if value is not None:
                            rebuild = min(rebuild, value)
            else:
                db.execute('DELETE FROM branch')
                db.execute('''WITH RECURSIVE path(id) AS (
                    SELECT ? UNION SELECT e.parent FROM entries e JOIN path p ON e.id=p.id WHERE e.parent IS NOT NULL)
                    INSERT INTO branch SELECT e.id FROM entries e JOIN path p ON e.id=p.id''', (leaf,))
                db.execute('DELETE FROM native')
                # Only inspect the failed parent of a terminal context edit.
                # Re-evaluate on the next append, when a retry may have won.
                restored = ''
                omitted = db.execute("""SELECT 1 FROM entries edit
                    JOIN entries e ON e.id=edit.parent AND e.id=edit.omitted
                    WHERE edit.id=? AND e.role='assistant' AND e.stop='error'""", (leaf,)).fetchone()
                if omitted:
                    restored = leaf
                cursor = db.execute('''SELECT e.id FROM entries e JOIN branch b ON e.id=b.id WHERE e.eligible=1
                    AND NOT(e.tool LIKE 'umeko-compaction:%' AND EXISTS(
                        SELECT 1 FROM entries prior JOIN branch pb ON pb.id=prior.id WHERE prior.tool=e.tool AND prior.num<e.num))
                    AND NOT(e.stop='error' AND e.id IN (
                        SELECT edit.omitted FROM entries edit JOIN branch eb ON edit.id=eb.id
                        WHERE edit.omitted!='' AND edit.id!=?)) ORDER BY e.num''', (restored,))
                db.executemany('INSERT INTO native(pos,id) VALUES(?,?)', enumerate(row[0] for row in cursor))
                rebuild = 0
            stable_rows = db.execute('SELECT COUNT(*) FROM display WHERE last_native<?', (rebuild,)).fetchone()[0] if append else 0
            # The index projects the last assistant group again even on a
            # simple append. Preserve its delegates if the new rows match.
            tail_sql = 'SELECT * FROM display WHERE seq>=? ORDER BY seq'
            old_tail = db.execute(tail_sql, (stable_rows,)).fetchall() if append else ()
            db.execute('DELETE FROM display WHERE last_native>=?', (rebuild,))
            db.execute('DELETE FROM questions WHERE row >= (SELECT COUNT(*) FROM display)')
            db.execute('DELETE FROM subagents WHERE seq >= (SELECT COUNT(*) FROM display)')
            t_proj = time.monotonic()
            self._project(db, file, cwd, rebuild, cancelled, workspace)
            if cancelled():
                raise Cancelled()
            _add_timing(timings, 'parse_ms', time.monotonic() - t_proj)
            if old_tail:
                for old, current in zip(old_tail, db.execute(tail_sql, (stable_rows,))):
                    if old != current:
                        break
                    stable_rows += 1
            count = db.execute('SELECT COUNT(*) FROM display').fetchone()[0]
            # Upgrade existing caches on write without forcing a full reindex.
            db.execute('CREATE TABLE IF NOT EXISTS display_changes(seq INTEGER PRIMARY KEY, revision INTEGER)')
            db.execute('INSERT OR IGNORE INTO display_changes VALUES(0, ?)', (previous_revision,))
            if not append or stable_rows != count or count != int(meta['count']):
                db.execute('DELETE FROM display_changes WHERE seq >= ?', (stable_rows,))
                db.execute('INSERT INTO display_changes VALUES(?, ?)', (stable_rows, previous_revision + 1))
                body_revision += 1
            native_count = db.execute('SELECT COUNT(*) FROM native').fetchone()[0]
            question_count = db.execute('SELECT COUNT(*) FROM questions').fetchone()[0]
            values = {'schema': schema, 'identity': signature, 'offset': offset, 'size': persisted_size, 'mtime': persisted_mtime,
                      'tail': tail, 'latest': latest, 'leaf': leaf, 'cwd': cwd, 'count': count, 'native_count': native_count,
                      'question_count': question_count, 'revision': previous_revision + 1, 'body_revision': body_revision,
                      'prefix_revision': previous_revision if append else -1, 'prefix_rows': stable_rows}
            db.executemany('INSERT OR REPLACE INTO meta VALUES(?,?)', ((k, str(v)) for k, v in values.items()))
            t_commit = time.monotonic()
            db.commit()
            _add_timing(timings, 'io_ms', time.monotonic() - t_commit)
            if timings is not None and 'mode' not in timings:
                timings['mode'] = 'cold_large_full' if persisted_size >= LARGE_FILE else 'cold_small_async'
            return self._snapshot_from_db(file, database, values, parsed, db)
        except Exception:
            try:
                db.rollback()
            except sqlite3.Error:
                pass
            raise
        finally:
            db.close()

    def _snapshot_from_db(self, file, database, meta, parsed, db):
        metadata = tuple((sys.intern(row[0]), row[1], bool(row[2])) for row in db.execute('SELECT role,hint,continuation FROM display ORDER BY seq'))
        children = tuple((row[0], row[1]) for row in db.execute('SELECT seq,id FROM subagents ORDER BY seq'))
        return Snapshot(self, str(file), str(database), int(meta['revision']), int(meta['count']), int(meta['native_count']), int(meta['question_count']), meta.get('leaf', ''), parsed, int(meta['size']), int(meta['mtime']), row_metadata=metadata, subagent_rows=children,
                        prefix_revision=int(meta.get('prefix_revision', -1)), prefix_rows=int(meta.get('prefix_rows', 0)),
                        body_revision=int(meta.get('body_revision', meta['revision'])))

    def _snapshot(self, file, database, meta, parsed):
        with _open_connection(database, readonly=True) as db:
            return self._snapshot_from_db(file, database, meta, parsed, db)

    def _project(self, db, file, cwd, start, cancelled, workspace=None):
        # Indexed rows bypass ConversationState's live projection.
        if workspace is not None:
            from .im_timeline import display_rows
        seq = db.execute('SELECT COUNT(*) FROM display').fetchone()[0]
        question = db.execute('SELECT COUNT(*) FROM questions').fetchone()[0]
        previous = db.execute('SELECT logical,role FROM display ORDER BY seq DESC LIMIT 1').fetchone()
        logical = previous['logical'] if previous else ''
        previous_role = previous['role'] if previous else ''
        prior = db.execute('SELECT e.tools,e.stop,e.kind FROM native n JOIN entries e ON e.id=n.id WHERE n.pos=?', (start - 1,)).fetchone()
        if prior and prior['kind'] == 'operation' and previous_role == 'notice':
            previous_role = 'assistant'
        previous_notice = bool(prior and prior['kind'] == 'custom')
        has_tools = bool(prior and prior['tools'])
        if prior and previous_role == 'assistant':
            has_tools = bool(db.execute('''SELECT MAX(e.tools) FROM native n JOIN entries e ON n.id=e.id
                WHERE n.pos>=(SELECT MIN(first_native) FROM display WHERE logical=?) AND n.pos<?''', (logical, start)).fetchone()[0])
        group, weight, first, last, stop = [], 0, start, start, prior['stop'] if prior else ''
        group_continuation = False
        rows = db.execute('SELECT n.pos,e.* FROM native n JOIN entries e ON n.id=e.id WHERE n.pos>=? ORDER BY n.pos', (start,)).fetchall()
        prefetched = {}
        from .transcript_worker import shared_worker
        worker = shared_worker()
        if worker is not None and rows:
            native_slices = [(int(v['offset']), int(v['length'])) for v in rows]
            compact_native = worker.read_compact(str(file), native_slices, cancelled=cancelled)
            if compact_native is not None and len(compact_native) == len(native_slices):
                prefetched.update(zip(native_slices, compact_native))
                dep_slices = []
                dep_seen = set(prefetched)
                for entry in compact_native:
                    if not isinstance(entry, dict):
                        continue
                    msg = entry.get('message')
                    content = msg.get('content') if isinstance(msg, dict) else None
                    if isinstance(content, list):
                        for c in content:
                            if isinstance(c, dict) and c.get('type') == 'toolCall' and isinstance(c.get('id'), str):
                                call = c['id']
                                for value in db.execute("SELECT e.offset,e.length FROM entries e JOIN branch b ON e.id=b.id WHERE e.tool=? AND e.role='toolResult' ORDER BY e.num", (call,)):
                                    s = (int(value['offset']), int(value['length']))
                                    if s not in dep_seen:
                                        dep_seen.add(s); dep_slices.append(s)
                                prefix = call + '/'
                                for value in db.execute("SELECT e.offset,e.length FROM entries e JOIN branch b ON e.id=b.id WHERE ((e.tool>=? AND e.tool<?) OR e.tool=?) AND e.kind='custom' ORDER BY e.num", (prefix, prefix + chr(0x10ffff), call)):
                                    s = (int(value['offset']), int(value['length']))
                                    if s not in dep_seen:
                                        dep_seen.add(s); dep_slices.append(s)
                    receipt = compaction_view(entry)
                    if receipt and receipt['compaction'].get('version') == 2:
                        for value in db.execute('''SELECT e.offset,e.length FROM entries e JOIN branch b ON e.id=b.id
                            WHERE e.tool=? AND e.id!=? ORDER BY e.num''',
                            ('umeko-compaction:' + receipt['compaction']['eventId'], entry['id'])):
                            s = (int(value['offset']), int(value['length']))
                            if s not in dep_seen:
                                dep_seen.add(s); dep_slices.append(s)
                if dep_slices:
                    compact_deps = worker.read_compact(str(file), dep_slices, cancelled=cancelled)
                    if compact_deps is not None and len(compact_deps) == len(dep_slices):
                        prefetched.update(zip(dep_slices, compact_deps))
        def read(source, value):
            key_slice = (int(value['offset']), int(value['length']))
            cached = prefetched.get(key_slice)
            if cached is not None:
                return cached
            source.seek(value['offset'])
            return json.loads(source.read(value['length']))
        # Only display paths survive a group flush, never a projection pass.
        path_cache = {}
        encode = json.JSONEncoder(ensure_ascii=False, separators=(',', ':')).encode
        display, questions, children = [], [], []

        def write_batch():
            if cancelled():
                raise Cancelled()
            if display:
                db.executemany('INSERT INTO display VALUES(?,?,?,?,?,?,?,?,?)', display)
                display.clear()
            if questions:
                db.executemany('INSERT INTO questions VALUES(?,?,?)', questions)
                questions.clear()
            if children:
                db.executemany('INSERT OR IGNORE INTO subagents VALUES(?,?)', children)
                children.clear()

        # Independent text turns can share presentation setup. Bound the
        # pending input by both count and bytes, just like native groups.
        plain, positions = [], {}
        with file.open('rb') as source:
            def flush_plain():
                if not plain:
                    return
                messages, _ = present(plain, cwd, active_compactions=None, _path_cache=path_cache)
                projected = ChatModel.project(messages)
                # Validate the entire batch before storing even its first row.
                if (len(positions) == len(plain) == len(messages) == len(projected)
                        and all(entry['id'] == msg.get('entryId') == row.get('entryId')
                                for entry, msg, row in zip(plain, messages, projected))):
                    for row in projected:
                        pos = positions[row['entryId']]
                        store(row, pos, pos, row['entryId'], False)
                else:
                    for entry in plain:
                        pos = positions[entry['id']]
                        project_group([entry], pos, pos, entry['id'], False)
                plain.clear()
                positions.clear()

            def flush():
                nonlocal group, weight
                if not group:
                    return
                if (PROJECTION_BATCH_ROWS > 1 and workspace is None and len(group) == 1 and not group_continuation
                        and weight <= GROUP_BYTES // PROJECTION_BATCH_ROWS):
                    entry = group[0]
                    msg = entry.get('message') if isinstance(entry, dict) else None
                    if (isinstance(msg, dict) and entry.get('type') == 'message'
                            and entry.get('id') == logical and logical
                            and msg.get('role') in ('user', 'assistant')
                            and isinstance(msg.get('content'), str) and msg['content']
                            and msg.get('stopReason') != 'length' and not msg.get('errorMessage')):
                        if logical in positions:
                            flush_plain()
                            project_group(group, first, last, logical, False)
                            group, weight = [], 0
                            return
                        positions[logical] = first
                        plain.append(entry)
                        group, weight = [], 0
                        if len(plain) >= PROJECTION_BATCH_ROWS:
                            flush_plain()
                        return
                flush_plain()
                project_group(group, first, last, logical, group_continuation)
                group, weight = [], 0

            def project_group(group, first, last, logical, group_continuation):
                calls, dependencies = [], []
                for entry in group:
                    if not isinstance(entry, dict):
                        continue
                    msg = entry.get('message')
                    content = msg.get('content') if isinstance(msg, dict) else None
                    if isinstance(content, list):
                        calls.extend(c['id'] for c in content if isinstance(c, dict) and c.get('type') == 'toolCall' and isinstance(c.get('id'), str))
                    receipt = compaction_view(entry)
                    if receipt and receipt['compaction'].get('version') == 2:
                        transitions = db.execute('''SELECT e.offset,e.length FROM entries e JOIN branch b ON e.id=b.id
                            WHERE e.tool=? AND e.id!=? ORDER BY e.num''',
                            ('umeko-compaction:' + receipt['compaction']['eventId'], entry['id']))
                        dependencies.extend(read(source, value) for value in transitions)
                for call in calls:
                    results = db.execute("SELECT e.offset,e.length FROM entries e JOIN branch b ON e.id=b.id WHERE e.tool=? AND e.role='toolResult' ORDER BY e.num", (call,))
                    dependencies.extend(read(source, value) for value in results)
                    prefix = call + '/'
                    deliveries = db.execute("SELECT e.offset,e.length FROM entries e JOIN branch b ON e.id=b.id WHERE ((e.tool>=? AND e.tool<?) OR e.tool=?) AND e.kind='custom' ORDER BY e.num", (prefix, prefix + chr(0x10ffff), call))
                    dependencies.extend(read(source, value) for value in deliveries)
                group.extend(dependencies)
                messages, _ = present(group, cwd, active_compactions=None, _path_cache=path_cache)
                if workspace is not None:
                    messages = display_rows(messages, workspace)
                for row in ChatModel.project(messages):
                    store(row, first, last, logical, group_continuation)

            def store(row, first, last, logical, group_continuation):
                nonlocal seq, question
                if cancelled():
                    raise Cancelled()
                row_start = seq
                for part, value in enumerate(display_fragments(row)):
                    if len(display) >= PROJECTION_BATCH_ROWS:
                        write_batch()
                    hint = estimated_height(value)
                    continuation = group_continuation or part > 0
                    # Older child snapshots may contain split UTF-16 pairs.
                    body = zlib.compress(encode(value).encode(errors='replace'), 1)
                    if seq and continuation:
                        if not display:
                            # Previous batch or preserved append prefix.
                            db.execute('UPDATE display SET last=0 WHERE seq=? AND logical=?', (seq - 1, logical))
                        elif display[-1][6] == logical:
                            display[-1][-1] = 0
                    display.append([seq, first, last, row['role'], hint, body, logical, int(continuation), 1])
                    if value.get('tools') or value.get('activity'):
                        for child in unfinished_children(value):
                            children.append((seq, child))
                    seq += 1
                if row['role'] == 'user':
                    title = re.sub(r'\s+', ' ', clip_text(row.get('text', '').strip(), 500)) or '、'.join(a.get('name', '') for a in row.get('attachments', [])) or '…'
                    questions.append((question, row_start, title))
                    question += 1

            for value in rows:
                if cancelled():
                    raise Cancelled()
                # Both the native and Python scanners mark background results as
                # operation notices. Match ChatModel.project before paging rows.
                job_result = value['kind'] == 'operation' and value['role'] == 'notice'
                role = 'assistant' if job_result else value['role']
                merge = bool(previous_role == role == 'assistant' and not previous_notice and value['kind'] != 'custom'
                             and not (job_result and stop in ('stop', 'aborted', 'error'))
                             and (has_tools or value['tools'] or stop == 'length') and not value['error'])
                bounded = len(group) >= GROUP_MESSAGES or weight + value['length'] > GROUP_BYTES
                if group and (not merge or bounded):
                    flush()
                if not group:
                    first = value['pos']
                    group_continuation = merge
                    # Adjacent plain assistant replies remain distinct logical messages.
                    if not merge:
                        logical = value['id']
                group.append(read(source, value))
                weight += value['length']
                last = value['pos']
                previous_role, has_tools, stop = role, bool(value['tools']) if not merge else has_tools or bool(value['tools']), value['stop']
                previous_notice = value['kind'] == 'custom'
            flush()
            flush_plain()
            write_batch()
