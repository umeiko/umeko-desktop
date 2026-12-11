"""Proportional paragraph spacing for Quick TextEdit prose, including Markdown."""
from PySide6.QtCore import QObject, Property, QSizeF, Qt, Signal, Slot
from PySide6.QtGui import QFont, QFontMetricsF, QTextCharFormat, QTextBlockFormat, QTextCursor, QTextFormat
from .math_render import formula_key


class TextSpacing(QObject):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._quick = self._document = None
        self._factor = 1.0
        self._width = 0.0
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

    @Slot()
    def refresh(self):
        self._schedule()

    def _schedule(self, *args):
        if not self._applying:
            self._apply()

    def get_width(self):
        return self._width

    def set_width(self, width):
        if width != self._width:
            self._width = width
            self._schedule()
            self.changed.emit()

    # Width the text is laid out in; 0 leaves wide display formulas at full size.
    width = Property(float, get_width, set_width, notify=changed)

    def _apply(self):
        if self._document is None:
            return
        self._applying = True
        try:
            apply_spacing(self._document, self._factor, self._width)
        finally:
            self._applying = False


def apply_spacing(document, factor, width=0.0):
    block = document.begin()
    cursor = None
    # Lines with a formula image add the same leading as text lines
    # instead of scaling their taller height, like CSS line-height,
    # which applies to the text and not to inline images.
    leading = (factor - 1) * QFontMetricsF(document.defaultFont()).lineSpacing()
    def edit_cursor():
        nonlocal cursor
        if cursor is None:
            cursor = QTextCursor(document)
            cursor.beginEditBlock()
        return cursor
    while block.isValid():
        style = block.blockFormat()
        formulas = formula_layout(block)
        kind, height = ((QTextBlockFormat.LineDistanceHeight.value, leading) if formulas
                        else (QTextBlockFormat.ProportionalHeight.value, factor * 100))
        # A display formula paragraph is centred, as in MathJax and KaTeX.
        alignment = Qt.AlignHCenter if formulas == DISPLAY else None
        if (style.lineHeightType() != kind or style.lineHeight() != height
                or alignment is not None and style.alignment() != alignment):
            style.setLineHeight(height, kind)
            if alignment is not None:
                style.setAlignment(alignment)
            c = edit_cursor()
            c.setPosition(block.position())
            c.setBlockFormat(style)
        # Qt imports Markdown headings at Bold. Change only their default
        # heading runs; preserve body emphasis, code spans and formula objects.
        if style.headingLevel():
            runs = []
            fragment = block.begin()
            while not fragment.atEnd():
                run = fragment.fragment()
                fmt = run.charFormat()
                if fmt.fontWeight() == QFont.Bold and not fmt.fontFixedPitch() and not fmt.isImageFormat():
                    runs.append((run.position(), run.length()))
                fragment += 1
            for start, length in runs:
                c = edit_cursor()
                c.setPosition(start)
                c.setPosition(start + length, QTextCursor.KeepAnchor)
                heading = QTextCharFormat()
                heading.setFontWeight(QFont.DemiBold)
                c.mergeCharFormat(heading)
        if formulas == DISPLAY and width > 0:
            fit_display(edit_cursor, block, document, width)
        block = block.next()
    if cursor is not None:
        cursor.endEditBlock()


# The formula image's own size, kept when it is drawn smaller to fit.
NATURAL_SIZE = QTextFormat.UserProperty + 1


def fit_display(edit_cursor, block, document, width):
    """Shrink a display formula wider than the text to the text width, like
    MathJax's displayOverflow "scale" (output/common.js: scale = (container - 4) / w);
    restore its own size when the text is wide enough again. A shrunk image
    would otherwise be cut off at the edge of a narrow pane."""
    style = block.blockFormat()
    available = (width - 2 * document.documentMargin() - style.leftMargin() - style.rightMargin()
                 - style.indent() * document.indentWidth() - style.textIndent() - 4)
    images, natural_width = [], 0.0
    iterator = block.begin()
    while not iterator.atEnd():
        fragment = iterator.fragment()
        image = fragment.charFormat().toImageFormat()
        if fragment.charFormat().isImageFormat() and formula_key(image.name()):
            natural = image.property(NATURAL_SIZE)
            size = natural if isinstance(natural, QSizeF) and natural.isValid() else QSizeF(image.width(), image.height())
            images.append((fragment, image, size))
            natural_width += size.width()
        iterator += 1
    if not images or natural_width <= 0 or available <= 0:
        return
    scale = min(1.0, available / natural_width)
    for fragment, image, size in images:
        target = QSizeF(size.width() * scale, size.height() * scale)
        if abs(image.width() - target.width()) < 0.5 and abs(image.height() - target.height()) < 0.5:
            continue
        image.setProperty(NATURAL_SIZE, size)
        image.setWidth(target.width())
        image.setHeight(target.height())
        c = edit_cursor()
        c.setPosition(fragment.position())
        c.setPosition(fragment.position() + fragment.length(), QTextCursor.KeepAnchor)
        c.setCharFormat(image)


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
        key = formula_key(name)
        if key:
            found = True
            display_only = display_only and key.startswith('d')
        elif fragment.text().strip('\u200a \t\u2028'):
            display_only = False
        iterator += 1
    return (DISPLAY if display_only else INLINE) if found else 0
