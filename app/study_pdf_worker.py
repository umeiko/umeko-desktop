"""Bounded PDF text and page rendering in a short-lived desktop subprocess."""

import json
import math
import os
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtPdf import QPdfDocument, QPdfDocumentRenderOptions

MAX_FILE_BYTES = 80 * 1024 * 1024
MAX_PAGE_PIXELS = 2100


def _process(mode, source, directory, start, count):
    if mode not in ('text', 'image') or not 1 <= start <= 100_000 or not 1 <= count <= (8 if mode == 'text' else 6):
        return {'error': 'Invalid PDF page range.'}
    source = Path(source)
    if source.suffix.lower() != '.pdf' or not source.is_file() or not 0 < source.stat().st_size <= MAX_FILE_BYTES:
        return {'error': 'Choose a PDF file up to 80 MiB.'}
    document = QPdfDocument()
    error = document.load(str(source))
    if error == QPdfDocument.Error.IncorrectPassword:
        return {'error': 'This PDF requires a password. Provide an unlocked copy.'}
    total = document.pageCount()
    if error != QPdfDocument.Error.None_ or total < 1:
        return {'error': 'Could not open this PDF.'}
    if start > total:
        return {'error': f'Page {start} is outside this {total}-page PDF.'}
    pages = []
    for page in range(start, min(start + count, total + 1)):
        index = page - 1
        if mode == 'text':
            pages.append({'page': page, 'text': document.getAllText(index).text()[:12_000]})
            continue
        size = document.pagePointSize(index)
        width, height = size.width(), size.height()
        if not all(math.isfinite(value) and value > 0 for value in (width, height)):
            pages.append({'page': page, 'rendered': False})
            continue
        scale = min(3, MAX_PAGE_PIXELS / max(width, height))
        dimensions = QSize(max(1, round(width * scale)), max(1, round(height * scale)))
        image = document.render(index, dimensions, QPdfDocumentRenderOptions())
        rendered = False
        if not image.isNull():
            # PDFium can leave the paper transparent. Flatten it before JPEG encoding.
            paper = QImage(image.size(), QImage.Format.Format_RGB32)
            paper.fill(Qt.white)
            painter = QPainter(paper)
            painter.drawImage(0, 0, image)
            painter.end()
            rendered = paper.save(str(directory / f'{page}.jpg'), 'JPEG', 88)
        pages.append({'page': page, 'rendered': rendered})
    return {'total': total, 'pages': pages}


def main(argv):
    mode, source, output, start, count = argv
    directory = Path(output)
    os.environ['QT_QPA_PLATFORM'] = 'offscreen'
    app = QGuiApplication(['umeko-study-pdf'])
    try:
        result = _process(mode, source, directory, int(start), int(count))
    except (OSError, ValueError, RuntimeError):
        result = {'error': 'Local PDF processing failed.'}
    with (directory / 'result.json').open('x', encoding='utf-8') as stream:
        json.dump(result, stream, ensure_ascii=False)
    return 0
