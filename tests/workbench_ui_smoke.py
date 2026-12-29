"""Native page -> ordinary Pi chat -> scoped desktop tool, MCP and Widget smoke."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update(QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software', PI_OFFLINE='1')

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QUrl
from PySide6.QtTest import QTest

from app.cowork_share_mcp import prefix
from app.integration import Completion
from app.pi_runtime import node_executable
from app.storage import Store
from main import create_application


class Model:
    ready = True

    def __init__(self):
        self.turns = []
        self.steps = []

    def complete(self, model, messages, tools, max_tokens):
        if not tools:
            return Completion('测试工作台')
        if not any(marker in str(messages[0]) for marker in ('workbench-builder', 'WORKBENCH_READING_TEST')):
            return Completion('OK')
        names = {tool.get('function', tool)['name'] for tool in tools}
        last = messages[-1]
        self.turns.append((str(messages[0]), names, str(last)))
        if self.steps:
            name, args = self.steps.pop(0)
            return Completion(tool_calls=[{'id': 'test-' + str(len(self.turns)), 'name': name, 'arguments': args}])
        if last['role'] != 'tool' and '摘录测试' in str(last):
            return Completion(tool_calls=[{'id': 'notes', 'name': prefix('notes') + 'parent_note', 'arguments': {}}])
        return Completion('工作台验收完成。')


def fixture(directory):
    directory.mkdir(parents=True)
    (directory / 'workbench.json').write_text(json.dumps(dict(apiVersion=1, id='reading', name='阅读工作台',
        description='整理阅读笔记，核对引用出处。', systemPrompt='WORKBENCH_READING_TEST', actions={'notes': '摘录测试'},
        tools=['read'], widgets=['file-tree'], openWidget='file-tree', skills=['reading'],
        mcpServers={'notes': dict(command=str(node_executable()), args=[str(ROOT / 'tests/fixtures/cowork-mcp-server.mjs')],
                                  tools=['parent_note'])})), encoding='utf-8')
    (directory / 'Main.qml').write_text('''import QtQuick
import QtQuick.Controls
Item {
    required property var sdk
    Button { objectName: "notesAction"; anchors.centerIn: parent; text: sdk.name; onClicked: sdk.run("notes") }
}''', encoding='utf-8')
    skill = directory / 'skills' / 'reading' / 'SKILL.md'
    skill.parent.mkdir(parents=True)
    skill.write_text('---\nname: reading\ndescription: Read with citations.\n---\nUse sources.', encoding='utf-8')


def test():
    with tempfile.TemporaryDirectory(prefix='umeko-workbench-') as temp:
        base = Path(temp).resolve()
        os.environ.update(UMEKO_DATA_DIR=str(base / 'profile'), PI_CODING_AGENT_DIR=str(base / 'agent'), UMEKO_LANGUAGE='zh')
        store = Store()
        store.data['agent']['agentDir'] = str(base / 'agent')
        store.data.update(workspace=str(base), selectedProvider='internal', selectedModel='umeko-default',
                          providers=[{'id': 'internal', 'name': '验收模型', 'api': 'internal', 'baseUrl': '', 'key': '',
                                      'models': [{'upstream': 'default', 'alias': 'umeko-default'}]}])
        store.data['ui']['providerWelcomeDismissed'] = True
        store.save()
        builder_dir = store.default_workspace / 'workbenches/builder'
        fixture(base / 'template')
        model = Model()
        with patch('app.controller.load_adapter', return_value=model):
            app, engine, b = create_application()
        window = engine.rootObjects()[0]
        window.resize(1360, 840)
        warnings = []
        b.toast.connect(lambda message: print('toast', message, flush=True))
        engine.warnings.connect(lambda rows: warnings.extend(item.toString() for item in rows))

        def wait(condition, detail):
            deadline = time.monotonic() + 24
            while time.monotonic() < deadline:
                QTest.qWait(40)
                time.sleep(.01)
                if condition():
                    return
            raise AssertionError((detail, warnings[-5:], [(t[1], t[2][:260]) for t in model.turns], str(b._view.messages[-1:])[:450]))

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
            QTest.qWait(150)
            print('clicked', name, flush=True)

        def screenshot(name):
            directory = os.environ.get('UMEKO_WORKBENCH_SHOTS')
            if directory:
                QTest.qWait(350)
                window.grabWindow().save(str(Path(directory) / (name + '.png')))

        def done(before):
            wait(lambda: len(model.turns) > before and not b._view.busy and b._view.file, 'Pi completion')
            assert not b._view.cowork
            assert b.store.data['sessionMeta'][b._view.id]['workbench'] == b._view.workbench['version']

        try:
            QTest.qWait(500)
            assert not b.desktopSettings['workbenchEnabled'] and not find('openWorkbenchButton')
            b.saveDesktopSettings('{"workbenchEnabled": true}')
            ordinary = b._view
            wait(lambda: find('workbenchModeIcon') and find('coworkModeIcon'), 'sidebar icons')
            icon = find('workbenchModeIcon')
            assert icon.property('assetName') == 'cowork-workspace'
            assert icon.width() == find('coworkModeIcon').width()
            assert not icon.property('selected')
            click('openWorkbenchButton')
            assert icon.property('selected')
            screenshot('home')
            click('workbenchCard_builder')
            wait(lambda: find('build_workbench'), 'studio')
            screenshot('builder')
            click('workbenchWidgets')
            click('workbenchToggle_git-viewer')
            click('workbenchPanel_file-tree')
            screenshot('widgets')
            QTest.keyClick(window, Qt.Key_Escape)
            QTest.qWait(150)
            click('build_workbench')
            done(0)
            assert Path(b._view.workspace) == builder_dir
            prompt, names, message = model.turns[-1]
            assert 'workbench-builder' in prompt and '原生工作台' in message, (prompt[-500:], message)
            assert 'umeko_desktop' in names and 'write' in names and 'bash' not in names, names
            builder = b._view
            assert 'git-viewer' not in builder.workbench['widgets']
            assert b.desktopPlugins.page.get('id') == 'file-tree'
            assert b.desktopPlugins.enabled('git-viewer')
            assert all(p['id'] in builder.workbench['widgets'] for p in b.desktopPlugins.sessionPlugins)
            assert not b.desktopPlugins.openPage('terminal')
            assert not b.desktopPlugins.openPage('git-viewer')
            QTest.qWait(400)
            b.desktopPlugins.closePage()
            before = len(model.turns)
            click('openWorkbenchButton')
            click('workbenchCreate')
            model.steps = [('umeko_desktop', {'operation': 'cowork.create', 'arguments': {
                'config': {'name': '验收助手', 'description': '记录验收结果', 'prompt': '逐条核对验收结果。'}}})]
            click('build_cowork')
            done(before)
            assert b._view.id != builder.id and '协同办公场景' in model.turns[before][2]
            assert 'git-viewer' in b._view.workbench['widgets']
            assert any(b.cowork._local(row['name']) == '验收助手' for row in b.cowork.categories.values()), model.turns[-1][2]
            before = len(model.turns)
            click('openWorkbenchButton')
            click('workbenchCard_builder')
            assert not (builder_dir / 'reading').exists()
            model.steps = [('read', {'path': str(ROOT / 'cowork-skills/workbench-builder/SKILL.md')}),
                           ('umeko_desktop', {'operation': 'workbenches.list', 'arguments': {}})]
            for path in sorted((base / 'template').rglob('*')):
                if path.is_file():
                    model.steps.append(('write', {'path': 'reading/' + path.relative_to(base / 'template').as_posix(),
                                                  'content': path.read_text(encoding='utf-8')}))
            model.steps.append(('umeko_desktop', {'operation': 'workbenches.preview', 'arguments': {'id': 'reading'}}))
            find('workbenchInput').setProperty('text', '安装测试')
            click('workbenchSend')
            wait(lambda: find('workbenchTrust'), 'review')
            screenshot('review')
            assert len(b.workbenches.rows) == 1
            click('workbenchTrust')
            wait(lambda: len(b.workbenches.rows) == 2, 'installed')
            done(before)
            assert 'awaiting_user_review' in model.turns[-1][2], model.turns[-1][2]
            assert any('file-tree' in row[2] and 'widgets' in row[2] for row in model.turns[before:])
            before = len(model.turns)
            click('openWorkbenchButton')
            click('workbenchCard_reading')
            click('notesAction')
            done(before)
            assert Path(b._view.workspace) == builder_dir.parent / 'reading'
            prompt, names, message = model.turns[-1]
            assert 'WORKBENCH_READING_TEST' in prompt and 'Read with citations' in prompt, prompt[-450:]
            assert names == {'read', prefix('notes') + 'parent_note'}, names
            assert 'MCP note: parent-note' in message, message
            assert [row['id'] for row in b.desktopPlugins.sessionPlugins] == ['file-tree']
            assert b.desktopPlugins.page.get('id') == 'file-tree'
            screenshot('custom')
            saved = next(s for s in b._sessions if s['id'] == b._view.id)
            manager = b.desktopPlugins
            assert not manager.openPage('terminal')
            assert not b._umeko_control.execute({'operation': 'widgets.open', 'arguments': {'id': 'terminal'}}, b._view)['ok']
            assert not b._umeko_control.execute({'operation': 'workbenches.list', 'arguments': {}}, b._view)['ok']
            assert all(p['id'] == 'file-tree' for p in manager.prompt_sources(b._view))
            filename = builder_dir / 'reading/workbench.json'
            update = json.loads(filename.read_text(encoding='utf-8'))
            update.update(name='新版阅读', widgets=['terminal'], openWidget='terminal')
            filename.write_text(json.dumps(update), encoding='utf-8')
            b.workbenches.importFile(QUrl.fromLocalFile(str(filename)).toString())
            wait(lambda: find('workbenchTrust'), 'update review')
            click('workbenchTrust')
            wait(lambda: b.workbenches.rows[1]['name'] == '新版阅读', 'update')
            b.workbenches._cache.clear()
            restored = b._saved_pi_record(saved, read_transcript=False)
            assert restored.workbench == b._view.workbench
            assert restored.workbench['widgets'] == ['file-tree']
            b._activate(ordinary)
            wait(lambda: not b.desktopPlugins.page, 'widget close')
            assert b.desktopPlugins.openPage('terminal')
            b.desktopPlugins.closePage()
            click('openWorkbenchButton')
            b.saveDesktopSettings('{"workbenchEnabled": false}')
            wait(lambda: window.property('page') == 'chat' and not find('openWorkbenchButton'), 'disable')
            assert not [w for w in warnings if 'Workbench' in w], warnings
            print('WORKBENCH_UI_OK')
        finally:
            window.hide()
            b.close()
            engine.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


if __name__ == '__main__':
    test()
