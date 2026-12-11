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
from PySide6.QtGui import QFont, QGuiApplication, QTextCursor, QTextDocument, QTextImageFormat
from app.text_spacing import TextSpacing, apply_spacing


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
        document.setMarkdown("# Heading\n\nRegular **strong** and `code`")
        original = document.toPlainText()
        apply_spacing(document, 1.35)
        heading = document.begin()
        self.assertEqual(heading.begin().fragment().charFormat().fontWeight(), QFont.DemiBold)
        fragment = heading.next().begin()
        formats = {}
        while not fragment.atEnd():
            run = fragment.fragment()
            formats[run.text()] = run.charFormat()
            fragment += 1
        self.assertEqual(formats["Regular "].fontWeight(), QFont.Normal)
        self.assertEqual(formats["strong"].fontWeight(), QFont.Bold)
        self.assertTrue(formats["code"].fontFixedPitch())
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


if __name__ == '__main__':
    if OFFSCREEN_CHILD:
        suite = unittest.defaultTestLoader.loadTestsFromName(f'TextSpacingTests.{sys.argv[-1]}', sys.modules[__name__])
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        sys.exit(0 if result.wasSuccessful() else 1)
    unittest.main()
