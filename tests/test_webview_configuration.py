"""Validate Windows frontend dependencies before reporting browser availability."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from PySide6.QtCore import QEvent, QObject, QSize
from PySide6.QtGui import QColor, QImage
from app import webview


class WebViewConfigurationTests(unittest.TestCase):
    def test_opaque_host_even_if_expose_is_missing_or_precedes_install(self):
        for visible in (True, False):
            with self.subTest(already_visible=visible), patch.object(webview, 'QBackingStore') as backing:
                host, view = Mock(), QObject()
                view.setProperty('backdrop', QColor('#40204060'))
                host.isVisible.return_value = visible
                host.isExposed.return_value = False
                host.width.return_value, host.height.return_value = 16, 12
                host.size.return_value = QSize(16, 12)
                image = QImage(16, 12, QImage.Format_ARGB32)
                image.fill(0)
                backing.return_value.paintDevice.return_value = image
                backdrop = webview.WebBackdrop(host, view)
                host.installEventFilter.assert_called_once_with(backdrop)
                if not visible:
                    backing.assert_not_called()
                    host.isVisible.return_value = True
                    host.size.return_value = QSize(0, 0)
                    backdrop.eventFilter(host, QEvent(QEvent.Show))
                    backing.assert_not_called()
                    host.size.return_value = QSize(16, 12)
                    backdrop.eventFilter(host, QEvent(QEvent.Resize))
                self.assertEqual(image.pixelColor(8, 6), QColor('#204060'))
                backdrop.eventFilter(host, QEvent(QEvent.Resize))
                backing.return_value.flush.assert_called_once()
                host.isExposed.return_value = True
                backdrop.eventFilter(host, QEvent(QEvent.Expose))
                self.assertEqual(backing.return_value.flush.call_count, 2)

    def test_external_mode_skips_all_native_browser_initialization(self):
        with tempfile.TemporaryDirectory() as temporary, patch.object(webview, '_configuration', {}), patch.object(webview.ctypes, 'CDLL') as library, patch.object(webview.QCoreApplication, 'addLibraryPath') as add_path:
            webview.configure(Path(temporary),enabled=False)
            self.assertFalse(webview.configuration()['available'])
            self.assertTrue(webview.configuration()['disabled'])
            library.assert_not_called();add_path.assert_not_called()

    def test_missing_qml_module_is_unavailable(self):
        with tempfile.TemporaryDirectory() as temporary, patch.object(webview.sys, 'platform', 'win32'), patch.object(webview, '_configuration', {}), patch.object(webview.ctypes, 'CDLL') as library:
            webview.configure(Path(temporary))
            self.assertFalse(webview.configuration()['available'])
            self.assertIn('qmldir', webview.configuration()['error'])
            library.assert_not_called()

    def test_windows_preloads_both_frontend_dlls_in_source_and_frozen_layouts(self):
        for frozen in (False, True):
            with self.subTest(frozen=frozen), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                support = root / ('webview-support' if frozen else 'build/webview-support')
                (support / 'qml/QtWebView').mkdir(parents=True)
                (support / 'qml/QtWebView/qmldir').write_text('module QtWebView')
                (support / 'bin').mkdir()
                with patch.object(webview.sys, 'platform', 'win32'), patch.object(webview.sys, 'frozen', frozen, create=True), patch.object(webview, '_configuration', {}), patch.object(webview, '_libraries', []), patch.object(webview.os, 'add_dll_directory', create=True), patch.object(webview.ctypes, 'CDLL') as library:
                    webview.configure(root)
                    self.assertTrue(webview.configuration()['available'])
                    self.assertEqual([Path(c.args[0]).name for c in library.call_args_list], ['Qt6WebView.dll', 'Qt6WebViewQuick.dll'])


if __name__ == '__main__':
    unittest.main()
