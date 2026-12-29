"""Exercise separate authoring and execution sessions, card execution and file discovery."""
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
os.environ.update(QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software', PI_OFFLINE='1')

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from app.integration import Completion
from app.pi_runtime import node_executable
from app.storage import Store
from main import create_application


class BuilderModel:
    """Script the model only. Pi must dispatch actual desktop, read and write calls."""
    ready = True

    def __init__(self):
        self.calls = []
        self.responses = []
        self.card = {}
        self.type_id = ''
        self.request = None
        self.inventories = []
        self.design_started = threading.Event()
        self.continue_design = threading.Event()

    def complete(self, model, messages, tools, max_tokens):
        if not tools:
            return Completion('周报助手')
        last = messages[-1]
        self.inventories.append({tool.get('function', tool)['name'] for tool in tools})
        if last['role'] == 'tool' and self.calls[-1] == 'read':
            content = last['content']
            if isinstance(content, list):
                content = '\n'.join(item.get('text', '') for item in content)
            data, _ = json.JSONDecoder().raw_decode(content[content.index('{'):])
            name, args = 'write', {'path': data['outputPath'], 'content': '# 项目周报'}
        elif last['role'] == 'tool':
            self.responses.append(str(last['content']))
            return Completion('已完成。')
        elif '制作周报卡片' in str(last):
            assert 'Coworker builder mode is ON' in str(messages)
            self.design_started.set()
            assert self.continue_design.wait(15)
            name, args = 'umeko_desktop', {'operation': 'cowork.actions.upsert',
                                          'arguments': {'id': self.type_id, 'config': self.card}}
        else:
            assert 'Coworker builder mode is ON' not in str(messages[0])
            assert '帮我添加制作周报卡片' not in str(messages)
            assert self.request.name in str(last), last
            name, args = 'read', {'path': str(next(self.request.parent.rglob('*.md')))}
        self.calls.append(name)
        return Completion(tool_calls=[{'id': 'builder-' + str(len(self.calls)), 'name': name, 'arguments': args}])


def test():
    with tempfile.TemporaryDirectory(prefix='umeko-builder-') as temporary:
        base = Path(temporary).resolve()
        os.environ.update(UMEKO_DATA_DIR=str(base / 'profile'), PI_CODING_AGENT_DIR=str(base / 'agent'), UMEKO_LANGUAGE='zh')
        store = Store()
        store.data['agent']['agentDir'] = str(base / 'agent')
        store.data.update(workspace=str(base), selectedProvider='internal', selectedModel='umeko-default',
                          providers=[{'id': 'internal', 'name': '验收模型', 'api': 'internal', 'baseUrl': '', 'key': '',
                                      'models': [{'upstream': 'default', 'alias': 'umeko-default'}]}])
        store.save()
        # A timed pet greeting shares the adapter but has its own tool inventory.
        plugins = base / 'profile/desktop-plugins/settings.json'
        plugins.parent.mkdir(parents=True, exist_ok=True)
        plugins.write_text(json.dumps({'enabled': {'desktop-pet': False}}), encoding='utf-8')
        model = BuilderModel()
        with patch('app.controller.load_adapter', return_value=model):
            app, engine, b = create_application()
        window = engine.rootObjects()[0]
        window.resize(1360, 840)
        cowork = b.cowork
        warnings = []
        engine.warnings.connect(lambda rows: warnings.extend(item.toString() for item in rows))

        def wait(condition, detail):
            deadline = time.monotonic() + 35
            while time.monotonic() < deadline:
                QTest.qWait(40)
                # Give Python workers (including the model and MCP probe) time outside Qt.
                time.sleep(.01)
                if condition():
                    return
            raise AssertionError((detail, warnings[-5:], model.calls, str(b._view.messages[-1:])[:450]))

        def find(name):
            stack = [window.contentItem()]
            while stack:
                item = stack.pop()
                if item.objectName() == name and item.isVisible():
                    return item
                stack.extend(item.childItems())

        def click(name):
            wait(lambda: find(name) and find(name).isEnabled(), name)
            item = find(name)
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, item.mapToScene(item.boundingRect().center()).toPoint())
            QTest.qWait(200)

        def call(operation, **kwargs):
            result = b._umeko_control.execute({'operation': operation, 'arguments': kwargs}, b._view)
            assert result['ok'], result
            return result

        def job(operation, **kwargs):
            ticket = call(operation, **kwargs)['jobId']
            wait(lambda: call('jobs.get', id=ticket)['jobs'][0]['status'] != 'running', operation)
            result = call('jobs.get', id=ticket)['jobs'][0]
            assert result['status'] == 'done', result
            return result['result']['value']

        def capture(name):
            if os.environ.get('COWORK_SCREENSHOTS'):
                QTest.qWait(300)
                assert window.grabWindow().save(str(Path(os.environ['COWORK_SCREENSHOTS']) / (name + '.png')))

        try:
            assert 'cowork.actions.upsert' in call('help', topic='cowork')['document']
            type_id = call('cowork.create', config={'name': '项目助手', 'tools': ['read', 'write'],
                           'description': '从项目资料中提炼进展，跟踪风险，按需制作周报。'})['id']
            assert not cowork.rows
            cowork.showOverview()
            assert not cowork.saveInstance('', type_id, '研发周报', str(base))
            record = b._view
            wait(lambda: find('studyGenerate_collect') and not find('webPane').property('moving'), 'custom sidebar')
            workspace = Path(cowork.study.workspacePath)
            source = workspace / 'reference' / '项目进度.md'
            source.write_text('联调完成', encoding='utf-8')
            cowork.study.refreshFiles('reference')
            wait(lambda: len(cowork.study.sources) == 1, 'reference')
            assert cowork.deleteType(type_id) and source.exists()
            usage, usage_model = record, b.messageModel
            find('promptInput').setProperty('text', '使用会话的草稿')
            assert usage.draft == '使用会话的草稿'
            assert b.addAttachments(json.dumps([source.as_uri()]))
            click('coworkBuilderToggle')
            builder = record = b._view
            assert cowork.builderMode and record.cowork_builder == type_id and find('coworkBuilderHint')
            assert record.id != usage.id and record.key != usage.key and record.file != usage.file
            assert b.messageModel is not usage_model and not record.draft and not b.attachments
            assert not find('promptInput').property('text')
            assert '搭建' in find('workspacePageTitle').property('text')
            assert Path(cowork.study.workspacePath) == workspace
            assert type_id in cowork.runtime_config(record, b.store.data['agent'])['agent']['instructions']
            assert call('cowork.tools.list', id=type_id)['enabled'] == ['read', 'write']
            server = {'command': node_executable(), 'args': [str(ROOT / 'tests/fixtures/cowork-mcp-server.mjs')]}
            servers = job('cowork.mcp.add', id=type_id, config={'mcpServers': {'notes': server}})['servers']
            assert servers[0]['state'] == 'connected', servers
            tool = servers[0]['tools'][0]['name']
            call('cowork.update', id=type_id, config={'addTools': [tool]})
            assert cowork.categories[type_id]['toolOwners'][tool] == 'cowork:mcp:notes'
            assert not (base / 'agent/mcp.json').exists()
            skill = {'name': 'review-week', 'description': '周报校对', 'content': '校对日期'}
            path = Path(call('cowork.skills.save', id=type_id, config=skill)['skill'])
            call('cowork.skills.save', id=type_id, config={**skill, 'content': '核对数据和日期', 'replace': True})
            assert '核对数据和日期' in path.read_text(encoding='utf-8')
            skills = job('cowork.skills.list', id=type_id)['rows']
            assert any(row['id'] == str(path) and row['valid'] for row in skills)
            call('cowork.update', id=type_id, config={'widget': {'actionsTitle': '制作', 'sourcesTitle': '项目资料'}})
            card = {'id': 'weekly', 'label': '制作周报', 'icon': 'word', 'output': 'md',
                    'description': '汇总项目进度，提取风险和下周行动项。', 'prompt': '按周期和读者整理项目周报。',
                    'fields': [{'id': 'week', 'label': '统计周期', 'required': True, 'placeholder': '如 12 月第一周'},
                               {'id': 'audience', 'label': '读者', 'type': 'select', 'options': ['项目组', '负责人']},
                               {'id': 'risk', 'label': '单独列出风险项', 'type': 'boolean', 'default': True},
                               {'id': 'notes', 'label': '补充要求', 'type': 'textarea', 'placeholder': '可以指定需要重点关注的项目'}]}
            model.type_id, model.card = type_id, card
            assert b._send('帮我添加制作周报卡片', use_composer=False)
            wait(model.design_started.is_set, 'builder running')
            click('coworkBuilderToggle')
            assert b._view is usage and builder.busy and not b.busy
            assert find('promptInput').property('text') == '使用会话的草稿'
            model.continue_design.set()
            wait(lambda: not record.busy and find('studyGenerate_weekly'), 'Pi builder update')
            assert b._view is usage and not b.messageCount
            click('coworkBuilderToggle')
            assert b._view is builder and not find('promptInput').property('text')
            assert not record.failed and model.responses and 'weekly' in model.responses[0], model.responses
            assert {'umeko_desktop', 'bash', 'edit'} <= model.inventories[0], model.inventories[0]
            assert len(call('cowork.get', id=type_id)['config']['widget']['actions']) == 3
            capture('builder')
            click('studyGenerate_weekly')
            assert not find('runCoworkAction')
            click('closeCoworkAction')
            find('promptInput').setProperty('text', '搭建会话的草稿')
            builder_count = b.messageCount
            click('coworkBuilderToggle')
            record = b._view
            assert record is usage and not cowork.builderMode and builder_count and not b.messageCount
            assert record.draft == '使用会话的草稿' and len(b.attachments) == 1
            b.removeAttachment(b.attachments[0]['id'])
            b.setDraft('')
            b.editorText.emit('')
            runtime = cowork.runtime_config(record, b.store.data['agent'])['cowork']
            assert not runtime['fullTools'] and tool in runtime['allowedTools'] and str(path) in runtime['skillPaths']
            click('studyGenerate_weekly')
            assert not find('runCoworkAction').isEnabled()
            click('coworkField_week')
            for key in '2026-W51':
                QTest.keyClick(window, ord(key))
            click('coworkField_risk')
            find('coworkField_notes').setProperty('text', '标明责任人')
            capture('action')
            model.request = workspace / '.requests' / '动作要求.md'
            click('runCoworkAction')
            wait(lambda: not record.busy and len(model.responses) == 2, 'Pi action')
            request = next((workspace / '.requests').rglob('*.md')).read_text(encoding='utf-8')
            payload = json.loads(request[request.index('{'):])
            assert [row['value'] for row in payload['fields']] == ['2026-W51', '项目组', False, '标明责任人'], payload
            assert payload['references'] == [str(source)]
            target = Path(payload['outputPath'])
            assert target.parent == workspace / 'output'
            assert model.calls == ['umeko_desktop', 'read', 'write'] and not record.failed, model.responses
            assert not {'umeko_desktop', 'bash', 'edit'}.intersection(model.inventories[-1]), model.inventories[-1]
            assert target.read_text(encoding='utf-8') == '# 项目周报'
            wait(lambda: any(item['path'] == str(target) for item in cowork.study.artifacts), 'output')
            capture('workspace')
            assert builder.id not in {item['id'] for item in b._sessions}
            assert '帮我添加制作周报卡片' not in Path(usage.file).read_text(encoding='utf-8')
            assert '帮我添加制作周报卡片' in Path(builder.file).read_text(encoding='utf-8')
            assert '2026-W51' not in Path(builder.file).read_text(encoding='utf-8')
            click('coworkBuilderToggle')
            assert b._view is builder and b.messageCount == builder_count and builder.draft == '搭建会话的草稿'
            assert find('promptInput').property('text') == builder.draft
            click('coworkBuilderToggle')
            assert b._view is usage and not usage.draft and b.messageCount
            b._pool._clear_body(builder)
            click('coworkBuilderToggle')
            wait(lambda: cowork.builderMode and b.messageCount, 'reopen builder history from disk')
            assert b._view is builder and builder.loaded and builder.draft == '搭建会话的草稿'
            cowork.showOverview()
            assert not cowork.builderMode
            b.sessionFiles.deleteCoworker(usage.cowork)
            # The profile disappears before the background transcript index purge finishes.
            wait(lambda: usage.cowork not in cowork.profiles and not b.sessionFiles.busy,
                 'remove first instance and finish session cleanup')
            assert Path(builder.file).is_file() and target.is_file() and source.is_file()
            assert not cowork.saveInstance('', type_id, '另一份周报', str(base))
            second = b._view
            assert not b.messageCount and second.cowork != usage.cowork
            assert cowork.setBuilderMode(True)
            wait(lambda: cowork.builderMode and b.messageCount, 'shared authoring session')
            assert b._view is builder and builder.draft == '搭建会话的草稿'
            assert cowork.setBuilderMode(False)
            assert b._view is second and not b.messageCount
            # Share the actual authoring result without carrying over the MCP process or session.
            cowork.showOverview()
            wait(lambda: find('coworkCardExport_' + type_id), 'export button')
            scroll = find('coworkHomeScroll').property('contentItem')
            scroll.setProperty('contentY', max(0, scroll.property('contentHeight') - scroll.height()))
            QTest.qWait(250)
            click('coworkCardExport_' + type_id)
            wait(lambda: find('coworkShareName'), 'export preview')
            click('coworkInspectPackage')
            shared = base / 'weekly.coworker.json'
            assert cowork.sharing.exportFile(shared.as_uri())
            exported = shared.read_text(encoding='utf-8')
            assert str(base) not in exported and '搭建会话的草稿' not in exported and '2026-W51' not in exported
            assert tool not in exported and json.loads(exported)['requirements'] == ['mcp__notes__parent_note']
            click('coworkShareCancel')
            scroll.setProperty('contentY', 0.0)
            QTest.qWait(200)
            click('coworkHomeInstall')
            cowork.sharing.preview('file', shared.as_uri())
            wait(lambda: find('coworkShareName'), 'import preview')
            assert find('coworkShareName').property('text').endswith(' (2)')
            capture('install')
            prior = set(cowork.categories)
            click('coworkShareConfirm')
            installed, = set(cowork.categories) - prior
            click('coworkShareCancel')
            assert not cowork.saveInstance('', installed, '使用社区模板', str(base))
            wait(lambda: find('studyGenerate_weekly'), 'installed action')
            cfg = cowork.runtime_config(b._view, b.store.data['agent'])['cowork']
            assert tool not in cfg['allowedTools'] and not cfg['mcpDir']
            assert str(path) not in cfg['skillPaths']
            assert any(Path(p).read_bytes() == path.read_bytes() for p in cfg['skillPaths'])
            click('studyGenerate_weekly')
            wait(lambda: find('coworkField_notes'), 'imported form')
            assert not b.messageCount and not find('runCoworkAction').isEnabled()
            imported_workspace = Path(cowork.study.workspacePath)
            assert imported_workspace != workspace
            assert cowork.categories[installed]['widget'] == cowork.categories[type_id]['widget']
            model.request = imported_workspace / '.requests' / '动作要求.md'
            click('coworkField_week')
            for key in '2026-W52':
                QTest.keyClick(window, ord(key))
            click('runCoworkAction')
            wait(lambda: not b.busy and len(model.responses) == 3, 'shared Pi action')
            request = next(model.request.parent.rglob('*.md')).read_text(encoding='utf-8')
            payload = json.loads(request[request.index('{'):])
            assert [row['value'] for row in payload['fields']] == ['2026-W52', '项目组', True, '']
            assert not payload['references']
            assert Path(payload['outputPath']).parent == imported_workspace / 'output'
            assert Path(payload['outputPath']).read_text(encoding='utf-8') == '# 项目周报'
            assert not [item for item in warnings if any(part in item for part in ('CoworkActionSetup', 'StudyBuddyPane', 'CoworkOverview', 'CoworkShareDialog'))], warnings
            print('COWORK_BUILDER_UI_OK')
        finally:
            model.continue_design.set()
            b.close()
            window.close()
            app.processEvents()


if __name__ == '__main__':
    test()
