"""Handle the two font-size commands before the main window dispatches to its focus item."""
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
        if modifiers not in (Qt.ControlModifier, Qt.ControlModifier | Qt.ShiftModifier):
            return False
        if event.key() in (Qt.Key_Equal, Qt.Key_Plus):
            step = .25
        elif event.key() == Qt.Key_Minus and modifiers == Qt.ControlModifier:
            step = -.25
        else:
            return False
        event.accept()
        if kind == QEvent.KeyPress:
            self.controller.setFontScale(self.controller.fontScale + step)
        return True
