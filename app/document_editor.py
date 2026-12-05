"""Small local text drafts for the document sidebar."""

import codecs
from dataclasses import dataclass
import os
from pathlib import Path
import stat
import tempfile
import threading

from PySide6.QtCore import QObject, Property, Signal, Slot


EDIT_LIMIT = 256 * 1024
MAX_DRAFTS = 8
EDIT_SUFFIXES = {'.md', '.markdown', '.mdown', '.txt'}
ERROR_MESSAGES = {
    'conflict': ('磁盘上的文件已更改，草稿已保留。', 'The file changed on disk. Your draft is still here.'),
    'drafts': ('请先保存或放弃一个已有草稿。', 'Save or discard an existing draft first.'),
    'format': ('侧栏支持可解码的 UTF-8 或 UTF-16 文本。', 'The sidebar can edit readable UTF-8 or UTF-16 text.'),
    'read': ('文件暂时无法读取。', 'The file could not be read.'),
    'readonly': ('文件为只读或正被其他应用占用。', 'The file is read-only or in use by another application.'),
    'size': ('侧栏支持不超过 256 KB 的文本。', 'Edit text files up to 256 KB in the sidebar.'),
    'write': ('保存失败，草稿已保留。', 'Could not save. Your draft is still here.'),
}


class EditError(Exception):
    pass


@dataclass
class Snapshot:
    source: Path
    path: Path
    raw: bytes
    text: str
    encoding: str
    bom: bytes
    newline: str
    mode: int
    identity: tuple


@dataclass
class Draft:
    snapshot: Snapshot
    text: str
    saved: bool = False

    @property
    def dirty(self):
        return self.text != self.snapshot.text


def _read_file(path):
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0))
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise EditError('format')
        raw = stream.read(EDIT_LIMIT + 1)
    if len(raw) > EDIT_LIMIT:
        raise EditError('size')
    return raw, info


def _identity(info):
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size


def read_snapshot(source):
    path = source.resolve(strict=True)
    if path.suffix.lower() not in EDIT_SUFFIXES:
        raise EditError('format')
    raw, info = _read_file(path)
    bom, encoding = b'', 'utf-8'
    for marker, codec in ((codecs.BOM_UTF8, 'utf-8'), (codecs.BOM_UTF16_LE, 'utf-16-le'),
                          (codecs.BOM_UTF16_BE, 'utf-16-be')):
        if raw.startswith(marker):
            bom, encoding = marker, codec
            break
    text = raw[len(bom):].decode(encoding)
    if '\0' in text:
        raise EditError('format')
    crlf = text.count('\r\n')
    endings = {'\n': text.count('\n') - crlf, '\r\n': crlf, '\r': text.count('\r') - crlf}
    newline = max(endings, key=endings.get)
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    return Snapshot(source, path, raw, text, encoding, bom, newline, info.st_mode, _identity(info))


