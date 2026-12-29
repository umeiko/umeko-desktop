"""Bounded, debounced syntax colors on native QTextDocuments; never HTML rewriting."""
from bisect import bisect_right
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import time
import weakref

import shiboken6
from PySide6.QtCore import QObject, Property, QTimer, Signal, Slot, QCoreApplication
from PySide6.QtGui import QColor, QSyntaxHighlighter, QTextCharFormat, QTextDocument, QTextLayout
from PySide6.QtQml import qmlRegisterSingletonType, qmlRegisterType
from PySide6.QtQuick import QQuickItem

MAX_CHARS, MAX_LINES, MAX_LINE = 48_000, 1_000, 2_000
MAX_SPANS, MAX_PENDING, CACHE_BYTES, CACHE_ENTRIES = 32_000, 8, 8 * 1024 * 1024, 64
ALIASES = {
    "py": "python", "pyi": "python", "python3": "python", "js": "javascript", "jsx": "javascript",
    "ts": "typescript", "tsx": "typescript", "sh": "bash", "shell": "bash", "zsh": "bash",
    "ps1": "powershell", "pwsh": "powershell", "yml": "yaml", "c++": "cpp", "cc": "cpp",
    "mjs": "javascript", "cjs": "javascript", "pyw": "python", "hpp": "cpp", "h": "c", "cxx": "cpp", "jsonc": "json", "qml": "javascript", "scss": "css", "svg": "xml",
    "cs": "csharp", "c#": "csharp", "rs": "rust", "golang": "go", "htm": "html", "patch": "diff",
}
LANGUAGES = {"python", "javascript", "typescript", "json", "yaml", "bash", "powershell",
             "c", "cpp", "csharp", "java", "go", "rust", "sql", "html", "xml", "css", "diff"}
COLORS = {
    False: {"keyword": "#963b83", "string": "#26784b", "comment": "#7b827b", "number": "#a15d17", "name": "#2b65ad", "type": "#7651a8", "operator": "#596273", "deleted": "#b14444", "inserted": "#26784b"},
    True: {"keyword": "#c99bdc", "string": "#a8cf9c", "comment": "#87978c", "number": "#e5b281", "name": "#8cbce9", "type": "#dfc183", "operator": "#b8c5d2", "deleted": "#ef9a9a", "inserted": "#a8cf9c"},
}


def language_name(value):
    name = value.strip().lower()[:32]
    return ALIASES.get(name, name)


def eligible(text, language):
    return (language in LANGUAGES and 0 < len(text) <= MAX_CHARS
            and text.count("\n") < MAX_LINES and all(len(line) <= MAX_LINE for line in text.split("\n")))


def lexer_for(language):
    # On first fallback import only the requested built-in lexer. Keep explicit
    # imports for the packager, without loading plugins or guessing languages.
    if language == "python":
        from pygments.lexers.python import PythonLexer as Lexer
    elif language == "javascript":
        from pygments.lexers.javascript import JavascriptLexer as Lexer
    elif language == "typescript":
        from pygments.lexers.javascript import TypeScriptLexer as Lexer
    elif language == "json":
        from pygments.lexers.data import JsonLexer as Lexer
    elif language == "yaml":
        from pygments.lexers.data import YamlLexer as Lexer
    elif language == "bash":
        from pygments.lexers.shell import BashLexer as Lexer
    elif language == "powershell":
        from pygments.lexers.shell import PowerShellLexer as Lexer
    elif language == "c":
        from pygments.lexers.c_cpp import CLexer as Lexer
    elif language == "cpp":
        from pygments.lexers.c_cpp import CppLexer as Lexer
    elif language == "csharp":
        from pygments.lexers.dotnet import CSharpLexer as Lexer
    elif language == "java":
        from pygments.lexers.jvm import JavaLexer as Lexer
    elif language == "go":
        from pygments.lexers.go import GoLexer as Lexer
    elif language == "rust":
        from pygments.lexers.rust import RustLexer as Lexer
    elif language == "sql":
        from pygments.lexers.sql import SqlLexer as Lexer
    elif language == "html":
        from pygments.lexers.html import HtmlLexer as Lexer
    elif language == "xml":
        from pygments.lexers.html import XmlLexer as Lexer
    elif language == "css":
        from pygments.lexers.css import CssLexer as Lexer
    elif language == "diff":
        from pygments.lexers.diff import DiffLexer as Lexer
    else:
        raise KeyError(language)
    return Lexer(stripnl=False, ensurenl=False)


