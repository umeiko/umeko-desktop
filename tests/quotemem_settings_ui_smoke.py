"""Exercise QuoteMem settings and per-turn inspection in an isolated window, offline."""
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
work = tempfile.TemporaryDirectory(prefix='umeko-memory-ui-')
os.environ.update(UMEKO_DATA_DIR=work.name, PI_CODING_AGENT_DIR=str(Path(work.name) / 'agent'),
                  UMEKO_LANGUAGE='zh', QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software')
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from main import create_application

app, engine, backend = create_application()
window = engine.rootObjects()[0]


def find(name):
    stack = [window.contentItem()]
    while stack:
        item = stack.pop()
        if item.objectName() == name or item.objectName() == 'quoteMem-' + name:
            return item
        stack.extend(item.childItems())
    raise AssertionError(name)


def click(name):
    item = find(name)
    assert item.isVisible() and item.isEnabled(), name
    position = item.mapToScene(item.boundingRect().center()).toPoint()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, position)
    QTest.qWait(150)


def hover_memory():
    actions = find('messageActions_0')
    button = find('quoteMemInjection_0')
    QTest.mouseMove(window, QPoint(50, 40))
    QTest.qWait(100)
    assert actions.opacity() == 0 and not button.isEnabled()
    bubble = find('messageBubble_0')
    QTest.mouseMove(window, bubble.mapToScene(bubble.boundingRect().center()).toPoint())
    QTest.qWait(100)
    assert actions.opacity() == 1 and button.isEnabled()
    assert button.property('hint') == '记忆系统'
    QTest.mouseMove(window, button.mapToScene(button.boundingRect().center()).toPoint())
    QTest.qWait(100)
    assert button.property('interactionHovered')


def next_provider(role):
    click(role + '-source')
    QTest.keyClick(window, Qt.Key_Down)
    QTest.keyClick(window, Qt.Key_Return)
    QTest.qWait(120)


def choose(role, count, query, expected):
    click(role + '-modelId')
    results = find(role + '-results')
    assert results.property('count') == count
    search = find(role + '-search')
    search.setProperty('text', query)
    QTest.qWait(120)
    assert results.property('count') == 1
    QTest.keyClick(window, Qt.Key_Return)
    QTest.qWait(120)
    assert find(role + '-modelId').property('displayText') == expected


