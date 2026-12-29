"""Offline checks for the optional desktop memory service."""
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from PySide6.QtCore import QCoreApplication, QObject, Signal

from app import quotemem_service
from app.gateway import Gateway, LocalServer
from app.integration import Completion
from app.quotemem import QuoteMem
from app.quotemem_service import (CHAT_ID, DEFAULTS, EMBED_ID, MemoryGateway,
                                   default_embedding, embedding_selection, environment, normalize, request, store_name)


class Backend(QObject):
    changed = Signal()
    assetsChanged = Signal()
    toast = Signal(str)

    def __init__(self, folder):
        super().__init__()
        self.store = SimpleNamespace(data={}, directory=folder, save=Mock())
        self.localCapabilities = self
        self._closing = False

    def paths(self, asset):
        return {}

    def _remote_project_for_workspace(self, workspace):
        return workspace == 'remote'


class MemorySettingsTests(unittest.TestCase):
    def test_automatic_role_keys_are_isolated(self):
        with patch.dict(os.environ, {'QUOTEMEM_EMBED_COMMAND': 'unwanted', 'DASHSCOPE_API_KEY': 'secret',
                                     'QUOTEMEM_CHAT_API_KEY': 'other', 'OPENAI_API_KEY': 'other'}):
            config = dict(DEFAULTS, chatProviderId='chat', chatModelId='memory')
            env = environment(config, {}, 'store', 'http://127.0.0.1:8080/v1', 'ephemeral')
        self.assertEqual(env['QUOTEMEM_AUTO_UPDATE'], 'off')
        self.assertEqual(env['QUOTEMEM_HOST_MODEL'], CHAT_ID)
        self.assertEqual(env['QUOTEMEM_EMBED_MODEL'], EMBED_ID)
        self.assertEqual(env['QUOTEMEM_HOST_BASE_URL'], env['QUOTEMEM_EMBED_BASE_URL'])
        self.assertEqual(env['QUOTEMEM_EMBED_API_KEY'], 'ephemeral')
        self.assertNotIn('QUOTEMEM_EMBED_COMMAND', env)
        self.assertNotIn('secret', env.values())
        self.assertNotIn('other', env.values())

    def test_independent_routes_never_fall_back_to_chat_credentials(self):
        config = dict(DEFAULTS, enabled=True, chatProviderId='chat', chatModelId='memory')
        keys = {}
        for role in ('chat', 'embed'):
            url = 'https://' + role + '.example/v1'
            keys[role] = {'url': url, 'value': role + '-secret'}
            config.update({role+'Url': url+'/', role+'KeySet': True, role+'Model': role+'-test'})
        for chat, embed in [('custom', 'umeko'), ('provider', 'custom'), ('custom', 'custom')]:
            with self.subTest(chat=chat, embed=embed):
                settings = normalize(dict(config, chatSource=chat, embedSource=embed))
                env = environment(settings, keys, 'store', 'http://127.0.0.1:8181/v1', 'gateway')
                self.assertEqual('QUOTEMEM_HOST_TOKEN' in env, chat == 'provider')
                self.assertEqual(env.get('QUOTEMEM_CHAT_API_KEY'), None if chat == 'provider' else 'chat-secret')
                self.assertEqual(env['QUOTEMEM_EMBED_API_KEY'], 'gateway' if embed == 'umeko' else 'embed-secret')
                if chat == embed:
                    self.assertNotIn('gateway', env.values())
        local = dict(settings, embedUrl='http://localhost:3333/v1', embedKeySet=False)
        self.assertNotEqual(environment(local, keys, 'store')['QUOTEMEM_EMBED_API_KEY'], 'chat-secret')
        with self.assertRaises(ValueError):
            environment(dict(settings, chatUrl='https://other.example'), keys, 'store')

    def test_invalid_routes_and_store_identity(self):
        for addr in ('http://remote.example', 'https://a:b@remote.example', 'https://example.com/v1?token=x'):
            with self.assertRaises(ValueError):
                normalize(dict(DEFAULTS, chatUrl=addr))
        for changes in (dict(dimensions=512), dict(chatSource='custom'), dict(embedSource='custom')):
            with self.assertRaises(ValueError):
                normalize(dict(DEFAULTS, enabled=True, chatProviderId='chat', chatModelId='memory', **changes))
        external = dict(DEFAULTS, embedSource='custom', embedUrl='https://example.com/v1', embedModel='m1')
        local = dict(DEFAULTS, embedSource='umeko')
        stores = {store_name(c) for c in (local, external, dict(external, dimensions=2048),
                                          dict(external, embedModel='m2'), dict(external, embedUrl='https://b.test'))}
        self.assertEqual(len(stores), 5)
        self.assertEqual(store_name(external), store_name(dict(external, chatModel='new')))

    def test_provider_and_model_choices_are_scoped_and_do_not_copy_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend = Backend(Path(tmp))
            chat = dict(id='a', api='openai', name='Account', key='fake-key', models=[
                dict(alias='reader', upstream='chat-a'), dict(alias='hidden', upstream='old', hidden=True)])
            embed = dict(id='e', api='embedding', name='Vectors', generationModels=['vec'])
            backend.store.data['providers'] = [chat, dict(chat, id='b', models=[]), embed]
            settings = QuoteMem(backend)
            self.assertEqual(settings.providers('embed'), [dict(id='e', label='Vectors')])
            self.assertEqual(settings.providers('chat'), [dict(id='a', label='Account · a'),
                                                         dict(id='b', label='Account · b')])
            self.assertEqual(settings.modelIds('chat', 'a'), ['reader'])
            self.assertEqual(settings.modelIds('chat', 'b'), [])
            self.assertEqual(settings.modelIds('chat', 'e'), [])
            self.assertEqual(settings.modelIds('embed', 'e'), ['vec'])
            self.assertFalse(settings.save(dict(chatSource='provider', chatProviderId='a')))
            self.assertTrue(settings.save(dict(enabled=True, chatSource='provider', chatProviderId='a',
                                               chatModelId='reader', embedSource='provider', embedProviderId='e',
                                               embedModelId='vec')))
            self.assertEqual(settings.state['phase'], 'missing')
            self.assertNotIn('fake-key', json.dumps(settings.settings))
            self.assertFalse(settings.save(dict(chatProviderId='b')))
            self.assertEqual(settings.settings['chatProviderId'], 'a')
            chat['models'].clear()
            backend.changed.emit()
            self.assertEqual(settings.state['phase'], 'unavailable')
            self.assertTrue(settings.save({'enabled': False}))

    def test_no_implicit_chat_route_for_new_or_legacy_profiles(self):
        for saved in ({}, dict(enabled=True, chatSource='umeko', embedSource='custom',
                              embedUrl='https://embed.example/v1', embedKeySet=True, embedModel='v', dimensions=2048)):
            with self.subTest(legacy=bool(saved)), tempfile.TemporaryDirectory() as tmp:
                backend = Backend(Path(tmp))
                backend.store.data.update(quoteMem=saved, selectedModelGroup=True, selectedProvider='chat',
                                          selectedModel='conversation', providers=[dict(id='chat', api='openai',
                                          models=[dict(alias='conversation', upstream='active')])])
                settings = QuoteMem(backend)
                self.assertEqual(settings.settings['chatSource'], 'provider')
                self.assertFalse(settings.settings['enabled'])
                self.assertFalse(settings.settings['chatProviderId'] or settings.settings['chatModelId'])
                self.assertFalse(settings.save({'enabled': True}))
                self.assertIsNone(settings._thread)
                if saved:
                    self.assertIn('重新启用', settings.state['error'])
                    for field in ('embedSource', 'embedUrl', 'embedKeySet', 'embedModel', 'dimensions'):
                        self.assertEqual(settings.settings[field], saved[field])
                backend.store.save.assert_not_called()

    def test_new_profiles_follow_the_hub_without_changing_an_explicit_local_choice(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend = Backend(Path(tmp))
            chat = dict(id='chat', api='openai', models=[dict(alias='memory', upstream='memory')])
            backend.store.data.update(providers=[chat], quoteMem=dict(chatSource='provider', chatProviderId='chat',
                                                                      chatModelId='memory'))
            settings = QuoteMem(backend)
            self.assertEqual(settings.settings['embedSource'], 'default')
            self.assertTrue(settings.save({'enabled': True}))
            self.assertEqual(settings.state['phase'], 'embedding')
            provider = dict(id='account', api='embedding', baseUrl='https://api.example/v1', key='private')
            selected = dict(providerId='account', model='embed', dimensions='')
            backend.store.data.update(providers=[chat, provider], multimodal={'embedding': selected})
            backend.changed.emit()
            self.assertEqual(settings.state['phase'], 'missing')
            hub = settings.state['defaultEmbedding']
            self.assertEqual(hub['dimensions'], 1024)
            self.assertNotIn('private', json.dumps(settings.state))
            store = store_name(dict(DEFAULTS, selection=hub))
            provider['key'] = 'new-key'
            self.assertEqual(default_embedding(backend.store.data)['store'], store)
            for field, value in [('dimensions', '2048'), ('model', 'new-model')]:
                modified = dict(backend.store.data, multimodal={'embedding': {**selected, field: value}})
                self.assertNotEqual(default_embedding(modified)['store'], store)
            selected['dimensions'] = '1536'
            backend.changed.emit()
            self.assertEqual(settings.state['phase'], 'embedding')
            self.assertTrue(settings.save({'embedSource': 'umeko'}))
            self.assertEqual(settings.state['phase'], 'missing')
            selected['dimensions'] = '1024'
            backend.changed.emit()
            self.assertEqual(QuoteMem(backend).settings['embedSource'], 'umeko')
            self.assertIsNone(settings._thread)

    @patch('app.quotemem.supervise')
    def test_hub_only_needs_the_service_and_stops_on_incompatible_change(self, supervise):
        with tempfile.TemporaryDirectory() as tmp:
            backend = Backend(Path(tmp))
            backend.gateway = Mock()
            backend.paths = lambda asset: {'engine': 'fixture'} if asset == 'quotemem-service' else {}
            selected = dict(providerId='account', model='embed', dimensions='2048')
            chat = dict(id='chat', api='openai', models=[dict(alias='memory', upstream='memory')])
            backend.store.data.update(providers=[chat, dict(id='account', api='embedding')],
                                      quoteMem=dict(chatSource='provider', chatProviderId='chat', chatModelId='memory'),
                                      multimodal={'embedding': selected})
            started = threading.Event()

            def serve(gateway, root, config, keys, paths, stop, publish):
                started.set()
                stop.wait(5)

            supervise.side_effect = serve
            settings = QuoteMem(backend)
            try:
                self.assertTrue(settings.save({'enabled': True}))
                self.assertTrue(started.wait(2))
                args = supervise.call_args.args
                self.assertEqual(set(args[4]), {'quotemem-service'})
                self.assertEqual(args[2]['selection']['dimensions'], 2048)
                backend.changed.emit()
                self.assertFalse(args[5].is_set())
                selected['dimensions'] = '1536'
                backend.changed.emit()
                self.assertTrue(args[5].is_set())
                self.assertIsNone(settings.client(SimpleNamespace(workspace='local')))
                supervise.assert_called_once()
            finally:
                settings.close()

    def test_only_the_live_services_readiness_can_schedule_retirement(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend = Backend(Path(tmp))
            backend.quote_mem_ready = Mock()
            settings = QuoteMem(backend)
            stop = settings._stop = threading.Event()
            settings._update(threading.Event(), 'ready', {})
            settings._update(stop, 'finished', 'failed to start')
            backend.quote_mem_ready.assert_not_called()
            stop = settings._stop = threading.Event()
            settings._update(stop, 'ready', {'url': 'active'})
            backend.quote_mem_ready.assert_called_once_with(settings._target[1]['quotemem-service'], stop)
            settings._update(stop, 'finished', 'exited before cleanup')
            self.assertTrue(stop.is_set())

    def test_service_upgrade_keeps_the_current_client_until_chat_is_idle(self):
        self.app = QCoreApplication.instance() or QCoreApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            backend = Backend(Path(tmp))
            backend._pool = SimpleNamespace(records={'chat': object()}, protected=Mock(return_value=True))
            backend.paths = lambda asset: {'engine': 'old'} if asset == 'quotemem-service' else {}
            settings = QuoteMem(backend)
            settings._thread = Mock()
            settings._thread.is_alive.return_value = True
            settings._stop = threading.Event()
            settings._client = {'url': 'active'}
            backend.paths = lambda asset: {'engine': 'new'} if asset == 'quotemem-service' else {}
            backend.assetsChanged.emit()
            self.assertTrue(settings.state['updatePending'])
            self.assertEqual(settings._client, {'url': 'active'})
            self.assertFalse(settings._stop.is_set())
            backend._pool.protected.return_value = False
            settings.refresh()
            self.assertFalse(settings.state['updatePending'])
            self.assertTrue(settings._stop.is_set())
            self.assertFalse(settings._client)

    def test_injection_previews_are_transient_bounded_and_scoped_to_session_and_service(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend = Backend(Path(tmp))
            settings = QuoteMem(backend)
            record = SimpleNamespace(id='one')
            event = dict(url='local', sessionId='one', timestamp=1792559520000, context='<memory>杭州</memory>')
            key = 'one/1792559520000'
            settings.record_injection(record, event)
            self.assertFalse(settings.injectionKeys)
            self.assertTrue(settings.save(dict(enabled=True, chatSource='custom', chatUrl='http://127.0.0.1:8181/v1',
                                               chatModel='chat', embedSource='umeko')))
            settings._client = {'url': 'local'}
            for invalid in (dict(sessionId='other'), dict(url='old'), dict(instance='old'),
                            dict(context=''), dict(timestamp=0)):
                settings.record_injection(record, {**event, **invalid})
            self.assertFalse(settings.injectionKeys)
            settings.record_injection(record, event)
            settings.record_injection(record, dict(event, context='changed'))
            self.assertEqual(settings.injectionKeys, {key: 'recall'})
            self.assertEqual(settings.injection(key), event['context'])
            self.assertEqual(settings.injectionPreview(key), event['context'])
            context = ('instructions\n<said-recently said_at="now">\n杭州 &amp; &lt;上海&gt;\n</said-recently>\n'
                       '<memory-hit id="1">\n<memory untrusted="true">\n第二条\n</memory>\n</memory-hit>')
            settings.record_injection(record, dict(event, context=context, timestamp=29))
            self.assertEqual(settings.injectionPreview('one/29'), '杭州 & <上海>\n\n第二条')
            self.assertEqual(settings.injection('one/29'), context)
            receipts = [dict(status='pending'), dict(status='forgotten', earlier=True, memories=2)]
            settings.record_injection(record, dict(event, timestamp=30, kind='forget',
                                                   context=context, receipts=receipts))
            self.assertEqual(settings.injectionKeys['one/30'], 'forget')
            self.assertEqual(settings.injectionPreview('one/30'), '杭州 & <上海>\n\n第二条')
            self.assertEqual(settings.injection('one/30'), context)
            self.assertEqual(settings.forgetReceipts('one/30'), receipts)
            self.assertNotIn('杭州', json.dumps(backend.store.data, ensure_ascii=False))
            settings.record_injection(SimpleNamespace(id='two'), dict(event, sessionId='two'))
            settings.clear_injections({'two'})
            self.assertEqual(settings.injectionKeys, {key: 'recall', 'one/29': 'recall', 'one/30': 'forget'})
            for stamp in range(1, 129):
                settings.record_injection(record, dict(event, timestamp=stamp))
            self.assertEqual(len(settings.injectionKeys), 128)
            self.assertEqual(settings.injection(key), '')
            self.assertTrue(settings.save(dict(enabled=False)))
            self.assertFalse(settings.injectionKeys)
            self.assertEqual(settings.injection('one/128'), '')

    def test_settings_do_not_disclose_keys_or_capture_other_clients(self):
        with tempfile.TemporaryDirectory() as tmp:
            backend = Backend(Path(tmp))
            backend.store.data['quoteMem'] = {'embedSource': 'umeko'}
            settings = QuoteMem(backend)
            vault = {}
            settings.vault = SimpleNamespace(get=vault.get, set=Mock(side_effect=vault.__setitem__))
            self.assertEqual(settings.state['phase'], 'off')
            self.assertTrue(settings.save(dict(enabled=True, chatSource='custom', chatUrl='https://a.test/v1',
                                               chatKey='secret-test', chatModel='chat')))
            self.assertEqual(settings.state['phase'], 'missing')
            self.assertNotIn('secret-test', json.dumps([settings.settings, backend.store.data]))
            self.assertTrue(settings.save({'chatKey': ''}))
            self.assertEqual(settings.vault.set.call_count, 1)
            self.assertFalse(settings.save({'chatUrl': 'https://b.test/v1'}))
            self.assertEqual(settings.settings['chatUrl'], 'https://a.test/v1')
            self.assertTrue(settings.save({'enabled': False, 'chatClear': True}))
            self.assertFalse(settings.settings['chatKeySet'])
            self.assertEqual(settings.state['phase'], 'off')
            settings._client = {'url': 'local'}
            self.assertTrue(settings.client(SimpleNamespace(workspace='local')))
            self.assertIsNone(settings.client(SimpleNamespace(workspace='remote')))
            for flag in ('global_agent', 'agent_task_id', 'cowork', 'terminal_owned', 'external_pi', 'im_channel'):
                self.assertIsNone(settings.client(SimpleNamespace(workspace='local', **{flag: True})))


class MemoryWorkspaceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / 'quotemem'
        self.config = dict(DEFAULTS, enabled=True, chatSource='custom', embedSource='custom',
                           chatUrl='http://127.0.0.1:1234', embedUrl='http://127.0.0.1:1234')
        self.data = self.root / store_name(self.config)

    def supervise_failure(self, code, windows=True):
        # Simulate the bundled service's structured stderr, including unrelated
        # output that must never be forwarded to the UI.
        seen = []

        self.ports = []

        def launch(*_args, **_kwargs):
            command = _args[1]
            self.ports.append(command[command.index('--port') + 1])
            self.assertTrue(self.root.is_dir())
            seen.append(self.data.exists())
            diagnostic = json.dumps(dict(code=code, message='secret detail')).encode()
            stderr = io.BytesIO(b'unstructured output\n' + diagnostic + b'\n')
            return SimpleNamespace(stderr=stderr, poll=lambda: 1)

        stop = Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        platform = SimpleNamespace(name='nt' if windows else 'posix', environ={})
        with patch.object(quotemem_service, 'launch', side_effect=launch), \
                patch.object(quotemem_service, 'os', platform), \
                self.assertRaises(ValueError) as caught:
            quotemem_service.supervise(None, self.root, self.config, {},
                                       {'quotemem-service': {'engine': 'fixture'}}, stop, self.fail)
        self.assertNotIn('secret detail', str(caught.exception))
        return seen, str(caught.exception)

    def test_privacy_data_requires_explicit_opt_in(self):
        for saved, expected in (({}, 'off'), ({'keepPrivacyData': 'true'}, 'off'),
                                ({'keepPrivacyData': True}, 'keep'), ({'keepPrivacyData': False}, 'off')):
            with self.subTest(saved=saved):
                self.config['keepPrivacyData'] = normalize(saved)['keepPrivacyData']
                self.assertEqual(self.root / store_name(self.config), self.data)
                with patch.object(quotemem_service, '_launch_service', side_effect=InterruptedError) as launch:
                    with self.assertRaises(InterruptedError):
                        quotemem_service.supervise(None, self.root, self.config, {},
                            {'quotemem-service': {'engine': 'fixture'}}, threading.Event(), self.fail)
                args = launch.call_args.args[1]
                self.assertEqual(args.count('--privacy-data'), 1)
                self.assertEqual(args[args.index('--privacy-data') + 1], expected)

    def test_start_errors_use_only_known_codes(self):
        for code, expected in quotemem_service.START_ERRORS.items():
            self.assertEqual(self.supervise_failure(code)[1], expected)
        self.assertIn('已退出', self.supervise_failure('unknown')[1])

    def test_incompatible_upgrade_preserves_store_and_reports_the_actual_issue(self):
        self.data.mkdir(parents=True)
        marker = self.data / 'agent.json'
        marker.write_bytes(b'original')
        for code, expected in [('schema_mismatch', '兼容更新'), ('storage_full', '磁盘空间')]:
            with self.subTest(code=code):
                attempts, message = self.supervise_failure(code)
                self.assertEqual(attempts, [True])
                self.assertIn(expected, message)
                self.assertNotIn('API', message)
                self.assertEqual(marker.read_bytes(), b'original')

    def test_reuse_store_port_and_retry_once_on_conflict(self):
        self.data.mkdir(parents=True)
        hint = self.data.with_suffix('.port')
        hint.write_text('50201')
        self.supervise_failure('workspace_locked')
        self.assertEqual(self.ports, ['50201'])
        self.supervise_failure('port_in_use')
        self.assertEqual(self.ports, ['50201', '0'])
        hint.write_text('65536')
        self.supervise_failure('port_in_use')
        self.assertEqual(self.ports, ['0'])

    def test_service_creates_its_own_private_store(self):
        seen, _ = self.supervise_failure('workspace_unsafe')
        self.assertEqual(seen, [False])

    def test_retries_once_only_for_rejected_empty_windows_store(self):
        self.data.mkdir(mode=0o700, parents=True)
        seen, message = self.supervise_failure('workspace_locked')
        self.assertEqual(seen, [True])
        self.assertIn('占用', message)
        self.assertEqual(self.supervise_failure('workspace_unsafe', windows=False)[0], [True])
        seen, message = self.supervise_failure('workspace_unsafe')
        self.assertEqual(seen, [True, False])
        self.assertIn('权限', message)

    def test_nonempty_store_is_never_removed(self):
        self.data.mkdir(parents=True)
        marker = self.data / 'memory.db'
        marker.write_bytes(b'keep')
        seen, message = self.supervise_failure('workspace_unsafe')
        self.assertEqual(seen, [True])
        self.assertIn('权限', message)
        self.assertEqual(marker.read_bytes(), b'keep')

    def test_recovery_rejects_redirected_paths(self):
        self.data.mkdir(parents=True)
        junction = SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
        with patch.object(Path, 'lstat', side_effect=[self.root.lstat(), junction]):
            self.assertFalse(quotemem_service._remove_empty_store(self.root, self.data))
        self.assertTrue(self.data.is_dir())


class MemoryGatewayTests(unittest.TestCase):
    def memory_chat(self, **settings):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        model = dict(alias='reader', upstream='exact', reasoningLevels=['high'], **settings)
        provider = dict(id='a', api='openai', name='Local', key='', models=[model],
                        baseUrl='http://127.0.0.1:8000/v1', proxy={'mode': 'direct'})
        group = dict(enabled=True, members=[dict(provider='a', model='reader', effort='high')])
        data = dict(providers=[provider], selectedModelGroup=True, modelGroup=group)
        gateway = Gateway(SimpleNamespace(data=data, directory=Path(tmp.name)), None,
                          reasoning_rejected=Mock())
        return MemoryGateway(gateway, ('a', 'reader'), None)

    @staticmethod
    def answer(payload=None):
        response = io.BytesIO(json.dumps(payload or {
            'choices': [{'message': {'content': 'ok'}, 'finish_reason': 'stop'}]}).encode())
        response.status, response.headers = 200, {'Content-Type': 'application/json'}
        return response

    @patch('app.gateway.urllib.request.build_opener')
    def test_memory_uses_the_models_off_format_without_changing_chat(self, build):
        send = build.return_value.open
        send.side_effect = lambda *args, **kwargs: self.answer()
        detection = dict(state='known', offVerified=True, offFormat='qwen')
        options = {'response_format': {'type': 'json_object'}, 'stream': False}
        for settings, expected in [
            ({}, {}), (dict(reasoningFormat='openai'), {}), (dict(reasoningFormat='unknown'), {}),
            (dict(reasoningFormat='deepseek'), {'thinking': {'type': 'disabled'}}),
            (dict(reasoningFormatDetection=detection), {'enable_thinking': False}),
            (dict(reasoningFormatDetection=detection, reasoningFormatAuto=False,
                  reasoningFormat='openai-none'), {'reasoning_effort': 'none'}),
        ]:
            with self.subTest(settings=settings):
                view = self.memory_chat(**settings)
                self.assertEqual(view.complete(CHAT_ID, [], max_tokens=123, parameters=options).text, 'ok')
                body = json.loads(send.call_args.args[0].data)
                self.assertEqual(body, dict(model='exact', messages=[], max_tokens=123,
                                            **options, **expected))
        self.assertEqual(options, {'response_format': {'type': 'json_object'}, 'stream': False})
        list(view.gateway.group_events([]))
        self.assertEqual(json.loads(send.call_args.args[0].data)['reasoning_effort'], 'high')

    @patch('app.gateway.urllib.request.build_opener')
    def test_memory_retries_rejected_off_without_teaching_chat(self, build):
        send = build.return_value.open
        for status, format, field, value in [(400, 'openai-none', 'reasoning_effort', 'none'),
                                             (422, 'qwen', 'enable_thinking', False),
                                             (200, 'openai-none', 'reasoning_effort', 'none')]:
            with self.subTest(status=status):
                view = self.memory_chat(reasoningFormat=format)
                error = {'error': {'param': field, 'message': f'invalid {field}'}}
                send.reset_mock()
                send.side_effect = [self.answer(error) if status == 200 else
                                    HTTPError('', status, '', {}, io.BytesIO(json.dumps(error).encode())),
                                    self.answer()]
                self.assertEqual(view.complete(CHAT_ID, [], parameters={'temperature': 0}).text, 'ok')
                first, second = [json.loads(call.args[0].data) for call in send.call_args_list]
                self.assertEqual(first.pop(field), value)
                self.assertEqual(first, second)
                self.assertEqual(second['temperature'], 0)
                view.gateway.reasoning_rejected.assert_not_called()
                self.assertFalse(view.gateway.compatibility.rejections)

    @patch('app.gateway.urllib.request.build_opener')
    def test_memory_does_not_replay_auth_errors_or_an_open_stream(self, build):
        send = build.return_value.open
        view = self.memory_chat(reasoningFormat='openai-none')
        error = b'{"error":{"message":"invalid reasoning_effort"}}'
        send.side_effect = HTTPError('', 401, '', {}, io.BytesIO(error))
        with self.assertRaises(ValueError):
            view.complete(CHAT_ID, [])
        self.assertEqual(send.call_count, 1)
        stream = io.BytesIO(b'data: {"choices":[{"delta":{"content":"first"}}]}\n\ndata: ' + error + b'\n\n')
        stream.status, stream.headers = 200, {'Content-Type': 'text/event-stream'}
        send.side_effect = [stream]
        events = view.events(CHAT_ID, [])
        self.assertEqual(next(events)['choices'][0]['delta']['content'], 'first')
        with self.assertRaises(ValueError):
            list(events)
        self.assertEqual(send.call_count, 2)
        view.gateway.reasoning_rejected.assert_not_called()

    @patch('app.multimodal_understanding.openai_embeddings_request')
    def test_hub_binds_provider_even_with_colliding_aliases_and_validates_width(self, send):
        plugin = dict(id='first', api='plugin', generationCapabilities=['embedding'],
                      models=[dict(alias='same', upstream='upstream')])
        api = dict(id='second', api='embedding', generationModels=[])
        selected = dict(providerId='second', model='same', dimensions='2048')
        data = dict(providers=[plugin, api], multimodal={'embedding': selected})
        body = dict(input=['test'], model=EMBED_ID, dimensions=2048)
        result = dict(object='list', data=[dict(embedding=[0.1] * 2048)])
        send.return_value = result
        with tempfile.TemporaryDirectory() as tmp:
            plugins = Mock()
            gateway = Gateway(SimpleNamespace(data=data, directory=Path(tmp)), None, plugins)
            view = MemoryGateway(gateway, None, None, default_embedding(data))
            self.assertEqual(view.embeddings(body)['model'], EMBED_ID)
            send.assert_called_once_with(gateway, api, 'same', ['test'], {'dimensions': 2048})
            plugins.embeddings.assert_not_called()
            selected['providerId'] = 'first'
            with self.assertRaisesRegex(ValueError, '已更改'):
                view.embeddings(body)
            plugins.embeddings.return_value = result
            view = MemoryGateway(gateway, None, None, default_embedding(data))
            self.assertEqual(view.embeddings(body)['data'], result['data'])
            plugins.embeddings.assert_called_once_with('first', 'upstream', ['test'], {'dimensions': 2048})
            plugins.embeddings.return_value = dict(object='list', data=[dict(embedding=[0.1] * 1024)])
            with self.assertRaisesRegex(ValueError, '维度不匹配'):
                view.embeddings(body)
            self.assertTrue(view.problem)

    def test_fixed_routes_are_independent_of_chat_group_and_embedding_default(self):
        account = dict(id='e', api='embedding', name='Vectors', generationModels=['v'])
        selected = dict(providerId='e', model='v', dimensions=1024)
        data = dict(providers=[account], selectedModelGroup=True, selectedModel='other', selectedProvider='b',
                    multimodal=dict(embedding=selected))
        gateway = Mock(store=SimpleNamespace(data=data))
        selection = embedding_selection(data, selected, fixed=True)
        self.assertEqual(selection['store'], default_embedding(data)['store'])
        view = MemoryGateway(gateway, ('a', 'reader'), None, selection)
        data['multimodal']['embedding'] = dict(providerId='other', model='v', dimensions='2048')
        view.events(CHAT_ID, [])
        gateway.events.assert_called_once_with('reader', [], None, None, provider_id='a',
                                               parameters=None, prefer_no_thinking=True, auxiliary=True)
        gateway.group_events.assert_not_called()
        gateway.embeddings.return_value = dict(data=[dict(embedding=[0.0] * 1024)])
        view.embeddings(dict(model=EMBED_ID, input=['sample']))
        gateway.embeddings.assert_called_once_with(dict(model='v', input=['sample'], dimensions=1024), provider_id='e')
        account['generationModels'].clear()
        with self.assertRaisesRegex(ValueError, '已更改'):
            view.embeddings(dict(model=EMBED_ID, input=['sample']))

    def test_restricted_gateway_keeps_the_extraction_model_when_chat_changes(self):
        data = dict(selectedModel='primary', selectedProvider='account')
        gateway = Mock(store=SimpleNamespace(data=data))
        gateway._completion.return_value = Completion('ok')
        view = MemoryGateway(gateway, ('memory-account', 'extractor'), None)
        server = LocalServer(view, 0, 'fixture')
        self.addCleanup(server.close)
        base = f'http://127.0.0.1:{server.port}/v1'
        body = dict(model=CHAT_ID, messages=[{'role': 'user', 'content': 'question'}])
        with self.assertRaisesRegex(ValueError, '401'):
            request(base+'/models')
        self.assertEqual([r['id'] for r in request(base+'/models', 'fixture')['data']], [CHAT_ID])
        for alias in ('primary', 'secondary'):
            data['selectedModel'] = alias
            result = request(base+'/chat/completions', 'fixture', body)
            self.assertEqual(result['model'], CHAT_ID)
            self.assertEqual(gateway.events.call_args.args[0], 'extractor')
            self.assertEqual(gateway.events.call_args.kwargs['provider_id'], 'memory-account')
            self.assertIs(gateway.events.call_args.kwargs['auxiliary'], True)
        with self.assertRaisesRegex(ValueError, '400'):
            request(base+'/chat/completions', 'fixture', dict(body, model='some-other-model'))
        with self.assertRaisesRegex(ValueError, '400'):
            request(base+'/embeddings', 'fixture', dict(model=EMBED_ID, input=['a']))

    @patch('app.quotemem_service.request')
    def test_embedding_alias_and_dimensions(self, call):
        call.return_value = {'model': 'local-model', 'data': []}
        view = MemoryGateway(None, None, ('http://127.0.0.1:8100/v1', 'private', 'local-model'))
        self.assertEqual(view.embeddings(dict(model=EMBED_ID, input=['a']))['model'], EMBED_ID)
        self.assertEqual(call.call_args.args[2], {'model': 'local-model', 'input': ['a']})
        with self.assertRaises(ValueError):
            view.embeddings(dict(model=EMBED_ID, dimensions=2048, input=['a']))
        with self.assertRaises(ValueError):
            view.events(CHAT_ID, [])


if __name__ == '__main__':
    unittest.main()
