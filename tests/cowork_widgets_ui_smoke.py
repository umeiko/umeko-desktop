"""Verify Cowork role resources through the same Widgets and Pi used by chats."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.update(QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software')

import shiboken6
from PySide6.QtCore import QUrl
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from app.cowork_catalog import COWORK_TOOLS
from app.pi_management import resource_command
from app.storage import Store
from main import create_application


def test():
    with tempfile.TemporaryDirectory(prefix='umeko-cowork-widgets-') as temporary:
        base = Path(temporary).resolve()
        workspace = base / 'workspace'
        agent = base / 'agent'
        standard = agent / 'skills' / 'standard-guide'
        standard.mkdir(parents=True)
        workspace.mkdir()
        (standard / 'SKILL.md').write_text('---\nname: standard-guide\ndescription: Ordinary fixture.\n---\nNormal only.\n')
        source = base / 'private-guide'
        source.mkdir()
        (source / 'SKILL.md').write_text('---\nname: private-guide\ndescription: Cowork fixture.\n---\nCowork only.\n')
        os.environ.update(UMEKO_DATA_DIR=str(base / 'profile'), PI_CODING_AGENT_DIR=str(agent), UMEKO_LANGUAGE='zh')
        previous = workspace / '.pi/skills/legacy-guide/SKILL.md'
        previous.parent.mkdir(parents=True)
        previous.write_text('---\nname: legacy-guide\ndescription: Earlier preview fixture.\n---\nLegacy skill.\n')
        registry = base / 'profile/cowork/roles.json'
        registry.parent.mkdir(parents=True)
        dormant = registry.parent / 'type-skills/study/dormant-guide/SKILL.md'
        dormant.parent.mkdir(parents=True)
        dormant.write_text('---\nname: dormant-guide\ndescription: Previously uploaded but unchecked.\n---\nSaved.\n')
        registry.write_text(json.dumps({'roles': [{
            'id': 'papers', 'name': 'Paper translator', 'description': '', 'workspace': str(workspace),
            'context': 'files', 'prompt': 'Translate papers.', 'tools': ['read'], 'skills': [str(previous), 'pdf'],
        }]}))
        store = Store()
        store.data['workspace'] = str(workspace)
        store.data['agent']['agentDir'] = str(agent)
        store.save()

        with patch('app.cowork_study.shared_app_directory', return_value=base / 'shared'):
            app, engine, backend = create_application()
        window = engine.rootObjects()[0]
        window.resize(1320, 860)
        if sys.platform == 'darwin':
            # PyInstaller exposes runtime under Contents/Frameworks while
            # Node resolves the entry modules into Contents/Resources.
            bundled = base / 'Frameworks'
            bundled.mkdir()
            (bundled / 'runtime').symlink_to(backend._release.parent.parent, target_is_directory=True)
            backend._release = bundled / 'runtime/releases' / backend._release.name
        manager = backend.desktopPlugins
        cowork = backend.cowork
        replies = {}
        manager.hostResponse.connect(lambda _, identifier, response: replies.__setitem__(identifier, response))

        def find(name):
            pending = [window.contentItem()]
            while pending:
                item = pending.pop()
                if item.objectName() == name:
                    return item
                pending.extend(item.childItems())

        def wait(condition, message, timeout=18):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                QTest.qWait(30)
                if condition():
                    return
            raise AssertionError((message, [(v.get('operation'), v.get('error')) for v in list(replies.values())[-12:]]))

        def prop(name, key):
            value = find(name).property(key)
            return value.toVariant() if hasattr(value, 'toVariant') else value

        def open_widget(identifier, object_name, data):
            assert manager.openPage(identifier)
            wait(lambda: find(object_name) and not prop(object_name, 'working') and prop(object_name, data), identifier)
            assert not prop(object_name, 'notice'), prop(object_name, 'notice')

        def request(operation, args):
            identifier = manager.requestHost(operation, json.dumps(args))
            assert identifier
            wait(lambda: identifier in replies, operation)
            assert replies[identifier]['ok'], replies[identifier]
            return replies[identifier]

        skills_widget = 'skillManagerWidget'
        tools_widget = 'piManagerWidget'
        try:
            QTest.qWait(450)
            assert backend.desktopSettings['coworkEnabled']
            assert find('openCoworkButton').isVisible()
            migrated = base / 'profile/cowork/skill-library/migrated/papers/legacy-guide/SKILL.md'
            wait(lambda: str(migrated) in cowork.roleDetails('papers')['skills'], 'Legacy role Skill migration')
            assert previous.read_bytes() == migrated.read_bytes()
            assert (registry.parent / 'skill-library/migrated/study/dormant-guide/SKILL.md').read_bytes() == dormant.read_bytes()
            assert 'pdf-paper-reading' in cowork.roleDetails('papers')['skills']
            assert not cowork.saveInstance('', 'study', 'Study Buddy', str(workspace))

            # Both widgets work before a provider or model has been selected.
            open_widget('pi-manager', tools_widget, 'rows')
            assert prop(tools_widget, 'readOnly')
            assert not find('piCapabilityPresets').isVisible()
            for group in prop(tools_widget, 'rows'):
                result = request('pi.tools', {'id': group['id']})['result']
                assert all(not item['editable'] for item in result['tools'])
                assert group['enabledToolCount'] == sum(item['visible'] for item in result['tools'])
            tools = backend.piManagement.capability_extensions()
            selected = {tool['name'] for group in tools for tool in group['tools'] if tool['visible']}
            assert selected == set(cowork.role['tools']) | {'subagent', 'get_subagent_result', 'steer_subagent'}

            open_widget('skill-manager', skills_widget, 'skills')
            visible = {row['name']: row for row in prop(skills_widget, 'skills')}
            assert visible['evidence-citations']['enabled']
            assert 'standard-guide' not in visible
            assert set(prop(skills_widget, 'roots')) == {'builtin', 'bundled', 'project', 'study-shared'}
            assert visible['frontend-slides']['enabled']
            bundled = {row['name'] for row in json.loads((ROOT / 'bundled-skills/sources.json').read_text())}
            assert bundled <= visible.keys()
            citation = visible['evidence-citations']
            request('skills.attach', {'id': citation['id'], 'enabled': False})
            wait(lambda: 'evidence-citations' not in cowork.role['skills'], 'Skill toggle did not update role')
            wait(lambda: not prop(skills_widget, 'working') and not any(
                row['enabled'] for row in prop(skills_widget, 'skills') if row['name'] == 'evidence-citations'),
                'Widget did not refresh role selection')

            cowork.importSkill('study', '', str(source))
            wait(lambda: not cowork.importingSkill, 'Skill import', timeout=65)
            assert not cowork.resourceError, cowork.resourceError
            copied = base / 'profile/cowork/skill-library/private-guide/SKILL.md'
            assert copied.is_file()
            assert not (workspace / '.pi/skills/private-guide').exists()
            defaults = cowork.typeDetails('study')
            assert 'umeko_desktop' in defaults['tools']
            values = {**defaults, 'skills': [str(copied)],
                      'tools': [name for name in defaults['tools'] if name != 'umeko_desktop']}
            assert cowork.saveType(json.dumps(values)) == 'study'
            wait(lambda: any(row['name'] == 'private-guide' and row['enabled']
                            for row in prop(skills_widget, 'skills')), 'Widget did not reflect editor changes')
            assert cowork.skill_paths(backend._view) == [str(copied)]
            assert any(row['id'] == 'bundled:pdf' for row in cowork.skillOptions)

            backend.store.data['providers'] = [{
                'id': 'fixture', 'name': 'Fixture', 'api': 'openai', 'baseUrl': 'http://127.0.0.1:1/v1',
                'key': 'fixture', 'models': [{'upstream': 'fixture', 'alias': 'fixture'}],
            }]
            record = backend._view
            record.provider = record.model = 'fixture'
            assert backend._command_pi('inspect', record)
            wait(lambda: not record.busy and record.resources.get('allTools'), 'Pi resource inventory')
            assert {skill['name'] for skill in record.resources['skills']} == {'private-guide'}
            # Text-only Study Buddy offers auxiliary vision setup before a model
            # is configured. Local computer control stays outside Cowork.
            unavailable = {'image_gen', 'voice_gen', 'video_gen'}
            active = set(record.resources['tools'])
            assert {'subagent', 'get_subagent_result', 'steer_subagent', 'scheduled_task'} <= active
            assert 'analyze_image' in active and 'computer_use' not in active
            assert active - {'powershell'} == (
                set(cowork.role['tools']) | {'subagent', 'get_subagent_result', 'steer_subagent'}
            ) - unavailable - {'powershell'}
            assert {tool['name'] for group in backend.piManagement.capability_extensions()
                    for tool in group['tools'] if tool['visible']} == set(record.resources['tools'])

            def desktop_request():
                with patch.object(backend, '_write_pi') as write:
                    backend._handle_pi_event(record, {'type': 'umeko_request', 'id': 'test', 'operation': 'models.list'})
                    return write.call_args.args[0]['result']

            assert 'umeko_desktop' not in record.resources['tools']
            assert not desktop_request()['ok']
            timer = []
            assert manager.widget_tools.call(record, {'name': 'scheduled_task', 'arguments': {
                'action': 'create', 'name': 'Cowork timer', 'message': 'Review the notes.', 'enabled': False,
                'schedule': {'frequency': 'once', 'delay_value': 5, 'delay_unit': 'minutes'},
            }}, timer.append) is None
            wait(lambda: timer, 'Cowork timer result')
            assert timer[0]['ok'], timer[0]
            study = cowork.typeDetails('study')
            enabled = {**study, 'tools': [*study['tools'], 'umeko_desktop']}
            assert cowork.saveType(json.dumps(enabled)) == 'study'
            assert backend._command_pi('inspect', record)
            wait(lambda: not record.busy and 'umeko_desktop' in record.resources['tools'], 'Granted desktop tool')
            assert desktop_request()['ok']
            generated = workspace / 'created-guide'
            generated.mkdir()
            (generated / 'SKILL.md').write_text('---\nname: created-guide\ndescription: Generated guide.\n---\nUse this guide.\n')
            replies_from_agent = []
            assert cowork.import_agent_skill(record, {'source': 'created-guide'}, replies_from_agent.append) is None
            wait(lambda: replies_from_agent, 'Import a Skill created within Cowork')
            installed = str(cowork.root / 'skill-library/created-guide/SKILL.md')
            assert replies_from_agent[0]['ok'] and replies_from_agent[0]['enabled'] == [installed], replies_from_agent
            assert next(row for row in cowork.skillOptions if row['id'] == installed)['sourceGroup'] == 'custom'
            study = {**study, 'skills': [*study['skills'], installed]}

            extension = agent / 'extensions' / 'creator-check.ts'
            extension.parent.mkdir(exist_ok=True)
            extension.write_text('''export default function(pi) {
              pi.registerTool({name: "creator_check", label: "Creator check", description: "A locally installed fixture",
                parameters: {type: "object", properties: {}},
                execute: async () => ({content: [{type: "text", text: "Creator fixture ran"}]})});
            }''', encoding='utf-8')
            cowork.selectMcpScope('study')
            cowork.refreshTools(str(workspace))
            wait(lambda: any(row['id'] == 'creator_check' for row in cowork.toolOptions), 'Discover an installed tool')
            for options in (cowork.toolOptions, cowork.subagentToolOptions):
                assert next(row for row in options if row['id'] == 'creator_check')['sourceGroup'] == 'custom'
            children = [{**child, 'tools': [*child['tools'], 'creator_check']} for child in study['subagents']]
            study = {**study, 'tools': [*study['tools'], 'creator_check'], 'subagents': children}
            queued = backend._umeko_control._queue('models.list', {}, record)
            assert cowork.saveType(json.dumps(study)) == 'study'
            backend._umeko_control._drain()
            assert backend._umeko_control.jobs[queued['jobId']]['status'] == 'failed'
            assert not desktop_request()['ok']
            assert backend._command_pi('inspect', record)
            wait(lambda: not record.busy and 'umeko_desktop' not in record.resources['tools'], 'Revoked desktop tool')
            assert 'creator_check' in record.resources['tools'], record.resources['tools']
            assert all(child['toolOwners']['creator_check'] == str(extension) for child in cowork.typeDetails('study')['subagents'])

            library = next(row for row in cowork.skillOptions if row['id'] == str(copied))
            assert library['sourceGroup'] == 'custom' and library['removable']
            office = cowork.typeDetails('office')
            office['skills'] = office['skills'] + [str(copied)]
            assert cowork.saveType(json.dumps(office)) == 'office'
            cowork.deleteSkill('study', str(copied))
            wait(lambda: not cowork.importingSkill, 'Delete shared library Skill')
            assert not cowork.resourceError and not copied.exists()
            assert source.joinpath('SKILL.md').is_file()
            assert str(copied) not in cowork.typeDetails('study')['skills'] + cowork.typeDetails('office')['skills']
            assert not cowork.saveInstance('', 'office', 'Office', str(workspace))
            open_widget('skill-manager', skills_widget, 'skills')
            assert 'private-guide' not in {row['name'] for row in prop(skills_widget, 'skills')}
            assert {row['name'] for row in prop(skills_widget, 'skills') if row['enabled']} == {
                'office-artifacts', 'frontend-slides', 'skill-creator'}

            assert not cowork.saveInstance('', 'ocr', 'Quick OCR', str(workspace))
            open_widget('skill-manager', skills_widget, 'skills')
            ocr_skills = {'local-image-ocr', 'complex-document-ocr', 'skill-creator'}
            assert {row['name'] for row in prop(skills_widget, 'skills') if row['enabled']} == ocr_skills
            record = backend._view
            record.provider = record.model = 'fixture'
            assert backend._command_pi('inspect', record)
            wait(lambda: not record.busy and record.resources.get('allTools'), 'Quick OCR Pi resources')
            assert {skill['name'] for skill in record.resources['skills']} == ocr_skills
            shell = 'powershell' if sys.platform == 'win32' else 'bash'
            assert {'read', shell} <= set(record.resources['tools'])
            assert 'ocr_image' in record.resources['tools']
            assert 'analyze_image' not in record.resources['tools']

            image = workspace / 'sample text.png'
            fixture = QImage(24, 24, QImage.Format_RGB32)
            fixture.fill(0xffffffff)
            assert fixture.save(str(image))
            attachment = json.dumps([QUrl.fromLocalFile(str(image)).toString()])
            assert backend.addAttachments(attachment)
            assert record.attachments[0]['kind'] == 'image' and 'data' not in record.attachments[0]
            with patch.object(backend, '_command_pi', return_value=True) as command:
                assert backend._send('Read this screenshot.')
                assert command.call_args.kwargs['images'] == []
                assert command.call_args.kwargs['ocrFiles'] == [str(image)]
                assert str(image) in command.call_args.kwargs['text']

            # An inherited role can opt in to a Cowork tool while disabling
            # a Coding tool. Verify the actual Pi inventory, not just the form.
            office = cowork.typeDetails('office')
            office['tools'].append('read_pdf_text')
            office['disabledInheritedTools'] = ['grep']
            assert cowork.saveType(json.dumps(office)) == 'office'
            custom = cowork.saveType(json.dumps(cowork.typeDetails('')))
            assert custom.startswith('custom-')
            for role_id in ('office', 'papers', 'ocr', 'knowledge', 'media', 'data', custom):
                name = 'Test ' + role_id
                assert not (problem := cowork.saveInstance('', role_id, name, str(workspace))), (role_id, problem)
                current = backend._view
                current.provider = current.model = 'fixture'
                assert backend._command_pi('inspect', current), role_id
                wait(lambda: not current.busy and current.resources.get('allTools'), 'Inspect ' + role_id)
                active = set(current.resources['tools'])
                assert active & COWORK_TOOLS == set(cowork.typeDetails(role_id)['tools']) & COWORK_TOOLS, (role_id, active)
                if role_id == 'data':
                    assert {'standard-guide', 'office-artifacts'} <= {row['name'] for row in current.resources['skills']}
                    assert {'edit', 'grep', 'find', 'ls', 'codemode'} <= active
                if role_id == 'office':
                    assert 'read_pdf_text' in active and 'grep' not in active
                assert {'scheduled_task', 'subagent', 'get_subagent_result', 'steer_subagent', 'submit_to_chatbox',
                        'read', 'write', 'umeko_desktop'} <= set(current.resources['tools']), (role_id, current.resources['tools'])
            disabled = cowork.typeDetails(custom)
            disabled['tools'].remove('scheduled_task')
            assert cowork.saveType(json.dumps(disabled)) == custom
            assert not manager.widget_tools.call(backend._view, {'name': 'scheduled_task', 'arguments': {'action': 'list'}},
                                                 lambda _: None)['ok']

            cowork.leave()
            open_widget('skill-manager', skills_widget, 'skills')
            names = {row['name'] for row in prop(skills_widget, 'skills')}
            assert 'standard-guide' in names and 'private-guide' not in names
            assert not names.intersection({'evidence-citations', 'office-artifacts', 'pdf-paper-reading',
                                           'document-to-action-items', 'local-image-ocr', 'complex-document-ocr'})
            assert backend.addAttachments(attachment)
            assert backend._view.attachments[0]['data']
            assert not (workspace / '.umeko/quick-ocr').exists()
            assert resource_command(backend._release, workspace, agent, {}, action='scan')
            print('COWORK_WIDGETS_UI_OK: offline tool inventory, role Skill toggle/import, editor sync and ordinary-chat isolation')
        finally:
            window.hide()
            app.quit()
            backend.close()
            # Destroy the QML bindings while their context objects are still alive.
            shiboken6.delete(engine)


if __name__ == '__main__':
    test()