def save_snapshot(snapshot, text):
    if '\0' in text:
        raise EditError('format')
    raw = snapshot.bom + text.replace('\n', snapshot.newline).encode(snapshot.encoding)
    if len(raw) > EDIT_LIMIT:
        raise EditError('size')
    if not snapshot.mode & stat.S_IWUSR:
        raise EditError('readonly')
    try:
        if snapshot.source.resolve(strict=True) != snapshot.path:
            raise EditError('conflict')
    except FileNotFoundError as exc:
        raise EditError('conflict') from exc

    fd, temporary = tempfile.mkstemp(prefix='.umeko-edit-', suffix='.tmp', dir=snapshot.path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, stat.S_IMODE(snapshot.mode))
        try:
            current, info = _read_file(snapshot.path)
        except (EditError, FileNotFoundError) as exc:
            raise EditError('conflict') from exc
        if current != snapshot.raw or _identity(info) != snapshot.identity or snapshot.source.resolve() != snapshot.path:
            raise EditError('conflict')
        if not info.st_mode & stat.S_IWUSR:
            raise EditError('readonly')
        os.replace(temporary, snapshot.path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    updated, info = _read_file(snapshot.path)
    if updated != raw:
        raise EditError('conflict')
    return Snapshot(snapshot.source, snapshot.path, raw, text, snapshot.encoding, snapshot.bom,
                    snapshot.newline, info.st_mode, _identity(info))


class DocumentEditor(QObject):
    changed = Signal()
    saved = Signal(str)
    finished = Signal(str, str, object, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._path = ''
        self._editing = False
        self._drafts = {}
        self._pending = None
        self._error = ''
        self.finished.connect(self._finished)

    @Property('QVariantMap', notify=changed)
    def state(self):
        draft = self._drafts.get(self._path)
        return {
            'available': bool(Path(self._path).is_absolute() and Path(self._path).suffix.lower() in EDIT_SUFFIXES),
            'editing': self._editing,
            'busy': self._pending is not None,
            'dirty': bool(draft and draft.dirty),
            'saved': bool(draft and draft.saved and not draft.dirty),
            'error': self._error,
        }

    def select(self, path):
        if path == self._path:
            return
        draft = self._drafts.get(self._path)
        if draft and not draft.dirty:
            self._drafts.pop(self._path, None)
        self._path, self._editing, self._error = path, False, ''
        self.changed.emit()

    @Slot(str, str, result=str)
    def errorText(self, code, language):
        return ERROR_MESSAGES.get(code, ('', ''))[language == 'en']

    @Slot()
    def begin(self):
        if self._pending or not self.state['available']:
            return
        self._error = ''
        if self._path in self._drafts:
            self._editing = True
            self.changed.emit()
            return
        if len(self._drafts) >= MAX_DRAFTS:
            self._error = 'drafts'
            self.changed.emit()
            return
        path = Path(self._path)
        self._run('read', lambda: read_snapshot(path))

    @Slot(result=str)
    def text(self):
        draft = self._drafts.get(self._path)
        return draft.text if draft else ''

    @Slot(str)
    def changeText(self, text):
        if not self._editing or self._pending:
            return
        draft = self._drafts[self._path]
        was_dirty = draft.dirty
        draft.text = text
        if was_dirty != draft.dirty:
            self.changed.emit()

    @Slot()
    def save(self):
        if not self._editing or self._pending:
            return
        draft = self._drafts[self._path]
        if not draft.dirty:
            return
        self._error = ''
        snapshot, text = draft.snapshot, draft.text
        self._run('save', lambda: save_snapshot(snapshot, text))

    @Slot()
    def preview(self):
        if self._pending:
            return
        draft = self._drafts.get(self._path)
        if draft and not draft.dirty:
            self._drafts.pop(self._path, None)
        self._editing = False
        self.changed.emit()

    @Slot()
    def discard(self):
        if self._pending:
            return
        self._drafts.pop(self._path, None)
        self._editing, self._error = False, ''
        self.changed.emit()

    def _run(self, operation, work):
        path = self._path
        self._pending = operation, path
        self.changed.emit()

        def worker():
            value, error = None, ''
            try:
                value = work()
            except EditError as exc:
                error = str(exc)
            except UnicodeError:
                error = 'format'
            except PermissionError:
                error = 'readonly'
            except (OSError, RuntimeError):
                error = 'write' if operation == 'save' else 'read'
            try:
                self.finished.emit(path, operation, value, error)
            except RuntimeError:
                pass

        threading.Thread(target=worker, daemon=True).start()

    @Slot(str, str, object, str)
    def _finished(self, path, operation, snapshot, error):
        self._pending = None
        if path == self._path:
            self._error = error
        if not error:
            if operation == 'read' and path == self._path:
                self._drafts[path] = Draft(snapshot, snapshot.text)
                self._editing = True
            if operation == 'save':
                if path == self._path:
                    self._drafts[path] = Draft(snapshot, snapshot.text, saved=True)
                else:
                    self._drafts.pop(path, None)
                self.saved.emit(path)
        self.changed.emit()
