"""Proportional paragraph spacing, native Markdown styling, and zero-texture GPU backdrop geometry."""
import re

from PySide6.QtCore import QObject, Property, QPointF, QRectF, QSizeF, Qt, QTimer, Signal, Slot
from PySide6.QtGui import (
    QColor,
    QFontDatabase,
    QFontMetricsF,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextFormat,
    QTextFrameFormat,
    QTextTable,
)
import shiboken6
from .math_render import formula_key

# Cap decorative SceneGraph rectangles per text block so pathological huge messages stay bounded.
MAX_DECOR_RECTS = 128
MAX_DIFF_BANDS = 256

# The formula image's own size, kept when it is drawn smaller to fit.
NATURAL_SIZE = QTextFormat.UserProperty + 1
# Marks inline code fragments styled by apply_spacing so InlineCodeBackdrop can paint pills.
INLINE_CODE_PROP = QTextFormat.UserProperty + 2
# Marks styled blockquote blocks (stores nesting level >= 1).
QUOTE_PROP = QTextFormat.UserProperty + 3
# Marks GitHub Alert kind on a blockquote ("note", "tip", "important", "warning", "caution").
QUOTE_ALERT_PROP = QTextFormat.UserProperty + 4
# Marks themed horizontal rule blocks painted by InlineCodeBackdrop instead of Qt's black line.
HR_PROP = QTextFormat.UserProperty + 5
# Tracks applied theme palette on QTextTable so re-applying is an O(1) no-op.
TABLE_THEME_PROP = QTextFormat.UserProperty + 6

INLINE_CODE_FAMILIES = [
    "Cascadia Mono",
    "Consolas",
    "SF Mono",
    "Menlo",
    "DejaVu Sans Mono",
    "monospace",
]
_FIXED_FAMILY_NAMES = {
    "monospace",
    "courier new",
    "courier",
    "cascadia mono",
    "cascadia code",
    "consolas",
    "sf mono",
    "menlo",
    "monaco",
    "dejavu sans mono",
    "liberation mono",
    "noto sans mono",
}
_HEADING_MARGINS = {
    1: (14.0, 6.0),
    2: (12.0, 5.0),
    3: (10.0, 4.0),
    4: (8.0, 3.0),
}
_ALERT_RE = re.compile(r"^\s*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*", re.IGNORECASE)
_ALERT_COLORS = {
    False: {
        "": (QColor("#94a3b8"), QColor(148, 163, 184, 20)),
        "note": (QColor("#2563eb"), QColor(37, 99, 235, 18)),
        "tip": (QColor("#16a34a"), QColor(22, 163, 74, 18)),
        "important": (QColor("#7c3aed"), QColor(124, 58, 237, 18)),
        "warning": (QColor("#d97706"), QColor(217, 119, 6, 20)),
        "caution": (QColor("#dc2626"), QColor(220, 38, 38, 18)),
    },
    True: {
        "": (QColor("#64748b"), QColor(148, 163, 184, 24)),
        "note": (QColor("#60a5fa"), QColor(96, 165, 250, 24)),
        "tip": (QColor("#4ade80"), QColor(74, 222, 128, 22)),
        "important": (QColor("#a78bfa"), QColor(167, 139, 250, 24)),
        "warning": (QColor("#fbbf24"), QColor(251, 191, 36, 22)),
        "caution": (QColor("#f87171"), QColor(248, 113, 113, 24)),
    },
}


_CACHED_FIXED_FAMILY = None


def _system_fixed_family():
    global _CACHED_FIXED_FAMILY
    if _CACHED_FIXED_FAMILY is None:
        try:
            _CACHED_FIXED_FAMILY = QFontDatabase.systemFont(QFontDatabase.FixedFont).family().lower()
        except Exception:
            _CACHED_FIXED_FAMILY = "monospace"
    return _CACHED_FIXED_FAMILY


def _is_inline_code_fragment(fragment, default_family_lower, fixed_family_lower):
    style = fragment.charFormat()
    if style.isImageFormat():
        return False
    if style.property(INLINE_CODE_PROP):
        return True
    if style.fontFixedPitch():
        return True
    families = style.fontFamilies()
    if not families:
        return False
    for name in families:
        lower = str(name).strip().lower()
        if not lower or lower == default_family_lower:
            continue
        if lower == fixed_family_lower or lower in _FIXED_FAMILY_NAMES:
            return True
    return False


