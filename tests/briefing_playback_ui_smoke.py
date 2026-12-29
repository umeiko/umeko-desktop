"""Exercise the QML header against a real, offline DAILY document without a window."""

import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update(QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software', UMEKO_PET_TEST_MUTE='1',
                  QTWEBENGINE_CHROMIUM_FLAGS='--disable-gpu --disable-software-rasterizer --mute-audio', PI_OFFLINE='1')

from PySide6.QtCore import QEvent, QEventLoop, QMetaObject, QObject, Property, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QJSValue, QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtWebEngineCore import QWebEnginePage
from umeko_provider_sdk import current_request_cancelled

from app.controller import Controller
from app.syntax_highlight import register_text_types
from app.voice_input import wav_bytes_from_pcm16
from test_briefing_playback import local_voice


class Page(QObject):
    """Expose the WebSurface contract without creating a native child window."""
    titleChanged = Signal()
    readyChanged = Signal()
    visibleChanged = Signal()

    def __init__(self, url):
        super().__init__()
        self.web = QWebEnginePage(self)
        self.web.titleChanged.connect(lambda *_: self.titleChanged.emit())
        self.web.loadStarted.connect(self.readyChanged)
        self.web.loadFinished.connect(lambda *_: self.readyChanged.emit())
        self.location = url
        self.shown = True

    visible = Property(bool, lambda self: self.shown, notify=visibleChanged)
    pageReady = Property(bool, lambda self: not self.web.isLoading(), notify=readyChanged)
    url = Property(QUrl, lambda self: self.location, constant=True)

    @Slot(str, QJSValue)
    def runJavaScript(self, code, callback):
        self.web.runJavaScript(code, lambda result: callback.call([QJSValue(result or '')]))


def wait(predicate, message):
    if predicate():
        return
    loop = QEventLoop()
    timer = QTimer()
    timer.timeout.connect(lambda: loop.quit() if predicate() else None)
    timer.start(15)
    QTimer.singleShot(8000, loop.quit)
    loop.exec()
    assert predicate(), message


