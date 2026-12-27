"""The SSE trace is bounded independently of the wire stream and HTTP errors."""
from http.client import IncompleteRead
import io
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace

from app.gateway import Gateway
from app.request_diagnostics import RequestFailure
from tests.test_provider_errors import error_server, provider
from umeko_provider_sdk import request_scope
from umeko_provider_sdk.network import (
    _SSE_DIAGNOSTIC_LIMIT as LIMIT, _SSE_TRUNCATION as MARKER,
    RequestCancellation, RequestCancelled, TracedResponse, check_cancelled, redact,
)
from umeko_provider_sdk.streaming import response_events


class Stream(io.BytesIO):
    headers = {'Content-Type': 'text/event-stream; charset=utf-8'}

    def __init__(self, raw, fragment=85):
        super().__init__(raw)
        self.fragment = fragment

    def read1(self, size):
        return self.read(min(size, self.fragment))


def traced(raw, fragment=85):
    return TracedResponse(Stream(raw, fragment), {'response': {'body': ''}})


class SseDiagnosticTests(unittest.TestCase):
    def test_small_chunks_preserve_every_delta_and_tool_argument(self):
        def event(i):
            delta = {'content': f'片段{i}🌸', 'tool_calls': [{'index': 0, 'function': {'arguments': str(i)}}]}
            return {'choices': [{'delta': delta}]}

        raw = b''.join(('data: ' + json.dumps(event(i), ensure_ascii=False) + '\n\n').encode()
                       for i in range(12000)) + b'data: [DONE]\n\n'
        with traced(raw) as response:
            count = 0
            for i, actual in enumerate(response_events(response)):
                self.assertEqual(actual, event(i))
                count += 1
            response.mark_completed()
        self.assertEqual(count, 12000)
        timing = response.record['timing']
        self.assertEqual((timing['bytesReceived'], timing['sseEvents']), (len(raw), count))
        self.assertTrue(timing['completedNormally'])
        diagnostic = response.record['response']
        self.assertTrue(diagnostic['truncated'])
        head, tail = diagnostic['body'].split(MARKER)
        self.assertLessEqual(len(diagnostic['body'].encode()), LIMIT)
        self.assertTrue(raw.startswith(head.encode()) and raw.endswith(tail.encode()))
        self.assertIn('片段0🌸', head)
        self.assertIn('片段11999🌸', tail)

    def test_byte_boundaries_and_heartbeats(self):
        raw = ': 心跳\r\n\r\ndata: {"text":"你好🌸"}\r\n\r\n:\n'.encode()
        with traced(raw, 1) as response:
            self.assertEqual(list(response_events(response)), [{'text': '你好🌸'}])
        self.assertEqual(response.record['timing']['heartbeatCount'], 2)
        self.assertEqual(response.record['response'], {'body': raw.decode()})

    def test_exact_limit_and_oversized_single_read(self):
        for length in (LIMIT - 1, LIMIT, LIMIT + 1, 10 * LIMIT):
            with self.subTest(length=length):
                raw = b'first' + b'x' * (length - 9) + b'last'
                with traced(raw) as response:
                    self.assertEqual(response.read(), raw)
                diagnostic = response.record['response']
                if length <= LIMIT:
                    self.assertEqual(diagnostic, {'body': raw.decode()})
                else:
                    self.assertTrue(diagnostic['truncated'])
                    self.assertEqual(len(diagnostic['body']), LIMIT)
                    self.assertEqual(diagnostic['body'].count(MARKER), 1)
                    self.assertTrue(diagnostic['body'].startswith('first'))
                    self.assertTrue(diagnostic['body'].endswith('last'))

    def test_incomplete_read_preserves_partial_error_and_propagates(self):
        partial = 'data: {"error":"服务中断"}'.encode()

        class Broken(Stream):
            def read1(self, size):
                raise IncompleteRead(partial)

        with TracedResponse(Broken(b''), {'response': {'body': ''}}) as response:
            with self.assertRaises(IncompleteRead) as caught:
                response.read1(8192)
        self.assertEqual(caught.exception.partial, partial)
        self.assertEqual(response.record['response'], {'body': partial.decode()})
        self.assertEqual(response.record['timing']['bytesReceived'], len(partial))

    def test_utf8_cuts_and_malformed_bytes_only_affect_diagnostics(self):
        for width in range(1, 4):
            head = b'a' * (LIMIT // 2 - len(MARKER) - width)
            tail = b'b' * (LIMIT // 2 - width)
            raw = head + '🌸'.encode() + b'x' * LIMIT + '🌸'.encode() + tail
            with traced(raw) as response:
                self.assertEqual(response.read(), raw)
            self.assertEqual(response.record['response']['body'], head.decode() + MARKER + tail.decode())
        raw = b'\xff' * LIMIT
        with traced(raw) as response:
            self.assertEqual(response.read(), raw)
        self.assertLessEqual(len(response.record['response']['body'].encode()), LIMIT)

    def test_non_sse_json_keeps_full_body_and_parses(self):
        payload = {'text': '中文🌸' * 20000, 'end': True}
        raw = json.dumps(payload, ensure_ascii=False).encode()
        stream = Stream(raw)
        stream.headers = {'Content-Type': 'application/json; charset=utf-8'}
        with TracedResponse(stream, {'response': {'body': ''}}) as response:
            self.assertEqual(list(response_events(response)), [payload])
        self.assertEqual(response.record['response'], {'body': raw.decode()})

    def test_disconnect_after_long_unterminated_comment(self):
        raw = b':first\n:' + b'x' * (LIMIT * 4)
        with traced(raw) as response:
            while response.read1(85):
                pass
            response.mark_failed(ConnectionResetError())
        timing = response.record['timing']
        self.assertEqual(timing['phase'], 'incomplete_stream')
        self.assertEqual(timing['heartbeatCount'], 1)
        self.assertTrue(response.record['response']['truncated'])

    def test_cancellation_closes_and_captures_only_received_bytes(self):
        cancel = RequestCancellation()
        raw = 'data: {"text":"收到"}\n\n'.encode()
        response = traced(raw + b'data: [DONE]\n\n', len(raw))
        with self.assertRaises(RequestCancelled), request_scope(cancel), response:
            self.assertEqual(next(response_events(response)), {'text': '收到'})
            cancel.set()
            check_cancelled(cancel)
        self.assertTrue(response.closed)
        self.assertEqual(response.record['response'], {'body': raw.decode()})
        self.assertFalse(response.record['timing']['completedNormally'])

    def failure(self, status, raw):
        with tempfile.TemporaryDirectory() as directory, \
                error_server(status, raw, {'Content-Type': 'text/event-stream'}) as (base, _):
            configured = dict(provider(base), requestMaxRetries=0, proxy={'mode': 'direct'})
            gateway = Gateway(SimpleNamespace(directory=Path(directory), data={'providers': [configured]}), None)
            with self.assertRaises(RequestFailure) as caught:
                list(gateway.events('test-model', [{'role': 'user', 'content': 'fixture'}]))
            identifier = str(caught.exception).split('[Umeko:')[1].split(']')[0]
            report = gateway.diagnostics.read(identifier)
            self.assertNotIn(configured['key'], report + str(caught.exception))
            return json.loads(report)['http'][-1]['response']

    def test_http_errors_keep_even_oversized_bodies(self):
        raw = '拒绝请求' + 'x' * LIMIT + '具体原因'
        for status in (400, 503):
            with self.subTest(status=status):
                diagnostic = self.failure(status, raw)
                self.assertEqual(diagnostic['body'], raw)
                self.assertNotIn('truncated', diagnostic)

    def test_early_and_late_errors_keep_structured_body_and_raw_stream(self):
        error = {'error': {'message': '无效参数', 'code': 'invalid'}}
        frame = 'data: ' + json.dumps(error, ensure_ascii=False) + '\n\n'
        for padding in ('', ':ping\n' * 20000):
            with self.subTest(size=len(padding)):
                diagnostic = self.failure(200, padding + frame)
                self.assertEqual(json.loads(diagnostic['body']), error)
                if padding:
                    self.assertTrue(diagnostic['streamBody'].endswith(frame))
                    self.assertIn(MARKER, diagnostic['streamBody'])
                else:
                    self.assertEqual(diagnostic['streamBody'], frame)
                    self.assertNotIn('truncated', diagnostic)

    def test_persisted_trace_redacts_secrets_at_both_cuts(self):
        key = provider('')['key']
        prefix = ': ' + key + '\n: '
        suffix = '\ndata: {"error":{"message":"invalid"}}\n\n'
        head = prefix.ljust(LIMIT // 2 - len(MARKER) - 10, 'x') + key
        tail = key + suffix.rjust(LIMIT // 2 - 10, 'y')
        diagnostic = self.failure(200, head + 'z' * LIMIT + tail)
        body = diagnostic['streamBody']
        self.assertNotIn(key[:10], body)
        self.assertNotIn(key[-10:], body)
        self.assertIn('[REDACTED]' + MARKER + '[REDACTED]', body)

    def test_header_values_cannot_hide_the_marker_or_mask_a_partial_match(self):
        key = 'fixture-token-private'
        raw = ('x' * (LIMIT // 2 - len(MARKER) - 16) + key + '-' * LIMIT
               + key + 'y' * (LIMIT // 2 - 16)).encode()
        with traced(raw) as response:
            response.read()
        for header in ('SSE', 'token'):
            with self.subTest(header=header):
                body = redact(response.record['response'], [key, header])['body']
                self.assertIn(MARKER, body)
                self.assertNotIn('fixture', body)
                self.assertNotIn('private', body)
                self.assertLessEqual(len(body.encode()), LIMIT)

    def test_overlapping_credentials_and_proxy_urls_are_redacted_before_clipping(self):
        key = 'fixture-token-private'
        stream = 'https://user:pwd@example/' + key + '!' + MARKER + 'pwd@example/' + key
        result = redact({'truncated': True, 'streamBody': stream, 'body': 'error'},
                        ['token', key, 'private!more'])
        self.assertEqual(result['body'], 'error')
        self.assertEqual(result['streamBody'], 'https://[REDACTED]@example/[REDACTED]' + MARKER
                         + '[REDACTED]@example/[REDACTED]')
