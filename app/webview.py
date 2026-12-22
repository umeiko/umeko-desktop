"""Load Qt WebView before QApplication, with a separately installed Linux engine."""
import ctypes
import json
import os
import sys
from pathlib import Path
from subprocess import SubprocessError
from PySide6.QtCore import QCoreApplication, QLibraryInfo, qVersion

_configuration = {"available": False}
_libraries = []

def component_directory():
    return Path(os.environ.get('UMEKO_WEBVIEW_COMPONENT_DIR') or Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local/share')/'umeko/components')

def configuration(preferences=None):
    result = {**_configuration, 'directory':str(component_directory()), 'qt':qVersion()}
    if preferences is not None:
        from .desktop_preferences import normalize
        settings = normalize(preferences)
        result.update(display=settings['webDisplay'], autoOpen=settings['autoOpenSubmissions'])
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
    global _configuration
    _configuration = {'available':False}
    if not enabled:
        _configuration['disabled'] = True
        return
    support = root/'webview-support' if getattr(sys, 'frozen', False) else root/'build/webview-support'
    if sys.platform.startswith('linux'):
        try:
            spec=json.loads((root/'runtime/webview-component.json').read_text())
            component = managed_component(root, profile)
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
