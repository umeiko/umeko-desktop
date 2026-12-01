"""TeX formulas in chat replies, rendered as images.

A resident Node process (runtime/math-service.mjs, MathJax 4) turns TeX into
SVG; worker threads draw the SVG into a QImage in the current text colour and
device pixel ratio; QML shows it through the ``image://umath/<key>`` provider.
The provider only reads finished images, so markup never references a formula
that is not ready: such formulas stay as their source text.
"""
import hashlib
import json
import logging
import math
import os
import subprocess
import sys
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QByteArray, QObject, QRectF, QTimer, Qt, Property, Signal, Slot
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QTextFormat
from PySide6.QtQuick import QQuickImageProvider
from PySide6.QtSvg import QSvgRenderer

_log = logging.getLogger(__name__)
PROVIDER = 'umath'
URL_PREFIX = 'image://' + PROVIDER + '/'
CREATE_NO_WINDOW = 0x08000000 if os.name == 'nt' else 0
IMAGE_BYTES = 96 * 1024 * 1024
OBJECT_CHARACTER = '￼'.encode('utf-16-le')


def service_script():
    """The bundled service ships next to the package's own runtime release, never the Pi kernel's."""
    from .pi_runtime import RELEASE_NAME
    root = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1]))
    for candidate in (root / 'runtime/releases' / RELEASE_NAME / 'math-service.mjs', root / 'runtime/math-service.mjs'):
        if candidate.is_file():
            return candidate
    return None


class MathService:
    """One Node process for all callers. Requests carry ids, so the GUI thread and
    the paging workers can ask at the same time. If the process exits, it is
    started again and every unanswered request is sent again."""

    def __init__(self, command, env=None, assign=None):
        self.command, self.env, self.assign = command, env, assign
        self.lock = threading.Lock()        # pending map and process handle
        self.write_lock = threading.Lock()  # never held while waiting for the reader
        self.process = None
        self.pending = {}
        self.next_id = 0
        self.restarts = 0
        self.closed = False

    def _start_locked(self):
        self.process = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW, env=self.env)
        if self.assign:
            try:
                self.assign(self.process)
            except Exception:  # a missing job object must not stop formulas
                _log.debug('math service job assignment failed', exc_info=True)
        threading.Thread(target=self._read, args=(self.process,), daemon=True, name='math-service-reader').start()

    def _read(self, process):
        for line in process.stdout:
            try:
                reply = json.loads(line)
            except ValueError:
                continue
            with self.lock:
                entry = self.pending.pop(reply.get('id'), None)
            if entry:
                entry[1](reply)
        with self.lock:
            if self.process is not process or self.closed:
                return
            self.process = None
            resend = sorted(self.pending.items())
            if not resend:
                return
            self.restarts += 1
            _log.warning('math service exited; restarting with %d pending formulas', len(resend))
            self._start_locked()
            process = self.process
        for request_id, (payload, _callback) in resend:
            self._send(process, request_id, payload)

    def _send(self, process, request_id, payload):
        line = (json.dumps(dict(payload, id=request_id), ensure_ascii=False) + '\n').encode('utf-8')
        with self.write_lock:
            try:
                process.stdin.write(line)
                process.stdin.flush()
            except (OSError, ValueError, AttributeError):
                pass  # the reader sees the exit and resends

    def request(self, payload, callback):
        with self.lock:
            if self.closed:
                return
            if self.process is None or self.process.poll() is not None:
                self._start_locked()
            self.next_id += 1
            request_id, process = self.next_id, self.process
            self.pending[request_id] = (payload, callback)
        self._send(process, request_id, payload)

    def start(self):
        with self.lock:
            if not self.closed and (self.process is None or self.process.poll() is not None):
                self._start_locked()

    def close(self):
        with self.lock:
            self.closed = True
            process, self.process = self.process, None
            self.pending.clear()
        if process and process.poll() is None:
            process.kill()


def render_svg(svg, width, height, depth, color, dpr, x_height):
    """Draws the formula into a transparent image placed for Qt's AlignMiddle.

    Qt gives an AlignMiddle inline image the ascent (H + xHeight / 2) / 2
    (QTextDocumentLayout). The formula sits `top` pixels down in an image of
    height H so that its own baseline, height - depth below its top, lands
    exactly on that ascent, i.e. on the text baseline."""
    total = max(math.ceil(height + abs(height - 2 * depth - x_height / 2) - 1e-6), math.ceil(height - 1e-6), 1)
    top = (total + x_height / 2) / 2 - (height - depth)
    top = min(max(top, 0.0), max(0.0, total - height))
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


