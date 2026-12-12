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
import re
import sqlite3
import sys
import threading
import zlib
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

from .chat_model import ChatModel
from .message_attachments import split_attachments
from .transcripts import content_text, content_thinking, present, compaction_view, compaction_status, subagent_status, automatic_vision_view, background_job_view, scheduled_wake_view

SCHEMA = 10
INDEX_TABLES = ('entries', 'native', 'branch', 'display', 'questions', 'subagents', 'meta')
LARGE_FILE = 256 * 1024
PAGE_ROWS = 24
GROUP_MESSAGES = 16
GROUP_BYTES = 512 * 1024
FRAGMENT_CHARS = 24000
CACHE_BYTES = 64 * 1024 * 1024
# A first visit shows about this many of the latest messages before the
# whole transcript is indexed.
RECENT_MESSAGES = 60
RECENT_BYTES = 256 * 1024


class Cancelled(Exception):
    pass


class StaleIndex(Exception):
    pass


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
    separator = re.compile(r'^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)+\|?\s*$')
    for original in io.StringIO(text):
        # A single very long paragraph also has a finite rendering cost.
        for start in range(0, len(original), limit):
            line = original[start:start + limit]
            overhead = len(fence) + 1 if fence else sum(map(len, table))
            if count + len(line) > limit and pending and count > overhead and (not math or count + len(line) > 2 * limit):
                # Move an opening fence with its first code line, so a prose
                # preface never produces a separate empty code card.
                trailing_header = bool(fence and not fence_has_text)
                chunk = ''.join(pending[:-1] if trailing_header else pending)
                chunk += (('' if chunk.endswith('\n') else '\n') + fence.split(' ', 1)[0]) if fence and not trailing_header else ''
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


def display_fragments(row):
    activity = row.get('activity', [])
    cost = sum(len(step.get('text', '')) + sum(len(tool.get('result', '')) for tool in step.get('tools', [])) for step in activity)
    if activity and cost <= FRAGMENT_CHARS and len(activity) <= 16 and all(len(step.get('tools', [])) <= 16 for step in activity):
        yield row
        return
    if not activity:
        text = row.get('text', '')
        user = row.get('role') == 'user'
        chunks = ((text[i:i + FRAGMENT_CHARS], '', 'direct' if i else '') for i in range(0, len(text), FRAGMENT_CHARS)) if user and len(text) > FRAGMENT_CHARS else text_fragments(text, with_metadata=True)
        for index, (fragment, prefix, join) in enumerate(chunks):
            value = {**row, 'text':fragment}
            if prefix or join:
                value.update(_copyPrefix=prefix, _copyJoin=join)
            if user and row.get('attachments') and (index + 1) * FRAGMENT_CHARS < len(text):
                value['attachments'] = []
            yield value
        return
    steps, weight = [], 0
    def fragment():
        result = {**row, 'activity': [{**step, 'blockOffset': i * 10000} for i, step in enumerate(steps)]}
        result['text'] = '\n\n'.join(step['text'] for step in steps if step['kind'] == 'text')
        result['thinking'] = '\n\n'.join(step['text'] for step in steps if step['kind'] == 'thinking')
        result['tools'] = [tool for step in steps if step['kind'] == 'tools' for tool in step['tools']]
        return result
    for step in activity:
        if step['kind'] in ('text', 'thinking'):
            pieces = ({**step, 'text': text, '_copyPrefix':prefix, '_copyJoin':join} for text, prefix, join in text_fragments(step.get('text', ''), with_metadata=True))
        elif step['kind'] == 'tools':
            pieces = ({**step, 'tools': step['tools'][i:i + 16]} for i in range(0, len(step['tools']), 16))
        else:
            pieces = iter([step])
        for piece in pieces:
            size = len(piece.get('text', '')) + sum(len(t.get('result', '')) for t in piece.get('tools', []))
            if steps and (weight + size > FRAGMENT_CHARS or len(steps) >= 16):
                yield fragment()
                steps, weight = [], 0
            steps.append(piece)
            weight += size
    if steps:
        yield fragment()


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
        headers = sum(1 for step in activity if step['kind'] != 'text')
    else:
        text, headers = row.get('text', ''), 0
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


