"""Keep desktop previews within their code point budgets at grapheme boundaries."""

import re


_SURROGATES = re.compile(r'[\ud800-\udfff]')


def display_text(text):
    """Replace unpaired surrogate escapes decoded from legacy JSON."""
    return text if text.isascii() else _SURROGATES.sub('�', text)


def _boundary(text, cut, forward):
    if text[cut - 1:cut + 1].isascii() and text[cut - 1:cut + 1] != '\r\n':
        return cut
    # Runtime preparation can run without Qt. Only desktop rendering needs it.
    from PySide6.QtCore import QTextBoundaryFinder

    # Qt indexes UTF-16 units. Use the original left context (including
    # regional indicators), and a single point of lookahead for prefixes.
    sample = text if forward else text[:cut + 1]
    finder = QTextBoundaryFinder(QTextBoundaryFinder.Grapheme, sample)
    units = len(text[:cut].encode('utf-16-le')) // 2
    finder.setPosition(units)
    if finder.isAtBoundary():
        return cut
    target = finder.toNextBoundary() if forward else finder.toPreviousBoundary()
    while units < target:
        units += 1 + (ord(text[cut]) > 0xffff)
        cut += 1
    while units > target:
        cut -= 1
        units -= 1 + (ord(text[cut]) > 0xffff)
    return cut


def clip_text(text, limit, *, tail=False):
    if limit <= 0:
        return ''
    text = display_text(text)
    if len(text) <= limit:
        return text
    if tail:
        return text[_boundary(text, len(text) - limit, True):]
    return text[:_boundary(text, limit, False)]


def text_chunks(text, limit):
    """Lossless display paging. A single oversized cluster gets its own page."""
    text = display_text(text)
    start = 0
    while start + limit < len(text):
        part = clip_text(text[start:start + limit + 1], limit)
        if not part:
            end = _boundary(text[start:], limit, True)
            part = text[start:start + end]
        yield part
        start += len(part)
    if start < len(text):
        yield text[start:]
