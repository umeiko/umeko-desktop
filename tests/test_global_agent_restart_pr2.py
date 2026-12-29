"""Real Controller and SQLite lifecycle coverage for global-agent drafts."""

import json
import os
import tempfile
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
            finally:
                second.close()


if __name__ == '__main__':
    unittest.main()
