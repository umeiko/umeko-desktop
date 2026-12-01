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
            {'id': 'session-1', 'file': str(self.session), 'workspace': str(self.workspace)}]), encoding='utf-8')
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

    def test_task_deliveries_keep_valid_state_and_preserve_real_changes_across_moves(self):
        from app.task_records import TaskStore, versions_of

        unchanged = self.workspace / 'deliverable-ok.txt'
        unchanged.write_bytes(b'delivery-content-alpha')
        tampered = self.workspace / 'deliverable-tampered.txt'
        tampered.write_bytes(b'original-bytes-12345')
        outside = self.external / 'outside-delivery.txt'
        outside.write_bytes(b'external-delivery')

        db_path = self.anchor / 'tasks.sqlite3'
        db_path.unlink(missing_ok=True)
        store = TaskStore(db_path)
        task_id = store.create('Delivery check', 'workspace', str(self.workspace))
        attempt_id = store.begin(task_id, str(self.workspace), 'sess-1', str(self.session), [])
        store.files(attempt_id, 'submitted', 'evt-1', versions_of([
            {'kind': 'file', 'path': str(unchanged)},
            {'kind': 'file', 'path': str(tampered)},
            {'kind': 'file', 'path': str(outside)},
        ]))
        # Replace tampered delivery with same-length different content BEFORE migration.
        tampered.unlink()
        tampered.write_bytes(b'modified-bytes-99999')

        def states(database):
            details = TaskStore(database).details(task_id, attempt_id)
            by_name = {Path(row['path']).name: row for row in details['files']}
            return details, {name: row['state'] for name, row in by_name.items()}, by_name

        _, before_states, _ = states(db_path)
        self.assertEqual(before_states, {
            'deliverable-ok.txt': 'available',
            'deliverable-tampered.txt': 'changed',
            'outside-delivery.txt': 'available',
        })

        # Move out to target
        self.assertTrue(self.move())
        moved_details, moved_states, moved_rows = states(self.target / 'tasks.sqlite3')
        self.assertEqual(moved_states, {
            'deliverable-ok.txt': 'available',
            'deliverable-tampered.txt': 'changed',
            'outside-delivery.txt': 'available',
        })
        self.assertEqual(moved_rows['deliverable-ok.txt']['path'], str(self.target / 'workspace/deliverable-ok.txt'))
        self.assertEqual(moved_rows['outside-delivery.txt']['path'], str(outside))
        self.assertEqual(moved_details['steps'][0]['detail'], str(self.target / 'pi/sessions/chat.jsonl'))

        # Move back to default anchor
        self.assertTrue(self.move(self.anchor))
        _, back_states, back_rows = states(self.anchor / 'tasks.sqlite3')
        self.assertEqual(back_states, {
            'deliverable-ok.txt': 'available',
            'deliverable-tampered.txt': 'changed',
            'outside-delivery.txt': 'available',
        })
        self.assertEqual(back_rows['deliverable-ok.txt']['path'], str(unchanged))

    def test_cowork_roles_workspace_relocates_and_missing_binding_does_not_fallback(self):
        from PySide6.QtWidgets import QApplication
        from app.controller import Controller
        from app.cowork_catalog import BUILTINS

        app = QApplication.instance() or QApplication([])
        _ = app
        builtin_type = BUILTINS[0]['id']
        managed_dir = self.anchor / 'cowork-work/alpha'
        managed_dir.mkdir(parents=True)
        (managed_dir / 'witness.txt').write_text('witness', encoding='utf-8')
        missing_dir = self.root / 'gone-external-dir'
        roles_file = self.anchor / 'cowork/roles.json'
        roles_file.parent.mkdir(parents=True)
        roles_file.write_text(json.dumps({
            'types': [],
            'instances': [
                {'id': 'custom-' + 'a' * 32, 'typeId': builtin_type, 'name': 'Managed', 'workspace': str(managed_dir)},
                {'id': 'custom-' + 'b' * 32, 'typeId': builtin_type, 'name': 'External', 'workspace': str(self.external)},
                {'id': 'custom-' + 'c' * 32, 'typeId': builtin_type, 'name': 'Unbound', 'workspace': ''},
                {'id': 'custom-' + 'd' * 32, 'typeId': builtin_type, 'name': 'Missing', 'workspace': str(missing_dir)},
            ],
        }, ensure_ascii=False, indent=2), encoding='utf-8')

        self.store.data['desktop']['coworkEnabled'] = True
        self.store.save()
        self.assertTrue(self.move())
        moved = json.loads((self.target / 'cowork/roles.json').read_text(encoding='utf-8'))
        by_name = {row['name']: row['workspace'] for row in moved['instances']}
        self.assertEqual(by_name['Managed'], str(self.target / 'cowork-work/alpha'))
        self.assertEqual(by_name['External'], str(self.external))
        self.assertEqual(by_name['Unbound'], '')
        self.assertEqual(by_name['Missing'], str(missing_dir))

        root = Path(__file__).resolve().parents[1]
        with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(self.anchor)}):
            controller = Controller(root)
            try:
                cowork = controller.cowork
                self.assertEqual(cowork.taskDefaults('custom-' + 'a' * 32)['workspace'], str(self.target / 'cowork-work/alpha'))
                self.assertEqual(cowork.taskDefaults('custom-' + 'b' * 32)['workspace'], str(self.external))
                # Missing explicit binding must NOT silently jump to default_folder()
                missing_defaults = cowork.taskDefaults('custom-' + 'd' * 32)
                self.assertEqual(missing_defaults['workspace'], str(missing_dir))
                self.assertNotEqual(missing_defaults['workspace'], cowork.default_folder())
                self.assertIn(
                    cowork.configureTask('custom-' + 'd' * 32, missing_defaults['workspace'], '新任务'),
                    ('工作目录不存在，请重新选择', 'Choose an existing working folder'),
                )
            finally:
                controller.close()

        # Move back to default anchor
        self.assertTrue(self.move(self.anchor))
        returned = json.loads((self.anchor / 'cowork/roles.json').read_text(encoding='utf-8'))
        by_name = {row['name']: row['workspace'] for row in returned['instances']}
        self.assertEqual(by_name['Managed'], str(managed_dir))
        self.assertEqual(by_name['External'], str(self.external))
        self.assertEqual(by_name['Unbound'], '')

    def test_global_agents_session_file_relocates_with_ownership_and_existence_checks(self):
        from PySide6.QtWidgets import QApplication
        from app.controller import Controller

        app = QApplication.instance() or QApplication([])
        _ = app
        agent_ok = '1' * 32
        agent_missing = '2' * 32
        agent_foreign = '3' * 32
        agent_empty = '4' * 32

        ok_file = self.anchor / 'global-agents/sessions' / agent_ok / 'history.jsonl'
        ok_file.parent.mkdir(parents=True)
        history_bytes = (json.dumps({'type': 'session', 'id': 'ga-session-1', 'cwd': str(self.anchor / 'global-agents/workspaces' / agent_ok)}) + '\n'
                         + json.dumps({'type': 'message', 'id': 'm1', 'parentId': None, 'message': {'role': 'user', 'content': [{'type': 'text', 'text': 'hello global'}]}}) + '\n').encode('utf-8')
        ok_file.write_bytes(history_bytes)

        missing_file = self.anchor / 'global-agents/sessions' / agent_missing / 'deleted.jsonl'
        foreign_file = ok_file  # Belongs to agent_ok, NOT agent_foreign!

        state_file = self.anchor / 'global-agents/state.json'
        state_file.parent.mkdir(parents=True, exist_ok=True)
        state_file.write_text(json.dumps({
            'version': 1,
            'agents': [
                {'id': agent_ok, 'name': 'Valid', 'model': 'm', 'sessionId': 'ga-session-1', 'sessionFile': str(ok_file), 'messages': []},
                {'id': agent_missing, 'name': 'Missing', 'model': 'm', 'sessionId': 'ga-session-2', 'sessionFile': str(missing_file), 'messages': []},
                {'id': agent_foreign, 'name': 'Foreign', 'model': 'm', 'sessionId': 'ga-session-3', 'sessionFile': str(foreign_file), 'messages': []},
                {'id': agent_empty, 'name': 'Fresh', 'model': 'm', 'sessionId': '', 'sessionFile': '', 'messages': []},
            ],
            'bridges': {},
            'requests': [],
        }, ensure_ascii=False), encoding='utf-8')

        self.assertTrue(self.move())
        moved_state = json.loads((self.target / 'global-agents/state.json').read_text(encoding='utf-8'))
        by_id = {row['id']: row for row in moved_state['agents']}
        expected_moved = str(self.target / 'global-agents/sessions' / agent_ok / 'history.jsonl')
        self.assertEqual(by_id[agent_ok]['sessionFile'], expected_moved)
        # Missing and foreign paths must NOT be silently rewritten
        self.assertEqual(by_id[agent_missing]['sessionFile'], str(missing_file))
        self.assertEqual(by_id[agent_foreign]['sessionFile'], str(foreign_file))
        self.assertEqual(by_id[agent_empty]['sessionFile'], '')

        root = Path(__file__).resolve().parents[1]
        with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(self.anchor)}):
            controller = Controller(root)
            try:
                ga = controller.desktopPlugins.global_agents
                record = ga.ensure(agent_ok)
                self.assertEqual(record.id, 'ga-session-1')
                self.assertEqual(record.file, expected_moved)
                self.assertTrue(Path(record.file).is_file())
                # Fresh agent without history still opens
                fresh = ga.ensure(agent_empty)
                self.assertEqual(fresh.file, '')
                # Missing and foreign history still trigger ownership/existence validation
                with self.assertRaisesRegex(ValueError, '全局子智能体上下文文件不存在或不属于此代理'):
                    ga.ensure(agent_missing)
                with self.assertRaisesRegex(ValueError, '全局子智能体上下文文件不存在或不属于此代理'):
                    ga.ensure(agent_foreign)
            finally:
                controller.close()

        # Move back to default anchor and confirm original session still opens
        self.assertTrue(self.move(self.anchor))
        returned_state = json.loads((self.anchor / 'global-agents/state.json').read_text(encoding='utf-8'))
        by_id = {row['id']: row for row in returned_state['agents']}
        self.assertEqual(by_id[agent_ok]['sessionFile'], str(ok_file))
        with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(self.anchor)}):
            controller = Controller(root)
            try:
                record = controller.desktopPlugins.global_agents.ensure(agent_ok)
                self.assertEqual(record.id, 'ga-session-1')
                self.assertEqual(record.file, str(ok_file))
            finally:
                controller.close()

    def test_existing_empty_target_activates_in_place_without_rmdir(self):
        original_inode = self.target.stat().st_ino
        original_rmdir = Path.rmdir

        def forbid_target_rmdir(path_self):
            if path_self.resolve() == self.target:
                raise AssertionError('Existing empty target must not be rmdir-ed before activation')
            return original_rmdir(path_self)

        with patch.object(Path, 'rmdir', forbid_target_rmdir):
            self.assertTrue(self.move())
        self.assertEqual(self.target.stat().st_ino, original_inode)
        self.assertEqual(resolve_data_location(self.anchor).directory, self.target)
        self.assertEqual((self.target / 'workspace/report.txt').read_bytes(), b'unchanged report')

    def test_transient_windows_access_denied_retries_and_succeeds(self):
        target = self.root / 'fresh-target' / 'Umeko'
        original_rename = Path.rename
        failures = []

        def flaky_rename(path_self, destination):
            if Path(destination) == target and len(failures) < 3:
                error = PermissionError(13, '拒绝访问。', str(path_self))
                error.winerror = 5
                failures.append(error)
                raise error
            return original_rename(path_self, destination)

        with (patch('app.data_location.RENAME_RETRY_DELAY', 0),
              patch.object(Path, 'rename', flaky_rename)):
            self.assertTrue(move_data(resolve_data_location(self.anchor), target, self.install,
                                      lambda *_: None, create_missing=True))
        self.assertEqual(len(failures), 3)
        self.assertEqual(resolve_data_location(self.anchor).directory, target)
        self.assertEqual((target / 'workspace/report.txt').read_bytes(), b'unchanged report')

    def test_persistent_windows_access_denied_reports_guidance_and_cleans_readonly_stage(self):
        import stat as stat_mod

        readonly_file = self.workspace / 'readonly-object.txt'
        readonly_file.write_bytes(b'immutable')
        os.chmod(readonly_file, stat_mod.S_IREAD)
        self.addCleanup(lambda: os.chmod(readonly_file, stat_mod.S_IWRITE | stat_mod.S_IREAD) if readonly_file.exists() else None)

        target = self.root / 'locked-target' / 'Umeko'
        original_rename = Path.rename

        def always_locked(path_self, destination):
            if Path(destination) == target:
                error = PermissionError(13, '拒绝访问。', str(path_self))
                error.winerror = 5
                raise error
            return original_rename(path_self, destination)

        with (patch('app.data_location.RENAME_RETRY_ATTEMPTS', 3),
              patch('app.data_location.RENAME_RETRY_DELAY', 0),
              patch.object(Path, 'rename', always_locked)):
            with self.assertRaisesRegex(PermissionError, '正被其他程序.*占用.*原数据未受影响'):
                move_data(resolve_data_location(self.anchor), target, self.install,
                          lambda *_: None, create_missing=True)

        self.assertEqual(resolve_data_location(self.anchor).directory, self.anchor)
        self.assertEqual((self.workspace / 'report.txt').read_bytes(), b'unchanged report')
        self.assertFalse(target.exists())
        self.assertEqual([p.name for p in target.parent.iterdir() if p.name.startswith('.umeko-migration-')], [])
