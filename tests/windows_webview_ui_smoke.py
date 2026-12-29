"""Check the real WebView2 child window, not just successful HTTP requests."""
import ctypes
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ['QT_QPA_PLATFORM'] = 'windows'
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
from PySide6.QtCore import Q_ARG, QMetaObject, QPoint, Qt
from PySide6.QtGui import QBackingStore, QWindow
from PySide6.QtTest import QTest
from main import create_application


class Handler(BaseHTTPRequestHandler):
    counts = {}
    fail = True

    def do_GET(self):
        self.counts[self.path] = self.counts.get(self.path, 0) + 1
        if self.path in ('/favicon.ico', '/icons/second.svg'):
            color = '#ff9344' if self.path.endswith('.svg') else '#346de7'
            raw = (f'<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32">'
                   f'<rect fill="{color}" x="2" y="2" width="28" height="28" rx="7"/></svg>').encode()
            self.send_response(200)
            self.send_header('Content-Type', 'image/svg+xml')
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if self.path == '/fail' and self.fail:
            self.connection.shutdown(socket.SHUT_RDWR)
            self.connection.close()
            return
        name = 'Second' if self.path == '/second' else 'Preview'
        icon = '<link rel="icon" href="icons/second.svg">' if self.path == '/second' else ''
        raw = ('<!doctype html><meta charset="utf-8"><title>Loading</title>'
               + icon + '<script>document.title=' + json.dumps(name) + '</script>'
               '<body style="background:#fcfcfa;color:#29352f;font:18px sans-serif;padding:35px">'
               '<h1>' + name + '</h1><p>Umeko WebView</p><input placeholder="输入中文测试"></body>').encode()
        self.send_response(200)
        self.send_header('Content-Type', 'text/html;charset=utf-8')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


user32 = ctypes.windll.user32
CALLBACK = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumChildWindows.argtypes = [wintypes.HWND, CALLBACK, wintypes.LPARAM]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.GetFocus.restype = wintypes.HWND
user32.SetFocus.argtypes = [wintypes.HWND]
user32.SetFocus.restype = wintypes.HWND
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]


def browser_children(window):
    children = []

    @CALLBACK
    def visit(handle, unused):
        name = ctypes.create_unicode_buffer(200)
        user32.GetClassNameW(handle, name, len(name))
        if name.value == 'Chrome_RenderWidgetHostHWND':
            rect = wintypes.RECT()
            user32.GetWindowRect(handle, ctypes.byref(rect))
            children.append((bool(user32.IsWindowVisible(handle)), rect.right - rect.left, rect.bottom - rect.top, rect.right, rect.bottom))
        return True

    user32.EnumChildWindows(int(window.winId()), visit, 0)
    return children


