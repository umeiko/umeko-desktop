"""Route a tool call between real Pi sessions with a local deterministic provider."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import uuid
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
    started = threading.Event()
    release = threading.Event()
    arrivals = 0
    boundaries = []
    callback_order = []
    def complete(self, model, messages, tools, max_tokens):
        last = messages[-1]
        text = last['content']
        if isinstance(text, list):
            text = '\n'.join(part.get('text', '') for part in text)
        def call(operation, **args):
            return Completion(tool_calls=[{'name':'umeko_desktop', 'id':uuid.uuid4().hex,
                                           'arguments':{'operation':operation, 'arguments':args}}])
        def delegate(action, **args):
            return Completion(tool_calls=[{'name':'super_agent', 'id':uuid.uuid4().hex,
                                           'arguments':{'action':action, **args}}])
        if text == '运行长工具':
            return call('sessions.status', id=self.target)
        if ('Incoming message from' in text or 'session-message' in text) and '在工具后插入' in text:
            previous = messages[-2]
            self.boundaries.append((previous['role'], 'tool_finished' in str(previous['content']), last['role']))
            if 'session-message' in text:
                request_id = text.split('Request ID: ')[1].splitlines()[0]
                return call('sessions.reply', requestId=request_id, result='问题已答复')
            data = json.loads(text.split('Structured data:\n')[-1])
            return delegate('reply', requestId=data['requestId'], result='委派已答复')
        if text == '等待手动停止':
            self.started.set()
            self.release.wait(15)
            return Completion('旧任务不应恢复')
        if text == '请重新委派':
            return delegate('list')
        if 'Agent result [completed]' in text:
            if '委派已答复' in text:
                self.callback_order.append((messages[-2]['role'], 'tool_finished' in str(messages[-2]['content'])))
                return Completion('已处理回传，继续原任务。')
            return Completion('已收到新任务的结果。')
        if 'Incoming message from' in text and '停止后的新任务' in text:
            self.arrivals += 1
            data = json.loads(text.split('Structured data:\n')[-1])
            return delegate('reply', requestId=data['requestId'], result='新任务已完成。')
        if last['role'] == 'tool':
            response = json.loads(text)
            if response.get('status') == 'completed' and '在工具后插入' in str(messages[-3]):
                return Completion('继续完成原任务。')
            if 'targets' in response:
                address = next(row['id'] for row in response['targets'] if row['id'] == 'session:'+self.target)
                return delegate('chat', targetId=address, text='停止后的新任务')
            if 'operation' not in response and response.get('status') in ('accepted', 'completed'):
                return Completion('已发送。')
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
        # Stop a live Pi turn via the same action as the main Stop button.
        # The other ordinary session must discover, wake and receive a reply
        # from this exact target, with no manual input in the stopped session.
        for count, cold in enumerate((False, True), 1):
            backend.openSession(target.id)
            wait(lambda: backend._view.id == target.id and not backend._view.busy, 'reopen target')
            stopped = backend._view
            fixture.started.clear()
            fixture.release.clear()
            assert backend.send('等待手动停止')
            wait(fixture.started.is_set, 'old prompt submitted')
            backend.stop()
            wait(lambda: stopped.cancelled and not stopped.busy, 'manual stop')
            fixture.release.set()
            backend.openSession(source.id)
            wait(lambda: backend._view is source and not source.busy, 'return to source')
            if cold:
                backend._pool.retire(stopped)
                backend._pool.records.pop(stopped.key)
            assert backend.send('请重新委派')
            wait(lambda: sum(row.get('text') == '已收到新任务的结果。' for row in source.messages) == count
                 and not source.busy, 'wake and callback')
            peer = backend._pool.find(target.id)
            wait(lambda: not peer.busy, 'target idle')
            assert backend._view is source and not peer.cancelled and (peer is stopped) != cold
            assert fixture.arrivals == count
            for record, sender, body in ((peer, source, '停止后的新任务'), (source, peer, '新任务已完成。')):
                history = preview(record.file)[0]
                assert '旧任务不应恢复' not in str(history)
                rows = [row for row in history if row.get('text') == body]
                assert len(rows) == count and all(row['origin']['id'] == 'session:'+sender.id for row in rows), rows
            print('SESSION_REACTIVATED', 'cold' if cold else 'warm', flush=True)
        # Hold a real Pi tool response while sending another agent's message.
        # The next model input must contain the result, then the notification.
        backend.openSession(peer.id)
        wait(lambda: backend._view is peer, 'live receiver')
        service = backend.desktopPlugins.global_agents
        execute = backend._umeko_control.execute
        def hold(request, caller, reply=None):
            result = execute(request, caller, reply=reply)
            if caller in (peer, source) and request['operation'] == 'sessions.status' and 'id' in request['arguments']:
                assert result['ok'], result
                held[caller.key] = lambda: reply(dict(result, proof='tool_finished'))
                return None
            return result
        for index, route in enumerate(('super_agent', 'sessions.send')):
            held = {}
            events = []
            def observe(record, event):
                if record is peer:
                    events.append(event)
            backend._pool.event.connect(observe)
            with patch.object(backend._umeko_control, 'execute', side_effect=hold):
                assert backend.send('运行长工具')
                wait(lambda: held, 'tool active')
                if route == 'super_agent':
                    backend.openSession(source.id)
                    wait(lambda: backend._view is source, 'active caller')
                    assert backend.send('运行长工具')
                    wait(lambda: source.key in held, 'caller tool active')
                    request = service.execute('chat', {'targetId':'session:'+peer.id, 'text':'在工具后插入'}, source)
                else:
                    request = call('sessions.send', id=peer.id, text='在工具后插入')
                rid = request['requestId']
                def deliveries():
                    return [e['status'] for e in events if e['type'] == 'widget_delivery']
                wait(lambda: 'queued' in deliveries(), 'busy receipt')
                assert deliveries() == ['queued'] and peer.busy and not peer.cancelled, deliveries()
                assert len(fixture.boundaries) == index
                held.pop(peer.key)()
                wait(lambda: not peer.busy, 'original task finished')
                assert fixture.boundaries[index:] == [('tool', True, 'user')], fixture.boundaries
                assert deliveries() == ['queued', 'delivered'], deliveries()
                assert sum(e['type'] == 'done' for e in events) == 1 and not peer.cancelled
                assert peer.messages[-1]['text'] == '继续完成原任务。', peer.messages[-1]
                if route == 'super_agent':
                    wait(lambda: any(item.get('accepted') and item['requestId'] == rid
                                     for item in service.outbox.values()), 'reply queued during caller tool')
                    assert source.busy and not fixture.callback_order
                    held.pop(source.key)()
                    wait(lambda: service.requests[rid].get('replyDelivery')=='delivered' and not source.busy, 'reply')
                    assert fixture.callback_order == [('tool', True)], fixture.callback_order
                    assert source.messages[-1]['text'] == '已处理回传，继续原任务。'
                    assert service.requests[rid]['result'] == '委派已答复'
                    backend.openSession(peer.id)
                    wait(lambda: backend._view is peer, 'back to receiver')
                else:
                    assert call('sessions.result', requestId=rid).get('result') == '问题已答复'
                print('AFTER_TOOL_OK', route, flush=True)
            backend._pool.event.disconnect(observe)
        assert not warnings, warnings
        print('SESSION_REQUESTS_OK', result['status'], flush=True)
    finally:
        fixture.release.set()
        backend.close()
        app.processEvents()
        import shiboken6
        shiboken6.delete(engine)
