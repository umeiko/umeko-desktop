"""Load Qt WebView before QApplication, with a separately installed Linux engine."""
import ctypes
import json
import os
import sys
from pathlib import Path
from subprocess import SubprocessError
from PySide6.QtCore import QCoreApplication, QEvent, QLibraryInfo, QObject, QRectF, Slot, qVersion
from PySide6.QtGui import QBackingStore, QImage, QPainter, QRegion
from PySide6.QtQuick import QQuickPaintedItem

_configuration = {"available": False}
_libraries = []
_managed_loaded = False


def managed_webengine_loaded():
    """Qt library paths remain active for the lifetime of this process."""
    return _managed_loaded


class _WebStill(QQuickPaintedItem):
    """In-memory pixels under Qt popups, never a disk screenshot."""

    def __init__(self, view, image):
        super().__init__(view)
        self.setObjectName("webOverlayStill")
        self.image = image
        self.setSize(view.size())

    def paint(self, painter):
        painter.drawImage(self.boundingRect(), self.image)


class WebBackdrop(QObject):
    """Give Qt WebView's bare Windows host a background before WebView2 draws."""

    def __init__(self, window, view):
        super().__init__(view)
        self._painted = False
        self._host = window
        self._still = None
        self._cutouts = []
        window.installEventFilter(self)
        # Qt may attach a host that has already been shown. A WebView2
        # child covering it can also suppress the first native Expose.
        if window.isVisible():
            self._paint(window)

    @Slot("QVariantList")
    def cover(self, rects):
        if rects == self._cutouts:
            return
        self._cutouts = rects
        self._update_mask()

    def _update_mask(self):
        host = self._host
        view = self.parent()
        bounds = host.geometry()
        bounds.moveTo(0, 0)
        region = QRegion(bounds)
        for rect in self._cutouts:
            if isinstance(rect, QRectF):
                region = region.subtracted(QRegion(rect.toAlignedRect()))
        if region == QRegion(bounds) or not host.isVisible():
            if self._still is not None:
                host.setMask(QRegion())
                self._still.setVisible(False)
                self._still.deleteLater()
                self._still = None
            return
        if self._still is None:
            from .browser_capture import _webview2_pixels
            try:
                image = _webview2_pixels(host)
            except (OSError, ValueError):
                image = QImage(1, 1, QImage.Format_RGB32)
                image.fill(view.property("backdrop"))
            self._still = _WebStill(view, image)
        self._still.setSize(view.size())
        # An empty QRegion removes the mask. A cutout covering the entire
        # surface must leave a nonempty region outside its client rectangle.
        mask = region if not region.isEmpty() else QRegion(-2, -2, 1, 1)
        if host.mask() != mask:
            host.setMask(mask)

    def eventFilter(self, window, event):
        kind = event.type()
        if self._cutouts and kind in (QEvent.Show, QEvent.Resize):
            self._update_mask()
        if kind == QEvent.Hide:
            self._painted = False
        elif kind == QEvent.Expose and window.isExposed():
            self._paint(window)
        elif not self._painted and kind in (QEvent.Show, QEvent.Resize) and window.isVisible():
            self._paint(window)
        return False

    def _paint(self, window):
        if window.size().isEmpty():
            return
        # The native child can be exposed before the first loadingChanged
        # signal. Qt Quick rectangles behind it cannot paint its client area.
        # Do not retain a window-sized buffer for every inactive browser tab.
        color = self.parent().property('backdrop')
        color.setAlpha(255)
        store = QBackingStore(window)
        store.resize(window.size())
        area = QRegion(0, 0, window.width(), window.height())
        store.beginPaint(area)
        try:
            with QPainter(store.paintDevice()) as painter:
                painter.fillRect(area.boundingRect(), color)
        finally:
            store.endPaint()
        store.flush(area)
        self._painted = True