original = backend.store.data['providers']
try:
    window.resize(1340, 900)
    window.setProperty('page', 'settings')
    window.setProperty('settingsTab', 14)
    QTest.qWait(650)
    assert find('settingsTab_14').property('text') == '长期记忆'
    assert find('workspacePageTitle').property('text') == '长期记忆'
    search = find('globalSettingsSearch')
    search.forceActiveFocus()
    search.setProperty('text', 'QuoteMem')
    QTest.qWait(150)
    match = find('settingsSearchResult_quotemem').property('modelData')
    assert match['title'] == '长期记忆'
    search.setProperty('text', '')
    QTest.mouseMove(window, QPoint(50, 40))
    QTest.qWait(150)
    # Guidance stays beside each setting without changing it or expanding the card.
    first = find('quoteMemEnabledHelp')
    privacy_help = find('quoteMemPrivacyHelp')
    row_y = privacy_help.mapToScene(privacy_help.boundingRect().center()).y()
    QTest.mouseMove(window, first.mapToScene(first.boundingRect().center()).toPoint())
    QTest.qWait(500)
    assert first.property('pinned')
    assert '记忆系统' in find('helpText_quoteMemEnabledHelp').property('text')
    assert privacy_help.mapToScene(privacy_help.boundingRect().center()).y() == row_y
    QTest.mouseMove(window, QPoint(50, 40))
    QTest.qWait(400)
    assert not first.property('pinned')
    click('quoteMemPrivacyHelp')
    assert privacy_help.property('pinned')
    assert '密码' in find('helpText_quoteMemPrivacyHelp').property('text')
    click('quoteMemPrivacyHelp')
    assert not privacy_help.property('pinned')
    assert '自动启动' in find('quoteMemComponentsHelp').property('help')
    assert '费用' in find('quoteMemChatHelp').property('help')
    assert '记忆库' in find('quoteMemEmbeddingHelp').property('help')
    privacy = find('quoteMemKeepPrivacyData')
    assert not privacy.property('checked')
    for keep in (True, False):
        click('quoteMemKeepPrivacyData')
        assert privacy.property('checked') is keep
        assert backend.store.data['quoteMem']['keepPrivacyData'] is keep
        assert not backend.quoteMem.settings['enabled']
    console = find('quoteMemServiceAction')
    assert console.isVisible() and not console.isEnabled()
    assert console.property('text') == '打开 QuoteMem 管理页'
    manager = backend.localCapabilities
    if manager.platform in ('windows-x64', 'macos-arm64'):
        assert '24' in find('quoteMemUpdateHelp').property('help')
        auto = find('quoteMemAutoUpdate')
        assert auto.property('checked')
        for enabled in (False, True):
            click('quoteMemAutoUpdate')
            assert auto.property('checked') is enabled and manager.quoteMemUpdate['enabled'] is enabled
        with patch.object(manager._quote_updates, 'fetch', return_value={'latest':'0.6.5','updates':{}}), \
                patch.object(manager, 'prepare') as download:
            click('quoteMemCheckUpdate-quotemem')
            for _ in range(120):
                if not manager.busy:
                    break
                QTest.qWait(50)
            assert find('quoteMemUpdateStatus').property('text') == '官方最新稳定版 0.6.5'
            download.assert_not_called()
        assert not backend.quoteMem.settings['enabled']
    assert find('chat-source').property('currentIndex') == -1
    assert find('chat-source').property('displayText') == '选择供应商'
    assert not find('chat-modelId').isEnabled()
    # Change the accounts after loading the tab. Lists must be scoped to one account.
    backend.store.data['providers'] = [
        dict(api='openai', id='a', name='First', models=[
            dict(alias=f'chat-{i}', upstream=f'chat-{i}') for i in range(10000)]),
        dict(api='openai', id='b', name='Second', models=[dict(alias='chat-9999', upstream='other')]),
        dict(api='embedding', id='e', name='Vectors', models=[], generationModels=['v1', 'v2'])]
    next_provider('chat')
    assert find('chat-source').property('count') == 3  # Two accounts and the custom API form.
    assert find('chat-source').property('currentText') == 'First'
    choose('chat', 10000, 'CHAT-9999', 'chat-9999')
    next_provider('chat')
    assert find('chat-modelId').property('displayText') == '选择模型 ID'
    choose('chat', 1, 'chat', 'chat-9999')
    # On macOS the component update card can push the model pickers below the viewport.
    scroll = find('settingsScroll')
    item = find('embed-source')
    y = item.mapToItem(scroll, item.boundingRect().center()).y()
    if not 0 <= y < scroll.height():
        flick = scroll.property('contentItem')
        offset = flick.property('contentY') + y - scroll.height() / 2
        flick.setProperty('contentY', max(0, min(offset, flick.property('contentHeight') - flick.height())))
        QTest.qWait(100)
    next_provider('embed')
    choose('embed', 2, 'v2', 'v2')
    assert find('embed-source').property('currentText') == 'Vectors'
    assert not backend.quoteMem.settings['enabled']

    backend.dismissProviderWelcome()
    window.setProperty('page', 'chat')
    record = backend._view
    record.id = 'local-fixture'
    record.messages = [
        dict(role='user', text='问题', timestamp=1792559520000, entryId='a', error=False),
        dict(role='assistant', text='回答', timestamp=1792559580000, entryId='b', error=False)]
    backend.chatChanged.emit()
    backend.transcriptChanged.emit()
    QTest.qWait(400)
    memory = backend.quoteMem
    assert memory.save(dict(enabled=True, chatSource='provider', chatProviderId='b',
                            chatModelId='chat-9999', embedSource='provider', embedProviderId='e', embedModelId='v2'))
    memory._client = {'url': 'http://127.0.0.1:8181'}
    context = 'instructions\n<said-recently>\n杭州 &amp; &lt;上海&gt;\n</said-recently>'
    backend._handle_pi_event(record, dict(type='quotemem_injected', sessionId=record.id,
        timestamp=record.messages[0]['timestamp'], context=context, url=memory._client['url']))
    QTest.qWait(100)
    assert find('quoteMemInjection_0').property('glyph') == 'memory-thought'
    hover_memory()
    click('quoteMemInjection_0')
    fork, bubble = find('forkMessage_0'), find('quoteMemInjection_0')
    assert fork.isVisible() and bubble.isVisible()
    assert fork.mapToItem(bubble, fork.boundingRect().topRight()).x() < 0
    assert find('quoteMemContext_0').property('text') == '杭州 & <上海>'
    click('quoteMemOriginal_0')
    assert find('quoteMemContext_0').property('text') == context
    memory.clear_injections()
    QTest.qWait(100)
    receipt = 'Which memory should I forget?'
    backend._handle_pi_event(record, dict(type='quotemem_injected', sessionId=record.id,
        timestamp=record.messages[0]['timestamp'], kind='forget', context=receipt, url=memory._client['url'],
        receipts=[dict(status='nothing', earlier=True, reason='held'),
                  dict(status='failed', earlier=True, reason='delivery_busy'),
                  dict(status='choose', choices=[dict(n=1, statement='杭州', takes='whole')])]))
    QTest.qWait(100)
    hover_memory()
    click('quoteMemInjection_0')
    assert find('quoteMemInjection_0').property('hint') == '记忆系统'
    QTest.mouseMove(window, QPoint(50, 40))
    QTest.qWait(100)
    assert find('messageActions_0').opacity() == 0 and not find('quoteMemInjection_0').isEnabled()
    assert find('quoteMemContext_0').isVisible()
    summary = find('quoteMemContext_0').property('text')
    assert '回复编号' in summary and '1. 遗忘整条记忆 · 杭州' in summary and receipt not in summary
    assert '无法单独移除' in summary and '服务繁忙' in summary and '没有找到' not in summary
    backend.setLanguage('en')
    QTest.qWait(150)
    assert find('quoteMemInjection_0').property('hint') == 'Memory system'
    summary = find('quoteMemContext_0').property('text')
    assert 'could not isolate' in summary and 'service was busy' in summary
    assert '1. Forget the entire memory · 杭州' in summary
    click('quoteMemOriginal_0')
    assert find('quoteMemContext_0').property('text') == receipt
    assert memory.save(dict(enabled=False))
    QTest.qWait(150)
    assert not memory.injectionKeys
    assert not find('chatMessage_0').property('memoryKey')
    print('QUOTEMEM_UI_OK provider switching, model search, memory preview, exact context and disable')
finally:
    backend.store.data['providers'] = original
    backend.close()
    window.hide()
