"""Verify category settings, instance actions and Cowork conversations."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import uuid
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update(QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software')

from PySide6.QtCore import QObject, Qt
from PySide6.QtQml import QQmlEngine, QQmlExpression
from PySide6.QtTest import QTest
from app.pi_runtime import node_executable
from app.cowork_documents import translation_paths
from main import create_application


def test():
    with tempfile.TemporaryDirectory(prefix='umeko-cowork-creation-') as temporary:
        base = Path(temporary).resolve()
        workspace = base / 'folder-a'
        second = base / 'folder-b'
        third = base / 'folder-c'
        for folder in (workspace, second, third):
            folder.mkdir()
        os.environ.update(UMEKO_DATA_DIR=str(base / 'profile'), PI_CODING_AGENT_DIR=str(base / 'agent'), UMEKO_LANGUAGE='zh')
        app, engine, backend = create_application()
        window = engine.rootObjects()[0]
        window.resize(1320, 860)
        cowork = backend.cowork
        notices = []
        engine.warnings.connect(lambda rows: notices.extend(item.toString() for item in rows))

        def wait(condition, detail, timeout=12):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                QTest.qWait(25)
                if condition():
                    return
            raise AssertionError((detail, notices[-15:]))

        def find(name):
            stack = [window.contentItem()]
            hidden = None
            while stack:
                item = stack.pop()
                if item.objectName() == name:
                    if item.isVisible():
                        return item
                    hidden = item
                stack.extend(item.childItems())
            return hidden

        def click(name):
            wait(lambda: find(name) and find(name).isVisible() and find(name).isEnabled(), name)
            item = find(name)
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, item.mapToScene(item.boundingRect().center()).toPoint())
            QTest.qWait(140)

        def check_skill_delete(identifier, query, deletable=False):
            find('coworkCapabilityFilter_skills').setProperty('text', query)
            option = 'coworkOption_' + identifier
            wait(lambda: find(option) and find(option).isVisible(), option)
            trash = find('coworkDeleteSkill_' + identifier)
            assert bool(trash and trash.isVisible()) is deletable, identifier

        def expression(source, object_name='coworkEditor'):
            editor = window.findChild(QObject, object_name)
            value = QQmlExpression(QQmlEngine.contextForObject(editor), editor, source)
            value.evaluate()
            assert not value.hasError(), value.error().toString()

        def context(identifier, action):
            name = 'sidebarRow_' + identifier
            # Model changes can precede creation of the visible ListView row.
            wait(lambda: find(name) and find(name).isVisible(), name)
            row = find(name)
            point = row.mapToScene(row.boundingRect().center()).toPoint()
            QTest.mouseClick(window, Qt.RightButton, Qt.NoModifier, point)
            click(action)

        def choose_folder(folder):
            expression(f'chooseFolder({json.dumps(folder.as_uri())})', 'coworkSessionDialog')

        try:
            QTest.qWait(450)
            assert backend.desktopSettings['coworkEnabled']
            assert find('openCoworkButton').isVisible()
            click('settingsButton')
            click('settingsTab_3')
            click('openUmekoDesktopSettingsButton')
            click('openCoworkWebNetwork')
            assert find('coworkWebProxyMode').property('currentIndex') == 0
            click('coworkWebProxyDns')
            find('coworkWebProxyMode').setProperty('currentIndex', 2)
            find('coworkWebProbeUrl').setProperty('text', 'https://127.0.0.1')
            click('coworkWebProbeRun')
            wait(lambda: cowork.webNetwork.result.get('code') == 'ADDRESS_DENIED', 'web access diagnostic', timeout=30)
            assert find('coworkWebProbeResult').isVisible()
            click('coworkWebSave')
            assert cowork.webNetwork.settings['mode'] == 'direct'
            assert cowork.webNetwork.settings['proxyDns'] is True
            click('settingsButton')
            ordinary = backend._view
            ordinary.resources['toolCatalog'] = [
                {'name': name, 'owner': f'builtin:{name}',
                 'description': f'Short summary for {name}.\n\n' + ('Long tool documentation ' * 40)}
                for name in ('codemode', 'tool_search')
            ]
            click('openCoworkButton')
            assert cowork.active and not cowork.activeRole and cowork.rows == []
            assert find('coworkHome').isVisible() and not find('promptInput').isVisible()
            assert find('coworkHomeNewType').isEnabled()
            assert find('coworkCard_study').isVisible() and find('coworkCard_office').isVisible()
            assert not find('coworkCardNewType') and not find('coworkEmptyNewType')
            click('coworkCard_office')
            default_workspace = str((base / 'profile/workspace').resolve())
            assert find('coworkInstanceTitle').property('text') == '文档生成'
            assert find('coworkInstanceWorkspace').property('text') == default_workspace
            assert find('coworkInstanceConfirm').isEnabled()
            click('coworkInstanceCancel')
            click('coworkCard_study')
            assert find('coworkInstanceTitle').property('text') == '学习助手'
            choose_folder(workspace)
            click('coworkInstanceConfirm')
            identifier = cowork.activeRole
            assert identifier.startswith('custom-')
            with patch('app.cowork_study.hyperframes_supported', return_value=False), \
                    patch.object(backend, '_send') as send, patch.object(cowork.study, '_notify') as notify:
                assert not cowork.study.generate('video', {'topic': 'First-time video setup'})
                send.assert_not_called()
                assert 'Windows x64' in notify.call_args.args[0]
            assert [row['id'] for row in cowork.rows] == ['cowork-type:study', identifier]
            assert cowork.role['workspace'] == str(workspace)
            assert cowork.rows[0]['title'] == cowork.rows[1]['title'] == '学习助手'
            assert 'path' not in cowork.rows[0] and cowork.rows[1]['displayTitle'] == 'folder-a @ 学习助手'
            assert cowork.rows[1]['kind'] == 'coworkDraft'
            assert not find('newProjectSession_' + identifier).isVisible()
            assert not find('openWorkspacePickerButton').isVisible() and not find('createCoworkerButton')
            click('coworkGroupRolesButton')
            assert find('editCoworkType_study').property('glyph') == 'settings'
            click('editCoworkType_study')
            assert find('coworkNameField').property('text') == '学习助手'
            assert not find('coworkWebTab')
            click('coworkSkillsTab')
            wait(lambda: not cowork.skillsLoading, 'Study Skill inventory')
            check_skill_delete('frontend-slides', 'frontend-slides')
            check_skill_delete('bundled:skill-creator', 'skill-creator')
            for builtin_skill in ('frontend-slides', 'bundled:skill-creator'):
                cowork.deleteSkill('study', builtin_skill)
                assert not cowork.importingSkill
            sample = workspace / 'trash-fixture'
            sample.mkdir()
            (sample / 'SKILL.md').write_text('---\nname: trash-fixture\ndescription: Test Skill.\n---\nA user upload.\n', encoding='utf-8')
            cowork.importSkill('study', '', str(sample))
            wait(lambda: not cowork.importingSkill, 'Upload Skill', timeout=45)
            assert not cowork.resourceError, cowork.resourceError
            upload = cowork.root / 'skill-library/trash-fixture/SKILL.md'
            check_skill_delete(str(upload), 'trash-fixture', deletable=True)
            click('coworkToolsTab')
            assert find('coworkToolsTab').property('text').startswith('Tools')
            for source in ('public', 'builtin', 'custom'):
                assert find('coworkCapabilityList_tools_' + source).isVisible()
            tool_results = find('coworkCapabilityList_tools_public')
            assert find('coworkCapabilityList_tools_builtin').property('count') > 0
            assert tool_results.property('count') > 0
            editor = window.findChild(QObject, 'coworkEditor')
            results_on_close = []
            editor.closed.connect(lambda: results_on_close.append(tool_results.property('count')))
            search = find('coworkCapabilityFilter_tools')
            for scale in (1.0, 1.7):
                backend.setFontScale(scale)
                for name in ('codemode', 'tool_search'):
                    search.setProperty('text', name)
                    wait(lambda: find('coworkOption_' + name) is not None, 'filtered tool row')
                    QTest.qWait(80)
                    option = find('coworkOption_' + name)
                    body = option.property('contentItem')
                    details = next(item for item in body.childItems() if item.objectName() == 'coworkOptionDescription')
                    assert details.property('lineCount') == 2 and details.property('truncated')
                    assert details.property('contentWidth') <= details.width() + 1
                    assert details.mapToItem(option, details.boundingRect().topRight()).x() <= option.property('indicator').x()
            backend.setFontScale(1.0)
            search.setProperty('text', '')
            click('coworkAddMcp')
            find('coworkMcpJson').setProperty('text', '{"mcpServers":')
            click('coworkConfirmMcp')
            wait(lambda: not cowork.mcpBusy and bool(cowork.mcpError), 'invalid MCP JSON', timeout=30)
            assert not (cowork.root / 'mcp/study/mcp.json').exists()
            server = {'command': node_executable(), 'args': [str(ROOT / 'tests/fixtures/cowork-mcp-server.mjs')]}
            find('coworkMcpJson').setProperty('text', json.dumps({'mcpServers': {'notes': server}}))
            click('coworkConfirmMcp')
            wait(lambda: not cowork.mcpBusy and any(row['state'] == 'connected' for row in cowork.mcpServers), 'MCP discovery', timeout=30)
            assert not (base / 'agent/mcp.json').exists()
            mcp_option = next(row['id'] for row in cowork.toolOptions if row['label'] == 'parent-note')
            click('coworkOption_' + mcp_option)
            search.setProperty('text', '管理 Umeko')
            assert find('coworkOption_umeko_desktop').property('checked')
            click('coworkOption_umeko_desktop')
            assert not find('coworkOption_umeko_desktop').property('checked')
            click('coworkOption_umeko_desktop')
            click('coworkSubagentsTab')
            assert find('coworkSubagentEnabled_researcher').property('checked')
            click('coworkSubagentEnabled_reviewer')
            click('coworkSubagentEdit_reviewer')
            assert '副本' not in find('coworkSubagentName').property('text')
            find('coworkSubagentName').setProperty('text', '文献复核')
            click('coworkSaveSubagent')
            assert not find('coworkSubagentEnabled_reviewer').property('checked')
            backend.store.data['providers'] = [{
                'id':'fixture', 'name':'Fixture', 'api':'openai', 'key':'',
                'baseUrl':'http://127.0.0.1:1/v1', 'models':[{'alias':'child-model','upstream':'child-model'}],
            }]
            click('coworkSubagentClone_reviewer')
            assert find('coworkSubagentName').property('text') == '文献复核 副本'
            find('coworkSubagentName').setProperty('text', '本地复核')
            find('coworkSubagentPrompt').setProperty('text', 'Review paper citations.')
            click('coworkSubagentTab_1')
            for source in ('public', 'builtin', 'custom'):
                assert find('coworkCapabilityList_tools_' + source).isVisible()
            find('coworkCapabilityFilter_tools').setProperty('text', 'grep')
            wait(lambda: find('coworkOption_grep') and find('coworkOption_grep').isVisible(), 'child grep')
            option = find('coworkOption_grep')
            assert option.property('indicator').objectName() == 'umekoCheckIndicator'
            assert option.property('checked')
            click('coworkOption_grep')
            find('coworkCapabilityFilter_tools').setProperty('text', '')
            child_mcp_option = next(row['id'] for row in cowork.subagentToolOptions if row['label'] == 'child-note')
            click('coworkOption_' + child_mcp_option)
            click('coworkSubagentTab_2')
            for source in ('public', 'builtin', 'custom'):
                assert find('coworkCapabilityList_skills_' + source).isVisible()
            check_skill_delete('frontend-slides', 'frontend-slides')
            check_skill_delete(str(upload), 'trash-fixture', deletable=True)
            click('coworkDeleteSkill_' + str(upload))
            click('coworkConfirmDeleteSkill')
            wait(lambda: not cowork.importingSkill and not upload.exists(), 'Delete uploaded Skill', timeout=45)
            click('coworkSubagentTab_3')
            find('coworkSubagentModel').setProperty('currentIndex', 1)
            click('coworkSubagentTab_4')
            pack_index = next(i for i, row in enumerate([pack for pack in backend.subagentCharacterPacks if pack['id'] != 'system'], 1)
                              if row['id'] == 'komari')
            find('coworkSubagentCharacter').setProperty('currentIndex', pack_index)
            click('coworkSaveSubagent')
            click('coworkSubagentDelete_planner')
            assert not find('coworkSubagentEdit_planner')
            click('coworkSaveRole')
            wait(lambda: results_on_close, 'close role editor')
            assert results_on_close == [0], results_on_close
            assert 'umeko_desktop' in cowork.role['tools']
            assert 'umeko_desktop' not in {row['id'] for row in cowork.subagentToolOptions}
            expected = ['researcher', 'reviewer', 'child-']
            assert all(row['id'].startswith(prefix) for row, prefix in zip(cowork.role['subagents'], expected))
            assert cowork.role['hiddenSubagents'] == ['planner']
            assert not cowork.role['subagents'][1]['enabled']
            child = cowork.role['subagents'][2]
            assert child['name'] == '本地复核' and child['enabled'], child
            assert 'grep' not in child['tools']
            assert child['prompt'] == 'Review paper citations.'
            assert child['skills'] == ['evidence-citations']
            assert child['model'] == 'child-model' and child['character'] == 'komari'
            assert cowork.role['toolOwners'][mcp_option] == child['toolOwners'][child_mcp_option] == 'cowork:mcp:notes'
            click('newCoworkInstance_study')
            assert not find('coworkTemplateChoice').isVisible()
            assert find('coworkInstanceTitle').property('text') == '学习助手'
            choose_folder(second)
            click('coworkInstanceConfirm')
            other = cowork.activeRole
            assert other != identifier and cowork.role['name'] == '学习助手'
            assert [row['id'] for row in cowork.rows] == ['cowork-type:study', identifier, other]
            assert cowork.role['subagents'] == cowork.roleDetails(identifier)['subagents']
            click('toggleCoworkType_study')
            assert [row['id'] for row in cowork.rows] == ['cowork-type:study']
            click('toggleCoworkType_study')
            current = backend._view
            backend.setDraft('Keep this draft')
            context(identifier, 'coworkContextNewSession')
            assert backend._view is current
            assert find('coworkSessionTitle').property('text') == '新会话'
            assert find('coworkSessionWorkspace').property('text') == str(workspace)
            click('coworkSessionCancel')
            assert backend._view is current and current.draft == 'Keep this draft'
            context(identifier, 'coworkContextNewSession')
            choose_folder(second)
            find('coworkSessionTitle').setProperty('text', '资料复核')
            click('coworkSessionConfirm')
            assert backend._view is not current and cowork.activeRole == identifier
            assert backend._view.workspace == str(second) and cowork.role['workspace'] == str(workspace)
            assert backend.sessionTitle == '资料复核'
            backend._view.id = 'preview-task'
            backend._index_record(backend._view)
            cowork.refresh_rows()
            assert [row['displayTitle'] for row in cowork.rows if row['kind'] == 'session'] == ['folder-b @ 资料复核']
            assert not any(row['id'] == identifier for row in cowork.rows)
            context('preview-task', 'coworkContextClone')
            assert find('coworkInstanceTitle').property('text') == '学习助手 副本'
            assert find('coworkInstanceWorkspace').property('text') == str(workspace)
            click('coworkInstanceConfirm')
            clone = cowork.activeRole
            assert clone not in (identifier, other)
            assert [row['kind'] for row in cowork.rows if row.get('instanceId') == clone] == ['coworkDraft']
            assert cowork.role['subagents'] == cowork.roleDetails(identifier)['subagents']
            context(clone, 'coworkContextRename')
            find('renameInput').setProperty('text', '读书笔记')
            click('confirmRenameButton')
            assert cowork.roleName == '读书笔记'
            context(clone, 'coworkContextFolder')
            choose_folder(third)
            click('coworkInstanceConfirm')
            assert backend._view.workspace == str(third)
            assert cowork.profiles[clone]['workspace'] == str(third)
            assert cowork.profiles[identifier]['workspace'] == str(workspace)
            assert [row['displayTitle'] for row in cowork.rows if row['kind'] == 'session'] == ['folder-b @ 资料复核']

            source = third / 'source.txt'
            source.write_text('keep')
            history = cowork.session_directory(clone) / 'archived.jsonl'
            history.parent.mkdir(parents=True)
            chat_id = str(uuid.uuid4())
            history.write_text(json.dumps({'type': 'session', 'id': chat_id, 'cwd': str(third)}) + '\n')
            backend._sessions.insert(0, {'id': chat_id, 'cowork': clone, 'workspace': str(third),
                                         'title': 'Archived test fixture', 'file': str(history)})
            backend.store.data['sessionMeta'][chat_id] = {'archived': True}
            context(clone, 'coworkContextDelete')
            click('confirmDeleteProjectButton')
            wait(lambda: clone not in cowork.profiles and not backend.sessionFiles.busy, 'delete instance')
            assert not history.exists() and source.read_text() == 'keep'
            assert any(row['id'] == 'cowork-type:study' for row in cowork.rows)

            click('newChatButton')
            click('coworkHomeNewType')
            find('coworkNameField').setProperty('text', '资料归纳')
            click('coworkSaveRole')
            assert not cowork.activeRole
            assert not find('coworkInstanceTitle') or not find('coworkInstanceTitle').isVisible()
            assert not any(row['title'] == '资料归纳' for row in cowork.rows)
            custom_type = next(row['id'] for row in cowork.templates if row['label'] == '资料归纳')
            wait(lambda: find('coworkHome') and find('coworkHome').isVisible(), 'return to cowork overview')
            assert find('coworkInstanceCard_' + identifier).isVisible()
            scroller = find('coworkHomeScroll').property('contentItem')
            scroller.setProperty('contentY', scroller.property('contentHeight') - scroller.height())
            click('coworkCard_' + custom_type)
            assert find('coworkInstanceTitle').property('text') == '资料归纳'
            click('coworkInstanceCancel')
            scroller.setProperty('contentY', 0)
            click('coworkInstanceCard_' + identifier)
            wait(lambda: cowork.activeRole == identifier, 'open instance from overview')
            click('openCoworkButton')
            assert backend._view is ordinary
            cowork.showOverview()
            assert 'general' not in {row['id'] for row in cowork.catalog}
            cowork._read_instance({'id': 'general', 'typeId': 'general', 'name': '通用办公', 'workspace': str(workspace)})
            assert cowork.profiles['general']['typeId'] == 'office'
            with patch('app.cowork_documents.shared_app_directory', return_value=base / 'shared'), \
                    patch.object(backend, '_send', return_value=True) as send:
                click('coworkCardEdit_office')
                click('coworkToolsTab')
                find('coworkCapabilityFilter_tools').setProperty('text', 'grep')
                wait(lambda: find('coworkOption_grep') and find('coworkOption_grep').property('checked'), 'inherited tool enabled')
                click('coworkOption_grep')
                assert not find('coworkOption_grep').property('checked')
                click('coworkSkillsTab')
                for skill in ('office-artifacts', 'frontend-slides'):
                    check_skill_delete(skill, skill)
                    wait(lambda: find('coworkOption_' + skill) and find('coworkOption_' + skill).property('checked'), skill)
                click('coworkSaveRole')
                assert cowork.typeDetails('office')['disabledInheritedTools'] == ['grep']
                click('coworkCardEdit_papers')
                click('coworkSkillsTab')
                check_skill_delete('haidass-pdf-translate', 'haidass-pdf-translate')
                wait(lambda: find('coworkOption_haidass-pdf-translate') and find('coworkOption_haidass-pdf-translate').property('checked'), 'HAIDASS listed before install')
                assert any('首次翻译时安装' in row['source'] for row in cowork.skillOptions if row['id'] == 'haidass-pdf-translate')
                click('coworkSaveRole')
                assert not cowork.saveInstance('', 'office', '验收文档', str(workspace))
                wait(lambda: find('studyBuddyWidget') and find('studyBuddyWidget').isVisible(), 'shared office sidebar')
                for kind in ('word', 'excel', 'powerpoint', 'html'):
                    assert find('studyGenerate_' + kind).isVisible()
                assert not find('studyGenerate_translate')
                click('studyGenerate_html')
                find('studySetupTopic').setProperty('text', '项目状态展示')
                click('studyConfirmGeneration')
                prompt = send.call_args.args[0]
                data = json.loads(prompt.split('Task details: ', 1)[1])
                output = Path(data['outputPath'])
                assert 'frontend-slides' in prompt and 'ship with Umeko' in prompt and output.name == 'index.html'
                assert 'with its own navigation' in prompt
                assert output.parent.suffix == '.umeko-slides' and output.parent.parent == Path(cowork.study.workspacePath) / 'output'
                output.write_text('<!doctype html><html><title>项目状态</title></html>', encoding='utf-8')
                cowork.study._on_agent_event(backend._view, {'type': 'done', 'action': 'prompt'})
                wait(lambda: any(row['path'] == str(output) for row in cowork.study.artifacts), 'HTML listed in outputs')
                assert not cowork.saveInstance('', 'papers', '论文一', str(workspace))
                wait(lambda: find('studyGenerate_translate') and find('studyGenerate_translate').isVisible(), 'shared paper sidebar')
                assert not find('studyGenerate_html')
                legacy = translation_paths(base / 'shared' / 'pdf-translate' / 'v0.1.0')
                for key in ('engine', 'model', 'skill'):
                    legacy[key].parent.mkdir(parents=True, exist_ok=True)
                    legacy[key].write_text('previous installation', encoding='utf-8')
                assert not cowork.study.translationReady
                assert str(legacy['skill']) not in cowork.skill_paths(backend._view)
                click('studyGenerate_translate')
                click('studyConfirmGeneration')
                prompt = send.call_args.args[0]
                assert 'localCapabilities.download' in prompt and '"id":"pdf-translate"' in prompt
                assert 'jobs.get' in prompt and 'localCapabilities.get' in prompt
                for key, target in translation_paths().items():
                    if key != 'root':
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_text('installed fixture', encoding='utf-8')
                cowork.study._on_agent_event(backend._view, {'type': 'done', 'action': 'prompt'})
                assert not cowork.saveInstance('', 'papers', '论文二', str(second))
                assert cowork.study.translationReady
                assert str(translation_paths()['skill']) in cowork.skill_paths(backend._view)
                pdf = second / 'paper.pdf'
                pdf.write_bytes(b'%PDF-1.4\n')
                cowork.set_skill_enabled(backend._view, 'haidass-pdf-translate', False)
                assert str(translation_paths()['skill']) not in cowork.skill_paths(backend._view)
                assert not cowork.study.generate('translate', {'attachmentUrls': [pdf.as_uri()]})
                cowork.set_skill_enabled(backend._view, 'haidass-pdf-translate', True)
                assert cowork.study.generate('translate', {'attachmentUrls': [pdf.as_uri()]})
                prompt = send.call_args.args[0]
                assert 'pdf-translate-v0.1.1' not in prompt and str(legacy['root']) not in prompt
                assert legacy['engine'].read_text(encoding='utf-8') == 'previous installation'
                assert '-zh-mono.pdf' in prompt and '-zh-dual.pdf' in prompt and '{vN}' in prompt
                assert 'first use read on' in prompt and json.dumps(str(translation_paths()['skill']), ensure_ascii=False) in prompt
            assert not [warning for warning in notices if 'CoworkEditor.qml' in warning or 'CoworkSessionDialog.qml' in warning or 'CoworkOverview.qml' in warning], notices[-15:]
            print('COWORK_CREATION_UI_OK: flat categories, shared subagent preferences, instance actions and configured conversations')
        finally:
            window.hide()
            app.quit()
            backend.close()


if __name__ == '__main__':
    test()
