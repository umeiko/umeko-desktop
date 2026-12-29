"""Cowork capability provenance, role boundaries and persisted selections."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication

from app.controller import Controller
from app.cowork_catalog import COWORK_TOOLS, DELEGATION_TOOLS, FRONTEND_SLIDES_TOOLS, STUDY_ONLY_TOOLS
from app.cowork_documents import TRANSLATOR_NAME
from app.storage import Store

ROOT = Path(__file__).resolve().parents[1]


class CoworkCapabilitiesTests(unittest.TestCase):
    def setUp(self):
        self.application = QCoreApplication.instance() or QCoreApplication([])
        directory = tempfile.TemporaryDirectory(prefix='umeko-cowork-capabilities-')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        agent = self.root / 'agent'
        environment = patch.dict(os.environ, {'UMEKO_DATA_DIR': str(self.root), 'PI_CODING_AGENT_DIR': str(agent),
                                               'PI_OFFLINE': '1', 'UMEKO_LANGUAGE': 'zh'})
        environment.start()
        self.addCleanup(environment.stop)
        store = Store()
        store.data['agent']['agentDir'] = str(agent)
        store.data['desktop']['coworkEnabled'] = True
        store.data['ui']['language'] = 'zh'
        store.save()
        self.backend = Controller(ROOT)
        self.addCleanup(self.backend.close)
        self.cowork = self.backend.cowork

    def config(self, role):
        record = self.backend._view
        record.cowork = role
        record.workspace = str(self.root)
        self.cowork.profiles[role] = self.cowork._instance(role, role, (role, role), record.workspace)
        try:
            return self.cowork.runtime_config(record, self.backend.store.data['agent'])
        finally:
            record.cowork = ''

    def test_offscreen_reply_keeps_unchanged_lists_and_indexed_prefix(self):
        # The pane needs QApplication, while this suite already owns a QCoreApplication.
        subprocess.run([sys.executable, 'tests/cowork_turn_end.py', '--check'], cwd=ROOT,
                       check=True, timeout=60, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

    def test_turn_refresh_preserves_files_feeds_and_completion(self):
        from PIL import Image
        from app.cowork_briefing import save_briefing_schedule
        from tests.test_session_files import wait

        backend, study = self.backend, self.cowork.study
        record = backend._view
        record.cowork = 'briefing'
        record.workspace, record.id = str(self.root), 'reports'
        self.cowork.profiles['briefing'] = self.cowork._instance(
            'briefing', 'briefing', ('Reports', 'Reports'), record.workspace)
        backend._index_record(record)
        workspace = Path(study.workspacePath)
        save_briefing_schedule(workspace, ROOT, {'initialized': True, 'enabled': False})
        study._on_instance()
        wait(lambda: not study.images._jobs)
        changes, feeds, busy = [], [], []
        study.changed.connect(lambda: changes.append(True))
        study.briefingChanged.connect(lambda: feeds.append(study.briefingSchedule['local_time']))
        study.refreshingChanged.connect(lambda: busy.append(study.refreshing))

        def finish():
            record.action, record.phase, record.ready = 'prompt', 'running', True
            record.prompt_started = time.monotonic()
            with patch.object(backend.store, 'save', wraps=backend.store.save) as save, \
                    patch.object(self.cowork, 'refresh_rows', wraps=self.cowork.refresh_rows) as sidebar:
                backend._pool.event.emit(record, {'type': 'done', 'action': 'prompt'})
                save.assert_called_once()
                sidebar.assert_called_once()
            wait(lambda: not study._refreshes and not study.images._jobs)
            self.assertEqual(busy, ['reference', ''])
            busy.clear()

        with patch.object(study, '_save', wraps=study._save) as persist:
            finish()
            persist.assert_not_called()
        self.assertEqual((changes, feeds), ([], []))
        meta = Store().data['sessionMeta'][record.id]
        self.assertFalse(meta['unread'])
        self.assertEqual(meta['lastTurn']['state'], 'finished')
        self.assertEqual(self.cowork.recent[0]['lastRunAt'], meta['lastRunAt'])
        self.assertFalse(self.cowork.recent[0]['running'])

        save_briefing_schedule(workspace, ROOT, {'local_time': '11:35', 'next_label': 'Tomorrow'})
        finish()
        self.assertEqual(feeds, ['11:35'])
        self.assertEqual(changes, [])
        reference = workspace / 'reference' / 'input.csv'
        reference.write_text('a,b', encoding='utf-8')
        (workspace / 'output' / 'report.md').write_text('# Summary', encoding='utf-8')
        finish()
        self.assertEqual([row['name'] for row in study.sources], ['input.csv'])
        self.assertEqual([row['name'] for row in study.artifacts], ['report.md'])
        reference.unlink()
        finish()
        saved = json.loads((workspace / 'index.json').read_text(encoding='utf-8'))
        self.assertEqual(saved['sources'], [])
        self.assertEqual(saved['artifacts'][0]['path'], 'output/report.md')

        # A broken file directory must not hide an independent briefing edit.
        save_briefing_schedule(workspace, ROOT, {'local_time': '12:40'})
        reference.parent.rmdir()
        reference.parent.touch()
        Image.new('RGB', (140, 100), 'blue').save(workspace / 'output' / 'chart.png')
        finish()
        self.assertEqual(feeds[-1], '12:40')
        self.assertEqual(study.artifacts[0]['name'], 'report.md')
        self.assertEqual(study.images.images[0]['sources'], ['output/chart.png'])

    def test_background_cowork_exit_publishes_unread_without_start_time(self):
        from tests.test_session_files import wait

        backend = self.backend
        backend._view.cowork = 'office'
        backend._view.workspace = str(self.root)
        self.cowork.profiles['office'] = self.cowork._instance('office', 'office', ('Office', 'Office'), str(self.root))
        record = backend._new_view(str(self.root))
        record.id, record.cowork = 'background', 'office'
        record.phase, record.action = 'running', 'prompt'
        backend._pool.touch(record)
        backend._index_record(record)
        saved = []
        backend.taskFinished.connect(lambda *_: saved.append(Store().data['sessionMeta'][record.id]['unread']))
        with patch.object(self.cowork, 'refresh_rows', wraps=self.cowork.refresh_rows) as sidebar:
            backend._pool.event.emit(record, {'type': 'exit'})
            sidebar.assert_called_once()
        self.assertEqual(saved, [True])
        row = next(row for row in self.cowork.recent if row['id'] == record.id)
        self.assertTrue(row['unread'])
        self.assertFalse(row['running'])
        study = self.cowork.study
        wait(lambda: not study._refreshes and not study.images._jobs)

    def test_file_sidebars_keep_their_own_output_without_study_privileges(self):
        folders = set()
        custom = self.cowork.saveType(json.dumps(self.cowork.typeDetails('')))
        self.assertTrue(custom)
        for role in ('ocr', 'knowledge', 'media', 'briefing', custom):
            config = self.config(role)
            runtime = config['cowork']
            folder = self.root / runtime['artifactFolder']
            self.assertTrue(folder.name and folder.parent == self.root and folder not in folders)
            folders.add(folder)
            self.assertTrue((folder / 'reference').is_dir() and (folder / 'output').is_dir())
            self.assertIn(json.dumps(str(folder / 'output'), ensure_ascii=False), config['agent']['instructions'])
            self.assertFalse(runtime['studyScope'] or runtime['studyReferenceDir'] or runtime['fullTools'])
            self.assertFalse(set(runtime['allowedTools']) & STUDY_ONLY_TOOLS)
        self.assertIn('studyFolder', self.cowork.profiles[custom])

    def test_data_analysis_inherits_main_tools_and_keeps_user_preferences(self):
        config = self.config('data')
        self.assertTrue(config['cowork']['fullTools'])
        self.assertTrue(config['cowork']['dataAnalysis'])
        self.assertNotIn('systemPromptEnabled', config)
        self.assertNotIn('widgetPrompts', config)
        self.assertFalse(config['cowork']['studyScope'])
        self.assertFalse(self.config('office')['cowork']['dataAnalysis'])
        self.assertFalse(self.config('ocr')['cowork']['fullTools'])
        role = self.cowork.typeDetails('data')
        role['disabledInheritedTools'] = ['grep']
        self.assertEqual(self.cowork.saveType(json.dumps(role)), 'data')
        self.assertIn('grep', self.cowork.typeDetails('data')['disabledInheritedTools'])

    def test_starters_cover_all_roles_and_can_be_customized_or_reset(self):
        cowork = self.cowork
        self.assertEqual(cowork.starters, [])
        for key in cowork.defaults:
            self.assertFalse(cowork.saveInstance('', key, key, str(self.root)))
            self.assertTrue(1 <= len(cowork.starters) <= 3, key)
            self.assertEqual(cowork.starters, cowork.roleDetails(cowork.activeRole)['starters'])
        role = cowork.typeDetails('data')
        defaults = cowork._starters(role)
        for invalid in ('not a list', [''], ['a\nb'], ['a'] * 4, ['a' * 201]):
            self.assertFalse(cowork.saveType(json.dumps({**role, 'starterPrompts': invalid})))
        for key in ('data', ''):
            questions = ['  Check the source  ', 'Check the source', 'Show trends']
            identifier = cowork.saveType(json.dumps({**cowork.typeDetails(key), 'starterPrompts': questions}))
            self.assertTrue(identifier)
            cowork._load()
            self.assertEqual(cowork.typeDetails(identifier)['starterPrompts'], ['Check the source', 'Show trends'])
            self.assertFalse(cowork.saveInstance('', identifier, 'test', str(self.root)))
            self.assertEqual(cowork.starters, ['Check the source', 'Show trends'])
            self.assertTrue(cowork.saveType(json.dumps({**cowork.typeDetails(identifier), 'starterPrompts': []})))
            if key:
                self.assertEqual(cowork.starters, defaults)
            else:
                self.assertTrue(cowork.starters)
                self.assertTrue(cowork.setBuilderMode(True))
                self.assertEqual(cowork.starters, [])

    def test_custom_builder_permissions_atomic_updates_and_persistence(self):
        cowork, b = self.cowork, self.backend

        def call(operation, **args):
            return b._umeko_control.execute({'operation': 'cowork.' + operation, 'arguments': args}, b._view)

        role = call('create', config={'name': 'Review', 'description': 'Technical review'})['id']
        other = call('create', config={'name': 'Other'})['id']
        self.assertFalse(call('update', id='study', config={'name': 'Override'})['ok'])
        self.assertTrue(cowork.deleteType('study'))
        self.assertIn('study', cowork.categories)
        self.assertTrue(call('update', id=role, config={'widget': {'sourcesTitle': 'Sources'}})['ok'])
        self.assertFalse(cowork.saveInstance('', role, 'first', str(self.root)))
        first = b._view.cowork
        usage = b._view
        self.assertFalse(call('update', id=role, config={'prompt': 'No'})['ok'])
        self.assertTrue(cowork.setBuilderMode(True))
        self.assertNotEqual(b._view.id, usage.id)
        self.assertNotEqual(b._view.file, usage.file)
        self.assertNotEqual(b._view.workspace, usage.workspace)
        self.assertFalse(usage.cowork_builder)
        self.assertEqual([row['id'] for row in call('list')['types']], [role])
        self.assertFalse(call('get', id=other)['ok'])
        self.assertFalse(call('create', config={'name': 'No'})['ok'])
        self.assertTrue(call('update', id=role, config={'tools': ['read']})['ok'])
        self.assertTrue(cowork.allows_desktop_control(b._view))
        self.assertNotIn('cowork', cowork.runtime_config(b._view, b.store.data['agent']))
        self.assertFalse(call('update', id=other, config={'name': 'No'})['ok'])
        self.assertTrue(call('actions.upsert', id=role, config={'id': 'collect', 'label': '查找数据'})['ok'])
        self.assertTrue(call('actions.remove', id=role, actionId='report')['ok'])
        original = call('get', id=role)['config']
        widget = original['widget']
        self.assertEqual(widget['sourcesTitle'], 'Sources')
        self.assertEqual([row['label'] for row in widget['actions']], ['查找数据'])
        self.assertTrue(widget['actions'][0]['fields'][0]['required'])
        for invalid in ({'id': '../bad'}, {'output': '../file'}, {'icon': '/bad'}, {'qml': 'no'},
                        {'fields': [{'type': 'select', 'id': 'ok', 'label': 'empty', 'options': []}]},
                        {'fields': [{'id': 'same', 'label': 'A'}, {'id': 'same', 'label': 'B'}]}):
            result = call('actions.upsert', id=role, config={'id': 'collect', **invalid})
            self.assertFalse(result['ok'], invalid)
            self.assertEqual(call('get', id=role)['config'], original)
        record = b._view
        self.assertFalse(cowork.saveInstance('', role, 'second', str(self.root)))
        second = b._view
        self.assertFalse(cowork.builderMode)
        self.assertFalse(cowork.allows_desktop_control(b._view))
        self.assertEqual(cowork.runtime_config(b._view, b.store.data['agent'])['cowork']['allowedTools'], ['read'])
        self.assertTrue(cowork.setBuilderMode(True))
        self.assertIs(record, b._view)
        self.assertTrue(cowork.allows_desktop_control(b._view))
        self.assertTrue(cowork.setBuilderMode(False))
        self.assertIs(second, b._view)
        self.assertNotEqual(first, b._view.cowork)
        self.assertNotEqual(cowork.profiles[first]['studyFolder'], cowork.profiles[b._view.cowork]['studyFolder'])
        self.assertEqual(cowork.study.workspaceRole['widget']['actions'][0]['label'], '查找数据')
        self.assertIn('builder mode is ON', cowork.runtime_config(record, b.store.data['agent'])['agent']['instructions'])
        self.assertNotIn('builder mode is ON', cowork.runtime_config(usage, b.store.data['agent'])['agent']['instructions'])
        self.assertTrue(cowork.allows_desktop_control(record))
        self.assertFalse(cowork.allows_desktop_control(usage))
        details = cowork.typeDetails(role)
        details.pop('widget')
        self.assertEqual(cowork.saveType(json.dumps({**details, 'name': 'Renamed'})), role)
        saved = next(item for item in json.loads(cowork.registry.read_text(encoding='utf-8'))['types'] if item['id'] == role)
        self.assertEqual(cowork._read_category(saved)['widget'], widget)
        self.assertTrue(cowork.deleteType(role))
        self.assertIn(role, cowork.categories)
        with patch.object(cowork, '_save', side_effect=OSError):
            self.assertTrue(cowork.deleteType(other))
        self.assertIn(other, cowork.categories)
        self.assertFalse(cowork.deleteType(other))
        self.assertNotIn(other, cowork.categories)

    def test_sources_are_independent_of_recipe_and_active_session(self):
        cowork = self.cowork
        self.backend._view.resources = {'toolCatalog': [
            {'name': 'read', 'owner': '<inline:cowork-skills>'},
            {'name': 'web_tools_config', 'owner': '<inline:cowork-tools>'},
            {'name': 'web_search', 'owner': '<inline:cowork-tools>'},
            {'name': 'helper', 'owner': str(self.root / 'helper.mjs')},
            {'name': 'mcp__calendar__lookup', 'owner': 'mcp:calendar'},
            {'name': 'mcp__other__private', 'owner': 'cowork:mcp:other'},
            {'name': 'submit_to_chatgroup', 'owner': '<inline:session-group>'},
        ]}
        expected = {'web_search', 'web_fetch', 'read_pdf_text', 'ocr_image', 'ocr_pdf', 'web_download_pdf',
                    'study_images', 'study_install_skill', *FRONTEND_SLIDES_TOOLS}
        self.assertEqual(COWORK_TOOLS, expected)
        for role in (*cowork.defaults, cowork.newRoleId()):
            with self.subTest(role=role):
                cowork.selectMcpScope(role)
                options = {row['id']: row for row in cowork.toolOptions}
                self.assertEqual({key for key, row in options.items() if row['sourceGroup'] == 'builtin'}, expected)
                for key in ('read', 'web_tools_config', 'scheduled_task', 'analyze_image', *DELEGATION_TOOLS):
                    self.assertEqual(options[key]['sourceGroup'], 'public')
                for key in ('helper', 'mcp__calendar__lookup'):
                    self.assertEqual(options[key]['sourceGroup'], 'custom')
                self.assertNotIn('mcp__other__private', options)
                self.assertNotIn('submit_to_chatgroup', options)
                for key in STUDY_ONLY_TOOLS:
                    self.assertEqual(options[key]['roleRestricted'], role != 'study')
                    self.assertEqual(options[key]['valid'], role == 'study')
                selected = set(cowork.typeDetails(role)['tools']) & expected
                self.assertEqual(selected, expected - {'ocr_image'} if role == 'study' else
                                 {'read_pdf_text'} if role == 'knowledge' else {'ocr_image'} if role == 'ocr' else
                                 {'web_search', 'web_fetch'} if role == 'briefing' else set())
                children = {row['id']: row for row in cowork.subagentToolOptions}
                self.assertTrue(all(not children[key]['valid'] for key in FRONTEND_SLIDES_TOOLS))
                self.assertFalse(children.keys() & set(DELEGATION_TOOLS))

    def test_scoped_mcp_and_user_widget_are_custom(self):
        cowork = self.cowork
        plugins = self.backend.desktopPlugins
        widget = {'name': 'widget_note', 'scope': 'session', 'widget': 'notes'}
        shared = dict(widget, name='widget_shared_note', scope='global')
        cowork.selectMcpScope('study')
        cowork._mcp_catalog = {'mcp__notes__add': {'name': 'mcp__notes__add', 'owner': 'cowork:mcp:notes'}}
        with patch.dict(plugins.entries, {'notes': {'name': 'Notes', 'builtin': False}}), \
                patch.object(plugins.widget_tools, 'catalog', return_value=[widget, shared]):
            options = {row['id']: row for row in cowork.toolOptions}
            self.assertEqual(options['widget_note']['sourceGroup'], 'custom')
            self.assertEqual(options['widget_shared_note']['sourceGroup'], 'custom')
            self.assertEqual(options['mcp__notes__add']['sourceGroup'], 'custom')
            self.assertTrue(options['mcp__notes__add']['scopedMcp'])
            cowork.selectMcpScope('media')
            self.assertNotIn('mcp__notes__add', {row['id'] for row in cowork.toolOptions})

    def test_skill_source_uses_root_and_selection_survives_role_change(self):
        cowork = self.cowork
        cowork._managed_asset_skills['study'] = (self.root / 'hyperframes' / 'SKILL.md',)
        imported = str(cowork.root / 'skill-library' / 'my-guide' / 'SKILL.md')
        rows = [{'selectionId': key, 'scope': scope, 'name': key, 'description': 'Guide', 'valid': True}
                for scope, key in [('builtin', 'office-artifacts'), ('builtin', 'frontend-slides'),
                                   ('builtin', 'study-buddy-artifacts'), ('bundled', 'bundled:microsoft-office'),
                                   ('project', imported)]]

        def complete(name, work):
            cowork._complete_resource_job(name, {'ok': True, 'value': work()})

        with patch.object(self.backend, '_job', complete), patch('app.skill_management.skill_command', return_value={'skills': rows}):
            for role in ('study', 'office', 'papers', 'data'):
                cowork.loadSkills(role, '')
                options = {row['id']: row for row in cowork.skillOptions}
                self.assertEqual(len(cowork.skillOptions), len(options))
                self.assertEqual(options['bundled:microsoft-office']['sourceGroup'], 'public')
                self.assertEqual(options[imported]['sourceGroup'], 'custom')
                self.assertTrue(options[imported]['removable'])
                self.assertEqual(options['study-buddy-artifacts']['label'], '学习助手产物')
                self.assertEqual(options[TRANSLATOR_NAME]['valid'], role == 'papers')
                self.assertEqual(options['study-shared:hyperframes']['valid'], role == 'study')
                self.assertEqual([key for key, row in options.items() if row['sourceGroup'] == 'builtin'],
                                 ['frontend-slides', 'study-buddy-artifacts', 'office-artifacts',
                                  'study-shared:hyperframes', TRANSLATOR_NAME])
        role = cowork.typeDetails('data')
        self.assertNotIn('frontend-slides', role['skills'])
        role['skills'].append('frontend-slides')
        self.assertEqual(cowork.saveType(json.dumps(role)), 'data')
        self.assertIn(str(ROOT / 'cowork-skills/frontend-slides/SKILL.md'), self.config('data')['cowork']['skillPaths'])
        role['skills'].append(TRANSLATOR_NAME)
        self.assertFalse(cowork.saveType(json.dumps(role)))

    def test_document_and_data_roles_offer_partial_edits_and_directory_listing(self):
        for role in ('office', 'papers', 'data'):
            with self.subTest(role=role):
                self.assertTrue({'edit', 'ls'} <= set(self.config(role)['cowork']['allowedTools']))

    def test_document_inheritance_and_legacy_opt_out(self):
        cowork = self.cowork
        role = cowork.typeDetails('office')
        role['tools'].extend(['web_search', 'web_fetch'])
        role['disabledInheritedTools'] = ['grep', 'web_search']
        legacy = cowork._category_profile('office', role, loading=True)
        cowork.categories['office'] = legacy
        self.assertEqual(legacy['disabledInheritedTools'], ['grep'])
        self.assertEqual(set(self.config('office')['cowork']['allowedTools']) & COWORK_TOOLS, {'web_fetch'})
        updated = cowork.typeDetails('office')
        updated['tools'].remove('web_fetch')
        updated['tools'].extend(['web_search', 'read_pdf_text', 'ocr_image', *STUDY_ONLY_TOOLS])
        self.assertEqual(cowork.saveType(json.dumps(updated)), 'office')
        cowork._load()
        config = self.config('office')
        self.assertTrue(config['cowork']['fullTools'])
        self.assertEqual(config['blockedTools'], ['grep'])
        self.assertEqual(set(config['cowork']['allowedTools']) & COWORK_TOOLS, {'read_pdf_text', 'web_search', 'ocr_image'})

    def test_unavailable_custom_tools_and_child_boundaries(self):
        cowork = self.cowork
        cowork.selectMcpScope('knowledge')
        role = deepcopy(cowork.typeDetails('knowledge'))
        role['tools'] += ['helper', 'mcp__old__fixture']
        role['toolOwners'] = {'helper': str(self.root / 'helper.mjs'), 'mcp__old__fixture': 'cowork:mcp:old'}
        role['subagents'][0]['tools'].extend(STUDY_ONLY_TOOLS)
        cowork.categories['knowledge'] = cowork._category_profile('knowledge', role, loading=True)
        options = {row['id']: row for row in cowork.toolOptions}
        for key in role['toolOwners']:
            self.assertEqual(options[key]['sourceGroup'], 'custom')
            self.assertFalse(options[key]['valid'])
        self.assertTrue(options['mcp__old__fixture']['scopedMcp'])
        self.assertFalse(set(self.config('knowledge')['cowork']['subagents'][0]['tools']) & STUDY_ONLY_TOOLS)

        def count():
            return next(row['toolCount'] for row in cowork.catalog if row['id'] == 'knowledge')

        self.assertEqual(count(), len(role['tools']) + len(DELEGATION_TOOLS))
        role['subagents'] = []
        self.assertEqual(cowork.saveType(json.dumps(role)), 'knowledge')
        self.assertEqual(count(), len(role['tools']))
        self.assertEqual(cowork.categories['knowledge']['toolOwners'], role['toolOwners'])
