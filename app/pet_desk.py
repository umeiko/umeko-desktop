"""Optional local desk poses for v2 companions. Only the focused Qt window is observed."""
from PySide6.QtCore import QEvent, QObject, Property, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QInputMethod
from shiboken6 import isValid

from .pet_packs import DESK_KEYS


class DeskInput(QObject):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._desk = self._window = self._point = self._held = None
        self._pose = {}
        self._buttons = Qt.NoButton
        self._active_key = None
        self._space_right = False
        self._grip = QTimer(self, singleShot=True, interval=800)
        self._grip.timeout.connect(self._update)
        self._tap = QTimer(self, singleShot=True, interval=90)
        self._tap.timeout.connect(self._finish_tap)

    @Property('QVariantMap', notify=changed)
    def pose(self):
        return self._pose

    def bind(self, desk):
        app = QGuiApplication.instance()
        if self._desk is desk or not isinstance(app, QGuiApplication):
            return
        if self._desk:
            app.focusWindowChanged.disconnect(self._focus)
            app.focusObjectChanged.disconnect(self._check_focus)
            self._focus(None)
        self._desk = desk
        if desk:
            app.focusWindowChanged.connect(self._focus)
            app.focusObjectChanged.connect(self._check_focus)
            self._focus(app.focusWindow())

    def _focus(self, window):
        if self._window is not None and isValid(self._window):
            self._window.removeEventFilter(self)
        self._window = window
        self._point = None
        self._buttons = Qt.NoButton
        self._space_right = False
        self._grip.stop()
        self._clear_key()
        if window:
            window.installEventFilter(self)

    def _check_focus(self):
        # A type-to-search field can take focus during a press. Only reset
        # within the same window if the new field is sensitive. Qt Quick
        # adds password flags at query time, not on the QML property.
        hints = QInputMethod.queryFocusObject(Qt.ImHints, None)
        if hints and Qt.InputMethodHints(hints) & (Qt.ImhHiddenText | Qt.ImhSensitiveData):
            self._clear_key()
            return True
        return False

    def _clear_key(self):
        self._active_key = None
        self._held = None
        self._tap.stop()
        self._update()

    def _finish_tap(self):
        if self._active_key is None:
            self._clear_key()

    def move(self, point):
        if not self._desk:
            return
        if self._point is not None and point != self._point:
            self._grip.start()
            self._update()
        self._point = point

    def _update(self):
        pose = {}
        if self._buttons or self._grip.isActive():
            pose['left'] = self._desk['pointer'][int(bool(self._buttons))]
        if self._held:
            if self._held[0] and 'left' not in pose:
                pose['left'] = self._held[0]
            else:
                pose['right'] = self._held[1]
        if pose != self._pose:
            self._pose = pose
            self.changed.emit()

    def eventFilter(self, window, event):
        kind = event.type()
        if kind in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.MouseButtonRelease):
            self._buttons = event.buttons()
            self._grip.start()
            self._update()
        elif kind in (QEvent.KeyPress, QEvent.KeyRelease) and not event.isAutoRepeat():
            if kind == QEvent.KeyPress:
                if event.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
                    return False
                if self._check_focus():
                    return False
            name = DESK_KEYS.get(event.key())
            pair = self._desk['keys'].get(name)
            if not pair:
                return False
            if kind == QEvent.KeyRelease:
                if self._active_key == name:
                    self._active_key = None
                    if not self._tap.isActive():
                        self._clear_key()
                return False
            self._held = pair
            if name == 'Space':
                if self._space_right or self._buttons or self._grip.isActive():
                    self._held = ['', pair[1]]
                self._space_right = not self._space_right
            self._active_key = name
            self._tap.start()
            self._update()
        return False
