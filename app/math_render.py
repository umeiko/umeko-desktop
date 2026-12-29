"""TeX formulas in chat replies, rendered as images.

A resident Node process (runtime/math-service.mjs, MathJax 4) turns TeX into
SVG; worker threads draw the SVG into a QImage in the current text colour and
device pixel ratio. Visible QML receives PNG data URLs, so Qt can load images
on its render thread without calling Python. Prepared history keeps short
references to the finished images.
"""
import base64
import hashlib
from html import escape
import json
import logging
import math
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import SimpleQueue

import shiboken6
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QRectF, QTimer, Qt, Property, Signal, Slot
from PySide6.QtGui import QColor, QFont, QFontMetrics, QFontMetricsF, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

_log = logging.getLogger(__name__)
URL_PREFIX = 'image://umath/'  # short references in prepared history and copy documents
PNG_PREFIX = 'data:image/png;umath='
CREATE_NO_WINDOW = 0x08000000 if os.name == 'nt' else 0
IMAGE_BYTES = 96 * 1024 * 1024
DISK_CACHE_BYTES = 64 * 1024 * 1024
IDLE_TIMEOUT_SECONDS = 180.0
OBJECT_CHARACTER = '\ufffc'.encode('utf-16-le')
# V8 grows its heap lazily: 5,008 real formulas left an unlimited service at
# 330 MB. A 256 MB old space keeps it near 230 MB at the same speed; 64 and
# 128 MB save more memory but render about 25% slower.
HEAP_LIMIT_MB = 256
# A request whose service exits this many times is answered with an error, so
# one formula that crashes Node cannot restart it forever.
MAX_ATTEMPTS = 2
IMAGE_TAG = re.compile(r'<img\b[^>]*\bsrc="image://umath/([^"]+)"[^>]*>', re.I)


def service_script():
    """The bundled service ships in the application's own runtime folder, never in a Pi kernel."""
    root = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1]))
    script = root / 'runtime/math-service.mjs'
    return script if script.is_file() else None


class MathService:
    """One Node process for all callers. Requests carry ids, so the GUI thread and
    the paging workers can ask at the same time. If the process exits, it is
    started again and every unanswered request is sent again. When idle for
    `idle_timeout` seconds with no pending requests, the child is stopped cleanly
    to release V8 memory and transparently restarted on the next request."""

    def __init__(self, command, env=None, assign=None, idle_timeout=IDLE_TIMEOUT_SECONDS):
        self.command, self.env, self.assign = command, env, assign
        self.idle_timeout = float(idle_timeout) if idle_timeout else 0.0
        self.lock = threading.Lock()        # pending map and process handle
        self.outgoing = SimpleQueue()
        self.writer = None
        self.process = None
        self.pending = {}
        self.next_id = 0
        self.restarts = 0
        self.idle_stops = 0
        self.closed = False
        self._idle_timer = None
        self._idle_gen = 0

    def _cancel_idle_locked(self):
        self._idle_gen += 1
        timer, self._idle_timer = self._idle_timer, None
        if timer is not None:
            timer.cancel()

    def _arm_idle_locked(self):
        if self.closed or self.idle_timeout <= 0 or self.process is None or self.pending:
            return
        self._cancel_idle_locked()
        gen = self._idle_gen
        expected = self.process
        timer = threading.Timer(self.idle_timeout, self._on_idle, args=(gen, expected))
        timer.daemon = True
        self._idle_timer = timer
        timer.start()

    def _on_idle(self, gen, expected):
        with self.lock:
            if self.closed or self._idle_gen != gen or self.process is not expected or self.pending:
                return
            process, self.process = self.process, None
            self._idle_timer = None
            self.idle_stops += 1
        _log.info('math service idle for %.0fs; stopping child to reclaim memory', self.idle_timeout)
        try:
            if process.stdin:
                process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass

    def _start_locked(self):
        try:
            self.process = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW, env=self.env)
        except OSError:
            _log.warning('could not start the formula service', exc_info=True)
            return False
        if self.writer is None:
            self.writer = threading.Thread(target=self._write, daemon=True, name='math-service-writer')
            self.writer.start()
        if self.assign:
            try:
                self.assign(self.process)
            except Exception:  # a missing job object must not stop formulas
                _log.debug('math service job assignment failed', exc_info=True)
        threading.Thread(target=self._read, args=(self.process,), daemon=True, name='math-service-reader').start()
        return True

    def _read(self, process):
        with process.stdout:
            for line in process.stdout:
                try:
                    reply = json.loads(line)
                except ValueError:
                    continue
                with self.lock:
                    entry = self.pending.pop(reply.get('id'), None)
                    if not self.pending and self.process is process:
                        self._arm_idle_locked()
                if entry:
                    entry[1](reply)
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        try:
            process.stdin.close()
        except OSError:
            pass  # a buffered write can still see the closed pipe
        failed = []
        with self.lock:
            if self.process is not process or self.closed:
                return
            self.process = None
            for request_id, entry in list(self.pending.items()):
                entry[2] += 1
                if entry[2] >= MAX_ATTEMPTS:
                    failed.append(self.pending.pop(request_id))
            if self.pending:
                self.restarts += 1
                _log.warning('math service exited; restarting with %d pending formulas', len(self.pending))
                if self._start_locked():
                    for request_id, (payload, _callback, _attempts) in self.pending.items():
                        self.outgoing.put((self.process, request_id, payload))
                else:
                    failed.extend(self.pending.values())
                    self.pending.clear()
        for _payload, callback, _attempts in failed:
            callback({'error': 'service exited'})

    def _write(self):
        # A full pipe must never block the GUI or a history paging thread.
        while (entry := self.outgoing.get()) is not None:
            process, request_id, payload = entry
            with self.lock:
                if self.closed:
                    return
                if process is not self.process:
                    continue
            try:
                line = (json.dumps(dict(payload, id=request_id), ensure_ascii=False) + '\n').encode('utf-8')
                process.stdin.write(line)
                process.stdin.flush()
            except (OSError, ValueError):
                pass  # the reader sees the exit and resends

    def request(self, payload, callback):
        with self.lock:
            if self.closed:
                return
            self._cancel_idle_locked()
            # The reader owns recovery until it has drained the replies and
            # transferred pending requests, even if the child has exited.
            if self.process is not None or self._start_locked():
                self.next_id += 1
                self.pending[self.next_id] = [payload, callback, 0]
                self.outgoing.put((self.process, self.next_id, payload))
                return
        callback({'error': 'service unavailable'})

    def start(self):
        with self.lock:
            if not self.closed and self.process is None:
                if self._start_locked() and not self.pending:
                    self._arm_idle_locked()

    def close(self):
        with self.lock:
            self.closed = True
            self._cancel_idle_locked()
            process, self.process = self.process, None
            self.pending.clear()
            if self.writer is not None:
                self.outgoing.put(None)
        if process and process.poll() is None:
            process.kill()