class TextSpacing(QObject):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._quick = self._document = None
        self._factor = 1.0
        self._fixed_line_height = 0.0
        self._width = 0.0
        self._inline_code = False
        self._dark = False
        self._line_color = QColor("#d8dfe9")
        self._applying = False

    def get_document(self):
        return self._quick

    def set_document(self, quick):
        if quick is self._quick:
            return
        if self._document is not None and shiboken6.isValid(self._document):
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

    def get_fixed_line_height(self):
        return self._fixed_line_height

    def set_fixed_line_height(self, value):
        val = max(0.0, float(value))
        if abs(val - self._fixed_line_height) > 0.01:
            self._fixed_line_height = val
            self._schedule()
            self.changed.emit()

    fixedLineHeight = Property(float, get_fixed_line_height, set_fixed_line_height, notify=changed)

    def get_inline_code(self):
        return self._inline_code

    def set_inline_code(self, value):
        flag = bool(value)
        if flag != self._inline_code:
            self._inline_code = flag
            self._schedule()
            self.changed.emit()

    styleInlineCode = Property(bool, get_inline_code, set_inline_code, notify=changed)

    def get_dark(self):
        return self._dark

    def set_dark(self, value):
        flag = bool(value)
        if flag != self._dark:
            self._dark = flag
            self._schedule()
            self.changed.emit()

    dark = Property(bool, get_dark, set_dark, notify=changed)

    def get_line_color(self):
        return self._line_color

    def set_line_color(self, value):
        color = QColor(value)
        if color != self._line_color:
            self._line_color = color
            self._schedule()
            self.changed.emit()

    lineColor = Property(QColor, get_line_color, set_line_color, notify=changed)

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
    # Declare the receiver before QML caches the meta-object. Connecting an
    # undecorated Python method adds a dynamic slot to every recycled instance.
    _schedule = Slot()(_schedule)

    def _apply(self):
        if self._document is None or not shiboken6.isValid(self._document):
            return
        self._applying = True
        try:
            if self._fixed_line_height > 0.0:
                cursor = QTextCursor(self._document)
                cursor.beginEditBlock()
                cursor.select(QTextCursor.Document)
                bf = QTextBlockFormat()
                bf.setLineHeight(self._fixed_line_height, QTextBlockFormat.FixedHeight.value)
                cursor.mergeBlockFormat(bf)
                cursor.endEditBlock()
            else:
                apply_spacing(self._document, self._factor, self._width, self._inline_code, self._dark, self._line_color)
        finally:
            self._applying = False


def _style_tables(document, edit_cursor, dark, line_color=None):
    border_color = QColor(line_color) if line_color is not None and QColor(line_color).isValid() else (
        QColor("#363d39") if dark else QColor("#d8dfe9")
    )
    theme_tag = f"{'dark' if dark else 'light'}:{border_color.name()}"
    for frame in document.rootFrame().childFrames():
        if not isinstance(frame, QTextTable):
            continue
        tf = frame.format()
        if tf.property(TABLE_THEME_PROP) == theme_tag:
            continue
        tf.setProperty(TABLE_THEME_PROP, theme_tag)
        tf.setBorder(1.0)
        tf.setBorderCollapse(True)
        tf.setBorderStyle(QTextFrameFormat.BorderStyle.BorderStyle_Solid)
        tf.setBorderBrush(border_color)
        tf.setCellPadding(0.0)
        tf.setCellSpacing(0.0)
        tf.setTopMargin(10.0)
        tf.setBottomMargin(10.0)
        c = edit_cursor()
        frame.setFormat(tf)
        rows, cols = frame.rows(), frame.columns()
        for r in range(rows):
            for c_idx in range(cols):
                cell = frame.cellAt(r, c_idx)
                cf = cell.format().toTableCellFormat()
                cf.setTopPadding(7.0)
                cf.setBottomPadding(7.0)
                cf.setLeftPadding(11.0)
                cf.setRightPadding(11.0)
                # Let InlineCodeBackdrop paint full-bleed row tints so Qt Quick's
                # inset cell-background bug never leaves white borders inside cells.
                cf.clearBackground()
                cf.setBorderBrush(border_color)
                cf.setBorder(1.0)
                cell.setFormat(cf)
                # Qt 6.10's Markdown importer can insert a stray empty leading block
                # inside cell (0, 0) when a table follows a blockquote/HR.
                first_block = cell.firstCursorPosition().block()
                last_pos = cell.lastCursorPosition().position()
                if (first_block.isValid() and not first_block.text()
                        and first_block.next().isValid()
                        and first_block.next().position() <= last_pos):
                    c.setPosition(first_block.position())
                    c.setPosition(first_block.next().position(), QTextCursor.KeepAnchor)
                    c.removeSelectedText()
                b = cell.firstCursorPosition().block()
                last_pos = cell.lastCursorPosition().position()
                while b.isValid() and b.position() <= last_pos:
                    bf = b.blockFormat()
                    if bf.topMargin() != 0.0 or bf.bottomMargin() != 0.0:
                        bf.setTopMargin(0.0)
                        bf.setBottomMargin(0.0)
                        c.setPosition(b.position())
                        c.setBlockFormat(bf)
                    b = b.next()


