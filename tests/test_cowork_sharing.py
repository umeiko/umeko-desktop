"""Community templates only transfer explicitly shareable role data."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication

from app.controller import Controller
from app.cowork_sharing import MAX_SIZE, PORTABLE_TOOLS
from app.storage import Store

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / 'examples/coworkers/weekly.coworker.json'


class CoworkSharingTests(unittest.TestCase):
    def test_code_navigation_is_portable(self):
        self.assertTrue({'symbol_outline', 'find_references'} <= PORTABLE_TOOLS)

    def setUp(self):
        self.app = QCoreApplication.instance() or QCoreApplication([])
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        env = patch.dict(os.environ, UMEKO_DATA_DIR=str(self.base / 'profile'),
                         PI_CODING_AGENT_DIR=str(self.base / 'agent'), PI_OFFLINE='1', UMEKO_LANGUAGE='zh')
        env.start()
        self.addCleanup(env.stop)
        store = Store()
        store.data['agent']['agentDir'] = str(self.base / 'agent')
        store.data['desktop']['coworkEnabled'] = True
        store.save()
        self.backend = Controller(ROOT)
        self.addCleanup(self.backend.close)
        self.c = self.backend.cowork
        self.share = self.c.sharing
        self.errors, self.previews = [], []
        self.share.ready.connect(self.previews.append)
        self.share.failed.connect(self.errors.append)
        self.path = self.base / 'my.coworker.json'

    def preview(self, mode='file', value=None, *, valid=True):
        self.errors.clear()
        self.previews.clear()

        def run(job, work):
            try:
                result = {'ok': True, 'value': work()}
            except Exception as exc:
                result = {'ok': False, 'value': str(exc)}
            self.backend.jobDone.emit(job, result)

        with patch.object(self.backend, '_job', side_effect=run):
            self.share.preview(mode, value or self.path.as_uri())
        if valid:
            self.assertFalse(self.errors)
            return self.previews[0]
        self.assertTrue(self.errors)
        self.assertFalse(self.previews)
        self.assertFalse(self.share.contents())

    def test_builder_round_trip_and_private_data(self):
        c = self.c
        config = c.typeDetails('')
        config['name'] = '周报'
        config['subagents'][0]['model'] = 'private-model'
        config['tools'] += ['mcp__notes__list', 'local_plugin']
        original = c.saveType(json.dumps(config))
        role = c.categories[original]
        role['toolOwners'] = {'local_plugin': '/private/plugin.js', 'mcp__notes__list': 'cowork:mcp:notes'}
        role['subagents'][0]['toolOwners'] = {'read': '/private/plugin.js'}
        mcp = c._mcp_directory(original)
        mcp.mkdir(parents=True)
        (mcp / 'mcp.json').write_text('{"token":"PRIVATE_TOKEN"}')
        info = self.preview('export', original)
        self.assertEqual(info['requirements'], ['local_plugin', 'mcp__notes__list'])
        self.assertTrue(self.share.exportFile(self.path.as_uri()))
        text = self.path.read_text(encoding='utf-8')
        self.assertIn('update_plan', json.loads(text)['role']['tools'])
        for value in (original, 'toolOwners', 'private-model', 'PRIVATE_TOKEN', 'plugin.js', str(self.base)):
            self.assertNotIn(value, text)
        self.assertEqual(self.preview()['name'], '周报 (2)')
        copy = self.share.install()
        self.assertNotEqual(copy, original)
        self.assertEqual(c.categories[copy]['widget'], role['widget'])
        self.assertEqual(c.categories[copy]['tools'], role['tools'][:-2])
        self.assertEqual(c.categories[copy]['subagents'][0]['model'], '')
        self.assertFalse(c._mcp_directory(copy).exists())
        self.assertFalse(c.profiles)
        self.assertNotIn('mcp__notes__list', c.categories[copy]['tools'])
        self.assertFalse(self.share.install())
        self.preview('export', 'study', valid=False)

    def test_snapshot_skill_isolation_reload_and_rollback(self):
        c = self.c
        self.path.write_bytes(EXAMPLE.read_bytes())
        before = set(c.categories)
        snapshot = self.preview()
        self.assertEqual(snapshot['actions'], ['生成周报', '检查遗漏'])
        self.assertFalse(c.registry.exists())
        self.path.write_text('{}')
        with patch.object(c, '_save', side_effect=OSError('No space')):
            self.assertFalse(self.share.install())
        self.assertEqual(set(c.categories), before)
        self.assertFalse(list((c.root / 'skill-library').glob('*')))
        identifier = self.share.install()
        role = c.categories[identifier]
        path = Path(role['skills'][0])
        self.assertTrue(path.is_relative_to(c.root / 'skill-library' / identifier))
        self.assertIn('本周', path.read_text(encoding='utf-8'))
        self.assertEqual(role['name'][0], '周报助手')
        self.assertEqual(c._read_category(json.loads(c.registry.read_text(encoding='utf-8'))['types'][0]), role)
        self.preview('export', identifier)
        self.assertTrue(self.share.exportFile(self.path.as_uri()))
        self.preview()
        second = self.share.install()
        other = Path(c.categories[second]['skills'][0])
        self.assertNotEqual(other, path)
        self.assertEqual(other.read_bytes(), path.read_bytes())
        (other.parent / 'script.py').write_text('PRIVATE_SCRIPT')
        self.assertIn('Skill weekly-review', self.preview('export', second)['requirements'])
        self.assertNotIn('PRIVATE_SCRIPT', self.share.contents())
        self.assertFalse(json.loads(self.share.contents())['documents'])

    def test_selected_library_skill_and_paged_preview(self):
        c = self.c
        config = c.typeDetails('')
        key = c.saveType(json.dumps(config))
        path = c.root / 'skill-library/library-note/SKILL.md'
        path.parent.mkdir(parents=True)
        path.write_text('---\nname: library-note\ndescription: Write notes\n---\n' + '记录一项。\n' * 2100, encoding='utf-8')
        c.categories[key]['skills'] = [str(path)]
        info = self.preview('export', key)
        self.assertGreater(info['pages'], 1)
        self.assertEqual(''.join(self.share.page(i) for i in range(info['pages'])), self.share.contents())
        self.assertIn('library-note', json.loads(self.share.contents())['documents'])

    def test_invalid_data_cannot_install_or_replace_an_existing_role(self):
        before = dict(self.c.categories)
        package = json.loads(EXAMPLE.read_text(encoding='utf-8'))
        base = {**package, 'documents': {}, 'role': {'name': 'test', 'prompt': 'test'}}
        invalid = [{'version': True}, {'version': 99}, {'mcpServers': {}}, {'documents': {'bad': 1}},
                   {'role': {'id': 'study'}}, {'role': {'widget': {'qml': 'import QtQuick'}}},
                   {'role': {'tools': ['mcp__local__write']}}, {'role': {'skills': ['/tmp/SKILL.md']}},
                   {'role': {'skills': ['inline:../outside']}, 'documents': {'../outside': 'file'}},
                   {'role': {'subagents': [{'model': 'external'}]}}, {'role': {'tools': ['unknown']}},
                   {'role': {'widget': {'actions': [{'id': 'go'}]}}}]
        for change in invalid:
            with self.subTest(change=change):
                row = {**base, **change, 'role': {**base['role'], **change.get('role', {})}}
                self.path.write_text(json.dumps(row), encoding='utf-8')
                self.preview(valid=False)
                self.assertFalse(self.share.install())
        for raw in (b'\xff', b'{' * 2048, b' ' * (MAX_SIZE + 1), b'{"format":"a","format":"b"}'):
            self.path.write_bytes(raw)
            self.preview(valid=False)
        self.assertEqual(self.c.categories, before)
        self.assertFalse(self.c.registry.exists())

    def test_cancel_discards_late_result_and_git_staging(self):
        source = self.base / 'staging'
        source.mkdir()
        (source / 'coworker.json').write_text(json.dumps({
            'format': 'umeko.coworker', 'version': 1, 'role': {'name': 'role', 'prompt': 'p'}}))
        with patch.object(self.backend, '_job') as job:
            self.share.preview('git', 'https://example.org/team.git#v1')
        token, work = job.call_args.args
        with patch('app.git_install.clone_git_source', return_value=(source, source, 'aa' * 20, 'url')) as fetch:
            value = work()
        self.assertFalse(source.exists())
        self.share.cancel()
        self.assertTrue(fetch.call_args.kwargs['cancel'].is_set())
        self.backend.jobDone.emit(token, {'ok': True, 'value': value})
        self.assertFalse(self.previews)
        self.assertFalse(self.share.install())

    def test_optional_mcp_and_widget_across_profiles(self):
        from app.cowork_share_mcp import prefix

        example = EXAMPLE.parent / 'serial/serial.coworker.json'
        source = json.loads(example.read_text(encoding='utf-8'))
        self.path.write_bytes(example.read_bytes())
        c = self.c
        info = self.preview()
        self.assertEqual(info['sections'], ['设备排查', '设备资料', '排查报告'])
        self.assertEqual(info['mcp'][0]['source'], 'uvx --from umeko-serial-mcp start-serial-mcp')
        without = self.share.install()
        self.assertFalse(c._mcp_directory(without).exists())
        self.assertEqual(c.categories[without]['tools'], ['read', 'write'])
        self.preview()
        with patch.object(c, '_save', side_effect=OSError('No space')):
            self.assertFalse(self.share.install({'serial-mcp': {}}))
        self.assertFalse(list((c.root / 'mcp').glob('*')))
        self.assertFalse(self.share.install({'undeclared': {}}))
        first = self.share.install({'serial-mcp': {}})
        self.assertTrue(first)
        tool = prefix('serial-mcp') + 'list_ports'
        before = c.categories[first]
        self.assertEqual(before['toolOwners'][tool], 'cowork:mcp:serial-mcp')
        config = c._mcp_directory(first) / 'mcp.json'
        self.assertEqual(json.loads(config.read_text())['mcpServers'], source['mcpServers'])
        self.preview('export', first)
        self.assertTrue(self.share.exportFile(self.path.as_uri()))
        exported = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertNotIn(tool, str(exported))
        self.assertEqual(exported['role']['mcpTools'], source['role']['mcpTools'])
        with patch.dict(os.environ, UMEKO_DATA_DIR=str(self.base / 'second-profile'),
                        PI_CODING_AGENT_DIR=str(self.base / 'second-agent')):
            store = Store()
            store.data['desktop']['coworkEnabled'] = True
            store.data['agent']['agentDir'] = os.environ['PI_CODING_AGENT_DIR']
            store.save()
            self.backend = Controller(ROOT)
            self.addCleanup(self.backend.close)
            other = self.backend.cowork
            self.assertNotEqual(other.root, c.root)
            self.share = other.sharing
            self.share.ready.connect(self.previews.append)
            self.share.failed.connect(self.errors.append)
            self.preview()
            copy = self.share.install({'serial-mcp': {}})
            self.assertTrue(copy)
            after = other.categories[copy]
            self.assertEqual(after['widget'], before['widget'])
            self.assertEqual(after['tools'], before['tools'])
            self.assertEqual(after['toolOwners'], before['toolOwners'])
            self.assertNotEqual(after['skills'], before['skills'])
            self.assertEqual(Path(after['skills'][0]).read_bytes(), Path(before['skills'][0]).read_bytes())
            self.assertEqual((other._mcp_directory(copy) / 'mcp.json').read_bytes(), config.read_bytes())

    def test_mcp_recipient_controls_credentials_and_child_grants(self):
        from app.cowork_share_mcp import prefix
        config = self.c.typeDetails('')
        config['name'] = 'Docs'
        key = self.c.saveType(json.dumps(config))
        role = self.c.categories[key]
        for row, tool in ((role, 'search'), (role['subagents'][0], 'summary')):
            name = prefix('notes') + tool
            row['tools'].append(name)
            row['toolOwners'] = {name: 'cowork:mcp:notes'}
        folder = self.c._mcp_directory(key)
        folder.mkdir(parents=True)
        config = {'url': 'https://example.org/mcp', 'headers': {'Authorization': 'Bearer PRIVATE_TOKEN'}}
        (folder / 'mcp.json').write_text(json.dumps({'mcpServers': {'notes': config}}))
        info = self.preview('export', key)
        self.assertEqual(info['mcp'][0]['fields'], ['Authorization'])
        self.assertNotIn('PRIVATE_TOKEN', self.share.contents())
        self.assertTrue(self.share.exportFile(self.path.as_uri()))
        self.preview()
        self.assertFalse(self.share.install({'notes': {}}))
        self.assertFalse(self.share.install({'notes': {'Authorization': '!command'}}))
        copy = self.share.install({'notes': {'Authorization': 'LOCAL_DOCS_KEY'}})
        imported = self.c.categories[copy]
        self.assertEqual(imported['toolOwners'], role['toolOwners'])
        self.assertEqual(imported['subagents'][0]['toolOwners'], role['subagents'][0]['toolOwners'])
        cfg = json.loads((self.c._mcp_directory(copy) / 'mcp.json').read_text())
        self.assertEqual(cfg['mcpServers']['notes']['headers']['Authorization'], 'Bearer ${LOCAL_DOCS_KEY}')
        self.assertNotIn('PRIVATE_TOKEN', str(cfg))
        self.preview('export', copy)
        self.assertNotIn('LOCAL_DOCS_KEY', self.share.contents())

    def test_reject_unsafe_mcp_and_unbound_tools(self):
        role = {'name': 'test', 'prompt': 'test', 'mcpTools': {'notes': ['list']}}
        package = {'format': 'umeko.coworker', 'version': 1, 'role': role}
        for config in ({'command': 'bash', 'args': ['-c', 'echo']},
                       {'command': 'uvx', 'args': ['--from', '/tmp/package', 'serve']},
                       {'command': 'npx', 'args': ['-y', 'package', '--token=secret']},
                       {'command': 'npx', 'args': ['package'], 'env': {'KEY': '${PRIVATE_KEY}'}},
                       {'url': 'https://user:pass@example.org/mcp'},
                       {'url': 'https://example.org/mcp?token=secret'},
                       {'url': 'https://example.org/mcp', 'headers': {'Authorization': '!command'}}):
            self.path.write_text(json.dumps({**package, 'mcpServers': {'notes': config}}))
            self.preview(valid=False)
        self.path.write_text(json.dumps(package))
        self.preview(valid=False)
        self.assertFalse(self.c.registry.exists())