def render_svg(svg, width, height, depth, color, dpr, lift):
    """Draws the formula into a transparent image whose middle is `lift` pixels
    above the formula's own baseline.

    Qt draws an AlignMiddle inline object centred on its line box (qtextlayout.cpp
    QTextLine::layout_helper and qquicktextnodeengine.cpp addTextObject, Qt 6.10),
    so the formula lands on the text baseline when the image's middle sits as
    far above that baseline as the middle of the line box. The formula is
    `height` tall and `depth` of it hangs below its baseline; the image pads it
    on one side and returns (image, width, image height, top padding)."""
    above, below = height - depth, depth
    # Formula top above and bottom below the image middle, before padding.
    up, down = above - lift, below + lift
    half = max(up, down, 0.5)
    total = max(math.ceil(2 * half - 1e-6), 1)
    top = total / 2 - up
    logical_width = max(1, math.ceil(width - 1e-6))
    image = QImage(max(1, round(logical_width * dpr)), max(1, round(total * dpr)), QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    renderer = QSvgRenderer(QByteArray(svg.replace('currentColor', color).encode('utf-8')))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    renderer.render(painter, QRectF(0, top * dpr, width * dpr, height * dpr))
    painter.end()
    image.setDevicePixelRatio(dpr)
    return image, logical_width, total, top


def formula_key(name):
    if name.startswith(URL_PREFIX):
        return name[len(URL_PREFIX):]
    if name.startswith(PNG_PREFIX):
        end = name.find(';', len(PNG_PREFIX))
        if end != -1:
            return name[len(PNG_PREFIX):end]
    return ''


def png_bytes(image):
    output = QBuffer()
    output.open(QIODevice.WriteOnly)
    if not image.save(output, 'PNG'):
        raise ValueError('could not encode formula image')
    return bytes(output.data())


def png_url_from_bytes(raw, key):
    return PNG_PREFIX + key + ';base64,' + base64.b64encode(raw).decode('ascii')


def png_url(image, key):
    return png_url_from_bytes(png_bytes(image), key)


def image_tag(entry, *, embedded=False):
    """The rich text tag of a formula image, including the alignment font size."""
    return ('<img src="%s" width="%d" height="%d" style="vertical-align: middle; font-size:%dpx;" />'
            % (entry['url' if embedded else 'src'], entry['w'], entry['h'], entry['f']))


def recolored(image, color):
    """The same formula in one colour (selected text): keeps the shape's alpha."""
    result = image.copy()
    painter = QPainter(result)
    painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
    painter.fillRect(result.rect(), QColor(color))
    painter.end()
    result.setDevicePixelRatio(image.devicePixelRatio())
    return result


class ImageCache:
    def __init__(self, limit=IMAGE_BYTES):
        self.limit, self.size = limit, 0
        self.images = OrderedDict()
        self.lock = threading.Lock()

    def get(self, key):
        with self.lock:
            entry = self.images.get(key)
            if entry is not None:
                self.images.move_to_end(key)
            return entry

    def put(self, key, entry):
        with self.lock:
            old = self.images.pop(key, None)
            if old is not None:
                self.size -= old['bytes']
            self.images[key] = entry
            self.size += entry['bytes']
            while self.size > self.limit and len(self.images) > 1:
                _key, dropped = self.images.popitem(last=False)
                self.size -= dropped['bytes']


class FormulaDiskCache:
    """Bounded persistent SQLite (WAL) cache for MathJax SVGs and rasterized PNGs.

    Always accessed from worker threads (never on the GUI thread), so historical
    sessions render formulas immediately after restart without spawning Node.
    """

    def __init__(self, path, limit_bytes=DISK_CACHE_BYTES, prune_interval=32):
        self.path = Path(path)
        self.limit_bytes = max(4096, int(limit_bytes))
        self.prune_interval = max(1, int(prune_interval))
        self.lock = threading.Lock()
        self._conn = None
        self._disabled = False
        self._writes = 0

    def _connect_locked(self):
        if self._disabled:
            return None
        if self._conn is not None:
            return self._conn
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.path), timeout=5.0, check_same_thread=False)
            conn.execute('PRAGMA journal_mode=WAL')
            conn.execute('PRAGMA synchronous=NORMAL')
            conn.execute('PRAGMA temp_store=MEMORY')
            conn.execute(
                'CREATE TABLE IF NOT EXISTS svgs ('
                'source_key TEXT PRIMARY KEY, svg TEXT NOT NULL, width REAL NOT NULL, '
                'height REAL NOT NULL, depth REAL NOT NULL, bytes INTEGER NOT NULL, '
                'accessed_at INTEGER NOT NULL)'
            )
            conn.execute('CREATE INDEX IF NOT EXISTS idx_svgs_accessed ON svgs(accessed_at)')
            conn.execute(
                'CREATE TABLE IF NOT EXISTS images ('
                'key TEXT PRIMARY KEY, w INTEGER NOT NULL, h INTEGER NOT NULL, '
                'f INTEGER NOT NULL, dpr REAL NOT NULL, png BLOB NOT NULL, '
                'bytes INTEGER NOT NULL, accessed_at INTEGER NOT NULL)'
            )
            conn.execute('CREATE INDEX IF NOT EXISTS idx_images_accessed ON images(accessed_at)')
            conn.commit()
            self._conn = conn
            return conn
        except (sqlite3.Error, OSError):
            _log.warning('formula disk cache unavailable at %s', self.path, exc_info=True)
            self._disabled = True
            return None

    def _touch_now(self):
        return time.time_ns()

    def get_image(self, key):
        with self.lock:
            conn = self._connect_locked()
            if conn is None:
                return None
            try:
                row = conn.execute(
                    'SELECT w, h, f, dpr, png FROM images WHERE key = ?', (key,)
                ).fetchone()
                if row is None:
                    return None
                conn.execute('UPDATE images SET accessed_at = ? WHERE key = ?', (self._touch_now(), key))
                conn.commit()
                return {'w': row[0], 'h': row[1], 'f': row[2], 'dpr': row[3], 'png': bytes(row[4])}
            except sqlite3.Error:
                return None

    def put_image(self, key, w, h, f, dpr, raw_png):
        with self.lock:
            conn = self._connect_locked()
            if conn is None:
                return
            try:
                now = self._touch_now()
                size = len(raw_png) + len(key) + 32
                conn.execute(
                    'INSERT OR REPLACE INTO images (key, w, h, f, dpr, png, bytes, accessed_at) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                    (key, int(w), int(h), int(f), float(dpr), sqlite3.Binary(raw_png), size, now),
                )
                self._writes += 1
                if self._writes >= self.prune_interval:
                    self._writes = 0
                    self._prune_locked(conn)
                conn.commit()
            except sqlite3.Error:
                pass

    def get_svg(self, source_key):
        with self.lock:
            conn = self._connect_locked()
            if conn is None:
                return None
            try:
                row = conn.execute(
                    'SELECT svg, width, height, depth FROM svgs WHERE source_key = ?', (source_key,)
                ).fetchone()
                if row is None:
                    return None
                conn.execute('UPDATE svgs SET accessed_at = ? WHERE source_key = ?', (self._touch_now(), source_key))
                conn.commit()
                return {'svg': row[0], 'width': row[1], 'height': row[2], 'depth': row[3]}
            except sqlite3.Error:
                return None

    def put_svg(self, source_key, reply):
        svg = reply.get('svg')
        if not svg:
            return
        with self.lock:
            conn = self._connect_locked()
            if conn is None:
                return
            try:
                now = self._touch_now()
                size = len(svg.encode('utf-8')) + len(source_key) + 32
                conn.execute(
                    'INSERT OR REPLACE INTO svgs (source_key, svg, width, height, depth, bytes, accessed_at) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?)',
                    (source_key, svg, float(reply['width']), float(reply['height']), float(reply['depth']), size, now),
                )
                self._writes += 1
                if self._writes >= self.prune_interval:
                    self._writes = 0
                    self._prune_locked(conn)
                conn.commit()
            except sqlite3.Error:
                pass

    def _prune_locked(self, conn):
        svg_total = conn.execute('SELECT COALESCE(SUM(bytes), 0) FROM svgs').fetchone()[0]
        img_total = conn.execute('SELECT COALESCE(SUM(bytes), 0) FROM images').fetchone()[0]
        total = svg_total + img_total
        if total <= self.limit_bytes:
            return
        target = int(self.limit_bytes * 0.8)
        # Evict oldest PNGs first (re-rasterizable from SVGs), then oldest SVGs.
        for table, pk in (('images', 'key'), ('svgs', 'source_key')):
            if total <= target:
                break
            rows = conn.execute(f'SELECT {pk}, bytes FROM {table} ORDER BY accessed_at ASC').fetchall()
            drop = []
            for item_key, item_bytes in rows:
                if total <= target:
                    break
                drop.append((item_key,))
                total -= item_bytes
            if drop:
                conn.executemany(f'DELETE FROM {table} WHERE {pk} = ?', drop)

    def total_bytes(self):
        with self.lock:
            conn = self._connect_locked()
            if conn is None:
                return 0
            try:
                s = conn.execute('SELECT COALESCE(SUM(bytes), 0) FROM svgs').fetchone()[0]
                i = conn.execute('SELECT COALESCE(SUM(bytes), 0) FROM images').fetchone()[0]
                return int(s + i)
            except sqlite3.Error:
                return 0

    def close(self):
        with self.lock:
            conn, self._conn = self._conn, None
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass


class MathRenderer(QObject):
    """Shared by QML (table) and the paging workers (wait_table)."""
    revisionChanged = Signal()
    styleChanged = Signal()
    _landed = Signal()

    # One drawing thread: QtSvg drawing holds the Python lock, so two threads
    # drew the 5,008 test formulas 11% slower than one.
    def __init__(self, command=None, env=None, assign=None, workers=1, parent=None,
                 cache_path=None, disk_limit_bytes=DISK_CACHE_BYTES, idle_timeout=IDLE_TIMEOUT_SECONDS):
        super().__init__(parent)
        self.service = MathService(command, env, assign, idle_timeout=idle_timeout) if command else None
        self.disk_cache = FormulaDiskCache(cache_path, limit_bytes=disk_limit_bytes) if cache_path else None
        self.cache = ImageCache()
        self.selected = ImageCache(8 * 1024 * 1024)
        self.svgs = OrderedDict()   # (tex, display, em, ex, family) -> Node reply
        self.sources = {}           # key -> (tex, display): copy and restyling read the source from the image name
        self.failed = set()
        self.inflight = {}
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(workers, thread_name_prefix='math-render')
        self._revision = 0
        self._style_revision = 0
        self.trace_log = []
        self._style = {'color': '#1f2420', 'family': QFont().family(), 'px': 13, 'dpr': 1.0}
        self._metrics = {}
        # Many images can land at once (a history batch); QML hears about them
        # at most once per frame.
        self._coalesce = QTimer(self)
        self._coalesce.setSingleShot(True)
        self._coalesce.setInterval(16)
        self._coalesce.timeout.connect(self._bump)
        self._landed.connect(self._coalesce.start, Qt.QueuedConnection)

    # ---- style ---------------------------------------------------------------
    def _line_middle(self, family, px):
        """(lift, image font size): where a text line's middle sits above its
        baseline, and the font that keeps formula images centred on it.

        A line of text alone is centred (ascent - descent) / 2 above the baseline.
        Every formula image is padded to be symmetric about that height, and its
        character format gets a font whose x-height makes QTextDocumentLayout
        report the same symmetric extent ((H + xHeight / 2) / 2 above the
        baseline), so no image moves the line's middle and every formula on any
        line shares one baseline with the text."""
        key = family, px, 'middle'
        value = self._metrics.get(key)
        if value is None:
            font = QFont(family)
            font.setPixelSize(max(1, int(px)))
            metrics = QFontMetricsF(font)
            lift = (metrics.ascent() - metrics.descent()) / 2
            # x-height / 2 must equal 2 * lift; take the closest available size.
            sizes = [(abs(self._x_height(family, size) - 4 * lift), size) for size in range(1, 241)]
            value = self._metrics[key] = (lift, min(sizes)[1])
        return value

    def _x_height(self, family, px):
        key = family, px
        value = self._metrics.get(key)
        if value is None:
            font = QFont(family)
            font.setPixelSize(max(1, int(px)))
            value = self._metrics[key] = QFontMetrics(font).xHeight()
        return value

    @Slot(str, str, int, float)
    def setStyle(self, color, family, px, dpr):
        style = {'color': QColor(color).name(), 'family': family, 'px': int(px), 'dpr': round(float(dpr), 3)}
        if style != self._style:
            self._style = style
            self._style_revision += 1
            self.styleChanged.emit()

    def style(self):
        return dict(self._style)

    def _with(self, px=0, color=''):
        style = dict(self._style)
        if px:
            style['px'] = int(px)
        if color:
            style['color'] = QColor(color).name()
        return style

    @Property(int, notify=styleChanged)
    def styleRevision(self):
        return self._style_revision

    @Property(int, notify=revisionChanged)
    def revision(self):
        return self._revision

    def _bump(self):
        self._revision += 1
        self.revisionChanged.emit()

    # ---- rendering -------------------------------------------------------------
    @staticmethod
    def key(tex, display, color, dpr, em, ex, family):
        """Image name; display formulas start with "d" so layout can centre them."""
        raw = json.dumps([tex, bool(display), color, dpr, em, ex, family], ensure_ascii=False)
        return ('d' if display else 'i') + hashlib.sha1(raw.encode('utf-8')).hexdigest()

    def _entry(self, tex, display, style):
        px = style['px']
        ex = self._x_height(style['family'], px)
        key = self.key(tex, display, style['color'], style['dpr'], px, ex, style['family'])
        return key, px, ex

    @staticmethod
    def source_key(tex, display, em, ex, family):
        raw = json.dumps([tex, bool(display), em, ex, family], ensure_ascii=False)
        return ('d' if display else 'i') + hashlib.sha1(raw.encode('utf-8')).hexdigest()

    def ensure(self, tex, display, style=None, done=None):
        """Cached image entry or None after queueing the work. `done(entry or None)` runs on a worker."""
        style = style or self._style
        key, em, ex = self._entry(tex, display, style)
        entry = self.cache.get(key)
        if entry is not None or key in self.failed or (self.service is None and self.disk_cache is None):
            if done:
                done(entry)
            return entry
        with self.lock:
            waiters = self.inflight.get(key)
            if waiters is not None:
                if done:
                    waiters.append(done)
                return None
            self.inflight[key] = [done] if done else []
        source = (tex, bool(display), em, ex, style['family'])
        skey = self.source_key(tex, display, em, ex, style['family'])
        color, dpr = style['color'], style['dpr']

        def deliver(result):
            with self.lock:
                waiters = self.inflight.pop(key, [])
            for waiter in waiters:
                if waiter:
                    waiter(result)
            try:
                self._landed.emit()
            except RuntimeError:
                pass

        def finish(reply):
            result = None
            try:
                if 'error' in reply:
                    self.failed.add(key)
                else:
                    lift, font_px = self._line_middle(style['family'], style['px'])
                    image, w, h, top = render_svg(reply['svg'], reply['width'], reply['height'], reply['depth'], color, dpr, lift)
                    raw_png = png_bytes(image)
                    url = png_url_from_bytes(raw_png, key)
                    result = {'key': key, 'src': URL_PREFIX + key, 'url': url, 'w': w, 'h': h, 'f': font_px,
                              'image': image, 'bytes': image.sizeInBytes() + len(url)}
                    self.sources[key] = (tex, bool(display))
                    self.cache.put(key, result)
                    if self.disk_cache is not None:
                        self.disk_cache.put_image(key, w, h, font_px, dpr, raw_png)
            except Exception:
                self.failed.add(key)
                _log.warning('formula image failed', exc_info=True)
            deliver(result)

        def request_from_service():
            if self.service is None:
                deliver(None)
                return
            def on_reply(reply):
                if 'error' not in reply:
                    self.svgs[source] = reply
                    while len(self.svgs) > 20000:
                        self.svgs.popitem(last=False)
                    if self.disk_cache is not None:
                        self.disk_cache.put_svg(skey, reply)
                self.pool.submit(finish, reply)
            self.service.request({'tex': tex, 'display': bool(display), 'em': em, 'ex': ex, 'family': style['family']}, on_reply)

        reply = self.svgs.get(source)
        if reply is not None:
            self.pool.submit(finish, reply)
            return None

        if self.disk_cache is not None:
            def lookup_disk():
                cached_img = self.disk_cache.get_image(key)
                if cached_img is not None:
                    image = QImage()
                    if image.loadFromData(cached_img['png'], 'PNG'):
                        image.setDevicePixelRatio(cached_img['dpr'])
                        url = png_url_from_bytes(cached_img['png'], key)
                        result = {
                            'key': key, 'src': URL_PREFIX + key, 'url': url,
                            'w': cached_img['w'], 'h': cached_img['h'], 'f': cached_img['f'],
                            'image': image, 'bytes': image.sizeInBytes() + len(url),
                        }
                        self.sources[key] = (tex, bool(display))
                        self.cache.put(key, result)
                        deliver(result)
                        return
                cached_svg = self.disk_cache.get_svg(skey)
                if cached_svg is not None:
                    self.svgs[source] = cached_svg
                    while len(self.svgs) > 20000:
                        self.svgs.popitem(last=False)
                    finish(cached_svg)
                    return
                request_from_service()
            self.pool.submit(lookup_disk)
            return None

        request_from_service()
        return None

    @staticmethod
    def _span_key(span):
        return ('D' if span.get('display') else 'I') + str(span.get('tex', ''))

    @Slot('QVariantList', int, str, result='QVariantMap')
    def table(self, spans, px=0, color=''):
        """Formula table for markdown.js forQt: ready images only; the rest is queued."""
        style = self._with(px, color)
        result = {}
        for span in spans:
            tex, display = str(span.get('tex', '')), bool(span.get('display'))
            entry = self.ensure(tex, display, style)
            if entry is not None:
                result[self._span_key(span)] = {'src': entry['url'], 'w': entry['w'], 'h': entry['h'], 'f': entry['f']}
            elif self._entry(tex, display, style)[0] in self.failed:
                result[self._span_key(span)] = None  # known: stays as source for good
        return result

    @Slot(str, int, str, result='QVariantMap')
    def restyle(self, html, px=0, color=''):
        """Prepared history HTML with every formula image in the current colour,
        font size and scale. Images that are not ready yet keep their previous
        picture and are queued; `missing` tells QML to try again when they land."""
        style = self._with(px, color)
        missing = False

        def replace(match):
            nonlocal missing
            key = match.group(1)
            source = self.sources.get(key)
            if source is None:
                return ''
            entry = self.ensure(source[0], source[1], style)
            if entry is None:
                if self._entry(source[0], source[1], style)[0] not in self.failed:
                    missing = True
                previous = self.cache.get(key)
                return image_tag(previous, embedded=True) if previous else escape(self.source_text(URL_PREFIX + key))
            return image_tag(entry, embedded=True)
        return {'html': IMAGE_TAG.sub(replace, html), 'missing': missing}

    def retag(self, html):
        """QTextDocument.toHtml keeps a formula image's size but not its alignment
        font; write the complete tags back."""
        def replace(match):
            entry = self.cache.get(match.group(1))
            return image_tag(entry) if entry is not None else match.group(0)
        return IMAGE_TAG.sub(replace, html)

    def wait_table(self, spans, timeout, style=None, *, cancelled=None):
        """Worker-thread version: waits until every formula is finished, cancelled, or `timeout` passes."""
        style = style or dict(self._style)
        unique = {self._span_key(span): span for span in spans}
        if not unique or (cancelled is not None and cancelled()):
            return {}, not unique
        left = threading.Semaphore(0)
        for span in unique.values():
            self.ensure(str(span.get('tex', '')), bool(span.get('display')), style, done=lambda _entry: left.release())
        deadline = time.monotonic() + max(0.0, float(timeout))
        missing = 0
        for _span in unique.values():
            acquired = False
            while True:
                if cancelled is not None and cancelled():
                    return {}, False
                if left.acquire(blocking=False):
                    acquired = True
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0.0:
                    break
                if left.acquire(timeout=min(0.02, remaining)):
                    acquired = True
                    break
            if not acquired:
                missing += 1
        table = {}
        for name, span in unique.items():
            entry = self.cache.get(self._entry(str(span.get('tex', '')), bool(span.get('display')), style)[0])
            if entry is not None:
                table[name] = {'src': entry['src'], 'w': entry['w'], 'h': entry['h'], 'f': entry['f']}
        if missing:
            _log.info('formula images not ready after %.1fs: %d of %d stay as source', timeout, missing, len(unique))
        return table, not missing

    # ---- development trace (UMEKO_MATH_TRACE=1): what each text block showed ----
    @Property(bool, constant=True)
    def tracing(self):
        return bool(os.environ.get('UMEKO_MATH_TRACE'))

    @Slot(int, int, str)
    def trace(self, message, block, states):
        self.trace_log.append((time.perf_counter(), message, block, states))

    @Slot()
    def warm(self):
        if self.service is not None:
            self.service.start()

    # ---- copy ------------------------------------------------------------------
    def source_text(self, name):
        source = self.sources.get(formula_key(name))
        if source is None:
            return None
        tex, display = source
        return ('$$' + tex.strip() + '$$') if display else ('$' + tex.strip() + '$')

    def selected_url(self, name, color):
        key = formula_key(name)
        variant = (key, color)
        ready = self.selected.get(variant)
        if ready is not None:
            return ready['url']
        entry = self.cache.get(key)
        if entry is None:
            return None
        url = png_url(recolored(entry['image'], color), key)
        self.selected.put(variant, {'url': url, 'bytes': len(url)})
        return url

    def image_sources(self, document):
        """[(position, LaTeX source)] for each formula image in a QTextDocument."""
        found = []
        block = document.begin()
        while block.isValid():
            iterator = block.begin()
            while not iterator.atEnd():
                fragment = iterator.fragment()
                if fragment.isValid() and fragment.charFormat().isImageFormat():
                    text = self.source_text(fragment.charFormat().toImageFormat().name())
                    if text is not None:
                        for offset in range(fragment.length()):
                            found.append((fragment.position() + offset, text))
                iterator += 1
            block = block.next()
        return found

    @Slot(QObject, result='QVariantList')
    def imageSources(self, quick_document):
        document = quick_document.textDocument() if hasattr(quick_document, 'textDocument') else quick_document
        return [{'pos': pos, 'text': text} for pos, text in self.image_sources(document)]

    def close(self):
        if self.service is not None:
            self.service.close()
        self.pool.shutdown(wait=False, cancel_futures=True)
        if self.disk_cache is not None:
            self.disk_cache.close()


