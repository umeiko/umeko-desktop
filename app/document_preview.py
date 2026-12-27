"""Read and cache local documents off the GUI thread; render Markdown in blocks."""
import codecs
import json
import os
import re
import stat
import sys
import threading
import time
from collections import OrderedDict
from pathlib import Path
from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Property, Signal, Slot
from PySide6.QtGui import QTextDocument, QGuiApplication
from .document_blocks import DocumentBlocks, parse_markdown, source_blocks
from .reply_files import workspace_file
from .syntax_highlight import LANGUAGES, MAX_CHARS, MAX_LINES, MAX_LINE, language_name

READ_LIMIT, TEXT_LIMIT, LINE_LIMIT, LINE_LENGTH = 256 * 1024, 48000, 1000, 2000
CODE_LIMIT = 16 * 1024 * 1024  # Only the decoded source view. WebView streams the original.
MARKDOWN_LIMIT = 32 * 1024 * 1024
CODE_EXTENSIONS = set('c h cpp hpp cxx cc cs java kt go rs py pyw js mjs cjs jsx ts tsx json jsonc yaml yml toml ini cfg conf css scss html htm xml svg sh bash zsh fish ps1 bat cmd sql diff patch vue svelte qml cmake rb php lua dart swift r asm'.split())
TEXT_EXTENSIONS = {'txt', 'log', 'csv', 'tsv', 'rst', 'text'}


def document_kind(path, kind=''):
    if kind in ('xlsx', 'pdf'):
        return kind if Path(path).suffix.lower() == '.' + kind else ''
    if kind in ('markdown', 'code', 'text'):
        return kind
    if kind not in ('', 'auto', 'file'):
        return ''
    name = Path(path).name.lower()
    suffix = Path(path).suffix.lower().lstrip('.')
    if suffix in ('md', 'markdown', 'mdown'):
        return 'markdown'
    if suffix in TEXT_EXTENSIONS and name != 'cmakelists.txt':
        return 'text'
    if suffix in CODE_EXTENSIONS or name in ('dockerfile', 'makefile', 'cmakelists.txt', '.gitignore', '.env'):
        return 'code'
    return ''


class LocalDocument(QTextDocument):
    def loadResource(self, kind, url):
        return None


def _whatwg_gb18030_euro(error):
    """Decode a lone 0x80 lead byte as U+20AC, as the WHATWG gb18030 decoder does.

    Windows code page 936 (Notepad "ANSI" on Chinese Windows) stores the euro sign
    as the single byte 0x80. The `read` tool decodes with Node's WHATWG
    `TextDecoder('gb18030')`, which maps it to U+20AC; Python's codec rejects it,
    which used to send the whole preview to the replacement-character fallback.
    The 22 code points GB18030-2005 and GB18030-2022 map differently (#385) are
    left as Python's codec decodes them.
    """
    if isinstance(error, UnicodeDecodeError) and error.object[error.start:error.start + 1] == b'\x80':
        return '\u20ac', error.start + 1
    raise error


codecs.register_error('umeko-whatwg-gb18030', _whatwg_gb18030_euro)


# Formula delimiters as the chat renderer finds them (app/qml/markdown.js mathSpans):
# $$..$$, \[..\], \(..\) and $..$, skipping code spans and fences.
_MATH_EDGE = re.compile('[\\s!-/:-@\\[-`{-~\u2000-\u206f\u2e80-\u9fff\u3000-\u303f\uf900-\ufaff\ufe30-\ufe4f\uff00-\uffef]')
_MATH_TOKEN = re.compile(r'\\\\|\\\$|\\\[|\\\(|`+|\$\$|\$')


def _math_edge(ch):
    return not ch or bool(_MATH_EDGE.match(ch))


