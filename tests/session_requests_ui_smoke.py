"""Route a tool call between real Pi sessions with a local deterministic provider."""
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update(QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software', UMEKO_LANGUAGE='zh')
from PySide6.QtCore import Q_ARG, QMetaObject, Qt, QUrl
from PySide6.QtTest import QTest
from app.integration import Completion
from app.transcripts import preview
from main import create_application


class Fixture:
    ready = True
    target = ''
    results = []
    def complete(self, model, messages, tools, max_tokens):
        last = messages[-1]
        text = last['content']
        if isinstance(text, list):
            text = '\n'.join(part.get('text', '') for part in text)
        def call(operation, **args):
            return Completion(tool_calls=[{'name':'umeko_desktop', 'id':operation.replace('.', '-'),
                                           'arguments':{'operation':operation, 'arguments':args}}])
        if last['role'] == 'tool':
            response = json.loads(text)
            self.results.append(response)
            if not response.get('ok'):
                return Completion('Error')
            if response['operation'] == 'sessions.send':
                return call('sessions.status', requestId=response['requestId'])
            if response['operation'] == 'sessions.status':
                return call('sessions.result', requestId=response['requestId'], waitSeconds=30)
            return Completion('已收到答复。')
        if text == '请询问测试会话':
            return call('sessions.send', id=self.target, text='现在进度如何？')
        if 'session-message' in text and '现在进度如何？' in text:
            return Completion('已经完成三项测试。')
        return Completion('好的。')


def wait(check, label):
    for _ in range(900):
        QTest.qWait(50)
        if check():
            return
    raise AssertionError((label, fixture.results, backend.lastSendError, warnings[-5:]))


def find(name):
    stack = [window.contentItem()]
    while stack:
        item = stack.pop()
        if item.objectName() == name:
            return item
        stack.extend(item.childItems())


def click(name):
    item = find(name)
    pos = item.mapToScene(item.boundingRect().center()).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, pos)
    QTest.qWait(200)


with tempfile.TemporaryDirectory(prefix='umeko-session-requests-') as folder:
    os.environ.update(UMEKO_DATA_DIR=folder+'/profile', PI_CODING_AGENT_DIR=folder+'/agent')
    fixture = Fixture()
    with patch('app.controller.load_adapter', return_value=fixture):
        app, engine, backend = create_application()
    window = engine.rootObjects()[0]
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
    backend.store.data.update(selectedProvider='internal', selectedModel='umeko-default',
        providers=[{'id':'internal','name':'Fixture','api':'internal','baseUrl':'','key':'',
                    'models':[{'upstream':'default','alias':'umeko-default'}]}])
    try:
        workspace = Path(folder)/'project'
        workspace.mkdir()
        window.resize(1420, 930)
        backend.setWorkspace(QUrl.fromLocalFile(str(workspace)).toString())
        target = backend._view
        long_text = '测试进度\n' + '请逐项核对所有测试结果。' * 160
        assert backend.send(long_text)
        wait(lambda: not target.busy and find('toggleUserText_0'), 'first session')
        assert find('toggleUserText_0').isVisible()
        assert find('selectText_0_0').property('text').endswith('…')
        before = find('messageBubble_0').mapToScene(find('messageBubble_0').boundingRect().topLeft()).y()
        click('toggleUserText_0')
        assert find('selectText_0_0').property('text') == long_text
        bubble = find('messageBubble_0')
        assert abs(bubble.mapToScene(bubble.boundingRect().topLeft()).y() - before) < 3
        view = find('conversation')
        button = find('toggleUserText_0')
        distance = button.mapToItem(view,button.boundingRect().center()).y() - view.height() + 80
        if distance > 0:
            QMetaObject.invokeMethod(view,'scrollBy',Q_ARG('QVariant',distance))
            QTest.qWait(150)
        click('toggleUserText_0')
        assert find('selectText_0_0').property('text').endswith('…')
        assert backend.displayMessages[0]['text'] == long_text
        fixture.target = target.id
        backend.setDraft('未发送的测试会话草稿')
        backend.newSession()
        source = backend._view
        assert backend.send('请询问测试会话')
        wait(lambda: not source.busy, 'caller')
        assert [v.get('operation') for v in fixture.results] == ['sessions.send','sessions.status','sessions.result'], fixture.results
        result = fixture.results[-1]
        assert result['status'] == 'completed' and result['result'] == '已经完成三项测试。', result
        assert len({row['requestId'] for row in fixture.results}) == 1
        assert backend._view is source and target.draft == '未发送的测试会话草稿'
        assert not backend._umeko_control.execute({'operation':'sessions.result',
            'arguments':{'requestId':result['requestId']}}, target)['ok']
        assert not backend._umeko_control.execute({'operation':'sessions.send',
            'arguments':{'id':source.id,'text':'self'}}, source)['ok']
        backend.openSession(target.id)
        wait(lambda: find('messageOrigin_2') and find('messageOrigin_2').isVisible(), 'session label')
        label, bubble = find('messageOrigin_2'), find('messageBubble_2')
        assert source.title in label.property('text')
        # The source sits outside the bubble, aligned to its right edge.
        edge = label.mapToItem(bubble, label.boundingRect().bottomRight())
        assert abs(edge.x() - bubble.width()) < 1 and edge.y() < 0, edge
        for rows in (target.messages, preview(target.file)[0]):
            question = next(item for item in rows if item.get('origin'))
            assert question['origin']['id'] == source.id and question['origin']['kind'] == 'session', question
            assert question['text'] == '现在进度如何？'
        # Evict the target to exercise restoring a closed session without opening it.
        backend.openSession(source.id)
        wait(lambda: backend._view is source, 'return to caller')
        backend._pool.retire(target)
        backend._pool.records.pop(target.key)
        def call(operation, **args):
            return backend._umeko_control.execute({'operation':operation,'arguments':args}, source)
        sent = call('sessions.send', id=target.id, text='请再次核对。')
        assert sent['ok'], sent
        wait(lambda: call('sessions.status', requestId=sent['requestId']).get('done'), 'cold target')
        assert call('sessions.result', requestId=sent['requestId']).get('result') == '好的。'
        assert backend._view is source
        assert not warnings, warnings
        print('SESSION_REQUESTS_OK', result['status'], flush=True)
    finally:
        backend.close()
        app.processEvents()
        import shiboken6
        shiboken6.delete(engine)