def apply_spacing(document, factor, width=0.0, style_inline_code=False, dark=False, line_color=None):
    block = document.begin()
    cursor = None
    default_font = document.defaultFont()
    # Lines with a formula image add the same leading as text lines
    # instead of scaling their taller height, like CSS line-height,
    # which applies to the text and not to inline images.
    leading = (factor - 1) * QFontMetricsF(default_font).lineSpacing()
    default_family_lower = default_font.family().lower()
    fixed_family_lower = _system_fixed_family() if style_inline_code else ""
    base_px = default_font.pixelSize()
    code_px = max(9, round(base_px * 0.92)) if base_px > 0 else 0
    is_first = True

    def edit_cursor():
        nonlocal cursor
        if cursor is None:
            cursor = QTextCursor(document)
            cursor.beginEditBlock()
        return cursor

    while block.isValid():
        style = block.blockFormat()
        block_changed = False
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
            block_changed = True

        if style_inline_code:
            heading_level = style.headingLevel()
            if heading_level in _HEADING_MARGINS:
                want_top, want_bottom = _HEADING_MARGINS[heading_level]
                if is_first:
                    want_top = 0.0
                if abs(style.topMargin() - want_top) > 0.1 or abs(style.bottomMargin() - want_bottom) > 0.1:
                    style.setTopMargin(want_top)
                    style.setBottomMargin(want_bottom)
                    block_changed = True

            # Horizontal rule (---): replace Qt's harsh black ruler with backdrop hairline.
            if style.hasProperty(QTextFormat.BlockTrailingHorizontalRulerWidth):
                style.clearProperty(QTextFormat.BlockTrailingHorizontalRulerWidth)
                style.setProperty(HR_PROP, True)
                style.setTopMargin(10.0)
                style.setBottomMargin(10.0)
                block_changed = True

            # Blockquote (> quote) and GitHub Alerts (> [!NOTE] etc.).
            quote_level = style.intProperty(QTextFormat.BlockQuoteLevel)
            if quote_level <= 0:
                saved_level = style.property(QUOTE_PROP)
                if saved_level:
                    quote_level = int(saved_level)
                elif (block.textList() is None and heading_level == 0
                      and ((style.leftMargin() >= 38.0 and style.rightMargin() >= 38.0)
                           or (style.leftMargin() >= 13.5 and abs(style.rightMargin() - 10.0) < 0.5
                               and abs(style.topMargin() - 6.0) < 0.5))):
                    quote_level = max(1, min(3, round(style.leftMargin() / 14.0))) if style.leftMargin() < 38.0 else 1
            if quote_level > 0:
                want_left = 14.0 * min(quote_level, 3)
                want_right = 10.0
                alert_match = _ALERT_RE.match(block.text())
                alert_kind = alert_match.group(1).lower() if alert_match else (style.property(QUOTE_ALERT_PROP) or "")
                if (style.property(QUOTE_PROP) != quote_level
                        or abs(style.leftMargin() - want_left) > 0.1
                        or abs(style.rightMargin() - want_right) > 0.1
                        or (alert_kind and style.property(QUOTE_ALERT_PROP) != alert_kind)):
                    style.setProperty(QUOTE_PROP, quote_level)
                    if alert_kind:
                        style.setProperty(QUOTE_ALERT_PROP, alert_kind)
                    style.setLeftMargin(want_left)
                    style.setRightMargin(want_right)
                    style.setTopMargin(6.0)
                    style.setBottomMargin(6.0)
                    block_changed = True

        if block_changed:
            c = edit_cursor()
            c.setPosition(block.position())
            c.setBlockFormat(style)

        if formulas == DISPLAY and width > 0:
            fit_display(edit_cursor, block, document, width)
        if style_inline_code:
            _style_block_inline_code(
                edit_cursor,
                block,
                style.headingLevel(),
                default_family_lower,
                fixed_family_lower,
                code_px,
            )
        is_first = False
        block = block.next()

    if style_inline_code:
        _style_tables(document, edit_cursor, dark, line_color)

    if cursor is not None:
        cursor.endEditBlock()


