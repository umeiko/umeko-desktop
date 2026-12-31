"""Cowork sidebar grouped by feature (issue #432): rows, limits, plus button,
saved settings and the content search scope."""
import json
import os
import tempfile
import unittest
import unittest.mock
import uuid
from pathlib import Path

from app.storage import Store

ROOT = Path(__file__).resolve().parents[1]
BUILTIN_ORDER = ['study', 'office', 'papers', 'ocr', 'knowledge', 'media', 'data', 'briefing']


class CoworkSidebarTests(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory(prefix='umeko-cowork-sidebar-')
        self.home = Path(self._temporary.name).resolve()
        self.data = self.home / 'profile'
        self.data.mkdir()
        self._environment = unittest.mock.patch.dict(os.environ, {'UMEKO_DATA_DIR': str(self.data), 'UMEKO_LANGUAGE': 'zh'})
        self._environment.start()
        self.controllers = []

    def tearDown(self):
        for controller in self.controllers:
            controller.close()
        self._environment.stop()
        self._temporary.cleanup()

    def start(self, ui=None):
        store = Store()
        store.data['desktop']['coworkEnabled'] = True
        store.data['ui']['language'] = 'zh'
        if ui is not None:
            store.data['ui'].update(ui)
        store.save()
        from app.controller import Controller
        controller = Controller(ROOT)
        self.controllers.append(controller)
        return controller

    def folder(self, name):
        path = self.home / name
        path.mkdir(exist_ok=True)
        return str(path)

    def instance(self, cowork, type_id, name, workspace):
        identifier = 'custom-' + uuid.uuid4().hex
        cowork.profiles[identifier] = cowork._instance(identifier, type_id, (name, name), workspace)
        return identifier

    def session(self, controller, instance, title, **meta):
        identifier = str(uuid.uuid4())
        role = controller.cowork.profiles[instance]
        # Saved sessions are ordered by activity; appending makes this one the oldest so far.
        controller._sessions.append({'id': identifier, 'cowork': instance, 'workspace': role['workspace'],
                                     'title': title, 'file': ''})
        if meta:
            controller.store.data['sessionMeta'][identifier] = meta
        return identifier

    @staticmethod
    def kinds(rows, type_id):
        return [(row['kind'], row.get('title')) for row in rows if row.get('typeId') == type_id and row['kind'] != 'coworkType']

    def test_only_instantiated_features_are_listed_with_filled_features_first(self):
        controller = self.start()
        cowork = controller.cowork
        custom = cowork.saveType(json.dumps({**cowork.typeDetails(''), 'name': '周报助手'}))
        self.assertTrue(custom)
        office = self.instance(cowork, 'office', '文档生成', self.folder('docs'))
        data = self.instance(cowork, 'data', '数据分析', self.folder('sheets'))
        self.session(controller, data, '预算表核对')
        self.session(controller, office, '季度汇报 PPT')
        cowork.refresh_rows()
        self.assertEqual([row['typeId'] for row in cowork.rows if row['kind'] == 'coworkType'], ['office', 'data'])
        self.assertIn(custom, [row['id'] for row in cowork.catalog])
        for role in ('study', 'papers', custom):
            self.instance(cowork, role, role, self.folder(role))
        cowork.refresh_rows()
        features = [row for row in cowork.rows if row['kind'] == 'coworkType']
        order = [row['typeId'] for row in features]
        # Features with conversations keep the catalog order, then the rest.
        self.assertEqual(order, ['office', 'data', 'study', 'papers', custom])
        by_id = {row['typeId']: row for row in features}
        self.assertEqual((by_id['office']['count'], by_id['office']['empty']), (1, False))
        self.assertEqual((by_id['papers']['count'], by_id['papers']['empty']), (0, True))
        self.assertEqual(by_id[custom]['letter'], '周')
        self.assertTrue(by_id[custom]['custom'])
        self.assertEqual(by_id['study']['letter'], '')
        self.assertEqual((by_id['office']['glyph'], by_id['office']['tone']), ('file', 'blue'))
        # No placeholder rows for instances without conversations.
        self.assertFalse([row for row in cowork.rows if row['kind'] == 'coworkDraft'])

    def test_five_recent_plus_pinned_and_current_then_view_all(self):
        controller = self.start()
        cowork = controller.cowork
        office = self.instance(cowork, 'office', '文档生成', self.folder('docs'))
        titles = ['部门周报 Word', '用户调研纪要整理', '项目进度报告', '客户提案 PPT', '招标文件摘要', '旧会话甲']
        ids = [self.session(controller, office, title) for title in titles]
        pinned = self.session(controller, office, '季度汇报 PPT', pinned=True)
        cowork.refresh_rows()
        self.assertEqual(self.kinds(cowork.rows, 'office'), [
            ('session', '季度汇报 PPT'), *[('session', title) for title in titles[:5]], ('coworkMore', '查看全部（7）')])
        self.assertEqual(next(row for row in cowork.rows if row['id'] == 'cowork-type:office')['count'], 7)
        # The open conversation is shown even when it is older than the five.
        controller._view.id = ids[5]
        cowork.refresh_rows()
        shown = [title for kind, title in self.kinds(cowork.rows, 'office') if kind == 'session']
        self.assertEqual(shown, ['季度汇报 PPT', *titles])
        self.assertFalse([row for row in cowork.rows if row['kind'] == 'coworkMore'])
        controller._view.id = ''
        cowork.toggleGroupExpanded('office')
        self.assertEqual(self.kinds(cowork.rows, 'office')[-1], ('coworkMore', '收起'))
        self.assertEqual(len([1 for kind, _ in self.kinds(cowork.rows, 'office') if kind == 'session']), 7)
        cowork.toggleGroupExpanded('office')
        self.assertEqual(self.kinds(cowork.rows, 'office')[-1], ('coworkMore', '查看全部（7）'))
        self.assertIn(pinned, {row['id'] for row in cowork.rows})

    def test_recent_activity_promotes_hidden_sessions_in_both_views(self):
        controller = self.start()
        cowork = controller.cowork
        office = self.instance(cowork, 'office', '文档生成', self.folder('docs'))
        ids = [self.session(controller, office, str(i), lastRunAt=1766650000000 - i * 1000) for i in range(6)]
        pinned = self.session(controller, office, '置顶', pinned=True)
        pinned2 = self.session(controller, office, '置顶二', pinned=True, lastRunAt=1766650003000)

        def shown(rows):
            return [row['id'] for row in rows if row['kind'] == 'session']

        cowork.refresh_rows()
        self.assertEqual(shown(cowork.rows), [pinned, pinned2, *ids[:5]])
        controller.store.data['sessionMeta'][ids[-1]]['lastRunAt'] += 6000
        cowork.refresh_rows()
        self.assertEqual(shown(cowork.rows), [pinned, pinned2, ids[-1], *ids[:4]])
        self.assertEqual(shown(cowork.recent), [pinned, pinned2, ids[-1], *ids[:5]])

    def test_file_modification_does_not_displace_a_visible_cowork_session(self):
        controller = self.start()
        cowork = controller.cowork
        office = self.instance(cowork, 'office', '文档生成', self.folder('docs'))
        ids = [self.session(controller, office, str(i)) for i in range(6)]
        controller._sessions[-1]['fileModifiedAt'] = 1766650000000
        cowork.refresh_rows()
        self.assertEqual([r['id'] for r in cowork.rows if r['kind'] == 'session'], ids[:5])
        self.assertEqual([r['id'] for r in cowork.recent], ids)
        self.assertEqual(cowork.recent[-1]['lastRunAt'], 1766650000000)

    def test_time_view_rows_of_custom_features_carry_the_first_letter(self):
        controller = self.start()
        cowork = controller.cowork
        custom = cowork.saveType(json.dumps({**cowork.typeDetails(''), 'name': '周报助手'}))
        weekly = self.instance(cowork, custom, '周报助手', self.folder('weekly'))
        office = self.instance(cowork, 'office', '文档生成', self.folder('docs'))
        self.session(controller, weekly, '第 49 周周报')
        self.session(controller, office, '季度汇报 PPT')
        cowork.refresh_rows()
        letters = {row['title']: row.get('letter') for row in cowork.recent if row['kind'] == 'session'}
        self.assertEqual(letters, {'第 49 周周报': '周', '季度汇报 PPT': None})

    def test_view_all_row_uses_one_english_collapse_string(self):
        controller = self.start()
        cowork = controller.cowork
        controller.store.data['ui']['language'] = 'en'
        office = self.instance(cowork, 'office', '文档生成', self.folder('docs'))
        for index in range(6):
            self.session(controller, office, f'conversation {index}')
        cowork.toggleGroupExpanded('office')
        more = next(row for row in cowork.rows if row['kind'] == 'coworkMore')
        # The QML row renders I18n.t("收起"), which english.js maps to "Collapse".
        self.assertEqual(more['title'], 'Collapse')
        english = (ROOT / 'app/qml/english.js').read_text(encoding='utf-8')
        self.assertIn('"收起": "Collapse"', english)

    def test_exactly_five_has_no_view_all_row(self):
        controller = self.start()
        cowork = controller.cowork
        office = self.instance(cowork, 'office', '文档生成', self.folder('docs'))
        for index in range(5):
            self.session(controller, office, f'会话 {index}')
        cowork.refresh_rows()
        self.assertEqual([kind for kind, _ in self.kinds(cowork.rows, 'office')], ['session'] * 5)

    def test_real_draft_comes_first_and_is_not_counted(self):
        controller = self.start()
        cowork = controller.cowork
        office = self.instance(cowork, 'office', '文档生成', self.folder('docs'))
        self.session(controller, office, '季度汇报 PPT')
        cowork.newTask(office, '')
        rows = self.kinds(cowork.rows, 'office')
        self.assertEqual(rows, [('coworkDraft', '新会话'), ('session', '季度汇报 PPT')])
        draft = next(row for row in cowork.rows if row['kind'] == 'coworkDraft')
        self.assertTrue(draft['draft'] and draft['selected'])
        self.assertEqual(next(row for row in cowork.rows if row['id'] == 'cowork-type:office')['count'], 1)
        # The time view lists the draft after the saved conversations.
        self.assertEqual([row['kind'] for row in cowork.recent], ['session', 'coworkDraft'])

    def test_instance_labels_only_with_several_instances(self):
        controller = self.start()
        cowork = controller.cowork
        default = cowork.default_folder()
        quick = self.instance(cowork, 'data', '数据分析', default)
        sales = self.instance(cowork, 'data', '销售数据', self.folder('sales'))
        study = self.instance(cowork, 'study', '学习助手', self.folder('notes'))
        self.session(controller, quick, '预算表核对')
        self.session(controller, sales, '销售数据月度分析')
        self.session(controller, study, '线性代数复习')
        cowork.refresh_rows()
        labels = {row['title']: row.get('instanceLabel') for row in cowork.rows if row['kind'] == 'session'}
        self.assertEqual(labels, {'预算表核对': '默认目录', '销售数据月度分析': '销售数据 · sales', '线性代数复习': None})
        grouped_study = next(row for row in cowork.rows if row['title'] == '线性代数复习')
        self.assertNotIn('studyLabel', grouped_study)
        self.assertNotIn('glyph', grouped_study)
        flat_study = next(row for row in cowork.recent if row['title'] == '线性代数复习')
        self.assertEqual((flat_study['studyLabel'], flat_study['glyph']), ('学习助手', 'bulb'))
        flat_data = next(row for row in cowork.recent if row['title'] == '预算表核对')
        self.assertEqual((flat_data['glyph'], flat_data['tone'], flat_data['featureName']), ('grid', 'indigo', '数据分析'))

    def test_collapsed_feature_summary_priority(self):
        controller = self.start()
        cowork = controller.cowork
        office = self.instance(cowork, 'office', '文档生成', self.folder('docs'))
        first = self.session(controller, office, 'A')
        second = self.session(controller, office, 'B')
        flags = {}
        original = controller._session_flags

        def session_flags(identifier):
            return {**original(identifier), **flags.get(identifier, {})}
        controller._session_flags = session_flags
        cowork.toggleType('office')
        row = lambda: next(item for item in cowork.rows if item['id'] == 'cowork-type:office')
        self.assertEqual((row()['collapsed'], row()['summary']), (True, ''))
        flags[first] = {'unread': True, 'outcome': 'unread'}
        cowork.refresh_rows()
        self.assertEqual(row()['summary'], 'unread')
        flags[second] = {'outcome': 'stop_timed_out'}
        cowork.refresh_rows()
        self.assertEqual(row()['summary'], 'failed')
        flags[second] = {'running': True, 'outcome': 'stopping'}
        cowork.refresh_rows()
        self.assertEqual(row()['summary'], 'running')
        self.assertEqual(self.kinds(cowork.rows, 'office'), [])
        cowork.toggleType('office')
        self.assertEqual(row()['summary'], '')

    def test_plus_with_zero_one_and_several_instances(self):
        controller = self.start()
        cowork = controller.cowork
        self.assertEqual(cowork.startFeatureSession('office'), 'started')
        folder = cowork.default_folder()
        expected = 'custom-' + uuid.uuid5(uuid.NAMESPACE_URL, 'umeko:cowork:quick:office\n' + folder).hex
        # The plus button uses the home quick-start instance rule.
        self.assertEqual(list(cowork.profiles), [expected])
        self.assertEqual(cowork.profiles[expected]['name'], ('文档生成', 'Office creator'))
        self.assertEqual(cowork.activeRole, expected)
        self.assertEqual(controller._view.workspace, folder)
        self.assertEqual(cowork._quick_instance('office', folder), expected)
        # One instance: start there again, no new instance.
        self.assertEqual(cowork.startFeatureSession('office'), 'started')
        self.assertEqual(list(cowork.profiles), [expected])
        older = self.instance(cowork, 'office', '旧报告', self.folder('reports'))
        unused = self.instance(cowork, 'office', 'A 未用', self.folder('unused'))
        newest = self.instance(cowork, 'office', '周报', self.folder('weekly'))
        self.session(controller, newest, '最近')
        self.session(controller, older, '更早')
        self.assertEqual(cowork.startFeatureSession('office'), 'choose')
        # Most recent activity first; instances without conversations by name.
        self.assertEqual([row['id'] for row in cowork.featureInstances('office')], [newest, older, unused, expected])

    def test_plus_opens_the_dialog_without_a_default_folder_or_at_the_limit(self):
        (self.data / 'workspace').write_text('blocked', encoding='utf-8')
        controller = self.start()
        cowork = controller.cowork
        requests = []
        cowork.createRequested.connect(lambda type_id, folder: requests.append((type_id, folder)))
        self.assertEqual(cowork.startFeatureSession('office'), 'dialog')
        self.assertEqual((requests, cowork.profiles), ([('office', '')], {}))
        (self.data / 'workspace').unlink()
        with unittest.mock.patch('app.cowork.MAX_INSTANCES', 0):
            self.assertEqual(cowork.startFeatureSession('data'), 'dialog')
        self.assertEqual(requests[-1], ('data', ''))
        self.assertEqual(cowork.profiles, {})

    def test_archive_view_keeps_groups_with_archived_conversations_only(self):
        controller = self.start()
        cowork = controller.cowork
        office = self.instance(cowork, 'office', '文档生成', self.folder('docs'))
        self.session(controller, office, '已归档报告', archived=True)
        self.session(controller, office, '在用报告')
        controller._show_archived = True
        cowork.refresh_rows()
        self.assertEqual([row['id'] for row in cowork.rows if row['kind'] == 'coworkType'], ['cowork-type:office'])
        self.assertEqual(self.kinds(cowork.rows, 'office'), [('session', '已归档报告')])
        self.assertTrue(cowork.rows[0]['archived'])

    def test_settings_round_trip_and_cleanup(self):
        controller = self.start()
        cowork = controller.cowork
        self.assertEqual(cowork.sidebarView, 'feature')
        cowork.setSidebarView('time')
        cowork.setSidebarView('nonsense')
        cowork.toggleType('ocr')
        cowork.toggleType('study')
        saved = json.loads((self.data / 'settings.json').read_text(encoding='utf-8'))['ui']
        self.assertEqual((saved['coworkSidebarView'], saved['coworkCollapsed']), ('time', ['study', 'ocr']))
        controller.close()
        self.controllers.remove(controller)
        settings = json.loads((self.data / 'settings.json').read_text(encoding='utf-8'))
        settings['ui']['coworkCollapsed'] = ['ocr', 'custom-' + 'f' * 32, 7, 'ocr']
        (self.data / 'settings.json').write_text(json.dumps(settings), encoding='utf-8')
        from app.controller import Controller
        restarted = Controller(ROOT)
        self.controllers.append(restarted)
        self.assertEqual(restarted.cowork.sidebarView, 'time')
        self.assertEqual(restarted.cowork._collapsed_types, {'ocr'})
        self.assertEqual(restarted.store.data['ui']['coworkCollapsed'], ['ocr'])
        saved = json.loads((self.data / 'settings.json').read_text(encoding='utf-8'))['ui']
        self.assertEqual(saved['coworkCollapsed'], ['ocr'])

    def test_upgraded_profile_opens_grouped(self):
        settings = {'ui': {'sidebarWidth': 260, 'coworkSidebarView': 'grid', 'coworkCollapsed': 'ocr'}}
        (self.data / 'settings.json').write_text(json.dumps(settings), encoding='utf-8')
        store = Store()
        self.assertEqual((store.data['ui']['coworkSidebarView'], store.data['ui']['coworkCollapsed']), ('feature', []))
        (self.data / 'settings.json').write_text(json.dumps({'ui': {'sidebarWidth': 260}}), encoding='utf-8')
        store = Store()
        self.assertEqual((store.data['ui']['coworkSidebarView'], store.data['ui']['coworkCollapsed']), ('feature', []))
        store.data['ui']['coworkCollapsed'].append('x')
        self.assertEqual(Store().data['ui']['coworkCollapsed'], [])

    def test_overview_round_trip_keeps_project_drafts_and_instance_cards(self):
        controller = self.start()
        cowork = controller.cowork
        coding = controller._new_view(self.folder('code'))
        controller._activate(coding)
        controller.setDraft('编程未发送')
        project = controller.store.data['activeProject']
        instance = self.instance(cowork, 'data', '分析', self.folder('sheets'))
        cowork.refresh_rows()
        changes = []
        controller.changed.connect(lambda: changes.append('settings'))
        cowork.instancesChanged.connect(lambda: changes.append('cards'))
        with unittest.mock.patch.object(cowork, 'refresh_rows', wraps=cowork.refresh_rows) as refresh:
            cowork.showOverview()
            refresh.assert_called_once()
        self.assertEqual(controller.store.data['activeProject'], project)
        self.assertEqual(controller.store.data['workspace'], coding.workspace)
        cowork.newTask(instance, '')
        controller.setDraft('分析未发送')
        self.assertEqual(controller.workspacePath, cowork.profiles[instance]['workspace'])
        cowork.toggle()
        self.assertIs(controller._view, coding)
        self.assertEqual((controller.workspacePath, coding.draft), (coding.workspace, '编程未发送'))
        cowork.toggle()
        self.assertEqual(controller._view.draft, '分析未发送')
        self.assertEqual(changes, [])
        cowork.profiles[instance]['name'] = ('年度分析', 'Year in review')
        cowork.refresh_rows()
        self.assertEqual(changes, ['cards'])
        self.assertEqual(cowork.instances[0]['name'], '年度分析')

    def test_extra_capabilities_stay_with_the_primary_feature(self):
        controller = self.start()
        cowork = controller.cowork
        role = self.instance(cowork, 'data', '分析', self.folder('sheets'))
        key = self.session(controller, role, '预算表', coworkCapabilities=['study', 'data', 'study', 'missing', {}, 'office'])
        cowork.refresh_rows()
        for rows in (cowork.rows, cowork.recent):
            saved = [row for row in rows if row['id'] == key]
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0]['typeId'], 'data')
            self.assertEqual(saved[0]['extraFeatures'], ['学习助手', '文档生成'])

    def test_content_search_scope_covers_all_cowork_conversations(self):
        controller = self.start()
        cowork = controller.cowork
        office = self.instance(cowork, 'office', '文档生成', self.folder('docs'))
        data = self.instance(cowork, 'data', '数据分析', self.folder('sheets'))
        first = self.session(controller, office, '季度汇报')
        second = self.session(controller, data, '预算表')
        archived = self.session(controller, data, '旧预算', archived=True)
        controller._sessions.append({'id': 'orphan', 'cowork': 'custom-' + '0' * 32, 'workspace': '', 'title': '孤儿', 'file': ''})
        controller._sessions.append({'id': 'coding', 'workspace': str(self.home), 'title': '编程', 'file': ''})
        search = controller.chatSearch
        written = []
        search._start = lambda: True
        search._write = written.append
        # This test inspects worker input, independently of runtime preparation.
        rg = self.home / 'runtime/releases/coding-1.5.2/bin' / ('rg.exe' if os.name == 'nt' else 'rg')
        rg.parent.mkdir(parents=True)
        rg.touch()
        runtime = unittest.mock.patch.object(controller, 'root', self.home)
        runtime.start()
        self.addCleanup(runtime.stop)
        cowork.showOverview()
        self.assertTrue(cowork.active)
        self.assertEqual(cowork.activeRole, '')
        search.search('预算', {'scope': 'project'})
        # Archived conversations are included, as in the coding-mode search.
        self.assertEqual({row['id'] for row in written[-1]['sessions']}, {first, second, archived})
        controller._view.id = second
        search.search('预算', {'scope': 'session'})
        self.assertEqual([row['id'] for row in written[-1]['sessions']], [second])
        controller._view.id = ''
        cowork.leave()
        self.assertFalse(cowork.active)
        controller._view.workspace = str(self.home)
        search.search('编程', {'scope': 'project'})
        self.assertEqual([row['id'] for row in written[-1]['sessions']], ['coding'])


if __name__ == '__main__':
    unittest.main()
