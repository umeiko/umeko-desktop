from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app.workbench import (
    Workbenches, allowed_widget, built_in, check_id, install, parse_manifest, save_scope,
    card_manifest, card_tasks, catalog_key, select_widgets, snapshot, snapshot_data,
)
from app.workbench_presets import builder_board, presets, team_tasks


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / 'template'
        self.source.mkdir()
        self.manifest = dict(apiVersion=1, id='writer', name='写作', systemPrompt='Help me write.',
                             tools=['read'], widgets=['file-tree', 'terminal'], openWidget='file-tree')
        (self.source / 'workbench.json').write_text(json.dumps(self.manifest), encoding='utf-8')
        (self.source / 'Main.qml').write_text('import QtQuick\nItem { required property var sdk }', encoding='utf-8')

    def test_starter_messages_are_short_and_teach_the_next_step(self):
        for english in (False, True):
            service = SimpleNamespace(starters=presets(english), _start=Mock(return_value=True),
                                      b=SimpleNamespace(language='en' if english else 'zh'))
            self.assertEqual([p['id'] for p in service.starters], ['development', 'office', 'finance'])
            for board in service.starters:
                self.assertEqual(len({t['id'] for t in board['tasks']}), 6)
                for task in board['tasks']:
                    self.assertTrue(Workbenches.startTask(service, board['id'], task['id'], ''))
                    label, message = service._start.call_args.args
                    self.assertEqual(label, task['name'])
                    self.assertTrue(message.startswith(task['prompt']))
                    self.assertLess(len(message), 270 if english else 100)
                    self.assertIn('Umeko', message)
                    self.assertIn('file or folder' if english else '文件或文件夹', message)
                    self.assertIn('example' if english else '示例', message)
                self.assertTrue(Workbenches.startTask(service, board['id'], '', '  my own request  '))
                label, message = service._start.call_args.args
                self.assertEqual(label, board['name'])
                self.assertTrue(message.startswith(board['role']) and message.endswith('my own request'))

    def test_collaboration_uses_a_plain_chat_for_each_builtin_page(self):
        for english in (False, True):
            service = SimpleNamespace(teamTasks=team_tasks(english), _start=Mock(return_value=True))
            self.assertEqual(set(service.teamTasks), {'development', 'office', 'finance', 'builder'})
            for key, task in service.teamTasks.items():
                self.assertTrue(Workbenches.startTask(service, key, 'team', ''))
                service._start.assert_called_with(task['name'], task['prompt'], starter=key)
                for phrase in (('two parallel subagents', 'task cards', 'both results', 'file or folder', 'example')
                               if english else ('多智能体协同', '委派两个子智能体并行', '任务卡', '等双方完成', '文件或文件夹', '示例')):
                    self.assertIn(phrase, task['prompt'])
                self.assertIn(task['description'], task['prompt'])
            self.assertFalse(Workbenches.startTask(service, 'custom', 'team', ''))
            service.teamTasks = {}
            self.assertFalse(Workbenches.startTask(service, 'office', 'team', ''))

    def test_invalid_starter_does_not_open_a_chat(self):
        service = SimpleNamespace(starters=presets(False), _start=Mock())
        for key, task, text in [('../office', '', 'hello'), ('office', 'website', ''), ('office', '', '   ')]:
            self.assertFalse(Workbenches.startTask(service, key, task, text))
        service._start.assert_not_called()

    def test_same_second_starters_create_distinct_plain_chats(self):
        store = SimpleNamespace(default_workspace=self.root, data={'selectedModel': 'test'})
        backend = Mock(store=store, kernelBusy=False, sessionFiles=SimpleNamespace(busy=False))
        backend._new_view.side_effect = lambda path: SimpleNamespace(workspace=path, workbench={})
        service = SimpleNamespace(b=backend, launched=Mock())
        with patch('app.workbench.datetime') as clock:
            clock.now.return_value = datetime(2026, 1, 2, 3, 4, 5)
            for _ in range(2):
                Workbenches._start(service, '写周报', 'hello')
        views = [call.args[0] for call in backend._activate.call_args_list]
        self.assertEqual(len({v.workspace for v in views}), 2)
        for view in views:
            self.assertTrue(Path(view.workspace).is_dir())
            self.assertEqual(Path(view.workspace).parent, self.root.resolve() / 'workbenches')
            self.assertEqual(view.workbench, {})
        self.assertEqual(backend.send.call_count, 2)

    def test_card_roundtrip_and_scoped_native_card(self):
        for row in [*presets(False), builder_board(False)]:
            manifest = card_manifest(dict(row, style=row['id']))
            spec, _ = snapshot_data({'workbench.json': json.dumps(manifest).encode()})
            self.assertEqual(catalog_key(spec), 'card:' + row['id'])
            self.assertEqual(card_tasks(spec), row['tasks'])
            self.assertFalse(spec['tools'] or spec['widgets'] or spec['skills'] or spec['mcpServers'])
            self.assertTrue(manifest['replaceBuiltin'])
        manifest = dict(self.manifest, actions={'run': 'go'}, card={'tasks': [{'action': 'run', 'name': 'Start'}]})
        spec = parse_manifest(json.dumps(manifest))
        self.assertEqual(card_tasks(spec)[0]['prompt'], 'go')
        self.assertEqual(spec['widgets'], self.manifest['widgets'])

    def test_card_rejects_ambiguous_actions_code_and_bad_assets(self):
        task = dict(action='read', name='阅读')
        manifest = dict(apiVersion=1, mode='card', id='books', name='书架',
                        actions={'read': '阅读'}, card=dict(tasks=[task]))
        for change in [dict(id='office'), dict(tools=['read']), dict(systemPrompt='test'),
                       dict(actions={'team': 'test', 'read': '阅读'}), dict(actions={}),
                       dict(card=dict(tasks=[task, task])), dict(card=dict(tasks=[task], image='../cover.png'))]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                parse_manifest(json.dumps({**manifest, **change}))
        manifest['card']['image'] = 'cover.png'
        raw = {'workbench.json': json.dumps(manifest).encode()}
        with self.assertRaises(ValueError):
            snapshot_data(raw)
        raw['cover.png'] = b'cover'
        self.assertEqual(snapshot_data(raw)[0]['id'], 'books')
        with self.assertRaises(ValueError):
            snapshot_data({**raw, 'Main.qml': b'code'})

    def test_invalid_identifier(self):
        for identifier in (None, 'a/b', '..', 'a:b', 'NUL', 'con', 'com2', 'a\\b', 'a' * 49):
            with self.subTest(identifier=identifier), self.assertRaises(ValueError):
                check_id(identifier)

    def test_invalid_manifest(self):
        for change in (dict(id='builder'), dict(apiVersion=True), dict(unknown='key'), dict(systemPrompt='   '),
                       dict(openWidget='undeclared'), dict(actions={'run': ''}), dict(tools=['read', 'read']),
                       dict(widgets=['../src']), dict(skills=['demo'], tools=[]), dict(tools=['mcp__a__test']),
                       dict(mcpServers={'bad': {'url': 'http://example.test', 'tools': ['test']}}),
                       dict(mcpServers={'bad': {'command': 'node', 'env': {}, 'tools': ['test']}})):
            with self.subTest(change=change), self.assertRaises(ValueError):
                parse_manifest(json.dumps({**self.manifest, **change}))

    def test_missing_or_unsupported_input(self):
        page = self.source / 'Main.qml'
        page.write_text('Item {}')
        with self.assertRaisesRegex(ValueError, 'required property'):
            snapshot(self.source)
        page.write_text('Item { required property var sdk }')
        (self.source / 'workbench.json').write_text(json.dumps({**self.manifest, 'skills': ['missing']}))
        with self.assertRaisesRegex(ValueError, 'Skill'):
            snapshot(self.source)
        (self.source / 'mcp.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'Unsupported'):
            snapshot(self.source)

    def test_snapshot_pins_reviewed_bytes_and_private_mcp(self):
        self.manifest['mcpServers'] = {'notes': {'command': 'note-server', 'tools': ['search']}}
        (self.source / 'workbench.json').write_text(json.dumps(self.manifest))
        config, data = snapshot(self.source)
        page = self.source / 'Main.qml'
        page.write_text('Item { required property var sdk; property bool changed: true }')
        version = install(self.root / 'packages', config, data)
        bundle = self.root / 'packages' / version
        self.assertEqual((bundle / 'Main.qml').read_bytes(), data['Main.qml'])
        self.assertNotEqual(version, snapshot(self.source)[0]['version'])
        self.assertEqual(version, install(self.root / 'packages', config, data))
        self.assertEqual(json.loads((bundle / 'mcp.json').read_text()),
                         {'mcpServers': {'notes': {'command': 'note-server'}}})

    def test_explicit_empty_scope_and_legacy_session(self):
        profile = built_in(False)
        record = SimpleNamespace(workbench=select_widgets(profile, ['missing']))
        self.assertFalse(allowed_widget(record, 'file-tree'))
        self.assertTrue(allowed_widget(SimpleNamespace(), 'file-tree'))
        meta = {}
        save_scope(record, meta)
        fake = SimpleNamespace(profile=lambda version: profile)
        self.assertEqual(Workbenches.restore(fake, meta)['widgets'], [])
        meta['workbenchWidgets'] = ['terminal', 'file-tree']
        self.assertEqual(Workbenches.restore(fake, meta)['widgets'], ['file-tree'])
        self.assertEqual(Workbenches.restore(fake, {}), {})
        self.assertIn('git-viewer', profile['widgets'])

    def test_unavailable_profile_cannot_fall_back_to_unrestricted_tools(self):
        record = SimpleNamespace(workbench={'unavailable': True})
        self.assertFalse(allowed_widget(record, 'terminal'))
        with self.assertRaises(RuntimeError):
            Workbenches.configure(None, record, {}, {})


if __name__ == '__main__':
    unittest.main()