class MathRenderer(QObject):
    """Shared by QML (table) and the paging workers (wait_table)."""
    revisionChanged = Signal()
    styleChanged = Signal()
    _landed = Signal()

    def __init__(self, command=None, env=None, assign=None, workers=2, parent=None):
        super().__init__(parent)
        self.service = MathService(command, env, assign) if command else None
        self.cache = ImageCache()
        self.svgs = OrderedDict()   # (tex, display, em, ex, family) -> Node reply
        self.sources = {}           # key -> (tex, display): copy restores the source from the image name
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
        raw = json.dumps([tex, bool(display), color, dpr, em, ex, family], ensure_ascii=False)
        return hashlib.sha1(raw.encode('utf-8')).hexdigest()

    def _entry(self, tex, display, style):
        px = style['px']
        ex = self._x_height(style['family'], px)
        key = self.key(tex, display, style['color'], style['dpr'], px, ex, style['family'])
        return key, px, ex

    def ensure(self, tex, display, style=None, done=None):
        """Cached image entry or None after queueing the work. `done(entry or None)` runs on a worker."""
        style = style or self._style
        key, em, ex = self._entry(tex, display, style)
        entry = self.cache.get(key)
        if entry is not None or key in self.failed or self.service is None:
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
        color, dpr = style['color'], style['dpr']

        def finish(reply):
            result = None
            try:
                if 'error' in reply:
                    self.failed.add(key)
                else:
                    image, w, h, top = render_svg(reply['svg'], reply['width'], reply['height'], reply['depth'], color, dpr, ex)
                    result = {'key': key, 'src': URL_PREFIX + key, 'w': w, 'h': h, 'image': image, 'bytes': image.sizeInBytes()}
                    self.sources[key] = (tex, bool(display))
                    self.cache.put(key, result)
            except Exception:
                self.failed.add(key)
                _log.warning('formula image failed', exc_info=True)
            finally:
                with self.lock:
                    waiters = self.inflight.pop(key, [])
            for waiter in waiters:
                if waiter:
                    waiter(result)
            try:
                self._landed.emit()
            except RuntimeError:
                pass

        reply = self.svgs.get(source)
        if reply is not None:
            self.pool.submit(finish, reply)
            return None

        def on_reply(reply):
            if 'error' not in reply:
                self.svgs[source] = reply
                while len(self.svgs) > 20000:
                    self.svgs.popitem(last=False)
            self.pool.submit(finish, reply)
        self.service.request({'tex': tex, 'display': bool(display), 'em': em, 'ex': ex, 'family': style['family']}, on_reply)
        return None

    @staticmethod
    def _span_key(span):
        return ('D' if span.get('display') else 'I') + str(span.get('tex', ''))

    @Slot('QVariantList', int, str, result='QVariantMap')
    def table(self, spans, px=0, color=''):
        """Formula table for markdown.js forQt: ready images only; the rest is queued."""
        style = dict(self._style)
        if px:
            style['px'] = int(px)
        if color:
            style['color'] = QColor(color).name()
        result = {}
        for span in spans:
            tex, display = str(span.get('tex', '')), bool(span.get('display'))
            entry = self.ensure(tex, display, style)
            if entry is not None:
                result[self._span_key(span)] = {'src': entry['src'], 'w': entry['w'], 'h': entry['h']}
            elif self._entry(tex, display, style)[0] in self.failed:
                result[self._span_key(span)] = None  # known: stays as source for good
        return result

    def wait_table(self, spans, timeout, style=None):
        """Worker-thread version: waits until every formula is finished or `timeout` passes."""
        style = style or dict(self._style)
        unique = {self._span_key(span): span for span in spans}
        left = threading.Semaphore(0)
        for span in unique.values():
            self.ensure(str(span.get('tex', '')), bool(span.get('display')), style, done=lambda _entry: left.release())
        deadline = time.monotonic() + timeout
        missing = 0
        for _span in unique.values():
            if not left.acquire(timeout=max(0.0, deadline - time.monotonic())):
                missing += 1
        table = {}
        for name, span in unique.items():
            entry = self.cache.get(self._entry(str(span.get('tex', '')), bool(span.get('display')), style)[0])
            if entry is not None:
                table[name] = {'src': entry['src'], 'w': entry['w'], 'h': entry['h']}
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
        if not name.startswith(URL_PREFIX):
            return None
        source = self.sources.get(name[len(URL_PREFIX):])
        if source is None:
            return None
        tex, display = source
        return ('$$' + tex.strip() + '$$') if display else ('$' + tex.strip() + '$')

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


def restore(raw, sources, start=0):
    """Decodes a UTF-16-LE slice that begins at document position `start`,
    replacing formula object characters (U+FFFC) with their LaTeX source.
    Positions are UTF-16 code units, like QTextDocument positions."""
    pieces, last = [], 0
    for pos, source in sources:
        index = pos - start
        if 0 <= index and index * 2 + 2 <= len(raw) and raw[index * 2:index * 2 + 2] == OBJECT_CHARACTER:
            pieces.append(raw[last * 2:index * 2].decode('utf-16-le', errors='surrogatepass'))
            pieces.append(source)
            last = index + 1
    pieces.append(raw[last * 2:].decode('utf-16-le', errors='surrogatepass'))
    return ''.join(pieces)


class MathImageProvider(QQuickImageProvider):
    def __init__(self, renderer):
        super().__init__(QQuickImageProvider.ImageType.Image)
        self.renderer = renderer

    def requestImage(self, image_id, size, requested_size):
        entry = self.renderer.cache.get(image_id)
        if entry is None:
            # Markup only references finished images; this happens only after
            # an eviction. A transparent image keeps the reserved size.
            image = QImage(1, 1, QImage.Format_ARGB32_Premultiplied)
            image.fill(Qt.transparent)
            return image
        image = entry['image']
        if size is not None:
            try:
                size.setWidth(entry['w'])
                size.setHeight(entry['h'])
            except AttributeError:
                pass
        return image


_shared = None
_shared_lock = threading.Lock()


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
                    command = [node_executable(), str(script)]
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
            _shared = MathRenderer(command, env, assign)
        return _shared
