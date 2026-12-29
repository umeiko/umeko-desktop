import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from app.workbench import (
    Workbenches, allowed_widget, built_in, check_id, install, parse_manifest, save_scope,
    select_widgets, snapshot,
)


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
