import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from app.data_location import IDENTITY_FILE, LOCATION_FILE, move_data, resolve_data_location, write_marker
from app.message_attachments import attachment_prompt, split_attachments
from app.storage import Store


class DataLocationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.anchor = self.root / 'default'
        self.target = self.root / '独立 data'
        self.target.mkdir()
        self.install = self.root / 'program'
        self.install.mkdir()
        self.workspace = self.anchor / 'workspace'
        self.workspace.mkdir(parents=True)
        self.session = self.anchor / 'pi/sessions/chat.jsonl'
        self.session.parent.mkdir(parents=True)
        self.session_body = {'type': 'message', 'message': {'content': [
            {'type': 'text', 'text': 'Keep ' + str(self.workspace)},
            {'type': 'toolCall', 'arguments': {'path': str(self.workspace / 'report.txt')}},
        ]}}
        attachment = {'type': 'message', 'message': {'role': 'user', 'content': [
            {'type': 'text', 'text': attachment_prompt('Keep my draft', [
                {'kind': 'file', 'path': str(self.workspace / 'report.txt')}])},
        ]}}
        self.session.write_text(json.dumps({'type': 'session', 'cwd': str(self.workspace)}) + '\n'
                                + json.dumps(self.session_body) + '\n' + json.dumps(attachment) + '\n', encoding='utf-8')
        (self.workspace / 'report.txt').write_bytes(b'unchanged report')
        (self.workspace / 'runtime-helper.exe').write_bytes(b'owned runtime file fixture')
        self.external = self.root / 'external'
        self.external.mkdir()
        (self.external / 'kept.txt').write_text('outside', encoding='utf-8')
        self.store = Store(self.anchor)
        self.store.data.update(workspace=str(self.workspace), projects=[
            {'path': str(self.workspace), 'name': 'Managed'},
            {'path': str(self.external), 'name': 'External'},
        ], theme='dark')
        self.store.save()
        (self.anchor / 'sessions.json').write_text(json.dumps([
            {'file': str(self.session), 'workspace': str(self.workspace)}]), encoding='utf-8')
        with sqlite3.connect(self.anchor / 'tasks.sqlite3') as db:
            db.execute('CREATE TABLE attempts (cwd TEXT, session_file TEXT)')
            db.execute('INSERT INTO attempts VALUES (?, ?)', (str(self.workspace), str(self.session)))
        db.close()

    def move(self, target=None, progress=lambda *_: None):
        return move_data(resolve_data_location(self.anchor), target or self.target, self.install, progress)

    def test_move_reopen_and_return_to_default_preserve_managed_data(self):
        progress = []
        self.assertTrue(self.move(progress=lambda *state: progress.append(state)))
        self.assertIn(('verifying', .92), progress)
        self.assertEqual([path.name for path in self.anchor.iterdir()], [LOCATION_FILE])
        self.assertEqual(resolve_data_location(self.anchor).directory, self.target)
        self.assertEqual((self.target / 'workspace/report.txt').read_bytes(), b'unchanged report')
        self.assertEqual((self.target / 'workspace/runtime-helper.exe').read_bytes(), b'owned runtime file fixture')
        pointer = json.loads((self.anchor / LOCATION_FILE).read_text(encoding='utf-8'))
        identity = json.loads((self.target / IDENTITY_FILE).read_text(encoding='utf-8'))
        self.assertEqual(pointer['id'], identity['id'])
        with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(self.anchor)}):
            fresh_store = Store()
            self.assertEqual(fresh_store.directory, self.target)
            self.assertEqual(fresh_store.data['theme'], 'dark')
            self.assertEqual(fresh_store.data['projects'][1]['path'], str(self.external))
        rows = [json.loads(line) for line in (self.target / 'pi/sessions/chat.jsonl').read_text().splitlines()]
        self.assertEqual(rows[0]['cwd'], str(self.target / 'workspace'))
        content = rows[1]['message']['content']
        self.assertEqual(content[0]['text'], self.session_body['message']['content'][0]['text'])
        self.assertEqual(content[1]['arguments']['path'], str(self.target / 'workspace/report.txt'))
        text, attached = split_attachments(rows[2]['message']['content'][0]['text'])
        self.assertEqual((text, attached[0]['path']), ('Keep my draft', str(self.target / 'workspace/report.txt')))
        with sqlite3.connect(self.target / 'tasks.sqlite3') as db:
            self.assertEqual(db.execute('SELECT cwd, session_file FROM attempts').fetchone(),
                             (str(self.target / 'workspace'), str(self.target / 'pi/sessions/chat.jsonl')))
        db.close()
        self.assertTrue(self.move(self.anchor))
        self.assertFalse((self.anchor / LOCATION_FILE).exists())
        self.assertEqual(resolve_data_location(self.anchor).directory, self.anchor)
        self.assertEqual(list(self.target.iterdir()), [])
        self.assertEqual((self.workspace / 'report.txt').read_bytes(), b'unchanged report')
        self.assertEqual(Store(self.anchor).data['theme'], 'dark')

    def test_unavailable_or_unverified_target_falls_back_without_overwriting_it(self):
        self.assertTrue(self.move())
        parked = self.target.with_name('disconnected')
        self.target.rename(parked)
        with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(self.anchor)}):
            fallback = Store()
        self.assertEqual(fallback.directory, self.anchor)
        self.assertEqual(fallback.location.unavailable, str(self.target))
        self.assertTrue((self.anchor / 'settings.json').is_file())
        wrong_identity = self.target
        wrong_identity.mkdir()
        (wrong_identity / 'settings.json').write_text('{"other": true}', encoding='utf-8')
        self.assertEqual(resolve_data_location(self.anchor).directory, self.anchor)
        self.assertEqual((wrong_identity / 'settings.json').read_text(), '{"other": true}')
        self.assertEqual((parked / 'workspace/report.txt').read_bytes(), b'unchanged report')

    def test_failed_validation_or_activation_keeps_source_and_destination(self):
        occupied = self.target / 'unrelated.txt'
        occupied.write_text('existing target', encoding='utf-8')
        with self.assertRaises(ValueError):
            self.move()
        self.assertEqual(occupied.read_text(), 'existing target')
        occupied.unlink()
        def cannot_activate(path, value):
            if path.name == LOCATION_FILE:
                raise OSError('unwritable marker')
            write_marker(path, value)
        with patch('app.data_location.write_marker', side_effect=cannot_activate):
            with self.assertRaises(OSError):
                self.move()
        self.assertEqual(resolve_data_location(self.anchor).directory, self.anchor)
        self.assertEqual((self.workspace / 'report.txt').read_bytes(), b'unchanged report')
        self.assertEqual(list(self.target.iterdir()), [])

    def test_missing_folder_and_ancestors_require_creation_consent(self):
        target = self.root / 'new parent' / '新目录' / 'profile'
        with self.assertRaisesRegex(ValueError, '目标目录不存在'):
            self.move(target)
        self.assertFalse(target.parent.parent.exists())
        self.assertTrue((self.workspace / 'report.txt').is_file())
        self.assertTrue(move_data(resolve_data_location(self.anchor), target, self.install,
                                  lambda *_: None, create_missing=True))
        self.assertEqual(resolve_data_location(self.anchor).directory, target)
        self.assertEqual((target / 'workspace/report.txt').read_bytes(), b'unchanged report')

    def test_creation_does_not_replace_a_file_in_the_parent_chain(self):
        file = self.root / 'parent'
        file.write_text('keep me', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '无法创建目标目录'):
            move_data(resolve_data_location(self.anchor), file / 'subfolder' / 'profile',
                      self.install, lambda *_: None, create_missing=True)
        self.assertEqual(file.read_text(encoding='utf-8'), 'keep me')
        self.assertEqual(resolve_data_location(self.anchor).directory, self.anchor)

    def test_external_links_are_preserved_and_source_never_follows_them(self):
        link = self.workspace / 'external'
        try:
            link.symlink_to(os.path.relpath(self.external, link.parent), target_is_directory=True)
        except OSError as error:
            self.skipTest(str(error))
        self.assertTrue(self.move())
        self.assertTrue((self.target / 'workspace/external').is_symlink())
        self.assertEqual((self.target / 'workspace/external').resolve(), self.external)
        self.assertEqual((self.external / 'kept.txt').read_text(), 'outside')