with tempfile.TemporaryDirectory(prefix='umeko-windows-webview-') as temporary:
    os.environ['UMEKO_DATA_DIR'] = str(Path(temporary) / 'profile')
    # Qt's Windows backend uses AppLocalDataLocation/WebView2, independently
    # of UMEKO_DATA_DIR. Give this process a fresh native browser profile too.
    # WebView2 may retain file locks briefly after Qt releases the controller;
    # cleanup below is best-effort and the CI runner has an ephemeral temp dir.
    browser_profile = tempfile.mkdtemp(prefix='umeko-webview2-')
    os.environ['WEBVIEW2_USER_DATA_FOLDER'] = browser_profile
    print('WEBVIEW2_TEST_PROFILE:' + browser_profile, flush=True)
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = 'http://127.0.0.1:' + str(server.server_port)
    app, engine, controller = create_application()
    window = engine.rootObjects()[0]
    window.resize(1560, 900)
    window.setPosition(app.primaryScreen().availableGeometry().topLeft() + QPoint(40, 40))
    window.raise_()
    window.requestActivate()
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))

    def find(name):
        pending = [window.contentItem()]
        while pending:
            item = pending.pop()
            if item.objectName() == name:
                return item
            if item.objectName() != 'webSurfaceLoader':
                pending.extend(item.childItems())
        raise AssertionError(name)

    def wait(check):
        for _ in range(600):
            QTest.qWait(25)
            if check():
                return
        surface = find('webSurfaceLoader').property('item')
        state = {
            'warnings': warnings,
            'windowActive': window.isActive(),
            'focusItem': window.activeFocusItem().objectName() if window.activeFocusItem() else None,
            'addressFocus': find('webAddress').hasFocus(),
            'requests': dict(Handler.counts),
            'children': browser_children(window),
            'surface': None if surface is None else {
                key: str(surface.property(key))
                for key in ('url', 'title', 'loading', 'loadProgress', 'errorMessage', 'visible')
            },
        }
        raise AssertionError('Timeout: ' + json.dumps(state, ensure_ascii=False))

    def invoke(item, method):
        assert QMetaObject.invokeMethod(item, method, Qt.DirectConnection)

    def script(view, code):
        assert QMetaObject.invokeMethod(view, 'runJavaScript', Qt.DirectConnection, Q_ARG(str, code))

    def rendered():
        visible = [child for child in browser_children(window) if child[0]]
        return len(visible) == 1 and visible[0][1] > 100 and visible[0][2] > 100

    def click(name):
        item = find(name)
        assert item.isVisible() and item.isEnabled(), name
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, item.mapToScene(item.boundingRect().center()).toPoint())
        QTest.qWait(60)

    def check_composer_return(other, *, margin=False, drag=False):
        # Qt focus alone can be true while Windows still routes typing to a
        # WebView2 child. Exercise one press from each state, without global input.
        prompt = find('promptInput')
        draft = 'Hello world'
        prompt.setProperty('text', draft)
        prompt.setFocus(False)
        user32.SetFocus(int(other.winId()))
        wait(lambda: app.focusWindow() == other and not prompt.hasActiveFocus())
        point = (find('composer').mapToScene(QPoint(8, 8)) if margin
                 else prompt.mapToScene(QPoint(28, 8))).toPoint()
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, point)
        if drag:
            point += QPoint(80, 0)
            QTest.mouseMove(window, point)
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, point)
        wait(lambda: app.focusWindow() == window and prompt.hasActiveFocus())
        hwnd = int(window.winId())
        assert user32.GetFocus() == hwnd
        start, end = prompt.property('selectionStart'), prompt.property('selectionEnd')
        assert (end > start) == drag and (not drag or start > 0)
        user32.SendMessageW(hwnd, 0x0102, ord('中'), 1)  # WM_CHAR to our window only
        wait(lambda: prompt.property('text') == draft[:start] + '中' + draft[end:])
        prompt.setProperty('text', '')

    try:
        assert controller.webviewAvailable
        controller.dismissProviderWelcome()
        pane, loader = find('webPane'), find('webSurfaceLoader')
        browser = find('webBrowser')
        # Inspect the native host's own pixels, independent of when WebView2
        # composites over them or another desktop window covers the CI runner.
        paints = {}
        class ObservedStore(QBackingStore):
            def endPaint(self):
                image = self.paintDevice()
                paints.setdefault(int(self.window().winId()), image.pixelColor(image.rect().center()))
                super().endPaint()

        with patch('app.webview.QBackingStore', ObservedStore):
            controller.webRequested.emit(url + '/preview', 'Preview')
            QTest.qWait(50)
            assert pane.property('moving') and loader.property('item') is None
            wait(lambda: loader.property('item') is not None and not pane.property('moving'))
            view = loader.property('item')
            host = int(view.property('window').winId())
            wait(lambda: host in paints)
            assert paints[host].alpha() == 255 and paints[host] == pane.property('color'), paints
        wait(lambda: view.property('title') == 'Preview' and not view.property('loading'))
        wait(rendered)
        frame = wintypes.RECT()
        user32.GetWindowRect(int(window.winId()), ctypes.byref(frame))
        child = browser_children(window)[0]
        assert child[3] <= frame.right - 6 and child[4] <= frame.bottom - 6
        output = ROOT / 'artifacts/screenshots'
        output.mkdir(parents=True, exist_ok=True)
        QTest.qWait(250)
        screen = window.screen()
        pixmap = screen.grabWindow(0)
        area = window.geometry().translated(-screen.geometry().topLeft())
        ratio = pixmap.devicePixelRatio()
        pixmap.copy(round(area.x() * ratio), round(area.y() * ratio), round(area.width() * ratio), round(area.height() * ratio)).save(str(output / 'windows-webview-rendered.png'))
        check_composer_return(view.property('window'))
        check_composer_return(view.property('window'), margin=True)
        check_composer_return(view.property('window'), drag=True)
        count = Handler.counts['/preview']
        controller.webRequested.emit(url + '/preview', 'Preview')
        wait(lambda: Handler.counts['/preview'] > count and not view.property('loading'))
        assert loader.property('item') is view
        address = find('webAddress')
        address.setProperty('text', url + '/second')
        invoke(address, 'accepted')
        wait(lambda: view.property('title') == 'Second' and not view.property('loading'))
        invoke(find('webBackButton'), 'clicked')
        wait(lambda: view.property('title') == 'Preview' and not view.property('loading'))
        original = pane.width()
        window.setProperty('webPreferredWidth', original + 80)
        invoke(pane, 'snapWidth')
        QTest.qWait(100)
        assert pane.width() > original + 70 and loader.property('item') is view
        pane.setProperty('blocked', True)
        QTest.qWait(150)
        assert not any(child[0] for child in browser_children(window))
        pane.setProperty('blocked', False)
        wait(rendered)
        invoke(find('closeWebPaneButton'), 'clicked')
        wait(lambda: loader.property('item') is None and not pane.property('moving'))
        assert not browser_children(window)
        # A separate top-level window models returning from desktop automation
        # when the embedded browser is no longer present.
        other = QWindow()
        other.resize(180, 60)
        other.show()
        try:
            check_composer_return(other)
        finally:
            other.close()
        controller.webRequested.emit(url + '/preview', 'Preview')
        wait(lambda: loader.property('item') is not None and not pane.property('moving'))
        view = loader.property('item')
        wait(lambda: view.property('title') == 'Preview' and not view.property('loading'))
        wait(rendered)
        first = view
        wait(lambda: first.property('siteIcon').startswith('data:image/png;base64,'))
        first_icon = first.property('siteIcon')
        script(first, """document.querySelector('input').value = 'draft';
               document.body.style.height = '3000px'; scrollTo(0, 320); fetch('/draft-set')""")
        wait(lambda: Handler.counts.get('/draft-set'))
        controller.webRequested.emit(url + '/fail', 'Failure')
        wait(lambda: loader.property('item') is not None and loader.property('item') is not first)
        view = loader.property('item')
        wait(lambda: bool(view.property('errorMessage')) and find('webLoadError').isVisible())
        assert not loader.isVisible() and browser.property('count') == 2
        assert not any(child[0] for child in browser_children(window))
        click('webTab_0')
        wait(rendered)
        assert loader.property('item') is first and not find('webLoadError').isVisible()
        click('webTab_1')
        assert loader.property('item') is view and find('webLoadError').isVisible()
        Handler.fail = False
        invoke(find('retryWebLoadButton'), 'clicked')
        wait(lambda: not view.property('errorMessage') and not view.property('loading') and view.property('title') == 'Preview')
        wait(rendered)
        assert not find('webLoadError').isVisible()
        count = Handler.counts['/preview']
        controller.webRequested.emit(url + '/preview', 'Preview')
        wait(lambda: loader.property('item') is first and rendered())
        assert browser.property('count') == 2 and Handler.counts['/preview'] == count
        click('newWebTab')
        assert browser.property('count') == 3 and loader.property('item') is None
        wait(lambda: address.hasActiveFocus() and not any(child[0] for child in browser_children(window)))
        address.setProperty('text', url + '/second')
        invoke(address, 'accepted')
        wait(lambda: loader.property('item') and loader.property('item').property('title') == 'Second' and rendered())
        third = loader.property('item')
        wait(lambda: third.property('siteIcon').startswith('data:image/png;base64,'))
        assert first_icon != third.property('siteIcon') and Handler.counts['/icons/second.svg'] > 0
        assert find('webTabIcon_2').property('source').toString() == third.property('siteIcon')
        script(third, """document.querySelector('link[rel=icon]').remove()""")
        wait(lambda: third.property('siteIcon') == first_icon)
        for index, expected in [(0, first), (1, view), (2, third)] * 3:
            click('webTab_' + str(index))
            wait(lambda: loader.property('item') is expected and rendered())
            assert address.property('text') == expected.property('url').toString()
        assert Handler.counts['/preview'] == count
        click('webTab_0')
        script(first, """fetch('/state-' + document.querySelector('input').value + '-' + Math.round(scrollY))""")
        wait(lambda: Handler.counts.get('/state-draft-320'))
        click('webTab_2')
        click('closeWebTab_1')
        assert loader.property('item') is third
        click('closeWebTab_1')
        wait(lambda: loader.property('item') is first and len(browser_children(window)) == 1 and rendered())
        click('closeWebTab_0')
        wait(lambda: not pane.property('opened') and not browser_children(window))
        assert controller.desktopPlugins.openPage('web-browser')
        wait(lambda: not pane.property('moving') and address.hasActiveFocus())
        assert 'web-browser' not in controller.desktopPlugins.workers
        assert browser.property('count') == 1 and loader.property('item') is None
        window.setProperty('webPreferredWidth', 320)
        invoke(pane, 'snapWidth')
        for key in (Qt.Key_W, Qt.Key_W, Qt.Key_W):
            QTest.keyClick(window, key)
        for _ in range(5):
            click('newWebTab')
        assert browser.property('count') == 6 and find('nextWebTab').isVisible()
        click('nextWebTab')
        assert browser.property('currentIndex') == 0
        assert address.property('text') == 'www'
        QTest.keyClick(window, Qt.Key_Escape)
        assert address.property('text') == ''
        controller.webRequested.emit(url + '/preview', 'Preview')
        wait(rendered)
        assert browser.property('count') == 6
        original = controller._view
        controller.newSession()
        wait(lambda: not pane.property('opened') and not any(child[0] for child in browser_children(window)))
        assert not controller.desktopPlugins.page and not browser.property('presented')
        assert pane.property('browser') is None
        controller._activate(original)
        wait(lambda: pane.property('opened') and browser.property('presented') and rendered())
        assert browser.property('count') == 6 and loader.property('item') is not None
        assert not warnings, warnings
        print('WINDOWS_WEBVIEW_OK: native rendering, composer focus, selection, typing, reload, navigation, resize, overlay, icons, per-tab errors, drafts, scroll, switching, close and session isolation')
    finally:
        controller.close()
        import shiboken6
        shiboken6.delete(engine)
        server.shutdown()
        shutil.rmtree(browser_profile, ignore_errors=True)
