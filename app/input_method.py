"""Publish the current editor's caret when keyboard focus changes."""
from PySide6.QtCore import QElapsedTimer, QEvent, QObject, QTimer, Qt
from PySide6.QtGui import QGuiApplication, QInputMethodEvent
from PySide6.QtQuick import QQuickItem, QQuickWindow
from shiboken6 import isValid


class DraftComposition(QObject):
    """Discard raw focus-loss echoes while allowing explicit candidate commits."""

    def __init__(self, editor, controller):
        super().__init__(editor)
        self.editor = editor
        self.window = None
        # This filter belongs to one editor, which can rebind to another
        # draft before the platform delivers the dismissed composition.
        self.dismissed_preedit = ""
        self.dismissed_binding = None
        self.ime_key_binding = None
        self.dismissed_at = QElapsedTimer()
        self.outside = self.cancelling = False
        self.finish = QTimer(self)
        self.finish.setSingleShot(True)
        self.finish.timeout.connect(self._finish)
        controller.cancelComposerRequested.connect(self.cancel)
        editor.installEventFilter(self)

    def watch(self):
        # Observe window presses only during composition. Keep the editor
        # filter across focus changes, including a focus-out before clicked.
        if self.window is None:
            # PySide can parent the window wrapper to the editor on
            # item.window(), invalidating it when a pane unloads the editor.
            for window in QGuiApplication.allWindows():
                if isinstance(window, QQuickWindow) and window.contentItem().isAncestorOf(self.editor):
                    self.window = window
                    window.installEventFilter(self)
                    break

    def _stop_watching(self):
        if self.window is not None and isValid(self.window):
            self.window.removeEventFilter(self)
        self.window = None

    def _binding(self):
        return self.editor.property("boundScopeKey"), self.editor.property("bindingGeneration")

    def _dismiss(self):
        raw = self.editor.property("preeditText")
        if raw and raw != self.dismissed_preedit:
            self.dismissed_preedit = raw
            self.dismissed_binding = self._binding()
            self.dismissed_at.start()

    def _forget(self):
        self.dismissed_binding = None
        self.dismissed_preedit = ""
        self.ime_key_binding = None

    def cancel(self):
        if not self.editor.property("preeditText"):
            return
        self._dismiss()
        self.cancelling = True
        if self.editor.hasActiveFocus():
            QGuiApplication.inputMethod().reset()
        # Some platform contexts don't send an empty event after reset.
        # Allow an already dispatched candidate to land before clearing.
        self.finish.start(0)

    def _finish(self):
        editor = self.editor
        clear = self.cancelling
        self.outside = self.cancelling = False
        if clear or not editor.property("preeditText"):
            self._stop_watching()
        if clear and editor.property("preeditText"):
            QGuiApplication.sendEvent(editor, QInputMethodEvent())

    def eventFilter(self, receiver, event):
        kind = event.type()
        if receiver == self.window:
            if kind == QEvent.MouseButtonPress and self.editor.property("preeditText"):
                self.outside = not self.editor.contains(self.editor.mapFromScene(event.position()))
                if self.outside:
                    self._dismiss()
            elif kind in (QEvent.MouseButtonRelease, QEvent.WindowDeactivate) and self.outside:
                self.finish.start(0)
        elif kind == QEvent.FocusOut:
            self._dismiss()
        elif kind in (QEvent.FocusIn, QEvent.MouseButtonPress) and self.dismissed_binding != self._binding():
            self._forget()
        elif kind == QEvent.KeyPress:
            if self.dismissed_binding is not None and self.dismissed_binding != self._binding():
                # A printable key edits the new draft but cannot identify the
                # owner of a late candidate. An IME key only arms a preedit.
                ime_key = not event.text() and Qt.Key_A <= event.key() <= Qt.Key_Z
                self.ime_key_binding = self._binding() if ime_key else None
            elif (event.text().isprintable() and event.text()) or event.key() in (
                    Qt.Key_Backspace, Qt.Key_Delete, Qt.Key_Return, Qt.Key_Enter,
                    Qt.Key_Tab, Qt.Key_Escape, Qt.Key_Insert):
                self._forget()
        elif kind == QEvent.InputMethod:
            if self.dismissed_binding is not None and self.dismissed_binding != self._binding():
                preedit = event.preeditString()
                if event.commitString() or event.replacementLength():
                    # The dismissed composition ended without a new preedit.
                    self._forget()
                    event.accept()
                    return True
                if preedit == self.dismissed_preedit and self.ime_key_binding != self._binding():
                    event.accept()
                    return True
                # A distinct or explicitly restarted preedit now owns the
                # editor. The normal preedit path admits its future commit.
            if event.preeditString():
                self._forget()
                self.finish.stop()
                self.outside = self.cancelling = False
            elif event.commitString():
                echo = (event.commitString() == self.dismissed_preedit
                        and self.dismissed_at.elapsed() < 500
                        and not event.replacementLength() and not event.replacementStart())
                self._forget()
                if echo:
                    self.cancelling = True
                    self.finish.start(0)
                    event.accept()
                    return True
            if not event.preeditString() and not self.outside:
                self._stop_watching()
        return False


