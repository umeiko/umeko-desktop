"""IDE metadata must not steal code pastes; real file/image pastes still work."""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ['UMEKO_DATA_DIR'] = tempfile.mkdtemp(prefix='umeko-clipboard-ui-')
os.environ['QT_QPA_PLATFORM'] = 'offscreen'  # Keep the desktop clipboard untouched.
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
from PySide6.QtCore import QObject, QMimeData, Qt, QUrl
from PySide6.QtGui import QContextMenuEvent, QImage
from PySide6.QtTest import QTest
from main import create_application

app, engine, backend = create_application()
window = engine.rootObjects()[0]
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))

def find(name):
    pending = [window.contentItem()]
    while pending:
        item = pending.pop()
        if item.objectName() == name:
            return item
        pending.extend(item.childItems())
    raise AssertionError(name)

def open_menu():
    point = prompt.mapToScene(prompt.boundingRect().center()).toPoint()
    # Offscreen QTest input does not generate the platform context menu event.
    event = QContextMenuEvent(QContextMenuEvent.Mouse, point, window.mapToGlobal(point))
    app.sendEvent(window, event)
    QTest.qWait(180)
    menu = prompt.findChild(QObject, 'promptInputContextMenu')
    assert menu and menu.property('opened'), 'Composer context menu did not open'
    return menu


def click(name):
    button = find(name)
    assert button.isVisible() and button.isEnabled(), name
    point = button.mapToScene(button.boundingRect().center()).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
    QTest.qWait(200)


def choose(menu, name):
    action = menu.findChild(QObject, 'chatInput' + name)
    assert action and action.property('enabled'), name
    position = action.mapToScene(action.boundingRect().center()).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, position)
    QTest.qWait(60)
    assert not menu.property('opened'), name


def paste(data, expected, *, via_menu=False):
    prompt.setProperty('text', '')
    app.clipboard().setMimeData(data)
    prompt.forceActiveFocus()
    if via_menu:
        choose(open_menu(), 'Paste')
    else:
        QTest.keyClick(window, Qt.Key_V, Qt.ControlModifier)
    QTest.qWait(40)
    assert prompt.property('text') == expected, repr(prompt.property('text'))

