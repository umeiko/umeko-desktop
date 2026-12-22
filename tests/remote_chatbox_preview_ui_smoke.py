"""Remote deliveries in the real window: server identity in the preview pane and whole copies shown as is.

submit_to_chatbox in a remote session downloads the server file into the
preview cache in the runtime (runtime/chatbox.mjs) and the desktop opens that
copy. The preview pane must show ``host:server path`` (not the cache path),
"open the full file" must fetch the server file, the shown copy must stay out
of the cache cleanup until the pane closes, and delivered images whose whole
copy is here open in the viewer with their siblings instead of being read from
the server again.
"""
import os, sys, tempfile, time
from pathlib import Path
from unittest.mock import patch
ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen'); os.environ.setdefault('QT_QUICK_BACKEND', 'software')
from PySide6.QtCore import QCoreApplication, QEvent, QMetaObject, QObject, Qt, Q_ARG
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from main import create_application

with tempfile.TemporaryDirectory(prefix='umeko-remote-chatbox-ui-') as temporary:
    base = Path(temporary); os.environ['UMEKO_DATA_DIR'] = str(base / 'profile'); os.environ['UMEKO_WEBVIEW_COMPONENT_DIR'] = str(base / 'missing-components')
    with patch('app.webview.configure'):
        app, engine, controller = create_application()
    from app import remote_cache
    from app.chatbox import media_view
    window = engine.rootObjects()[0]; warnings = []; engine.warnings.connect(lambda es: warnings.extend(str(e) for e in es))

    def find(name):
        pending = [window.contentItem()]
        while pending:
            item = pending.pop()
            if item.objectName() == name: return item
            if item.objectName() != 'webSurfaceLoader': pending.extend(item.childItems())
        raise AssertionError(name)

    def wait(check):
        for _ in range(400):
            QTest.qWait(20); time.sleep(.005)
            if check(): return
        raise AssertionError('Timeout: ' + str(warnings))

    def click(name):
        item = find(name); QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, item.mapToScene(item.boundingRect().center()).toPoint()); QTest.qWait(150)

    cache = Path(controller.store.directory) / 'cache' / 'remote-previews'
    remote = {'source': 'remote', 'environment': 'dev-linux', 'host': 'dev-host', 'platform': 'linux'}

    def delivered(digest, name, data, kind):
        """The item runtime/chatbox.mjs delivers for a server file it copied here."""
        server = '/home/umeko-dev/app/docs/' + name
        copy = cache / digest / name; copy.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, QImage): assert data.save(str(copy))
        else: copy.write_bytes(data)
        size = copy.stat().st_size
        return copy, {'path': str(copy), 'name': name, 'title': name, 'caption': '', 'kind': kind, 'bytes': size, 'serverBytes': size,
                      **remote, 'serverPath': server, 'display': 'dev-host:' + server}

    # 1. DEV-CHATBOX Markdown: auto-opened preview shows the server identity.
    doc, item = delivered('0123456789abcdef', '设计 说明.md', '# 设计说明\n\n服务器上的文档。\n'.encode('utf-8'), 'markdown')
    controller._handle_pi_event(controller._view, {'type': 'tool', 'id': 'remote-doc', 'name': 'submit_to_chatbox', 'state': 'done',
                                                   'args': {'items': [{'path': 'docs/设计 说明.md'}]}, 'media': [item]})
    pane = find('webPane')
    wait(lambda: pane.property('mode') == 'document' and controller.documentPreview.state.get('path') == str(doc)
         and not controller.documentPreview.state.get('busy') and not pane.property('moving'))
    pending, texts = [pane], []
    while pending:
        node = pending.pop(); pending.extend(node.childItems())
        if '设计 说明.md' in str(node.property('text') or ''): texts.append(str(node.property('text')))
    assert not [text for text in texts if str(cache) in text], texts  # before this fix the bar showed the local cache path
    shown = find('documentPreviewPath').property('text')
    assert shown == 'dev-host:/home/umeko-dev/app/docs/设计 说明.md', shown
    assert remote_cache.in_use(doc), 'the copy shown in the pane is kept out of the cache cleanup'
    # "Open the full file" fetches the server file instead of opening the cache copy.
    from app.remote_open import service as remote_open_service
    files = controller._remote_chat_files(); opened = []; local_opens = []
    with patch.object(remote_open_service(controller), 'open', side_effect=lambda remote_info, server_path, mode='default': opened.append((dict(remote_info), server_path, mode)) or 'request'), \
         patch.object(controller, 'openChatboxPath', side_effect=lambda *args: local_opens.append(args)):
        click('openDocumentFileButton')
    assert local_opens == [], local_opens
    assert [(server_path, remote_info['environment'], mode) for remote_info, server_path, mode in opened] == [
        ('/home/umeko-dev/app/docs/设计 说明.md', 'dev-linux', 'default')], opened
    click('closeWebPaneButton'); wait(lambda: not pane.property('opened'))
    assert not remote_cache.in_use(doc), 'closing the pane lets the cleanup remove the copy again'

    # 2. Delivered images with whole copies: the viewer opens on the copy with its siblings, no server read.
    picture = QImage(32, 24, QImage.Format_RGB32); picture.fill(QColor('#3366aa'))
    first, one = delivered('1111111111111111', 'a.png', picture, 'image')
    second, two = delivered('2222222222222222', 'b.png', picture, 'image')
    rows = media_view([one, two])
    assert [row.get('serverBytes') for row in rows] == [first.stat().st_size, second.stat().st_size], rows
    fetched = []
    with patch.object(files, 'open', side_effect=lambda row, mode: fetched.append((dict(row), mode)) or 'request'):
        QMetaObject.invokeMethod(window, 'previewChatImage', Q_ARG('QVariant', rows[0]), Q_ARG('QVariant', rows))
        viewer = window.findChild(QObject, 'imagePreview'); wait(lambda: viewer.property('visible'))
    assert fetched == [], fetched
    images = viewer.property('images'); images = images.toVariant() if hasattr(images, 'toVariant') else images
    assert [image['serverPath'] for image in images] == ['/home/umeko-dev/app/docs/a.png', '/home/umeko-dev/app/docs/b.png'], images
    from app import remote_previews
    assert remote_previews.lookup(first)['display'] == 'dev-host:/home/umeko-dev/app/docs/a.png'
    QMetaObject.invokeMethod(viewer, 'close'); QTest.qWait(100)

    # 3. A copy that is gone (cleaned up) or an item without serverBytes is read from the server again.
    first.unlink()
    with patch.object(files, 'open', side_effect=lambda row, mode: fetched.append((dict(row), mode)) or 'request'):
        QMetaObject.invokeMethod(window, 'previewChatImage', Q_ARG('QVariant', rows[0]), Q_ARG('QVariant', rows))
        legacy = {key: value for key, value in rows[1].items() if key != 'serverBytes'}
        QMetaObject.invokeMethod(window, 'previewChatImage', Q_ARG('QVariant', legacy), Q_ARG('QVariant', [legacy]))
    assert [(row['serverPath'], mode) for row, mode in fetched] == [
        ('/home/umeko-dev/app/docs/a.png', 'preview'), ('/home/umeko-dev/app/docs/b.png', 'preview')], fetched

    assert not [w for w in warnings if 'WebPane' in w or 'Main.qml' in w or 'ImagePreview' in w], warnings
    controller.close(); engine.deleteLater(); QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    print('REMOTE_CHATBOX_UI_OK: server path in preview bar, open full file via server, copy held while shown, delivered images with siblings, refetch when copy is gone')
