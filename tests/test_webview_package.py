"""Exercise frontend staging from a fresh, verified wheel without network access."""
import hashlib
import importlib.util
import io
import json
import runpy
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

spec = importlib.util.spec_from_file_location('webview_package', Path(__file__).resolve().parents[1] / 'scripts/webview_package.py')
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)


class WebViewPackagingTests(unittest.TestCase):
    def test_qml_hook_filters_addons_before_native_dependency_collection(self):
        hook = Path(package.__file__).parent / 'pyinstaller-hooks/hook-PySide6.QtQml.py'
        for layout in ('PySide6/qml', 'PySide6/Qt/qml'):
            with self.subTest(layout=layout), tempfile.TemporaryDirectory() as temporary:
                base = Path(temporary).resolve()
                addons = Mock()
                addons.locate_file.side_effect = lambda p: base / p
                modules = ['QtMultimedia', 'QtWebEngine', 'QtWebView', 'QtQuick3D', 'QtGraphs']
                addons.files = [Path(layout, name, 'qmldir') for name in modules]
                def entries(file):
                    return [(str(base / layout / name / file), name) for name in
                            ['QtQuick', *modules, 'QtWebEngine/ControlsDelegates']]
                qt = Mock()
                qt.add_qt6_dependencies.return_value = ([], [], [])
                qt.pyside6_library_info.collect_qtqml_files.return_value = entries('plugin'), entries('qmldir')
                with patch.dict(sys.modules, {'PyInstaller.utils.hooks.qt': qt}), \
                        patch('importlib.metadata.distribution', return_value=addons):
                    result = runpy.run_path(str(hook))
                for key in ('binaries', 'datas'):
                    self.assertEqual([dest for _, dest in result[key]], ['QtQuick', 'QtMultimedia'])

    def test_linux_cleanup_leaves_component_frontend_pdf_and_multimedia_intact(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            qt = base / '_internal/PySide6/Qt'
            engine = ['lib/libQt6WebEngineCore.so.6', 'lib/libQt6WebEngineQuick.so.6',
                      'libexec/QtWebEngineProcess', 'plugins/webview/libqtwebview_webengine.so',
                      'qml/QtWebEngine/qmldir', 'resources/qtwebengine_resources.pak',
                      'translations/qtwebengine_locales/en-US.pak']
            leaks = [qt / name for name in engine] + [base / '_internal/libQt6WebEngineCore.so.6']
            keep = [base / 'component' / name for name in engine] + [
                base / '_internal/webview-support/lib/libQt6WebView.so.6',
                base / '_internal/runtime/webview-component.json',
                qt / 'lib/libQt6Pdf.so.6', qt / 'lib/libQt6Multimedia.so.6',
                qt / 'qml/QtMultimedia/qmldir', qt / 'lib/libQt6WebView.so.6']
            for path in leaks + keep:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'fixture')
            package.strip_linux_engine(qt)
            self.assertEqual([p for p in leaks if p.exists()], [])
            self.assertEqual([p for p in keep if not p.is_file()], [])

    def fixture(self):
        output = io.BytesIO()
        with zipfile.ZipFile(output, 'w') as stream:
            stream.writestr('PySide6/Qt/qml/QtWebView/qmldir', 'module QtWebView')
            stream.writestr('PySide6/Qt/resources/qtwebengine_resources.pak', 'Excluded engine')
        raw = output.getvalue()
        platform = 'win_amd64' if sys.platform == 'win32' else 'macosx_' if sys.platform == 'darwin' else 'manylinux_2_34_x86_64'
        metadata = {'urls': [{'filename': 'PySide6_Addons-' + platform + '.whl', 'url': 'https://fixture.invalid/wheel', 'digests': {'sha256': hashlib.sha256(raw).hexdigest()}}]}
        return metadata, raw

    def test_clean_wheel_staging_cache_reuse_and_corruption_repair(self):
        metadata, raw = self.fixture()
        def response(url, **kwargs):
            return io.BytesIO(raw if url.endswith('/wheel') else json.dumps(metadata).encode())
        with tempfile.TemporaryDirectory() as temporary, patch.object(package.urllib.request, 'urlopen', side_effect=response) as fetch:
            output = Path(temporary) / 'frontend'
            package.stage_frontend(output)
            frontend = output / 'qml/QtWebView/qmldir'
            marker = output / 'frontend-manifest.json'
            self.assertEqual(frontend.read_text(), 'module QtWebView')
            self.assertEqual(json.loads(marker.read_text())['files'], {'qml/QtWebView/qmldir': package.digest(frontend)})
            self.assertFalse((output / 'resources/qtwebengine_resources.pak').exists())
            self.assertEqual(fetch.call_count, 2)
            package.stage_frontend(output)
            self.assertEqual(fetch.call_count, 2)
            frontend.write_text('corrupted')
            package.stage_frontend(output)
            self.assertEqual(frontend.read_text(), 'module QtWebView')
            self.assertEqual(fetch.call_count, 4)

    def test_rejects_wheel_checksum_mismatch_before_extracting(self):
        metadata, raw = self.fixture()
        metadata['urls'][0]['digests']['sha256'] = '0' * 64
        def response(url, **kwargs):
            return io.BytesIO(raw if url.endswith('/wheel') else json.dumps(metadata).encode())
        with tempfile.TemporaryDirectory() as temporary, patch.object(package.urllib.request, 'urlopen', side_effect=response):
            output = Path(temporary) / 'frontend'
            with self.assertRaisesRegex(RuntimeError, 'checksum mismatch'):
                package.stage_frontend(output)
            self.assertFalse((output / 'frontend-manifest.json').exists())
            self.assertFalse((output / 'qml/QtWebView/qmldir').exists())

    def test_windows_wheel_keeps_qml_metadata_and_plugin_directories(self):
        files = {
            'PySide6/Qt6WebView.dll': b'frontend',
            'PySide6/Qt6WebViewQuick.dll': b'quick',
            'PySide6/qml/QtWebView/qmldir': b'module QtWebView\nplugin qtwebviewquickplugin',
            'PySide6/qml/QtWebView/qtwebviewquickplugin.dll': b'qml plugin',
            'PySide6/qml/QtWebView/plugins.qmltypes': b'types',
            'PySide6/plugins/webview/qtwebview_webview2.dll': b'native backend',
            'PySide6/QtWebView.pyd': b'Python wrapper is not needed',
            'PySide6/Qt6WebEngineCore.dll': b'Excluded engine',
        }
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as archive:
            for name, data in files.items(): archive.writestr(name, data)
        raw = stream.getvalue()
        metadata = {'urls': [{'filename':'PySide6_Addons-win_amd64.whl','url':'https://fixture.invalid/wheel','digests':{'sha256':hashlib.sha256(raw).hexdigest()}}]}
        def response(url, **kwargs): return io.BytesIO(raw if url.endswith('/wheel') else json.dumps(metadata).encode())
        with tempfile.TemporaryDirectory() as temporary, patch.object(package.sys, 'platform', 'win32'), patch.object(package.urllib.request, 'urlopen', side_effect=response):
            output = Path(temporary) / 'frontend'; output.mkdir()
            # An old manifest with valid hashes must be rebuilt as well.
            (output/'bin').mkdir(); (output/'bin/Qt6WebView.dll').write_bytes(b'old')
            (output/'frontend-manifest.json').write_text(json.dumps({'qt':package.QT,'platform':'win32','files':{'bin/Qt6WebView.dll':package.digest(output/'bin/Qt6WebView.dll')}}))
            package.stage_frontend(output)
            self.assertEqual((output/'qml/QtWebView/qmldir').read_bytes(), files['PySide6/qml/QtWebView/qmldir'])
            self.assertTrue((output/'qml/QtWebView/qtwebviewquickplugin.dll').is_file())
            self.assertTrue((output/'plugins/webview/qtwebview_webview2.dll').is_file())
            self.assertTrue((output/'bin/Qt6WebViewQuick.dll').is_file())
            self.assertFalse((output/'bin/qml').exists())
            self.assertFalse((output/'bin/plugins').exists())
            self.assertFalse((output/'bin/Qt6WebEngineCore.dll').exists())
            self.assertEqual(json.loads((output/'frontend-manifest.json').read_text())['layout'], package.FRONTEND_LAYOUT)


if __name__ == '__main__':
    unittest.main()
