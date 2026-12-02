"""Real selection menu, paged extraction, drafts and stale async completions."""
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
from app.message_attachments import attachment_prompt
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


def attach(selection):
    QMetaObject.invokeMethod(selection, 'attachToChat')
    wait(lambda: not backend.selectionAttachmentBusy)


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
    start, end = {'row': 0, 'block': 0, 'offset': 0}, {'row': 0, 'block': 2, 'offset': 5}
    select(selection, start, end)
    # Open the actual menu over selected text and click the new action.
    editor = find('selectText_0_0')
    QTest.mouseClick(window, Qt.RightButton, Qt.NoModifier, editor.mapToScene(QPointF(8, 6)).toPoint())
    QTest.qWait(100)
    action = find('attachSelectedText')
    assert action.isVisible() and action.isEnabled()
    out = ROOT / 'artifacts/screenshots'
    out.mkdir(parents=True, exist_ok=True)
    window.grabWindow().save(str(out / 'issue135-selection-menu.png'))
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, action.mapToScene(action.boundingRect().center()).toPoint())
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
    attach(selection)
    assert len(backend.attachments) == 3
    assert backend.attachments[-1]['name'].endswith(' (2).md')
    assert Path(item['path']).read_text(encoding='utf-8') == expected
    # Hold extraction to test navigation and refresh races deterministically.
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
        wait(lambda: len(sent()) == 1)
        first = sent()[0]
        assert first['question'] == '> History 101 中文𠮷'
        assert backend.sideChat.state['running']
        assert find('sidePromptInput').property('text') == 'existing side draft'
        assert [item['path'] for item in backend.sideChat.state['attachments']] == [str(existing.resolve())]

        # Click twice before the background reads can finish. Both must queue in order.
        for row in (103, 105):
            select(selection, {'row': row, 'block': 0, 'offset': 0}, {'row': row, 'block': 0, 'offset': 16})
            action.triggered.emit()
        wait(lambda: backend.sideChat.state['queued'] == 2)
        assert len(sent()) == 1
        backend.sideChat.handle(record, {'type': 'side_done', 'id': first['id'], 'state': 'done', 'text': 'First answer'})
        wait(lambda: len(sent()) == 2)
        second = sent()[1]
        assert second['question'] == '> History 103 中文𠮷'
        assert second['history'][-1] == {'question': first['question'], 'answer': 'First answer'}
        backend.sideChat.handle(record, {'type': 'side_done', 'id': second['id'], 'state': 'done', 'text': 'Second answer'})
        wait(lambda: len(sent()) == 3)
        third = sent()[2]
        assert third['question'] == '> History 105 中文𠮷'
        backend.sideChat.handle(record, {'type': 'side_done', 'id': third['id'], 'state': 'done', 'text': 'Third answer'})
        assert not backend.sideChat.state['running'] and not backend.sideChat.state['queued']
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
    # Even after a rebuild, a displayed row must still quote the original visible text.
    visible_row = snapshot.count - 1
    assert snapshot.cached(visible_row)
    original = history.read_text(encoding='utf-8')
    history.write_text(original.replace('History 399', 'Updated 399'), encoding='utf-8')
    rewritten = backend.transcripts.open(str(history))
    assert rewritten.revision != snapshot.revision and rewritten.prefix_revision != snapshot.revision
    position = {'row': visible_row, 'block': 0, 'offset': 0}
    with patch.object(backend, '_write_pi') as write, patch.object(record, 'process', object()), patch.object(record, 'ready', True):
        backend.quoteChatSelection(json.dumps({'anchor': position, 'cursor': {**position, 'offset': 16}}))
        wait(lambda: any(call.args[0]['type'] == 'side_question' for call in write.call_args_list))
        quote = next(call.args[0] for call in write.call_args_list if call.args[0]['type'] == 'side_question')
        assert quote['question'] == '> History 399 中文𠮷'
        backend.sideChat.handle(record, {'type': 'side_done', 'id': quote['id'], 'state': 'done', 'text': 'Verified quote'})
    assert not warnings, warnings
    print('Selection attachment and side quote UI passed: menu, direct send and queue, Unicode, multi-block and paged selection, collisions, drafts, clipboard, navigation/refresh races, attachment limit and write errors.')
finally:
    backend.close()
    engine.deleteLater()
    QTest.qWait(150)
