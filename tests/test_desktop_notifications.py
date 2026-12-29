import asyncio
import sys
import unittest
from threading import Thread
from unittest.mock import AsyncMock, Mock, patch

from PySide6.QtGui import QIcon, QWindow
from PySide6.QtWidgets import QApplication

from app.notifications import TaskNotifications

from importlib.util import find_spec

HAS_DBUS = sys.platform.startswith('linux') or find_spec('dbus_next') is not None
if HAS_DBUS:
    from app.desktop_notifications import DesktopCenter, SERVICE, PATH
    from dbus_next import Message, MessageType


@unittest.skipUnless(HAS_DBUS, 'Linux desktop D-Bus transport')
class DesktopNotificationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = DesktopCenter('/tmp/yanami.png')
        self.client.bus = AsyncMock()
        self.client.connection = asyncio.get_running_loop().create_future()
        self.client.connection.set_result(None)
        self.serial = 0
        async def call(message):
            if message.member == 'StartServiceByName': body, signature = [2], 'u'
            elif message.member == 'GetNameOwner': body, signature = [':1.42'], 's'
            else:
                self.assertEqual(message.member, 'Notify')
                self.assertEqual(message.signature, 'susssasa{sv}i')
                self.assertEqual(message.body[5], ['default', 'Open'])
                self.assertFalse(message.body[6]['suppress-sound'].value)
                self.serial += 1; body, signature = [self.serial], 'u'
            return Message(message_type=MessageType.METHOD_RETURN, reply_serial=1, signature=signature, body=body)
        self.client.bus.call.side_effect = call

    async def asyncTearDown(self):
        self.client.close()

    def signal(self, member, signature, body, sender=':1.42'):
        return Message(message_type=MessageType.SIGNAL, sender=sender, path=PATH, interface=SERVICE,
            member=member, signature=signature, body=body)

    async def test_notification_center_routes_older_entries_and_validates_sender(self):
        await self.client.notify('first', 'Completed', 'First task')
        await self.client.notify('second', 'Completed', 'Second task')
        self.client.message(self.signal('ActionInvoked', 'us', [2, 'default'], ':1.wrong'))
        self.assertIsNone(self.client.poll())
        self.client.message(self.signal('ActionInvoked', 'us', [2, 'default']))
        self.client.message(self.signal('NotificationClosed', 'uu', [1, 2]))
        self.assertEqual(self.client.poll(), 'clicked:second')
        self.assertEqual(self.client.poll(), 'dismissed:first')
        self.assertFalse(self.client.ids)

    async def test_service_is_activated_for_each_notification_after_suspend(self):
        await self.client.notify('first', 'Complete', 'Task')
        await self.client.notify('second', 'Complete', 'Task')
        methods = [call.args[0].member for call in self.client.bus.call.call_args_list]
        self.assertEqual(methods.count('StartServiceByName'), 2)
        self.assertEqual(methods.count('GetNameOwner'), 2)


class NativePollingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = QWindow()
        self.tray = Mock()
        self.tray.icon.return_value = QIcon()
        self.native = Mock()
        self.native.send.return_value = 1
        self.native.poll.return_value = None
        self.client = TaskNotifications(self.window, self.tray, '.', native=self.native)
        self.addCleanup(self.window.destroyed.disconnect, self.client.close)
        self.addCleanup(self.client.close)

    def post(self):
        return self.client.post('task', 'session', 'title', 'body')

    def assert_idle(self):
        self.assertFalse(self.client.pending)
        self.assertFalse(self.client.native_pending)
        self.assertFalse(self.client.timer.isActive())

    def test_no_notifications_never_poll(self):
        self.assert_idle()
        self.app.processEvents()
        self.native.poll.assert_not_called()

    def test_action_center_click_after_fast_polling(self):
        opened = []
        self.client.activated.connect(opened.append)
        with patch('app.notifications.monotonic', return_value=0) as clock:
            self.post()
            identifier = self.native.send.call_args.args[0]
            self.assertEqual(self.client.timer.interval(), 150)
            clock.return_value = 120
            self.client.poll()
            clock.return_value = 121
            self.native.poll.side_effect = ['clicked:' + identifier, None]
            self.client.poll()
            self.assertEqual(opened, ['session'])
            self.assert_idle()

    def test_aged_polling_resumes_fast_then_stops_on_dismissal(self):
        with patch('app.notifications.monotonic', return_value=0) as clock:
            self.post()
            old = self.native.send.call_args.args[0]
            clock.return_value = 120
            self.client.poll()
            self.assertTrue(self.client.timer.isActive())
            self.assertEqual(self.client.timer.interval(), 2000)
            self.post()
            self.assertEqual(self.client.timer.interval(), 150)
            self.client.activate(self.native.send.call_args.args[0])
            self.assertEqual(self.client.timer.interval(), 2000)
            self.native.poll.side_effect = ['dismissed:' + old, None]
            self.client.poll()
            self.assert_idle()

    def test_old_click_inside_send_then_tray_fallback(self):
        opened = []
        self.client.activated.connect(opened.append)
        self.post()
        old = self.native.send.call_args.args[0]

        def send(identifier, title, body):
            self.client.activate(old)
            return 0

        self.native.send.side_effect = send
        self.assertTrue(self.client.post('task', 'new', 'title', 'body'))
        self.tray.showMessage.assert_called_once()
        self.assertEqual(opened, ['session'])
        self.assertFalse(self.client.native_pending)
        self.assertFalse(self.client.timer.isActive())
        self.client.fallback_clicked()
        self.assertEqual(opened, ['session', 'new'])
        self.assert_idle()

    def test_lost_events_expire_independently(self):
        with patch('app.notifications.monotonic', return_value=0) as clock:
            self.post()
            clock.return_value = 1
            self.post()
            clock.return_value = 24 * 60 * 60
            self.client.poll()
            self.assertEqual(list(self.client.pending), [self.native.send.call_args.args[0]])
            self.assertTrue(self.client.timer.isActive())
            clock.return_value += 1
            self.client.poll()
            self.assert_idle()

    def test_click_inside_send(self):
        opened = []
        self.client.activated.connect(opened.append)

        def send(identifier, title, body):
            self.client.activate(identifier)
            return 1

        self.native.send.side_effect = send
        self.assertTrue(self.post())
        self.assertEqual(opened, ['session'])
        self.assert_idle()

    def test_failure_rolls_back(self):
        self.native.send.return_value = -1
        self.assertFalse(self.post())
        self.assert_idle()
        self.native.send.side_effect = OSError('send failed')
        with self.assertRaises(OSError):
            self.post()
        self.assert_idle()

    def test_tray_fallback_does_not_poll(self):
        self.native.send.return_value = False
        self.assertTrue(self.post())
        self.assertFalse(self.client.native_pending)
        self.assertFalse(self.client.timer.isActive())
        self.client.fallback_clicked()
        self.assert_idle()

    def test_worker_post_starts_polling(self):
        worker = Thread(target=self.post)
        worker.start()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.app.processEvents()
        self.assertTrue(self.client.timer.isActive())
        self.client.activate(self.native.send.call_args.args[0])
        self.assert_idle()