def connect(path):
    db = sqlite3.connect(str(path), timeout=15, factory=Database)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA busy_timeout=15000')
    db.execute('PRAGMA cache_size=-2048')
    return db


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

    def warm(self, page):
        """One page with its stored states, read into the shared cache when missing.

        Warming never reads child transcripts; page() resolves for the reader.
        """
        cached = {row:self.repository.cache.get(self.key(row)) for row in range(page * PAGE_ROWS, min(self.count, (page + 1) * PAGE_ROWS))}
        if all(value is not None for value in cached.values()):
            return cached
        with connect(self.database) as db:
            if int(db.execute("SELECT value FROM meta WHERE key='revision'").fetchone()[0]) != self.revision:
                raise StaleIndex('Transcript index has been refreshed')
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
        with connect(self.database) as db:
            value = db.execute('SELECT role,hint,continuation FROM display WHERE seq=?', (row + self.row_offset,)).fetchone()
            return dict(value) if value else {}

    def question(self, index):
        rows, titles = self.repository.questions(self.database, self.revision)
        index += self.question_offset
        return {'row':rows[index] - self.row_offset, 'title':titles[index]} if 0 <= index < len(rows) else {}

    def composer_messages(self, limit, *, users_only=False):
        """Return recent text in chronological order without loading the display cache."""
        start, end = self.row_offset, self.row_offset + self.count
        with connect(self.database) as db:
            db.execute('BEGIN')
            if int(db.execute("SELECT value FROM meta WHERE key='revision'").fetchone()[0]) != self.revision:
                raise StaleIndex('Transcript index has been refreshed')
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
        with connect(self.database) as db:
            return bool(db.execute('SELECT 1 FROM native WHERE id=?', (entry_id,)).fetchone())

    def covered_ids(self, identifiers):
        identifiers = [value for value in identifiers if value]
        result = set()
        with connect(self.database) as db:
            for start in range(0, len(identifiers), 500):
                values = identifiers[start:start + 500]
                result.update(row[0] for row in db.execute('SELECT id FROM native WHERE id IN (' + ','.join('?' for _ in values) + ')', values))
        return result

    def recent_compaction_interval(self):
        """A view onto the last completed interval and its live successor."""
        from dataclasses import replace
        boundaries, seen = [], set()
        with connect(self.database) as db:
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
        with connect(self.database) as db, Path(self.source).open('rb') as source:
            db.execute('BEGIN')
            if int(db.execute("SELECT value FROM meta WHERE key='revision'").fetchone()[0]) != self.revision:
                raise StaleIndex('聊天内容已更新，请重新复制')
            bounds = db.execute('''SELECT MIN(first_native),MAX(last_native) FROM display
                WHERE logical=(SELECT logical FROM display WHERE seq=?)''', (row + self.row_offset,)).fetchone()
            if bounds[0] is None:
                return ''
            entries = db.execute('SELECT e.offset,e.length FROM native n JOIN entries e ON e.id=n.id WHERE n.pos>=? AND n.pos<=? ORDER BY n.pos', tuple(bounds))
            pieces, previous = [], ''
            for value in entries:
                source.seek(value['offset'])
                entry = json.loads(source.read(value['length']))
                receipt = compaction_view(entry)
                message = entry.get('message', {})
                projected = receipt or scheduled_wake_view(entry)
                text = projected['text'] if projected else content_text(message.get('content', ''))
                if message.get('role') == 'user':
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
        with connect(database) as db:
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

    def open(self, file, leaf=None, cancelled=lambda: False, focus=-1):
        file = Path(file).resolve()
        key = hashlib.sha256(str(file).encode()).hexdigest()
        database = self.directory / (key + '.sqlite')
        with self._lock:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:
            snapshot = self._build(file, database, leaf, cancelled)
        # Warm the requested page before handing the model to the UI thread.
        if snapshot.count:
            target = min(snapshot.count - 1, focus) if focus >= 0 else snapshot.count - 1
            snapshot.warm(target // PAGE_ROWS)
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
            with connect(database) as db:
                meta = dict(db.execute('SELECT key,value FROM meta'))
        except (OSError, sqlite3.Error):
            return False
        return (meta.get('schema') == str(SCHEMA) and meta.get('identity') == str(getattr(stat, 'st_ino', 0))
                and meta.get('size') == str(stat.st_size) and meta.get('mtime') == str(stat.st_mtime_ns))

    def open_recent(self, file, cancelled=lambda: False, messages=RECENT_MESSAGES, chunk=RECENT_BYTES):
        """The latest messages of a transcript, read from its end.

        The tail starts at a user message on the current branch, so its rows
        are the same rows the complete index ends with. Returns None when the
        tail would be the whole file.
        """
        file = Path(file).resolve()
        key = hashlib.sha256(str(file).encode()).hexdigest()
        stat = file.stat()
        recent = self.directory / (key + '-recent.jsonl')
        database = self.directory / (key + '-recent.sqlite')
        with self._lock:
            lock = self._locks.setdefault(key + '-recent', threading.Lock())
        from .transcript_worker import shared_worker
        worker = shared_worker()
        if worker is not None:
            with lock:
                tail_info = worker.scan_tail(
                    str(file), messages=messages, chunk=chunk, write_to=str(recent), cancelled=cancelled
                )
                if tail_info is not None:
                    if tail_info.get('full'):
                        return None
                    for suffix in ('', '-wal', '-shm'):
                        Path(str(database) + suffix).unlink(missing_ok=True)
                    snapshot = self._build(
                        recent, database, None, cancelled, pre_scan=tail_info.get('recent_scan')
                    )
                    from dataclasses import replace
                    snapshot = replace(
                        snapshot, partial=True, origin=str(file),
                        size=int(tail_info.get('size', stat.st_size)),
                        mtime_ns=int(tail_info.get('mtime_ns', stat.st_mtime_ns)),
                    )
                    if snapshot.count:
                        snapshot.warm((snapshot.count - 1) // PAGE_ROWS)
                        snapshot = replace(snapshot, focus_row=snapshot.count - 1)
                    return snapshot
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
                        if isinstance(entry, dict) and entry.get('id'):
                            entries[entry['id']] = (at, entry)
                            latest = entry['id']
                    at += len(line)
                counted, current, visited = 0, latest, set()
                while current in entries and current not in visited:
                    visited.add(current)
                    offset, entry = entries[current]
                    if entry.get('type') == 'message':
                        counted += 1
                        if counted >= messages and (entry.get('message') or {}).get('role') == 'user':
                            start = offset
                            break
                    current = entry.get('parentId')
                chunk = min(size, chunk * 4)
            with lock:
                source.seek(start)
                with recent.open('wb') as target:
                    target.write(header if header.endswith(b'\n') else header + b'\n')
                    target.write(source.read(size - start))
                for suffix in ('', '-wal', '-shm'):
                    Path(str(database) + suffix).unlink(missing_ok=True)
                snapshot = self._build(recent, database, None, cancelled)
        from dataclasses import replace
        snapshot = replace(snapshot, partial=True, origin=str(file), size=stat.st_size, mtime_ns=stat.st_mtime_ns)
        if snapshot.count:
            snapshot.warm((snapshot.count - 1) // PAGE_ROWS)
            snapshot = replace(snapshot, focus_row=snapshot.count - 1)
        return snapshot

    @staticmethod
    def same_tail(recent, complete):
        """True when the complete index ends with exactly the rows of recent."""
        start = complete.count - recent.count
        if start < 0:
            return False
        def rows(snapshot, first):
            with connect(snapshot.database) as db:
                return [(row['body'], row['logical'], row['continuation'], row['last']) for row in db.execute(
                    'SELECT body,logical,continuation,last FROM display WHERE seq>=? ORDER BY seq', (first,))]
        try:
            ours, theirs = rows(recent, 0), rows(complete, start)
        except sqlite3.Error:
            return False
        return len(ours) == len(theirs) and all(
            json.loads(zlib.decompress(a[0])) == json.loads(zlib.decompress(b[0])) and a[1:] == b[1:] for a, b in zip(ours, theirs))

    def discard(self, file):
        """Remove only derived data after its original session is deleted."""
        key = hashlib.sha256(str(Path(file).resolve()).encode()).hexdigest()
        database = self.directory / (key + '.sqlite')
        with self._lock:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:
            self.cache.discard(str(database))
            with self._lock:
                for key in [key for key in self._questions if key[0] == str(database)]:
                    del self._questions[key]
            for suffix in ('', '-wal', '-shm', '-recent.jsonl', '-recent.sqlite', '-recent.sqlite-wal', '-recent.sqlite-shm'):
                Path(str(database).removesuffix('.sqlite') + suffix if suffix.startswith('-recent') else str(database) + suffix).unlink(missing_ok=True)

    def _build(self, file, database, target_leaf, cancelled, *, pre_scan=None):
        db = connect(database)
        try:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('''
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
            ''')
            meta = dict(db.execute('SELECT key,value FROM meta'))
            previous_revision = int(meta.get('revision', 0))
            stat = file.stat()
            signature = str(getattr(stat, 'st_ino', 0))
            offset = int(meta.get('offset', 0))
            reset = meta.get('schema') != str(SCHEMA) or meta.get('identity') != signature or stat.st_size < offset
            from .transcript_worker import shared_worker
            # Fast path for an already up-to-date SQLite index: verify the 4KB tail
            # locally (<0.1ms) without an IPC round-trip or waiting for worker startup.
            fast_unchanged = False
            if (
                pre_scan is None
                and not reset
                and offset > 0
                and offset == stat.st_size
                and meta.get('size') == str(stat.st_size)
                and meta.get('mtime') == str(stat.st_mtime_ns)
            ):
                with file.open('rb') as source:
                    source.seek(max(0, offset - 4096))
                    if hashlib.sha256(source.read(min(offset, 4096))).hexdigest() == meta.get('tail'):
                        fast_unchanged = True
            scan = pre_scan
            if fast_unchanged:
                parsed, latest, cwd, tail = 0, meta.get('latest', ''), meta.get('cwd', str(file.parent)), meta.get('tail', '')
                subagent_owners, compaction_events = set(), set()
            elif scan is None:
                worker = shared_worker()
                if worker is not None:
                    expected_size = int(meta['size']) if 'size' in meta and not reset else None
                    expected_mtime = int(meta['mtime']) if 'mtime' in meta and not reset else None
                    scan = worker.scan_entries(
                        str(file),
                        offset=0 if reset else offset,
                        tail_hash='' if reset else meta.get('tail', ''),
                        expected_size=expected_size,
                        expected_mtime_ns=expected_mtime,
                        initial_cwd='' if reset else meta.get('cwd', str(file.parent)),
                        initial_latest='' if reset else meta.get('latest', ''),
                        cancelled=cancelled,
                    )
            if fast_unchanged:
                pass
            elif scan is not None:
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
            else:
                with file.open('rb') as source:
                    if offset and not reset:
                        source.seek(max(0, offset - 4096))
                        reset = hashlib.sha256(source.read(min(offset, 4096))).hexdigest() != meta.get('tail')
                        if stat.st_size == int(meta.get('size', -1)) and str(stat.st_mtime_ns) != meta.get('mtime'):
                            reset = True
                    if reset:
                        for table in INDEX_TABLES:
                            db.execute('DELETE FROM ' + table)
                        meta, offset = {}, 0
                    source.seek(offset)
                    parsed, latest, cwd = 0, meta.get('latest', ''), meta.get('cwd', str(file.parent))
                    subagent_owners, compaction_events = set(), set()
                    while True:
                        if cancelled():
                            raise Cancelled()
                        at = source.tell()
                        line = source.readline()
                        if not line:
                            break
                        try:
                            entry = json.loads(line)
                        except ValueError:
                            # Retry a partial append the next time the file changes.
                            if not line.endswith(b'\n'):
                                source.seek(at)
                                break
                            continue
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
                            wake = scheduled_wake_view(entry)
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
                                title = re.sub(r'\s+', ' ', title.strip()[:500]) or '、'.join(a.get('name', '') for a in attachments) or '…'
                            raw_data = entry.get('data')
                            data = raw_data if isinstance(raw_data, dict) else {}
                            raw_tool = message.get('toolCallId', '') if role == 'toolResult' else data.get('toolCallId', '') if entry.get('customType') in ('umeko-chatbox', 'umeko-subagent', 'umeko-subagent-link') else ''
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
                            db.execute('INSERT OR REPLACE INTO entries(id,parent,offset,length,kind,role,tool,omitted,eligible,tools,stop,error,title) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                                       (entry['id'], parent_id, at, len(line), entry_kind, role, tool, omitted, int(bool(receipt or vision) or role in ('user', 'assistant') and bool(text or thinking or tools)), int(tools), stop_reason, int(bool(error_message)), title))
                            latest = entry['id']
                    offset = source.tell()
                    source.seek(max(0, offset - 4096))
                    tail = hashlib.sha256(source.read(min(offset, 4096))).hexdigest()
            stat = file.stat()
            leaf = target_leaf or latest
            if meta and not parsed and meta.get('leaf') == leaf:
                return self._snapshot(file, database, meta, 0)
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
                if any(row['omitted'] for row in new):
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
                cursor = db.execute('''SELECT e.id FROM entries e JOIN branch b ON e.id=b.id WHERE e.eligible=1
                    AND NOT(e.tool LIKE 'umeko-compaction:%' AND EXISTS(
                        SELECT 1 FROM entries prior JOIN branch pb ON pb.id=prior.id WHERE prior.tool=e.tool AND prior.num<e.num))
                    AND NOT(e.stop='error' AND e.id IN (
                        SELECT edit.omitted FROM entries edit JOIN branch eb ON edit.id=eb.id
                        WHERE edit.omitted!='')) ORDER BY e.num''')
                db.executemany('INSERT INTO native(pos,id) VALUES(?,?)', enumerate(row[0] for row in cursor))
                rebuild = 0
            stable_rows = db.execute('SELECT COUNT(*) FROM display WHERE last_native<?', (rebuild,)).fetchone()[0] if append else 0
            # The index projects the last assistant group again even on a
            # simple append. Preserve its delegates if the new rows match.
            old_tail = db.execute('SELECT * FROM display WHERE seq>=? ORDER BY seq LIMIT 2', (stable_rows,)).fetchall() if append else ()
            db.execute('DELETE FROM display WHERE last_native>=?', (rebuild,))
            db.execute('DELETE FROM questions WHERE row >= (SELECT COUNT(*) FROM display)')
            db.execute('DELETE FROM subagents WHERE seq >= (SELECT COUNT(*) FROM display)')
            self._project(db, file, cwd, rebuild, cancelled)
            for old in old_tail:
                new_row = db.execute('SELECT * FROM display WHERE seq=?', (stable_rows,)).fetchone()
                if new_row is None or tuple(old) != tuple(new_row):
                    break
                stable_rows += 1
            count = db.execute('SELECT COUNT(*) FROM display').fetchone()[0]
            native_count = db.execute('SELECT COUNT(*) FROM native').fetchone()[0]
            question_count = db.execute('SELECT COUNT(*) FROM questions').fetchone()[0]
            values = {'schema': SCHEMA, 'identity': signature, 'offset': offset, 'size': stat.st_size, 'mtime': stat.st_mtime_ns,
                      'tail': tail, 'latest': latest, 'leaf': leaf, 'cwd': cwd, 'count': count, 'native_count': native_count,
                      'question_count': question_count, 'revision': previous_revision + 1,
                      'prefix_revision': previous_revision if append else -1, 'prefix_rows': stable_rows}
            db.executemany('INSERT OR REPLACE INTO meta VALUES(?,?)', ((k, str(v)) for k, v in values.items()))
            db.commit()
            return self._snapshot(file, database, values, parsed)
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _snapshot(self, file, database, meta, parsed):
        with connect(database) as db:
            metadata = tuple((sys.intern(row[0]), row[1], bool(row[2])) for row in db.execute('SELECT role,hint,continuation FROM display ORDER BY seq'))
            children = tuple((row[0], row[1]) for row in db.execute('SELECT seq,id FROM subagents ORDER BY seq'))
        return Snapshot(self, str(file), str(database), int(meta['revision']), int(meta['count']), int(meta['native_count']), int(meta['question_count']), meta.get('leaf', ''), parsed, int(meta['size']), int(meta['mtime']), row_metadata=metadata, subagent_rows=children,
                        prefix_revision=int(meta.get('prefix_revision', -1)), prefix_rows=int(meta.get('prefix_rows', 0)))

    def _project(self, db, file, cwd, start, cancelled):
        seq = db.execute('SELECT COUNT(*) FROM display').fetchone()[0]
        question = db.execute('SELECT COUNT(*) FROM questions').fetchone()[0]
        previous = db.execute('SELECT logical,role FROM display ORDER BY seq DESC LIMIT 1').fetchone()
        logical = previous['logical'] if previous else ''
        previous_role = previous['role'] if previous else ''
        prior = db.execute('SELECT e.tools,e.stop,e.kind FROM native n JOIN entries e ON e.id=n.id WHERE n.pos=?', (start - 1,)).fetchone()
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
                for key_slice, entry in zip(native_slices, compact_native):
                    prefetched[key_slice] = entry
                dep_slices = []
                dep_seen = set(prefetched)
                for entry in compact_native:
                    if not isinstance(entry, dict):
                        continue
                    msg = entry.get('message')
                    content = msg.get('content', []) if isinstance(msg, dict) else []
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
                        for key_slice, entry in zip(dep_slices, compact_deps):
                            prefetched[key_slice] = entry
        def read(source, value):
            key_slice = (int(value['offset']), int(value['length']))
            cached = prefetched.get(key_slice)
            if cached is not None:
                return cached
            source.seek(value['offset'])
            return json.loads(source.read(value['length']))
        with file.open('rb') as source:
            def flush():
                nonlocal seq, question, group, weight
                if not group:
                    return
                calls = []
                for entry in group:
                    if not isinstance(entry, dict):
                        continue
                    msg = entry.get('message')
                    content = msg.get('content', []) if isinstance(msg, dict) else []
                    if isinstance(content, list):
                        calls.extend(c['id'] for c in content if isinstance(c, dict) and c.get('type') == 'toolCall' and isinstance(c.get('id'), str))
                dependencies = []
                for entry in group:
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
                messages, _ = present(group + dependencies, cwd, active_compactions=None)
                for row in ChatModel.project(messages):
                    row_start = seq
                    for part, value in enumerate(display_fragments(row)):
                        hint = estimated_height(value)
                        continuation = group_continuation or part > 0
                        body = zlib.compress(json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode(), 1)
                        db.execute('INSERT INTO display VALUES(?,?,?,?,?,?,?,?,?)', (seq, first, last, row['role'], hint, body, logical, int(continuation), 1))
                        db.executemany('INSERT OR IGNORE INTO subagents VALUES(?,?)', ((seq, child) for child in unfinished_children(value)))
                        if seq and continuation:
                            db.execute('UPDATE display SET last=0 WHERE seq=? AND logical=?', (seq - 1, logical))
                        seq += 1
                    if row['role'] == 'user':
                        title = re.sub(r'\s+', ' ', row.get('text', '').strip()[:500]) or '、'.join(a.get('name', '') for a in row.get('attachments', [])) or '…'
                        db.execute('INSERT INTO questions VALUES(?,?,?)', (question, row_start, title))
                        question += 1
                group, weight = [], 0
            for value in rows:
                if cancelled():
                    raise Cancelled()
                merge = bool(previous_role == value['role'] == 'assistant' and not previous_notice and value['kind'] != 'custom'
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
                previous_role, has_tools, stop = value['role'], bool(value['tools']) if not merge else has_tools or bool(value['tools']), value['stop']
                previous_notice = value['kind'] == 'custom'
            flush()
