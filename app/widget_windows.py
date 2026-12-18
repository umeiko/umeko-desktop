"""Host-owned native views for enabled, application-scoped Widgets."""
from __future__ import annotations

import json
import logging
from pathlib import Path

from PySide6.QtCore import QObject, Property, Signal, Slot, QTimer, QUrl
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickWindow


def has_window(manifest):
    return (manifest.get('lifecycle') == 'application'
            and 'window.open' in manifest.get('permissions', ())
            and isinstance(manifest.get('window'), str)
            and bool(manifest.get('page')))


def window_entry(root, name):
    """Recheck the installed manifest's entry, not a path supplied by QML."""
    if (not name or any(char in name for char in '\\:\0')
            or any(part in ('', '.', '..') for part in name.split('/'))
            or not name.endswith('.qml')):
        raise ValueError('Invalid Widget window entry')
    root = Path(root).absolute()
    if root.resolve(strict=True) != root:
        raise ValueError('Widget package may not be redirected')
    path = root.joinpath(*name.split('/'))
    if path.resolve(strict=True) != path or path.is_symlink() or not path.is_file():
        raise ValueError('Missing Widget window entry')
    return path


class WidgetWindowBridge(QObject):
    response = Signal(str, 'QVariantMap')
    event = Signal(str, 'QVariantMap')

    def __init__(self, manager, owner, appearance):
        super().__init__()
        self._manager, self._owner = manager, owner
        self._colors = {k:v for k,v in appearance.get('colors', {}).items()
                        if k in {'bg','surface','ink','muted','line','hover','accent','accentBg','danger','dark'}}
        self._scale = float(appearance.get('scale', 1))
        self._requests = set()
        self._running = True
        manager.response.connect(self._receive)

    @Property('QVariantMap', constant=True)
    def colors(self):
        return self._colors

    @Property(float, constant=True)
    def scale(self):
        return self._scale

    @Property(str, constant=True)
    def language(self):
        return getattr(self._manager.b, 'language', 'zh')

    def deactivate(self):
        self._running = False
        self._requests.clear()

    @Slot(str, 'QVariantMap', result=str)
    def call(self, method, arguments):
        if not self._running or self._manager.closed or not self._manager.enabled(self._owner):
            return ''
        # Neither current chat changes nor closing its sidebar rebinds this view.
        try:
            raw = json.dumps(arguments, allow_nan=False)
        except (TypeError, ValueError):
            return ''
        key = self._manager.call_for(self._owner, method, raw,
                                     session={'token': self._manager.application_token})
        if key:
            self._requests.add(key)
        return key

    def _receive(self, key, value):
        if key in self._requests:
            self._requests.remove(key)
            if self._running:
                self.response.emit(key, value)


class WidgetWindows:
    def __init__(self, manager):
        self._manager = manager
        self._engine = None
        self._views = {}

    def open(self, owner, appearance):
        m = self._manager
        if m.closed or owner != m._page or not m.enabled(owner) or not has_window(m.entries[owner]):
            return False
        if current := self._views.get(owner):
            if window := current['window']:
                window.raise_()
                window.requestActivate()
            return True
        try:
            entry = window_entry(m.path(owner), m.entries[owner]['window'])
            if not isinstance(appearance.get('colors', {}), dict):
                return False
            bridge = WidgetWindowBridge(m, owner, appearance)
        except (OSError, TypeError, ValueError, RuntimeError):
            return False
        if self._engine is None:
            # Avoid inheriting the main engine's backend/context properties.
            self._engine = QQmlEngine(m)
        component = QQmlComponent(self._engine)
        view = dict(component=component, bridge=bridge, window=None)
        self._views[owner] = view
        def ready():
            if component.status() == QQmlComponent.Loading or self._views.get(owner) is not view:
                return
            if component.status() != QQmlComponent.Ready:
                logging.getLogger(__name__).warning('Widget window load failed for %s: %s', owner, component.errorString())
                self.close(owner)
                m.b.toast.emit('插件窗口无法加载')
                return
            obj = component.createWithInitialProperties({'sdk': bridge})
            if not isinstance(obj, QQuickWindow):
                if obj is not None:
                    obj.deleteLater()
                self.close(owner)
                m.b.toast.emit('插件窗口的根组件必须是 Qt Quick Window')
                return
            # Closing the main dock doesn't affect this window or its context.
            view['window'] = obj
            bridge.setParent(obj)
            obj.setTransientParent(None)
            def visibility():
                if obj.visibility() == QQuickWindow.Hidden:
                    self.close(owner)
            obj.visibilityChanged.connect(visibility)
            obj.show()
            obj.raise_()
            obj.requestActivate()
        def status_changed():
            if component.status() != QQmlComponent.Loading:
                component.statusChanged.disconnect(status_changed)
                QTimer.singleShot(0, self._engine, ready)
        component.statusChanged.connect(status_changed)
        component.loadUrl(QUrl.fromLocalFile(str(entry)), QQmlComponent.Asynchronous)
        return True

    def event(self, owner, topic, data):
        if view := self._views.get(owner):
            view['bridge'].event.emit(topic, data)

    def close(self, owner):
        view = self._views.pop(owner, None)
        if not view:
            return
        bridge, window = view['bridge'], view['window']
        bridge.deactivate()
        if window:
            window.hide()
            window.deleteLater()
        else:
            bridge.deleteLater()
        view['component'].deleteLater()

    def close_all(self):
        for owner in tuple(self._views):
            self.close(owner)