def component_directory():
    return Path(os.environ.get('UMEKO_WEBVIEW_COMPONENT_DIR') or Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local/share')/'umeko/components')

def configuration(preferences=None):
    result = {**_configuration, 'directory':str(component_directory()), 'qt':qVersion()}
    if preferences is not None:
        from .desktop_preferences import normalize
        settings = normalize(preferences)
        result.update(display=settings['webDisplay'], autoOpen=settings['autoOpenSubmissions'],
                      browserUseEnabled=settings['browserUseEnabled'], browserUseReadOnly=settings['browserUseReadOnly'])
        result['available'] = result['available'] and settings['webDisplay'] == 'embedded'
    return result

def managed_component(root, profile):
    if profile is None:
        return None
    from .local_capabilities import library_root, request_assets
    from .local_capability_updates import read_pins
    try:
        asset = request_assets(root, library_root(profile), 'get', id='html-webview', timeout=2,
                               updates=read_pins(profile / 'local-capabilities.json'))
        if asset['state'] == 'installed':
            return Path(asset['directory'])
    except (OSError, ValueError, KeyError, SubprocessError):
        pass
    return None


def configure(root, enabled=True, *, profile=None):
    global _configuration, _managed_loaded
    _configuration = {'available':False}
    if not enabled:
        _configuration['disabled'] = True
        return
    support = root/'webview-support' if getattr(sys, 'frozen', False) else root/'build/webview-support'
    if sys.platform.startswith('linux'):
        try:
            spec=json.loads((root/'runtime/webview-component.json').read_text())
            component = managed_component(root, profile)
            managed = component is not None
            if component is None:
                active=json.loads((component_directory()/'active.json').read_text())
                folder=active['directory']
                if active['id']!=spec['id'] or active['sha256']!=spec['sha256'] or Path(folder).name!=folder or '..' in folder: return
                component=component_directory()/folder
            manifest=json.loads((component/'manifest.json').read_text())
            if manifest['qt']!=qVersion() or manifest['id']!=spec['id']: return
            if not all((component/file).is_file() for file in ('lib/libQt6WebEngineCore.so.6','libexec/QtWebEngineProcess','plugins/webview/libqtwebview_webengine.so')): return
            QCoreApplication.addLibraryPath(str(component/'plugins'))
            os.environ['QTWEBENGINEPROCESS_PATH']=str(component/'libexec/QtWebEngineProcess')
            os.environ['QTWEBENGINE_RESOURCES_PATH']=str(component/'resources')
            os.environ['QTWEBENGINE_LOCALES_PATH']=str(component/'translations/qtwebengine_locales')
            _configuration['qmlPath']=str(component/'qml')
            os.environ['LD_LIBRARY_PATH']=str(component/'lib')+':'+QLibraryInfo.path(QLibraryInfo.LibrariesPath)+':'+os.environ.get('LD_LIBRARY_PATH','')
            if managed:
                _managed_loaded = True
        except (OSError, ValueError, KeyError, TypeError): return
    QCoreApplication.addLibraryPath(str(support/'plugins'))
    _configuration['frontendQmlPath']=str(support/'qml')
    module = support/'qml/QtWebView/qmldir'
    if not module.is_file():
        _configuration['error']='Qt WebView QML module is missing: '+str(module)
        return
    if sys.platform=='win32':
        library=support/'bin/Qt6WebView.dll'
        if library.parent.is_dir(): _libraries.append(os.add_dll_directory(str(library.parent)))
    elif sys.platform=='darwin': library=support/'lib/QtWebView.framework/Versions/A/QtWebView'
    else: library=support/'lib/libQt6WebView.so.6'
    try:
        _libraries.append(ctypes.CDLL(str(library), mode=getattr(ctypes,'RTLD_GLOBAL',0)))
        if sys.platform.startswith('linux'):
            _libraries.append(ctypes.CDLL(str(support/'lib/libQt6WebViewQuick.so.6'), mode=ctypes.RTLD_GLOBAL))
        elif sys.platform=='win32':
            # Qt's QML plugin loader does not use Python's DLL search handles.
            # Load its Quick dependency first from the staged bin directory.
            _libraries.append(ctypes.CDLL(str(support/'bin/Qt6WebViewQuick.dll')))
        _configuration['available']=True
    except OSError as error: _configuration['error']=str(error)

def configure_engine(engine):
    for key in ('frontendQmlPath','qmlPath'):
        if _configuration.get(key): engine.addImportPath(_configuration[key])