@dataclass(frozen=True)
class Tokens:
    lines: dict
    count: int = 0
    weight: int = 0


def tokenize(text, language, *, skip_lines=0):
    if not eligible(text, language):
        return Tokens({})
    from . import native_core
    native = native_core.highlight(text, language, MAX_SPANS, skip_lines)
    if native is not None:
        lines, count, byte_len = native
        return Tokens(lines, count, byte_len + count * 128) if count else Tokens({})
    from pygments.token import Keyword, String, Comment, Number, Name, Operator, Generic
    lexer = lexer_for(language)
    starts, units = [0], [0]
    for pos, character in enumerate(text):
        units.append(units[-1] + (2 if ord(character) > 0xffff else 1))
        if character == "\n": starts.append(pos + 1)
    result, count, deadline = {}, 0, time.monotonic() + 0.15
    # DiffLexer matches changes only through a terminating newline. Window
    # slices omit it, so supply it to the lexer without extending the document.
    source = text + "\n" if language == "diff" and not text.endswith("\n") else text
    for offset, token, value in lexer.get_tokens_unprocessed(source):
        if time.monotonic() > deadline:
            return Tokens({})  # Best-effort time budget, in addition to hard size limits.
        group = ("keyword" if token in Keyword else "string" if token in String else "comment" if token in Comment
                 else "number" if token in Number else "name" if token in Name.Function or token in Name.Builtin
                 else "type" if token in Name.Class or token in Name.Decorator else "operator" if token in Operator
                 else "deleted" if token in Generic.Deleted else "inserted" if token in Generic.Inserted else "")
        if not group: continue
        for part in value.splitlines(keepends=True):
            end = min(len(text), offset + len(part.rstrip("\r\n")))
            line = bisect_right(starts, offset) - 1
            if end > offset and line >= skip_lines:
                result.setdefault(line - skip_lines, []).append((units[offset] - units[starts[line]], units[end] - units[offset], group))
                count += 1
                if count > MAX_SPANS: return Tokens({})
            offset += len(part)
    return Tokens(result, count, len(text.encode("utf-8")) + count * 128)


class HighlightService(QObject):
    ready = Signal(object, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="code-colors")
        self.pending, self.cache, self.weight, self.closed = {}, OrderedDict(), 0, False
        self.ready.connect(self._deliver)

    def request(self, target, generation, text, language, skip_lines=0):
        if self.closed: return False
        key = (language, skip_lines, hashlib.sha256(text.encode("utf-8")).digest())
        if key in self.cache:
            self.cache.move_to_end(key)
            target.accept(generation, self.cache[key])
            return True
        waiter = (weakref.ref(target), generation)
        if key in self.pending:
            self.pending[key].append(waiter)
            return True
        if len(self.pending) >= MAX_PENDING: return False
        self.pending[key] = [waiter]
        future = self.pool.submit(tokenize, text, language, skip_lines=skip_lines)
        def completed(job):
            try: result = job.result()
            except Exception: result = Tokens({})
            try:
                if not self.closed: self.ready.emit(key, result)
            except RuntimeError: pass  # Application has already destroyed its Qt objects.
        future.add_done_callback(completed)
        return True

    @Slot(object, object)
    def _deliver(self, key, result):
        waiters = self.pending.pop(key, [])
        if self.closed: return
        self.cache[key] = result
        self.weight += result.weight
        while self.weight > CACHE_BYTES or len(self.cache) > CACHE_ENTRIES:
            _, old = self.cache.popitem(last=False)
            self.weight -= old.weight
        for reference, generation in waiters:
            target = reference()
            if target is not None and shiboken6.isValid(target): target.accept(generation, result)

    def close(self):
        self.closed = True
        self.pending.clear(); self.cache.clear(); self.weight = 0
        self.pool.shutdown(wait=False, cancel_futures=True)


_service, _registered = None, False


def service():
    global _service
    if _service is None:
        _service = HighlightService(QCoreApplication.instance())
        QCoreApplication.instance().aboutToQuit.connect(_service.close)
    return _service


class SpanHighlighter(QSyntaxHighlighter):
    def __init__(self, parent):
        super().__init__(parent)
        self.lines, self.formats, self.valid = {}, {}, False

    def highlightBlock(self, text):
        if not self.valid: return
        for start, length, group in self.lines.get(self.currentBlock().blockNumber(), []):
            self.setFormat(start, length, self.formats[group])


