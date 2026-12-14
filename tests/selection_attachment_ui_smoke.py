"""Real selection actions, paged extraction, drafts and stale async completions."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ['UMEKO_DATA_DIR'] = tempfile.mkdtemp(prefix='umeko-selection-attachment-')
os.environ['UMEKO_LANGUAGE'] = 'zh'
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
from PySide6.QtCore import QMetaObject, QObject, QPointF, Qt
from PySide6.QtTest import QTest
from app.chat_copy import selected_text
from app.message_attachments import attachment_prompt, split_attachments
from app.selection_attachment import write_selection
from main import create_application

app, engine, backend = create_application()
window = engine.rootObjects()[0]
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))


def find(name):
    stack = [window.contentItem()]
    while stack:
        item = stack.pop()
        if item.objectName() == name:
            return item
        stack.extend(item.childItems())
    raise AssertionError(name)


def wait(check, timeout=15):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        QTest.qWait(10)
        time.sleep(.001)
        if check():
            return
    raise AssertionError(('timeout', warnings))


def select(selection, start, end):
    selection.setProperty('anchor', start)
    selection.setProperty('cursor', end)
    QMetaObject.invokeMethod(selection, 'refresh')


def click(item):
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, item.mapToScene(item.boundingRect().center()).toPoint())


try:
    base = Path(os.environ['UMEKO_DATA_DIR'])
    workspace = base / 'project'
    workspace.mkdir()
    backend.setWorkspace(workspace.as_uri())
    text = '中文𠮷 selected words\n\n```python\nprint("preserved")\n```\n\nLast paragraph.'
    backend._view.messages = [{'role': 'assistant', 'text': text, 'error': False}]
    backend.chatChanged.emit()
    QTest.qWait(300)
    find('promptInput').setProperty('text', 'existing draft question')
    backend.setDraft('existing draft question')
    existing = workspace / 'existing.txt'
    existing.write_text('keep this attachment')
    assert backend.addAttachments(json.dumps([existing.as_uri()]))
    app.clipboard().setText('clipboard stays intact')
    selection = find('chatSelection')
    bar = selection.findChild(QObject, 'selectionActionBar')
    out = ROOT / 'artifacts/screenshots'
    out.mkdir(parents=True, exist_ok=True)
    # A drag shows the actions on release, aligned above the selected text.
    paragraph = find('selectText_0_2')
    drag_from = paragraph.mapToScene(QPointF(2, paragraph.height() / 2)).toPoint()
    drag_to = paragraph.mapToScene(QPointF(65, paragraph.height() / 2)).toPoint()
    QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, drag_from)
    QTest.mouseMove(window, drag_to)
    wait(lambda: selection.property('hasSelection'))
    assert not bar.isVisible()
    QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, drag_to)
    wait(bar.isVisible)
    assert bar.mapToScene(QPointF(0, bar.height())).y() < paragraph.mapToScene(QPointF()).y()
    assert window.grabWindow().save(str(out / 'selection-action-bar.png'))
    QTest.keyClick(window, Qt.Key_Escape)
    assert not bar.isVisible() and not selection.property('hasSelection')
    start, end = {'row': 0, 'block': 0, 'offset': 0}, {'row': 0, 'block': 2, 'offset': 5}
    select(selection, start, end)
    # Open the actual menu over selected text and click the new action.
    editor = find('selectText_0_0')
    QTest.mouseClick(window, Qt.RightButton, Qt.NoModifier, editor.mapToScene(QPointF(8, 6)).toPoint())
    QTest.qWait(100)
    action = find('attachSelectedText')
    assert action.isVisible() and action.isEnabled()
    assert not bar.isVisible()
    window.grabWindow().save(str(out / 'issue135-selection-menu.png'))
    click(action)
    wait(lambda: len(backend.attachments) == 2)
    expected = '中文𠮷 selected words\n\nprint("preserved")\n\nLast '
    item = backend.attachments[-1]
    assert Path(item['path']).read_text(encoding='utf-8') == expected, item
    assert item['kind'] == 'file' and item['name'] == '中文𠮷 selected words p.md', item
    assert Path(item['path']).parent == workspace.resolve() / '.umeko'
    assert backend._view.draft == 'existing draft question'
    assert find('promptInput').property('text') == 'existing draft question'
    assert backend.attachments[0]['path'] == str(existing.resolve())
    assert app.clipboard().text() == 'clipboard stays intact'
    assert len(backend._view.messages) == 1  # Attaching never sends a message.
    assert item['path'] in attachment_prompt('follow up', backend.attachments)
    window.grabWindow().save(str(out / 'issue135-text-attachment.png'))
    # A second attachment must not change the bytes referenced by the first.
    wait(bar.isVisible)
    click(find('attachSelectionAction'))
    wait(lambda: len(backend.attachments) == 3)
    assert not bar.isVisible()
    assert backend.attachments[-1]['name'].endswith(' (2).md')
    assert Path(item['path']).read_text(encoding='utf-8') == expected
    # Hold extraction to test navigation and refresh races deterministically.
    select(selection, start, end)
    for mutate in ('navigation', 'refresh'):
        entered, release = threading.Event(), threading.Event()
        def delayed(*args):
            entered.set()
            if not release.wait(10):
                raise TimeoutError('test gate')
            return selected_text(*args)
        before = len(backend.attachments)
        with patch('app.chat_copy.selected_text', delayed):
            QMetaObject.invokeMethod(selection, 'attachToChat')
            wait(entered.is_set)
            if mutate == 'navigation':
                backend.newSession()
            else:
                backend._view.messages = [{'role': 'assistant', 'text': 'replacement', 'error': False}]
                backend.chatChanged.emit()
            release.set()
            wait(lambda: not backend.selectionAttachmentBusy)
        assert not backend.attachments
        assert app.clipboard().text() == 'clipboard stays intact'
        if mutate == 'navigation':
            backend._view.messages = [{'role': 'assistant', 'text': text, 'error': False}]
            backend.chatChanged.emit()
            QTest.qWait(100)
            selection = find('chatSelection')
            select(selection, start, end)
    # Fetch an unloaded section from a real indexed transcript, not its delegates.
    history = workspace / 'history.jsonl'
    with history.open('w', encoding='utf-8') as stream:
        stream.write(json.dumps({'type':'session','id':'quote-history','cwd':str(workspace)}) + '\n')
        for i in range(400):
            stream.write(json.dumps({'type':'message','id':str(i),'parentId':str(i-1) if i else None,
                'message':{'role':'assistant' if i % 2 else 'user','content':f'History {i} 中文𠮷\n\n**Detail** {i}'}}, ensure_ascii=False) + '\n')
    snapshot = backend.transcripts.open(str(history))
    backend._view.messages = []
    backend._view.transcript = snapshot
    backend.chatChanged.emit()
    wait(lambda: backend._chat_model.snapshot is snapshot)
    start = {'row': 101, 'block': 0, 'offset': 0}
    end = {'row': 101, 'block': 0, 'offset': 16}
    backend.attachChatSelection(json.dumps({'anchor': end, 'cursor': start, 'expanded': {}}))
    wait(lambda: not backend.selectionAttachmentBusy)
    assert len(backend.attachments) == 1
    assert Path(backend.attachments[0]['path']).read_text(encoding='utf-8') == 'History 101 中文𠮷'
    # Advance the index while the previously rendered history is still on screen.
    with history.open('a', encoding='utf-8') as stream:
        stream.write(json.dumps({'type': 'message', 'id': 'after-selection', 'parentId': '399',
                                 'message': {'role': 'user', 'content': 'Append while selecting'}}) + '\n')
    newer = backend.transcripts.open(str(history))
    assert newer.revision != snapshot.revision and newer.prefix_revision == snapshot.revision
    assert newer.prefix_rows > 105 and backend._chat_model.snapshot is snapshot
    # The side-chat menu must also accept a selection from the paged transcript.
    select(selection, start, end)
    menu = selection.findChild(QObject, 'selectionContextMenu')
    assert QMetaObject.invokeMethod(menu, 'open')
    action = find('askAboutSelection')
    assert action.isVisible() and action.isEnabled() and backend._chat_model.paged
    record = backend._view
    backend.sideChat.setDraft('existing side draft')
    assert backend.sideChat.addAttachments(json.dumps([existing.as_uri()]))
    with patch.object(backend, '_write_pi') as write, patch.object(record, 'process', object()), patch.object(record, 'ready', True):
        def sent():
            return [call.args[0] for call in write.call_args_list if call.args[0]['type'] == 'side_question']

        action.triggered.emit()
        assert QMetaObject.invokeMethod(menu, 'close')
        wait(lambda: len(backend.sideChat.state['attachments']) == 2
             and find('sideComposerAttachments').isVisible() and find('sidePromptInput').hasActiveFocus()
             and not find('webPane').property('moving'))
        assert find('sidePromptInput').property('text') == 'existing side draft'
        assert backend.sideChat.state['count'] == 0 and not sent()
        assert window.grabWindow().save(str(out / 'side-selection-attachment.png'))

        # Click twice before the background reads can finish. Both attachments keep click order.
        for row in (103, 105):
            select(selection, {'row': row, 'block': 0, 'offset': 0}, {'row': row, 'block': 0, 'offset': 16})
            action.triggered.emit()
        wait(lambda: len(backend.sideChat.state['attachments']) == 4)
        pending = backend.sideChat.state['attachments']
        assert not sent() and backend.sideChat.state['count'] == 0
        assert pending[0]['path'] == str(existing.resolve())
        for item, row in zip(pending[1:], (101, 103, 105), strict=True):
            path = Path(item['path'])
            assert path.parent == workspace.resolve() / '.umeko' and path.suffix == '.md'
            assert path.read_text(encoding='utf-8') == f'History {row} 中文𠮷'
        find('sidePromptInput').setProperty('text', 'follow up on these selections')
        QTest.keyClick(window, Qt.Key_Return)
        wait(lambda: len(sent()) == 1)
        first = sent()[0]
        question, attached = split_attachments(first['question'])
        assert question == 'follow up on these selections'
        assert [item['path'] for item in attached] == [item['path'] for item in pending]
        assert not backend.sideChat.state['attachments']
        backend.sideChat.handle(record, {'type': 'side_done', 'id': first['id'], 'state': 'done', 'text': 'Side answer'})
    assert app.clipboard().text() == 'clipboard stays intact'
    assert len(backend.attachments) == 1
    assert QMetaObject.invokeMethod(find('webPane'), 'dismiss')
    # Limit and write failures keep existing data intact and leave no phantom chip.
    backend._view.attachments *= 20
    backend.attachChatSelection(json.dumps({'anchor': start, 'cursor': end}))
    assert not backend.selectionAttachmentBusy and len(backend.attachments) == 20
    backend._view.attachments.clear()
    blocked = base / 'blocked-project'
    blocked.mkdir()
    (blocked / '.umeko').write_text('keep existing file')
    backend._view.workspace = str(blocked)
    backend.attachChatSelection(json.dumps({'anchor': start, 'cursor': end}))
    wait(lambda: not backend.selectionAttachmentBusy)
    assert not backend.attachments
    assert (blocked / '.umeko').read_text() == 'keep existing file'
    backend._view.workspace = str(workspace)
    # Even after a rebuild, the attachment must contain the original displayed text.
    visible_row = snapshot.count - 1
    assert snapshot.cached(visible_row)
    original = history.read_text(encoding='utf-8')
    history.write_text(original.replace('History 399', 'Updated 399'), encoding='utf-8')
    rewritten = backend.transcripts.open(str(history))
    assert rewritten.revision != snapshot.revision and rewritten.prefix_revision != snapshot.revision
    position = {'row': visible_row, 'block': 0, 'offset': 0}
    backend.attachSideChatSelection(json.dumps({'anchor': position, 'cursor': {**position, 'offset': 16}}))
    wait(lambda: len(backend.sideChat.state['attachments']) == 1)
    last = backend.sideChat.state['attachments'][0]
    assert Path(last['path']).read_text(encoding='utf-8') == 'History 399 中文𠮷'
    # Changing sessions during export must not attach the file to either draft.
    entered, release = threading.Event(), threading.Event()

    def delayed_write(*args):
        entered.set()
        if not release.wait(10):
            raise TimeoutError('test gate')
        return write_selection(*args)

    before = set((workspace / '.umeko').glob('*.md'))
    with patch('app.selection_attachment.write_selection', delayed_write), patch.object(backend, '_job', wraps=backend._job) as jobs:
        backend.attachSideChatSelection(json.dumps({'anchor': position, 'cursor': {**position, 'offset': 16}}))
        wait(entered.is_set)
        backend.newSession()
        release.set()
        wait(lambda: any(call.args[0] == 'discard-selection-attachment' for call in jobs.call_args_list))
        wait(lambda: set((workspace / '.umeko').glob('*.md')) == before)
    assert not backend.sideChat.state['attachments']
    assert backend.sideChat.states[record.key].attachments == [last]
    backend._view.messages = [{'role': 'assistant', 'text': text, 'error': False}]
    backend.chatChanged.emit()
    QTest.qWait(300)
    selection = find('chatSelection')
    select(selection, {'row': 0, 'block': 0, 'offset': 0}, {'row': 0, 'block': 2, 'offset': 5})
    selection.forceActiveFocus()
    wait(find('selectionActionBar').isVisible)
    click(find('sideQuestionSelectionAction'))
    wait(lambda: len(backend.sideChat.state['attachments']) == 1 and find('sidePromptInput').hasActiveFocus())
    assert backend.sideChat.state['count'] == 0
    assert Path(backend.sideChat.state['attachments'][0]['path']).read_text(encoding='utf-8') == expected
    assert not warnings, warnings
    print('Main and side selection attachments passed: floating actions, menu, manual send, attachment order, Unicode, multi-block and paged selection, collisions, drafts, clipboard, navigation/refresh races, attachment limit and write errors.')
finally:
    backend.close()
    engine.deleteLater()
    QTest.qWait(150)
