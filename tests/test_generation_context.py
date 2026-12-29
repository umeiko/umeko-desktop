"""Task lifetimes and provider routing, including a real loopback image request."""
import base64
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication
from app.controller import Controller
from app.pi_sessions import SessionState

APP = QCoreApplication.instance() or QCoreApplication([])
REMOVED = '当前任务使用的本地能力或供应商已移除，请重新安装或在下一次任务中使用新配置。'
DEFERRED = '配置已保存，运行中的任务结束后将使用新设置。'


class GenerationContextTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, UMEKO_DATA_DIR=directory))
        self.enterContext(patch('app.provider_plugins.BundledProviders.sync', return_value=[]))
        self.c = Controller(Path(__file__).resolve().parents[1])
        self.addCleanup(self.c.close)
        self.record = self.c._view
        self.addCleanup(setattr, self.record, 'phase', 'idle')
        self.registry = self.c.gateway.generation_contexts
        self.data = self.c.store.data
        self.settings = self.data['multimodal']
        self.data['providers'] = [
            dict(id=pid, api='image', name=pid, key='fixture-secret', models=[],
                 imageProtocol='openai', presetId='openai-image', baseUrl='https://example.invalid/v1',
                 imageModels=['example'], generationCapabilities=['image'], proxy={'mode': 'direct'})
            for pid in ('A', 'B')]
        self.settings['image'].update(providerId='A', model='example', count=1, toolEnabled=True)

    def create(self):
        return self.registry.create(self.record.key, self.settings)

    def test_adoption_keeps_frozen_model_lists_until_terminal_done(self):
        provider = self.data['providers'][0]
        provider['generationModelLists'] = {'image': ['example']}
        r = self.record
        r.phase = 'running'
        r.generation_context_id = token = self.create()
        provider['generationModelLists']['image'].append('later')
        self.c._handle_pi_event(r, dict(type='done', action='prompt', adopting=True))
        self.assertEqual(r.generation_context_id, token)
        self.c._handle_pi_event(r, dict(type='agent_run'))
        self.assertTrue(r.busy)
        frozen = self.registry.request_data(token, 'image')['providers'][0]
        self.assertEqual(frozen['generationModelLists'], {'image': ['example']})
        self.c._handle_pi_event(r, dict(type='done', action='agent-run'))
        with self.assertRaises(ValueError):
            self.registry.resolve(token, 'image')

    def test_exit_during_adoption_releases_context(self):
        r = self.record
        r.ready = True
        r.stale = True
        r.generation_context_id = token = self.create()
        self.c._handle_pi_event(r, dict(type='done', action='prompt', adopting=True))
        self.assertEqual(self.registry.resolve(token, 'image')['providerId'], 'A')
        self.c._handle_pi_event(r, dict(type='exit'))
        with self.assertRaises(ValueError):
            self.registry.resolve(token, 'image')

    def test_live_occupancy_signals(self):
        r = self.record
        activity = self.c.localCapabilities
        changes = []
        activity.activityChanged.connect(lambda: changes.append(activity._tasks()))
        self.c._local_activity_changed()
        changes.clear()
        r.data_lease = (None, 'test', None)
        try:
            for active in (True, False):
                r.side_running = active
                self.c._side_chat.changed.emit()
            for active in (True, False):
                self.c._handle_pi_event(r, dict(type='background_jobs', jobs=[], reporting=active))
            for status in ('running', 'completed'):
                self.c._handle_pi_event(r, dict(type='subagents', agents=[dict(id='child', status=status)]))
            self.assertEqual(changes, [True, False] * 3)
        finally:
            r.data_lease = None

    def test_reused_command_and_background_lifetime(self):
        r = self.record
        r.phase = 'running'
        r.generation_context_id = old = self.create()
        payload = self.c._pi_command_payload(r, 'prompt')
        self.assertEqual(payload['generationContextId'], old)
        self.assertNotIn('fixture-secret', json.dumps(payload))
        self.assertFalse(self.c.gateway.provider_in_flight('A'))
        r.background_jobs = [{'id': 'job'}]
        r.update_generation_children(self.registry, done=True)
        self.settings['image'].update(providerId='B', count=3)
        r.generation_context_id = new = self.create()
        self.assertEqual(self.c._pi_command_payload(r, 'prompt')['generationContextId'], new)
        self.assertNotEqual(old, new)
        self.registry.resolve(old, 'image')['count'] = 9
        self.assertEqual(self.registry.resolve(old, 'image')['count'], 1)
        self.assertEqual(self.registry.resolve(old, 'image')['providerId'], 'A')
        self.assertEqual(self.registry.resolve(new, 'image')['providerId'], 'B')
        r.update_generation_children(self.registry, done=True)
        with self.assertRaises(ValueError):
            self.registry.resolve(new, 'image')
        r.background_jobs = []
        r.background_job_reporting = True
        r.update_generation_children(self.registry)
        self.assertEqual(self.registry.resolve(old, 'image')['providerId'], 'A')
        r.background_job_reporting = False
        r.update_generation_children(self.registry)
        with self.assertRaises(ValueError):
            self.registry.resolve(old, 'image')
        self.assertIsNone(self.registry.resolve('', 'image'))

    def test_revocation_survives_reinstall_and_session_retirement(self):
        token = self.create()
        provider = self.data['providers'].pop(0)
        with self.assertRaisesRegex(ValueError, REMOVED):
            self.registry.resolve(token, 'image')
        self.data['providers'].append(provider)
        self.registry.revoke_provider('A')
        with self.assertRaisesRegex(ValueError, REMOVED):
            self.c.gateway.generate(dict(kind='image', prompt='hello', generationContextId=token))
        other = self.create()
        self.c._pool.retire(self.record)
        with self.assertRaises(ValueError):
            self.registry.resolve(other, 'image')

    def test_voice_change_is_private_to_caller(self):
        self.data['providers'].append(dict(id='tts', name='Speech', api='plugin',
            generationCapabilities=['speech'], speechVoices={'model': [
                {'id': 'one', 'name': 'One'}, {'id': 'two', 'name': 'Two'}]}))
        self.settings['speech'].update(providerId='tts', model='model', voice='one', toolEnabled=True)
        a, b = self.create(), self.create()
        self.c.configure_speech_voice({'voice': 'two'}, a)
        self.assertEqual(self.registry.resolve(a, 'speech')['voice'], 'two')
        self.assertEqual(self.registry.resolve(b, 'speech')['voice'], 'one')
        self.assertEqual(self.data['multimodal']['speech']['voice'], 'two')

    def test_local_activation_and_voice_removal_during_unrelated_chat(self):
        from types import SimpleNamespace
        from app.local_provider_deployment import LocalProviderDeployment, PROVIDERS, QWEN_BASE, QWEN_CUSTOM
        from app.voice_models import QWEN_DEFAULT_VOICE
        deploy = LocalProviderDeployment(SimpleNamespace(b=self.c, paths=lambda _: {'installed': True}))
        self.record.phase, self.record.provider = 'running', 'unrelated'
        for capability in ('image-q8', 'speech-qwen3'):
            spec = PROVIDERS[capability]
            self.data['providers'].append(dict(id=capability, name=capability, api='plugin', models=[],
                pluginId=spec.plugin, localCapability=capability, pluginVersion='1.0.0',
                generationCapabilities=[spec.kind], generationModels=[spec.model, QWEN_CUSTOM],
                speechVoiceLists={QWEN_BASE: [{'id': QWEN_DEFAULT_VOICE, 'name': 'Test'}]}))
        deploy.finish('image-q8', {'capability': 'image-q8'})
        self.assertEqual(self.data['multimodal']['image']['providerId'], 'image-q8')
        self.data['multimodal']['speech'].update(providerId='speech-qwen3', model=QWEN_CUSTOM, voice='vivian')
        deploy.unregister_removed_voice({'id': 'qwen3-tts-custom', 'capability': 'speech-qwen3'})
        self.assertEqual(self.data['multimodal']['speech']['model'], QWEN_BASE)
        self.assertEqual(self.record.phase, 'running')

    def test_agent_edits_apply_independently_at_each_turn_boundary(self):
        from app.storage import Store

        current = self.record
        other = SessionState(phase='running')
        idle = SessionState(ready=True)
        for record in (other, idle):
            self.c._pool.records[record.key] = record
        current.phase = 'running'
        messages = []
        self.c.toast.connect(messages.append)
        for text in ('first', 'latest'):
            self.c.saveAgent(json.dumps({**self.data['agent'], 'instructions': text}))
            self.assertTrue(current.busy and current.stale)
            self.assertTrue(other.busy and other.stale)
            self.assertFalse(idle.ready)
        self.assertEqual(messages.count(DEFERRED), 2)
        self.assertEqual(Store(self.c.store.directory).data['agent']['instructions'], 'latest')
        self.c._handle_pi_event(current, dict(type='done', action='prompt'))
        self.assertFalse(current.busy or current.stale)
        self.assertTrue(other.busy and other.stale)
        self.c._handle_pi_event(other, dict(type='exit'))
        self.assertFalse(other.busy or other.stale)

    def test_deferred_count_and_notification(self):
        messages = []
        self.c.toast.connect(messages.append)
        pool = self.c._pool
        self.assertEqual(pool.invalidate(), 0)
        self.c._notify_deferred_apply(0)
        self.assertNotIn(DEFERRED, messages)
        self.record.phase = 'running'
        side = SessionState(side_running=True)
        pool.records[side.key] = side
        deferred = self.c._restart_pi()
        self.assertEqual(deferred, 2)
        self.c._notify_deferred_apply(deferred)
        self.assertEqual(messages.count(DEFERRED), 1)
        self.assertTrue(self.record.stale)
        self.assertEqual(self.record.phase, 'running')

    def test_http_occupancy_is_per_provider_and_removal_revokes(self):
        started, resume = threading.Event(), threading.Event()
        calls = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                calls.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                started.set()
                resume.wait(10)
                png = base64.b64encode(b'\x89PNG\r\n\x1a\nfixture').decode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({'data': [{'b64_json': png}]}).encode())

            def log_message(self, *_):
                pass

        server = self.enterContext(ThreadingHTTPServer(('127.0.0.1', 0), Handler))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.data['providers'][0]['baseUrl'] = f'http://127.0.0.1:{server.server_port}/v1'
        self.record.phase, self.record.provider = 'running', 'unrelated'
        token = self.create()
        self.settings['image'].update(providerId='B', model='different')
        body = dict(kind='image', prompt='a dot', generationContextId=token)
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(self.c.gateway.generate, body)
            try:
                if not started.wait(3):
                    future.result(timeout=1)
                    self.fail('Request never arrived')
                self.assertTrue(self.c.gateway.provider_in_flight('A'))
                self.assertFalse(self.c.removeMultimodalProvider('A'))
                self.assertTrue(self.c.removeMultimodalProvider('B'))
                self.assertEqual(self.record.phase, 'running')
            finally:
                resume.set()
            self.assertEqual(future.result()['provider'], 'A')
        self.assertEqual(calls[0]['model'], 'example')
        self.assertNotIn('generationContextId', calls[0])
        self.assertFalse(self.c.gateway.provider_in_flight('A'))
        self.assertTrue(self.c.removeMultimodalProvider('A'))
        with self.assertRaisesRegex(ValueError, REMOVED):
            self.c.gateway.generate(body)