def _style_block_inline_code(edit_cursor, block, heading_level, default_family_lower, fixed_family_lower, code_px):
    heading_size_adj = max(0, 4 - heading_level) if 1 <= heading_level <= 3 else 0
    seen_code_in_heading = False
    iterator = block.begin()
    while not iterator.atEnd():
        fragment = iterator.fragment()
        if _is_inline_code_fragment(fragment, default_family_lower, fixed_family_lower):
            if heading_level > 0:
                seen_code_in_heading = True
            cf = fragment.charFormat()
            current_families = list(cf.fontFamilies() or [])
            # Rust-compiled HTML already sets Cascadia Mono / Consolas + code_px; skip mutations!
            already_modern = bool(current_families) and str(current_families[0]).strip().lower() in (
                "cascadia mono", "consolas", "sf mono", "menlo"
            )
            needs_families = not already_modern and current_families != INLINE_CODE_FAMILIES
            needs_size = heading_level == 0 and code_px > 0 and cf.font().pixelSize() != code_px
            needs_heading = heading_level > 0 and (
                cf.intProperty(QTextFormat.FontSizeAdjustment) != heading_size_adj or cf.fontWeight() < 600
            )
            if needs_families or needs_size or needs_heading:
                updated = QTextCharFormat()
                updated.setProperty(INLINE_CODE_PROP, True)
                updated.setFontFixedPitch(True)
                updated.setFontFamilies(INLINE_CODE_FAMILIES)
                if heading_level > 0:
                    updated.setProperty(QTextFormat.FontSizeAdjustment, heading_size_adj)
                    updated.setFontWeight(700)
                elif code_px > 0:
                    font = cf.font()
                    font.setFamilies(INLINE_CODE_FAMILIES)
                    font.setFixedPitch(True)
                    font.setPixelSize(code_px)
                    updated.setFont(font, QTextCharFormat.FontPropertiesSpecifiedOnly)
                c = edit_cursor()
                c.setPosition(fragment.position())
                c.setPosition(fragment.position() + fragment.length(), QTextCursor.KeepAnchor)
                c.mergeCharFormat(updated)
        elif seen_code_in_heading and not fragment.charFormat().isImageFormat():
            # Qt's Markdown importer resets heading size/weight for prose after inline code.
            cf = fragment.charFormat()
            if cf.intProperty(QTextFormat.FontSizeAdjustment) != heading_size_adj or cf.fontWeight() < 600:
                updated = QTextCharFormat()
                updated.setProperty(QTextFormat.FontSizeAdjustment, heading_size_adj)
                updated.setFontWeight(700)
                c = edit_cursor()
                c.setPosition(fragment.position())
                c.setPosition(fragment.position() + fragment.length(), QTextCursor.KeepAnchor)
                c.mergeCharFormat(updated)
        iterator += 1


def _compute_table_bands(document, doc_layout):
    """Return full-bleed (QRectF, is_header) row tints aligned tightly to native QTextTable grid lines."""
    bands = []
    for frame in document.rootFrame().childFrames():
        if not isinstance(frame, QTextTable):
            continue
        rows, cols = frame.rows(), frame.columns()
        if rows <= 0 or cols <= 0:
            continue
        tleft, tright = None, None
        row_bounds = []
        for r in range(rows):
            rtop, rbot = None, None
            for c_idx in range(cols):
                cell = frame.cellAt(r, c_idx)
                cf = cell.format().toTableCellFormat()
                top_pad = cf.topPadding()
                bot_pad = cf.bottomPadding()
                left_pad = cf.leftPadding()
                right_pad = cf.rightPadding()
                b = cell.firstCursorPosition().block()
                last_pos = cell.lastCursorPosition().position()
                while b.isValid() and b.position() <= last_pos:
                    br = doc_layout.blockBoundingRect(b)
                    if br.isValid():
                        ct = br.top() - top_pad
                        cb = br.bottom() + bot_pad
                        cl = br.left() - left_pad
                        cr = br.right() + right_pad
                        rtop = ct if rtop is None else min(rtop, ct)
                        rbot = cb if rbot is None else max(rbot, cb)
                        tleft = cl if tleft is None else min(tleft, cl)
                        tright = cr if tright is None else max(tright, cr)
                    b = b.next()
            row_bounds.append((rtop, rbot))
        if tleft is None or tright is None or tright - tleft <= 2.0:
            continue
        for r, (rtop, rbot) in enumerate(row_bounds):
            if rtop is None or rbot is None:
                continue
            if r == 0 or r % 2 == 0:
                if rbot > rtop:
                    bands.append((QRectF(tleft + 0.5, rtop + 0.5, tright - tleft - 1.0, rbot - rtop - 1.0), r == 0))
    return bands


