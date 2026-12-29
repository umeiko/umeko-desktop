"""Handle window-wide font-size shortcuts before dispatch to the focused item."""
import sys
from PySide6.QtCore import QEvent, QObject, Qt


class WindowFontShortcuts(QObject):
    def __init__(self, window, controller):
        super().__init__(window)
        self.controller = controller
        window.installEventFilter(self)

    def eventFilter(self, window, event):
        kind = event.type()
        if kind not in (QEvent.ShortcutOverride, QEvent.KeyPress):
            return False
        modifiers = event.modifiers() & ~Qt.KeypadModifier
        # On macOS Qt maps Command to ControlModifier and physical Control to MetaModifier.
        # Accept both so both Cmd+/- and physical Ctrl+/- work naturally on macOS.
        primaries = (Qt.ControlModifier, Qt.MetaModifier) if sys.platform == "darwin" else (Qt.ControlModifier,)
        matched_primary = None
        for primary in primaries:
            if modifiers in (primary, primary | Qt.ShiftModifier):
                matched_primary = primary
                break
        if matched_primary is None:
            return False
        key = event.key()
        if key in (Qt.Key_Equal, Qt.Key_Plus):
            target = self.controller.fontScale + .25
        elif key == Qt.Key_Minus and modifiers == matched_primary:
            target = self.controller.fontScale - .25
        elif key == Qt.Key_0 and modifiers == matched_primary:
            target = 1.0
        else:
            return False
        event.accept()
        if kind == QEvent.KeyPress:
            self.controller.setFontScale(target)
        return True