def _has_math(text):
    """True when the chat renderer would typeset a formula in `text` (Python port of mathSpans)."""
    if '$' not in text and '\\' not in text:
        return False
    at = 0
    while True:
        match = _MATH_TOKEN.search(text, at)
        if not match:
            return False
        token, start = match.group(0), match.start()
        at = match.end()
        if token in ('\\\\', '\\$'):
            continue
        if token[0] == '`':
            end = text.find(token, at)
            while end >= 0 and ((end + len(token) < len(text) and text[end + len(token)] == '`') or text[end - 1] == '`'):
                end = text.find(token, end + 1)
            if end >= 0:
                at = end + len(token)
            continue
        if token == '$':
            following = text[at:at + 1]
            before = text[start - 1] if start else ''
            if not following or following.isspace() or following.isdigit() or not _math_edge(before):
                continue
            i = at + 1
            while i < len(text):
                ch = text[i]
                if ch == '\n':
                    break
                if ch == '\\':
                    i += 2
                    continue
                if ch == '$':
                    after = text[i + 1:i + 2]
                    if text[i - 1].isspace() or after == '$' or after.isdigit() or not _math_edge(after):
                        break
                    return True
                i += 1
            continue
        closer = {'$$': '$$', '\\[': '\\]', '\\(': '\\)'}[token]
        i = at
        while i <= len(text) - len(closer):
            if text[i] == '\\' and text[i + 1:i + 2] in ('\\', '$'):
                i += 2
                continue
            if text.startswith(closer, i):
                if text[at:i].strip():
                    return True
                at = i + len(closer)
                break
            i += 1
        else:
            return bool(text[at:].strip())


def _markdown_text_only(text, images):
    """Name the Markdown parts the preview shows differently from the chat reply.

    The preview (runtime/markdown-preview.mjs) leaves formulas as source, while the
    chat reply typesets them. Neither draws Markdown images: chat replies show
    "[图片]" (app/chat_presentation.py) and the preview "[图片: alt]", so images
    only need a note that they are not drawn here.
    """
    parts = []
    if images:
        parts.append('image')
    if _has_math(text):
        parts.append('math')
    return parts


_CONTROL = re.compile('[\x00-\x08\x0e-\x1f\x7f]')


def _decode_gb18030(raw, truncated):
    """Decode GB18030 with 0x80 as the euro sign, dropping only a character cut at the end.

    The incremental decoder treats 0x80 followed by digits as the start of a
    four-byte sequence and holds it back, so a file ending in "€5" or "€50" would
    lose the digits; a whole file is decoded in one call instead. For a truncated
    prefix, held-back bytes starting with 0x80 are the euro sign plus ordinary text.
    """
    if not truncated:
        return raw.decode('gb18030', 'umeko-whatwg-gb18030')
    decoder = codecs.getincrementaldecoder('gb18030')(errors='umeko-whatwg-gb18030')
    text = decoder.decode(raw, final=False)
    while (pending := decoder.getstate()[0]).startswith(b'\x80'):
        decoder.reset()
        text += '\u20ac' + decoder.decode(pending[1:], final=False)
    return text


def _decode_preview_text(raw, truncated):
    """Decode preview bytes with the same rule as the `read` tool.

    Without a BOM the `read` tool tries strict UTF-8 first and then strict GB18030
    (a GBK superset), so a BOM-less GBK file that reads fine in chat must not turn
    into replacement characters in the preview. A UTF-8 BOM declares the encoding;
    keep the legacy UTF-8 replacement behavior for any invalid bytes in that case
    or when both strict trials fail. `truncated` marks a prefix cut of the file: a
    multi-byte character split at the cut must not fail the strict trials, so
    the final-chunk flag stays False and the partial trailing bytes are dropped.
    """
    if not raw.startswith(codecs.BOM_UTF8):
        for encoding in ('utf-8', 'gb18030'):
            try:
                text = _decode_gb18030(raw, truncated) if encoding == 'gb18030' else \
                    codecs.getincrementaldecoder('utf-8')().decode(raw, final=not truncated)
            except UnicodeDecodeError:
                continue
            if encoding == 'gb18030':
                # Same rule as the read tool for non-UTF-8 text (read-text.mjs): control
                # characters mean binary, so keep the replacement output instead (#385).
                if _CONTROL.search(text):
                    break
            return text
    return codecs.getincrementaldecoder('utf-8-sig')(errors='replace').decode(raw, final=not truncated)


