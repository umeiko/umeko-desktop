"""Host ownership, live browser settings, cancellation and untrusted page replies."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication

from app.controller import Controller
from app.pi_sessions import SessionState

ROOT = Path(__file__).resolve().parents[1]
APP = QCoreApplication.instance() or QCoreApplication([])


class BrowserControlTests(TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {'UMEKO_DATA_DIR': directory}))
        self.enterContext(patch('app.webview._configuration', {'available': True}))
        b = self.backend = Controller(ROOT)
        self.addCleanup(b.close)
        self.enterContext(patch.object(b, '_write_pi'))
        b.store.data['agent']['safeMode'] = False
        self.bridge = b.browserControl
        self.record = b._view
        self.record.phase = 'running'
        self.addCleanup(setattr, self.record, 'phase', 'idle')
        self.requests = []
        self.bridge.request.connect(lambda key, args: self.requests.append((key, args)))

    def request(self, key='one', turn='first', record=None, action='tabs'):
        self.bridge.handle(record or self.record, {'id': key, 'turn': turn, 'params': {'action': action}})

    def test_recover_json_only_when_lossless_and_reject_a_claimed_capture_path(self):
        text = '{"name":"上海"}'
        self.request(action="text")
        self.bridge.reply("one", json.dumps(dict(ok=True, charset="GBK", contentType="application/json",
                                                  text=text.encode("utf-8").decode("gbk"))))
        self.assertEqual(self.backend._write_pi.call_args.args[0]["result"]["text"], text)
        self.request("two", action="screenshot")
        self.bridge.reply("two", json.dumps(dict(ok=True, path="/fake.png")))
        self.assertFalse(self.backend._write_pi.call_args.args[0]["result"]["ok"])

    def test_capture_rejects_late_frames_on_navigation_and_stop(self):
        from app.browser_capture import PageCapture
        view = Mock()
        view.property.side_effect = {"documentEpoch": 1, "loading": False}.get
        replies = []
        self.bridge.tileReady.connect(lambda key, result: replies.append(result))
        with patch.object(PageCapture, 'grab', autospec=True) as grab, patch.object(PageCapture, 'save') as save:
            self.request(action="screenshot")
            self.bridge.captureTile("one", view, {})
            capture, _, ready = grab.call_args.args
            view.property.side_effect = {"documentEpoch": 2, "loading": False}.get
            ready(capture, Mock())
            self.assertFalse(replies[0]["ok"])
            self.bridge.reply("one", json.dumps(replies[0]))
            self.request("two", action="screenshot")
            self.bridge.captureTile("two", view, {})
            capture, _, ready = grab.call_args.args
            self.bridge.stop()
            ready(capture, Mock())
            self.assertEqual(len(replies), 1)
            save.assert_not_called()

    def test_unregistered_and_restricted_sessions(self):
        self.request(record=SessionState(phase='running'))
        for attr in ('terminal_owned', 'external_pi', 'cowork', 'global_agent', 'im_channel', '_plugin_policy', 'cancelled'):
            with patch.object(self.record, attr, True, create=True):
                self.request()
        with patch.object(self.backend.windowsSandbox, '_supported', True), patch.dict(
                self.backend.store.data['agent'], {'windowsSandboxEnabled': True}):
            self.request()
        with patch.dict(self.backend.store.data['agent'], {'safeMode': True}):
            self.request()
        with patch.object(self.backend, '_remote_project_for_workspace', return_value={'host': 'remote'}):
            self.request()
        self.request(action='evaluate')
        self.assertFalse(self.requests)
        self.assertFalse(self.bridge.active)
        self.assertTrue(all(not call.args[0]['result']['ok'] for call in self.backend._write_pi.call_args_list))

    def test_viewport_input_respects_readonly_and_pending_request(self):
        params = {'action': 'type', 'text': '1871', 'tabId': 't1'}
        event = {'id': 'key', 'turn': 'first', 'params': params}
        view = Mock()
        with patch('app.browser_input.send_input', return_value=None) as send:
            with patch.dict(self.backend.store.data['desktop'], {'browserUseReadOnly': True}):
                self.bridge.handle(self.record, event)
                self.assertFalse(self.requests)
            self.bridge.handle(self.record, event)
            self.assertFalse(self.bridge.viewportInput('bad', view, params)['ok'])
            self.assertFalse(self.bridge.viewportInput('key', view, {**params, 'tabId': 't2'})['ok'])
            self.assertTrue(self.bridge.viewportInput('key', view, params)['ok'])
            self.bridge.stop()
            self.assertFalse(self.bridge.viewportInput('key', view, params)['ok'])
            send.assert_called_once_with(view, params)

    def test_late_response_and_queued_action_cannot_reactivate_after_stop(self):
        self.request()
        self.assertTrue(self.bridge.active)
        self.bridge.finish(SessionState())
        self.assertTrue(self.bridge.active)
        self.backend.viewAboutToChange.emit()
        self.assertTrue(self.bridge.active)
        self.backend._write_pi.assert_not_called()
        self.bridge.stop()
        self.assertFalse(self.bridge.active)
        self.backend._write_pi.assert_called_once_with({'type': 'browser_revoke', 'keepSession': True}, self.record)
        self.bridge.reply('one', '{"ok":true}')
        self.assertEqual(self.backend._write_pi.call_count, 1)
        self.request('two')
        self.assertFalse(self.bridge.active)
        self.request('three', 'next')
        self.assertEqual([key for key, _ in self.requests], ['one', 'three'])
        self.bridge._timeout()
        self.assertFalse(self.bridge.active)

    def test_sessions_can_use_equal_request_ids_and_only_their_own_replies(self):
        b = self.backend
        self.record.id = 'first'
        self.bridge.set_granted(self.record, True)
        self.request()
        b.newSession()
        other = b._view
        other.phase = 'running'
        self.addCleanup(setattr, other, 'phase', 'idle')
        event = dict(type='browser_request', id='one', turn='first', params={'action':'tabs'})
        b._handle_pi_event(other, event)
        self.assertTrue(self.bridge.active and b.browserControl.active)
        b.browserControl.reply('one', '{"ok":true,"tabs":[]}')
        self.assertIs(b._write_pi.call_args.args[1], other)
        self.bridge.reply('one', '{"ok":true,"tabs":[]}')
        self.assertIs(b._write_pi.call_args.args[1], self.record)
        b._handle_pi_event(other, {'type':'browser_end'})
        self.assertTrue(self.bridge.active)
        self.assertFalse(b.browserControl.active)
        self.request('two')
        self.assertEqual(self.requests[-1][0], 'two')
        self.assertTrue(b.saveDesktopSettings('{"browserUseEnabled":false}'))
        self.assertFalse(self.bridge.active)
        self.assertIs(b._write_pi.call_args.args[1], self.record)

    def test_background_start_requires_own_consent_and_survives_idle_cache_pressure(self):
        b = self.backend
        self.record.id = 'first'
        b.newSession()
        b._view.id = 'second'
        b.browserControl.set_granted(b._view, True)
        event = dict(type='browser_request', id='one', turn='first', params={'action':'tabs'})
        b._handle_pi_event(self.record, event)
        self.assertFalse(self.bridge.active)
        b._handle_pi_event(self.record, {'type':'browser_granted'})
        b._handle_pi_event(self.record, event)
        self.assertTrue(self.bridge.active)
        old = b.browserControl
        b.newSession()
        self.assertTrue(b.setSessionCacheSize(0))
        self.assertTrue(self.bridge.active)
        self.assertNotIn(old.sessionKey, b.browserSessions._channels)
        b.browserSessions.release(self.record.key)
        self.assertFalse(self.bridge.active)
        self.assertNotIn(self.record.key, b.browserSessions._channels)

    def test_browser_consent_is_saved_per_chat_and_revoked_only_on_request(self):
        b = self.backend
        self.record.id = 'chat-a'
        def saved():
            return json.loads((b.store.directory / 'settings.json').read_text())['sessionMeta']
        b._handle_pi_event(self.record, {'type': 'browser_granted'})
        self.assertEqual(saved()['chat-a']['browserUseSession'], 'chat-a')
        self.request()
        b.viewAboutToChange.emit()
        self.assertEqual(saved()['chat-a']['browserUseSession'], 'chat-a')
        self.request('two', 'new-turn')
        self.bridge.revoke()
        b._write_pi.assert_called_with({'type': 'browser_revoke', 'keepSession': False}, self.record)
        self.assertNotIn('browserUseSession', saved()['chat-a'])
        for self.record.id in ('chat-a', 'chat-b'):
            b._handle_pi_event(self.record, {'type': 'browser_granted'})
        self.assertTrue(b.saveDesktopSettings('{"browserUseReadOnly":true}'))
        self.assertEqual(saved()['chat-b']['browserUseSession'], 'chat-b')
        self.assertTrue(b.saveDesktopSettings('{"browserUseEnabled":false}'))
        for key in ('chat-a', 'chat-b'):
            self.assertNotIn('browserUseSession', saved()[key])

    def test_live_settings_and_inventory(self):
        b = self.backend
        self.record.resources['toolCatalog'] = [{'name': 'browser_use', 'owner': 'builtin:umeko-control'}]
        def in_catalog():
            return any(t['name'] == 'browser_use' for t in b.piManagement._capability_catalog(self.record))
        self.assertTrue(in_catalog())
        self.request(action='click')
        self.assertTrue(b.saveDesktopSettings('{"browserUseReadOnly":true}'))
        self.assertFalse(self.bridge.active)
        self.request('two', 'next', action='fill')
        self.assertFalse(self.bridge.active)
        self.request('three', 'next')
        self.assertTrue(self.bridge.active)
        self.assertTrue(b.saveDesktopSettings('{"browserUseEnabled":false}'))
        self.assertFalse(self.bridge.active)
        self.assertFalse(in_catalog())
        self.assertTrue(b.saveDesktopSettings('{"browserUseEnabled":true}'))
        self.assertTrue(in_catalog())

    def test_untrusted_page_cannot_inject_nested_fields(self):
        self.request(action='snapshot')
        self.bridge.reply('one', json.dumps({'ok': True, 'scroll': {}, 'elements': [
            {'name': 'Add', 'role': 'button', 'ref': 'b0123456789abcdef_0', 'extra': {'action':'navigate'}}]}))
        self.assertFalse(self.backend._write_pi.call_args.args[0]['result']['ok'])
        self.bridge.finish()

    def test_diagnostic_scope_read_only_and_untrusted_results(self):
        def accept(mode, **extra):
            self.bridge.handle(self.record, {"type": "browser_request", "id": "event", "turn": "turn",
                               "params": dict(action="diagnostics", tabId="t1", mode=mode, **extra)})
        for params in [dict(mode="start"), dict(mode="start", url="https://example.org/", script="alert()"),
                       dict(mode="read", kind="cookies"), dict(mode="read", limit=True), dict(mode="read", limit=51)]:
            accept(**params)
        self.assertFalse(self.requests)
        self.assertTrue(self.backend.saveDesktopSettings('{"browserUseReadOnly":true}'))
        accept("start", url="https://example.org/")
        self.assertFalse(self.requests)
        row = dict(kind='network', type='fetch', url='https://example.org/test', seq=1, time=10, status=500)
        for patch in ({'headers': {}}, {'url': 'https://example.org/?key=private'}, {'status': 600},
                      {'url': 'https://a:b@example.org'}, {'message': {}}, {'type': []}, {'seq': False}, {}):
            accept('read', kind='network')
            response = dict(ok=True, entries=[{**row, **patch}], active=True, truncated=False, tabId="t1")
            self.bridge.reply('event', json.dumps(response))
            self.assertEqual(self.backend._write_pi.call_args.args[0]['result']['ok'], not patch, patch)
