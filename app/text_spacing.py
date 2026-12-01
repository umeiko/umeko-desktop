"""Proportional paragraph spacing for Quick TextEdit prose, including Markdown."""
from PySide6.QtCore import QObject, Property, Qt, Signal
from PySide6.QtGui import QFontMetricsF, QTextBlockFormat, QTextCursor


class TextSpacing(QObject):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._quick = self._document = None
        self._factor = 1.0
        self._applying = False

    def get_document(self):
        return self._quick

    def set_document(self, quick):
        if quick is self._quick:
            return
        if self._document is not None:
            self._document.contentsChange.disconnect(self._schedule)
        self._quick = quick
        self._document = quick.textDocument() if quick else None
        if self._document is not None:
            # TextEdit replaces its text on each streamed assignment, resetting
            # block formats. contentsChange runs before layout;
            # restore spacing here so no default-height layout reaches the view.
            self._document.contentsChange.connect(self._schedule)
        self._schedule()
        self.changed.emit()

    document = Property(QObject, get_document, set_document, notify=changed)

    def get_factor(self):
        return self._factor

    def set_factor(self, factor):
        if factor != self._factor:
            self._factor = factor
            self._schedule()
            self.changed.emit()

    factor = Property(float, get_factor, set_factor, notify=changed)

    def _schedule(self, *args):
        if not self._applying:
            self._apply()

    def _apply(self):
        if self._document is None:
            return
        self._applying = True
        try:
            block = self._document.begin()
            cursor = QTextCursor(self._document)
            cursor.beginEditBlock()
            # Lines with a formula image add the same leading as text lines
            # instead of scaling their taller height, like CSS line-height,
            # which applies to the text and not to inline images.
            leading = (self._factor - 1) * QFontMetricsF(self._document.defaultFont()).lineSpacing()
            while block.isValid():
                style = block.blockFormat()
                formulas = formula_layout(block)
                kind, height = ((QTextBlockFormat.LineDistanceHeight.value, leading) if formulas
                                else (QTextBlockFormat.ProportionalHeight.value, self._factor * 100))
                # A display formula paragraph is centred, as in MathJax and KaTeX.
                alignment = Qt.AlignHCenter if formulas == DISPLAY else None
                if (style.lineHeightType() != kind or style.lineHeight() != height
                        or alignment is not None and style.alignment() != alignment):
                    style.setLineHeight(height, kind)
                    if alignment is not None:
                        style.setAlignment(alignment)
                    cursor.setPosition(block.position())
                    cursor.setBlockFormat(style)
                block = block.next()
            cursor.endEditBlock()
        finally:
            self._applying = False


FORMULA = 'image://umath/'
INLINE, DISPLAY = 1, 2


def formula_layout(block):
    """INLINE when the block shows a formula image, DISPLAY when it holds only
    display formula images (outside a list item), else 0."""
    text = block.text()
    if '\ufffc' not in text:
        return 0
    found, display_only = False, block.textList() is None
    iterator = block.begin()
    while not iterator.atEnd():
        fragment = iterator.fragment()
        style = fragment.charFormat()
        name = style.toImageFormat().name() if style.isImageFormat() else ''
        if name.startswith(FORMULA):
            found = True
            display_only = display_only and name.startswith(FORMULA + 'd')
        elif fragment.text().strip('\u200a \t\u2028'):
            display_only = False
        iterator += 1
    return (DISPLAY if display_only else INLINE) if found else 0