def read_preview(path, kind='', cancelled=lambda: False, *, defer_html=False):
    result = {'path': path, 'busy': False}
    def fail(message):
        return {**result, 'error': message}
    kind = document_kind(path, kind)
    suffix = Path(path).suffix.lower()
    html = suffix in ('.html', '.htm') and kind in ('code', 'text')
    if not Path(path).is_absolute() or not kind:
        return fail('文件不存在或不支持文本预览')
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0))
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                return fail('文件不存在或不支持文本预览')
            if kind == 'pdf':
                if b'%PDF-' not in stream.read(1024):
                    return fail('无法预览此 PDF，请打开原文件')
                return {**result, 'kind': kind, 'fileType': kind, 'bytes': info.st_size}
            if kind == 'xlsx':
                from .sheet_preview import read_first_sheet, SHEET_ERRORS
                try:
                    sheet, rows, cols, truncated, sheet_count = read_first_sheet(stream, info, cancelled)
                except InterruptedError:
                    raise
                except SHEET_ERRORS:
                    return fail('无法预览此工作簿，请打开完整文件')
                return {**result, 'kind': 'xlsx', 'fileType': 'xlsx', 'sheetName': sheet,
                        'sheetRows': rows, 'sheetColumns': cols, 'truncated': truncated or sheet_count > 1,
                        'sheetTruncated': truncated, 'sheetCount': sheet_count,
                        'text': '\n'.join('\t'.join(row) for row in rows), 'bytes': info.st_size}
            if html and defer_html and info.st_size > READ_LIMIT:
                # No decoding, splitting or passing megabytes of source through
                # QVariant just to hand a loopback URL to the browser.
                return {**result, 'kind': 'code', 'fileType': 'html', 'bytes': info.st_size,
                        'deferredSource': True, 'truncated': False}
            limit = MARKDOWN_LIMIT if kind == 'markdown' else CODE_LIMIT if kind == 'code' or html else READ_LIMIT
            raw = stream.read(min(max(info.st_size, READ_LIMIT), limit))
    except InterruptedError:
        raise
    except OSError:
        return fail('文件暂时无法读取')
    truncated = info.st_size > len(raw)
    if raw.startswith((b'\xff\xfe\x00\x00', b'\x00\x00\xfe\xff')):
        # The read tool refuses UTF-32 (runtime/read-text.mjs); do not show it as UTF-16.
        return fail('UTF-32 文本无法预览，请用其他程序打开')
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        # Same rules as the read tool (read-text.mjs): invalid UTF-16 or control
        # characters after a byte-order mark are refused, not shown with replacements.
        decoder = codecs.getincrementaldecoder('utf-16-le' if raw.startswith(b'\xff\xfe') else 'utf-16-be')()
        try:
            text = decoder.decode(raw[2:], final=not truncated)
        except UnicodeDecodeError:
            return fail('UTF-16 文本含无效字符，无法预览')
        if _CONTROL.search(text):
            return fail('这是二进制文件，无法作为文本预览')
    else:
        nul = raw.find(b'\0')
        if truncated and kind == 'code' and nul >= READ_LIMIT:
            # A large sparse file may have an unwritten tail beyond the
            # original preview. Keep the readable prefix.
            raw = raw[:nul]
        elif nul >= 0:
            return fail('这是二进制文件，无法作为文本预览')
        text = _decode_preview_text(raw, truncated)
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    if cancelled():
        raise InterruptedError('Document changed')
    # Render all Markdown through the block-virtualized path so tables live in
    # isolated TextEdit delegates (avoiding Qt 6 QQuickTextEdit blanking above
    # QTextTable on scroll-up) and rendering stays consistent across file sizes.
    if kind == 'markdown':
        note = ''
        stats = {}
        try:
            blocks = parse_markdown(text, cancelled, stats)
        except InterruptedError:
            raise
        except (OSError, RuntimeError, ValueError, KeyError, TimeoutError):
            note = 'Markdown 渲染暂不可用，已显示完整源码'
        source = source_blocks(text, cancelled=cancelled)
        return {**result, 'kind': kind, 'fileType': 'markdown', 'text': text,
                'html': '', 'bytes': info.st_size, 'truncated': truncated,
                'simple': False, 'highlight': False, 'language': 'markdown',
                'chunked': True, '_blocks': source if note else blocks, '_source': source,
                'renderNote': note, 'textOnly': [] if note else _markdown_text_only(text, stats.get('images', 0))}
    if kind == 'code' or html:
        language = language_name(suffix.lstrip('.'))
        lines = text.count('\n') + 1
        result.update(kind='code', fileType='html' if html else kind, text=text, html='',
                      language=language, lineCount=lines, bytes=info.st_size, truncated=truncated,
                      simple=False, highlight=language in LANGUAGES)
        if (len(text) > MAX_CHARS or lines > MAX_LINES
                or (len(text) > MAX_LINE and any(len(line) > MAX_LINE for line in text.split('\n')))
                or (len(text) > MAX_CHARS // 2 and len(text.encode('utf-16-le')) > MAX_CHARS * 2)):
            result.update(chunked=True, _source=source_blocks(text, language=language, cancelled=cancelled))
        return result
    if len(text) > TEXT_LIMIT:
        text, truncated = text[:TEXT_LIMIT], True
    source = text.split('\n')
    truncated |= len(source) > LINE_LIMIT
    lines = []
    for line in source[:LINE_LIMIT]:
        if len(line) > LINE_LENGTH:
            line, truncated = line[:LINE_LENGTH] + ' …', True
        lines.append(line)
    text = '\n'.join(lines)
    result.update(kind=kind, fileType=kind, text=text, html='', language=suffix.lstrip('.'),
                  lineCount=len(lines), bytes=info.st_size, truncated=truncated, simple=False, highlight=False)
    return result


def _stamp(path):
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_ino, info.st_size, info.st_mtime_ns


class DocumentPreview(QObject):
    changed = Signal()
    # Around a reload after the file changed on disk, so views can keep their scroll position.
    refreshing = Signal()
    refreshed = Signal()
    completed = Signal(int, object)
    copyReady = Signal(int, str)

    def __init__(self, parent=None, store=None):
        super().__init__(parent)
        self._store = store
        modes = store.data.get('ui', {}).get('documentPreviewModes', {}) if store else {}
        self._modes = {kind:mode for kind,mode in modes.items() if kind in ('html','markdown') and mode in ('source','rendered')} if isinstance(modes,dict) else {}
        self._static = None
        self._state, self._pending = {}, None
        self._generation, self._reading = 0, False
        self._reading_generation, self._refresh_again = -1, False
        self._copy_serial = 0
        self._blocks = DocumentBlocks(self)
        self._text = ''
        self._cache, self._cache_bytes = OrderedDict(), 0
        self._cache_lock = threading.Lock()
        self.completed.connect(self._completed)
        self.copyReady.connect(self._copy_ready)
        # An open preview follows the file on disk, like VS Code's Markdown preview:
        # edits by the agent's tools or other programs reload it instead of leaving
        # a stale copy beside the chat.
        self._shown = None
        self._reply_workspace = ""
        self._shown_stamp = self._refresh_stamp = None
        self._refresh_generation = -1
        self._retries = 0
        self._change_since = None
        self._last_refresh = float('-inf')
        self._watcher = QFileSystemWatcher(self)
        self._watcher.fileChanged.connect(self._file_changed)
        self._reload = QTimer(self)
        self._reload.setSingleShot(True)
        self._reload.timeout.connect(self._refresh)
        # While the shown file is missing (deleted, or between an editor's delete and
        # rename), check for it twice a second and keep the old view.
        self._missing = QTimer(self)
        self._missing.setInterval(500)
        self._missing.timeout.connect(self._check_missing)

    @Property(QObject, constant=True)
    def blocks(self):
        return self._blocks

    @Slot()
    def copyAll(self):
        self._copy_serial += 1
        if self._state.get('deferredSource'):
            path, request = self._state['path'], self._copy_serial
            def copy_source():
                try:
                    result = read_preview(path, 'code', cancelled=lambda: request != self._copy_serial)
                    if 'text' in result:
                        self.copyReady.emit(request, result['text'])
                except (InterruptedError, RuntimeError):
                    pass
            threading.Thread(target=copy_source, daemon=True).start()
            return
        QGuiApplication.clipboard().setText(self._text)

    @Slot(str, result=int)
    def anchorIndex(self, name):
        from urllib.parse import unquote
        return self._blocks.anchor(unquote(name.lstrip('#')))

    @Slot(str)
    def copySelection(self, raw):
        try:
            value = json.loads(raw)
            first, last = sorted((value['anchor'], value['cursor']), key=lambda p:(p['row'], p['block'], p['offset']))
            start, end = int(first['row']), int(last['row'])
            rows = self._blocks.rows
            if not 0 <= start <= end < len(rows): return
        except (ValueError, KeyError, TypeError):
            return
        self._copy_serial += 1
        request = self._copy_serial
        def copy():
            pieces = []
            for index in range(start, end + 1):
                if request != self._copy_serial: return
                row = rows[index]
                if row.get('html'):
                    document = LocalDocument(); document.setHtml(row['html']); text = document.toPlainText()
                else: text = row['text']
                units = text.encode('utf-16-le')
                left = first['offset'] * 2 if index == start and first['block'] >= 0 else 0
                right = last['offset'] * 2 if index == end and last['block'] <= 0 else len(units)
                if pieces and row['kind'] != 'source' and not row.get('continued'):
                    pieces.append('\n\n')
                pieces.append(units[left:right].decode('utf-16-le', 'replace'))
            try: self.copyReady.emit(request, ''.join(pieces))
            except RuntimeError: pass
        threading.Thread(target=copy, daemon=True).start()

    @Slot(int, str)
    def _copy_ready(self, request, text):
        if request == self._copy_serial:
            QGuiApplication.clipboard().setText(text)

    @Property('QVariantMap', notify=changed)
    def state(self):
        return self._state

    def _presentation(self):
        from .static_preview import StaticPreview
        kind = self._state.get('fileType', '')
        self._state['mode'] = self._modes.get(kind, 'rendered' if kind in ('markdown', 'html', 'pdf') else 'source')
        self._state['previewUrl'] = ''
        if kind in ('html', 'pdf'):
            self._state.pop('renderNote', None)
        if kind in ('html', 'pdf') and not self._state.get('error') and not self._state.get('busy'):
            from .webview import configuration
            pdf = kind == 'pdf'
            available = configuration(self._store.data.get('desktop'))['available'] if self._store else configuration()['available']
            self._state['renderable'] = available
            if self._state['mode'] == 'rendered' and self._state['renderable']:
                try:
                    if self._reply_workspace and not workspace_file(self._reply_workspace, self._state['path']):
                        raise ValueError("Reply file no longer in workspace")
                    if self._static is None:
                        self._static = StaticPreview()
                    self._state['previewUrl'] = self._static.open(self._state['path'], pdf=pdf)
                except (OSError, RuntimeError, ValueError):
                    self._state['renderable'] = False
            if not self._state['renderable']:
                self._state['mode'] = 'source'
                if pdf:
                    self._state['renderNote'] = '无法预览此 PDF，请打开原文件'
                else:
                    self._state['renderNote'] = '网页加载失败' if available else '网页预览组件尚未安装或无法加载'
            if self._state['mode'] == 'source' and self._state.get('deferredSource'):
                self._state['busy'] = True
                self._generation += 1
                self._pending = (self._generation, self._state['path'], 'code')
                self._start()
        self._blocks.set_mode(self._state['mode'])

    def refreshWebPolicy(self):
        if self._state.get('fileType') in ('html', 'pdf'):
            if self._static: self._static.revoke()
            self._presentation()
            self.changed.emit()

    @Slot(str, str)
    def setMode(self, file_type, mode):
        if file_type not in ('markdown', 'html') or mode not in ('source', 'rendered'):
            return
        self._copy_serial += 1
        self._modes[file_type] = mode
        if self._store:
            self._store.data.setdefault('ui', {})['documentPreviewModes'] = dict(self._modes)
            self._store.save()
        if self._state.get('fileType') == file_type:
            self._presentation()
            self.changed.emit()

    def _watch(self, path):
        watched = self._watcher.files()
        if watched and watched != [path]:
            self._watcher.removePaths(watched)
        if path and path not in self._watcher.files() and os.path.isfile(path):
            self._watcher.addPath(path)

    @Slot(str)
    def _file_changed(self, changed):
        if not self._shown or changed != self._shown[0]:
            return
        # Refresh 250 ms after the last write, at most once a second, and while a
        # program keeps writing, about once a second rather than never.
        self._retries = 0
        now = time.monotonic()
        if self._change_since is None:
            self._change_since = now
        due = max(now + 0.25, self._last_refresh + 1.0)
        due = min(due, max(self._change_since, self._last_refresh) + 1.0)
        self._reload.start(int(max(0, due - now) * 1000))

    def _check_missing(self):
        if not self._shown:
            self._missing.stop()
        elif os.path.isfile(self._shown[0]):
            self._missing.stop()
            self._refresh()

    def _refresh(self):
        """Read the shown file again and swap it in when ready, keeping the current view."""
        self._change_since = None
        if not self._shown:
            return
        path, kind = self._shown
        if not os.path.isfile(path):
            self._missing.start()
            return
        self._watch(path)  # editors and the write tool may replace the file, which drops the watch
        stamp = _stamp(path)
        if stamp == self._shown_stamp:
            return  # already showing this version (e.g. a change reported while it was loading)
        if self._reading and self._reading_generation == self._generation:
            # Let the read in progress finish and show, then read again. Cancelling it
            # would show nothing while a program keeps writing a file that takes over a
            # second to parse.
            self._refresh_again = True
            return
        self._refresh_again = False
        self._refresh_stamp = stamp
        self._last_refresh = time.monotonic()
        self._generation += 1
        self._refresh_generation = self._generation
        self._pending = (self._generation, path, kind)
        self._start()

    @Slot()
    def cancel(self):
        self._shown = None
        self._reload.stop()
        self._missing.stop()
        self._change_since = None
        self._refresh_again = False
        self._watch('')
        self._generation += 1
        self._copy_serial += 1
        self._state, self._pending = {}, None
        self._text = ''
        self._blocks.load([], [])
        if self._static:
            self._static.revoke()
        self.changed.emit()

    @Slot(str, str)
    @Slot(str, str, str)
    def load(self, path, kind, reply_workspace=""):
        self._reply_workspace = reply_workspace
        self._generation += 1
        self._copy_serial += 1
        self._pending = (self._generation, path, kind)
        if self._static:
            self._static.revoke()
        # Reset blocks before emitting busy=True so PagedDocument's ListView cancels
        # pending cacheBuffer delegate incubators before its Loader destroys the context.
        self._text = ''
        self._blocks.load([], [])
        self._state = {'path': path, 'busy': True}
        self._shown = (path, kind)
        self._shown_stamp = _stamp(path)
        self._reload.stop()
        self._missing.stop()
        self._change_since = None
        self._refresh_stamp = None
        self._refresh_generation = -1
        self._refresh_again = False
        self._last_refresh = time.monotonic()
        self._retries = 0
        self._watch(path)
        self.changed.emit()
        self._start()

    def _start(self):
        if self._reading or self._pending is None:
            return
        generation, path, kind = self._pending
        self._pending, self._reading = None, True
        self._reading_generation = generation
        reply_workspace = self._reply_workspace
        options = {}
        if (Path(path).suffix.lower() in ('.html', '.htm') and self._modes.get('html', 'rendered') == 'rendered'
                and not (self._state.get('busy') and self._state.get('deferredSource'))):
            options['defer_html'] = True
        def read():
            try:
                # A saved file or its parent can become a link between reloads.
                if reply_workspace and not workspace_file(reply_workspace, path):
                    raise ValueError("Reply file no longer in workspace")
                try:
                    info = Path(path).stat()
                    key = (path, kind, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
                except OSError:
                    key = None
                with self._cache_lock:
                    result = self._cache.get(key)
                    if result is not None:
                        self._cache.move_to_end(key)
                if result is None:
                    result = read_preview(path, kind, cancelled=lambda: generation != self._generation, **options)
                    current = Path(path).stat() if key else None
                    if current and current.st_size and result.get('bytes') == 0 and generation == self._refresh_generation:
                        # An in-place save can truncate the file and refill it
                        # while we read. Don't replace the current page with a blank one.
                        result = {'path': path, 'busy': False, 'error': '文件暂时无法读取'}
                    unchanged = current and (current.st_ino, current.st_size, current.st_mtime_ns) == (info.st_ino, info.st_size, info.st_mtime_ns)
                    if key and unchanged and result.get('chunked') and not result.get('error') and not result.get('renderNote') and generation == self._generation:
                        weight = self._weight(result)
                        if weight <= 32 * 1024 * 1024:
                            with self._cache_lock:
                                if generation == self._generation:
                                    self._cache[key] = result
                                    self._cache_bytes += weight
                                    while len(self._cache) > 3 or self._cache_bytes > 32 * 1024 * 1024:
                                        _, old = self._cache.popitem(last=False)
                                        self._cache_bytes -= self._weight(old)
                result = dict(result)
            except Exception:
                result = {'path': path, 'busy': False, 'error': '文件读取失败'}
            try:
                self.completed.emit(generation, result)
            except RuntimeError:
                pass
        threading.Thread(target=read, daemon=True).start()

    @Slot(int, object)
    def _completed(self, generation, result):
        self._reading = False
        # A reload that overtook a first load still in progress is that first load.
        refresh = generation == self._refresh_generation and not self._state.get('busy')
        if generation == self._generation and refresh and result.get('error'):
            # Mid-save, locked or briefly missing: keep the current view and try
            # again shortly; after that, wait for the next change.
            if self._retries < 2:
                self._retries += 1
                self._reload.start(300)
        elif generation == self._generation:
            if refresh:
                self._retries = 0
                self._shown_stamp = self._refresh_stamp
                self._last_refresh = time.monotonic()  # space refreshes by when they are shown
                self.refreshing.emit()
            self._text = result.get('text', '')
            self._blocks.load(result.pop('_blocks', []), result.pop('_source', []))
            if result.get('chunked'):
                result['text'] = ''  # Avoid copying the full source into QML.
            result['refreshed'] = refresh
            self._state = result
            if refresh and self._static:
                self._static.revoke()  # a new URL makes an open HTML or PDF page load the new file
            self._presentation()
            self.changed.emit()
            if refresh:
                self.refreshed.emit()
                if self._reload.isActive():
                    # A reload scheduled while this one was reading counted from when it
                    # started; keep a full second after this one showed.
                    self._reload.start(max(self._reload.remainingTime(), 1000))
        if self._refresh_again and generation == self._generation and not self._reload.isActive():
            # Changes arrived while this read ran: read again, a second after this one showed.
            self._refresh_again = False
            self._reload.start(int(max(0.0, self._last_refresh + 1.0 - time.monotonic()) * 1000))
        self._start()

    def close(self):
        self.cancel()
        with self._cache_lock:
            self._cache.clear(); self._cache_bytes = 0
        if self._static:
            self._static.close()
            self._static = None

    @staticmethod
    def _weight(result):
        # The source index shares the snapshot. Do not materialize pages just
        # to measure them, especially when evicting large cached documents.
        source = result['_source']
        weight = sys.getsizeof(source.text) + sys.getsizeof(source.ends)
        blocks = result.get('_blocks', ())
        if blocks is not source:
            weight += sum(sys.getsizeof(row.get('html', '')) + sys.getsizeof(row.get('text', ''))
                          for row in blocks)
        return weight
