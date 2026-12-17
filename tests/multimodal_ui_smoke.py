"""Offscreen settings and real Pi -> private gateway -> local fake provider round trip.

Assertions follow saved state and completion events, never animation/frame timing.
Run with --screenshots to capture the documented Chinese and English examples.
"""
import base64
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')

from PySide6.QtCore import Q_ARG, QBuffer, QByteArray, QCoreApplication, QEventLoop, QIODevice, QMetaObject, QTimer, Qt, QUrl
from PySide6.QtGui import QColor, QImage, QPainter
from app.multimodal_settings import DEFAULTS
from app.storage import Store
from app.transcripts import preview
from umeko_provider_sdk.packages import pack_package


def until(predicate, detail):
    def ready():
        try:
            return predicate()
        except AssertionError:
            return False
    if ready():
        return
    loop = QEventLoop()
    tick = QTimer()
    tick.setInterval(0)
    tick.timeout.connect(lambda: loop.quit() if ready() else None)
    deadline = QTimer()
    deadline.setSingleShot(True)
    deadline.timeout.connect(loop.quit)
    tick.start()
    deadline.start(60000)
    loop.exec()
    tick.stop()
    deadline.stop()
    assert ready(), detail()


def find(window, name):
    stack = [window.contentItem()]
    while stack:
        item = stack.pop()
        if item.objectName() == name:
            return item
        stack.extend(item.childItems())
    raise AssertionError('Missing QML item: ' + name)


def screenshot(window, destination):
    # Documentation only: let existing visual transitions finish before capture.
    # Test assertions never use this delay or depend on animation pacing.
    loop = QEventLoop()
    QTimer.singleShot(500, loop.quit)
    window.requestUpdate()
    loop.exec()
    if not window.grabWindow().save(str(destination)):
        raise OSError('Could not save documentation screenshot')


def image_fixture():
    image = QImage(640, 240, QImage.Format_RGB32)
    image.fill(QColor('#e7f1ed'))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor('#b4cfc1'))
    painter.drawEllipse(390, 25, 160, 160)
    painter.setBrush(QColor('#577e6c'))
    painter.drawRoundedRect(50, 115, 520, 90, 24, 24)
    painter.setBrush(QColor('#d9bca0'))
    painter.drawRoundedRect(85, 55, 150, 125, 24, 24)
    painter.end()
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    assert image.save(buffer, 'PNG')
    return bytes(data)


def audio_fixture():
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(8000)
        sound.writeframes(b'\0\0' * 800)
    return buffer.getvalue()


class FakeProvider(BaseHTTPRequestHandler):
    image = b''
    audio = audio_fixture()
    generated = []
    model_requests = []
    releases = {}

    def log_message(self, *_):
        pass

    def respond(self, data, content_type='application/json'):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.send_response(200)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path == '/v1/images/generations':
            self.generated.append(('image', body))
            assert self.releases['image'].wait(45)
            return self.respond({'data': [{'b64_json': base64.b64encode(self.image).decode()}]})
        if self.path == '/v1/audio/speech':
            self.generated.append(('speech', body))
            assert self.releases['speech'].wait(45)
            return self.respond(self.audio, 'audio/wav')
        assert self.path == '/v1/chat/completions', self.path
        self.model_requests.append(body)
        completed = {m.get('tool_call_id') for m in body['messages'] if m['role'] == 'tool'}
        if 'image-call' not in completed:
            call = {'id': 'image-call', 'name': 'image_gen', 'arguments': {'prompt': 'A calm green studio illustration', 'output_filename': 'generated-image.png'}}
        elif 'voice-list' not in completed:
            call = {'id': 'voice-list', 'name': 'voice_gen', 'arguments': {'config': {}}}
        elif 'voice-switch' not in completed:
            call = {'id': 'voice-switch', 'name': 'voice_gen', 'arguments': {'config': {'voice': 'new-voice'}}}
        elif 'voice-call' not in completed:
            call = {'id': 'voice-call', 'name': 'voice_gen', 'arguments': {'text': 'Welcome to your creative workspace.', 'format': 'wav', 'output_filename': 'generated-voice.wav'}}
        else:
            call = None
        text = '图片和语音文件已生成，可以点击下方文件查看。' if '中文' in json.dumps(body['messages'], ensure_ascii=False) else 'The image and voice file are ready. Open them from the cards below.'
        message = {'role': 'assistant', 'content': None, 'tool_calls': [{'id': call['id'], 'type': 'function', 'function': {'name': call['name'], 'arguments': json.dumps(call['arguments'])}}]} if call else {'role': 'assistant', 'content': text}
        self.respond({'id': 'local-completion', 'object': 'chat.completion', 'created': 1, 'model': 'test-image-model',
                      'choices': [{'index': 0, 'message': message, 'finish_reason': 'tool_calls' if call else 'stop'}],
                      'usage': {'prompt_tokens': 20, 'completion_tokens': 20, 'total_tokens': 40}})