def compute_prose_decorations(document, max_width=0.0):
    """Return (code_rects, quote_boxes, hr_lines, table_bands) in document coordinates in a single pass."""
    if document is None or not shiboken6.isValid(document):
        return [], [], [], []
    doc_layout = document.documentLayout()
    if doc_layout is None:
        return [], [], [], []
    default_family_lower = document.defaultFont().family().lower()
    fixed_family_lower = _system_fixed_family()
    code_rects = []
    quote_boxes = []
    hr_lines = []
    active_quote = None
    doc_margin = document.documentMargin()
    block = document.begin()
    while block.isValid():
        bf = block.blockFormat()
        layout = block.layout()
        frame = None

        # Horizontal rules
        if bf.property(HR_PROP):
            if active_quote is not None:
                quote_boxes.append(active_quote)
                active_quote = None
            frame = doc_layout.blockBoundingRect(block)
            right = (max_width - doc_margin) if max_width > doc_margin * 2 else frame.right()
            y = frame.y() + max(4.0, frame.height() / 2.0)
            if right > doc_margin + 8.0:
                hr_lines.append((doc_margin, y, right))
            block = block.next()
            continue

        # Blockquotes (merge consecutive quote blocks into one continuous vertical bar + card,
        # unless a new GitHub Alert marker starts a distinct callout card)
        qlevel = bf.property(QUOTE_PROP) or bf.intProperty(QTextFormat.BlockQuoteLevel)
        if qlevel and int(qlevel) > 0:
            frame = doc_layout.blockBoundingRect(block)
            alert_match = _ALERT_RE.match(block.text())
            starts_alert = bool(alert_match)
            alert_kind = alert_match.group(1).lower() if alert_match else str(bf.property(QUOTE_ALERT_PROP) or "")
            qx = max(doc_margin, frame.x() - 12.0)
            qright = (max_width - doc_margin) if max_width > qx + 20.0 else frame.right() + 6.0
            qtop = max(0.0, frame.y() - 3.0)
            qbottom = frame.y() + frame.height() + 3.0
            can_merge = (
                active_quote is not None
                and not starts_alert
                and abs(active_quote[0] - qx) < 4.0
                and qtop <= active_quote[3] + 18.0
                and (not alert_kind or alert_kind == active_quote[4])
            )
            if can_merge:
                active_quote[2] = max(active_quote[2], qright)
                active_quote[3] = max(active_quote[3], qbottom)
            else:
                if active_quote is not None:
                    quote_boxes.append(active_quote)
                active_quote = [qx, qtop, qright, qbottom, alert_kind]
        else:
            if active_quote is not None:
                quote_boxes.append(active_quote)
                active_quote = None

        # Inline code pills (only compute blockBoundingRect when inline code is actually present!)
        if layout is not None and layout.lineCount() > 0:
            block_pos = block.position()
            runs = []
            iterator = block.begin()
            while not iterator.atEnd():
                fragment = iterator.fragment()
                if _is_inline_code_fragment(fragment, default_family_lower, fixed_family_lower):
                    rel_start = fragment.position() - block_pos
                    rel_end = rel_start + fragment.length()
                    if runs and runs[-1][1] == rel_start:
                        runs[-1] = (runs[-1][0], rel_end)
                    else:
                        runs.append((rel_start, rel_end))
                iterator += 1
            if runs:
                if frame is None:
                    frame = doc_layout.blockBoundingRect(block)
                block_text = block.text()
                line_pills = {}
                for rel_start, rel_end in runs:
                    if rel_end <= rel_start:
                        continue
                    first_line = layout.lineForTextPosition(rel_start)
                    last_line = layout.lineForTextPosition(max(rel_start, rel_end - 1))
                    if not first_line.isValid() or not last_line.isValid():
                        continue
                    for line_num in range(first_line.lineNumber(), last_line.lineNumber() + 1):
                        line = layout.lineAt(line_num)
                        if not line.isValid():
                            continue
                        line_start = line.textStart()
                        line_end = line_start + line.textLength()
                        seg_start = max(rel_start, line_start)
                        seg_end = min(rel_end, line_end)
                        if seg_end < rel_end:
                            while seg_end > seg_start and block_text[seg_end - 1].isspace():
                                seg_end -= 1
                        if seg_start > rel_start:
                            while seg_start < seg_end and block_text[seg_start].isspace():
                                seg_start += 1
                        if seg_end <= seg_start:
                            continue
                        x1 = line.cursorToX(seg_start)
                        x2 = line.cursorToX(seg_end)
                        x1 = x1[0] if isinstance(x1, tuple) else x1
                        x2 = x2[0] if isinstance(x2, tuple) else x2
                        left, right = (x1, x2) if x1 <= x2 else (x2, x1)
                        if right - left < 0.5:
                            continue
                        pad_l = 3.5 if (seg_start == line_start or block_text[seg_start - 1].isspace()) else 1.5
                        pad_r = 3.5 if (seg_end >= len(block_text) or seg_end == line_end or block_text[seg_end].isspace()) else 1.5
                        pill_left = max(0.0, frame.x() + left - pad_l)
                        pill_right = frame.x() + right + pad_r
                        if max_width > 0:
                            pill_right = min(max_width, pill_right)
                        glyph_h = line.ascent() + line.descent()
                        if glyph_h <= 0:
                            glyph_h = line.height()
                        pad_y = min(1.5, max(0.5, (line.height() - glyph_h) / 2.0 + 0.75))
                        pill_top = frame.y() + line.y() - pad_y * 0.4
                        pill_h = glyph_h + pad_y * 1.4
                        if line.height() > 0 and pill_h > line.height() - 1.5:
                            pill_h = max(glyph_h, line.height() - 1.5)
                            pill_top = frame.y() + line.y() + max(0.0, (line.height() - pill_h) / 2.0)
                        line_pills.setdefault(line_num, []).append([pill_left, pill_top, pill_right, pill_h])
                for pills in line_pills.values():
                    pills.sort(key=lambda item: item[0])
                    for i in range(1, len(pills)):
                        prev = pills[i - 1]
                        cur = pills[i]
                        if prev[2] + 1.5 > cur[0]:
                            mid = (prev[2] + cur[0]) / 2.0
                            prev[2] = max(prev[0] + 2.0, mid - 0.75)
                            cur[0] = min(cur[2] - 2.0, mid + 0.75)
                    for pill_left, pill_top, pill_right, pill_h in pills:
                        if pill_right - pill_left >= 2.0 and pill_h >= 2.0:
                            code_rects.append(QRectF(pill_left, pill_top, pill_right - pill_left, pill_h))
        block = block.next()

    if active_quote is not None:
        quote_boxes.append(active_quote)
    table_bands = _compute_table_bands(document, doc_layout)
    return code_rects, [tuple(q) for q in quote_boxes], hr_lines, table_bands


