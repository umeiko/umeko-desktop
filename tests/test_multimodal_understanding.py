"""Offline unit tests for app.multimodal_understanding."""
import base64
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch

from umeko_provider_sdk import ProviderError

from app.multimodal_understanding import (
    AUDIO_LIMIT,
    DECISION_FILE_LIMIT,
    VIDEO_LIMIT,
    _gemini_native_base,
    _is_gemini_url,
    _resolve_chat_target,
    analyze_audio_request,
    analyze_video_request,
    fast_decision_request,
    openai_embeddings_request,
)

TINY_VIDEO = base64.b64encode(b'\x00\x00\x00\x18ftypmp42fixture-video').decode()
TINY_AUDIO = base64.b64encode(b'ID3\x04\x00\x00fixture-audio').decode()
TINY_PNG = base64.b64encode(
    base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/l9sAAAAASUVORK5CYII=')
).decode()
TINY_PDF = base64.b64encode(b'%PDF-1.4\n%fixture\n').decode()


class MultimodalUnderstandingTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.response_status = 200
        self.response_body = {}
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'

            def log_message(self, *_):
                pass

            def do_POST(self):
                length = int(self.headers.get('Content-Length', '0'))
                raw = self.rfile.read(length) if length else b'{}'
                body = json.loads(raw)
                fixture.calls.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
                payload = json.dumps(fixture.response_body).encode('utf-8')
                self.send_response(fixture.response_status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.base = f'http://127.0.0.1:{self.server.server_port}'
        self.secret = 'sk-umeko-super-secret-fixture-key-999'

    def _stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _gateway(self, data):
        return SimpleNamespace(store=SimpleNamespace(data=data))

    def _gemini_provider(self, *, extra_models=None, api='openai'):
        models = [{'alias': 'Gemini 2.5 Flash', 'upstream': 'gemini-2.5-flash'}]
        if extra_models:
            models.extend(extra_models)
        return {
            'id': 'gem',
            'name': 'Google Gemini',
            'api': api,
            'baseUrl': self.base + '/v1beta/openai',
            'key': self.secret,
            'models': models,
            'proxy': {'mode': 'direct', 'url': ''},
        }

    def _openai_provider(self, *, models=None, api='openai', base_suffix='/v1'):
        return {
            'id': 'oai',
            'name': 'OpenAI Compat',
            'api': api,
            'baseUrl': self.base + base_suffix,
            'key': self.secret,
            'models': models or [{'alias': 'astra', 'upstream': 'gpt-6.3-astra'}],
            'proxy': {'mode': 'direct', 'url': ''},
        }

    def test_gemini_url_helpers(self):
        self.assertTrue(_is_gemini_url('https://generativelanguage.googleapis.com/v1beta/openai'))
        self.assertTrue(_is_gemini_url('https://GENERATIVELANGUAGE.GOOGLEAPIS.COM/v1beta'))
        self.assertFalse(_is_gemini_url('https://api.openai.com/v1'))
        self.assertFalse(_is_gemini_url('https://evil.example/generativelanguage.googleapis.com'))
        self.assertFalse(_is_gemini_url(''))

        self.assertEqual(
            _gemini_native_base('https://generativelanguage.googleapis.com/v1beta/openai'),
            'https://generativelanguage.googleapis.com/v1beta',
        )
        self.assertEqual(
            _gemini_native_base('https://generativelanguage.googleapis.com/v1beta/openai/'),
            'https://generativelanguage.googleapis.com/v1beta',
        )
        self.assertEqual(
            _gemini_native_base('https://generativelanguage.googleapis.com/v1beta'),
            'https://generativelanguage.googleapis.com/v1beta',
        )
        self.assertEqual(
            _gemini_native_base('https://generativelanguage.googleapis.com'),
            'https://generativelanguage.googleapis.com/v1beta',
        )

    def test_resolve_chat_target(self):
        data = {'providers': [self._gemini_provider(), self._openai_provider(api='image')]}
        provider, upstream, display = _resolve_chat_target(data, 'gem', 'Gemini 2.5 Flash')
        self.assertEqual(provider['id'], 'gem')
        self.assertEqual(upstream, 'gemini-2.5-flash')
        self.assertEqual(display, 'Gemini 2.5 Flash')

        _, upstream2, _ = _resolve_chat_target(data, 'gem', 'gemini-2.5-flash')
        self.assertEqual(upstream2, 'gemini-2.5-flash')

        with self.assertRaises(ValueError):
            _resolve_chat_target(data, 'oai', 'astra')
        with self.assertRaises(ValueError):
            _resolve_chat_target(data, 'gem', 'nonexistent-model')

    def test_analyze_video_gemini_native_and_thought_filtering(self):
        gw = self._gateway({
            'providers': [self._gemini_provider()],
            'auxiliaryVision': {
                'providerId': '',
                'model': '',
                'videoProviderId': 'gem',
                'videoModel': 'Gemini 2.5 Flash',
            },
        })
        self.response_body = {
            'candidates': [{
                'content': {
                    'parts': [
                        {'text': 'internal reasoning', 'thought': True},
                        {'text': 'A red ball rolls across the table.'},
                    ]
                }
            }]
        }
        with patch('app.multimodal_understanding._is_gemini_url', return_value=True):
            result = analyze_video_request(gw, {
                'filename': 'clip.mp4',
                'data': TINY_VIDEO,
                'question': 'What happens in the video?',
            })

        self.assertEqual(result['text'], 'A red ball rolls across the table.')
        self.assertEqual(result['model'], 'Gemini 2.5 Flash')
        self.assertEqual(result['provider'], 'Google Gemini')
        self.assertEqual(result['providerId'], 'gem')

        path, headers, body = self.calls[0]
        self.assertEqual(path, '/v1beta/models/gemini-2.5-flash:generateContent')
        self.assertEqual(headers.get('x-goog-api-key'), self.secret)
        self.assertNotIn('authorization', headers)
        self.assertIn('system_instruction', body)
        parts = body['contents'][0]['parts']
        self.assertEqual(parts[0], {'text': 'What happens in the video?'})
        self.assertEqual(parts[1], {'inline_data': {'mime_type': 'video/mp4', 'data': TINY_VIDEO}})

    def test_analyze_video_requires_its_own_selection(self):
        oai_video = self._openai_provider(models=[
            {'alias': 'qwen-omni', 'upstream': 'qwen2.5-omni-7b', 'video': True},
            {'alias': 'text-only', 'upstream': 'plain-model', 'video': False},
        ])
        gw = self._gateway({
            'providers': [oai_video],
            'auxiliaryVision': {
                'providerId': 'oai',
                'model': 'qwen-omni',
                'videoProviderId': '',
                'videoModel': '',
            },
        })
        self.response_body = {
            'choices': [{'message': {'content': 'Scene shows rain on a window.'}}]
        }
        with self.assertRaisesRegex(ValueError, 'No video understanding model selected'):
            analyze_video_request(gw, {'filename': 'rain.mov', 'data': TINY_VIDEO})
        self.assertEqual(len(self.calls), 0)
        gw.store.data['auxiliaryVision'].update(videoProviderId='oai', videoModel='qwen-omni')
        result = analyze_video_request(gw, {'filename': 'rain.mov', 'data': TINY_VIDEO})
        self.assertEqual(result['text'], 'Scene shows rain on a window.')
        path, headers, body = self.calls[0]
        self.assertEqual(path, '/v1/chat/completions')
        self.assertEqual(headers.get('authorization'), f'Bearer {self.secret}')
        self.assertEqual(
            body['messages'][1]['content'][1],
            {'type': 'video_url', 'video_url': {'url': f'data:video/quicktime;base64,{TINY_VIDEO}'}},
        )

        gw.store.data['auxiliaryVision']['videoModel'] = 'text-only'
        with self.assertRaises(ValueError):
            analyze_video_request(gw, {'filename': 'rain.mov', 'data': TINY_VIDEO})

    def test_analyze_video_validation_and_disabled(self):
        gw = self._gateway({
            'providers': [self._openai_provider()],
            'auxiliaryVision': {
                'videoProviderId': '',
                'videoModel': '',
            },
        })
        with self.assertRaises(ValueError) as ctx:
            analyze_video_request(gw, {'filename': 'a.mp4', 'data': TINY_VIDEO})
        self.assertIn('No video understanding model selected', str(ctx.exception))

        gw.store.data['auxiliaryVision'].update(videoProviderId='oai', videoModel='astra')
        with self.assertRaises(ValueError):
            analyze_video_request(gw, {'filename': 'a.txt', 'data': TINY_VIDEO})
        with self.assertRaises(ValueError):
            analyze_video_request(gw, {'filename': 'a.mp4', 'data': 'not-valid-base64!!!'})
        with self.assertRaises(ValueError):
            analyze_video_request(gw, {'filename': 'a.mp4', 'data': 'A' * ((VIDEO_LIMIT + 2) // 3 * 4 + 4)})

    def test_analyze_audio_openai_and_gemini(self):
        gw = self._gateway({
            'providers': [self._openai_provider(), self._gemini_provider()],
            'multimodal': {
                'audioUnderstanding': {
                    'toolEnabled': True,
                    'providerId': 'oai',
                    'model': 'astra',
                }
            },
        })
        self.response_body = {
            'choices': [{'message': {'content': 'Two speakers discuss a launch date.'}}]
        }
        result = analyze_audio_request(gw, {
            'filename': 'meeting.mpga',
            'data': TINY_AUDIO,
            'question': 'Summarize the speakers.',
        })
        self.assertEqual(result['text'], 'Two speakers discuss a launch date.')
        path, headers, body = self.calls[0]
        self.assertEqual(path, '/v1/chat/completions')
        self.assertEqual(headers.get('authorization'), f'Bearer {self.secret}')
        self.assertEqual(
            body['messages'][1]['content'][1],
            {'type': 'input_audio', 'input_audio': {'data': TINY_AUDIO, 'format': 'mp3'}},
        )

        gw.store.data['multimodal']['audioUnderstanding'].update(providerId='gem', model='Gemini 2.5 Flash')
        self.response_body = {'candidates': [{'content': {'parts': [{'text': 'Gemini hears chimes.'}]}}]}
        with patch('app.multimodal_understanding._is_gemini_url', return_value=True):
            result2 = analyze_audio_request(gw, {'filename': 'bell.wav', 'data': TINY_AUDIO})
        self.assertEqual(result2['text'], 'Gemini hears chimes.')
        path2, headers2, body2 = self.calls[1]
        self.assertEqual(path2, '/v1beta/models/gemini-2.5-flash:generateContent')
        self.assertEqual(headers2.get('x-goog-api-key'), self.secret)
        self.assertNotIn('authorization', headers2)
        self.assertEqual(body2['contents'][0]['parts'][1], {'inline_data': {'mime_type': 'audio/wav', 'data': TINY_AUDIO}})

        with self.assertRaises(ValueError):
            analyze_audio_request(gw, {'filename': 'big.wav', 'data': 'A' * ((AUDIO_LIMIT + 2) // 3 * 4 + 4)})

        gw.store.data['multimodal']['audioUnderstanding']['toolEnabled'] = False
        with self.assertRaises(ValueError):
            analyze_audio_request(gw, {'filename': 'bell.wav', 'data': TINY_AUDIO})

    def test_fast_decision_gemini_multimodal_and_dedicated(self):
        gw = self._gateway({
            'providers': [
                self._gemini_provider(),
                {
                    'id': 'dec',
                    'name': 'Custom Decision',
                    'api': 'decision',
                    'baseUrl': self.base + '/custom/decisions',
                    'key': self.secret,
                    'models': [],
                    'proxy': {'mode': 'direct', 'url': ''},
                },
            ],
            'multimodal': {
                'decision': {
                    'toolEnabled': True,
                    'providerId': 'gem',
                    'model': 'gemini-decision-2',
                }
            },
        })
        self.response_body = {
            'decisions': {
                'is_urgent': {'value': True, 'confidence': 0.96},
                'route': {'choice': 'billing', 'confidence': 0.91},
                'severity': {'score': 'high', 'confidence': 0.88},
            }
        }
        questions = {
            'is_urgent': {'type': 'noul', 'instructions': 'Is this urgent?'},
            'route': {'type': 'choice', 'instructions': 'Pick a queue.', 'options': ['billing', 'support', 'sales']},
            'severity': {'type': 'score', 'instructions': 'Rate severity.', 'levels': ['low', 'medium', 'high']},
        }
        with patch('app.multimodal_understanding._is_gemini_url', return_value=True):
            result = fast_decision_request(gw, {
                'input': 'Customer cannot download invoice.',
                'questions': questions,
                'files': [
                    {'filename': 'screen.png', 'data': TINY_PNG},
                    {'filename': 'invoice.pdf', 'data': TINY_PDF},
                ],
            })
        self.assertEqual(result['model'], 'gemini-decision-2')
        self.assertEqual(result['providerId'], 'gem')
        self.assertIsInstance(result['latencyMs'], int)
        self.assertGreaterEqual(result['latencyMs'], 0)
        self.assertEqual(result['decisions']['route']['choice'], 'billing')

        path, headers, body = self.calls[0]
        self.assertEqual(path, '/v1beta/decisions')
        self.assertEqual(headers.get('x-goog-api-key'), self.secret)
        self.assertNotIn('authorization', headers)
        self.assertEqual(body['model'], 'gemini-decision-2')
        self.assertIsInstance(body['input'], list)
        self.assertEqual(body['input'][0], {'type': 'text', 'text': 'Customer cannot download invoice.'})
        self.assertEqual(body['input'][1]['mime_type'], 'image/png')
        self.assertEqual(body['input'][2]['mime_type'], 'application/pdf')

        # Dedicated non-Gemini decision provider avoids double /decisions
        gw.store.data['multimodal']['decision'].update(providerId='dec', model='decision-v1')
        self.response_body = {'decisions': {'ok': {'value': False}}}
        result2 = fast_decision_request(gw, {
            'input': 'Plain text input',
            'questions': {
                'ok': {'type': 'noul', 'instructions': 'Approve?'},
                'cat': {'type': 'choice', 'instructions': 'Pick one', 'criteria': {'a': 'Option A', 'b': 'Option B'}},
                'q': {'type': 'score', 'instructions': 'Quality', 'rubric': '1 poor to 5 great'},
            },
        })
        self.assertEqual(result2['provider'], 'Custom Decision')
        path2, headers2, body2 = self.calls[1]
        self.assertEqual(path2, '/custom/decisions')
        self.assertEqual(headers2.get('authorization'), f'Bearer {self.secret}')
        self.assertEqual(body2['input'], 'Plain text input')

    def test_fast_decision_validation_errors(self):
        gw = self._gateway({
            'providers': [self._gemini_provider()],
            'multimodal': {'decision': {'toolEnabled': False, 'providerId': 'gem', 'model': 'gemini-decision-2'}},
        })
        with self.assertRaises(ValueError):
            fast_decision_request(gw, {'input': 'hi', 'questions': {'q': {'type': 'noul', 'instructions': 'yes?'}}})

        gw.store.data['multimodal']['decision']['toolEnabled'] = True
        bad_cases = [
            {'input': '', 'questions': {'q': {'type': 'noul', 'instructions': 'yes?'}}},
            {'input': 'hi', 'questions': {}},
            {'input': 'hi', 'questions': {'q': {'type': 'invalid', 'instructions': 'x'}}},
            {'input': 'hi', 'questions': {'q': {'type': 'choice', 'instructions': 'x', 'options': ['only']}}},
            {'input': 'hi', 'questions': {'q': {'type': 'choice', 'instructions': 'x', 'options': ['a', 'a']}}},
            {'input': 'hi', 'questions': {'q': {'type': 'score', 'instructions': 'x'}}},
            {
                'input': 'hi',
                'questions': {'q': {'type': 'noul', 'instructions': 'x'}},
                'files': [{'filename': f'{i}.png', 'data': TINY_PNG} for i in range(5)],
            },
            {
                'input': 'hi',
                'questions': {'q': {'type': 'noul', 'instructions': 'x'}},
                'files': [{'filename': 'notes.txt', 'data': TINY_PNG}],
            },
            {
                'input': 'hi',
                'questions': {'q': {'type': 'noul', 'instructions': 'x'}},
                'files': [{'filename': 'huge.png', 'data': 'A' * ((DECISION_FILE_LIMIT + 2) // 3 * 4 + 4)}],
            },
        ]
        for case in bad_cases:
            with self.assertRaises(ValueError):
                fast_decision_request(gw, case)

    def test_openai_embeddings_and_secret_redaction(self):
        provider = self._openai_provider()
        gw = self._gateway({'providers': [provider]})
        self.response_body = {
            'object': 'list',
            'data': [{'object': 'embedding', 'index': 0, 'embedding': [0.1, 0.2, 0.3]}],
            'model': 'text-embedding-3-small',
            'usage': {'prompt_tokens': 3, 'total_tokens': 3},
        }
        result = openai_embeddings_request(gw, provider, 'text-embedding-3-small', ['hello'], {'dimensions': 3})
        self.assertEqual(result['object'], 'list')
        self.assertEqual(len(result['data']), 1)
        path, headers, body = self.calls[0]
        self.assertEqual(path, '/v1/embeddings')
        self.assertEqual(headers.get('authorization'), f'Bearer {self.secret}')
        self.assertEqual(body, {'model': 'text-embedding-3-small', 'input': ['hello'], 'dimensions': 3})

        # Secret must never leak on upstream error across embeddings and understanding
        self.response_status = 401
        self.response_body = {'error': {'message': f'invalid api key: {self.secret}'}}
        with self.assertRaises(ProviderError) as ctx:
            openai_embeddings_request(gw, provider, 'text-embedding-3-small', ['hello'], {})
        self.assertNotIn(self.secret, str(ctx.exception))

        gw.store.data['auxiliaryVision'] = {
            'videoProviderId': 'oai',
            'videoModel': 'astra',
        }
        with self.assertRaises(ValueError) as vctx:
            analyze_video_request(gw, {'filename': 'clip.mp4', 'data': TINY_VIDEO})
        self.assertNotIn(self.secret, str(vctx.exception))

        # Malformed embedding payload
        self.response_status = 200
        self.response_body = {'object': 'wrong', 'data': None}
        with self.assertRaises(ProviderError):
            openai_embeddings_request(gw, provider, 'text-embedding-3-small', ['hello'], {})


if __name__ == '__main__':
    unittest.main()
