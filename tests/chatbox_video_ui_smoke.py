"""Exercise video cards in live Pi deliveries, restored history and remote overlays."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')

from PySide6.QtCore import Q_ARG, QCoreApplication, QEvent, QMetaObject, QObject, Qt
from PySide6.QtTest import QTest
from app import remote_cache
from app.chatbox import media_view
from app.integration import Completion
from app.transcripts import preview
from main import create_application


def test():
    encoder = shutil.which('ffmpeg')
    if not encoder:
        print('SKIP: ffmpeg is required for the video playback fixture')
        return
    with tempfile.TemporaryDirectory(prefix='umeko-chat-video-') as temporary:
        base = Path(temporary)
        os.environ.update(UMEKO_DATA_DIR=str(base / 'profile'), PI_CODING_AGENT_DIR=str(base / 'agent'))
        clip = base / '早报 #1.MP4'
        subprocess.run([encoder, '-v', 'error', '-nostdin', '-f', 'lavfi', '-i',
                        'color=royalblue:s=320x180:r=10:d=12', '-c:v', 'mpeg4', str(clip)],
                       check=True, timeout=15)
        app, engine, backend = create_application()
        window = engine.rootObjects()[0]
        notices = []
        engine.warnings.connect(lambda errors: notices.extend(e.toString() for e in errors))
        backend.store.data.update(selectedProvider='fixture', selectedModel='fixture', providers=[
            {'id': 'fixture', 'name': 'Fixture', 'api': 'internal', 'baseUrl': '',
             'models': [{'upstream': 'fixture', 'alias': 'fixture'}]}])
        backend.store.data['agent'].update(agentDir=str(base / 'agent'), autoCompaction=False)

        class Fixture:
            def complete(self, _model, messages, *_):
                if messages[-1]['role'] == 'tool':
                    return Completion('Delivered.')
                return Completion(tool_calls=[{'name': 'submit_to_chatbox', 'id': 'movie',
                    'arguments': {'items': [{'path': str(clip), 'kind': 'video', 'title': '早报'}]}}])

        def find(name):
            stack = [window.contentItem()]
            while stack:
                item = stack.pop()
                if item.objectName() == name and item.isVisible():
                    return item
                stack.extend(item.childItems())

        def wait(check, reason):
            for _ in range(750):
                QTest.qWait(20)
                if check():
                    return
            raise AssertionError((reason, notices[-10:]))

        def playing():
            player = find('studyVideoPlayer')
            return player and player.property('playing') and player.width() == window.width()

        def check_card():
            wait(lambda: find('openChatbox_movie_0'), 'missing delivery')
            assert not find('studyVideoPlayer'), 'receiving/reloading a card started playback'
            assert find('chatboxIcon_movie_0').property('artwork') == 'file-video'
            header = find('openChatbox_movie_0')
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier,
                             header.mapToScene(header.boundingRect().center()).toPoint())
            wait(playing, 'video did not play on first click')
            QTest.keyClick(window, Qt.Key_Escape)
            wait(lambda: not find('studyVideoPlayer'), 'decoder not unloaded')

        try:
            backend.gateway.adapter = Fixture()
            backend.changed.emit()
            assert backend.send('展示视频')
            wait(lambda: not backend.busy, 'Pi delivery')
            with patch('app.controller.QDesktopServices.openUrl', return_value=True) as external:
                check_card()
                session = Path(backend._view.file)
                original = session.read_bytes()
                backend._view.messages, backend._view.tree = preview(session)
                backend.chatChanged.emit()
                backend.transcriptChanged.emit()
                backend.viewChanged.emit()
                check_card()
                assert session.read_bytes() == original

                # A cached legacy delivery in a remote workspace only has kind=file.
                cached = backend.store.directory / 'cache' / 'remote-previews' / 'demo' / clip.name
                cached.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(clip, cached)
                row, = media_view([dict(path=str(cached), kind='file', source='remote', host='test',
                                        environment='fixture', platform='linux', serverPath='/project/' + clip.name,
                                        serverBytes=clip.stat().st_size)])
                files = backend.remoteFiles
                with patch.object(files, 'open', return_value='movie-fetch') as fetch:
                    QMetaObject.invokeMethod(window, 'previewChatImage', Q_ARG('QVariant', row), Q_ARG('QVariant', [row]))
                    wait(playing, 'cached video')
                    fetch.assert_not_called()
                    assert remote_cache.in_use(cached)
                    QTest.keyClick(window, Qt.Key_Escape)
                    wait(lambda: not remote_cache.in_use(cached), 'cache hold leaked')
                    legacy = {key: value for key, value in row.items() if key != 'serverBytes'}
                    QMetaObject.invokeMethod(window, 'previewChatImage', Q_ARG('QVariant', legacy), Q_ARG('QVariant', []))
                    fetch.assert_called_once()
                    files.opened.emit('movie-fetch', row)
                    wait(playing, 'downloaded video')
                    QTest.keyClick(window, Qt.Key_Escape)
                    wait(lambda: not remote_cache.in_use(cached), 'cache hold leaked on second open')
                external.assert_not_called()
            assert not notices, notices
            print('CHATBOX_VIDEO_UI_OK: Pi, replay, click-to-play, remote copies and release')
        finally:
            backend.close()
            engine.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


if __name__ == '__main__':
    test()