class InputMethodUpdates(QObject):
    """Keep queries current and publish after focus and layout changes.

    Qt can reuse an unchanged input-item transform without emitting a cursor
    rectangle signal. Windows input methods consume that signal, so querying a
    correct rectangle alone does not publish it after returning to an editor.
    This application-wide connection also covers editors loaded by Widgets.
    """

    def __init__(self, app):
        super().__init__(app)
        self._app = app
        from .ime_trace import InputMethodTrace
        self._trace = InputMethodTrace.install(app)
        from .windows_ime import WindowsImePosition
        self._windows_ime = WindowsImePosition.install(app)
        self._publishing_windows = False
        self._syncing = False
        self._focus_editor = None
        self._items = ()
        self._connections = []
        self._pending = QTimer(self)
        self._pending.setSingleShot(True)
        self._pending.setInterval(0)
        self._pending.timeout.connect(self._update)
        app.focusObjectChanged.connect(self._focus_changed)
        app.focusWindowChanged.connect(self._schedule)
        if self._windows_ime is not None:
            app.inputMethod().cursorRectangleChanged.connect(self._publish_windows)
        self._focus_changed()

    def _focus_changed(self, *_):
        previous = self._focus_editor
        self._focus_editor = None
        if previous is not None and isValid(previous):
            previous.removeEventFilter(self)
        focus = self._app.focusObject()
        if (isinstance(focus, QQuickItem) and isValid(focus)
                and focus.flags() & QQuickItem.ItemAcceptsInputMethod):
            focus.installEventFilter(self)
            self._focus_editor = focus
        self._schedule()

    def _schedule(self, *_):
        self._pending.start()

    def eventFilter(self, receiver, event):
        if (event.type() == QEvent.InputMethodQuery
                and event.queries() & (Qt.ImCursorRectangle | Qt.ImAnchorRectangle)
                and receiver == self._app.focusObject()):
            self._synchronize_transform(receiver, self._app.focusWindow())
        elif (event.type() == QEvent.InputMethod and self._windows_ime is not None
              and receiver == self._app.focusObject()):
            # Prime the current caret before the focused editor consumes a new
            # composition, then refresh again after commit/preedit layout.
            self._publish_windows()
            self._schedule()
        return False

    def _publish_windows(self, *_):
        if self._windows_ime is None or self._publishing_windows:
            return
        self._publishing_windows = True
        try:
            focus, window = self._app.focusObject(), self._app.focusWindow()
            if not self._synchronize_transform(focus, window):
                return
            result = self._windows_ime.publish(window, self._app.inputMethod().cursorRectangle())
            if result is not None and self._trace is not None:
                self._trace.record_imm(result)
        finally:
            self._publishing_windows = False

    def _synchronize_transform(self, focus, window):
        if (self._syncing or not isinstance(window, QQuickWindow) or not isinstance(focus, QQuickItem)
                or not focus.flags() & QQuickItem.ItemAcceptsInputMethod):
            return False
        root = window.contentItem()
        ancestor = focus
        while ancestor is not None and ancestor != root:
            ancestor = ancestor.parentItem()
        if ancestor != root:
            return False
        # Qt Quick may publish a cursor change before its next polish pass
        # updates inputItemTransform. QInputMethod sends the query event before
        # mapping its result, so update the transform before that mapping, too.
        # Use the focus window: item.window() can alter Python ownership.
        # itemTransform(other) reports success even for separate windows. The
        # ancestry check prevents a queued old-editor/new-window combination.
        # None includes the scene root's transform, like Qt's own updater.
        transform, valid = focus.itemTransform(None)
        if not valid:
            return False
        method = self._app.inputMethod()
        if transform != method.inputItemTransform():
            if self._trace is not None:
                self._trace.note("transform-sync")
            # setInputItemTransform stores the new value before emitting its
            # rectangle signals. Nested queries therefore use the new value.
            self._syncing = True
            try:
                method.setInputItemTransform(transform)
            finally:
                self._syncing = False
        return True

    def _update(self):
        # Read the current focus, rather than retaining a potentially deleted
        # delegate or an editor from the previously active window.
        focus = self._app.focusObject()
        editor = (isinstance(focus, QQuickItem)
                  and bool(focus.flags() & QQuickItem.ItemAcceptsInputMethod))
        items = []
        item = focus if editor else None
        while isinstance(item, QQuickItem):
            items.append(item)
            item = item.parentItem()
        items = tuple(items)
        if items != self._items:
            for connection in self._connections:
                QObject.disconnect(connection)
            self._connections.clear()
            self._items = items
            # Flickable scrolls move its contentItem. Observe the visual parent
            # chain as well as the editor, including reparenting into popups.
            for item in items:
                for signal in (item.xChanged, item.yChanged, item.widthChanged,
                               item.heightChanged, item.scaleChanged,
                               item.rotationChanged, item.transformOriginChanged,
                               item.parentChanged):
                    self._connections.append(signal.connect(self._schedule))
        window = self._app.focusWindow()
        if window is None or not editor:
            return
        input_method = self._app.inputMethod()
        if self._trace is not None:
            self._trace.note("queued-refresh")
        if not self._synchronize_transform(focus, window):
            return
        input_method.update(Qt.ImCursorRectangle | Qt.ImAnchorRectangle | Qt.ImEnabled)