def restore(raw, sources, start=0):
    """Decodes a UTF-16-LE slice that begins at document position `start`,
    replacing formula object characters (U+FFFC) with their LaTeX source.
    Positions are UTF-16 code units, like QTextDocument positions."""
    pieces, last = [], 0
    for pos, source in sources:
        index = pos - start
        if 0 <= index and index * 2 + 2 <= len(raw) and raw[index * 2:index * 2 + 2] == OBJECT_CHARACTER:
            before = raw[last * 2:index * 2].decode('utf-16-le', errors='surrogatepass')
            # markdown.js may put a hair space before a formula image.
            pieces.append(before[:-1] if before.endswith('\u200a') else before)
            pieces.append(source)
            last = index + 1
    pieces.append(raw[last * 2:].decode('utf-16-le', errors='surrogatepass'))
    return ''.join(pieces)


def formula_images(document, start=0, end=None):
    """(position, image format) of each formula image in [start, end)."""
    found = []
    block = document.findBlock(start)
    while block.isValid() and (end is None or block.position() < end):
        if '\ufffc' in block.text():
            iterator = block.begin()
            while not iterator.atEnd():
                fragment = iterator.fragment()
                style = fragment.charFormat()
                if style.isImageFormat() and formula_key(style.toImageFormat().name()):
                    for offset in range(fragment.length()):
                        position = fragment.position() + offset
                        if position >= start and (end is None or position < end):
                            found.append((position, style))
                iterator += 1
        block = block.next()
    return found


