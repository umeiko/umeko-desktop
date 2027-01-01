"""The running-message setting through real QML, the main send path, the
subagent pane and side chat. Pi writes are captured; no kernel is started."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
os.environ.setdefault('QSG_RHI_BACKEND', 'software')

from tests.test_preview_channel import qt_application
from PySide6.QtCore import Q_ARG, QMetaObject, Qt, QUrl
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem, QQuickWindow  # Register visual-parent wrappers.
import shiboken6

from app.controller import Controller
from app.message_attachments import attachment_prompt
from app.pi_sessions import SessionState
from app.storage import Store


class RunningInputDeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = qt_application()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='umeko-running-input-')
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.environment = patch.dict(os.environ, {
            'UMEKO_DATA_DIR': str(self.directory / 'profile'),
            'PI_CODING_AGENT_DIR': str(self.directory / 'agent'),
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)
        seed = Store()
        seed.data['agent'].update(agentDir=str(self.directory / 'agent'))
        seed.data['ui']['language'] = 'zh'
        seed.data['desktop']['composerSuggestions'] = False
        seed.data['providers'] = [
            {'id': 'demo', 'name': '示例供应商', 'api': 'openai', 'baseUrl': 'https://example.invalid',
             'key': '', 'models': [{'alias': 'demo-model', 'upstream': 'demo-model'}]}]
        seed.data.update(selectedProvider='demo', selectedModel='demo-model')
        seed.save()
        self.enterContext(patch('app.local_capabilities.LocalCapabilities.refresh', lambda _: None))
        self.controller = Controller(ROOT)
        self.addCleanup(self.controller.close)
        self.writes = Mock()
        self.enterContext(patch.object(self.controller, '_write_pi', self.writes))
        self.enterContext(patch.object(self.controller, '_command_pi', side_effect=AssertionError('No kernel command')))
        self.enterContext(patch.object(self.controller, '_job', side_effect=AssertionError('No background job')))
        self.engine = QQmlApplicationEngine()
        self.addCleanup(lambda: shiboken6.delete(self.engine))
        self.warnings = []
        self.engine.warnings.connect(lambda errors: self.warnings.extend(error.toString() for error in errors))
        self.engine.rootContext().setContextProperty('backend', self.controller)
        source = '''import QtQuick
import QtQuick.Controls
import "QML_DIRECTORY" as Umeko
ApplicationWindow {
    width: 1100; height: 950; visible: true
    Umeko.Composer { width: parent.width; anchors.bottom: parent.bottom }
    Umeko.DesktopSettings { section: "general"; width: parent.width }
}'''.replace('QML_DIRECTORY', QUrl.fromLocalFile(str(ROOT / 'app/qml')).toString())
        self.engine.loadData(source.encode('utf-8'))
        self.assertTrue(self.engine.rootObjects(), '\n'.join(self.warnings))
        self.window = self.engine.rootObjects()[0]
        self.record = SessionState(id='running', title='running', workspace=str(self.directory),
                                   provider='demo', model='demo-model', ready=True, process=Mock())
        self.controller._sessions.append({'id': 'running', 'title': 'running', 'file': '', 'workspace': str(self.directory)})
        self.controller.store.data['sessionMeta']['running'] = {'unread': False}
        self.controller._pool.touch(self.record)
        self.controller.openSession('running')
        self.record.phase = 'running'
        self.application.processEvents()

    def tearDown(self):
        self.assertEqual(self.warnings, [])

    def find(self, name):
        pending, seen = [self.window], set()
        while pending:
            item = pending.pop()
            identity = shiboken6.getCppPointer(item)[0]
            if identity in seen:
                continue
            seen.add(identity)
            if item.objectName() == name:
                return item
            pending.extend(item.children())
            if hasattr(item, 'childItems'):
                pending.extend(item.childItems())
        self.fail('Missing production QML object: ' + name)

    def choose(self, mode):
        index = ('afterTools', 'sendNow', 'afterTask').index(mode)
        QMetaObject.invokeMethod(self.find('runningInputDeliveryPicker'), 'activated', Qt.DirectConnection, Q_ARG(int, index))
        self.application.processEvents()

    def sent(self):
        return [call.args[0] for call in self.writes.call_args_list]

    def test_settings_control_saves_desktop_preference_and_survives_reload(self):
        c = self.controller
        self.assertEqual(c.desktopSettings['runningInputDelivery'], 'afterTask')
        picker = self.find('runningInputDeliveryPicker')
        self.assertEqual(picker.property('count'), 3)
        self.assertEqual(picker.property('currentValue'), 'afterTask')
        for mode in ('afterTools', 'sendNow', 'afterTask', 'afterTools'):
            self.choose(mode)
            self.assertEqual(c.desktopSettings['runningInputDelivery'], mode)
            self.assertEqual(picker.property('currentValue'), mode)
        self.assertIn('当前这轮工具调用全部完成后', self.find('runningInputDescription').property('help'))
        self.assertEqual(Store().data['desktop']['runningInputDelivery'], 'afterTools')
        self.assertFalse(c.saveDesktopSettings('{"runningInputDelivery": "anything-else"}'))
        self.assertEqual(Store().data['desktop']['runningInputDelivery'], 'afterTools')

    def test_enter_while_running_follows_the_setting_and_ctrl_s_always_sends_now(self):
        c = self.controller
        expected = {'afterTools': 'native-steer', 'sendNow': 'steer', 'afterTask': 'follow-up'}
        for mode, kind in expected.items():
            self.choose(mode)
            self.writes.reset_mock()
            self.assertTrue(c.send('message for ' + mode))
            payload = self.sent()[-1]
            self.assertEqual((payload['type'], payload['text'], payload['model']), (kind, 'message for ' + mode, 'demo-model'))
            self.writes.reset_mock()
            self.assertTrue(c.steer('priority under ' + mode))
            self.assertEqual(self.sent()[-1]['type'], 'steer')

    def test_idle_prompt_carries_the_delivery_a_report_run_should_use(self):
        c = self.controller
        self.record.phase = 'idle'
        command = Mock(return_value=True)
        expected = {'afterTools': 'afterTools', 'sendNow': 'sendNow', 'afterTask': None}
        with patch.object(c, '_command_pi', command):
            for mode, delivery in expected.items():
                self.choose(mode)
                command.reset_mock()
                self.assertTrue(c._send('enter under ' + mode))
                self.assertEqual(command.call_args.kwargs.get('runningDelivery'), delivery)
                command.reset_mock()
                self.assertTrue(c._send('ctrl+s under ' + mode, steering=True))
                self.assertEqual(command.call_args.kwargs.get('runningDelivery'), 'sendNow')
        self.record.phase = 'running'

    def test_send_during_stop_keeps_only_send_now_as_priority(self):
        c = self.controller
        for mode, priority in (('afterTools', False), ('sendNow', True), ('afterTask', False)):
            self.choose(mode)
            self.record.stop_token, self.record.prompt_after_stop = 'stopping', None
            self.assertTrue(c.send('after stop ' + mode))
            self.assertEqual(self.record.prompt_after_stop, ('after stop ' + mode, priority))
        self.record.stop_token, self.record.prompt_after_stop = '', None

    def test_queued_rows_show_their_delivery(self):
        c = self.controller
        c._handle_pi_event(self.record, {'type': 'queue', 'steering': ['a'], 'followUp': ['b', 'c'], 'items': [
            {'id': 'a', 'text': 'a', 'mode': 'steering'},
            {'id': 'b', 'text': 'b', 'mode': 'followUp'},
            {'id': 'c', 'text': 'c', 'mode': 'steering', 'deferred': True}]})
        self.application.processEvents()
        self.assertEqual([self.find('queuedMode_%d' % index).property('text') for index in range(3)],
                         ['工具后', '任务后', '任务后'])

    def test_stop_returns_queued_images_to_the_composer(self):
        c = self.controller
        image = self.directory / 'diagram.png'
        image.write_bytes(b'png')
        text = attachment_prompt('look at this', [{'kind': 'image', 'path': str(image)}])
        c._handle_pi_event(self.record, {'type': 'queue_returned', 'steering': [], 'followUp': [text],
                                         'images': [{'type': 'image', 'data': 'aW1hZ2U=', 'mimeType': 'image/png'}]})
        self.assertEqual(self.record.draft, 'look at this')
        self.assertEqual([(item['kind'], item.get('data'), item.get('mime')) for item in self.record.attachments],
                         [('image', 'aW1hZ2U=', 'image/png')])

    def test_stop_keeps_image_data_aligned_when_a_path_repeats(self):
        c = self.controller
        shared, other = self.directory / 'shared.png', self.directory / 'other.png'
        shared.write_bytes(b'png')
        other.write_bytes(b'png')
        first = attachment_prompt('first', [{'kind': 'image', 'path': str(shared)}])
        second = attachment_prompt('second', [{'kind': 'image', 'path': str(shared)}, {'kind': 'image', 'path': str(other)}])
        c._handle_pi_event(self.record, {'type': 'queue_returned', 'steering': [], 'followUp': [first, second],
                                         'images': [{'type': 'image', 'data': 'c2hhcmVk', 'mimeType': 'image/png'},
                                                    {'type': 'image', 'data': 'c2hhcmVk', 'mimeType': 'image/png'},
                                                    {'type': 'image', 'data': 'b3RoZXI=', 'mimeType': 'image/jpeg'}]})
        self.assertEqual([(Path(item['path']).name, item['kind'], item.get('data'), item.get('mime')) for item in self.record.attachments],
                         [('shared.png', 'image', 'c2hhcmVk', 'image/png'), ('other.png', 'image', 'b3RoZXI=', 'image/jpeg')])

    def test_stop_keeps_image_bytes_with_their_own_message_after_switching_models(self):
        paths = [str(self.directory / name) for name in ('first.png', 'second.png')]
        texts = [attachment_prompt('look', [{'kind': 'image', 'path': path}]) for path in paths]
        image = {'type': 'image', 'data': 'c2Vjb25k', 'mimeType': 'image/png'}
        self.controller._handle_pi_event(self.record, {
            'type': 'queue_returned', 'followUp': texts, 'imagesByMessage': [[], [image]]})
        self.assertEqual([(item['path'], item['kind'], item.get('data')) for item in self.record.attachments],
                         [(paths[0], 'file', None), (paths[1], 'image', image['data'])])
        self.record.attachments = []
        self.controller._handle_pi_event(self.record, {
            'type': 'queue_returned', 'followUp': texts, 'images': [image]})
        self.assertTrue(all('data' not in item for item in self.record.attachments))

    def test_interrupt_closes_only_the_dialog_pi_resolved(self):
        c = self.controller
        changes = Mock()
        c.approvalChanged.connect(changes)
        c._handle_pi_event(self.record, {'type': 'ui_request', 'id': 'main', 'method': 'confirm', 'title': 'run?'})
        c._handle_pi_event(self.record, {'type': 'ui_request_cleared', 'id': 'other'})
        self.assertEqual(c.pendingApproval.get('id'), 'main')
        c._handle_pi_event(self.record, {'type': 'ui_request_cleared', 'id': 'main'})
        self.assertEqual(c.pendingApproval, {})
        self.assertEqual(changes.call_count, 2)
        c._handle_pi_event(self.record, {'type': 'ui_request', 'id': 'child', 'method': 'confirm', 'title': 'write?', 'subagent': True})
        c._handle_pi_event(self.record, {'type': 'ui_request_cleared', 'id': 'main'})
        self.assertEqual(c.pendingApproval.get('id'), 'child')

    def test_subagent_pane_maps_the_setting_to_child_modes(self):
        hub = self.controller.subagents
        hub.merge(self.record, {'id': 'child', 'status': 'running'})
        hub.open('child')
        hub.loading = False
        for mode, child_mode in (('afterTools', 'steering'), ('sendNow', 'interrupt'), ('afterTask', 'followUp')):
            self.choose(mode)
            self.writes.reset_mock()
            self.assertTrue(hub.send('child message ' + mode))
            payload = self.sent()[-1]
            self.assertEqual((payload['type'], payload['action'], payload['mode']), ('subagent-command', 'send', child_mode))
            hub.handle(self.record, {'type': 'subagent_command', 'requestId': payload['requestId'], 'ok': True})

    def test_side_chat_interrupts_only_for_send_now(self):
        side = self.controller.sideChat
        self.record.phase = 'idle'
        self.assertTrue(side.ask('first question'))
        questions = [payload for payload in self.sent() if payload['type'] == 'side_question']
        self.assertEqual(len(questions), 1)
        for mode in ('afterTools', 'afterTask'):
            self.choose(mode)
            self.assertTrue(side.ask('queued under ' + mode))
            self.assertEqual([payload for payload in self.sent() if payload['type'] == 'side_cancel'], [])
            self.assertEqual(len([payload for payload in self.sent() if payload['type'] == 'side_question']), 1)
        self.choose('sendNow')
        self.assertTrue(side.ask('replace the running answer'))
        cancels = [payload for payload in self.sent() if payload['type'] == 'side_cancel']
        self.assertEqual(cancels, [{'type': 'side_cancel', 'ids': [questions[0]['id']]}])


if __name__ == '__main__':
    unittest.main()