def run():
    with tempfile.TemporaryDirectory(prefix='umeko-multimodal-ui-') as temporary_profile:
        profile = str(Path(temporary_profile).resolve())
        os.environ['UMEKO_DATA_DIR'] = profile
        store = Store(Path(profile))
        store.data['agent'].update(agentDir=str(Path(profile) / 'agent'), autoCompaction=False)
        store.data['server']['port'] = 0
        store.save()
        server = ThreadingHTTPServer(('127.0.0.1', 0), FakeProvider)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        with patch('app.provider_plugins.BundledProviders.sync', return_value=[]), \
                patch('app.tray.QSystemTrayIcon.isSystemTrayAvailable', return_value=False), \
                patch('app.tray.QSystemTrayIcon.showMessage'), \
                patch('app.controller.QDesktopServices.openUrl', return_value=True):
            from main import create_application
            app, engine, backend = create_application()
            # A new profile's daily pet greeting can make the model busy
            # during any of the settings edits, depending on local time.
            backend.desktopPlugins.pet.configure({'soulHooksEnabled': False}, persist=False)
            # The fake provider scripts media tool calls. Keep unrelated
            # reasoning probes out of its request log and settings writes.
            backend._reasoning_discovery.refresh = lambda *_args, **_kwargs: False
            assert backend.saveDesktopSettings('{"composerSuggestions":false}')
        window = engine.rootObjects()[0]
        warnings = []
        notices = []
        backend.toast.connect(notices.append)
        engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
        FakeProvider.image = image_fixture()
        approvals = []
        def approve():
            if backend.pendingApproval:
                approvals.append(dict(backend.pendingApproval))
                backend.respondApproval(True)
        backend.approvalChanged.connect(approve)
        try:
            window.resize(1320, 1200)
            base_url = f'http://127.0.0.1:{server.server_port}/v1'
            assert backend.saveProvider('', 'Chat LLM', 'openai', base_url, 'local-test-key', 'test-image-model')
            chat_id = backend.store.data['selectedProvider']
            backend.store.data['providers'][0]['proxy'] = {'mode': 'direct', 'url': ''}
            workspace = Path(profile) / 'workspace'
            workspace.mkdir()
            backend.store.data['workspace'] = str(workspace)
            backend._view.workspace = str(workspace)
            backend.changed.emit()
            window.setProperty('page', 'settings')
            window.setProperty('settingsTab', 0)
            assert QMetaObject.invokeMethod(find(window, 'multimodalSettingsEntry'), 'clicked')
            until(lambda: find(window, 'multimodalSettings').isVisible(), lambda: str(warnings))

            def click(name):
                control = find(window, name)
                assert control.isVisible() and QMetaObject.invokeMethod(control, 'clicked'), name
                QCoreApplication.processEvents()

            def category(kind):
                click('multimodalCategory_' + kind)
                name = 'auxiliaryVisionModel' if kind == 'vision' else kind + 'GenerationModel'
                until(lambda: find(window, name).isVisible(), lambda: str(warnings))

            def visible(name):
                try:
                    return find(window, name).isVisible()
                except AssertionError:
                    return False

            assert not find(window, 'apiProvidersSection').isVisible()
            for kind in ('vision', 'image', 'speech', 'transcription', 'video'):
                assert find(window, 'multimodalCategory_' + kind).isVisible()
                category(kind)
                if kind != 'vision':
                    assert find(window, kind + 'GenerationModel').property('count') == 1
                    switch = find(window, kind + 'ToolEnabled')
                    assert not switch.isEnabled() and not switch.property('checked')
                    names = {'image': 'image_gen', 'speech': 'voice_gen', 'video': 'video_gen',
                             'transcription': 'audio_recognition'}
                    assert find(window, kind + 'ToolName').property('text') == names[kind]
                else:
                    assert find(window, 'auxiliaryVisionToolName').property('text') == 'analyze_image'
                if kind == 'transcription':
                    assert not find(window, 'transcriptionVoiceInputToggle').isEnabled()
                click('backMultimodalSettings')

            fixture = Path(profile) / 'provider-fixture'
            shutil.copytree(ROOT / 'provider_dev/examples/echo-provider', fixture)
            manifest_path = fixture / 'manifest.json'
            manifest = json.loads(manifest_path.read_text())
            archive = Path(profile) / 'provider-fixture.zip'
            manager = backend.providerPlugins
            url = QUrl.fromLocalFile(str(archive)).toString()
            pack_package(fixture, archive)
            assert manager.importChatZip(url)
            language_package = 'uninstallPlugin_' + manifest['id'] + '_' + manifest['version']
            manifest.update(id='fixture-image', generationCapabilities=['image'])
            manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
            pack_package(fixture, archive)
            assert manager.importZip(url)
            generation_id = backend.multimodalProviders[0]['id']
            generation_package = 'uninstallPlugin_fixture-image_' + manifest['version']
            click('backMultimodalSettings')
            assert visible(language_package) and not visible(generation_package)
            assert not visible('mappingProvider_' + generation_id)
            click('multimodalSettingsEntry')
            category('speech')
            assert not visible(generation_package)
            click('backMultimodalSettings')
            category('image')
            assert visible(generation_package) and not visible(language_package)
            assert visible('editGenerationProvider_' + generation_id)
            manager.remove(generation_id)
            assert visible(generation_package), 'An installed package remains manageable without accounts'
            click('addPluginAccount_fixture-image_' + manifest['version'])
            added = backend.multimodalProviders[0]['id']
            assert added != generation_id and visible('editGenerationProvider_' + added)
            assert manager.uninstall('fixture-image', manifest['version'])
            click('backMultimodalSettings')

            category('transcription')
            click('addGenerationProvider')
            assert visible('importGenerationZip')
            click('imageProvider_openai-transcription')
            find(window, 'imageProviderCustomName').setProperty('text', 'Fixture ASR API')
            find(window, 'imageProviderCustomUrl').setProperty('text', base_url)
            find(window, 'imageProviderKey').setProperty('text', 'fixture-asr-key')
            find(window, 'newGenerationModel').setProperty('text', 'asr-api-model')
            click('addGenerationModel')
            assert find(window, 'saveImageProvider').isEnabled()
            click('saveImageProvider')
            native_id = next((row['id'] for row in backend.multimodalProviders if row['api'] == 'transcription'), None)
            assert native_id, (notices[-2:], warnings)
            assert visible('editGenerationProvider_' + native_id)

            manifest.update(id='fixture-transcription', generationCapabilities=['transcription'])
            manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
            pack_package(fixture, archive)
            assert not manager.importChatZip(url)
            assert not manager.importGenerationZip(url, 'speech')
            plugin_id = manager.importGenerationZip(url, 'transcription')
            assert plugin_id and visible('editGenerationProvider_' + plugin_id)
            control = backend._umeko_control
            catalog_update = control.execute({
                'operation': 'plugins.generationModels',
                'arguments': {'id': plugin_id, 'kind': 'transcription', 'config': {'models': ['asr-zip-model']}},
            })
            assert catalog_update['ok'], catalog_update
            catalog = control.execute({'operation': 'generation.get'})
            account = next(row for row in catalog['providers'] if row['id'] == plugin_id)
            assert account['models']['transcription'] == ['asr-zip-model'], catalog
            assert catalog['toolSelections']['transcription'] is None
            assert not catalog['voiceInput']['enabled']
            assert 'fixture-asr-key' not in json.dumps(catalog)

            model = find(window, 'transcriptionGenerationModel')
            correction = find(window, 'transcriptionCorrectionModel')
            voice_card = find(window, 'voiceInputSettingsCard')
            mic_test = find(window, 'transcriptionMicTestButton')
            ancestor = correction
            while ancestor is not None and ancestor != voice_card:
                ancestor = ancestor.parentItem()
            assert ancestor == voice_card
            until(lambda: model.property('count') == 3 and correction.property('count') == 2,
                  lambda: str(warnings))
            assert correction.mapToItem(voice_card, correction.boundingRect().center()).y() > mic_test.mapToItem(
                voice_card, mic_test.boundingRect().center()).y()
            assert QMetaObject.invokeMethod(model, 'activated', Q_ARG(int, 2))
            assert backend.multimodalPreferences['transcription']['providerId'] == plugin_id, notices[-2:]
            assert QMetaObject.invokeMethod(correction, 'activated', Q_ARG(int, 1))
            assert backend.multimodalPreferences['transcription']['correctionProviderId'] == chat_id, notices[-2:]
            mic_toggle = find(window, 'transcriptionVoiceInputToggle')
            assert mic_toggle.isEnabled()
            mic_toggle.setProperty('checked', True)
            click('transcriptionVoiceInputToggle')
            assert Store(Path(profile)).data['multimodal']['transcription']['voiceInputEnabled']
            mic_toggle.setProperty('checked', False)
            click('transcriptionVoiceInputToggle')
            configured = {'providerId': plugin_id, 'model': 'asr-zip-model',
                          'correctionProviderId': chat_id,
                          'correctionModel': 'test-image-model', 'toolEnabled': False,
                          'voiceInputEnabled': False, 'microphoneId': ''}
            saved = Store(Path(profile)).data['multimodal']['transcription']
            assert saved == configured, (saved, configured, notices[-2:], warnings)
            assert not backend.voiceInput.enabled
            configured_enabled = {**configured, 'voiceInputEnabled': True}
            enabled = control.execute({
                'operation': 'generation.configure',
                'arguments': {'config': {'transcription': {'providerId': plugin_id, 'model': 'asr-zip-model',
                                                          'toolEnabled': True, 'voiceInputEnabled': True}}},
            })
            assert enabled['ok'], enabled
            state = control.execute({'operation': 'generation.get'})
            assert state['config']['transcription'] == {**configured_enabled, 'toolEnabled': True}, state
            assert state['toolSelections']['transcription']['model'] == 'asr-zip-model', state
            assert state['voiceInput']['enabled'], state
            assert any(row['id'] == '' for row in state['voiceInput']['microphones'])
            disabled_tool = control.execute({
                'operation': 'generation.configure',
                'arguments': {'config': {'transcription': {'toolEnabled': False}}},
            })
            assert disabled_tool['ok'], disabled_tool
            until(lambda: Store(Path(profile)).data['multimodal']['transcription'] == configured_enabled,
                  lambda: str(warnings))
            assert backend.voiceInput.enabled
            click('backMultimodalSettings')
            category('transcription')
            assert find(window, 'transcriptionCorrectionModel').property('displayText') == 'Chat LLM / test-image-model'
            assert find(window, 'transcriptionVoiceInputToggle').property('checked') is True
            if os.environ.get('UMEKO_TRANSCRIPTION_SCREENSHOT'):
                screenshot(window, Path(os.environ['UMEKO_TRANSCRIPTION_SCREENSHOT']))
            assert manager.uninstall('fixture-transcription', manifest['version'])
            assert backend.multimodalPreferences['transcription'] == {
                **configured_enabled, 'providerId': '', 'model': '', 'voiceInputEnabled': False}
            assert not backend.voiceInput.enabled
            assert backend.removeMultimodalProvider(native_id)
            assert backend.saveMultimodalSettings(json.dumps({'transcription': {'correctionProviderId': ''}}))

            haidass = ROOT / 'provider_dev/bundled/haidass-asr'
            haidass_manifest = json.loads((haidass / 'manifest.json').read_text(encoding='utf-8'))
            pack_package(haidass, archive)
            haidass_id = manager.importGenerationZip(url, 'transcription')
            assert haidass_id and visible('haidassSetupHint')
            assert not visible('importHaidassEngine') and not visible('importHaidassWeights')
            click('editGenerationProvider_' + haidass_id)
            for name, labels in (
                    ('importHaidassEngine', ('导入引擎', 'Import engine')),
                    ('importHaidassWeights', ('导入权重', 'Import weights'))):
                assert visible(name) and find(window, name).property('text') in labels
            assert not visible('saveGenerationPluginModels')
            click('closeGenerationPluginEditor')
            assert manager.uninstall(haidass_manifest['id'], haidass_manifest['version'])
            click('backMultimodalSettings')

            assert backend.saveCustomMultimodalProvider('image', json.dumps({
                'name': 'Test provider', 'baseUrl': base_url, 'model': 'test-image-model', 'key': 'local-test-key'}))
            assert backend.saveCustomMultimodalProvider('speech', json.dumps({
                'name': 'Test provider', 'baseUrl': base_url, 'model': 'test-voice-model', 'key': 'local-test-key'}))
            providers_by_kind = {p['api']: p for p in backend.store.data['providers'] if p['api'] in ('image', 'speech')}
            for provider in providers_by_kind.values():
                provider['proxy'] = {'mode': 'direct', 'url': ''}
            backend.changed.emit()

            category('image')
            picker = find(window, 'imageGenerationModel')
            assert picker.property('count') == 2
            assert QMetaObject.invokeMethod(picker, 'activated', Q_ARG(int, 0))
            assert Store(Path(profile)).data['multimodal']['image']['model'] == ''
            assert not find(window, 'imageToolEnabled').isEnabled()
            assert QMetaObject.invokeMethod(picker, 'activated', Q_ARG(int, 1))
            assert Store(Path(profile)).data['multimodal']['image']['model'] == 'test-image-model'
            tool_switch = find(window, 'imageToolEnabled')
            tool_switch.setProperty('checked', False)
            click('imageToolEnabled')
            assert not Store(Path(profile)).data['multimodal']['image']['toolEnabled']
            tool_switch.setProperty('checked', True)
            click('imageToolEnabled')
            assert Store(Path(profile)).data['multimodal']['image']['toolEnabled']
            size = find(window, 'imageGenerationSize')
            size.setProperty('text', '640x240')
            assert backend.saveAuxiliaryVision('{"autoAnalyze":false}')
            assert size.property('text') == '640x240', 'Vision changes must preserve the image draft'
            assert QMetaObject.invokeMethod(size, 'editingFinished')
            assert Store(Path(profile)).data['multimodal']['image']['size'] == '640x240'
            size.setProperty('text', '')
            assert QMetaObject.invokeMethod(size, 'editingFinished')
            assert backend.store.data['multimodal']['image']['model'] == 'test-image-model'
            click('backMultimodalSettings')

            category('speech')
            picker = find(window, 'speechGenerationModel')
            assert picker.property('count') == 2
            assert QMetaObject.invokeMethod(picker, 'activated', Q_ARG(int, 1))
            assert backend.store.data['multimodal']['speech']['voice'] == ''
            assert not find(window, 'speechToolEnabled').isEnabled()
            assert not find(window, 'speechGenerationVoicePicker').isEnabled()
            click('editGenerationProvider_' + providers_by_kind['speech']['id'])
            find(window, 'newSpeechVoiceId').setProperty('text', 'test-voice')
            find(window, 'newSpeechVoiceName').setProperty('text', 'Studio voice')
            click('addSpeechVoice')
            find(window, 'newSpeechVoiceId').setProperty('text', 'new-voice')
            find(window, 'newSpeechVoiceName').setProperty('text', 'Narrator voice')
            click('addSpeechVoice')
            click('saveImageProvider')
            assert backend.store.data['multimodal']['speech']['voice'] == 'test-voice'
            voice_picker = find(window, 'speechGenerationVoicePicker')
            until(lambda: voice_picker.property('displayText') == 'Studio voice',
                  lambda: str((voice_picker.property('displayText'), backend.multimodalProviders, warnings)))
            assert find(window, 'speechToolEnabled').isEnabled()
            assert Store(Path(profile)).data['multimodal'] == backend.store.data['multimodal']
            speech = dict(backend.store.data['multimodal']['speech'])
            # CI uses the published manifest shape. Local acceptance can import the actual release.
            released = os.environ.get('UMEKO_LOCAL_TTS_PROVIDER_ZIP')
            if not released:
                manifest.update(id='umeko-tts-provider', generationCapabilities=['speech'],
                                speechVoices={'umeko-local-tts': [
                                    {'id': 'narrator_female', 'name': 'Female narrator', 'nameZh': '女声旁白'},
                                    {'id': 'narrator_male', 'name': 'Male narrator', 'nameZh': '男声旁白'}]})
                manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
                pack_package(fixture, archive)
                released = str(archive)
            voice_provider = manager.importGenerationZip(QUrl.fromLocalFile(str(Path(released).resolve())).toString(), 'speech')
            assert voice_provider
            backend.setLanguage('zh')
            until(lambda: picker.property('count') == 3, lambda: str(warnings))
            assert QMetaObject.invokeMethod(picker, 'activated', Q_ARG(int, 2))
            voice_picker = find(window, 'speechGenerationVoicePicker')
            until(lambda: voice_picker.isVisible() and voice_picker.property('count') == (6 if os.environ.get('UMEKO_LOCAL_TTS_PROVIDER_ZIP') else 3),
                  lambda: str(warnings))
            assert not visible('speechGenerationVoice')
            assert Store(Path(profile)).data['multimodal']['speech']['format'] == 'wav'
            assert not find(window, 'speechGenerationFormat').isEnabled()
            assert QMetaObject.invokeMethod(voice_picker, 'activated', Q_ARG(int, 2))
            until(lambda: voice_picker.property('displayText') == '男声旁白', lambda: str(warnings))
            assert Store(Path(profile)).data['multimodal']['speech']['voice'] == 'narrator_male'
            click('editGenerationProvider_' + voice_provider)
            find(window, 'newSpeechVoiceId').setProperty('text', 'custom_local')
            find(window, 'newSpeechVoiceName').setProperty('text', 'Custom local voice')
            click('addSpeechVoice')
            click('saveGenerationPluginModels')
            click('closeGenerationPluginEditor')
            until(lambda: voice_picker.property('count') == (7 if os.environ.get('UMEKO_LOCAL_TTS_PROVIDER_ZIP') else 4),
                  lambda: str(warnings))
            custom_index = voice_picker.property('count') - 1
            assert QMetaObject.invokeMethod(voice_picker, 'activated', Q_ARG(int, custom_index))
            until(lambda: voice_picker.property('displayText') == 'Custom local voice', lambda: str(warnings))
            assert Store(Path(profile)).data['multimodal']['speech']['voice'] == 'custom_local'
            assert QMetaObject.invokeMethod(voice_picker, 'activated', Q_ARG(int, 2))
            backend.setLanguage('en')
            until(lambda: voice_picker.property('displayText') == 'Male narrator', lambda: str(warnings))
            if '--voice-picker-screenshot' in sys.argv:
                screenshot(window, Path(profile).parent / 'tts-voice-picker.png')
            assert backend.saveMultimodalSettings(json.dumps({'speech': speech}))
            manager.remove(voice_provider)
            click('backMultimodalSettings')
            click('backMultimodalSettings')
            assert find(window, 'apiProvidersSection').isVisible()
            screenshot_dir = ROOT / 'docs/images'
            capture = '--screenshots' in sys.argv
            if capture:
                screenshot_dir.mkdir(parents=True, exist_ok=True)
            for language, permission in (('zh', 'auto'), ('en', 'ask')):
                assert backend.saveMultimodalSettings(json.dumps({'speech': {'voice': 'test-voice'}}))
                backend.setLanguage(language)
                backend.setToolPermissionMode(permission)
                window.setProperty('page', 'settings')
                if not find(window, 'multimodalSettings').isVisible():
                    assert QMetaObject.invokeMethod(find(window, 'multimodalSettingsEntry'), 'clicked')
                until(lambda: find(window, 'multimodalSettings').isVisible(), lambda: str(warnings))
                QCoreApplication.processEvents()
                for kind in ('image', 'speech'):
                    category(kind)
                    card = find(window, kind + 'GenerationSettings')
                    picker = find(window, kind + 'GenerationModel')
                    assert card.property('providerId') == providers_by_kind[kind]['id']
                    assert card.property('modelId') == backend.store.data['multimodal'][kind]['model']
                    assert picker.property('displayText').endswith(' · Test provider')
                    if kind == 'speech':
                        assert find(window, 'speechGenerationVoicePicker').property('displayText') == 'Studio voice'
                    click('backMultimodalSettings')
                if capture:
                    window.resize(1320, 1700)
                    screenshot(window, screenshot_dir / f'multimodal-models-{language}.png')
                    window.resize(1320, 1200)
                window.setProperty('page', 'chat')
                if language == 'en':
                    backend.newSession()
                    backend._view.workspace = str(workspace)
                FakeProvider.generated.clear()
                FakeProvider.model_requests.clear()
                FakeProvider.releases = {kind: threading.Event() for kind in ('image', 'speech')}
                approvals.clear()
                prompt = '请生成一张图片和一段语音，并用中文回复。' if language == 'zh' else 'Create an image and a voice file for this workspace.'
                assert backend.send(prompt)
                def card_visible(name):
                    try:
                        return find(window, name).isVisible()
                    except AssertionError:
                        return False
                for kind, call in (('image', 'image-call'), ('speech', 'voice-call')):
                    card = 'chatboxGenerating_' + call
                    spinner = 'chatboxGeneratingSpinner_' + call
                    until(lambda: card_visible(card), lambda: backend.toolStatus + '; ' + str(warnings))
                    assert find(window, spinner).property('running')
                    assert find(window, card).width() < 260
                    label = find(window, card).property('label')
                    expected = (('正在生成语音…' if kind == 'speech' else '正在生成图片…') if language == 'zh'
                                else ('Generating audio…' if kind == 'speech' else 'Generating image…'))
                    assert label == expected
                    if language == 'zh' and kind == 'image' and os.environ.get('UMEKO_GENERATION_PREVIEW'):
                        screenshot(window, Path(os.environ['UMEKO_GENERATION_PREVIEW']))
                    FakeProvider.releases[kind].set()
                    until(lambda: not card_visible(card), lambda: str(warnings))
                until(lambda: not backend.busy, lambda: backend.toolStatus + '; ' + str(warnings))
                assert len(approvals) == (3 if permission == 'ask' else 0), approvals
                if permission == 'ask':
                    assert all(a['method'] == 'confirm' for a in approvals)
                    assert 'Change the default speech generation voice' in approvals[1]['detail']
                    assert all('Test provider' in a['detail'] for a in (approvals[0], approvals[2]))
                assert [kind for kind, _ in FakeProvider.generated] == ['image', 'speech'], FakeProvider.generated
                assert FakeProvider.generated[0][1]['model'] == 'test-image-model'
                assert FakeProvider.generated[1][1]['model'] == 'test-voice-model'
                assert FakeProvider.generated[1][1]['voice'] == 'new-voice'
                assert Store(Path(profile)).data['multimodal']['speech']['voice'] == 'new-voice'
                first_request = FakeProvider.model_requests[0]
                assert 'voice_gen' in {tool['function']['name'] for tool in first_request['tools']}
                assert any('Use voice_gen when the user asks to synthesize speech' in message['content']
                           for message in first_request['messages'] if message['role'] == 'system')
                media = [item for row in backend.displayMessages for activity in row.get('activity', [])
                         if activity['kind'] == 'media' for item in activity['items']]
                assert {item['kind'] for item in media} == {'image', 'audio'}, media
                assert all(Path(item['path']).is_file() and Path(item['path']).parent == workspace for item in media)
                # Real provider context receives paths and no base64 or image blocks.
                last = FakeProvider.model_requests[-1]
                voice_results = {m.get('tool_call_id'): json.dumps(m.get('content'), ensure_ascii=False)
                                 for m in last['messages'] if m['role'] == 'tool'}
                assert all(voice in voice_results['voice-list'] for voice in ('test-voice', 'new-voice'))
                assert 'new-voice' in voice_results['voice-switch']
                assert all(not isinstance(m.get('content'), list) or all(c.get('type') != 'image_url' for c in m['content']) for m in last['messages'])
                assert not any(base64.b64encode(FakeProvider.image).decode() in json.dumps(m) for m in last['messages'])
                until(lambda: find(window, 'chatboxImage_image-call_0').property('loaded'), lambda: str(warnings))
                assert find(window, 'chatboxCard_image-call_0').isVisible()
                assert find(window, 'chatboxCard_voice-call_0').isVisible()
                assert find(window, 'chatboxAudioPlay_voice-call_0').isVisible()
                assert find(window, 'chatboxAudioSeek_voice-call_0').isVisible()
                assert find(window, 'chatboxAudioVolumeButton_voice-call_0').isVisible()
                backend._view.messages, backend._view.tree = preview(backend._view.file)
                backend.chatChanged.emit()
                restored = [item for row in backend.displayMessages for activity in row.get('activity', [])
                            if activity['kind'] == 'media' for item in activity['items']]
                assert [item['path'] for item in restored] == [item['path'] for item in media]
                if capture:
                    window.resize(1320, 860)
                    screenshot(window, screenshot_dir / f'multimodal-chat-{language}.png')
                    window.resize(1320, 1200)
            backend.newSession()
            record = backend._view
            for outcome in ('error', 'exit'):
                call = 'pending-' + outcome
                tool_event = {'type': 'tool', 'id': call, 'name': 'voice_gen', 'state': 'running'}
                backend._handle_pi_event(record, tool_event)
                assert not card_visible('chatboxGenerating_' + call), 'Waiting for approval is not generating'
                backend._handle_pi_event(record, {**tool_event, 'generationPending': True})
                until(lambda: card_visible('chatboxGenerating_' + call), lambda: str(warnings))
                if outcome == 'exit':
                    backend._handle_pi_event(record, {'type': 'exit'})
                else:
                    backend._handle_pi_event(record, {**tool_event, 'state': 'error', 'result': 'Cancelled'})
                until(lambda: not card_visible('chatboxGenerating_' + call), lambda: str(warnings))
            assert not warnings, warnings
            print('MULTIMODAL_UI_OK: bilingual settings, default models, Pi confirmations, image/audio results and pending-card cleanup')
        finally:
            for gate in FakeProvider.releases.values(): gate.set()
            backend.close()
            window.hide()
            import shiboken6
            shiboken6.delete(engine)
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == '__main__':
    run()