class FormulaSelection(QObject):
    """Where the selected formula images of a TextEdit are, so QML can draw them
    again in the selection text colour. Qt draws selected inline images with a
    half-transparent selection tint, which leaves dark formulas dark."""
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._quick = self._document = None
        self._start = self._end = 0
        self._color = QColor('#ffffff')
        self._rects = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._update)

    def get_document(self):
        return self._quick

    def set_document(self, quick):
        if quick is self._quick:
            return
        if self._document is not None and shiboken6.isValid(self._document):
            self._document.contentsChanged.disconnect(self._schedule)
            self._document.documentLayout().documentSizeChanged.disconnect(self._schedule)
        self._quick = quick
        self._document = quick.textDocument() if quick else None
        if self._document is not None:
            self._document.contentsChanged.connect(self._schedule)
            self._document.documentLayout().documentSizeChanged.connect(self._schedule)
        self._schedule()

    document = Property(QObject, get_document, set_document, notify=changed)

    def get_start(self):
        return self._start

    def set_start(self, value):
        if value != self._start:
            self._start = value
            self._schedule()

    selectionStart = Property(int, get_start, set_start, notify=changed)

    def get_end(self):
        return self._end

    def set_end(self, value):
        if value != self._end:
            self._end = value
            self._schedule()

    selectionEnd = Property(int, get_end, set_end, notify=changed)

    def get_color(self):
        return self._color

    def set_color(self, value):
        if QColor(value) != self._color:
            self._color = QColor(value)
            self._schedule()

    color = Property(QColor, get_color, set_color, notify=changed)
    rects = Property('QVariantList', lambda self: self._rects, notify=changed)

    @Slot()
    def _schedule(self, *_args):
        if self._rects or self._start != self._end:
            self._timer.start()

    @Slot()
    def _update(self):
        rects = []
        document = self._document
        if document is not None and shiboken6.isValid(document) and self._start < self._end:
            layout = document.documentLayout()
            for position, style in formula_images(document, self._start, self._end):
                block = document.findBlock(position)
                lines = block.layout()
                line = lines.lineForTextPosition(position - block.position())
                if not line.isValid():
                    continue
                x = line.cursorToX(position - block.position())
                x = x[0] if isinstance(x, tuple) else x
                image = style.toImageFormat()
                url = shared().selected_url(image.name(), self._color.name())
                if not url:
                    continue
                width, height = image.width(), image.height()
                # Qt Quick centres an AlignMiddle image on its line box
                # (qquicktextnodeengine.cpp, addTextObject).
                frame = layout.blockBoundingRect(block)
                rects.append({'x': frame.x() + x, 'y': frame.y() + line.y() + (line.ascent() + line.descent() - height) / 2,
                              'w': width, 'h': height, 'src': url})
        if rects != self._rects:
            self._rects = rects
            self.changed.emit()


