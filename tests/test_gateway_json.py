"""Gateway JSON regression coverage over local HTTP, including the actual request bytes."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from app.gateway import Gateway, LocalServer
from app.integration import UnconfiguredAdapter
from app.request_diagnostics import RequestFailure
from tests.test_gateway_compat import MESSAGES, OK, TOOLS


class GatewayJsonTests(unittest.TestCase):
    def gateway(self, reply, **provider_options):
        requests = []
        raw_requests = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                raw = self.rfile.read(int(self.headers['Content-Length']))
                raw_requests.append(raw)
                requests.append(json.loads(raw))
                status, payload, headers = reply(requests[-1], len(requests))
                data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                for key, value in {'Content-Type': 'application/json', **headers}.items():
                    self.send_header(key, value)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        provider = {'id': 'fixture', 'name': 'Fixture', 'api': 'openai', 'key': 'fixture-key',
                    'baseUrl': f'http://127.0.0.1:{server.server_port}/v1', 'proxy': {'mode': 'direct'},
                    'models': [{'alias': 'fixture', 'upstream': 'fixture'}], **provider_options}
        store = SimpleNamespace(directory=Path(temp.name), data={'providers': [provider]})
        return Gateway(store, UnconfiguredAdapter()), requests, raw_requests

    def test_gateway_encodes_only_the_wire_body_and_reads_utf8_sse(self):
        event = {'choices': [{'delta': {'content': '收到🌙'}, 'finish_reason': 'stop'}]}
        stream = ('data: ' + json.dumps(event, ensure_ascii=False) + '\n\ndata: [DONE]\n\n').encode()
        gateway, requests, raw = self.gateway(lambda body, n: (200, stream, {'Content-Type': 'text/event-stream'}))
        messages = [{'role': 'user', 'content': '晚安🌙\n"\\'}]
        with patch('json.dumps', wraps=json.dumps) as dumps:
            result = gateway.complete('fixture', messages, TOOLS)
        encodes = [call for call in dumps.call_args_list
                   if isinstance(call.args[0], dict) and 'messages' in call.args[0]]
        self.assertEqual(len(encodes), 1)
        self.assertEqual(raw[0], json.dumps(requests[0], ensure_ascii=False).encode('utf-8'))
        self.assertEqual(result.text, '收到🌙')
        self.assertEqual(requests[0]['messages'], messages)
        self.assertEqual(requests[0]['tools'][0]['function'], TOOLS[0])

    def test_transient_retry_reuses_bytes_until_parameter_rejection(self):
        def reply(body, count):
            if count == 1:
                return 503, {'error': {'message': 'busy'}}, {'Retry-After': '0'}
            if count == 2:
                return 400, {'error': {'param': 'max_tokens', 'message': 'unsupported max_tokens'}}, {}
            return 200, OK, {}
        gateway, requests, _ = self.gateway(reply)
        with patch('json.dumps', wraps=json.dumps) as dumps:
            gateway.complete('fixture', MESSAGES)
        encodes = [call for call in dumps.call_args_list
                   if isinstance(call.args[0], dict) and 'messages' in call.args[0]]
        self.assertEqual(len(encodes), 2)
        self.assertEqual(requests[0], requests[1])
        self.assertEqual(requests[0]['max_tokens'], 4096)
        self.assertNotIn('max_tokens', requests[2])

    def test_explicit_surrogate_pair_matches_decoded_json(self):
        gateway, requests, _ = self.gateway(lambda body, n: (200, OK, {}))
        gateway.complete('fixture', [{'role': 'user', 'content': '\ud83c\udf19'}])
        self.assertEqual(requests[0]['messages'][0]['content'], '🌙')

    def test_gemini_thinking_and_explicit_extra_body(self):
        gateway, requests, _ = self.gateway(lambda body, n: (200, OK, {}), presetId='gemini',
            models=[{'alias': 'fixture', 'upstream': 'gemini-2.5-pro', 'vision': True}])
        messages = [{'role': 'user', 'content': [
            {'type': 'text', 'text': '读图'}, {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,YQ=='}}]}]
        params = {'_umeko_reasoning_effort': 'low'}
        gateway.complete('fixture', messages, parameters=params)
        first = requests[0]
        self.assertEqual(first['messages'], messages)
        self.assertNotIn('reasoning_effort', first)
        self.assertEqual(first['extra_body']['google']['thinking_config'],
                         {'thinking_budget': 1024, 'include_thoughts': True})
        explicit = {'google': {'thinking_config': {'thinking_budget': 123}}}
        gateway.complete('fixture', messages, parameters={**params, 'extra_body': explicit})
        self.assertEqual(requests[1]['extra_body'], explicit)

    def test_nested_retry_preserves_json_normalization_and_independent_snapshots(self):
        def reply(body, count):
            if count == 1:
                return 400, {'error': {'param': 'options[0].flag', 'message': 'unsupported flag'}}, {}
            return 200, OK, {}
        gateway, requests, _ = self.gateway(reply)
        shared = {'flag': True, 'label': '参数'}
        params = {'options': [shared, shared], '_umeko_auto_parameters': ['options.0.flag']}
        gateway.complete('fixture', MESSAGES, parameters=params)
        self.assertTrue(shared['flag'])
        self.assertEqual(requests[0]['options'], [shared, shared])
        self.assertEqual(requests[1]['options'], [{'label': '参数'}, shared])
        latest = gateway.diagnostics.latest_compatibility('fixture')
        report = gateway.diagnostics.read(latest['compatibilityReportId'])
        self.assertNotIn('fixture-key', report)
        self.assertEqual([h['request']['body'] for h in json.loads(report)['http']], requests)

    def test_tuple_and_numeric_keys_are_normalized_before_sending(self):
        gateway, requests, raw = self.gateway(lambda body, n: (200, OK, {}))
        gateway.complete('fixture', MESSAGES, parameters={'custom': ({1: 'old', '1': 'new'},)})
        self.assertEqual(requests[0]['custom'], [{'1': 'new'}])
        self.assertNotIn(b'old', raw[0])

    def test_malformed_local_json_is_rejected_before_contacting_upstream(self):
        gateway, requests, _ = self.gateway(lambda body, n: (200, OK, {}))
        server = LocalServer(gateway, 0, 'fixture-key')
        self.addCleanup(server.close)
        request = urllib.request.Request(f'http://127.0.0.1:{server.port}/v1/chat/completions',
            data=b'{"model":"fixture","messages":', headers={'Authorization': 'Bearer fixture-key',
                                                             'Content-Type': 'application/json'})
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request, timeout=5)
        with error.exception as response:
            self.assertEqual(response.code, 400)
            self.assertEqual(json.load(response)['error']['type'], 'invalid_request_error')
        self.assertEqual(requests, [])

    def test_malformed_json_and_sse_fail_without_replay_or_secret_echo(self):
        for invalid, mime in ((b'{"choices":', 'application/json'), (b'data: {"choices":\n\n', 'text/event-stream')):
            with self.subTest(invalid=invalid):
                gateway, requests, _ = self.gateway(lambda body, n: (200, invalid, {'Content-Type': mime}))
                with self.assertRaises(RequestFailure) as failure:
                    gateway.complete('fixture', MESSAGES)
                self.assertEqual(len(requests), 1)
                self.assertNotIn('fixture-key', str(failure.exception))
                report, = gateway.diagnostics.directory.glob('*.json')
                self.assertNotIn('fixture-key', report.read_text(encoding='utf-8'))
