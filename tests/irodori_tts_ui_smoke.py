"""Offscreen UI smoke test for Irodori-TTS v5 recommended local TTS settings & voice setup (zh + en)."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import struct
import sys
import tempfile
import threading
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

work = tempfile.TemporaryDirectory(prefix='umeko-irodori-ui-')
os.environ.update(
    UMEKO_DATA_DIR=work.name,
    PI_CODING_AGENT_DIR=str(Path(work.name) / 'agent'),
    UMEKO_LANGUAGE='zh',
    QT_QPA_PLATFORM='offscreen',
    QT_QUICK_BACKEND='software',
    UMEKO_PET_TEST_MUTE='1',
)

from PySide6.QtCore import QMetaObject, QObject, Qt, Q_ARG
from PySide6.QtTest import QTest

from app import irodori
from app.generation import generation_config
from app.local_capabilities import LocalCapabilities
from app.storage import Store
from app.voice_input import wav_bytes_from_pcm16
from main import create_application


def _sample_wav() -> bytes:
    frames = 24000
    pcm = struct.pack(f'<{frames}h', *((3500 if (i // 30) % 2 == 0 else -3500) for i in range(frames)))
    return wav_bytes_from_pcm16(pcm, 24000)


class _MockServer:
    def __init__(self):
        wav = _sample_wav()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path == '/health':
                    raw = json.dumps({'status': 'ok', 'backend': 'cpu', 'active_model': 'mf6-vnni', 'sample_rate': 24000}).encode()
                elif self.path == '/api/presets':
                    raw = json.dumps({'voices': [{'id': 'default_ref', 'name': 'Default Ref', 'kind': 'wav', 'total_sec': 5.0}]}).encode()
                else:
                    raw = json.dumps({'error': 'not found'}).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                n = int(self.headers.get('Content-Length', '0'))
                if n:
                    self.rfile.read(n)
                self.send_response(200)
                self.send_header('Content-Type', 'audio/wav')
                self.send_header('Content-Length', str(len(wav)))
                self.send_header('X-Iro-Model', 'mf6-vnni')
                self.send_header('X-Iro-Sample-Rate', '24000')
                self.end_headers()
                self.wfile.write(wav)

        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.url = f'http://127.0.0.1:{self.httpd.server_address[1]}'
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def find(root_item, name: str):
    stack = [root_item]
    while stack:
        item = stack.pop()
        if item.objectName() == name:
            return item
        stack.extend(item.childItems())
    return None


def require(root_item, name: str):
    item = find(root_item, name)
    assert item is not None, f'Missing QML object: {name}'
    return item


def until(predicate, timeout_ms: int = 4000, message: str = ''):
    elapsed = 0
    while elapsed < timeout_ms:
        if predicate():
            return
        QTest.qWait(40)
        elapsed += 40
    raise AssertionError(message or 'Timed out waiting for condition')


mock_server = _MockServer()
with patch.object(LocalCapabilities, 'refresh', lambda self: None), \
        patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
    app, engine, backend = create_application()
    window = engine.rootObjects()[0]
    warnings: list[str] = []
    engine.warnings.connect(lambda items: warnings.extend(item.toString() for item in items))
    try:
        window.resize(1180, 820)
        QTest.qWait(150)

        # A fresh install offers both Irodori and Qwen3-TTS, with Irodori first.
        backend.store.data['providers'].append({
            'id': 'local-v5', 'api': 'plugin', 'pluginId': 'haidass-irodori-tts', 'models': [],
            'name': 'Haidass Irodori-TTS v5', 'localCapability': 'speech-irodori',
            'generationCapabilities': ['speech'], 'generationModels': [irodori.MODEL],
        })
        assert backend.saveMultimodalSettings(json.dumps({'speech': {
            'providerId': 'local-v5', 'model': irodori.MODEL, 'toolEnabled': True,
        }}))
        original = dict(backend.store.data['multimodal']['speech'])
        tool = generation_config(backend.store.data)['speech']
        assert tool['provider'] == 'Haidass Irodori-TTS v5'
        manager = backend.localCapabilities
        manager._apply_catalog({
            'root': manager.root,
            'platform': 'windows-x64',
            'assets': [
                {'id': 'irodori-engine', 'capability': 'speech-irodori', 'kind': 'engines',
                 'version': '5.0.0', 'names': ['Haidass Irodori-TTS v5'] * 2,
                 'state': 'missing', 'paths': {}, 'removable': False},
                {'id': 'asr-engine', 'capability': 'speech-input', 'kind': 'engines',
                 'version': '0.1.0', 'names': ['语音转写引擎', 'Speech recognition engine'],
                 'state': 'missing', 'paths': {}, 'removable': False},
                {'id': 'tts-engine', 'capability': 'speech-output', 'kind': 'engines',
                 'version': '0.1.0', 'names': ['GPT-SoVITS', 'GPT-SoVITS'],
                 'state': 'missing', 'paths': {}, 'removable': False},
                *[dict(row, state='missing', paths={}, removable=False) for row in
                  json.loads((ROOT / 'native/local-capabilities/catalog.json').read_text(encoding='utf-8'))['assets']
                  if row['capability'] == 'speech-qwen3'],
            ],
        }, None)
        QTest.qWait(100)

        speech_ids = [row['id'] for row in manager.providerRows
                      if row['id'].startswith('speech-') and row['id'] != 'speech-input']
        assert speech_ids == ['speech-irodori', 'speech-output', 'speech-qwen3', 'speech-irodori-service'], speech_ids

        # 1. Verify recommendation, discovery and the default voice in the real QML list.
        window.openLocalCapabilities('')
        until(lambda: window.findChild(QObject, 'localCapabilitiesDialog') is not None
              and window.findChild(QObject, 'localCapabilitiesDialog').property('opened'), message='LocalCapabilities did not open')
        dialog = window.findChild(QObject, 'localCapabilitiesDialog')
        overlay = window.contentItem()
        assert find(overlay, 'localCapabilityPackage_speech-irodori-service') is None
        assert require(overlay, 'localCapabilityPackage_speech-irodori').isVisible()
        backend.irodoriTts.configure_dict({'modelDir': work.name})
        until(lambda: find(overlay, 'localCapabilityPackage_speech-irodori-service') is not None)
        iro_pkg = require(overlay, 'localCapabilityPackage_speech-irodori-service')
        assert iro_pkg.isVisible()
        local = require(overlay, 'localCapabilityPackage_speech-irodori')
        asr = require(overlay, 'localCapabilityPackage_speech-input')
        indices = [entry.parentItem().property('index') for entry in (local, asr, iro_pkg)]
        assert indices[0] < indices[1] < indices[2], indices
        assert 'Haidass Irodori-TTS v5（推荐）' in local.property('text')
        assert '外部服务' in iro_pkg.property('text') and '推荐' not in iro_pkg.property('text')
        assert find(overlay, 'localCapabilityPackage_speech-output') is None
        assert require(overlay, 'localCapabilityPackage_speech-qwen3').isVisible()
        search = require(overlay, 'localCapabilitySearch')
        for term in ('qwen3tts', '普通话'):
            search.setProperty('text', term)
            until(lambda: find(overlay, 'localCapabilityPackage_speech-irodori') is None)
            assert require(overlay, 'localCapabilityPackage_speech-qwen3').isVisible()
        dialog.setProperty('packageId', 'speech-qwen3')
        mandarin = 'qwen3-tts-voice-yanami-anna-zh'
        until(lambda: find(overlay, 'downloadAsset_' + mandarin) is not None)
        components = dialog.property('components').toVariant()
        assert components[0]['id'] == mandarin and components[0]['defaultVoice'] and not components[0]['optional']
        assert next(a for a in components if a['id'] == 'qwen3-tts-voice-yanami-anna')['optional']
        search.setProperty('text', '')
        dialog.setProperty('packageId', 'speech-irodori-service')
        QTest.qWait(120)
        manager._deployment.uninstall('speech-irodori-service')
        until(lambda: dialog.property('packageId') == '', message='Removed service detail stayed open')
        assert find(overlay, 'localCapabilityPackage_speech-irodori-service') is None
        backend.irodoriTts.configure_dict({'modelDir': work.name})
        until(lambda: find(overlay, 'localCapabilityPackage_speech-irodori-service') is not None)
        dialog.setProperty('packageId', 'speech-irodori-service')
        QTest.qWait(120)
        assert require(overlay, 'configureIrodoriFromLocalCapabilities').isVisible()
        assert QMetaObject.invokeMethod(require(overlay, 'configureIrodoriFromLocalCapabilities'), 'clicked')
        until(lambda: find(window.contentItem(), 'irodoriSpeechSettings') is not None
              and find(window.contentItem(), 'irodoriSpeechSettings').isVisible(),
              message=f'IrodoriSpeechSettings did not load; warnings={warnings}')

        # Old GPT-SoVITS / Qwen3-TTS local engine picker must be gone from new-setup UI!
        assert find(window.contentItem(), 'speechLocalEngine') is None

        # External service badge visible in zh
        summary = require(window.contentItem(), 'irodoriDiscoverySummary')
        diagnostic = summary.property('text')
        assert '请检查 Irodori 目录' in diagnostic and '以下文件缺失、为空或不可用：' in diagnostic
        assert 'Missing:' not in diagnostic
        assert '引擎程序、音频编解码器、分词器、模型权重' in diagnostic, diagnostic
        assert not any(key in diagnostic.lower() for key in ('binary', 'codec', 'tokenizer', 'model.safetensors')), diagnostic
        badge = require(window.contentItem(), 'irodoriExternalBadge')
        assert badge.isVisible()
        assert badge.childItems()[0].property('text') == '外部服务'

        # Verify B7: Unrelated backend.changed must NOT wipe unsaved deployMode / URL draft!
        deploy_picker = require(window.contentItem(), 'irodoriDeployModePicker')
        deploy_picker.setProperty('currentIndex', 1)
        assert QMetaObject.invokeMethod(deploy_picker, 'activated', Q_ARG(int, 1))
        QTest.qWait(80)
        url_field = require(window.contentItem(), 'irodoriServerUrl')
        url_field.setProperty('text', mock_server.url)
        backend.changed.emit()
        QTest.qWait(80)
        assert str(url_field.property('text')) == mock_server.url, 'Unsaved URL draft wiped by backend.changed!'
        assert require(window.contentItem(), 'irodoriSpeechSettings').property('draftDeployMode') == 'url'

        # Verify I5: Invalid URL fails saveDeploySettings() without triggering test run
        enable = require(window.contentItem(), 'irodoriEnableButton')
        assert not enable.isEnabled()
        url_field.setProperty('text', 'not-a-valid-url')
        check_btn = require(window.contentItem(), 'irodoriCheckConnection')
        assert QMetaObject.invokeMethod(check_btn, 'clicked')
        QTest.qWait(80)
        assert backend.irodoriTts.state['error'], 'Expected validation error for invalid URL'
        assert not backend.irodoriTts.state['testing'], 'runTestAsync should not run when saveDeploySettings fails'

        with socket.socket() as unused:
            unused.bind(('127.0.0.1', 0))
            url_field.setProperty('text', f'http://127.0.0.1:{unused.getsockname()[1]}')
            assert QMetaObject.invokeMethod(check_btn, 'clicked')
            # On macOS the bound port can time out instead of refusing immediately.
            # Allow the health check's five-second network timeout to reach QML.
            until(lambda: not backend.irodoriTts.state['testing'] and '无法连接' in backend.irodoriTts.state['error'],
                  timeout_ms=7000)
        assert backend.store.data['multimodal']['speech'] == original
        assert generation_config(backend.store.data)['speech'] == tool

        # Now save valid URL
        url_field.setProperty('text', mock_server.url)
        save_btn = require(window.contentItem(), 'irodoriSaveDeploy')
        assert QMetaObject.invokeMethod(save_btn, 'clicked')
        until(lambda: enable.isEnabled())
        assert not backend.irodoriTts.state['active']
        assert backend.store.data['multimodal']['speech'] == original
        assert generation_config(backend.store.data)['speech'] == tool
        assert QMetaObject.invokeMethod(enable, 'clicked')
        until(lambda: backend.irodoriTts.state['active'] is True and backend.irodoriTts.state['deployMode'] == 'url')

        # Verify M6 discovery summary includes ZH-RF, JA-RF, Distilled 48k
        disc_summary = str(require(window.contentItem(), 'irodoriDiscoverySummary').property('text'))
        for token_label in ('ZH-RF', 'JA-RF', 'Distilled 48k'):
            assert token_label in disc_summary, disc_summary

        # Language switch: zh -> ja -> auto -> zh
        lang_picker = require(window.contentItem(), 'irodoriLanguagePicker')
        for idx, expected in ((1, 'ja'), (2, 'auto'), (0, 'zh')):
            lang_picker.setProperty('currentIndex', idx)
            assert QMetaObject.invokeMethod(lang_picker, 'activated', Q_ARG(int, idx))
            until(lambda exp=expected: backend.irodoriTts.state['language'] == exp)

        # Expressive prosody prompt toggle: default OFF -> toggle ON -> cheat sheet visible + extra saved -> toggle OFF
        expr_switch = require(window.contentItem(), 'irodoriExpressiveToggle')
        cheat = require(window.contentItem(), 'irodoriProsodyCheatSheet')
        assert not expr_switch.property('checked')
        assert not cheat.isVisible()

        expr_switch.setProperty('checked', True)
        assert QMetaObject.invokeMethod(expr_switch, 'clicked')
        until(lambda: backend.irodoriTts.state['expressivePromptEnabled'] is True and cheat.isVisible(),
              message='Expressive prosody cheat sheet did not become visible')

        extra_field = require(window.contentItem(), 'irodoriExpressiveExtra')
        extra_field.setProperty('text', '自然温和，少用标签')
        save_extra = require(window.contentItem(), 'irodoriSaveExpressiveExtra')
        assert QMetaObject.invokeMethod(save_extra, 'clicked')
        until(lambda: backend.irodoriTts.state['expressivePromptExtra'] == '自然温和，少用标签')

        # Custom voice guide visible & add voice_caption custom voice via UI
        guide_card = require(window.contentItem(), 'irodoriVoiceGuideCard')
        assert guide_card.isVisible()
        name_field = require(window.contentItem(), 'irodoriNewVoiceName')
        cap_field = require(window.contentItem(), 'irodoriNewVoiceCaption')
        name_field.setProperty('text', '晴空旁白')
        cap_field.setProperty('text', '清晰柔和的年轻女声')
        QTest.qWait(60)
        save_voice_btn = require(window.contentItem(), 'irodoriSaveNewVoice')
        assert save_voice_btn.isEnabled()
        assert QMetaObject.invokeMethod(save_voice_btn, 'clicked')
        until(lambda: len([v for v in backend.irodoriTts.voices if v['custom']]) == 1,
              message='Custom voice was not saved from UI')
        saved_voice_id = [v for v in backend.irodoriTts.voices if v['custom']][0]['id']
        assert backend.irodoriTts.state['voice'] == saved_voice_id

        # Open VoiceCloneDialog for speech-irodori-service and verify 3-mode UI
        clone_btn = require(window.contentItem(), 'openVoiceClone')
        assert QMetaObject.invokeMethod(clone_btn, 'clicked')
        until(lambda: window.findChild(QObject, 'voiceCloneDialog') is not None
              and window.findChild(QObject, 'voiceCloneDialog').property('opened'),
              message='VoiceCloneDialog did not open')
        clone_dialog = window.findChild(QObject, 'voiceCloneDialog')
        assert clone_dialog.property('irodori') is True
        assert clone_dialog.property('ready') is True
        assert require(window.contentItem(), 'cloneVoiceName').property('maximumLength') == 60
        clone_dialog.close()
        QTest.qWait(120)

        # Switch UI language to English and verify translations render cleanly
        backend.setLanguage('en')
        QTest.qWait(150)
        assert badge.childItems()[0].property('text') == 'External service'
        summary = require(window.contentItem(), 'irodoriDiscoverySummary').property('text')
        assert 'Check the Irodori directory' in summary
        assert 'engine binary, audio codec, tokenizer, model weights' in summary, summary
        assert not any('一' <= char <= '鿿' for char in summary.replace(work.name, '')), summary
        assert 'Missing, empty or invalid files:' in summary and '请检查' not in summary, summary
        assert 'Expressive' in str(expr_switch.property('text')) or 'expressive' in str(expr_switch.property('text'))

        # Verify restart persistence on disk
        persisted = Store(Path(work.name)).data
        assert persisted['multimodal']['speech']['language'] == 'zh'
        assert persisted['multimodal']['speech']['expressivePromptEnabled'] is True
        assert persisted['multimodal']['speech']['expressivePromptExtra'] == '自然温和，少用标签'
        assert persisted['multimodal']['speech']['voice'] == saved_voice_id

        card = require(window.contentItem(), 'speechGenerationSettings')
        assert card.property('isIrodoriAccount') and card.property('toolReady')
        legacy = backend.irodoriTts.account()['irodori']
        legacy['serverUrl'] = 'HTTP://127.0.0.1:7865'
        legacy.pop('serverUrlExplicit', None)
        backend.irodoriTts.changed.emit()
        QTest.qWait(50)
        assert not card.property('toolReady')
        switch = require(card, 'speechToolEnabled')
        assert not switch.isEnabled() and not switch.property('checked')

        assert not warnings, f'QML warnings/errors detected: {warnings}'
        print('IRODORI_TTS_UI_SMOKE_OK zh+en, recommended #1, language/expressive/voices/persistence, 0 QML warnings')
    finally:
        window.hide()
        backend.close()
        mock_server.close()
        work.cleanup()
