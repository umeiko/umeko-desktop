"""Unit and mock-HTTP integration tests for Irodori-TTS v5 local speech integration."""
from __future__ import annotations

import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
import urllib.parse
import wave

from PySide6.QtCore import QCoreApplication

from app.controller import Controller
from app.generation import generate as run_generation, generation_config, selection
from app.irodori_tts import (
    CREATE_NO_WINDOW,
    IrodoriServerManager,
    IrodoriTtsClient,
    IrodoriVoiceStore,
    build_expressive_prompt_guide,
    inspect_model_dir,
)
from app.local_capabilities import LocalCapabilities
from app.local_provider_deployment import PROVIDERS, STARTUP_SPEECH
from app.multimodal_settings import (
    DEFAULTS,
    IRODORI_CAPABILITY,
    IRODORI_DEFAULT_MODEL,
    IRODORI_TTS,
    QWEN_BASE,
    QWEN_TTS,
    normalize,
    validate,
)
from app.pet_speech_plugins import SpeechPlugins
from app.storage import Store
from app.voice_cloning import VoiceCloning
from app.voice_input import wav_bytes_from_pcm16

APP = QCoreApplication.instance() or QCoreApplication([])
ROOT = Path(__file__).resolve().parents[1]


def _make_wav_bytes(seconds: float = 4.0, rate: int = 24000) -> bytes:
    frames = max(1, int(seconds * rate))
    # Gentle non-silent sine wave so RMS and WAV checks pass.
    pcm = struct.pack(f'<{frames}h', *((4000 if (i // 30) % 2 == 0 else -4000) for i in range(frames)))
    return wav_bytes_from_pcm16(pcm, rate)


class _MockIrodoriServer:
    """In-process mock of `iro serve` matching crates/iro-engine/src/server.rs verbatim."""

    def __init__(self, *, openai_only: bool = False):
        self.requests: list[dict] = []
        self.uploads: dict[str, bytes] = {}
        self.next_upload = 1
        self.openai_only = openai_only
        self.fail_first_preset: set[str] = set()
        self._sample_wav = _make_wav_bytes(1.2, 24000)
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def _send_json(self, code: int, payload: dict):
                raw = json.dumps(payload, ensure_ascii=False).encode('utf-8')
                self.send_response(code)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                parsed = urllib.parse.urlsplit(self.path)
                parent.requests.append({'method': 'GET', 'path': parsed.path})
                if parsed.path == '/health':
                    self._send_json(200, {
                        'status': 'ok', 'backend': 'cpu', 'active_model': 'mf6-vnni',
                        'unloaded': False, 'sample_rate': 24000,
                    })
                    return
                if parsed.path == '/api/status':
                    self._send_json(200, {
                        'backend': 'cpu', 'active_model': 'mf6-vnni',
                        'flow_mode': 'MeanFlow 6-Step Linear VNNI-G128',
                        'decoder_label': 'Fast-Decoder 24k', 'sample_rate': 24000,
                        'unloaded': False, 'idle_unload_secs': 300, 'models': [],
                    })
                    return
                if parsed.path == '/api/presets':
                    voices = [
                        {'id': 'default_ref', 'name': 'Default Ref', 'kind': 'wav', 'total_sec': 6.0, 'is_custom': False},
                        {'id': 'none', 'name': 'Caption', 'kind': 'none', 'total_sec': 0.0, 'is_custom': False},
                    ]
                    self._send_json(200, {'voices': voices, 'demos': [], 'theaters': []})
                    return
                if parsed.path == '/v1/audio/voices':
                    self._send_json(200, {'object': 'list', 'voices': [{'id': 'default_ref', 'name': 'Default Ref', 'kind': 'wav'}]})
                    return
                self._send_json(404, {'error': 'not found'})

            def do_POST(self):
                parsed = urllib.parse.urlsplit(self.path)
                length = int(self.headers.get('Content-Length', '0'))
                body = self.rfile.read(length) if length > 0 else b''
                if parsed.path == '/api/upload-ref':
                    qs = urllib.parse.parse_qs(parsed.query)
                    name = (qs.get('name') or ['ref.wav'])[0]
                    pid = f'custom_{parent.next_upload}'
                    parent.next_upload += 1
                    parent.uploads[pid] = body
                    parent.requests.append({'method': 'POST', 'path': parsed.path, 'name': name, 'bytes': len(body), 'id': pid})
                    self._send_json(200, {'id': pid, 'name': f'自定义 · {name}', 'kind': 'latent' if name.endswith('.irospk') else 'wav', 'is_custom': True})
                    return
                if parsed.path == '/api/synth':
                    if parent.openai_only:
                        self._send_json(404, {'error': 'not found'})
                        return
                    payload = json.loads(body.decode('utf-8'))
                    parent.requests.append({'method': 'POST', 'path': parsed.path, 'json': payload})
                    pid = payload.get('preset_id', '')
                    if pid in parent.fail_first_preset:
                        parent.fail_first_preset.discard(pid)
                        self._send_json(400, {'error': f'未找到角色音色预设: {pid}'})
                        return
                    self.send_response(200)
                    self.send_header('Content-Type', 'audio/wav')
                    self.send_header('Content-Length', str(len(parent._sample_wav)))
                    self.send_header('X-Iro-Model', 'mf6-vnni')
                    self.send_header('X-Iro-Sample-Rate', '24000')
                    self.end_headers()
                    self.wfile.write(parent._sample_wav)
                    return
                if parsed.path == '/v1/audio/speech':
                    payload = json.loads(body.decode('utf-8'))
                    parent.requests.append({'method': 'POST', 'path': parsed.path, 'json': payload})
                    self.send_response(200)
                    self.send_header('Content-Type', 'audio/wav')
                    self.send_header('Content-Length', str(len(parent._sample_wav)))
                    self.send_header('X-Iro-Model', 'mf6-vnni')
                    self.send_header('X-Iro-Sample-Rate', '24000')
                    self.end_headers()
                    self.wfile.write(parent._sample_wav)
                    return
                self._send_json(404, {'error': 'not found'})

        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.port = self.httpd.server_address[1]
        self.url = f'http://127.0.0.1:{self.port}'
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)


class IrodoriTtsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='umeko-irodori-')
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)

    def _populate_fake_model_dir(self) -> Path:
        root = self.dir / 'irodori-models'
        files = [
            'bin/iro.exe' if os.name == 'nt' else 'bin/iro',
            'Irodori-TTS-v5-Small-ZH-MF/model.safetensors',
            'Irodori-TTS-v5-Small-ZH-RF/model.safetensors',
            'Irodori-TTS-v5-Small-MF/model.safetensors',
            'Irodori-TTS-v5-Small/model.safetensors',
            'Irodori-TTS-v5-Small-ZH-MF/tokenizer/tokenizer.json',
            'Semantic-DACVAE-Japanese-32dim/weights.pth',
            'fast-decoder/fast_decoder.safetensors',
            'dena-distilled-decoder/w768-48k/model.safetensors',
            'zh_dict.txt',
        ]
        for rel in files:
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b'fixture')
        return root

    def test_model_discovery_and_managed_serve_command_flags(self):
        model_dir = self._populate_fake_model_dir()
        discovered = inspect_model_dir(str(model_dir))
        self.assertTrue(discovered['ready'])
        for key in ('binary', 'zhMf', 'zhRf', 'jaMf', 'jaRf', 'codec', 'tokenizer', 'fastDecoder', 'distilledDecoder', 'zhDict'):
            self.assertTrue(discovered[key], key)

        client = IrodoriTtsClient()
        manager = IrodoriServerManager(self.dir / 'profile', client)
        cmd = manager.build_command(
            {'deployMode': 'managed', 'backend': 'cpu', 'lowRam': True, 'idleUnloadSecs': 180},
            {'model': 'irodori-v5-zh-mf', 'language': 'zh', 'steps': 6, 'decoder': 'fast-24k'},
            discovered,
            port=17865,
        )
        self.assertEqual(cmd[1], 'serve')
        self.assertIn('--host', cmd)
        self.assertIn('127.0.0.1', cmd)
        self.assertIn('--port', cmd)
        self.assertIn('17865', cmd)
        self.assertIn('--backend', cmd)
        self.assertIn('cpu', cmd)
        self.assertIn('--model', cmd)
        self.assertIn('mf6-vnni', cmd)
        self.assertIn('--fast-decoder', cmd)
        self.assertIn('--low-ram', cmd)
        self.assertIn('--vnni', cmd)
        self.assertIn('--idle-unload-secs', cmd)
        self.assertIn('180', cmd)
        self.assertIn('--speaker-cache-dir', cmd)
        self.assertIn('--zh-dict', cmd)

        # Japanese distilled-48k 8-step MeanFlow routing
        cmd_ja = manager.build_command(
            {'deployMode': 'managed', 'backend': 'cpu', 'lowRam': False, 'idleUnloadSecs': 0},
            {'model': 'irodori-v5-ja-mf', 'language': 'ja', 'steps': 8, 'decoder': 'distilled-48k'},
            discovered,
            port=17866,
        )
        self.assertIn('mf8-vnni', cmd_ja)
        self.assertIn('--distilled-decoder', cmd_ja)
        self.assertIn('--dac-vnni', cmd_ja)
        self.assertNotIn('--low-ram', cmd_ja)
        self.assertNotIn('--idle-unload-secs', cmd_ja)

    def test_managed_server_lifecycle_hidden_window_health_wait_and_shutdown(self):
        model_dir = self._populate_fake_model_dir()
        # Use a real tiny Python HTTP server launched by IrodoriServerManager via build_command override
        # to verify CREATE_NO_WINDOW, dynamic port health wait, reuse, and clean process termination.
        helper_script = self.dir / 'fake_iro_serve.py'
        helper_script.write_text(
            "import json, sys\n"
            "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
            "port = int(sys.argv[sys.argv.index('--port') + 1])\n"
            "class H(BaseHTTPRequestHandler):\n"
            "    def log_message(self, *a): pass\n"
            "    def do_GET(self):\n"
            "        body = json.dumps({'status':'ok','backend':'cpu','active_model':'mf6-vnni','sample_rate':24000}).encode()\n"
            "        self.send_response(200)\n"
            "        self.send_header('Content-Type','application/json')\n"
            "        self.send_header('Content-Length', str(len(body)))\n"
            "        self.end_headers()\n"
            "        self.wfile.write(body)\n"
            "HTTPServer(('127.0.0.1', port), H).serve_forever()\n",
            encoding='utf-8',
        )
        client = IrodoriTtsClient()
        manager = IrodoriServerManager(self.dir / 'profile', client)
        self.addCleanup(manager.close)
        seen_flags = []
        real_popen = __import__('subprocess').Popen

        def wrapped_popen(cmd, **kwargs):
            seen_flags.append(kwargs.get('creationflags', 0))
            port_idx = cmd.index('--port')
            return real_popen([sys.executable, str(helper_script), '--port', cmd[port_idx + 1]], **kwargs)

        with patch('app.irodori_tts.subprocess.Popen', side_effect=wrapped_popen):
            url1 = manager.ensure_started(
                {'deployMode': 'managed', 'modelDir': str(model_dir), 'binaryPath': '', 'backend': 'cpu', 'lowRam': True, 'idleUnloadSecs': 300},
                {'model': 'irodori-v5-zh-mf', 'language': 'zh', 'steps': 6, 'decoder': 'fast-24k'},
                timeout=10.0,
            )
            self.assertTrue(manager.running)
            self.assertEqual(manager.activity, 'loaded')
            if os.name == 'nt':
                self.assertEqual(seen_flags[-1], CREATE_NO_WINDOW)
            # Reuse existing healthy server on same signature
            url2 = manager.ensure_started(
                {'deployMode': 'managed', 'modelDir': str(model_dir), 'binaryPath': '', 'backend': 'cpu', 'lowRam': True, 'idleUnloadSecs': 300},
                {'model': 'irodori-v5-zh-mf', 'language': 'zh', 'steps': 6, 'decoder': 'fast-24k'},
                timeout=10.0,
            )
            self.assertEqual(url1, url2)
            self.assertEqual(len(seen_flags), 1)
            manager.stop()
            self.assertFalse(manager.running)
            self.assertEqual(manager.activity, '')

    def test_client_synthesis_languages_expressive_instructions_and_openai_fallback(self):
        srv = _MockIrodoriServer()
        self.addCleanup(srv.close)
        client = IrodoriTtsClient()
        self.assertEqual(client.health(srv.url)['status'], 'ok')
        self.assertEqual(client.status(srv.url)['sample_rate'], 24000)
        self.assertTrue(any(p['id'] == 'default_ref' for p in client.presets(srv.url)))

        # ZH MeanFlow 6-step linear + instructions
        out_zh = client.synthesize(
            srv.url, '你好，<emphasis>欢迎使用</emphasis>！',
            lang='zh', model_id='irodori-v5-zh-mf', steps=6, speed=1.25, instructions='温和自然',
        )
        self.assertTrue(out_zh['data'].startswith(b'RIFF'))
        self.assertEqual(out_zh['sampleRate'], 24000)
        req_zh = [r for r in srv.requests if r['path'] == '/api/synth'][-1]['json']
        self.assertEqual(req_zh['lang'], 'zh')
        self.assertEqual(req_zh['steps'], 6)
        self.assertEqual(req_zh['mf_schedule'], 'linear')
        self.assertEqual(req_zh['style_caption'], '温和自然')
        self.assertAlmostEqual(req_zh['duration_scale'], 0.8, places=4)

        # JA MeanFlow 4-step gentle + auto lang
        client.synthesize(srv.url, 'こんにちは！', lang='ja', model_id='irodori-v5-ja-mf', steps=4)
        req_ja = [r for r in srv.requests if r['path'] == '/api/synth'][-1]['json']
        self.assertEqual(req_ja['lang'], 'ja')
        self.assertEqual(req_ja['steps'], 4)
        self.assertEqual(req_ja['mf_schedule'], 'gentle')

        client.synthesize(srv.url, '混合语言测试', lang='auto', model_id='irodori-v5-zh-rf', steps=16)
        req_auto = [r for r in srv.requests if r['path'] == '/api/synth'][-1]['json']
        self.assertEqual(req_auto['lang'], 'auto')
        self.assertEqual(req_auto['t_schedule_mode'], 'nonuniform16')

        # OpenAI-only fallback when /api/synth returns 404
        oa_srv = _MockIrodoriServer(openai_only=True)
        self.addCleanup(oa_srv.close)
        out_oa = client.synthesize(oa_srv.url, '回退测试', lang='zh', instructions='轻声')
        self.assertTrue(out_oa['data'].startswith(b'RIFF'))
        oa_req = [r for r in oa_srv.requests if r['path'] == '/v1/audio/speech'][-1]['json']
        self.assertEqual(oa_req['instructions'], '轻声')
        self.assertEqual(oa_req['lang'], 'zh')

    def test_expressive_prompt_mode_off_vs_on_and_extra_instructions(self):
        provider = {
            'id': 'local-irodori-tts', 'name': 'Irodori-TTS', 'api': 'speech',
            'presetId': IRODORI_TTS, 'pluginId': IRODORI_TTS, 'localCapability': IRODORI_CAPABILITY,
            'generationCapabilities': ['speech'], 'generationModels': [IRODORI_DEFAULT_MODEL],
            'irodori': {'deployMode': 'url', 'serverUrl': 'http://127.0.0.1:7865'},
        }
        # Default OFF: ZERO expressive prompt instructions injected!
        data_off = {
            'ui': {'language': 'zh'},
            'providers': [provider],
            'multimodal': normalize({'speech': {
                'providerId': provider['id'], 'model': IRODORI_DEFAULT_MODEL, 'toolEnabled': True,
                'language': 'zh', 'expressivePromptEnabled': False, 'expressivePromptExtra': 'ignored while off',
            }}),
        }
        cfg_off = generation_config(data_off)['speech']
        self.assertIsNotNone(cfg_off)
        self.assertFalse(cfg_off['expressivePromptEnabled'])
        self.assertNotIn('promptInstructions', cfg_off)

        # Enabled ON: injects verified tags & instructions + extra
        data_on = {
            'ui': {'language': 'zh'},
            'providers': [provider],
            'multimodal': normalize({'speech': {
                'providerId': provider['id'], 'model': IRODORI_DEFAULT_MODEL, 'toolEnabled': True,
                'language': 'zh', 'expressivePromptEnabled': True, 'expressivePromptExtra': '保持克制播音腔',
            }}),
        }
        cfg_on = generation_config(data_on)['speech']
        self.assertTrue(cfg_on['expressivePromptEnabled'])
        guide = cfg_on['promptInstructions']
        for tag in ('<whisper>', '<soft>', '<emphasis>', '<forceful>', '<fast>', '<slow>', '[笑い]', '[ため息]'):
            self.assertIn(tag, guide)
        self.assertIn('instructions', guide)
        self.assertIn('保持克制播音腔', guide)

        # English guide also includes all tags cleanly
        guide_en = build_expressive_prompt_guide('en', 'Keep it concise.')
        for tag in ('<whisper>', '<soft>', '<emphasis>', '<forceful>', '<fast>', '<slow>', '[笑い]', '[ため息]'):
            self.assertIn(tag, guide_en)
        self.assertIn('Keep it concise.', guide_en)

    def test_custom_voices_all_three_modes_validation_and_reupload_on_restart(self):
        srv = _MockIrodoriServer()
        self.addCleanup(srv.close)
        store = IrodoriVoiceStore(self.dir / 'profile')
        client = IrodoriTtsClient()

        # 1. Zero-audio voice_caption preset
        v_cap = store.add_from_caption('夜间旁白', '沉稳低沉的年轻男声', style_caption='语速舒缓', language='zh')
        self.assertEqual(v_cap['mode'], 'voice_caption')
        client.synthesize(srv.url, '晚安', lang='zh', voice_entry=v_cap)
        req_cap = [r for r in srv.requests if r['path'] == '/api/synth'][-1]['json']
        self.assertEqual(req_cap['preset_id'], 'none')
        self.assertEqual(req_cap['voice_caption'], '沉稳低沉的年轻男声')
        self.assertEqual(req_cap['style_caption'], '语速舒缓')

        # 2. Direct .irospk import + transparent re-upload after server restart
        spk_src = self.dir / 'hero.irospk'
        spk_src.write_bytes(b'IROSPK01' + b'\x00' * 128)
        v_spk = store.add_from_irospk('主角音色', spk_src, language='ja')
        self.assertEqual(v_spk['mode'], 'irospk')
        self.assertTrue(Path(v_spk['filePath']).is_file())
        client.synthesize(srv.url, 'こんにちは', lang='ja', voice_entry=v_spk)
        upload_reqs = [r for r in srv.requests if r['path'] == '/api/upload-ref']
        self.assertEqual(len(upload_reqs), 1)
        # Cached on second call
        client.synthesize(srv.url, 'もう一度', lang='ja', voice_entry=v_spk)
        self.assertEqual(len([r for r in srv.requests if r['path'] == '/api/upload-ref']), 1)
        # Server forgets preset after restart -> client auto re-uploads once and succeeds
        srv.fail_first_preset.add(upload_reqs[0]['id'])
        client.synthesize(srv.url, '再接続', lang='ja', voice_entry=v_spk)
        self.assertEqual(len([r for r in srv.requests if r['path'] == '/api/upload-ref']), 2)

        # 3a. Reference 3-30s WAV (no transcript required) without local binary -> stores WAV & uploads cleanly
        wav_src = self.dir / 'ref_5s.wav'
        wav_src.write_bytes(_make_wav_bytes(5.0, 24000))
        v_wav = store.add_from_wav('清脆女声', wav_src, language='zh')
        self.assertEqual(v_wav['mode'], 'wav')
        self.assertAlmostEqual(v_wav['durationSec'], 5.0, places=1)

        # 3b. Reference 3-30s WAV WITH local binary + codec -> invokes `iro pack-speaker` with CREATE_NO_WINDOW!
        fake_bin = self.dir / ('iro.exe' if os.name == 'nt' else 'iro')
        fake_codec = self.dir / 'weights.pth'
        fake_bin.write_bytes(b'bin')
        fake_codec.write_bytes(b'codec')
        pack_calls = []

        def fake_run_managed(cmd, **kwargs):
            pack_calls.append((cmd, kwargs))
            out_path = Path(cmd[cmd.index('-o') + 1])
            out_path.write_bytes(b'IROSPK_PACKED')
            return Mock(returncode=0, stdout=b'Packed ok', stderr=b'')

        with patch('app.irodori_tts.run_managed', side_effect=fake_run_managed):
            v_packed = store.add_from_wav('打包音色', wav_src, language='zh',
                                          binary_path=str(fake_bin), codec_path=str(fake_codec))
        self.assertEqual(v_packed['mode'], 'irospk')
        self.assertTrue(v_packed['packedFromWav'])
        self.assertEqual(pack_calls[0][0][1], 'pack-speaker')
        self.assertIn('--codec', pack_calls[0][0])
        self.assertIn('--ref-wav', pack_calls[0][0])
        if os.name == 'nt':
            self.assertEqual(pack_calls[0][1].get('creationflags'), CREATE_NO_WINDOW)

        # Strict validation rejects too-short WAV, wrong ext, UNC path
        short_wav = self.dir / 'short.wav'
        short_wav.write_bytes(_make_wav_bytes(1.0, 24000))
        with self.assertRaises(ValueError):
            store.add_from_wav('太短', short_wav)
        with self.assertRaises(ValueError):
            store.add_from_irospk('坏后缀', wav_src)
        with self.assertRaises(ValueError):
            store.add_from_irospk('UNC拒绝', '\\\\server\\share\\x.irospk')

        # Delete removes file and index entry
        spk_file = Path(v_spk['filePath'])
        store.delete(v_spk['id'])
        self.assertFalse(spk_file.exists())
        self.assertIsNone(store.get(v_spk['id']))

    def test_legacy_compat_and_gpt_sovits_startup_auto_download_disabled(self):
        # GPT-SoVITS must NOT auto-download on startup; Irodori-TTS is registered in PROVIDERS
        self.assertNotIn('speech-output', STARTUP_SPEECH)
        self.assertIn('speech-input', STARTUP_SPEECH)
        self.assertIn(IRODORI_CAPABILITY, PROVIDERS)

        with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(self.dir / 'startup-prof')}), \
                patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
            c = Controller(ROOT)
            try:
                c.localCapabilities.start_automatic_assets()
                self.assertNotIn('speech-output', c.localCapabilities._startup_speech)
                # VoiceCloning limit for speech-irodori is 30s
                c.voiceCloning.begin(IRODORI_CAPABILITY)
                self.assertEqual(c.voiceCloning.state['limit'], 30)
            finally:
                c.close()

        # Legacy Qwen3-TTS & GPT-SoVITS profiles continue to load cleanly without error
        legacy_dir = self.dir / 'legacy-profile'
        store = Store(legacy_dir)
        store.data['providers'] = [
            {'id': 'old-qwen', 'name': 'Haidass Qwen3-TTS', 'api': 'plugin',
             'pluginId': QWEN_TTS, 'localCapability': 'speech-qwen3',
             'generationCapabilities': ['speech'], 'generationModels': [QWEN_BASE]},
        ]
        store.data['multimodal'] = normalize({'speech': {
            'providerId': 'old-qwen', 'model': QWEN_BASE, 'voice': 'yanami-anna', 'format': 'wav', 'speed': 1.0, 'toolEnabled': True,
        }})
        store.save()
        reloaded = Store(legacy_dir)
        prov, model, settings = selection(reloaded.data, 'speech')
        self.assertEqual((prov['id'], model, settings['voice']), ('old-qwen', QWEN_BASE, 'yanami-anna'))
        self.assertEqual(settings['language'], 'zh')
        self.assertFalse(settings['expressivePromptEnabled'])

    def test_end_to_end_agent_umeko_desktop_configure_persist_reload_and_synthesize(self):
        srv = _MockIrodoriServer()
        self.addCleanup(srv.close)
        profile_dir = self.dir / 'agent-profile'
        spk_file = self.dir / 'agent_voice.irospk'
        spk_file.write_bytes(b'IROSPK01' + b'\x01' * 64)
        wav_file = self.dir / 'agent_ref.wav'
        wav_file.write_bytes(_make_wav_bytes(4.5, 24000))

        with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(profile_dir)}), \
                patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
            c = Controller(ROOT)
            try:
                ctrl = c._umeko_control
                # 1. Query initial status
                st0 = ctrl.execute({'operation': 'irodoriTts.status', 'arguments': {}})
                self.assertTrue(st0['ok'])
                self.assertFalse(st0['irodori']['active'])

                # 2. Configure & activate Irodori-TTS via umeko_desktop
                cfg_res = ctrl.execute({'operation': 'irodoriTts.configure', 'arguments': {'config': {
                    'activate': True,
                    'deployMode': 'url',
                    'serverUrl': srv.url,
                    'language': 'zh',
                    'model': 'irodori-v5-zh-mf',
                    'steps': 6,
                    'decoder': 'fast-24k',
                    'expressivePromptEnabled': True,
                    'expressivePromptExtra': '轻柔自然',
                }}})
                self.assertTrue(cfg_res['ok'], cfg_res)
                self.assertTrue(cfg_res['irodori']['active'])
                self.assertEqual(cfg_res['irodori']['language'], 'zh')
                self.assertEqual(cfg_res['irodori']['steps'], 6)
                self.assertTrue(cfg_res['irodori']['expressivePromptEnabled'])

                # 3. Add all 3 custom voice modes via umeko_desktop
                r_cap = ctrl.execute({'operation': 'irodoriTts.addVoice', 'arguments': {'config': {
                    'mode': 'voice_caption', 'name': '沉稳旁白', 'voiceCaption': '清晰的男声旁白', 'setDefault': False,
                }}})
                self.assertTrue(r_cap['ok'], r_cap)
                r_wav = ctrl.execute({'operation': 'irodoriTts.addVoice', 'arguments': {'config': {
                    'mode': 'wav', 'name': '录音音色', 'path': str(wav_file), 'setDefault': False,
                }}})
                self.assertTrue(r_wav['ok'], r_wav)
                r_spk = ctrl.execute({'operation': 'irodoriTts.addVoice', 'arguments': {'config': {
                    'mode': 'irospk', 'name': '导入音色', 'path': str(spk_file), 'setDefault': True,
                }}})
                self.assertTrue(r_spk['ok'], r_spk)
                spk_id = r_spk['voice']['id']

                voices_res = ctrl.execute({'operation': 'irodoriTts.voices', 'arguments': {}})
                self.assertTrue(voices_res['ok'])
                self.assertEqual(voices_res['defaultVoice'], spk_id)
                self.assertEqual(len([v for v in voices_res['voices'] if v['custom']]), 3)

                # 4. Run connectivity check & controlled short test synthesis
                chk = ctrl.execute({'operation': 'irodoriTts.test', 'arguments': {'config': {'checkOnly': True}}})
                self.assertTrue(chk['ok'] and chk['healthy'], chk)
                syn = ctrl.execute({'operation': 'irodoriTts.test', 'arguments': {'config': {'text': '你好世界'}}})
                self.assertTrue(syn['ok'] and Path(syn['path']).is_file() and syn['durationMs'] > 0, syn)

                # 5. Reject unsafe inputs (credentialed URL / unknown key / invalid voice path)
                bad_url = ctrl.execute({'operation': 'irodoriTts.configure', 'arguments': {'config': {
                    'deployMode': 'url', 'serverUrl': 'http://user:pass@127.0.0.1:7865',
                }}})
                self.assertFalse(bad_url['ok'])
                bad_voice = ctrl.execute({'operation': 'irodoriTts.addVoice', 'arguments': {'config': {
                    'mode': 'irospk', 'name': 'bad', 'path': 'relative/bad.irospk',
                }}})
                self.assertFalse(bad_voice['ok'])

                # 6. generation.get exposes Irodori & expressive prompt guide
                gen_get = ctrl.execute({'operation': 'generation.get', 'arguments': {}})
                self.assertTrue(gen_get['ok'])
                self.assertTrue(gen_get['toolSelections']['speech']['irodori'])
                self.assertIn('<whisper>', gen_get['toolSelections']['speech']['promptInstructions'])

                # 7. Full synthesis through unified gateway.generate (with per-call lang & instructions)
                gen_out = run_generation(c.gateway, {
                    'kind': 'speech',
                    'text': '<emphasis>测试语音</emphasis>',
                    'lang': 'ja',
                    'instructions': '元気に話す',
                    'format': 'wav',
                })
                raw_audio = base64.b64decode(gen_out['items'][0]['data'])
                self.assertTrue(raw_audio.startswith(b'RIFF'))
                last_synth = [r for r in srv.requests if r['path'] == '/api/synth'][-1]['json']
                self.assertEqual(last_synth['lang'], 'ja')
                self.assertEqual(last_synth['style_caption'], '元気に話す')

                # 8. Desktop pet SpeechPlugins also works with Irodori-TTS
                pet_plugins = SpeechPlugins(profile_dir / 'pet-plugins', c)
                wav_pet, ms_pet, _ = pet_plugins.gen_voice(
                    '桌宠问候', {'engine': 'umeko', 'lang': 'zh', 'instruct': '开心'}, threading.Event()
                )
                self.assertTrue(wav_pet.startswith(b'RIFF') and ms_pet > 0)
            finally:
                c.close()

        # 9. Reload fresh Controller from disk -> verify 100% persistence!
        with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(profile_dir)}), \
                patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
            c2 = Controller(ROOT)
            try:
                snap = c2._umeko_control.execute({'operation': 'irodoriTts.status', 'arguments': {}})['irodori']
                self.assertTrue(snap['active'])
                self.assertEqual(snap['deployMode'], 'url')
                self.assertEqual(snap['configuredServerUrl'], srv.url)
                self.assertEqual(snap['language'], 'zh')
                self.assertEqual(snap['model'], 'irodori-v5-zh-mf')
                self.assertEqual(snap['steps'], 6)
                self.assertEqual(snap['decoder'], 'fast-24k')
                self.assertTrue(snap['expressivePromptEnabled'])
                self.assertEqual(snap['expressivePromptExtra'], '轻柔自然')
                self.assertEqual(snap['voice'], spk_id)
                self.assertEqual(len([v for v in snap['voices'] if v['custom']]), 3)

                # Delete custom voice via umeko_desktop
                del_res = c2._umeko_control.execute({'operation': 'irodoriTts.deleteVoice', 'arguments': {'id': spk_id}})
                self.assertTrue(del_res['ok'], del_res)
                self.assertEqual(c2.store.data['multimodal']['speech']['voice'], '')
            finally:
                c2.close()


if __name__ == '__main__':
    unittest.main()
