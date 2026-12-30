"""Editor-local handling of late platform commits."""
import unittest

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, Signal
from PySide6.QtGui import QFocusEvent, QInputMethodEvent, QKeyEvent
from PySide6.QtTest import QTest

from app.input_method import DraftComposition


class Controller(QObject):
    cancelComposerRequested = Signal()


class DraftCompositionTests(unittest.TestCase):
    raw = "ni'hao"

    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.controller = Controller()
        self.addCleanup(self.dispose_controller)
        self.editor = QObject(self.controller)
        self.guard = DraftComposition(self.editor, self.controller)
        self.dismiss()

    def dispose_controller(self):
        # Destroy the editors and their child filters on the Qt thread.
        self.controller.deleteLater()
        self.app.sendPostedEvents(self.controller, QEvent.DeferredDelete)

    def dismiss(self):
        self.editor.setProperty("preeditText", self.raw)
        self.filter(QFocusEvent(QEvent.FocusOut))
        self.editor.setProperty("preeditText", "")
        self.filter(QInputMethodEvent())

    def filter(self, event):
        return self.guard.eventFilter(self.editor, event)

    def commit(self, text):
        event = QInputMethodEvent()
        event.setCommitString(text)
        return self.filter(event)

    def test_rebound_orphan_after_ascii(self):
        self.editor.setProperty("bindingGeneration", 1)
        self.assertFalse(self.filter(QKeyEvent(QEvent.KeyPress, Qt.Key_B, Qt.NoModifier, "b")))
        self.assertTrue(self.commit("你好"))

    def test_rebound_stale_preedit(self):
        self.editor.setProperty("bindingGeneration", 1)
        self.filter(QKeyEvent(QEvent.KeyPress, Qt.Key_B, Qt.NoModifier, "b"))
        self.assertTrue(self.filter(QInputMethodEvent(self.raw, [])))
        self.assertTrue(self.commit("你好"))

    def test_rebound_new_compositions(self):
        for generation, (key, raw, text) in enumerate((
                (None, "zhong", "中"), (Qt.Key_Z, "zhong", "中"),
                (Qt.Key_N, self.raw, "你好")), 1):
            with self.subTest(key=key):
                self.dismiss()
                self.editor.setProperty("bindingGeneration", generation)
                if key:
                    self.assertFalse(self.filter(QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier, "")))
                self.assertFalse(self.filter(QInputMethodEvent(raw, [])))
                self.assertFalse(self.commit(text))

    def test_empty_reset_and_focus_return_keep_one_echo(self):
        self.filter(QFocusEvent(QEvent.FocusIn))
        self.assertTrue(self.commit(self.raw))
        self.assertFalse(self.commit(self.raw))

    def test_new_input_invalidates_dismissal(self):
        for event in (QKeyEvent(QEvent.KeyPress, Qt.Key_N, Qt.NoModifier, "n"),
                      QKeyEvent(QEvent.KeyPress, Qt.Key_Backspace, Qt.NoModifier),
                      QKeyEvent(QEvent.KeyPress, Qt.Key_Delete, Qt.NoModifier),
                      QInputMethodEvent(self.raw, [])):
            self.dismiss()
            self.assertFalse(self.filter(event))
            self.assertFalse(self.commit(self.raw))
        self.dismiss()
        self.assertFalse(self.commit("你好"))
        self.assertFalse(self.commit(self.raw))

    def test_modifier_does_not_cancel_guard(self):
        self.filter(QKeyEvent(QEvent.KeyPress, Qt.Key_Shift, Qt.ShiftModifier))
        self.assertTrue(self.commit(self.raw))

    def test_expiry_without_new_input(self):
        QTest.qWait(550)
        self.assertFalse(self.commit(self.raw))

    def test_other_editor_and_replacement_pass_through(self):
        other = QObject(self.controller)
        guard = DraftComposition(other, self.controller)
        event = QInputMethodEvent()
        event.setCommitString(self.raw)
        self.assertFalse(guard.eventFilter(other, event))
        event.setCommitString(self.raw, -1, 1)
        self.assertFalse(self.filter(event))