def compute_inline_code_rects(document, max_width=0.0):
    """Return rounded pill QRectF geometry in document coordinates for every inline code run."""
    return compute_prose_decorations(document, max_width)[0]


class InlineCodeBackdrop(QObject):
    """Zero-texture SceneGraph geometry provider for inline code pills, blockquotes, HRs, and table row tints.

    Emits a bounded flat list of GPU-native Rectangle descriptors instead of using
    QQuickPaintedItem, so zero CPU QImage/FBO textures are ever allocated or uploaded.
    """

    changed = Signal()
    itemsChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._quick = self._document = None
        self._enabled = True
        self._paused = False
        self._dark = False
        self._width = 0.0
        self._pill_color = QColor(28, 41, 64, 18)
        self._pill_border = QColor(0, 0, 0, 0)
        self._line_color = QColor("#e3e8f0")
        self._ink_color = QColor("#182238")
        self._radius = 4.5
        self._rects = []
        self._quotes = []
        self._hrs = []
        self._tables = []
        self._items = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._update)

    def get_document(self):
        return self._quick

    def set_document(self, quick):
        if quick is self._quick:
            return
        if self._document is not None and shiboken6.isValid(self._document):
            try:
                self._document.contentsChanged.disconnect(self._schedule_fast)
            except Exception:
                pass
        self._quick = quick
        self._document = quick.textDocument() if quick else None
        if self._document is not None:
            self._document.contentsChanged.connect(self._schedule_fast)
        self._schedule_fast()
        self.changed.emit()

    document = Property(QObject, get_document, set_document, notify=changed)

    def get_enabled(self):
        return self._enabled

    def set_enabled(self, value):
        flag = bool(value)
        if flag != self._enabled:
            self._enabled = flag
            self._schedule_fast()
            self.changed.emit()

    active = Property(bool, get_enabled, set_enabled, notify=changed)

    def get_paused(self):
        return self._paused

    def set_paused(self, value):
        flag = bool(value)
        if flag != self._paused:
            self._paused = flag
            if not flag:
                self._schedule(32)
            self.changed.emit()

    paused = Property(bool, get_paused, set_paused, notify=changed)

    def get_width(self):
        return self._width

    def set_width(self, value):
        val = float(value)
        if abs(val - self._width) > 0.5:
            first = self._width <= 0.0
            self._width = val
            # Debounce during window/pane resize so dragging stays 60-120fps.
            self._schedule(16 if first else 90)
            self.changed.emit()

    layoutWidth = Property(float, get_width, set_width, notify=changed)

    def get_dark(self):
        return self._dark

    def set_dark(self, value):
        flag = bool(value)
        if flag != self._dark:
            self._dark = flag
            self._rebuild_items()
            self.changed.emit()
            self.itemsChanged.emit()

    dark = Property(bool, get_dark, set_dark, notify=changed)

    def get_pill_color(self):
        return self._pill_color

    def set_pill_color(self, value):
        color = QColor(value)
        if color != self._pill_color:
            self._pill_color = color
            self._rebuild_items()
            self.changed.emit()
            self.itemsChanged.emit()

    pillColor = Property(QColor, get_pill_color, set_pill_color, notify=changed)

    def get_pill_border(self):
        return self._pill_border

    def set_pill_border(self, value):
        color = QColor(value)
        if color != self._pill_border:
            self._pill_border = color
            self._rebuild_items()
            self.changed.emit()
            self.itemsChanged.emit()

    pillBorderColor = Property(QColor, get_pill_border, set_pill_border, notify=changed)

    def get_line_color(self):
        return self._line_color

    def set_line_color(self, value):
        color = QColor(value)
        if color != self._line_color:
            self._line_color = color
            self._rebuild_items()
            self.changed.emit()
            self.itemsChanged.emit()

    lineColor = Property(QColor, get_line_color, set_line_color, notify=changed)

    def get_ink_color(self):
        return self._ink_color

    def set_ink_color(self, value):
        color = QColor(value)
        if color != self._ink_color:
            self._ink_color = color
            self._rebuild_items()
            self.changed.emit()
            self.itemsChanged.emit()

    inkColor = Property(QColor, get_ink_color, set_ink_color, notify=changed)

    def get_radius(self):
        return self._radius

    def set_radius(self, value):
        val = float(value)
        if val != self._radius:
            self._radius = val
            self._rebuild_items()
            self.changed.emit()
            self.itemsChanged.emit()

    radius = Property(float, get_radius, set_radius, notify=changed)
    hasCode = Property(bool, lambda self: bool(self._items), notify=itemsChanged)
    pillCount = Property(int, lambda self: len(self._rects), notify=itemsChanged)
    quoteCount = Property(int, lambda self: len(self._quotes), notify=itemsChanged)
    items = Property('QVariantList', lambda self: self._items, notify=itemsChanged)

    @Slot()
    def refresh(self):
        self._schedule_fast()

    @Slot()
    def _schedule_fast(self, *_args):
        self._schedule(16)

    def _schedule(self, delay_ms):
        if self._paused:
            return
        if not self._timer.isActive() or delay_ms > self._timer.interval():
            self._timer.setInterval(delay_ms)
        self._timer.start()

    def _rebuild_items(self):
        out = []
        # 1. Full-bleed native table header & zebra row tints (translucent Theme.ink so every theme & wallpaper harmonizes)
        if self._tables:
            header_bg = QColor(self._ink_color)
            header_bg.setAlphaF(0.08 if self._dark else 0.055)
            zebra_bg = QColor(self._ink_color)
            zebra_bg.setAlphaF(0.035 if self._dark else 0.024)
            transparent = QColor(0, 0, 0, 0)
            for rect, is_header in self._tables:
                if len(out) >= MAX_DECOR_RECTS:
                    break
                out.append({
                    "x": rect.x(), "y": rect.y(), "w": rect.width(), "h": rect.height(),
                    "r": 0.0, "c": header_bg if is_header else zebra_bg, "bc": transparent, "bw": 0,
                })
        # 2. Blockquote cards & left accent bars
        palette = _ALERT_COLORS[self._dark]
        transparent = QColor(0, 0, 0, 0)
        for qx, qtop, qright, qbottom, alert_kind in self._quotes:
            if len(out) + 2 > MAX_DECOR_RECTS:
                break
            bar_color, bg_color = palette.get(alert_kind, palette[""])
            out.append({
                "x": qx, "y": qtop, "w": max(4.0, qright - qx), "h": max(4.0, qbottom - qtop),
                "r": 5.0, "c": bg_color, "bc": transparent, "bw": 0,
            })
            out.append({
                "x": qx, "y": qtop + 1.0, "w": 3.0, "h": max(2.0, qbottom - qtop - 2.0),
                "r": 1.5, "c": bar_color, "bc": transparent, "bw": 0,
            })
        # 3. Horizontal rules
        for x1, y, x2 in self._hrs:
            if len(out) >= MAX_DECOR_RECTS:
                break
            out.append({
                "x": x1, "y": y, "w": max(1.0, x2 - x1), "h": 1.0,
                "r": 0.0, "c": self._line_color, "bc": transparent, "bw": 0,
            })
        # 4. Inline code pills
        bw = 1 if self._pill_border.alpha() > 0 else 0
        for rect in self._rects:
            if len(out) >= MAX_DECOR_RECTS:
                break
            out.append({
                "x": rect.x(), "y": rect.y(), "w": rect.width(), "h": rect.height(),
                "r": self._radius, "c": self._pill_color, "bc": self._pill_border, "bw": bw,
            })
        self._items = out

    @Slot()
    def _update(self):
        if self._paused:
            return
        rects, quotes, hrs, tables = [], [], [], []
        if self._enabled and self._document is not None and shiboken6.isValid(self._document):
            rects, quotes, hrs, tables = compute_prose_decorations(self._document, self._width)
        changed = rects != self._rects or quotes != self._quotes or hrs != self._hrs or tables != self._tables
        if changed:
            self._rects, self._quotes, self._hrs, self._tables = rects, quotes, hrs, tables
            self._rebuild_items()
            self.changed.emit()
            self.itemsChanged.emit()


