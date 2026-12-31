"""Real off-thread lifecycle operations in disposable application profiles."""
import copy
import json
import os
import tempfile
import time
import unittest
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
from PySide6.QtCore import QCoreApplication, QTimer, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from app.controller import Controller
from app.storage import Store
from app.terminal_client import TerminalClient
from app.terminal_host import TerminalHost

_APP = None
ROOT = Path(__file__).resolve().parents[1]

def wait(predicate, seconds=15):
    global _APP
    app = QCoreApplication.instance()
    if app is None:
        _APP = app = QCoreApplication([])
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents(); QTest.qWait(5)
        if predicate(): return
    raise AssertionError('Session lifecycle did not finish')

def history(identifier, workspace, messages=1):
    stamp = '2026-11-12T12:00:00Z'
    entries = [{'type': 'session', 'version': 3, 'id': identifier, 'timestamp': stamp, 'cwd': str(workspace)}]
    for i in range(messages):
        entries.append({'type': 'message', 'id': 'm'+str(i), 'parentId': 'm'+str(i-1) if i else None,
            'timestamp': stamp, 'message': {'role': 'user', 'content': 'private '+('x'*2048), 'timestamp': i}})
    return ''.join(json.dumps(entry)+'\n' for entry in entries)

class SessionFilesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_preview_channel import qt_application
        cls.app = qt_application()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name);self.profile = self.root/'profile';self.workspace = self.root/'source-project';self.workspace.mkdir()
        env=patch.dict(os.environ, {'UMEKO_DATA_DIR': str(self.profile)});env.start();self.addCleanup(env.stop)
        bundle=patch('app.provider_plugins.BundledProviders.sync', return_value=[]);bundle.start();self.addCleanup(bundle.stop)
        self.b=Controller(ROOT);self.addCleanup(self.b.close)
        self.files=self.b.sessionFiles
        self.project=self.b._ensure_project(str(self.workspace), reopen=True)

    def session(self, identifier, workspace=None):
        path=self.profile/'pi/sessions'/(identifier+'.jsonl');path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(history(identifier, workspace or self.workspace), encoding='utf-8')
        row={'id':identifier,'title':identifier,'file':str(path),'workspace':str(workspace or self.workspace)}
        self.b._sessions.append(row);return row

    def finished(self):
        wait(lambda:not self.files.busy)

    def state(self, record, session, **extra):
        self.b._handle_pi_event(record, {
            'type': 'state', 'session': session, 'messages': [], 'tree': [], 'resources': {}, **extra,
        })

    def assert_index(self, expected):
        for rows in (self.b._sessions, self.b.store.load_sessions()):
            self.assertCountEqual([row['id'] for row in rows], expected)

    def test_fork_ready_does_not_change_unrenamed_source_or_share_settings(self):
        source = self.session('source')
        source['title'] = 'Title from first message'
        original_row = copy.deepcopy(source)
        inherited = {'reasoningEffort': 'high', 'extensionModes': {'search': 'disabled'},
                     'skillModes': {'guide': False}, 'blockedTools': ['bash'],
                     'piCapabilities': {'tools': [{'name': 'read'}]}}
        original_meta = {**inherited, 'dangerousAllowed': True, 'archived': True,
                         'pinned': True, 'unread': True, 'pluginSession': {'owner': 'example'}}
        metadata = self.b.store.data['sessionMeta']
        metadata[source['id']] = copy.deepcopy(original_meta)
        self.b.store.data['ui']['reasoningEffort'] = 'low'
        self.b._save_session()
        with patch.object(self.b, '_reasoning_levels', return_value=['low', 'high']), \
                patch.object(self.b, '_start_pi') as start:
            self.b.forkSessionById(source['id'])
        record = self.b._view
        self.assertEqual(record.action, 'fork')
        self.assertEqual(start.call_args.args[1]['targetFile'], source['file'])
        self.b._handle_pi_event(record, {'type': 'ready', 'session': {**source, 'title': '新会话'}})
        title_after_ready = source['title']
        fork_file = Path(source['file']).with_name('fork.jsonl')
        fork_file.write_text(history('fork', self.workspace), encoding='utf-8')
        self.state(record, {'id': 'fork', 'title': 'Title from first message (Fork1)',
                            'file': str(fork_file), 'workspace': str(self.workspace)})

        self.assert_index(['source', 'fork'])
        self.assertEqual(title_after_ready, original_row['title'])
        for rows in (self.b._sessions, self.b.store.load_sessions()):
            self.assertEqual(next(row for row in rows if row['id'] == 'source'), original_row)
        for saved_meta in (metadata, Store(self.profile).data['sessionMeta']):
            self.assertEqual(saved_meta['source'], original_meta)
            self.assertEqual(saved_meta['fork'], inherited)
        self.assertEqual(start.call_args.args[1]['reasoningEffort'], 'high')
        record.extension_modes['search'] = 'session'
        record.skill_modes['guide'] = True
        record.blocked_tools.append('write')
        record.pi_capabilities['tools'][0]['name'] = 'write'
        self.assertEqual(metadata['source'], original_meta)

    def test_pending_row_yields_to_first_native_session(self):
        record = self.b._view
        record.id = 'pending-example'
        record.action = 'prompt'
        self.b._sessions.append({'id': record.id, 'title': 'Pending', 'workspace': str(self.workspace)})
        metadata = self.b.store.data['sessionMeta']
        metadata[record.id] = {'reasoningEffort': 'high', 'dangerousAllowed': True}
        native = self.session('saved')
        self.state(record, native)
        self.assert_index(['saved'])
        self.assertNotIn('pending-example', metadata)
        self.assertEqual(metadata['saved']['reasoningEffort'], 'high')
        self.assertNotIn('dangerousAllowed', metadata['saved'])

    def test_history_only_row_yields_to_native_session(self):
        legacy = {'id': 'legacy', 'title': 'Imported conversation', 'workspace': str(self.workspace),
                  'backend': 'dsh', 'messages': [{'role': 'user', 'text': 'Older message'}]}
        self.b._sessions.append(legacy)
        self.b.store.data['sessionMeta']['legacy'] = {'archived': True, 'reasoningEffort': 'high'}
        record = self.b._saved_pi_record(legacy, read_transcript=False)
        self.assertTrue(record.history_only)
        native_file = self.session('native')['file']
        self.b._sessions.pop()
        self.state(record, {'id': 'native', 'file': native_file, 'title': legacy['title']})
        self.assert_index(['native'])
        metadata = Store(self.profile).data['sessionMeta']
        self.assertNotIn('legacy', metadata)
        self.assertTrue(metadata['native']['archived'])
        self.assertEqual(metadata['native']['reasoningEffort'], 'high')

    def test_in_process_new_leaves_saved_row_and_clears_the_live_file(self):
        source = self.session('source')
        metadata = self.b.store.data['sessionMeta']
        metadata['source'] = {'reasoningEffort': 'high', 'archived': True, 'dataQaId': 'a' * 16}
        record = self.b._saved_pi_record(source, read_transcript=False)
        record.action = 'mcp-command'
        self.state(record, {'id': 'new', 'title': '新会话', 'workspace': source['workspace']})
        self.assertEqual(record.file, '')
        self.assert_index(['source'])
        self.assertEqual(metadata['source'], {'reasoningEffort': 'high', 'archived': True, 'dataQaId': 'a' * 16})
        self.assertNotIn('dataQaId', metadata['new'])
        self.assertNotIn('archived', metadata['new'])

    def test_in_process_resume_preserves_existing_session_metadata(self):
        source = self.session('source')
        target = self.session('target')
        metadata = self.b.store.data['sessionMeta']
        expected = {'source': {'reasoningEffort': 'low', 'blockedTools': ['bash'], 'archived': True},
                    'target': {'reasoningEffort': 'high', 'blockedTools': ['write'], 'archived': False}}
        metadata.update(copy.deepcopy(expected))
        record = self.b._saved_pi_record(source, read_transcript=False)
        record.action = 'mcp-command'
        self.state(record, target)
        self.assert_index(['source', 'target'])
        self.assertEqual(metadata, expected)
        self.assertEqual(record.reasoning_effort, 'high')
        self.assertEqual(record.blocked_tools, ['write'])
        self.state(record, target)
        self.assertEqual({key: metadata['target'][key] for key in expected['target']}, expected['target'])

    def test_global_agent_keeps_its_file_and_stays_out_of_sidebar(self):
        self.session('main')
        record = self.b._view
        record.global_agent = 'global'
        self.b._handle_pi_event(record, {'type': 'ready', 'session': {'id': 'global', 'file': 'global.jsonl'}})
        self.state(record, {'id': 'global'}, sessions=[{'id': 'unrelated'}])
        self.assertEqual((record.id, record.file), ('global', 'global.jsonl'))
        self.assert_index(['main'])
        self.assertNotIn('global', self.b.store.data['sessionMeta'])

    def test_cowork_updates_only_its_own_index_row(self):
        self.session('main')
        record = self.b._new_view(str(self.workspace))
        record.cowork = 'room'
        session = {'id': 'shared', 'file': 'shared.jsonl', 'workspace': str(self.workspace), 'title': 'Shared'}
        self.b._handle_pi_event(record, {'type': 'ready', 'session': session})
        self.state(record, session, sessions=[{'id': 'unrelated'}])
        self.assert_index(['main', 'shared'])
        row = next(row for row in self.b.store.load_sessions() if row['id'] == 'shared')
        self.assertEqual(row['cowork'], 'room')
        self.assertNotIn('shared', [row['id'] for row in self.b.projectRows])

    def test_active_file_is_read_only_after_its_process_retires(self):
        row = self.session('live')
        directory = Path(row['file']).parent
        active = {os.path.normcase(row['file'])}
        with patch('app.windows_job.run_managed') as worker:
            previous, changed = self.files._read_native_index(directory, {}, active)
            worker.assert_not_called()
            self.assertEqual(changed, [])
        current, changed = self.files._read_native_index(directory, previous, set())
        self.assertEqual([session['id'] for session in changed], ['live'])
        self.assertIn('fileModifiedAt', changed[0])
        with patch('app.windows_job.run_managed') as worker:
            self.assertEqual(self.files._read_native_index(directory, current, set()), (current, []))
            worker.assert_not_called()

    def test_retiring_unchanged_session_preserves_index_but_live_write_is_read(self):
        row = self.session('returning')
        file = Path(row['file'])
        active = {os.path.normcase(file)}
        scan = self.files._read_native_index
        previous, _ = scan(file.parent, {}, set())
        with patch('app.windows_job.run_managed', side_effect=AssertionError('unexpected scan')):
            live, _ = scan(file.parent, previous, active)
            self.assertEqual(scan(file.parent, live, set()), (previous, []))
            file.write_text(history(row['id'], self.workspace, 2), encoding='utf-8')
            live, _ = scan(file.parent, previous, active)
        current, rows = scan(file.parent, live, set())
        self.assertNotEqual(current, previous)
        self.assertEqual([item['id'] for item in rows], [row['id']])

    def test_activation_during_scan_retries_discarded_metadata_after_retirement(self):
        row = self.session('resumed')
        file = Path(row['file'])
        with patch.object(self.b, '_job') as job:
            self.files._refresh_native_index()
            result = job.call_args.args[1]()
        record = self.b._new_view(str(self.workspace))
        record.id, record.file = row['id'], str(file)
        self.b._pool.touch(record)
        with patch.object(record, 'process', object()):
            self.assertFalse(self.files.complete_native_index({'ok': True, 'value': result}))
            self.assertEqual(row['title'], 'resumed')
        self.files._refresh_native_index()
        wait(lambda: self.files._native_pending is None)
        self.assertEqual(row.get('fileModifiedAt'), result[1][0]['fileModifiedAt'])
        self.assertIn(file.name, self.files._native_files)

    def test_native_empty_session_title_matches_desktop_default(self):
        self.session('header', self.workspace)
        header = Path(self.b._sessions.pop()['file'])
        header.write_text(history('header', self.workspace, messages=0), encoding='utf-8')
        self.b.loadNativeIndex()
        wait(lambda: self.files._native_pending is None)
        self.assertEqual(self.b.store.load_sessions()[0]['title'], '新会话')

    def test_index_notifies_new_projects_and_is_silent_for_an_unchanged_poll(self):
        workspace = self.root / 'external-project'
        workspace.mkdir()
        external = self.session('external', workspace)
        self.b._sessions.remove(external)
        project_notifications = []
        self.b.changed.connect(lambda: project_notifications.append(len(self.b.store.data['projects'])))
        project_count = len(self.b.store.data['projects'])
        self.b.loadNativeIndex()
        wait(lambda: self.files._native_pending is None)
        self.assertIn(str(workspace), [project['path'] for project in self.b.store.data['projects']])
        self.assertEqual(project_notifications, [project_count + 1])
        self.files._refresh_native_index()
        wait(lambda: self.files._native_pending is None)
        self.assertEqual(project_notifications, [project_count + 1])

    def test_state_keeps_saved_rows_with_absent_or_partial_catalog(self):
        saved = self.session('saved')
        record = self.b._view
        record.action = 'prompt'
        event = {'type': 'state', 'session': {'id': 'current', 'title': 'Current', 'workspace': str(self.workspace)},
                 'messages': [], 'tree': [], 'resources': {}}
        self.b._handle_pi_event(record, event)
        indexed = {row['id']: row for row in self.b.store.load_sessions()}
        self.assertEqual(indexed['saved'], saved)
        self.assertEqual(indexed['current']['title'], 'Current')
        self.b._handle_pi_event(record, {**event, 'sessions': [{'id': 'saved', 'title': 'Renamed'}]})
        indexed = {row['id']: row for row in self.b.store.load_sessions()}
        self.assertEqual(indexed['saved'], {**saved, 'title': 'Renamed'})
        self.assertEqual(indexed['current']['title'], 'Current')

    def test_native_discovery_imports_external_metadata_and_keeps_a_newer_local_title(self):
        from app.windows_job import run_managed

        existing = self.session('existing')
        self.b.loadNativeIndex()
        wait(lambda: self.files._native_pending is None)
        self.assertTrue(existing['title'].startswith('private '))
        directory = self.profile / 'pi/sessions'
        external = directory / 'external.jsonl'
        external.write_text(history('external', self.workspace) + '{"type":"session_info","name":" External name "}\n', encoding='utf-8')
        child = directory / 'existing/tasks/child.jsonl'
        child.parent.mkdir(parents=True)
        child.write_text(history('child', self.workspace), encoding='utf-8')
        with patch('app.windows_job.run_managed', wraps=run_managed) as worker:
            self.files._refresh_native_index()
            wait(lambda: self.files._native_pending is None)
            self.assertEqual(json.loads(worker.call_args.kwargs['input']), ['external.jsonl'])
        rows = {row['id']: row for row in self.b.store.load_sessions()}
        self.assertEqual(rows['external']['title'], 'External name')
        self.assertNotIn('child', rows)

        with Path(existing['file']).open('a', encoding='utf-8') as output:
            output.write('{"type":"session_info","name":"Earlier disk title"}\n')
        self.files._refresh_native_index()
        existing['title'] = 'Newer local title'
        wait(lambda: self.files._native_pending is None)
        self.assertEqual(existing['title'], 'Newer local title')

    def test_project_delete_erases_archived_and_unindexed_sessions_and_keeps_source_files(self):
        a=self.session('first');b=self.session('archived');self.b.store.data['sessionMeta']['archived']={'archived':True,'dangerousAllowed':True}
        hidden=self.profile/'pi/sessions/unindexed.jsonl';hidden.write_text(history('unindexed',self.workspace))
        images=Path(a['file']+'.images');images.mkdir();(images/'private.png').write_bytes(b'private')
        child=Path(a['file'][:-6])/'tasks/child.jsonl';child.parent.mkdir(parents=True);child.write_text(history('child',self.workspace))
        source=self.workspace/'keep.txt';source.write_text('keep')
        self.b.store.save();self.b.store.save_sessions(self.b._sessions)
        self.b.removeProject(self.project['id']);self.finished()
        self.assertFalse(self.files.failure,self.files.failure)
        self.assertFalse(self.b._sessions);self.assertNotIn(self.project,self.b.store.data['projects'])
        for path in [Path(a['file']),Path(b['file']),hidden,images,child]:self.assertFalse(path.exists(),path)
        self.assertEqual(source.read_text(),'keep');self.assertEqual(Store(self.profile).data['sessionMeta'],{})
        self.assertEqual(Store(self.profile).load_sessions(),[])
        self.b._merge_native_sessions([a,b]);self.assertEqual(self.b._sessions,[],'A stale discovery result resurrected deleted history')

    def test_running_subagent_blocks_whole_project_before_any_file_is_erased(self):
        a=self.session('first');b=self.session('second')
        live=self.b._new_view(str(self.workspace));live.id=b['id'];live.subagents_active=True;self.b._pool.touch(live)
        self.b.removeProject(self.project['id'])
        self.assertFalse(self.files.busy);self.assertEqual(len(self.b._sessions),2)
        self.assertTrue(Path(a['file']).exists());self.assertTrue(Path(b['file']).exists())
        live.subagents_active=False

    def test_terminal_delete_checks_activity_and_removes_only_the_requested_session(self):
        target = self.session('target')
        other = self.session('other')
        live = self.b._new_view(str(self.workspace))
        live.id = target['id']
        live.subagents_active = True
        self.b._pool.touch(live)
        host = TerminalHost(self.b)
        self.addCleanup(host.close)
        client = TerminalClient(start=False)
        self.addCleanup(client.close)

        try:
            with self.assertRaises(ValueError):
                client.call('delete-session', session=target['id'])
            self.assertTrue(Path(target['file']).is_file())
        finally:
            live.subagents_active = False

        self.assertEqual(client.call('delete-session', session=target['id']), {})
        self.assertFalse(Path(target['file']).exists())
        self.assertTrue(Path(other['file']).is_file())
        self.assertEqual([row['id'] for row in client.call('sessions')], ['other'])
        with self.assertRaisesRegex(ValueError, 'No matching Umeko Pi session'):
            client.call('attach', cwd=str(self.workspace), session=target['id'], protocol='acp')
        self.assertEqual(client.call('delete-session', session=target['id']), {})

    def test_failed_deletion_keeps_the_project_and_failed_session_reachable(self):
        row=self.session('external');external=self.workspace/'external.jsonl';external.write_text('user source file');row['file']=str(external)
        view = self.b._view
        view.id = row['id']
        self.b._subagents.merge(view, {'id': 'child', 'status': 'completed'})
        self.assertIsNotNone(self.b._subagents.rowForId('child'))
        self.b.removeProject(self.project['id']);self.finished()
        self.assertTrue(self.files.failure);self.assertIn(row,self.b._sessions)
        self.assertIn(self.project,self.b.store.data['projects']);self.assertEqual(external.read_text(),'user source file')
        self.assertEqual(self.b._subagents.rowForId('child').fields['status'], 'completed')

    def test_archiving_a_project_hides_its_entry_and_restoring_reveals_it(self):
        self.session('chat');self.b.archiveProject(self.project['id'],True)
        self.assertFalse(self.b.projectRows)
        self.b.toggleArchived();self.assertTrue(any(row['kind']=='project' for row in self.b.projectRows))
        self.b.archiveProject(self.project['id'],False);self.b.toggleArchived()
        self.assertTrue(any(row['id']=='chat' for row in self.b.projectRows));self.assertTrue((self.profile/'pi/sessions/chat.jsonl').exists())

    def test_legacy_hidden_chats_are_discoverable_in_global_archive_and_can_be_restored(self):
        self.session('old-hidden');self.b.store.data['projects'].clear();self.b.store.data['removedProjects']=[self.project['id']]
        self.assertEqual(self.b.projectRows,[])
        self.b.toggleArchived();self.assertTrue(next(row for row in self.b.projectRows if row['kind']=='session')['archived'])
        self.b.archiveSession('old-hidden',False);self.b.toggleArchived()
        self.assertTrue(any(row['id']=='old-hidden' for row in self.b.projectRows));self.assertNotIn(self.project['id'],self.b.store.data['removedProjects'])

    def test_dropped_jsonl_uses_captured_target_and_retains_original_file(self):
        source=self.root/'import.jsonl';source.write_text(history('original',self.root/'untrusted-cwd'))
        raw=json.dumps([QUrl.fromLocalFile(str(source)).toString()])
        self.b.dropProjects(raw,self.project['id']);self.b.store.data['workspace']='';self.finished()
        self.assertFalse(self.files.failure,self.files.failure)
        imported=next(row for row in self.b._sessions if row['title'].startswith('private'))
        self.assertEqual(imported['workspace'],str(self.workspace));self.assertNotEqual(imported['id'],'original')
        self.assertTrue(Path(imported['file']).is_relative_to(self.profile/'pi/sessions'));self.assertTrue(source.exists())

    def test_default_workspace_is_recovered_from_native_index(self):
        default_workspace = self.profile / 'workspace'
        project = self.b._ensure_project(default_workspace)
        native = self.session('01900000-0000-7000-8000-000000000001', default_workspace)
        native_rows = [dict(native)]
        native['workspace'] = ''  # Cached by a version that cleared the sidebar workspace.
        outside = self.session('outside')
        ungrouped = {'id': 'no-workspace', 'title': 'No workspace', 'workspace': ''}
        self.b._merge_native_sessions([*native_rows, dict(outside), ungrouped])
        rows = {row['id']: row for row in self.b.projectRows}
        self.assertEqual(rows[native['id']]['projectId'], project['id'])
        self.assertEqual(rows[outside['id']]['projectId'], self.project['id'])
        self.assertEqual(rows[ungrouped['id']]['projectId'], '')

    def test_ungrouped_imports_survive_default_project_delete(self):
        default_workspace = self.profile / 'workspace'
        project = self.b._ensure_project(default_workspace)
        source = self.root / 'import.jsonl'
        source.write_text(history('original', self.workspace), encoding='utf-8')
        raw = json.dumps([QUrl.fromLocalFile(str(source)).toString()])
        self.files.importFiles(raw, '')
        self.finished()
        self.assertFalse(self.files.failure, self.files.failure)
        imported = self.b._sessions[0]
        self.assertTrue(self.b.store.data['sessionMeta'][imported['id']]['ungroupedImport'])
        legacy = self.session('00000000-0000-4000-8000-000000000001', default_workspace)
        legacy['workspace'] = ''
        grouped = self.session('grouped', default_workspace)
        native_rows = [{**row, 'workspace': str(default_workspace)} for row in (imported, legacy, grouped)]
        self.b._merge_native_sessions(native_rows)
        self.assertEqual(imported['workspace'], '')
        self.assertEqual(legacy['workspace'], '')
        self.assertEqual(grouped['workspace'], str(default_workspace))
        self.b.removeProject(project['id'])
        self.finished()
        self.assertFalse(self.files.failure, self.files.failure)
        self.assertFalse(Path(grouped['file']).exists())
        self.assertTrue(Path(imported['file']).is_file())
        self.assertTrue(Path(legacy['file']).is_file())

    def test_broken_drop_is_reported_without_adding_any_session(self):
        source=self.root/'broken.jsonl';source.write_text(history('original',self.workspace)+'{"type":')
        self.b.dropProjects(json.dumps([QUrl.fromLocalFile(str(source)).toString()]),self.project['id']);self.finished()
        self.assertTrue(self.files.failure);self.assertEqual(self.b._sessions,[])
        self.assertEqual(list((self.profile/'pi/sessions').iterdir()),[])

    def test_large_import_keeps_gui_event_processing_alive(self):
        source=self.root/'large.jsonl';source.write_text(history('large',self.workspace,messages=3000))
        ticks=[];timer=QTimer();timer.setInterval(5);timer.timeout.connect(lambda:ticks.append(time.monotonic()));timer.start()
        started=time.monotonic();self.files.importFiles(json.dumps([QUrl.fromLocalFile(str(source)).toString()]),self.project['id'])
        elapsed=time.monotonic()-started;self.finished();timer.stop()
        self.assertLess(elapsed,.1);self.assertGreater(len(ticks),3)
        self.assertFalse(self.files.failure,self.files.failure)
        gaps=[b-a for a,b in zip(ticks,ticks[1:])];self.assertLess(max(gaps,default=0),.25)
        print('IMPORT_RESPONSIVENESS',{'bytes':source.stat().st_size,'dispatchMs':round(elapsed*1000,2),'ticks':len(ticks),'maxGapMs':round(max(gaps,default=0)*1000,2)})

    def test_database_draft_state_survives_pending_uuid_promotion(self):
        record = self.b._new_view(str(self.workspace))
        record.id = 'pending-' + record.key
        record.database_enabled = False
        record.data_qa_id = 'a' * 16
        self.b.store.data['sessionMeta'][record.id] = {
            'databaseEnabled': False, 'dataQaId': record.data_qa_id,
        }
        transcript = self.profile / 'pi/sessions/promoted.jsonl'
        record.action = 'prompt'
        self.b._record_info(record, {
            'id': 'promoted', 'file': str(transcript), 'title': 'Promoted',
            'workspace': str(self.workspace),
        })
        metadata = self.b.store.data['sessionMeta']
        self.assertNotIn('pending-' + record.key, metadata)
        self.assertEqual(metadata['promoted']['databaseEnabled'], False)
        self.assertEqual(metadata['promoted']['dataQaId'], 'a' * 16)
        self.assertEqual(record.database_enabled, False)
        self.assertEqual(record.data_qa_id, 'a' * 16)

    def test_database_changed_emits_when_selected_chat_changes(self):
        events = []
        self.b.database.changed.connect(lambda: events.append(True))
        record = self.b._new_view(str(self.workspace))
        self.b._activate(record)
        self.assertTrue(events)

    def test_transfer_orders_clone_and_move_at_dropped_sibling_including_hidden_tail(self):
        destination = self.root / "destination"
        destination.mkdir()
        project = self.b._ensure_project(str(destination), reopen=True)
        first = self.session("first")
        second = self.session("second")
        siblings = [self.session("dest-" + str(i), destination)["id"] for i in range(8)]
        meta = self.b.store.data["sessionMeta"]
        meta["first"] = {"sidebarOrder": 15, "pinned": True}
        meta["second"] = {"sidebarOrder": 30}
        for i, sid in enumerate(siblings):
            meta[sid] = {"sidebarOrder": i}
        self.b.chatChanged.emit()
        pid = project["id"]
        self.files.transfer(first["id"], pid, "clone", "dest-1", False)
        self.finished()
        self.assertFalse(self.files.failure)
        clone, = set(self.b._project_session_ids[pid]) - set(siblings)
        siblings.insert(1, clone)
        self.assertEqual(self.b._project_session_ids[pid], siblings)
        self.assertEqual(meta["first"], {"sidebarOrder": 15, "pinned": True})
        self.assertFalse(meta[clone].get("pinned"))
        self.assertEqual(first["workspace"], str(self.workspace))
        self.files.transfer(second["id"], pid, "move", "dest-1", True)
        self.finished()
        self.assertFalse(self.files.failure)
        siblings.insert(3, "second")
        self.assertEqual(self.b._project_session_ids[pid], siblings)
        self.assertEqual(second["workspace"], str(destination))
        self.assertEqual([meta[sid]["sidebarOrder"] for sid in siblings], list(range(len(siblings))))
        self.files.transfer(first["id"], pid, "move", "missing", False)
        self.assertFalse(self.files.busy)
        self.assertEqual(first["workspace"], str(self.workspace))

    def test_database_workspace_move_rebinds_loaded_record_scope(self):
        source = self.session('database-move')
        destination = self.root / 'destination-project'
        destination.mkdir()
        project = self.b._ensure_project(str(destination), reopen=False)
        record = self.b._new_view(str(self.workspace))
        record.id = source['id']
        self.b._pool.touch(record)
        updated = {**source, 'workspace': str(destination)}
        self.files._complete_transfer('move', {
            'session': dict(source), 'project': project['id'],
        }, {'session': updated})
        self.assertEqual(next(row for row in self.b._sessions if row['id'] == source['id'])['workspace'], str(destination))
        self.assertEqual(record.workspace, str(destination))

    def test_database_trace_and_private_home_are_purged_with_session(self):
        row = self.session('database-delete')
        self.b.store.data['sessionMeta'][row['id']] = {'dataQaId': 'b' * 16}
        trace = Path(row['file']).with_name(Path(row['file']).stem + '.database-traces.json')
        trace.write_text(json.dumps([{'sql': 'select 1'}]), encoding='utf-8')
        self.b.sessionFiles.deleteSession(row['id'])
        self.finished()
        self.assertFalse(trace.exists())
        self.assertNotIn(row['id'], self.b.store.data['sessionMeta'])

def load_tests(loader, tests, pattern):
    if __name__ == '__main__': return tests
    from tests.test_preview_channel import isolated_test_module
    class Isolated(unittest.TestCase):
        def runTest(self): isolated_test_module(self, Path(__file__))
    return unittest.TestSuite([Isolated()])

if __name__=='__main__':unittest.main()
