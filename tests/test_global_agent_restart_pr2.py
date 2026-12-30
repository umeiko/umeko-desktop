"""Real Controller and SQLite lifecycle coverage for global-agent drafts."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from app.controller import Controller


ROOT = Path(__file__).resolve().parents[1]


class GlobalAgentRestartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _write_agent_state(self, profile, identifier):
        directory = profile / 'global-agents'
        directory.mkdir(parents=True, exist_ok=True)
        (directory / 'state.json').write_text(json.dumps({
            'version': 1,
            'agents': [{
                'id': identifier,
                'name': 'assistant',
                'character': 'komari',
                'model': 'fixture',
                'instructions': '',
                'skills': [],
                'tools': [],
                'sessionId': '',
                'sessionFile': '',
            }],
            'requests': [],
            'creationRequests': [],
        }), encoding='utf-8')

    def test_changed_restored_file_is_blocked_in_global_chat(self):
        from app.remote_attachments import service
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'UMEKO_DATA_DIR': directory}):
            identifier = uuid.uuid4().hex
            path = Path(directory) / 'document.txt'
            path.write_bytes(b'initial')
            self._write_agent_state(Path(directory), identifier)
            controller = Controller(ROOT)
            try:
                agents = controller.desktopPlugins.global_agents
                self.assertTrue(controller.addAttachments(json.dumps([path.as_uri()])))
                files = controller._view.attachments
                self.assertTrue(service(controller).wait_for_local(files))
                self.assertTrue(agents.save_draft(identifier, dict(text='keep', attachments=files)))
                stamp = path.stat().st_mtime_ns
                path.write_bytes(b'changed')
                os.utime(path, ns=(stamp, stamp))
                saved = agents.draft_snapshot(identifier)
                with self.assertRaisesRegex(ValueError, '附件不可用'):
                    agents.handle('send', dict(id=identifier, text='keep',
                                               attachments=[saved['attachments'][0]['url']]))
                self.assertTrue(agents.draft_snapshot(identifier)['attachments'][0]['unavailable'])
            finally:
                controller.close()

    def test_staged_global_file_detects_same_metadata_change(self):
        from app.remote_attachments import service
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'UMEKO_DATA_DIR': directory}):
            identifier = uuid.uuid4().hex
            self._write_agent_state(Path(directory), identifier)
            path = Path(directory) / 'document.txt'
            path.write_bytes(b'initial')
            controller = Controller(ROOT)
            try:
                agents = controller.desktopPlugins.global_agents
                files = agents.stage_attachments([path.as_uri()])
                # The QML boundary copies the reference before worker completion.
                payload = json.loads(json.dumps(dict(text='keep', attachments=files)))
                self.assertTrue(agents.save_draft(identifier, payload))
                self.assertTrue(service(controller).wait_for_local(files))
                self.assertEqual(len(files[0]['sha256']), 64)
                restored = agents.draft_snapshot(identifier)
                self.assertEqual(restored['attachments'][0]['sha256'], files[0]['sha256'])
                self.assertTrue(service(controller).wait_for_local(agents._draft_checks[identifier]))
                stamp = path.stat().st_mtime_ns
                path.write_bytes(b'changed')
                os.utime(path, ns=(stamp, stamp))
                saved = agents.draft_snapshot(identifier)
                self.assertEqual(saved['attachments'][0]['sha256'], files[0]['sha256'])
                with self.assertRaisesRegex(ValueError, '附件不可用'):
                    agents.handle('send', dict(id=identifier, text='keep', attachments=[path.as_uri()]))
                self.assertTrue(agents.draft_snapshot(identifier)['attachments'][0]['unavailable'])
            finally:
                controller.close()

    def test_local_attachment_event_latency(self):
        from PySide6.QtCore import QEventLoop, QTimer
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'UMEKO_DATA_DIR': directory}):
            controller = Controller(ROOT)
            try:
                paths = [Path(directory) / f'{i}.bin' for i in range(20)]
                block = bytes(20 * 1024 * 1024)
                for path in paths:
                    path.write_bytes(block)
                raw = json.dumps([path.as_uri() for path in paths])
                self.app.processEvents()
                loop = QEventLoop()
                QTimer.singleShot(0, loop.quit)
                start = time.perf_counter()
                self.assertTrue(controller.addAttachments(raw))
                call = time.perf_counter() - start
                loop.exec()
                gap = time.perf_counter() - start
                print(f'Attachment call {call*1000:.2f} ms, timer {gap*1000:.2f} ms')
                self.assertEqual(len(controller._view.attachments), 20)
                self.assertLess(max(call, gap), .150)
                from app.remote_attachments import fingerprints_ready
                self.assertTrue(fingerprints_ready(controller, controller._view.attachments))
                self.assertTrue(all(len(item['sha256']) == 64 for item in controller._view.attachments))
            finally:
                controller.close()

    def test_failed_queue_recovery(self):
        for case in ('files', 'text', 'budget', 'stale', 'write'):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as directory, patch.dict(
                    os.environ, {'UMEKO_DATA_DIR': directory}):
                identifier = uuid.uuid4().hex
                self._write_agent_state(Path(directory), identifier)
                urls = []
                for i in range(21):
                    path = Path(directory) / f'{i}.txt'
                    path.write_text('note')
                    urls.append(path.as_uri())
                controller = Controller(ROOT)
                try:
                    agents = controller.desktopPlugins.global_agents
                    record = agents.ensure(identifier)
                    record.stop_token = 'stopping'
                    message = 'repeat'
                    if case == 'budget':
                        from app.chat_state import ScopeKey
                        # Escaping doubles the serialized cost of the submission.
                        message = '"' * 15000
                        for i in range(32):
                            scope = ScopeKey('session', str(i))
                            self.assertTrue(controller._draft_cache.update(
                                scope, text='x' * (524288 if i < 31 else 500000), immediate=True))
                    agents.save_draft(identifier, dict(text=message, attachments=agents.stage_attachments(urls[:1])))
                    revision = agents.draft_snapshot(identifier)['revision']
                    agents.handle('send', dict(id=identifier, text=message, attachments=urls[:1],
                                               draftRevision=revision - int(case == 'stale')))
                    if case != 'stale':
                        agents.save_draft(identifier, dict(text='x' * 524288 if case == 'text' else 'newer',
                            attachments=agents.stage_attachments(urls[1:]) if case in ('files', 'write') else []))
                    record.stop_token = ''
                    with patch.object(controller, '_command_pi', return_value=False) as dispatch:
                        if case == 'write':
                            with patch.object(controller._chat_state, '_write', return_value=False):
                                agents.tick()
                            self.assertEqual(agents.after_stop[identifier][0]['draft']['text'], message)
                        agents.tick()
                        dispatch.assert_called_once()
                    self.assertNotIn(identifier, agents.after_stop)
                finally:
                    controller.close()
                subprocess.run([
                    sys.executable, '-c',
                    'from tests.test_global_agent_restart_pr2 import GlobalAgentRestartTests as Case; '
                    'import sys; Case.setUpClass(); Case()._check_restart(*sys.argv[1:])',
                    identifier, case,
                ], cwd=ROOT, check=True, timeout=60, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

    def _check_restart(self, identifier, case):
        controller = Controller(ROOT)
        try:
            current = controller.desktopPlugins.global_agents.draft_snapshot(identifier)
            cache = controller._draft_cache
            overflow = [cache.get(s) for s in cache.list_workspace(None) if s.child.startswith('recovery-')]
            if case == 'stale':
                self.assertFalse(overflow)
                failed = current
            else:
                self.assertEqual(current['text'], 'x' * 524288 if case == 'text' else 'newer')
                expected = [f'{i}.txt' for i in range(1, 21)] if case in ('files', 'write') else []
                self.assertEqual([Path(a['path']).name for a in current['attachments']], expected)
                failed, = overflow
            self.assertEqual(failed['text'], '"' * 15000 if case == 'budget' else 'repeat')
            self.assertEqual([Path(a['path']).name for a in failed['attachments']], ['0.txt'])
        finally:
            controller.close()

    def test_stopping_dispatch_failure_restores_sqlite_draft(self):
        for newer, raises in (('', False), ('newer', False), ('newer', True)):
            with self.subTest(newer=newer, raises=raises), tempfile.TemporaryDirectory() as directory, patch.dict(
                    os.environ, {'UMEKO_DATA_DIR': directory}):
                identifier = uuid.uuid4().hex
                self._write_agent_state(Path(directory), identifier)
                path = Path(directory) / 'note.txt'
                path.write_text('note', encoding='utf8')
                controller = Controller(ROOT)
                try:
                    agents = controller.desktopPlugins.global_agents
                    record = agents.ensure(identifier)
                    record.stop_token = 'stopping'
                    urls = [path.as_uri()]
                    agents.save_draft(identifier, dict(text='repeat', attachments=agents.stage_attachments(urls)))
                    result = agents.handle('send', dict(id=identifier, text='repeat', attachments=urls))
                    self.assertEqual(result['status'], 'queued')
                    self.assertEqual(agents.draft_snapshot(identifier)['text'], '')
                    if newer:
                        agents.save_draft(identifier, dict(text=newer))
                    record.stop_token = ''
                    with patch.object(controller, '_command_pi', return_value=False,
                                      side_effect=RuntimeError('failed') if raises else None) as command:
                        agents.tick()
                        self.assertEqual(command.call_args.args[0], 'prompt')
                    self.assertNotIn(identifier, agents.after_stop)
                finally:
                    controller.close()
                reopened = Controller(ROOT)
                try:
                    draft = reopened.desktopPlugins.global_agents.draft_snapshot(identifier)
                    self.assertEqual(draft['text'], 'newer\n\nrepeat' if newer else 'repeat')
                    self.assertEqual(draft['attachments'][0]['path'], str(path))
                    self.assertEqual(len(draft['attachments'][0]['sha256']), 64)
                finally:
                    reopened.close()

    def test_page_lifecycle_and_restart_restore_from_real_sqlite(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                'UMEKO_DATA_DIR': directory,
                'UMEKO_PET_TEST_MUTE': '1',
        }):
            profile = Path(directory)
            identifier = uuid.uuid4().hex
            attachment = profile / 'draft.txt'
            attachment.write_text('persistent attachment', encoding='utf-8')
            self._write_agent_state(profile, identifier)

            first = Controller(ROOT)
            try:
                manager = first.desktopPlugins
                self.assertTrue(manager.openPage('global-agents'))
                payload = {
                    'text': 'persistent global draft',
                    'cursorPosition': 8,
                    'selectionStart': 8,
                    'selectionEnd': 2,
                    'composerScrollY': 17.5,
                    'attachments': [{
                        'id': uuid.uuid4().hex,
                        'kind': 'file',
                        'source': 'local',
                        'path': str(attachment),
                        'url': str(attachment),
                        'name': attachment.name,
                        'data': 'must not be persisted',
                    }],
                }
                self.assertTrue(manager.saveGlobalAgentDraft(identifier, json.dumps(payload)))
                manager.closePage()
                self.assertTrue(manager.openPage('global-agents'))
                visible = manager.globalAgentDraft(identifier)
                self.assertEqual(visible['text'], payload['text'])
                self.assertEqual(visible['selectionEnd'], payload['selectionEnd'])
                self.assertNotIn('data', visible['attachments'][0])
                first.close()
            finally:
                if not getattr(first, '_closing', False):
                    first.close()

            second = Controller(ROOT)
            try:
                restored = second.desktopPlugins.global_agents.draft_snapshot(identifier)
                self.assertEqual(restored['text'], payload['text'])
                self.assertEqual(restored['cursorPosition'], payload['cursorPosition'])
                self.assertEqual(restored['composerScrollY'], payload['composerScrollY'])
                self.assertEqual(restored['attachments'][0]['path'], str(attachment))
                notices = []
                second.toast.connect(notices.append)
                attachment.unlink()
                agents = second.desktopPlugins.global_agents
                self.assertEqual(agents.draft_snapshot(identifier)['attachments'], [])
                self.app.processEvents()
                self.assertTrue(any(attachment.name in text for text in notices))
                second._draft_cache.repository.flush()
                saved = second._draft_cache.repository.get_draft(agents._draft_scope(identifier))
                self.assertEqual(saved['text'], payload['text'])
                self.assertEqual(saved['attachments'], [])
            finally:
                second.close()


if __name__ == '__main__':
    unittest.main()