class DiffLineBackdrop(QObject):
    """Zero-texture SceneGraph line-band provider for fenced ```diff blocks."""

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._quick = self._document = None
        self._enabled = False
        self._dark = False
        self._raw_bands = []
        self._bands = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._update)

    def get_document(self):
        return self._quick

    def set_document(self, quick):
        if quick is self._quick:
            return
        if self._document is not None and shiboken6.isValid(self._document):
            try:
                self._document.contentsChanged.disconnect(self._schedule)
            except Exception:
                pass
        self._quick = quick
        self._document = quick.textDocument() if quick else None
        if self._document is not None:
            self._document.contentsChanged.connect(self._schedule)
        self._schedule()
        self.changed.emit()

    document = Property(QObject, get_document, set_document, notify=changed)

    def get_enabled(self):
        return self._enabled

    def set_enabled(self, value):
        flag = bool(value)
        if flag != self._enabled:
            self._enabled = flag
            self._schedule()
            self.changed.emit()

    active = Property(bool, get_enabled, set_enabled, notify=changed)

    def get_dark(self):
        return self._dark

    def set_dark(self, value):
        flag = bool(value)
        if flag != self._dark:
            self._dark = flag
            self._rebuild_bands()
            self.changed.emit()

    dark = Property(bool, get_dark, set_dark, notify=changed)
    hasBands = Property(bool, lambda self: bool(self._bands), notify=changed)
    bands = Property('QVariantList', lambda self: self._bands, notify=changed)

    @Slot()
    def refresh(self):
        self._schedule()

    @Slot()
    def _schedule(self, *_args):
        if self._enabled or self._bands:
            self._timer.start()

    def _rebuild_bands(self):
        colors = (
            {"add": QColor(46, 160, 67, 36), "del": QColor(248, 81, 73, 36), "hunk": QColor(56, 139, 253, 28)}
            if self._dark
            else {"add": QColor(46, 160, 67, 26), "del": QColor(248, 81, 73, 24), "hunk": QColor(37, 99, 235, 20)}
        )
        self._bands = [{"y": y, "h": h, "c": colors[kind]} for y, h, kind in self._raw_bands[:MAX_DIFF_BANDS]]

    @Slot()
    def _update(self):
        raw = []
        if self._enabled and self._document is not None and shiboken6.isValid(self._document):
            from . import native_core
            doc_layout = self._document.documentLayout()
            classified = native_core.classify_diff_lines(self._document.toPlainText())
            if classified is not None:
                for line_idx, kind in classified[:MAX_DIFF_BANDS]:
                    block = self._document.findBlockByNumber(line_idx)
                    if block.isValid():
                        rect = doc_layout.blockBoundingRect(block)
                        if rect.height() > 0:
                            raw.append((rect.y(), rect.height(), kind))
            else:
                block = self._document.begin()
                while block.isValid() and len(raw) < MAX_DIFF_BANDS:
                    text = block.text()
                    kind = ""
                    if text.startswith("+") and not text.startswith("+++"):
                        kind = "add"
                    elif text.startswith("-") and not text.startswith("---"):
                        kind = "del"
                    elif text.startswith("@@"):
                        kind = "hunk"
                    if kind:
                        rect = doc_layout.blockBoundingRect(block)
                        if rect.height() > 0:
                            raw.append((rect.y(), rect.height(), kind))
                    block = block.next()
        if raw != self._raw_bands:
            self._raw_bands = raw
            self._rebuild_bands()
            self.changed.emit()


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
