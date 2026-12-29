"""Confirm a normal chat can handle arbitrary failures and recover a context in a real QML window with Pi and a local test adapter."""
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.update(QT_QUICK_BACKEND='software', UMEKO_LANGUAGE='zh', PI_OFFLINE='1')
from PySide6.QtCore import Qt, QUrl
from PySide6.QtTest import QTest
from app.integration import Completion
from main import create_application


class Fixture:
    ready = True
    target = ''
    results = []
    observed = []

    def complete(self, model, messages, tools, max_tokens):
        self.observed.append((messages, tools, max_tokens))
        last = messages[-1]
        text = last['content']
        if isinstance(text, list):
            text = '\n'.join(x.get('text', '') for x in text)

        def call(operation, **args):
            return Completion(tool_calls=[{'name': 'umeko_desktop', 'id': 'call-' + str(len(self.results)),
                                           'arguments': {'operation': operation, 'arguments': args}}])

        if last['role'] == 'tool':
            result = json.loads(text)
            self.results.append(result)
            if result.get('ok') and not result.get('done') and result.get('requestId'):
                return call('sessions.result', requestId=result['requestId'], waitSeconds=30)
            return Completion('已确认原会话的上下文压缩完成，原始消息已保留。' if result.get('status') == 'completed'
                              else '暂时没有确认压缩成功。')
        if text.startswith('请帮我排查并尝试修复') and 'context_length_exceeded' in text:
            return call('sessions.recover', id=self.target, contextWindow=32768, saveAutomaticLimit=True)
        if text.startswith('测试连接中断'):
            raise ValueError('无法连接供应商：<urlopen error [SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol>')
        if text.startswith('请继续整理这份报告'):
            raise ValueError('供应商返回 HTTP 400：上下文长度超过模型限制。最多 32768 tokens，'
                             '本次请求 38512 tokens。[code=context_length_exceeded]')
        return Completion('已整理项目资料。接下来可以继续梳理报告中的重点和结论。')


def find(name):
    stack = [window.contentItem()]
    while stack:
        item = stack.pop()
        if item.objectName() == name and item.isVisible():
            return item
        stack.extend(item.childItems())


def wait(check, label):
    for _ in range(900):
        QTest.qWait(50)
        if check():
            return
    raise AssertionError((label, fixture.results, backend.lastSendError, warnings[-5:],
                          str(backend.displayMessages[-1:])[:850]))


def click(name):
    item = find(name)
    assert item and item.isEnabled(), name
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, item.mapToScene(item.boundingRect().center()).toPoint())
    QTest.qWait(220)


with tempfile.TemporaryDirectory(prefix='umeko-diagnosis-') as folder:
    os.environ.update(UMEKO_DATA_DIR=folder + '/profile', PI_CODING_AGENT_DIR=folder + '/agent')
    Path(folder, 'agent').mkdir()
    Path(folder, 'agent/settings.json').write_text(json.dumps({
        'compaction': {'enabled': True, 'keepRecentTokens': 50, 'reserveTokens': 512}}))
    fixture = Fixture()
    with patch('app.controller.load_adapter', return_value=fixture):
        app, engine, backend = create_application()
    window = engine.rootObjects()[0]
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
    backend.desktopPlugins.pet.configure({'soulHooksEnabled': False}, persist=False)
    backend.store.data['agent'].update(agentDir=folder + '/agent', autoCompaction=False)
    backend.store.data.update(selectedProvider='internal', selectedModel='umeko-default',
        providers=[{'id': 'internal', 'name': '本地模拟', 'api': 'internal', 'baseUrl': '', 'key': '',
                    'models': [{'upstream': 'default', 'alias': 'umeko-default'}]}])
    try:
        workspace = Path(folder) / 'workspace'
        workspace.mkdir()
        window.resize(1180, 790)
        backend.setWorkspace(QUrl.fromLocalFile(str(workspace)).toString())
        source = backend._view
        for chapter in ('项目规划', '人员安排', '进展', '总结'):
            assert backend.send('请帮我整理' + chapter + '。' + '这份材料介绍项目规划、目标与成员分工。' * 90)
            wait(lambda: not source.busy, 'source history')
        fixture.target = source.id
        assert backend.send('请继续整理这份报告，列出最重要的三点。')
        wait(lambda: not source.busy, 'error response')
        QTest.qWait(350)
        assert find('attemptRepair_9'), (str(backend.displayMessages[-1:])[:960], warnings[-4:])
        backend.setDraft('保留原会话的未发送草稿')
        click('attemptRepair_9')
        click('cancelRepair')
        assert backend._view is source and source.draft and not fixture.results
        click('attemptRepair_9')
        click('startRepair')
        wait(lambda: backend._view is not source, 'start ordinary chat')
        target = backend._view
        assert source is not target and target.workspace == source.workspace
        wait(lambda: not target.busy, 'diagnosis')
        assert target.id != source.id and len(fixture.results) == 2, fixture.results
        assert fixture.results[-1]['status'] == 'completed', (fixture.results, source.messages[-1])
        assert any(m.get('compaction', {}).get('state') == 'success' for m in source.messages)
        prompt = backend.displayMessages[0]['text']
        assert fixture.target in prompt and '38512' in prompt and 'context_length_exceeded' in prompt, prompt
        assert '请继续整理这份报告' not in prompt and '保留原会话的未发送草稿' not in prompt
        assert 'diagnosisKind' not in backend.store.data['sessionMeta'][target.id]
        calls = [call for call in fixture.observed if '请帮我排查并尝试修复' in str(call[0])]
        assert calls and len(calls[0][1]) > 1
        assert calls[0][1] == fixture.observed[0][1], 'repair must expose ordinary desktop tools'
        assert '专职诊断' not in str(calls[0][0])
        docs = backend._umeko_control.execute({'operation': 'help', 'arguments': {'topic':'troubleshooting'}}, target)
        assert 'sessions.recover' in docs['document'], list(docs)
        wait(lambda: backend.store.data['providers'][0]['models'][0].get('contextWindow') == 32768, 'automatic limit')
        backend.openSession(source.id)
        wait(lambda: backend._view is source and source.draft == '保留原会话的未发送草稿', 'restore')
        assert backend.send('继续验证原会话')
        wait(lambda: not source.busy, 'continued turn')
        assert not source.failed
        assert fixture.observed[-1][-1] <= 6553, fixture.observed[-1][-1]
        assert '请继续整理这份报告' not in str(fixture.observed[-1][0])
        assert backend.send('测试连接中断')
        wait(lambda: not source.busy, 'TLS failure')
        QTest.qWait(300)
        row = len(backend.displayMessages) - 1
        click('attemptRepair_' + str(row))
        assert find('startRepair')
        click('startRepair')
        wait(lambda: backend._view is not source, 'start SSL repair')
        network = backend._view
        wait(lambda: not network.busy, 'network repair')
        assert 'diagnosisKind' not in backend.store.data['sessionMeta'][network.id]
        assert 'UNEXPECTED_EOF_WHILE_READING' in backend.displayMessages[0]['text']
        assert '本地初步判断' not in backend.displayMessages[0]['text']
        assert source.id in backend.displayMessages[0]['text']
        assert 'sessions.recover' not in backend.displayMessages[0]['text']
        assert len(fixture.results) == 2
        assert not warnings, warnings
        print('CONTEXT_DIAGNOSIS_OK', flush=True)
    finally:
        backend.close()
        app.processEvents()
        import shiboken6
        shiboken6.delete(engine)