def smoke(directory, backend):
    render = runpy.run_path(str(ROOT / 'cowork-skills/morning-briefing/scripts/render_html.py'))['render_html']
    edition = dict(lang='zh', lead_story=dict(id='lead', title='今日头条', summary='**摘要**',
                   body=['第一段 [数据](https://example.org)', '第二段。']),
                   sections=[dict(name='科技', items=[dict(title='科技新闻', summary='新发现')]),
                             dict(name='经济', items=[dict(title='经济新闻', summary='新进展')])])
    path = directory / '每日早报 1.html'
    path.write_text(render(edition), encoding='utf-8')
    url = QUrl.fromLocalFile(str(path))
    browser = Page(url)
    browser.web.load(url)
    wait(lambda: 'DAILY' in browser.web.title() and not browser.web.isLoading(), 'edition load')

    backend.store.data['ui']['language'] = 'zh'
    engine = QQmlEngine()
    engine.addImportPath(str(ROOT / 'app/qml'))
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(str(e) for e in errors))
    engine.rootContext().setContextProperty('backend', backend)
    component = QQmlComponent(engine, QUrl.fromLocalFile(str(ROOT / 'app/qml/DocumentSurface.qml')))
    assert component.isReady(), component.errorString()
    surface = component.createWithInitialProperties(dict(width=680, height=720, webviewAvailable=False))
    assert surface, component.errorString()
    bar = surface.findChild(QQuickItem, 'briefingBar')
    bar.setProperty('previewUrl', url.toString(QUrl.FullyEncoded))
    bar.setProperty('browser', browser)
    play = bar.findChild(QObject, 'briefingPlay')
    stop = bar.findChild(QObject, 'briefingStop')
    notice = bar.findChild(QObject, 'briefingNotice')
    audio = backend.briefingPlayback
    short = wav_bytes_from_pcm16(bytes(6400))
    long = wav_bytes_from_pcm16(bytes(160000))
    with patch.object(backend.providerPlugins, 'generate', return_value=[dict(data=short)]) as generate, \
            patch.object(backend, 'send') as send:
        wait(lambda: bar.property('visible'), 'missing header')
        assert play.property('text') == '听早报' and audio.state == 'idle'
        generate.assert_not_called()
        QMetaObject.invokeMethod(play, 'click')
        wait(lambda: notice.property('visible'), 'missing local voice hint')
        assert '本地语音' in notice.property('text')
        generate.assert_not_called()
        backend.store.data['providers'] = [local_voice()]
        # Cached editions predate the renderer helper.
        browser.web.runJavaScript('delete window.umekoDailySummary')
        QMetaObject.invokeMethod(play, 'click')
        wait(lambda: generate.call_count and audio.state == 'idle', 'summary completion')
        assert [c.args[3] for c in generate.call_args_list] == [
            '今日头条', '摘要', '科技新闻', '新发现', '经济新闻', '新进展']
        assert all(c.args[4]['language'] == 'chinese' for c in generate.call_args_list)

        generate.return_value = [dict(data=long)]
        QMetaObject.invokeMethod(play, 'click')
        wait(lambda: audio._player and audio._player.position() > 100, 'muted playback')
        assert audio._player.audioOutput() is None and audio._player.audioBufferOutput() is not None
        assert play.property('text') == '暂停' and stop.property('visible')
        QMetaObject.invokeMethod(play, 'click')
        assert play.property('text') == '继续'
        player, position = audio._player, audio._player.position()
        QMetaObject.invokeMethod(play, 'click')
        wait(lambda: player.position() > position, 'resume')
        assert player is audio._player and generate.call_count == 7
        browser.web.runJavaScript('document.querySelector(".lead-column").click()')
        wait(lambda: play.property('text') == '朗读本篇', 'article controls')
        assert audio.state == 'idle'
        generate.side_effect = [[dict(data=short)], [dict(data=long)]]
        QMetaObject.invokeMethod(play, 'click')
        wait(lambda: generate.call_count == 9 and audio.state == 'playing', 'read article')
        assert [c.args[3] for c in generate.call_args_list[-2:]] == ['今日头条', '第一段 数据']
        browser.web.runJavaScript('document.getElementById("nextStoryBtn").click()')
        wait(lambda: audio.state == 'idle' and bar.property('visible'), 'next stops article')
        generate.side_effect = None
        QMetaObject.invokeMethod(play, 'click')
        wait(lambda: audio.state == 'playing', 'next article')
        assert generate.call_args.args[3] == '科技新闻'
        browser.web.runJavaScript('document.getElementById("closeReaderBtn").click()')
        wait(lambda: audio.state == 'idle' and bar.isVisible() and play.property('text') == '听早报', 'close reader')
        backend.store.data['ui']['language'] = 'en'
        backend.appearanceChanged.emit()
        assert play.property('text') == 'Listen to briefing'
        path.write_text(render(dict(lang='en', lead_story=dict(title='Top story', summary='Summary'))), encoding='utf-8')
        loaded = []
        browser.web.loadFinished.connect(loaded.append)
        browser.web.triggerAction(QWebEnginePage.Reload)
        wait(lambda: loaded and loaded[0] and bar.isVisible(), 'English edition')
        QMetaObject.invokeMethod(play, 'click')
        wait(lambda: audio.state == 'playing', 'restart')
        assert generate.call_args.args[3] == 'Top story' and generate.call_args.args[4]['language'] == 'english'
        assert stop.property('text') == 'Stop'
        QMetaObject.invokeMethod(stop, 'click')
        assert audio.state == 'idle'
        QMetaObject.invokeMethod(play, 'click')
        wait(lambda: audio.state == 'playing', 'play before hide')
        browser.shown = False
        browser.visibleChanged.emit()
        assert audio.state == 'idle' and not bar.property('visible')
        browser.shown = True
        browser.visibleChanged.emit()
        wait(bar.isVisible, 'reopen')
        assert audio.state == 'idle'
        browser.web.runJavaScript('document.querySelector(".lead-column").click()')
        wait(lambda: play.property('text') == 'Read article', 'English reader')
        entered, stopped = Event(), Event()

        def synthesize(*args, **kwargs):
            entered.set()
            if current_request_cancelled().wait(5):
                stopped.set()
            return [dict(data=short)]

        generate.side_effect = synthesize
        QMetaObject.invokeMethod(play, 'click')
        wait(entered.is_set, 'article synthesis')
        browser.web.runJavaScript('document.getElementById("closeReaderBtn").click()')
        wait(lambda: stopped.is_set() and play.property('text') == 'Listen to briefing' and bar.isVisible(),
             'closing article cancels synthesis')
        assert audio.state == 'idle' and audio._player is None
        generate.side_effect = None
        QMetaObject.invokeMethod(play, 'click')
        wait(lambda: audio.state == 'playing', 'play before closing preview')
        surface.deleteLater()
        QGuiApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        assert audio.state == 'idle'
        entered.clear()
        stopped.clear()
        generate.side_effect = synthesize
        audio.play(['Closing'], 'en')
        wait(entered.is_set, 'pending synthesis')
        backend.close()
        assert stopped.is_set() and audio._pool.activeThreadCount() == 0 and audio.state == 'idle'
        send.assert_not_called()
        assert all(call.kwargs.get('local_speech') == 'speech-qwen3' for call in generate.call_args_list)
    assert not warnings, warnings
    print('PASS: offline DAILY reader, muted media, QML warnings: 0')


if __name__ == '__main__':
    QQuickStyle.setStyle('UmekoStyle')
    QQuickStyle.setFallbackStyle('Basic')
    app = QGuiApplication([])
    register_text_types()
    with TemporaryDirectory() as temp:
        os.environ.update(UMEKO_DATA_DIR=temp, PI_CODING_AGENT_DIR=str(Path(temp) / 'agent'))
        controller = Controller(ROOT)
        try:
            smoke(Path(temp), controller)
        finally:
            if not controller._closing:
                controller.close()
