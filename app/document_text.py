"""Text-only extraction in the desktop's short-lived local worker. Never execute macros or links."""
from pathlib import Path
import posixpath
from xml.etree import ElementTree as ET
from zipfile import ZipFile, BadZipFile

from .sheet_preview import OFFICE_REL, PACKAGE_REL, SHEET

MAX_TEXT = 2_000_000
WORD = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
X = '{' + SHEET + '}'


def _office_lines(book):
    remaining = 48 * 1024 * 1024

    def xml(name):
        nonlocal remaining
        info = book.getinfo(name)
        if info.file_size > min(remaining, 16 * 1024 * 1024):
            raise ValueError('Oversized Office XML.')
        raw = book.read(info)
        remaining -= len(raw)
        if b'\0' in raw or b'<!DOCTYPE' in raw or b'<!ENTITY' in raw:
            raise ValueError('Unsupported XML.')
        return ET.fromstring(raw)

    if len(book.infolist()) > 4096:
        raise ValueError('Too many parts.')
    if 'word/document.xml' in book.namelist():
        for paragraph in xml('word/document.xml').iter(WORD + 'p'):
            yield ''.join((node.text or '') if node.tag == WORD + 't' else
                          '\t' if node.tag == WORD + 'tab' else '\n' if node.tag == WORD + 'br' else ''
                          for node in paragraph.iter())
        return

    def text(e):
        return ''.join(t.text or '' for t in e.iter(X + 't'))

    strings = [text(si) for si in xml('xl/sharedStrings.xml').iter(X + 'si')] if 'xl/sharedStrings.xml' in book.namelist() else []
    rels = {r.get('Id'): r.get('Target', '') for r in xml('xl/_rels/workbook.xml.rels').iter('{' + PACKAGE_REL + '}Relationship')
            if r.get('Type') == OFFICE_REL + '/worksheet' and r.get('TargetMode') != 'External'}
    for sheet in xml('xl/workbook.xml').iter(X + 'sheet'):
        target = rels.get(sheet.get('{' + OFFICE_REL + '}id'))
        if not target:
            continue
        name = posixpath.normpath(posixpath.join('xl', target)).lstrip('/')
        if not name.startswith('xl/worksheets/') or not name.endswith('.xml'):
            raise ValueError('Invalid worksheet.')
        yield '[Sheet: ' + sheet.get('name', '') + ']'
        for row in xml(name).iter(X + 'row'):
            # Keep cell labels for sparse rows. Use cached values, never recalculate formulas.
            length, cells = 0, []
            for cell in row.findall(X + 'c'):
                kind = cell.get('t')
                value = cell.findtext(X + 'v', '')
                if kind == 's' and value.isdecimal() and int(value) < len(strings):
                    value = strings[int(value)]
                elif kind == 'inlineStr':
                    value = text(cell)
                elif kind == 'b':
                    value = 'TRUE' if value == '1' else 'FALSE'
                elif not value and cell.findtext(X + 'f'):
                    value = '=' + cell.findtext(X + 'f')
                if value:
                    item = cell.get('r', '') + '=' + value
                    length += len(item)
                    if length > MAX_TEXT:
                        raise ValueError('Oversized row.')
                    cells.append(item)
            if cells:
                yield '\t'.join(cells)


def _pdf_lines(source):
    from PySide6.QtPdf import QPdfDocument
    document = QPdfDocument()
    if document.load(str(source)) != QPdfDocument.Error.None_:
        raise ValueError('Cannot open PDF.')
    if document.pageCount() > 500:
        raise ValueError('PDF exceeds page budget.')
    for index in range(document.pageCount()):
        content = document.getAllText(index).text().strip()
        yield f'[Page {index+1}] ' + (content or '[No text layer. Use OCR.]')


def read_text(source):
    source = Path(source)
    if source.suffix not in ('.pdf', '.xlsx', '.docx') or not 0 < source.stat().st_size <= 80 * 1024 * 1024:
        return {'error': 'Select a PDF, DOCX or XLSX file up to 80 MiB.'}

    def collect(lines):
        parts = []
        used = 0
        for line in lines:
            if not line:
                continue
            used += len(line) + 1
            if used > MAX_TEXT:
                parts.append('[Document text truncated at 2 million characters.]')
                break
            parts.append(line)
        return {'text': '\n'.join(parts) or '[No extractable text.]'}

    try:
        if source.suffix == '.pdf':
            return collect(_pdf_lines(source))
        with ZipFile(source) as book:
            return collect(_office_lines(book))
    except (OSError, ValueError, RuntimeError, KeyError, BadZipFile, ET.ParseError):
        return {'error': 'Cannot read this document. Check its format, size, and password protection.'}
