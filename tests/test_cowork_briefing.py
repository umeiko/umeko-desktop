"""Registration, workspace isolation and UI assets for the Morning Briefing Coworker."""
import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from PySide6.QtCore import QCoreApplication

from app.controller import Controller
from app.cowork_catalog import BUILTINS, SKILL_LABELS, STUDY_ONLY_TOOLS, WORKSPACE_ROLES
from app.storage import Store

ROOT = Path(__file__).resolve().parents[1]


class CoworkBriefingTests(unittest.TestCase):
    def setUp(self):
        self.application = QCoreApplication.instance() or QCoreApplication([])
        directory = tempfile.TemporaryDirectory(prefix='umeko-cowork-briefing-')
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

    def runtime_for(self, role):
        record = self.backend._view
        record.cowork = role
        record.workspace = str(self.root)
        if role:
            self.cowork.profiles[role] = self.cowork._instance(role, role, (role, role), record.workspace)
        try:
            return self.cowork.runtime_config(record, self.backend.store.data['agent'])
        finally:
            record.cowork = ''

    def test_briefing_recipe_workspace_and_capabilities(self):
        self.assertEqual(BUILTINS[-1]['id'], 'briefing')
        self.assertIn('briefing', self.cowork.defaults)
        self.assertIn('briefing', WORKSPACE_ROLES)
        self.assertEqual(SKILL_LABELS['morning-briefing'], ('每日早报', 'Morning briefing', 'Umeko Desktop'))

        briefing = self.cowork.typeDetails('briefing')
        self.assertEqual(briefing['tone'], 'amber')
        self.assertEqual(briefing['context'], 'files')
        self.assertTrue((ROOT / 'app/icons' / (briefing['icon'] + '.svg')).is_file())
        self.assertFalse(set(briefing['tools']) & STUDY_ONLY_TOOLS)
        for tool in ('read', 'write', 'edit', 'find', 'grep', 'ls', 'bash', 'powershell',
                     'web_search', 'web_fetch', 'web_tools_config', 'submit_to_chatbox', 'scheduled_task'):
            self.assertIn(tool, briefing['tools'])
        for skill in ('morning-briefing', 'study-buddy-research', 'evidence-citations'):
            self.assertIn(skill, briefing['skills'])

        config = self.runtime_for('briefing')
        runtime = config['cowork']
        folder = self.root / runtime['artifactFolder']
        self.assertEqual(folder.parent, self.root)
        self.assertTrue((folder / 'reference').is_dir() and (folder / 'output').is_dir())
        self.assertIn(json.dumps(str(folder / 'output'), ensure_ascii=False), config['agent']['instructions'])
        self.assertFalse(runtime['studyScope'] or runtime['studyReferenceDir'] or runtime['fullTools'])
        self.assertFalse(set(runtime['allowedTools']) & STUDY_ONLY_TOOLS)
        skill_paths = runtime['skillPaths']
        expected_skill = ROOT / 'cowork-skills/morning-briefing/SKILL.md'
        self.assertTrue(expected_skill.is_file())
        self.assertIn(str(expected_skill), skill_paths)
        self.assertIn(str(ROOT / 'cowork-skills/study-buddy-research/SKILL.md'), skill_paths)

    def test_strict_role_and_coding_isolation(self):
        self.assertFalse((ROOT / 'bundled-skills/morning-briefing').exists())
        bundled_sources = (ROOT / 'bundled-skills/sources.json').read_text(encoding='utf-8')
        self.assertNotIn('morning-briefing', bundled_sources)
        self.assertNotIn('bundled:morning-briefing', self.cowork._bundled_skill_ids)

        # Coding sessions have record.cowork == '' and do not pass through cowork.runtime_config.
        record = self.backend._view
        record.cowork = ''
        self.assertNotIn('morning-briefing', self.backend.store.data['agent'].get('instructions', ''))
        with self.assertRaises(KeyError):
            self.cowork.runtime_config(record, self.backend.store.data['agent'])

        for role in ('study', 'office', 'papers', 'ocr', 'knowledge', 'media', 'data'):
            with self.subTest(role=role):
                details = self.cowork.typeDetails(role)
                self.assertNotIn('morning-briefing', details['skills'])
                self.assertNotIn('morning-briefing', details['prompt'])
                config = self.runtime_for(role)
                self.assertFalse(any('morning-briefing' in path for path in config['cowork']['skillPaths']))
                self.assertNotIn('morning-briefing Skill', config['agent']['instructions'])

    def test_icon_and_qml_metadata(self):
        icon = ROOT / 'app/icons/cowork-briefing.svg'
        self.assertTrue(icon.is_file())
        svg = ET.parse(icon).getroot()
        self.assertEqual(svg.get('viewBox'), '0 0 32 32')
        self.assertRegex(icon.read_text(encoding='utf-8'), r'linearGradient|fill="#')

        tone_js = (ROOT / 'app/qml/coworkTone.js').read_text(encoding='utf-8')
        match = re.search(r'const illustratedRoles\s*=\s*(\[[^\]]+\])', tone_js)
        self.assertIsNotNone(match)
        self.assertIn('briefing', json.loads(match.group(1)))

        launcher = (ROOT / 'app/qml/CoworkLauncher.qml').read_text(encoding='utf-8')
        self.assertIn('row.id === "briefing"', launcher)
        for keyword in ('早报', '新闻', '资讯', 'morning', 'news', 'trendradar'):
            self.assertIn(keyword, launcher)

    def test_briefing_scripts_source_crud_and_html_safety(self):
        import subprocess
        import sys
        scripts = ROOT / 'cowork-skills/morning-briefing/scripts'
        fetch_py = scripts / 'fetch_briefing.py'
        render_py = scripts / 'render_html.py'
        self.assertTrue(fetch_py.is_file() and render_py.is_file())

        cfg = self.root / 'sources.json'
        res = subprocess.run([sys.executable, str(fetch_py), '--config', str(cfg), 'init'],
                             capture_output=True, text=True, check=True)
        self.assertIn('initialized', res.stdout)
        data = json.loads(cfg.read_text(encoding='utf-8'))
        enabled_ids = {s['id'] for s in data['sources'] if s.get('enabled')}
        self.assertIn('umeko-updates', enabled_ids)
        self.assertIn('ai-hn', enabled_ids)

        # Toggle preset and add custom source
        subprocess.run([sys.executable, str(fetch_py), '--config', str(cfg), 'toggle', '--enable', 'zh-36kr'],
                       capture_output=True, text=True, check=True)
        subprocess.run([sys.executable, str(fetch_py), '--config', str(cfg), 'add-source',
                        '--id', 'my-rss', '--name', 'My Blog', '--kind', 'rss',
                        '--url', 'https://example.com/feed.xml', '--category', 'custom'],
                       capture_output=True, text=True, check=True)
        bad = subprocess.run([sys.executable, str(fetch_py), '--config', str(cfg), 'add-source',
                              '--id', 'bad-src', '--name', 'Bad', '--kind', 'rss',
                              '--url', 'file:///etc/passwd'],
                             capture_output=True, text=True)
        self.assertNotEqual(bad.returncode, 0)

        # Render curated edition with XSS & unsafe link probes
        edition = {
            'title': 'Umeko 每日早报',
            'subtitle': 'AI 前沿与 Umeko Desktop 更新',
            'date': '2026-12-19',
            'goal': '跟踪 AI Agent 与 Umeko 更新',
            'tldr': ['<script>alert(1)</script>第一条要点', '第二条要点'],
            'umeko_spotlight': {
                'version': 'v0.9.8',
                'summary': '近期更新带来远程引擎与插件体验提升。',
                'highlights': [{'title': '远程项目支持', 'detail': '支持远程文件预览与附件上传', 'url': 'https://github.com/umeiko/umeko-desktop/releases/tag/v0.9.8'}],
            },
            'sections': [{
                'id': 'ai', 'name': 'AI 前沿',
                'items': [
                    {'title': 'Test <img src=x onerror=alert(1)>', 'summary': '摘要内容', 'source': 'HN',
                     'url': 'javascript:alert(1)', 'published_at': '2026-12-19T08:00:00Z', 'heat': 92},
                    {'title': 'Safe item', 'summary': '安全条目', 'source': 'GitHub',
                     'url': 'https://github.com/umeiko/umeko-desktop', 'published_at': '2026-12-19T09:00:00Z', 'heat': 88},
                ],
            }],
            'deep_research': {
                'topic': '桌面 Agent 架构演进',
                'thesis': '按角色隔离的 Coworker 架构避免全局污染。',
                'findings': [{'title': '关键发现', 'detail': '独立角色仅在启用时加载技能。', 'citation': 1}],
                'citations': [{'index': 1, 'title': 'Umeko Docs', 'url': 'https://umeiko.github.io/umeko-desktop/'}],
            },
            'source_status': [{'id': 'umeko-updates', 'name': 'Umeko 官方更新', 'status': 'ok', 'count': 5}],
        }
        ed_path = self.root / 'edition.json'
        out_html = self.root / 'briefing.html'
        ed_path.write_text(json.dumps(edition, ensure_ascii=False), encoding='utf-8')
        subprocess.run([sys.executable, str(render_py), '--input', str(ed_path), '--output', str(out_html)],
                       capture_output=True, text=True, check=True)
        html_text = out_html.read_text(encoding='utf-8')
        self.assertIn('Umeko 每日早报', html_text)
        self.assertIn('v0.9.8', html_text)
        self.assertIn('桌面 Agent 架构演进', html_text)
        self.assertNotIn('<script>alert(1)</script>', html_text)
        self.assertNotIn('<img src=x onerror=alert(1)>', html_text)
        self.assertNotIn('javascript:alert(1)', html_text)
        self.assertNotRegex(html_text, r'<script[^>]+src=')
        self.assertNotRegex(html_text, r'<link[^>]+href=["\']https?://')
        self.assertIn('data-open-story=', html_text)
        self.assertIn('id="readerBackdrop"', html_text)

    def test_bilingual_broadsheet_reader_and_umeko_cap(self):
        import subprocess
        import sys
        render_py = ROOT / 'cowork-skills/morning-briefing/scripts/render_html.py'

        # 1. English edition: zero leaked Chinese chrome, clickable TL;DR, full in-page reader
        en_edition = {
            'lang': 'en',
            'date': '2026-12-19',
            'lead_story': {
                'id': 'lead-en',
                'category': 'ai',
                'title': 'Desktop Agents Embrace Standard MCP Tooling',
                'summary': 'Lightweight local binaries replace monolithic cloud wrappers.',
                'image': str(ROOT / 'cowork-skills/morning-briefing/assets/yanami-mascot.webp'),
                'image_caption': 'Local visual inlined offline.',
                'metrics': [{'value': '17 MB', 'label': 'Binary Size', 'sub': 'Cross-platform'}],
                'chart': {
                    'title': 'Comparison',
                    'bars': [{'label': 'DeskDive', 'value': 3800, 'display': '3.8k', 'highlight': True}],
                },
                'body': [
                    'First full in-page paragraph with detailed context.',
                    'Second full in-page paragraph comparing benchmarks and latency.',
                ],
                'key_points': ['Sub-10 ms capture', 'Pluggable model backends'],
                'why_it_matters': 'Users read the full dispatch without jumping to external tabs.',
                'source_name': 'GitHub Trending',
                'published_at': '2026-12-19T12:00:00Z',
                'url': 'https://github.com/trending',
            },
            'tldr': [{'text': 'Desktop agents standardize on MCP', 'story_id': 'lead-en'}],
            'umeko_updates': [
                {'update_type': 'release', 'version': 'assets-preview', 'prerelease': True, 'title': 'Old preview tag'},
                {'update_type': 'release', 'version': 'v0.9.8', 'prerelease': False, 'title': 'Umeko v0.9.8', 'summary': 'Latest stable release'},
                {'update_type': 'release', 'version': 'v0.9.7', 'prerelease': False, 'title': 'Umeko v0.9.7', 'summary': 'Older release should be omitted'},
                {'update_type': 'release', 'version': 'v0.8.0', 'prerelease': False, 'title': 'Umeko v0.8.0', 'summary': 'Ancient release should be omitted'},
                {'update_type': 'pr', 'title': 'PR #502 Remote file preview', 'summary': 'Inline remote preview'},
                {'update_type': 'pr', 'title': 'PR #501 Remote attachments', 'summary': 'Drag-and-drop uploads'},
                {'update_type': 'pr', 'title': 'PR #499 Should be capped out', 'summary': 'Fourth update omitted'},
            ],
            'sections': [{
                'id': 'ai',
                'name': 'AI Frontiers',
                'items': [{
                    'id': 'ai-1',
                    'title': 'Unified LoRA Adapter for Multi-Effort Coding',
                    'summary': 'Single lightweight adapter spans low to high reasoning budgets.',
                    'body': ['Full English article body rendered directly in-page.'],
                    'source_name': 'Hugging Face',
                    'published_at': '2026-12-19T08:00:00Z',
                    'url': 'https://huggingface.co/blog',
                }],
            }],
        }
        en_in = self.root / 'en_edition.json'
        en_out = self.root / 'en_briefing.html'
        en_in.write_text(json.dumps(en_edition), encoding='utf-8')
        subprocess.run([sys.executable, str(render_py), '--input', str(en_in), '--output', str(en_out), '--lang', 'en'],
                       capture_output=True, text=True, check=True)
        en_html = en_out.read_text(encoding='utf-8')
        self.assertIn('<html lang="en"', en_html)
        self.assertIn('<span class="brand-umeko">Umeko</span> <span class="brand-daily">DAILY</span>', en_html)
        self.assertIn('In This Edition', en_html)
        self.assertIn('data-set-theme="yanami"', en_html)
        self.assertIn('data-set-theme="dark"', en_html)
        self.assertIn('data:image/webp;base64,', en_html)
        self.assertIn('Local visual inlined offline.', en_html)
        self.assertIn('17 MB', en_html)
        self.assertIn('editorial-chart', en_html)
        self.assertIn('data-open-story="lead-en"', en_html)
        self.assertIn('First full in-page paragraph with detailed context.', en_html)
        self.assertIn('Umeko v0.9.8', en_html)
        self.assertIn('PR #502 Remote file preview', en_html)
        self.assertIn('PR #501 Remote attachments', en_html)
        self.assertNotIn('Old preview tag', en_html)
        self.assertNotIn('Umeko v0.9.7', en_html)
        self.assertNotIn('Umeko v0.8.0', en_html)
        self.assertNotIn('PR #499 Should be capped out', en_html)
        leaked_cjk = re.findall(r'[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]', en_html)
        self.assertEqual(leaked_cjk, [], f'Leaked CJK chars in English HTML: {leaked_cjk[:10]}')

    def test_briefing_studio_sources_and_action_generation(self):
        # Activate a briefing cowork instance and verify built-in sources auto-populate
        record = self.backend._view
        record.cowork = 'briefing'
        record.workspace = str(self.root)
        self.cowork.profiles['briefing'] = self.cowork._instance('briefing', 'briefing', ('每日早报', 'Morning Briefing'), str(self.root))
        self.cowork._open_role = 'briefing'
        study = self.cowork.study
        self.assertEqual(study.workspaceType, 'briefing')

        feeds = study.briefingSources
        self.assertGreaterEqual(len(feeds), 12)
        enabled_ids = {row['id'] for row in feeds if row['enabled']}
        self.assertIn('prompt-ai-china', enabled_ids)
        self.assertIn('umeko-updates', enabled_ids)
        self.assertIn('ai-hn', enabled_ids)

        # Toggle preset source & add/remove one-sentence prompt source (with auto-name) and RSS source
        study.toggleBriefingSource('zh-36kr', True)
        self.assertTrue(next(r for r in study.briefingSources if r['id'] == 'zh-36kr')['enabled'])
        prompt_err = study.addBriefingSource('', 'prompt', '跟踪最近 48 小时 B 站关于本地 AI Agent 的热门实测', '', 'custom')
        self.assertEqual(prompt_err, '')
        prompt_row = next(r for r in study.briefingSources if r['kind'] == 'prompt' and r['custom'])
        self.assertTrue(prompt_row['enabled'] and prompt_row['name'])
        upd_err = study.updateBriefingSource(prompt_row['id'], 'B 站 AI 精选', 'prompt', '重点关注 B 站和小红书关于本地 AI Agent 的最新实测', '', 'ai')
        self.assertEqual(upd_err, '')
        updated_prompt = next(r for r in study.briefingSources if r['id'] == prompt_row['id'])
        self.assertEqual(updated_prompt['name'], 'B 站 AI 精选')
        self.assertIn('小红书', updated_prompt['prompt'])
        err = study.addBriefingSource('Bad Feed', 'rss', 'file:///etc/passwd', '', 'custom')
        self.assertTrue(err)
        ok_err = study.addBriefingSource('My Tech RSS', 'rss', 'https://example.com/rss.xml', '', 'custom')
        self.assertEqual(ok_err, '')
        custom_row = next(r for r in study.briefingSources if r['name'] == 'My Tech RSS')
        self.assertTrue(custom_row['custom'] and custom_row['enabled'])
        study.removeBriefingSource(custom_row['id'])
        self.assertFalse(any(r['id'] == custom_row['id'] for r in study.briefingSources))
        # Deleting a built-in preset permanently removes it and never resurrects it on re-read
        study.removeBriefingSource('zh-36kr')
        self.assertFalse(any(r['id'] == 'zh-36kr' for r in study.briefingSources))
        self.assertFalse(any(r['id'] == 'zh-36kr' for r in study.briefingSources))

        # Trigger explicit studio action (daily_broadsheet) and inspect generated prompt
        self.backend.store.data['selectedModel'] = 'deepseek/deepseek-chat'
        sent = []
        with patch.object(self.backend, '_send', side_effect=lambda text, use_composer=False: (sent.append(text), True)[1]):
            ok = study.generate('daily_broadsheet', {
                'window': 48,
                'density': 'standard',
                'language': 'zh',
                'topic': '重点关注本地 Coding Agent',
                'briefingSourceIds': ['prompt-ai-china', 'umeko-updates', 'ai-hn'],
                'sourceIds': [],
                'attachmentUrls': [],
            })
            self.assertTrue(ok)
            self.assertEqual(len(sent), 1)
            self.assertIn('Umeko DAILY', sent[0])
            self.assertIn('重点关注本地 Coding Agent', sent[0])
            req_files = list(self.root.rglob('早报制作要求.md'))
            self.assertTrue(req_files)
            req_text = req_files[0].read_text(encoding='utf-8')
            self.assertIn('enrich-images', req_text)
            self.assertIn('Parallel Subagent Orchestration', req_text)
            self.assertIn('promptSources', req_text)
            self.assertIn('Umeko DAILY', req_text)

        # Scheduled tasks widget shortcut + scheduling prompt generation
        plugins = self.backend.desktopPlugins
        with patch.object(plugins, 'enabled', return_value=True), \
             patch.object(plugins, 'openPage', return_value=True) as open_page:
            self.assertTrue(study.openBriefingScheduleWidget())
            open_page.assert_called_once_with('scheduled-tasks')

        with patch.object(plugins, 'enabled', return_value=False), \
             patch.object(study, '_notify') as notify:
            self.assertFalse(study.openBriefingScheduleWidget())
            notify.assert_called_once()

        # Auto-09:30 daily schedule on instance creation + toggle + edit via native scheduled-tasks IPC
        calls = []
        def fake_call_for(identifier, method, raw, **kwargs):
            req_id = f'req-{len(calls) + 1}'
            calls.append((identifier, method, json.loads(raw)))
            return req_id

        with patch.object(plugins, 'enabled', return_value=True), \
             patch.object(plugins, 'synchronize'), \
             patch.object(plugins, 'call_for', side_effect=fake_call_for):
            # Activation auto-registers daily 09:30 enabled schedule
            study._on_instance()
            self.assertEqual(len(calls), 1)
            ident, method, payload = calls[0]
            self.assertEqual((ident, method), ('scheduled-tasks', 'create'))
            self.assertEqual(payload['schedule'], {'frequency': 'daily', 'local_time': '09:30'})
            self.assertTrue(payload['enabled'])
            self.assertEqual(payload['target'], 'main')

            # Plugin response persists task_id and prevents duplicates on re-entry
            study._on_briefing_schedule_response('req-1', {'ok': True, 'result': {'task_id': 't-0930', 'next_label': '2026-12-20 09:30:00 CST'}})
            sched = study.briefingSchedule
            self.assertTrue(sched['enabled'] and sched['initialized'])
            self.assertEqual(sched['local_time'], '09:30')
            self.assertEqual(sched['task_id'], 't-0930')
            study._on_instance()
            self.assertEqual(len(calls), 1)

            # Invalid time rejected
            self.assertFalse(study.scheduleBriefing('daily', '25:99', 'daily_broadsheet'))
            self.assertEqual(len(calls), 1)

            # Toggle OFF disables existing timer
            self.assertTrue(study.toggleBriefingSchedule(False))
            self.assertEqual(calls[-1][1], 'disable')
            self.assertEqual(calls[-1][2], {'task_id': 't-0930'})

            # Edit schedule updates same task_id via save
            self.assertTrue(study.scheduleBriefing('weekdays', '08:30', 'quick_flash'))
            self.assertEqual(calls[-1][1], 'save')
            self.assertEqual(calls[-1][2]['task_id'], 't-0930')
            self.assertEqual(calls[-1][2]['schedule'], {'frequency': 'weekly', 'weekdays': ['mon', 'tue', 'wed', 'thu', 'fri'], 'local_time': '08:30'})

    def test_cowork_instance_session_count_prune_and_draft_discard(self):
        # Creating a Coworker instance immediately materializes a valid persisted Pi v3 session
        self.assertEqual(self.cowork.saveInstance('', 'briefing', '早报有会话', str(self.root)), '')
        by_name = {row['name']: row for row in self.cowork.instances}
        active_id = by_name['早报有会话']['id']
        self.assertEqual(by_name['早报有会话']['sessionCount'], 1)
        created = next(s for s in self.backend._sessions if s.get('cowork') == active_id)
        self.assertEqual(created['title'], '早报有会话')
        jsonl_path = Path(created['file'])
        self.assertTrue(jsonl_path.is_file())
        lines = [json.loads(line) for line in jsonl_path.read_text(encoding='utf-8').splitlines() if line.strip()]
        self.assertEqual(lines[0]['type'], 'session')
        self.assertEqual(lines[0]['version'], 3)
        self.assertEqual(lines[0]['id'], created['id'])
        self.assertEqual(lines[1]['type'], 'session_info')
        self.assertEqual(lines[1]['name'], '早报有会话')
        from app.transcripts import preview
        messages, tree = preview(str(jsonl_path))
        self.assertEqual(messages, [])
        self.assertEqual(tree, [])
        self.assertTrue(any(r['kind'] == 'session' and r['id'] == created['id'] for r in self.cowork.rows))

        # Legacy empty instances (0 sessions) show sessionCount == 0, support draft discard and pruneEmptyInstances
        empty1_id = self.cowork.newRoleId()
        empty2_id = self.cowork.newRoleId()
        self.cowork.profiles[empty1_id] = self.cowork._instance(empty1_id, 'briefing', ('早报空1', '早报空1'), str(self.root))
        self.cowork.profiles[empty2_id] = self.cowork._instance(empty2_id, 'briefing', ('早报空2', '早报空2'), str(self.root))
        self.cowork.refresh_rows()
        by_name = {row['name']: row for row in self.cowork.instances}
        self.assertEqual(by_name['早报空1']['sessionCount'], 0)
        self.assertEqual(by_name['早报空2']['sessionCount'], 0)

        self.cowork.openRole(empty1_id)
        self.cowork.refresh_rows()
        self.assertTrue(any(r['kind'] == 'coworkDraft' and r['id'] == empty1_id for r in self.cowork.rows))
        self.cowork.discardDraft(empty1_id)
        self.assertFalse(any(r['kind'] == 'coworkDraft' and r['id'] == empty1_id for r in self.cowork.rows))

        removed = self.cowork.pruneEmptyInstances()
        self.assertEqual(removed, 2)
        remaining_ids = {row['id'] for row in self.cowork.instances}
        self.assertEqual(remaining_ids, {active_id})


if __name__ == '__main__':
    unittest.main()
