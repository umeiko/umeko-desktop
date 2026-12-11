"""TextSpacing must skip no-op edit blocks so width changes do not emit contentsChange."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OFFSCREEN_CHILD = '--offscreen-child' in sys.argv

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
from PySide6.QtCore import QObject
from PySide6.QtGui import QFont, QGuiApplication, QTextCursor, QTextDocument, QTextImageFormat, QTextTable
from PySide6.QtQml import QJSEngine
from app.text_spacing import (
    HR_PROP,
    INLINE_CODE_FAMILIES,
    INLINE_CODE_PROP,
    QUOTE_ALERT_PROP,
    QUOTE_PROP,
    TABLE_THEME_PROP,
    TextSpacing,
    apply_spacing,
    compute_inline_code_rects,
    compute_prose_decorations,
)


class QuickDocument(QObject):
    def __init__(self, document, parent=None):
        super().__init__(parent)
        self.document = document

    def textDocument(self):
        return self.document


class TextSpacingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if OFFSCREEN_CHILD:
            cls.app = QGuiApplication([])

    def run_in_child(self):
        result = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), '--offscreen-child', self._testMethodName],
            cwd=ROOT,
            env=dict(os.environ, QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software', PYTHONUTF8='1'),
            capture_output=True, text=True, encoding='utf-8', timeout=15,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_heading_weight_preserves_body_emphasis_and_text(self):
        if not OFFSCREEN_CHILD:
            self.run_in_child()
            return
        document = QTextDocument()
        from app.chat_presentation import qt_markdown_html
        document.setHtml(qt_markdown_html("# Heading `x` after **strong**\n\nRegular **strong** and `code`"))
        original = document.toPlainText()
        apply_spacing(document, 1.35)
        heading = document.begin()
        self.assertEqual(heading.begin().fragment().charFormat().fontWeight(), QFont.DemiBold)
        runs = heading.begin()
        while not runs.atEnd():
            run = runs.fragment()
            if run.text().strip() in ("after", "strong"):
                self.assertEqual(run.charFormat().fontWeight(), 700 if run.text() == "strong" else 600)
            runs += 1
        fragment = heading.next().begin()
        formats = {}
        while not fragment.atEnd():
            run = fragment.fragment()
            formats[run.text()] = run.charFormat()
            fragment += 1
        self.assertEqual(formats["Regular "].fontWeight(), QFont.Normal)
        self.assertEqual(formats["strong"].fontWeight(), QFont.Bold)
        self.assertIn("monospace", formats["code"].fontFamilies())
        self.assertEqual(document.toPlainText(), original)

    def test_noop_width_updates_do_not_emit_contents_change(self):
        if not OFFSCREEN_CHILD:
            self.run_in_child()
            return
        parent = QObject()
        document = QTextDocument(parent)
        document.setPlainText('First paragraph.\nSecond paragraph.')
        quick = QuickDocument(document, parent)
        spacing = TextSpacing(parent)
        spacing.factor = 1.4
        spacing.document = quick
        changes = []
        document.contentsChanged.connect(lambda: changes.append(True))
        for width in (700.0, 697.0, 694.0, 720.0):
            spacing.width = width
        self.assertEqual(changes, [], 'Unchanged prose should not open an edit block on width changes')
        self.assertAlmostEqual(document.begin().blockFormat().lineHeight(), 140.0)

    def test_display_formula_scales_only_when_image_size_changes(self):
        if not OFFSCREEN_CHILD:
            self.run_in_child()
            return
        parent = QObject()
        document = QTextDocument(parent)
        cursor = QTextCursor(document)
        fmt = QTextImageFormat()
        fmt.setName('image://umath/dtest-formula')
        fmt.setWidth(400.0)
        fmt.setHeight(80.0)
        cursor.insertImage(fmt)
        apply_spacing(document, 1.35, width=600.0)
        changes = []
        document.contentsChanged.connect(lambda: changes.append(True))
        # Wide enough that scale remains 1.0: no edit block should be opened.
        apply_spacing(document, 1.35, width=560.0)
        self.assertEqual(changes, [])
        # Narrower than natural width: formula shrinks once, then steady width is a no-op.
        apply_spacing(document, 1.35, width=220.0)
        self.assertEqual(len(changes), 1)
        shrunk = document.begin().begin().fragment().charFormat().toImageFormat().width()
        self.assertLess(shrunk, 220.0)
        changes.clear()
        apply_spacing(document, 1.35, width=220.0)
        self.assertEqual(changes, [])

    def test_inline_code_styling_is_idempotent_and_survives_html_roundtrip(self):
        if not OFFSCREEN_CHILD:
            self.run_in_child()
            return
        parent = QObject()
        source = '## 你的 `main` 情况\n\n已提交 `foo_bar` 到 `origin/main`（`64fe2673`）。'
        doc = QTextDocument(parent)
        font = doc.defaultFont()
        font.setPixelSize(13)
        doc.setDefaultFont(font)
        doc.setTextWidth(320.0)
        doc.setMarkdown(source)
        apply_spacing(doc, 1.2, style_inline_code=True)
        changes = []
        doc.contentsChanged.connect(lambda: changes.append(True))
        apply_spacing(doc, 1.2, style_inline_code=True)
        self.assertEqual(changes, [], 'Repeated inline code styling must be a no-op')
        rects = compute_inline_code_rects(doc, 320.0)
        self.assertEqual(len(rects), 4)
        # Heading prose after inline code must keep heading weight/size.
        heading = doc.begin()
        it = heading.begin()
        while not it.atEnd():
            frag = it.fragment()
            self.assertGreaterEqual(frag.charFormat().fontWeight(), 600, frag.text())
            it += 1
        # Prepared history RichText roundtrip (toHtml -> setHtml) must still detect inline code.
        html = doc.toHtml()
        doc2 = QTextDocument(parent)
        doc2.setDefaultFont(font)
        doc2.setTextWidth(320.0)
        doc2.setHtml(html)
        apply_spacing(doc2, 1.2, style_inline_code=True)
        rects2 = compute_inline_code_rects(doc2, 320.0)
        self.assertEqual(len(rects2), 4)
        code_frags = []
        b = doc2.begin()
        while b.isValid():
            it = b.begin()
            while not it.atEnd():
                f = it.fragment()
                fams = list(f.charFormat().fontFamilies() or [])
                if fams and fams[0] == INLINE_CODE_FAMILIES[0]:
                    code_frags.append(f.text())
                it += 1
            b = b.next()
        self.assertEqual(code_frags, ['main', 'foo_bar', 'origin/main', '64fe2673'])

    def test_tables_blockquotes_alerts_hr_and_code_paths(self):
        if not OFFSCREEN_CHILD:
            self.run_in_child()
            return
        parent = QObject()
        md = (
            "> [!WARNING]\n"
            "> 注意检查 `app/qml/Main.qml:946`。\n\n"
            "---\n\n"
            "| 列A | 列B |\n"
            "| --- | --- |\n"
            "| `x` | 1 |\n"
            "| `y` | 2 |\n"
        )
        doc = QTextDocument(parent)
        doc.setTextWidth(620.0)
        doc.setMarkdown(md)
        apply_spacing(doc, 1.2, style_inline_code=True, dark=False)
        changes = []
        doc.contentsChanged.connect(lambda: changes.append(True))
        apply_spacing(doc, 1.2, style_inline_code=True, dark=False)
        self.assertEqual(changes, [], 'Table/quote/HR styling must be idempotent')
        code_rects, quotes, hrs, table_bands = compute_prose_decorations(doc, 620.0)
        self.assertEqual(len(code_rects), 3)
        self.assertEqual(len(quotes), 1)
        self.assertEqual(quotes[0][4], 'warning')
        self.assertEqual(len(hrs), 1)
        self.assertGreaterEqual(len(table_bands), 2)
        tables = [f for f in doc.rootFrame().childFrames() if isinstance(f, QTextTable)]
        self.assertEqual(len(tables), 1)
        self.assertTrue(str(tables[0].format().property(TABLE_THEME_PROP)).startswith('light:'))
        self.assertTrue(tables[0].format().borderCollapse())
        # Theme switch updates table palette cleanly.
        apply_spacing(doc, 1.2, style_inline_code=True, dark=True)
        self.assertTrue(str(tables[0].format().property(TABLE_THEME_PROP)).startswith('dark:'))
        # Nested fenced code blocks in markdown.js
        engine = QJSEngine()
        script = (ROOT / 'app/qml/markdown.js').read_text(encoding='utf-8').replace('.pragma library', '', 1)
        self.assertFalse(engine.evaluate(script).isError())
        nested = "- Step 1:\n    ```python\n    x = 1\n    print(x)\n    ```\n> Quote:\n> ```diff\n> -old\n> +new\n> ```\n"
        parsed = engine.globalObject().property('blocks').call([nested, True, False]).toVariant()
        code_blocks = [b for b in parsed if b['code']]
        self.assertEqual(len(code_blocks), 2)
        self.assertEqual(code_blocks[0]['language'], 'python')
        self.assertEqual(code_blocks[0]['text'], 'x = 1\nprint(x)')
        self.assertGreater(code_blocks[0]['indent'], 0)
        self.assertEqual(code_blocks[1]['language'], 'diff')
        self.assertEqual(code_blocks[1]['text'], '-old\n+new')
        self.assertGreater(code_blocks[1]['indent'], 0)


if __name__ == '__main__':
    if OFFSCREEN_CHILD:
        suite = unittest.defaultTestLoader.loadTestsFromName(f'TextSpacingTests.{sys.argv[-1]}', sys.modules[__name__])
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        sys.exit(0 if result.wasSuccessful() else 1)
    unittest.main()
