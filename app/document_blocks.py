"""A virtual document: source and rendered blocks are accessed only as needed."""
from array import array
import json
import subprocess
import threading
import time
from pathlib import Path

from PySide6.QtCore import QAbstractListModel, QModelIndex, Qt

PAGE_CHARS, PAGE_LINES = 8192, 80


class SourcePages:
    """A single source snapshot and a compact index, shared by both backends."""
    def __init__(self, text, *, language='', cancelled=lambda: False):
        from . import native_core
        from .syntax_highlight import MAX_LINE
        if cancelled():
            raise InterruptedError('Document changed')
        self.text, self.language = text, language
        limit = MAX_LINE if language else PAGE_CHARS
        if '\n' not in text:
            # Minified assets have constant-stride pages. Avoid a full UTF-8
            # copy for the FFI call when there are no line breaks to locate.
            ends = array('I', range(limit, len(text), limit))
            if text:
                ends.append(len(text))
        else:
            ends = native_core.source_pages(text, PAGE_CHARS, PAGE_LINES, limit)
            if ends is None:
                ends = array('I', _python_page_ends(text, limit, cancelled))
        if cancelled():
            raise InterruptedError('Document changed')
        self.ends = ends

    def __len__(self):
        return len(self.ends)

    def __getitem__(self, index):
        if index < 0:
            index += len(self)
        if not 0 <= index < len(self):
            raise IndexError(index)
        start = self.ends[index - 1] if index else 0
        return {'kind': 'source', 'text': self.text[start:self.ends[index]],
                'html': '', 'anchor': '', 'language': self.language}


def source_blocks(text, *, language='', cancelled=lambda: False):
    """Keep pages lossless, including newlines consumed at a page boundary."""
    return SourcePages(text, language=language, cancelled=cancelled)


def _python_page_ends(text, line_chars, cancelled):
    start = 0
    while start < len(text):
        if cancelled():
            raise InterruptedError('Document changed')
        limit = min(start + PAGE_CHARS, len(text))
        end = start
        for _ in range(PAGE_LINES):
            # Bound the search too: repeatedly scanning to EOF is quadratic
            # on minified JS, long base64 attributes and generated JSON.
            bound = min(end + line_chars + 1, limit)
            newline = text.find('\n', end, bound)
            if newline < 0:
                if end == start:
                    end = min(limit, end + line_chars)
                elif limit == len(text) and limit - end <= line_chars:
                    end = limit
                break
            end = newline + 1
            if end == limit:
                break
        yield end
        start = end


def parse_markdown(text, cancelled=lambda: False, stats=None):
    from .pi_runtime import node_executable, node_environment, CREATE_NO_WINDOW, RELEASE_NAME
    root = Path(__file__).resolve().parents[1]
    script = root / 'runtime/markdown-preview.mjs'
    if not (root / 'runtime/node_modules/marked').is_dir():
        script = root / 'runtime/releases' / RELEASE_NAME / 'markdown-preview.mjs'
    process = subprocess.Popen([node_executable(), str(script)], stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=CREATE_NO_WINDOW,
        env=node_environment())
    from .windows_job import assign_subprocess
    assign_subprocess(process)
    payload = text.encode('utf-8')
    # Retrying communicate() cannot finish a partial input on POSIX. Let the
    # writer own and close stdin while communicate() only drains the output.
    input_stream = process.stdin
    process.stdin = None
    def write_input():
        try:
            with input_stream:
                input_stream.write(payload)
        except (BrokenPipeError, OSError):
            pass
    writer = threading.Thread(target=write_input, daemon=True)
    writer.start()
    deadline = time.monotonic() + 30
    try:
        while True:
            if cancelled():
                raise InterruptedError('Document changed')
            if time.monotonic() >= deadline:
                raise TimeoutError('Markdown parsing timed out')
            try:
                output, error = process.communicate(timeout=.05)
                break
            except subprocess.TimeoutExpired:
                pass
        if process.returncode:
            raise RuntimeError(error.decode('utf-8', 'replace')[:300])
        payload = json.loads(output)
        if stats is not None:
            stats['images'] = payload.get('images', 0)
        return payload['blocks']
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
        writer.join(timeout=1)


class DocumentBlocks(QAbstractListModel):
    BlockRole = Qt.UserRole + 1

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rendered, self.source, self.rows = [], [], []

    def roleNames(self):
        return {self.BlockRole: b'block'}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.DisplayRole):
        i = index.row()
        if not index.isValid() or role != self.BlockRole or not 0 <= i < len(self.rows):
            return None
        row = self.rows[i]
        if i and row.get('language') and (row['kind'] == 'source' or row.get('continued')):
            # Give visible pages bounded lexer context without duplicating it
            # in the cached document or in text copied by the user.
            previous = self.rows[i - 1]['text']
            if previous.endswith('\n'):
                return {**row, 'context': previous}
        return row

    def load(self, blocks, source, mode='rendered'):
        self.beginResetModel()
        self.rendered, self.source = blocks, source
        self.rows = self.source if mode == 'source' else self.rendered
        self.endResetModel()

    def set_mode(self, mode):
        rows = self.source if mode == 'source' else self.rendered
        if rows is self.rows:
            return
        self.beginResetModel(); self.rows = rows; self.endResetModel()

    def anchor(self, name):
        if isinstance(self.rows, SourcePages):
            return -1
        return next((i for i, row in enumerate(self.rows) if row.get('anchor') == name), -1)
