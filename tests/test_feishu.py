import base64
import hashlib
import hmac
import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from app import feishu


TOKEN = 'AbCdEfGhIjKlMnOpQrStUvWx'
WEBHOOK = 'https://open.feishu.cn/open-apis/bot/v2/hook/' + TOKEN


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers['Content-Length'])
        self.server.received.append(json.loads(self.rfile.read(length)))
        status, payload = self.server.response
        body = json.dumps(payload).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Server:
    def __init__(self, status=200, payload=None):
        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.httpd.received = []
        self.httpd.response = (status, payload if payload is not None else {'code': 0, 'msg': 'success'})
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.url = 'http://127.0.0.1:%d/hook' % self.httpd.server_address[1]

    @property
    def received(self):
        return self.httpd.received

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def wait(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class WebhookTests(unittest.TestCase):
    def test_accepts_both_feishu_hosts_and_trims_a_trailing_slash(self):
        self.assertEqual(feishu.normalize_webhook(WEBHOOK + '/'), WEBHOOK)
        lark = 'https://open.larksuite.com/open-apis/bot/v2/hook/' + TOKEN
        self.assertEqual(feishu.normalize_webhook('  ' + lark + '  '), lark)

    def test_normalizes_the_host_case(self):
        value = 'https://OPEN.FEISHU.CN/open-apis/bot/v2/hook/' + TOKEN
        self.assertEqual(feishu.normalize_webhook(value), WEBHOOK)

    def test_rejects_addresses_that_are_not_a_feishu_group_webhook(self):
        for value in ('', 'http://open.feishu.cn/open-apis/bot/v2/hook/' + TOKEN,
                      'https://example.com/open-apis/bot/v2/hook/' + TOKEN,
                      'https://open.feishu.cn/open-apis/bot/v2/hook/short',
                      WEBHOOK + '?secret=1', WEBHOOK + '#fragment',
                      'https://user:pass@open.feishu.cn/open-apis/bot/v2/hook/' + TOKEN,
                      'https://open.feishu.cn:443/open-apis/bot/v2/hook/' + TOKEN):
            with self.subTest(value=value):
                if value == '':
                    self.assertEqual(feishu.normalize_webhook(value), '')
                else:
                    with self.assertRaises(ValueError):
                        feishu.normalize_webhook(value)

    def test_mask_keeps_the_tail_but_hides_the_token(self):
        masked = feishu.mask_webhook(WEBHOOK)
        self.assertNotIn(TOKEN, masked)
        self.assertTrue(masked.endswith(TOKEN[-4:]))
        self.assertEqual(feishu.mask_webhook(''), '')
        self.assertEqual(feishu.mask_webhook('not a url'), '')

    def test_secret_validation(self):
        self.assertEqual(feishu.normalize_secret('  abc  '), 'abc')
        self.assertEqual(feishu.normalize_secret(''), '')
        with self.assertRaises(ValueError):
            feishu.normalize_secret('a\nb')
        with self.assertRaises(ValueError):
            feishu.normalize_secret('x' * 129)

    def test_settings_defaults_and_lenient_normalization(self):
        self.assertEqual(feishu.normalize_settings(None),
                         {'webhook': '', 'secret': '', 'notifyFinished': False})
        self.assertEqual(feishu.normalize_settings({'notifyFinished': True})['notifyFinished'], True)
        self.assertEqual(feishu.normalize_settings({'webhook': 'bad', 'secret': 's'})['webhook'], '')
        with self.assertRaises(ValueError):
            feishu.normalize_settings({'webhook': 'bad'}, strict=True)


class PayloadTests(unittest.TestCase):
    def test_unsigned_payload(self):
        self.assertEqual(feishu.build_payload(' Hello ', secret='', timestamp=1),
                         {'msg_type': 'text', 'content': {'text': 'Hello'}})

    def test_signature_matches_the_feishu_timestamp_newline_secret_rule(self):
        payload = feishu.build_payload('hi', secret='sekret', timestamp=1700000000)
        expected = base64.b64encode(hmac.new(b'1700000000\nsekret', b'', hashlib.sha256).digest()).decode()
        self.assertEqual(payload['timestamp'], '1700000000')
        self.assertEqual(payload['sign'], expected)

    def test_text_is_bounded_and_empty_text_is_rejected(self):
        self.assertEqual(len(feishu.build_payload('x' * 9000)['content']['text']), feishu.MAX_TEXT)
        with self.assertRaises(ValueError):
            feishu.build_payload('   ')

    def test_task_messages(self):
        self.assertEqual(feishu.task_message(' Fix login ', True),
                         'Umeko · 任务完成\n会话：Fix login')
        self.assertEqual(feishu.task_message('', False, 'en'),
                         'Umeko · Task needs attention\nSession: Untitled session')
        self.assertLessEqual(len(feishu.task_message('x' * 500, True)), 200)


class SendTests(unittest.TestCase):
    def setUp(self):
        self.server = Server()
        self.patch = patch.object(feishu, 'normalize_webhook', lambda value: self.server.url)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.server.close()

    def test_posts_json_and_accepts_code_zero(self):
        feishu.send(self.server.url, '', 'hello')
        self.assertEqual(self.server.received, [{'msg_type': 'text', 'content': {'text': 'hello'}}])

    def test_rejects_a_business_error_without_the_webhook(self):
        self.server.httpd.response = (200, {'code': 9499, 'msg': 'Bad Request'})
        with self.assertRaises(feishu.FeishuError) as caught:
            feishu.send(self.server.url, '', 'hello')
        self.assertIn('Bad Request', str(caught.exception))
        self.assertNotIn(TOKEN, str(caught.exception))

    def test_reports_http_errors(self):
        self.server.httpd.response = (500, {'code': 1, 'msg': 'server error'})
        with self.assertRaises(feishu.FeishuError) as caught:
            feishu.send(self.server.url, '', 'hello')
        self.assertIn('server error', str(caught.exception))

    def test_reports_unrecognized_responses(self):
        with patch.object(feishu.urllib.request, 'urlopen', side_effect=RuntimeError):
            pass  # the real opener is exercised below with a non-JSON body
        self.server.httpd.response = (200, 'not json')
        with self.assertRaises(feishu.FeishuError):
            feishu.send(self.server.url, '', 'hello')

    def test_connection_failures_are_safe(self):
        with patch.object(feishu, 'normalize_webhook', lambda value: value):
            with self.assertRaises(feishu.FeishuError) as caught:
                feishu.send('http://127.0.0.1:1/hook', '', 'hello')
        self.assertIn('无法连接飞书', str(caught.exception))


class NotifierTests(unittest.TestCase):
    def make(self, sent, error=None, on_change=None):
        def sender(webhook, secret, text):
            sent.append((webhook, secret, text))
            if error:
                raise error
        return feishu.Notifier(sender=sender, on_change=on_change, min_interval=0)

    def test_connect_sends_one_test_message_and_reports_connected(self):
        sent, changes = [], []
        notifier = self.make(sent, on_change=lambda: changes.append(notifier.status))
        notifier.configure(WEBHOOK, '', True)
        self.assertTrue(notifier.connect('zh'))
        self.assertTrue(wait(lambda: notifier.status['state'] == 'connected'))
        self.assertEqual(sent, [(WEBHOOK, '', feishu.test_message('zh'))])
        self.assertTrue(changes)
        notifier.close()

    def test_task_messages_follow_the_toggle(self):
        sent = []
        notifier = self.make(sent)
        notifier.configure(WEBHOOK, '', True, notify_finished=False)
        self.assertFalse(notifier.notify_task('Fix login', True))
        notifier.configure(WEBHOOK, '', True, notify_finished=True)
        self.assertTrue(notifier.notify_task('Fix login', True))
        self.assertTrue(wait(lambda: len(sent) == 1))
        self.assertIn('Fix login', sent[0][2])
        notifier.close()

    def test_explicit_send_works_when_task_notifications_are_paused(self):
        sent = []
        notifier = self.make(sent)
        notifier.configure(WEBHOOK, '', True, notify_finished=False)
        self.assertTrue(notifier.send_text(' self intro '))
        self.assertTrue(wait(lambda: len(sent) == 1))
        self.assertEqual(sent[0][2], 'self intro')
        notifier.close()

    def test_explicit_send_requires_a_connection_and_text(self):
        notifier = self.make([])
        notifier.configure('', '', False)
        with self.assertRaises(feishu.FeishuError):
            notifier.send_text('hello')
        notifier.configure(WEBHOOK, '', True)
        with self.assertRaises(feishu.FeishuError):
            notifier.send_text('   ')
        notifier.close()

    def test_no_webhook_means_disconnected(self):
        notifier = self.make([])
        notifier.configure('', '', False)
        self.assertEqual(notifier.status['state'], 'off')
        self.assertFalse(notifier.connect())
        self.assertFalse(notifier.notify_task('x', True))
        notifier.close()

    def test_failure_sets_an_error_and_a_later_send_recovers(self):
        sent, state = [], {'fail': True}

        def sender(webhook, secret, text):
            sent.append(text)
            if state['fail']:
                raise feishu.FeishuError('飞书拒绝发送：bad')
        notifier = feishu.Notifier(sender=sender, min_interval=0)
        notifier.configure(WEBHOOK, '', True, notify_finished=True)
        notifier.connect('zh')
        self.assertTrue(wait(lambda: notifier.status['state'] == 'error'))
        self.assertIn('bad', notifier.status['message'])
        state['fail'] = False
        notifier.notify_task('ok', True)
        self.assertTrue(wait(lambda: notifier.status['state'] == 'connected'))
        notifier.close()

    def test_reconfiguring_drops_queued_messages_from_the_old_webhook(self):
        sent, gate, started = [], threading.Event(), threading.Event()

        def sender(webhook, secret, text):
            sent.append(text)
            started.set()
            gate.wait(2)
        notifier = feishu.Notifier(sender=sender, min_interval=0)
        notifier.configure(WEBHOOK, '', True, notify_finished=True)
        notifier.connect('zh')
        self.assertTrue(wait(started.is_set))
        notifier.notify_task('queued', True)
        notifier.configure(WEBHOOK + 'X', '', True, notify_finished=True)
        notifier.notify_task('new', True)
        gate.set()
        self.assertTrue(wait(lambda: any('new' in text for text in sent)))
        self.assertFalse(any('queued' in text for text in sent))
        notifier.close()

    def test_queue_overflow_is_bounded(self):
        sent, gate, started = [], threading.Event(), threading.Event()

        def sender(webhook, secret, text):
            sent.append(text)
            started.set()
            gate.wait(2)
        notifier = feishu.Notifier(sender=sender, min_interval=0)
        notifier.configure(WEBHOOK, '', True)
        notifier.connect('zh')
        self.assertTrue(wait(started.is_set))
        accepted = [notifier.notify_task('task %d' % index, True) for index in range(40)]
        self.assertIn(False, accepted)
        self.assertLessEqual(notifier._queue.qsize(), 32)
        gate.set()
        notifier.close()


if __name__ == '__main__':
    unittest.main()
