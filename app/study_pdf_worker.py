"""Bounded PDF text and page rendering in a short-lived desktop subprocess."""

import json
import math
import os
from pathlib import Path
import warnings

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtPdf import QPdfDocument, QPdfDocumentRenderOptions

MAX_FILE_BYTES = 80 * 1024 * 1024
MAX_PAGE_PIXELS = 2100
MAX_FIGURE_BYTES = 12 * 1024 * 1024


def _figures(source, directory, count):
    from PIL import Image
    from pypdf import PdfReader, overwrite_configuration

    if not 1 <= count <= 100:
        return {'error': 'Invalid PDF figure page limit.'}
    Image.MAX_IMAGE_PIXELS = 18_000_000
    warnings.simplefilter('error', Image.DecompressionBombWarning)
    overwrite_configuration(jbig2dec_binary=None, stream_decoding_work_maximum_length=125_000_000)
    source = Path(source)
    if source.suffix.lower() != '.pdf' or not source.is_file() or not 0 < source.stat().st_size <= MAX_FILE_BYTES:
        return {'error': 'Choose a PDF file up to 80 MiB.'}
    assets = []
    remaining = 32 * 1024 * 1024
    with source.open('rb') as stream:
        reader = PdfReader(stream)
        if reader.is_encrypted:
            return {'error': 'This PDF requires a password. Provide an unlocked copy.'}
        title = str((reader.metadata or {}).get('/Title') or source.stem).strip()[:160] or source.stem
        for index in range(min(len(reader.pages), count)):
            try:
                images = reader.pages[index].images
                keys = images.keys()[:24]
            except Exception:
                continue
            for key in keys:
                if len(assets) >= 40 or remaining <= 0:
                    break
                try:
                    image = images[key]
                    extension = Path(image.name).suffix.lower()
                    data = image.data
                except Exception:
                    continue
                if extension not in ('.png', '.jpg', '.jpeg', '.webp', '.tif', '.tiff', '.bmp', '.gif'):
                    continue
                if not data or len(data) > min(MAX_FIGURE_BYTES, remaining):
                    continue
                filename = f'{index + 1}-{len(assets) + 1}{extension}'
                (directory / filename).write_bytes(data)
                assets.append({'filename': filename, 'page': index + 1, 'title': title})
                remaining -= len(data)
            if len(assets) >= 40 or remaining <= 0:
                break
    return {'figures': assets}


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
        if mode == 'document':
            from .document_text import read_text
            result = read_text(source)
        else:
            result = _figures(source, directory, int(count)) if mode == 'figures' else _process(
                mode, source, directory, int(start), int(count))
    except (ImportError, OSError, ValueError, RuntimeError):
        result = {'error': 'Local PDF processing failed.'}
    with (directory / 'result.json').open('x', encoding='utf-8') as stream:
        json.dump(result, stream, ensure_ascii=False)
    return 0
