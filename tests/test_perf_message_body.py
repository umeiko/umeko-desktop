"""Exercise the actual MessageBody delegates without a desktop window or clipboard."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ.setdefault("UMEKO_PET_TEST_MUTE", "1")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import shiboken6
from PySide6.QtCore import QEventLoop, QMetaObject, QTimer, QUrl
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QSignalSpy

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.syntax_highlight import SyntaxHighlighter, register_text_types
from tests.test_preview_channel import isolated_test_module, qt_application

QML = ROOT / "app/qml"
FENCE = "~~~python\nreturn 42\n~~~"


class MessageBodyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_application()
        register_text_types()

    def setUp(self):
        self.engine = QQmlEngine()
        self.addCleanup(shiboken6.delete, self.engine)
        self.warnings = []
        self.engine.warnings.connect(lambda errors: self.warnings.extend(e.toString() for e in errors))
        backend = QQmlComponent(self.engine, self.engine)
        backend.setData(b"""
            import QtQuick
            QtObject {
                property var themeStyle: ({base: "light"})
                property var interfaceSettings: ({})
                property real fontScale: 1
                property string language: "en"
                property string iconStyle: "line"
                property string lineSpacing: "standard"
                property bool busy: true
                property bool nativeRendering: false
                property string copied
                signal rendered()
                signal viewChanged()
                signal ready(string key)
                function copy(text) { copied = text }
                function renderMarkdownHtml(text, dark, pixels) {
                    rendered()
                    return nativeRendering ? "<p>" + text + "</p>" : ""
                }
            }
        """, QUrl())
        self.backend = backend.create()
        self.assertIsNotNone(self.backend, backend.errorString())
        self.engine.rootContext().setContextProperty("backend", self.backend)
        self.engine.rootContext().setContextProperty("mermaidRenderer", self.backend)
        self.renders = QSignalSpy(self.backend.rendered)
        component = QQmlComponent(self.engine, QUrl.fromLocalFile(str(QML / "MessageBody.qml")), self.engine)
        self.assertTrue(component.isReady(), component.errorString())
        self.body = component.createWithInitialProperties({"width": 640, "messageIndex": 3, "blockOffset": 10})
        self.body.setParent(self.engine)
        self.created = 0
        init = SyntaxHighlighter.__init__

        def counted(instance, *args, **kwargs):
            self.created += 1
            init(instance, *args, **kwargs)

        counter = patch.object(SyntaxHighlighter, "__init__", counted)
        counter.start()
        self.addCleanup(counter.stop)

    def tearDown(self):
        self.assertEqual(self.warnings, [])

    def show(self, text):
        self.body.setProperty("text", text)

    def item(self, name) -> QQuickItem:
        pending = [self.body]
        while pending:
            item = pending.pop()
            if item.objectName() == name:
                return item
            pending.extend(item.childItems())
        self.fail(f"Missing {name}: {self.warnings}")

    def test_append_and_tail_edit_only_touch_the_tail(self):
        prefix = ("Intro\n" + FENCE + "\n") * 8
        self.show(prefix + "tail")
        first = self.item("codeBlock_1")
        first.select(0, 6)
        original = self.item("wrapCode_1").property("text")
        QMetaObject.invokeMethod(self.item("wrapCode_1"), "clicked")
        wrapped = self.item("wrapCode_1").property("text")
        self.assertNotEqual(original, wrapped)
        self.assertEqual(self.created, 8)
        calls = self.renders.count()
        self.show(prefix + "tail!")
        self.assertEqual(self.renders.count() - calls, 1)
        self.show(prefix + "tail!\n" + FENCE)
        self.assertEqual(self.created, 9)
        self.assertIs(self.item("codeBlock_1"), first)
        self.assertEqual(first.property("selectedText"), "return")
        self.assertEqual(self.item("wrapCode_1").property("text"), wrapped)
        self.assertEqual(self.item("codeBlock_17").property("text"), "return 42")

    def test_middle_edit_insert_and_remove_keep_the_suffix_and_offsets(self):
        self.show(FENCE + "\nmiddle\n" + FENCE)
        first, last = self.item("codeBlock_0"), self.item("codeBlock_2")
        self.show(FENCE + "\nchanged\n> > ~~~js\n> > let x = 1\n> > ~~~\nafter\n" + FENCE)
        self.assertIs(self.item("codeBlock_4"), last)
        self.assertEqual(last.property("blockIndex"), 14)
        self.assertEqual(self.item("selectText_3_11").property("textDocument").textDocument().toPlainText(), "changed")
        QMetaObject.invokeMethod(self.item("copyCode_2"), "clicked")
        self.assertEqual(self.backend.property("copied"), "let x = 1")
        self.show(FENCE + "\n" + FENCE)
        self.assertIs(self.item("codeBlock_0"), first)
        self.assertIs(self.item("codeBlock_1"), last)
        self.assertEqual(last.property("blockIndex"), 11)
        self.assertEqual(self.created, 3)

    def test_reopen_change_language_and_close_fence(self):
        self.show(FENCE)
        code = self.item("codeBlock_0")
        self.show("~~~js\nlet n = 3")
        self.assertEqual(code.property("text"), "let n = 3")
        self.assertEqual(code.property("syntaxColors").property("language"), "javascript")
        self.show("~~~js\nlet n = 32\n~~~\nnext")
        self.assertEqual(code.property("text"), "let n = 32")
        self.assertEqual(self.item("selectText_3_11").property("textDocument").textDocument().toPlainText(), "next")
        self.assertEqual(self.created, 1)

    def test_copy_feedback_tracks_the_copied_text(self):
        self.show(FENCE)
        button = self.item("copyCode_0")
        QMetaObject.invokeMethod(button, "clicked")
        self.show(FENCE + "\ntail")
        self.assertTrue(button.property("copied"))
        self.show(FENCE.replace("42", "43") + "\ntail\n" + FENCE)
        self.assertIs(self.item("copyCode_0"), button)
        self.assertFalse(button.property("copied"))
        QMetaObject.invokeMethod(button, "clicked")
        self.assertEqual(self.backend.property("copied"), "return 43")

    def test_session_model_change_resets_equal_blocks_at_the_same_index(self):
        component = QQmlComponent(self.engine, self.engine)
        component.setData(b"""
            import QtQuick
            import "."
            ChatSelection {
                view: ListView { model: ListModel {} }
                function switchModel() { view.model = other }
                property ListModel other: ListModel {}
            }
        """, QUrl.fromLocalFile(str(QML / "SessionFixture.qml")))
        selection = component.create()
        self.assertIsNotNone(selection, component.errorString())
        selection.setParent(self.engine)
        self.body.setProperty("selectionController", selection)
        self.show(FENCE)
        button = self.item("wrapCode_0")
        initial = button.property("text")
        QMetaObject.invokeMethod(button, "clicked")
        QMetaObject.invokeMethod(self.item("copyCode_0"), "clicked")
        QMetaObject.invokeMethod(selection, "switchModel")
        self.assertEqual(self.item("wrapCode_0").property("text"), initial)
        self.assertFalse(self.item("copyCode_0").property("copied"))
        self.assertEqual(self.created, 2)

    def test_theme_and_scale_update_the_existing_document(self):
        self.show(FENCE)
        editor = self.item("codeBlock_0")
        syntax = editor.property("syntaxColors")
        loop = QEventLoop()
        syntax.changed.connect(lambda: loop.quit() if syntax.property("status") == "highlighted" else None)
        QTimer.singleShot(5000, loop.quit)
        loop.exec()
        self.assertEqual(syntax.property("status"), "highlighted")
        document = editor.property("textDocument").textDocument()

        def color():
            spans = document.begin().layout().formats()
            return spans[0].format.foreground().color()

        original = color()
        self.backend.setProperty("themeStyle", {"base": "dark"})
        self.assertNotEqual(original, color())
        self.backend.setProperty("fontScale", 1.5)
        self.assertEqual(editor.property("font").pixelSize(), 18)
        self.assertEqual(self.created, 1)

    def test_mermaid_closing_and_reopening_with_identical_source(self):
        source = "~~~mermaid\ngraph LR\nA --> B"
        for suffix, closed in (("", False), ("\n~~~", True), ("", False), ("\n~~~", True)):
            self.show(source + suffix)
            self.assertEqual(self.item("codeBlock_0").isVisible(), not closed)
            if closed:
                self.assertTrue(self.item("mermaidDiagram").isVisible())
        self.assertEqual(self.created, 1)

    def test_indent_change_and_code_to_prose_replacement(self):
        self.show(FENCE)
        code = self.item("codeBlock_0")
        left = code.mapToItem(self.body, 0, 0).x()
        self.show("> > ~~~python\n> > return 42\n> > ~~~")
        self.assertIs(self.item("codeBlock_0"), code)
        self.assertEqual(code.mapToItem(self.body, 0, 0).x() - left, 32)
        self.show("no fence")
        self.assertEqual(self.item("selectText_3_10").property("textDocument").textDocument().toPlainText(), "no fence")
        self.show(FENCE)
        self.assertEqual(self.created, 2)

    def test_native_stream_does_not_reapply_previous_html(self):
        self.backend.setProperty("nativeRendering", True)
        self.show("first")
        doc = self.item("selectText_3_10").property("textDocument").textDocument()
        changes = []
        connection = doc.contentsChanged.connect(lambda: changes.append(doc.toPlainText()))
        try:
            self.show("second")
        finally:
            doc.contentsChanged.disconnect(connection)
        self.assertTrue(changes)
        self.assertNotIn("first", changes)
        self.assertEqual(doc.toPlainText(), "second")
        self.body.setProperty("preparedBlocks", [{"code": False, "text": "second", "html": "<b>history</b>"}])
        self.assertEqual(doc.toPlainText(), "history")
        self.body.setProperty("preparedBlocks", None)
        self.assertEqual(doc.toPlainText(), "second")
        self.backend.setProperty("nativeRendering", False)
        self.show("**fallback**")
        self.assertEqual(doc.toPlainText(), "fallback")

    def test_prepared_html_and_plain_text_invalidate_even_with_equal_source(self):
        self.show("hello")
        editor = self.item("selectText_3_10")
        doc = editor.property("textDocument").textDocument()
        for html, expected in (("<b>one</b>", "one"), ("<i>two</i>", "two"), ("", "")):
            self.body.setProperty("preparedBlocks", [{"code": False, "text": "hello", "html": html}])
            self.assertEqual(doc.toPlainText(), expected)
        self.body.setProperty("preparedBlocks", None)
        self.assertEqual(doc.toPlainText(), "hello")
        self.body.setProperty("markdown", False)
        self.show(FENCE)
        self.assertEqual(editor.property("text"), FENCE)
        self.assertEqual(self.created, 0)

    def test_clear_reuse_and_change_message(self):
        self.show(FENCE)
        self.show("")
        self.assertFalse(any(child.property("item") for child in self.body.childItems()))
        self.show(FENCE)
        QMetaObject.invokeMethod(self.item("copyCode_0"), "clicked")
        self.assertTrue(self.item("copyCode_0").property("copied"))
        self.body.setProperty("messageIndex", 4)
        self.assertFalse(self.item("copyCode_0").property("copied"))
        self.assertEqual(self.created, 3)


def load_tests(loader, tests, pattern):
    # Legacy discovery can already own a non-GUI QCoreApplication.
    if __name__ == "__main__":
        return tests

    class IsolatedMessageBodyTests(unittest.TestCase):
        def test_offscreen(self):
            isolated_test_module(self, Path(__file__).resolve())

    return loader.loadTestsFromTestCase(IsolatedMessageBodyTests)


if __name__ == "__main__":
    unittest.main()