_shared = None
_shared_lock = threading.Lock()


def close_shared():
    """Close the process-wide shared MathRenderer (if created) so SQLite/Node handles release cleanly."""
    global _shared
    with _shared_lock:
        renderer, _shared = _shared, None
    if renderer is not None:
        renderer.close()


def shared():
    """The application's renderer; created on first use, the process starts at the first formula."""
    global _shared
    with _shared_lock:
        if _shared is None:
            command = None
            script = service_script()
            if script is not None:
                try:
                    from .pi_runtime import node_executable, node_environment
                    command = [node_executable(), f'--max-old-space-size={HEAP_LIMIT_MB}', str(script)]
                    env = node_environment()
                except Exception:
                    _log.warning('formula rendering unavailable: Node.js not found', exc_info=True)
                    command, env = None, None
            else:
                env = None
                _log.warning('formula rendering unavailable: math-service.mjs not found')
            assign = None
            try:
                from .windows_job import assign_subprocess
                assign = assign_subprocess
            except Exception:
                pass
            cache_path = None
            try:
                from .data_location import resolve_data_location
                cache_path = resolve_data_location().directory / 'cache' / 'math-cache-v1.sqlite'
            except Exception:
                cache_path = None
            _shared = MathRenderer(command, env, assign, cache_path=cache_path)
        return _shared