class SyntaxHighlighter(QObject):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._quick = self._doc = None
        self._context = ""
        self._visible_position, self._first_block = 0, None
        self._painted = {}
        self._language, self._dark, self._enabled = "", False, True
        self._generation, self._attempts, self._status = 0, 0, "plain"
        self._activation_epoch, self._render_generation = 0, 0
        self._debounce_ms = 180
        self.native = SpanHighlighter(self)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True); self.timer.setInterval(self._debounce_ms)
        self.timer.timeout.connect(self._prepare)
        self._palette()

    def _palette(self):
        self.native.formats = {}
        for group, color in COLORS[self._dark].items():
            value = QTextCharFormat(); value.setForeground(QColor(color))
            self.native.formats[group] = value

    @Slot(int, int, int)
    def _schedule(self, *change):
        if change and change[1:] == (0, 0): return  # Formatting is not a text edit.
        if not shiboken6.isValid(self.native):
            return
        self._generation += 1; self._attempts = 0
        self.native.valid = False
        self._status = "pending" if self._enabled else "plain"
        self.changed.emit()
        if not shiboken6.isValid(self.native):
            return
        if self._enabled: self.timer.start(self._debounce_ms)
        else: self.timer.stop(); self.native.setDocument(None)

    def get_document(self): return self._quick

    def set_document(self, quick):
        if quick is self._quick: return
        if self._doc is not None and shiboken6.isValid(self._doc):
            self._doc.contentsChange.disconnect(self._schedule)
            self._paint_window({})
        self.native.setDocument(None)
        self._quick = quick
        if quick is not None and self.parent() is None: self.setParent(quick)
        self._doc = quick if isinstance(quick, QTextDocument) else quick.textDocument() if quick else None
        if self._doc is not None: self._doc.contentsChange.connect(self._schedule)
        self._schedule()

    document = Property(QObject, get_document, set_document, notify=changed)

    def get_language(self): return self._language

    def set_language(self, value):
        value = language_name(value)
        if value != self._language: self._language = value; self._schedule()

    language = Property(str, get_language, set_language, notify=changed)

    def set_context(self, value):
        if value != self._context:
            self._context = value
            self._schedule()

    context = Property(str, lambda self: self._context, set_context, notify=changed)

    def _large(self):
        return self._doc.characterCount() > MAX_CHARS + 1 or self._doc.blockCount() > MAX_LINES

    def set_visible_position(self, value):
        if self._visible_position == value:
            return
        self._visible_position = value
        if self._enabled and self._doc and self._large():
            self._schedule()

    visiblePosition = Property(int, lambda self: self._visible_position, set_visible_position)

    def _window_text(self):
        # Non-paged editors (notably the Git widget) keep a single selectable
        # document. Read only the blocks around the top of their viewport.
        pos = max(0, min(self._visible_position, self._doc.characterCount() - 1))
        first = self._doc.findBlock(pos).blockNumber()
        self._first_block = max(0, first - 8)
        block = self._doc.findBlockByNumber(self._first_block)
        lines, budget = [], MAX_CHARS
        while block.isValid() and len(lines) < 160:
            line = block.text()[:MAX_LINE]
            if len(line) > budget:
                break
            lines.append(line)
            budget -= len(line) + 1
            block = block.next()
        return "\n".join(lines)

    def _paint_window(self, lines):
        # Attaching QSyntaxHighlighter here would visit every offscreen
        # block. Replace only our previous and new windows of layout ranges.
        for number in self._painted.keys() | lines.keys():
            block = self._doc.findBlockByNumber(number)
            if not block.isValid():
                continue
            formats = []
            for start, length, group in lines.get(number, ()):
                span = QTextLayout.FormatRange()
                span.start, span.length, span.format = start, length, self.native.formats[group]
                formats.append(span)
            block.layout().setFormats(formats)
            self._doc.markContentsDirty(block.position(), block.length())
        self._painted = lines

    def get_enabled(self): return self._enabled

    def set_enabled(self, value):
        if value == self._enabled: return
        self._enabled = value
        # Even a hide/show cycle which preserves finished colours must retire
        # pending work. A -> B -> A is a new activation, not the old request.
        self._activation_epoch += 1
        self._generation += 1
        self.timer.stop()
        # A retained conversation hides and shows its code blocks on every
        # switch. Finished colours stay attached while hidden and are shown
        # again at once; any text edit still clears them via _schedule().
        if not value and self.native.valid:
            self.timer.stop(); self.changed.emit(); return
        if value and self.native.valid and self.native.document() is self._doc:
            self._status = "highlighted"; self.changed.emit(); return
        self._schedule()

    enabled = Property(bool, get_enabled, set_enabled, notify=changed)

    def get_render_generation(self): return self._render_generation

    def set_render_generation(self, value):
        if value == self._render_generation: return
        self._render_generation = value
        self._activation_epoch += 1
        self._generation += 1
        self.timer.stop()
        if self.native.valid and self.native.document() is self._doc:
            self.changed.emit()
        else:
            self._schedule()

    renderGeneration = Property(int, get_render_generation, set_render_generation, notify=changed)

    def _ticket(self):
        return self._generation, self._activation_epoch, self._render_generation

    def get_debounce_ms(self): return self._debounce_ms

    def set_debounce_ms(self, value):
        value = max(0, int(value))
        if value != self._debounce_ms:
            self._debounce_ms = value
            self.timer.setInterval(value)
            self.changed.emit()

    debounceMs = Property(int, get_debounce_ms, set_debounce_ms, notify=changed)

    def get_dark(self): return self._dark

    def set_dark(self, value):
        if value != self._dark:
            self._dark = value; self._palette()
            if self.native.document(): self.native.rehighlight()
            if self._painted: self._paint_window(self._painted)
            self.changed.emit()

    dark = Property(bool, get_dark, set_dark, notify=changed)
    status = Property(str, lambda self: self._status, notify=changed)

    @Slot()
    def _prepare(self):
        if not self._enabled or self._doc is None: return
        self._first_block = None
        if self._language not in LANGUAGES:
            self.accept(self._ticket(), Tokens({})); return
        if self._large():
            self.native.setDocument(None)
            text = self._window_text()
        else:
            text = self._doc.toPlainText()
        # A long line in a bounded chat fence should only limit the work
        # on that line. Source files are split losslessly before reaching Qt.
        if len(text) > MAX_LINE:
            text = "\n".join(line[:MAX_LINE] for line in text.split("\n"))
        skip_lines = 0
        if self._context and eligible(self._context + text, self._language):
            skip_lines = self._context.count("\n")
            text = self._context + text
        if not eligible(text, self._language):
            self.accept(self._ticket(), Tokens({})); return
        if not service().request(self, self._ticket(), text, self._language, skip_lines):
            self._attempts += 1
            # A fast scroll can briefly fill the worker queue. An active
            # delegate must still get its turn once the stale pages drain.
            self.timer.start(min(400, self._attempts * 40))

    def accept(self, generation, result):
        if generation != self._ticket() or not self._enabled or self._doc is None: return
        lines = result.lines
        if self._first_block is not None:
            self._paint_window({self._first_block + n: spans for n, spans in lines.items()})
            self._status = "highlighted" if lines else "plain"
            self.changed.emit()
            return
        if self._painted:
            self._paint_window({})
        if not lines:
            self.native.lines = {}
            self.native.setDocument(None)
            self._status = "plain"
        else:
            self.native.lines = lines
            self.native.valid = True
            if self.native.document() is not self._doc: self.native.setDocument(self._doc)
            self.native.rehighlight()
            self._status = "highlighted"
        self.changed.emit()


class EditorHelpers(QObject):
    """Create Python-owned wrappers with the native editor as QObject parent.

    PySide 6.10.2 retains wrappers for QML-constructed Python types after
    their native objects die. Use a factory for the frequently recycled
    conversation delegates so documents and timers die with their editor.
    """
    types = {}

    @Slot(str, QQuickItem, result=QObject)
    def create(self, name, editor):
        return self.types[name](editor)


def register_text_types():
    global _registered
    if not _registered:
        from .text_spacing import DiffLineBackdrop, InlineCodeBackdrop, TextSpacing
        from .text_links import TextLinks
        from .math_render import FormulaSelection
        for helper in (TextSpacing, InlineCodeBackdrop, DiffLineBackdrop, TextLinks,
                       FormulaSelection, SyntaxHighlighter):
            EditorHelpers.types[helper.__name__] = helper
            qmlRegisterType(helper, "Umeko.Text", 1, 0, helper.__name__)
        qmlRegisterSingletonType(EditorHelpers, "Umeko.Text", 1, 0, "EditorHelpers")
        _registered = True
