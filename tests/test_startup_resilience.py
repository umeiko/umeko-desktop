"""Regression tests for startup resilience against incompatible legacy data and native fallbacks."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import native_core, native_diagnostics, pet_voice, transcript_worker, transcripts
from app.api_keys import KeyCatalog
from app.platform_support import normalize_projects
from app.storage import Store
from app.transcript_index import TranscriptRepository


class StartupResilienceTests(unittest.TestCase):
    def tearDown(self):
        native_core.reset_cache()
        pet_voice.reset_cache()
        transcript_worker.reset_worker()
        native_diagnostics.reset()

    def test_store_recovers_from_corrupt_settings_and_preserves_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / 'settings.json').write_text('{not valid json', encoding='utf-8')
            store = Store(directory)
            self.assertEqual(store.data['theme'], 'white')
            backups = list(directory.glob('settings.corrupt-*.json'))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_text(encoding='utf-8'), '{not valid json')

    def test_store_recovers_from_unreadable_credentials_and_malformed_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            broken = {
                'password': 'corrupt-dpapi-blob',
                'server': {'keys': ['bad-row', {'id': 'k1', 'digest': 'not-hex'}, {'id': 'k2', 'digest': 'aa' * 32}]},
                'agent': None,
                'ui': 'invalid',
                'sessionMeta': {'ok': {'pinned': True}, 'bad': 'not-a-dict'},
                'projects': ['not-a-dict', {'id': 'p1', 'path': 'bad\x00path'}, {'id': 'p2', 'path': str(directory)}],
                'removedProjects': [123, 'abc'],
                'providers': [
                    'not-a-dict',
                    {'name': 'missing-id'},
                    {'id': 'prov1', 'name': 'Provider 1', 'key': 'bad-dpapi-blob'},
                ],
            }
            (directory / 'settings.json').write_text(json.dumps(broken), encoding='utf-8')
            with patch('app.storage.protect', side_effect=OSError('DPAPI decrypt failed')):
                store = Store(directory)
            self.assertEqual(store.data['password'], '')
            self.assertEqual(len(store.data['providers']), 1)
            self.assertEqual(store.data['providers'][0]['id'], 'prov1')
            self.assertEqual(store.data['providers'][0]['key'], '')
            self.assertEqual(store.data['sessionMeta'], {'ok': {'pinned': True}})
            self.assertEqual([k['id'] for k in store.data['server']['keys']], ['k2'])
            catalog = KeyCatalog(store.data['server']['keys'] + ['junk', {'id': 'x', 'digest': 'zz'}])
            self.assertEqual(list(catalog.usage().keys()), ['k2'])

    def test_load_sessions_sanitizes_incompatible_elements_and_preserves_valid_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            raw_sessions = [
                None,
                123,
                'legacy-string',
                {'title': 'missing id'},
                {'id': '', 'title': 'empty id'},
                {'id': 's1', 'title': 42, 'workspace': ['bad'], 'file': 'ok\x00bad', 'cowork': 99, 'history': 'not-list'},
                {'id': 's1', 'title': 'duplicate id should be skipped'},
                {'id': 's2', 'title': 'Valid Session', 'workspace': str(directory), 'file': str(directory / 'a.jsonl')},
            ]
            (directory / 'sessions.json').write_text(json.dumps(raw_sessions), encoding='utf-8')
            store = Store(directory)
            sessions = store.load_sessions()
            self.assertEqual([s['id'] for s in sessions], ['s1', 's2'])
            self.assertEqual(sessions[0]['title'], '42')
            self.assertEqual(sessions[0]['workspace'], '')
            self.assertEqual(sessions[0]['file'], '')
            self.assertNotIn('cowork', sessions[0])
            self.assertNotIn('history', sessions[0])

    def test_load_sessions_recovers_from_corrupt_json_with_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / 'sessions.json').write_text('{"not": "a list"}', encoding='utf-8')
            store = Store(directory)
            self.assertEqual(store.load_sessions(), [])
            self.assertEqual(len(list(directory.glob('sessions.corrupt-*.json'))), 1)

    def test_normalize_projects_skips_malformed_entries(self):
        data = {
            'projects': [None, 42, {'id': 'a', 'path': 123}, {'id': 'b', 'path': 'x\x00y'}],
            'activeProject': 999,
            'removedProjects': 'not-list',
        }
        changed = normalize_projects(data)
        self.assertTrue(changed)
        self.assertEqual(data['activeProject'], '')
        self.assertEqual(data['removedProjects'], [])
        self.assertEqual(len(data['projects']), 2)

    def test_transcripts_and_python_index_handle_incompatible_legacy_elements(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            jsonl = directory / 'legacy.jsonl'
            lines = [
                json.dumps({'type': 'session', 'version': 3, 'id': 'sess-1', 'cwd': str(directory)}),
                'null',
                '123',
                '["unexpected array"]',
                json.dumps({'type': 'context_edit', 'id': 'ce1', 'parentId': None, 'replacement': None}),
                json.dumps({'type': 'message', 'id': 'm0', 'parentId': 'ce1', 'message': None}),
                json.dumps({
                    'type': 'message', 'id': 'm1', 'parentId': 'm0',
                    'message': {
                        'role': 'user',
                        'content': ['str-item', None, {'type': 'text', 'text': None}, {'type': 'text', 'text': 'HTTP:不通'}],
                    },
                }),
                json.dumps({
                    'type': 'message', 'id': 'm2', 'parentId': 'm1',
                    'message': {
                        'role': 'assistant',
                        'content': [
                            {'type': 'thinking', 'thinking': None},
                            {'type': 'toolCall', 'id': 'tc1'},  # missing name
                            {'type': 'toolCall', 'id': 'tc2', 'name': 'read', 'arguments': 'not-a-dict'},
                            {'type': 'text', 'text': '已处理'},
                        ],
                    },
                }),
                json.dumps({
                    'type': 'message', 'id': 'm3', 'parentId': 'm2',
                    'message': {'role': 'bashExecution', 'command': None, 'output': None, 'exitCode': 0},
                }),
            ]
            jsonl.write_text('\n'.join(lines) + '\n', encoding='utf-8')

            messages, _tree = transcripts.preview(jsonl)
            self.assertGreaterEqual(len(messages), 2)
            self.assertEqual(messages[0]['text'], 'HTTP:不通')
            self.assertEqual(messages[1]['text'], '已处理')
            self.assertEqual(messages[1]['tools'][0]['name'], 'read')

            with patch.dict(os.environ, {'UMEKO_DISABLE_TRANSCRIPT_WORKER': '1'}):
                transcript_worker.reset_worker()
                repo = TranscriptRepository(directory / 'cache')
                snapshot = repo.open(jsonl)
                self.assertGreaterEqual(snapshot.count, 2)
                page = snapshot.page(0)
                self.assertTrue(any('HTTP:不通' in row.get('text', '') for row in page.values()))

    def test_native_diagnostics_reports_fallbacks_and_debug_text(self):
        with patch.dict(os.environ, {
            'UMEKO_DISABLE_NATIVE_CORE': '1',
            'UMEKO_DISABLE_TRANSCRIPT_WORKER': '1',
            'UMEKO_DISABLE_PET_SPEECH': '1',
        }):
            native_core.reset_cache()
            pet_voice.reset_cache()
            transcript_worker.reset_worker()
            native_diagnostics.reset()

            self.assertFalse(native_core.available())
            self.assertFalse(pet_voice.available())
            self.assertIsNone(transcript_worker.find_executable())

            fallbacks = {row['id']: row for row in native_diagnostics.fallbacks(probe=False)}
            self.assertIn('umeko-core', fallbacks)
            self.assertIn('transcript-worker', fallbacks)
            self.assertIn('pet-speech', fallbacks)

            report = native_diagnostics.debug_report({'name': 'Umeko', 'version': '0.9.1', 'commit': 'abc123', 'buildPlatform': 'win', 'buildType': 'source', 'builtAt': 'now'}, probe=False)
            self.assertIn('umeko-core', report)
            self.assertIn('transcript-worker', report)
            self.assertIn('pet-speech', report)
            self.assertIn('UMEKO_DISABLE_NATIVE_CORE=1', report)


if __name__ == '__main__':
    unittest.main()