try:
    assert app.platformName() == 'offscreen'
    backend.dismissProviderWelcome()
    QTest.qWait(150)
    prompt = find('promptInput')
    code = 'def hello():\n\treturn "中文𠮷 <tag>"\n'
    file = Path(os.environ['UMEKO_DATA_DIR'])/'copied file.txt'
    file.write_text('synthetic file fixture', encoding='utf-8')
    url = QUrl.fromLocalFile(str(file))
    image = QImage(8, 8, QImage.Format_RGB32)
    image.fill(0x668877)

    app.clipboard().clear()
    menu = open_menu()
    for action in ('Cut', 'Copy', 'Paste', 'SelectAll'):
        assert not menu.findChild(QObject, 'chatInput' + action).property('enabled'), action
    menu.close()

    prompt.setProperty('text', code)
    prompt.forceActiveFocus()
    prompt.select(4, 9)
    selected = prompt.property('selectedText')
    choose(open_menu(), 'Copy')
    assert app.clipboard().text() == selected and prompt.property('text') == code
    choose(open_menu(), 'Cut')
    assert app.clipboard().text() == selected and prompt.property('text') == code[:4] + code[9:]
    choose(open_menu(), 'SelectAll')
    assert prompt.property('selectedText') == prompt.property('text')
    choose(open_menu(), 'Paste')
    assert prompt.property('text') == selected and prompt.property('activeFocus')

    for metadata in ('plain', 'rich', 'empty-uri', 'remote-uri', 'local-uri', 'image'):
        data = QMimeData()
        data.setText(code)
        if metadata == 'rich':
            data.setHtml('<pre><span style="color:red">IDE code</span></pre>')
            data.setData('text/rtf', b'{\\rtf1\\ansi synthetic fixture}')
            data.setData('application/x-java-jvm-local-objectref', b'fixture')
        elif metadata == 'empty-uri':
            data.setData('text/uri-list', b'')
            assert data.hasUrls() and not data.urls()
        elif metadata == 'remote-uri':
            data.setUrls([QUrl('https://example.invalid/source.py')])
        elif metadata == 'local-uri':
            data.setUrls([url])
        elif metadata == 'image':
            data.setImageData(image)
        paste(data, code, via_menu=metadata == 'rich')
        assert not backend.attachments, metadata

    from app.message_attachments import attachment_prompt
    data = QMimeData()
    data.setText("x" * 1999)
    paste(data, "x" * 1999)
    assert not backend.attachments
    for content in ('中𠮷' * 1000, '单独一行\r\n' * 79 + '末行'):
        data = QMimeData()
        data.setText(content)
        data.setUrls([url])
        paste(data, '', via_menu=content.endswith('末行'))
        assert len(backend.attachments) == 1
        item = backend.attachments[0]
        path = Path(item['path'])
        assert path.suffix == '.txt' and path.read_bytes() == content.encode('utf-8')
        request = attachment_prompt('分析附件', backend.attachments)
        assert str(path) in request and content not in request
        prompt.setProperty('text', '保留草稿')
        click('previewComposerAttachment')
        pane = find('webPane')
        assert pane.property('mode') == 'document' and pane.property('opened')
        assert Path(pane.property('documentPath')) == path
        assert backend.attachments == [item] and prompt.property('text') == '保留草稿'
        pane.dismiss()
        QTest.qWait(350)
        backend.removeAttachment(item['id'])

    # File-only data can synthesize text from its URL. Both that representation
    # and the native path used by our file-card Copy action must remain files.
    for text in (None, url.toString(), str(file)):
        data = QMimeData()
        data.setUrls([url])
        if text is not None:
            data.setText(text)
        paste(data, '', via_menu=text is None)
        assert len(backend.attachments) == 1
        assert Path(backend.attachments[0]['path']).samefile(file)
    backend.removeAttachment(backend.attachments[0]['id'])

    data = QMimeData()
    data.setImageData(image)
    paste(data, '', via_menu=True)
    assert len(backend.attachments) == 1 and backend.attachments[0]['kind'] == 'image'
    draft = backend.attachments
    click('previewComposerAttachment')
    assert find('imagePreviewPicture').isVisible()
    click('closeImagePreview')
    assert backend.attachments == draft
    click('removeComposerAttachment')
    assert not backend.attachments

    for urls in ([], [QUrl('https://example.invalid/source.py')],
                 [QUrl.fromLocalFile(str(file.with_name('missing.txt')))]):
        data = QMimeData()
        data.setUrls(urls)
        app.clipboard().setMimeData(data)
        assert not backend.pasteAttachments(), urls
        assert not backend.attachments

    backend._view.attachments = [
        {'id':str(i), 'path':str(file.with_name(f'occupied-{i}.txt')), 'kind':'file', 'name':str(i)}
        for i in range(20)
    ]
    data = QMimeData()
    data.setUrls([url])
    app.clipboard().setMimeData(data)
    assert not backend.pasteAttachments()
    assert len(backend.attachments) == 20
    data = QMimeData()
    data.setText('x' * 3000)
    before = set(path.parent.glob('*.txt'))
    paste(data, '')
    assert len(backend.attachments) == 20 and set(path.parent.glob('*.txt')) == before
    backend._view.attachments.clear()
    backend.attachmentsChanged.emit()
    assert not warnings, '\n'.join(warnings)
    print('CLIPBOARD_PASTE_UI_OK: context menu actions, mixed IDE formats, file copies, screenshots and rejected attachments')
finally:
    app.clipboard().clear()
    backend.close()
    window.hide()
    QTest.qWait(100)
    import shiboken6
    shiboken6.delete(engine)
