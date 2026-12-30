"""Unit and mock-HTTP integration tests for Irodori-TTS v5 local speech integration."""
from __future__ import annotations

import base64
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
import urllib.parse
import wave

from PySide6.QtCore import QCoreApplication, QUrl
from PySide6.QtTest import QSignalSpy

from app.briefing_video import narrators
from app.controller import Controller
from app.generation import generate as run_generation, generation_config, selection
from app.irodori_tts import (
    CREATE_NO_WINDOW,
    IROSPK_MAGIC,
    IrodoriServerManager,
    IrodoriTtsClient,
    IrodoriVoiceStore,
    _validate_iro_binary_path,
    _validate_local_path,
    build_expressive_prompt_guide,
    inspect_model_dir,
    resolve_sampling_params,
)
from app.local_provider_deployment import PROVIDERS, STARTUP_SPEECH
from app.multimodal_settings import (
    IRODORI_CAPABILITY,
    IRODORI_DEFAULT_MODEL,
    IRODORI_TTS,
    QWEN_BASE,
    QWEN_TTS,
    normalize,
)
from app.pet_speech_plugins import SpeechPlugins
from app.storage import Store
from app.voice_input import wav_bytes_from_pcm16

APP = QCoreApplication.instance() or QCoreApplication([])
ROOT = Path(__file__).resolve().parents[1]


def _make_wav_bytes(seconds: float = 4.0, rate: int = 24000) -> bytes:
    frames = max(1, int(seconds * rate))
    pcm = struct.pack(f'<{frames}h', *((4000 if (i // 30) % 2 == 0 else -4000) for i in range(frames)))
    return wav_bytes_from_pcm16(pcm, rate)


def _make_irospk_bytes(extra_len: int = 64) -> bytes:
    return IROSPK_MAGIC + b'\x00' * max(16, extra_len)


def _wait_job(ctrl, job_id: str, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        APP.processEvents()
        res = ctrl.execute({'operation': 'jobs.get', 'arguments': {'id': job_id}})
        if res.get('ok') and res.get('jobs'):
            job = res['jobs'][0]
            if job['status'] in ('done', 'failed'):
                return job
        time.sleep(0.02)
    raise AssertionError(f'Timed out waiting for job {job_id}')


class _MockIrodoriServer:
    """In-process mock of `iro serve` matching crates/iro-engine/src/server.rs verbatim."""

    def __init__(self, *, openai_only: bool = False):
        self.requests: list[dict] = []
        self.uploads: dict[str, bytes] = {}
        self.next_upload = 1
        self.openai_only = openai_only
        self.fail_first_preset: set[str] = set()
        self.fail_non_preset_400: bool = False
        self.active_model: str = 'mf6-vnni'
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
                        'status': 'ok', 'backend': 'cpu', 'active_model': parent.active_model,
                        'unloaded': False, 'sample_rate': 24000,
                    })
                    return
                if parsed.path == '/api/status':
                    self._send_json(200, {
                        'backend': 'cpu', 'active_model': parent.active_model,
                        'flow_mode': 'MeanFlow 6-Step Linear VNNI-G128',
                        'decoder_label': 'Fast-Decoder 24k', 'sample_rate': 24000,
                        'unloaded': False, 'idle_unload_secs': 300, 'models': [],
                    })
                    return
                if parsed.path == '/api/presets':
                    voices = [
                        {'id': 'default_ref', 'name': 'Default Ref', 'kind': 'wav', 'total_sec': 6.0, 'is_custom': False},
                        {'id': 'custom_99', 'name': '自定义 · uploaded', 'kind': 'latent', 'total_sec': 0.0, 'is_custom': True},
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
                if parsed.path == '/api/model':
                    payload = json.loads(body.decode('utf-8'))
                    parent.requests.append({'method': 'POST', 'path': parsed.path, 'json': payload})
                    parent.active_model = payload['model']
                    self._send_json(200, {'backend': 'cpu', 'active_model': parent.active_model, 'sample_rate': 24000})
                    return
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
                    if parent.fail_non_preset_400:
                        self._send_json(400, {'error': 'text exceeds maximum length'})
                        return
                    pid = payload.get('preset_id', '')
                    if pid in parent.fail_first_preset:
                        parent.fail_first_preset.discard(pid)
                        self._send_json(400, {'error': f'未找到角色音色预设: {pid}'})
                        return
                    self.send_response(200)
                    self.send_header('Content-Type', 'audio/wav')
                    self.send_header('Content-Length', str(len(parent._sample_wav)))
                    self.send_header('X-Iro-Model', parent.active_model)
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
                    self.send_header('X-Iro-Model', parent.active_model)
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
    def test_empty_model_dir_uses_library(self):
        root = self.dir / '中文 模型'
        (self.dir / 'local-capabilities.json').write_text(json.dumps({'root': str(root)}), encoding='utf8')
        with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(self.dir)}):
            for folder in ('weights/irodori-zh/0.1.0/all', 'Irodori-TTS-v5-Small-ZH'):
                with self.subTest(folder=folder):
                    path = root / folder / 'model.safetensors'
                    path.parent.mkdir(parents=True)
                    path.write_bytes(b'x')
                    try:
                        self.assertEqual(inspect_model_dir()['zhRf'], str(path.resolve()))
                    finally:
                        path.unlink()

    def _managed_files(self, root):
        paths = {}
        for asset, name in [('zh', 'model.safetensors'), ('ja', 'model.safetensors'),
                            ('codec', 'weights.pth'), ('tokenizer', 'tokenizer.json')]:
            path = root / 'weights' / ('irodori-' + asset) / '0.2.0' / 'all' / name
            path.parent.mkdir(parents=True)
            path.write_bytes(b'fixture')
            paths[asset] = path.resolve()
        (root / ('iro.exe' if os.name == 'nt' else 'iro')).write_bytes(b'iro')
        return paths

    def test_managed_language_selects_only_matching_flow(self):
        paths = self._managed_files(self.dir)
        found = inspect_model_dir(str(self.dir))
        self.assertEqual((found['zhRf'], found['jaMf']), (str(paths['zh']), str(paths['ja'])))
        manager = IrodoriServerManager(self.dir, IrodoriTtsClient())
        for lang, flow, serve in [('zh', 'rf', 'rf16-nonuniform-vnni'), ('ja', 'mf', 'mf6-vnni')]:
            speech = {'model': f'irodori-v5-{lang}-mf', 'language': lang}
            cmd = manager.build_command({}, speech, found, 17865)
            self.assertEqual(cmd[cmd.index('--model') + 1], serve)
            self.assertEqual(cmd[cmd.index(f'--{flow}-checkpoint') + 1], str(paths[lang]))
            self.assertNotIn(str(paths['ja' if lang == 'zh' else 'zh']), cmd)
        with self.assertRaisesRegex(ValueError, 'model.safetensors'):
            manager.build_command({}, {'model': 'irodori-v5-zh-mf'}, dict(found, zhRf=''), 17865)

    def _flat_checkpoint(self, folder):
        folder.mkdir(parents=True)
        for name in ('iro.exe' if os.name == 'nt' else 'iro', 'weights.pth', 'tokenizer.json', 'model.safetensors'):
            (folder / name).write_bytes(b'x')
        return str((folder / 'model.safetensors').resolve())

    def test_direct_language_checkpoint(self):
        manager = IrodoriServerManager(self.dir, IrodoriTtsClient())
        for suffix, flow in [('ZH', 'rf'), ('ZH-MF', 'mf'), ('ZH-RF', 'rf')]:
            with self.subTest(suffix=suffix):
                folder = self.dir / ('Irodori-TTS-v5-Small-' + suffix)
                checkpoint = self._flat_checkpoint(folder)
                found = inspect_model_dir(str(folder))
                self.assertTrue(found['ready'])
                self.assertEqual(found['zh' + flow.title()], checkpoint)
                self.assertFalse(found['jaMf'] or found['jaRf'])
                cmd = manager.build_command({}, {'model': 'irodori-v5-zh-' + flow}, found, 17865)
                self.assertEqual(cmd[cmd.index('--' + flow + '-checkpoint') + 1], checkpoint)
                with self.assertRaisesRegex(ValueError, 'model.safetensors'):
                    manager.build_command({}, {'model': 'irodori-v5-ja-rf'}, found, 17865)

    def test_direct_managed_checkpoint_requires_installed_matching_size(self):
        folder = self.dir / 'weights/irodori-zh/0.1.0/all'
        checkpoint = self._flat_checkpoint(folder)
        manager = IrodoriServerManager(self.dir, IrodoriTtsClient())
        for state, size in [('incomplete', 4747968826), ('incomplete', 1), ('installed', 4747968826)]:
            with self.subTest(state=state, size=size):
                catalog = {folder.resolve(): {'state': state, 'source': {'bytes': size}}}
                found = inspect_model_dir(str(folder), catalog=catalog)
                self.assertFalse(found['ready'])
                with self.assertRaisesRegex(ValueError, 'model.safetensors'):
                    manager.build_command({}, {'model': 'irodori-v5-zh-rf'}, found, 17865)
        catalog = {folder.resolve(): {'state': 'installed', 'source': {'bytes': 1}}}
        found = inspect_model_dir(str(folder), catalog=catalog)
        self.assertTrue(found['ready'])
        self.assertEqual(found['zhRf'], checkpoint)
        self.assertFalse(found['jaMf'] or found['jaRf'])

    def test_incomplete_managed_versions_and_flat_files(self):
        paths = self._managed_files(self.dir)
        paths['ja'].unlink()
        old = paths['zh']
        newer = old.parents[2] / '0.10.0' / 'all' / old.name
        newer.parent.mkdir(parents=True)
        newer.touch()
        found = inspect_model_dir(str(self.dir))
        self.assertEqual(found['zhRf'], str(old))
        self.assertTrue(found['ready'])
        self.assertFalse(found['discoveryWarning'])
        catalog = {old.parent: {'state': 'installed', 'source': {'bytes': 100}}}
        self.assertFalse(inspect_model_dir(str(self.dir), catalog=catalog)['ready'])
        catalog[old.parent] = {'state': 'incomplete'}
        self.assertFalse(inspect_model_dir(str(self.dir), catalog=catalog)['ready'])
        old.unlink()
        found = inspect_model_dir(str(self.dir))
        self.assertFalse(found['ready'])
        self.assertIn('model.safetensors', found['discoveryWarning'])
        newer.write_bytes(b'x')
        metadata = {'id': 'irodori-zh', 'version': '0.10.0', 'files': {old.name: {'bytes': 2}}}
        (newer.parent / 'asset.json').write_text(json.dumps(metadata), encoding='utf8')
        self.assertFalse(inspect_model_dir(str(self.dir))['ready'])
        newer.write_bytes(b'xx')
        self.assertTrue(inspect_model_dir(str(self.dir))['ready'])
        (newer.parent / 'asset.invalid').touch()
        self.assertFalse(inspect_model_dir(str(self.dir))['ready'])
        for key in ('codec', 'tokenizer'):
            paths[key].write_bytes(b'')
            (self.dir / paths[key].name).touch()
            self.assertFalse(inspect_model_dir(str(self.dir))[key])

    def test_external_synthesis_protects_only_selected_managed_assets(self):
        with self._legacy_controller() as c:
            manager = c.localCapabilities
            service = c.irodoriTts
            paths = self._managed_files(Path(manager.root))
            for key, path in paths.items():
                asset = 'irodori-' + key
                manager._rows[asset] = dict(id=asset, capability='speech-irodori', state='installed',
                                            removable=True, directory=str(path.parent), version='0.2.0')
            service.account()['irodori'] = {'deployMode': 'managed'}
            for lang in ('zh', 'ja'):
                c.store.data['multimodal']['speech'].update(language=lang, model=f'irodori-v5-{lang}-mf')
                service.server.begin_call()
                try:
                    for key in paths:
                        blocker = manager.operation_blocker('remove', 'irodori-' + key)
                        active = key in (lang, 'codec', 'tokenizer')
                        self.assertEqual(blocker['blocked'], active, blocker)
                        if active:
                            self.assertEqual(blocker['reason'], 'speech_running')
                finally:
                    service.server.end_call()
                for key in paths:
                    self.assertFalse(manager.operation_blocker('remove', 'irodori-' + key)['blocked'])

            # A request can override the selected Japanese profile with a Chinese model.
            def synthesize(*args, **kwargs):
                self.assertTrue(manager.operation_blocker('remove', 'irodori-zh')['blocked'])
                self.assertFalse(manager.operation_blocker('remove', 'irodori-ja')['blocked'])
                return {'data': b'RIFF'}

            with patch.object(service.server, 'ensure_started', return_value='http://127.0.0.1:8765'), \
                    patch.object(service.client, 'synthesize', side_effect=synthesize):
                service.synthesize_for_generation(service.account(), 'irodori-v5-zh-mf', '你好', {'lang': 'zh'})
            self.assertFalse(manager.operation_blocker('remove', 'irodori-zh')['blocked'])

    def test_discovery_messages_have_english_translations(self):
        english = (ROOT / 'app/qml/english.js').read_text(encoding='utf8')
        found = inspect_model_dir(str(self.dir / 'missing'), str(self.dir / 'missing-bin'))
        self.assertEqual(len(found['diagnostics']), 3)
        for item in found['diagnostics']:
            self.assertIn(json.dumps(item['template'], ensure_ascii=False) + ':', english)

    def test_unready_narrator_hidden(self):
        from app.irodori_tts import make_irodori_provider_record
        record = make_irodori_provider_record(irodori_cfg={'deployMode': 'url'},
                                              voices=[{'id': 'speaker'}])
        self.assertEqual(narrators({'providers': [record]}), [])

    def test_library_versions_fallback_and_explicit_override(self):
        active = self.dir / '新 目录'
        fallback = self.dir / 'local-capabilities'
        def add(root, relative):
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'x')
            return str(path.resolve())
        add(active, 'weights/irodori-zh/0.2.0/all/model.safetensors')
        zh = add(active, 'weights/irodori-zh/0.10.0/all/model.safetensors')
        ja = add(active, 'weights/irodori-ja/0.1.0/all/model.safetensors')
        other = add(fallback, 'Irodori-TTS-v5-Small-ZH-RF/model.safetensors')
        add(fallback, 'weights/irodori-codec/0.1.0/all/weights.pth')
        add(fallback, 'weights/irodori-tokenizer/0.1.0/all/tokenizer.json')
        binary = add(active, 'iro.exe' if os.name == 'nt' else 'iro')
        found = inspect_model_dir(profile=self.dir, root=active, binary_path=binary)
        self.assertTrue(found['ready'], found)
        self.assertEqual((found['zhRf'], found['jaMf']), (zh, ja))
        self.assertEqual(inspect_model_dir(str(fallback), root=active)['zhRf'], other)
        for suffix, field in [('JA', 'jaRf'), ('JA-MF', 'jaMf'), ('JA-RF', 'jaRf')]:
            path = add(active / suffix, f'Irodori-TTS-v5-Small-{suffix}/model.safetensors')
            self.assertEqual(inspect_model_dir(str(active / suffix))[field], path)

    def test_redirected_parent_and_escape_diagnostics(self):
        root = self.dir / '模型 目录'
        target = self.dir / 'outside'
        target.mkdir()
        (target / 'model.safetensors').write_bytes(b'x')
        root.mkdir()
        link = root / 'zh-rf'
        if os.name == 'nt':
            subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(link), str(target)],
                           check=True, creationflags=CREATE_NO_WINDOW, stdout=subprocess.DEVNULL)
        else:
            link.symlink_to(target, target_is_directory=True)
        found = inspect_model_dir(str(root))
        self.assertFalse(found['zhRf'])
        self.assertIn('Unsafe link', found['discoveryWarning'])
        self.assertIn('missing-dir', inspect_model_dir(str(root / 'missing-dir'))['discoveryWarning'])
        self.assertIn('missing-bin', inspect_model_dir(str(root), str(root / 'missing-bin'))['discoveryWarning'])
        nested = target / 'nested'
        nested.mkdir()
        (nested / 'model.safetensors').write_bytes(b'x')
        self.assertEqual(inspect_model_dir(str(link / 'nested'))['jaRf'], str(nested.resolve() / 'model.safetensors'))

    def test_synthesis_blocks_service_operations(self):
        with self._legacy_controller('http://127.0.0.1:8765') as c:
            c.irodoriTts.server.begin_call()
            try:
                blocker = c.localCapabilities.operation_blocker('uninstallProvider', IRODORI_CAPABILITY)
                self.assertEqual(blocker['reason'], 'speech_running')
            finally:
                c.irodoriTts.server.end_call()

    def test_default_library_activation_and_generation_selection(self):
        with self._legacy_controller() as c:
            service = c.irodoriTts
            self.assertTrue(service.show_external())
            root = c.store.directory / 'local-capabilities'
            self._populate_fake_model_dir().rename(root)
            status = service.configure_dict({'deployMode': 'managed', 'activate': True})
            self.assertEqual(status['modelDir'], '')
            self.assertTrue(status['active'])
            self.assertEqual(selection(c.store.data, 'speech')[0]['id'], status['providerId'])
            self.assertTrue(service.show_external())
            c.store.data['multimodal']['speech']['providerId'] = ''
            self.assertFalse(service.show_external())
            service.configure_dict({'serverUrl': 'http://127.0.0.1:7865'})
            self.assertTrue(service.show_external())

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='umeko-irodori-')
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)

    def _populate_fake_model_dir(self, *, include_mf: bool = True, include_rf: bool = True, exported_fast: bool = True) -> Path:
        root = self.dir / f'irodori-models-{include_mf}-{include_rf}-{exported_fast}'
        files = [
            'bin/iro.exe' if os.name == 'nt' else 'bin/iro',
            'Irodori-TTS-v5-Small-ZH-MF/tokenizer/tokenizer.json',
            'Semantic-DACVAE-Japanese-32dim/weights.pth',
            'dena-distilled-decoder/w768-48k/model.safetensors',
            'zh_dict.txt',
        ]
        if include_mf:
            files += [
                'Irodori-TTS-v5-Small-ZH-MF/model.safetensors',
                'Irodori-TTS-v5-Small-MF/model.safetensors',
            ]
        if include_rf:
            files += [
                'Irodori-TTS-v5-Small-ZH-RF/model.safetensors',
                'Irodori-TTS-v5-Small/model.safetensors',
            ]
        if exported_fast:
            files += [
                'fast-decoder/fast_decoder.safetensors',
                'fast-decoder/fast_decoder_config.json',
            ]
        else:
            files += ['fast-decoder/weights.pth']
        for rel in files:
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b'fixture')
        return root

    def _make_fake_serve_script(self) -> Path:
        helper_script = self.dir / 'fake_iro_serve.py'
        helper_script.write_text(
            "import json, sys\n"
            "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
            "port = int(sys.argv[sys.argv.index('--port') + 1])\n"
            "active = sys.argv[sys.argv.index('--model') + 1] if '--model' in sys.argv else 'mf6-vnni'\n"
            "state = {'active': active, 'switches': []}\n"
            "class H(BaseHTTPRequestHandler):\n"
            "    def log_message(self, *a): pass\n"
            "    def _json(self, code, data):\n"
            "        body = json.dumps(data).encode()\n"
            "        self.send_response(code)\n"
            "        self.send_header('Content-Type','application/json')\n"
            "        self.send_header('Content-Length', str(len(body)))\n"
            "        self.end_headers()\n"
            "        self.wfile.write(body)\n"
            "    def do_GET(self):\n"
            "        if self.path == '/api/status':\n"
            "            self._json(200, {'backend':'cpu','active_model':state['active'],'switches':state['switches'],'sample_rate':24000})\n"
            "            return\n"
            "        self._json(200, {'status':'ok','backend':'cpu','active_model':state['active'],'sample_rate':24000})\n"
            "    def do_POST(self):\n"
            "        length = int(self.headers.get('Content-Length', '0'))\n"
            "        raw = self.rfile.read(length) if length else b'{}'\n"
            "        if self.path == '/api/model':\n"
            "            req = json.loads(raw.decode())\n"
            "            state['active'] = req['model']\n"
            "            state['switches'].append(req['model'])\n"
            "            self._json(200, {'backend':'cpu','active_model':state['active'],'sample_rate':24000})\n"
            "            return\n"
            "        self._json(404, {'error':'not found'})\n"
            "HTTPServer(('127.0.0.1', port), H).serve_forever()\n",
            encoding='utf-8',
        )
        return helper_script

    def test_model_discovery_m2_fast_decoder_and_managed_serve_command_flags(self):
        model_dir = self._populate_fake_model_dir(exported_fast=True)
        discovered = inspect_model_dir(str(model_dir))
        self.assertTrue(discovered['ready'])
        for key in ('binary', 'zhMf', 'zhRf', 'jaMf', 'jaRf', 'codec', 'tokenizer', 'fastDecoder', 'distilledDecoder', 'zhDict'):
            self.assertTrue(discovered[key], key)

        # M2: Raw unexported weights.pth alone must NOT be accepted as fastDecoder
        raw_dir = self._populate_fake_model_dir(exported_fast=False)
        self.assertEqual(inspect_model_dir(str(raw_dir))['fastDecoder'], '')

        client = IrodoriTtsClient()
        manager = IrodoriServerManager(self.dir / 'profile', client)
        cmd = manager.build_command(
            {'deployMode': 'managed', 'backend': 'cpu', 'lowRam': True, 'idleUnloadSecs': 180},
            {'model': 'irodori-v5-zh-mf', 'language': 'zh', 'steps': 6, 'decoder': 'fast-24k'},
            discovered,
            port=17865,
        )
        self.assertEqual(cmd[1], 'serve')
        for flag in ('--host', '127.0.0.1', '--port', '17865', '--backend', 'cpu', '--model', 'mf6-vnni',
                     '--fast-decoder', '--low-ram', '--vnni', '--idle-unload-secs', '180', '--speaker-cache-dir', '--zh-dict'):
            self.assertIn(flag, cmd)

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

    def test_b1_security_binary_allowlist_symlink_ancestors_and_windows_sandbox_gate(self):
        # 1. Binary allowlist rejects scripts and arbitrary executables
        for bad_name in ('evil.bat', 'evil.cmd', 'evil.ps1', 'calc.exe', 'iro.bat', 'not-iro'):
            p = self.dir / bad_name
            p.write_bytes(b'x')
            with self.assertRaises(ValueError, msg=f'Should reject {bad_name}'):
                _validate_iro_binary_path(str(p))

        good_bin = self.dir / ('iro.exe' if os.name == 'nt' else 'iro')
        good_bin.write_bytes(b'x')
        self.assertEqual(_validate_iro_binary_path(str(good_bin)), good_bin.resolve())

        # 2. Ancestor symlink / junction rejection
        nested = self.dir / 'sub' / 'file.irospk'
        nested.parent.mkdir(parents=True, exist_ok=True)
        nested.write_bytes(_make_irospk_bytes())
        with patch('app.irodori_tts._is_link_or_junction', side_effect=lambda p: p == nested.parent):
            with self.assertRaises(ValueError):
                _validate_local_path(str(nested), expect_file=True)

        # 3. Windows Sandbox blocks host binary/modelDir/managed configure, test, and local pack-speaker addVoice
        model_dir = self._populate_fake_model_dir()
        wav_file = self.dir / 'sbx.wav'
        wav_file.write_bytes(_make_wav_bytes(4.0, 24000))
        with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(self.dir / 'sbx-prof')}), \
                patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
            c = Controller(ROOT)
            try:
                # Pre-configure local managed paths BEFORE enabling sandbox (to test addVoice pack-speaker gate)
                c.irodoriTts.configure_dict({'deployMode': 'managed', 'modelDir': str(model_dir), 'activate': False})
                ctrl = c._umeko_control
                with patch.object(type(c.windowsSandbox), 'state', new_callable=lambda: property(lambda _self: {'enabled': True})):
                    # Blocked: modifying binaryPath / modelDir / activating managed mode
                    for bad_cfg in (
                        {'binaryPath': str(good_bin)},
                        {'modelDir': str(model_dir)},
                        {'deployMode': 'managed', 'activate': True},
                        {'activate': True},  # effective mode is managed!
                    ):
                        res = ctrl.execute({'operation': 'irodoriTts.configure', 'arguments': {'config': bad_cfg}})
                        self.assertFalse(res['ok'], f'Sandbox must block {bad_cfg}: {res}')
                        self.assertIn('Sandbox', res['error'])

                    # Blocked: irodoriTts.test
                    t_res = ctrl.execute({'operation': 'irodoriTts.test', 'arguments': {'config': {'checkOnly': True}}})
                    self.assertFalse(t_res['ok'])
                    self.assertIn('Sandbox', t_res['error'])

                    # Blocked: addVoice(wav) when local binary+codec would spawn iro pack-speaker
                    v_res = ctrl.execute({'operation': 'irodoriTts.addVoice', 'arguments': {'config': {
                        'mode': 'wav', 'name': 'sbx-wav', 'path': str(wav_file),
                    }}})
                    self.assertFalse(v_res['ok'])
                    self.assertIn('Sandbox', v_res['error'])

                    # Allowed: zero-audio voice_caption and switching to pure HTTP URL mode
                    cap_res = ctrl.execute({'operation': 'irodoriTts.addVoice', 'arguments': {'config': {
                        'mode': 'voice_caption', 'name': 'sbx-cap', 'voiceCaption': 'clear voice',
                    }}})
                    self.assertTrue(cap_res['ok'], cap_res)
                    url_res = ctrl.execute({'operation': 'irodoriTts.configure', 'arguments': {'config': {
                        'deployMode': 'url', 'serverUrl': 'http://127.0.0.1:7865', 'activate': True,
                    }}})
                    self.assertTrue(url_res['ok'], url_res)
            finally:
                c.close()

    def test_b2_b3_server_concurrency_hot_model_switch_and_clean_shutdown(self):
        model_dir = self._populate_fake_model_dir()
        helper_script = self._make_fake_serve_script()
        client = IrodoriTtsClient()
        manager = IrodoriServerManager(self.dir / 'profile-b2', client)
        self.addCleanup(manager.close)
        seen_cmds = []
        seen_flags = []
        real_popen = subprocess.Popen

        def wrapped_popen(cmd, **kwargs):
            seen_cmds.append(list(cmd))
            seen_flags.append(kwargs.get('creationflags', 0))
            port_idx = cmd.index('--port')
            model_idx = cmd.index('--model')
            return real_popen(
                [sys.executable, str(helper_script), '--port', cmd[port_idx + 1], '--model', cmd[model_idx + 1]],
                **kwargs,
            )

        iro_cfg = {'deployMode': 'managed', 'modelDir': str(model_dir), 'binaryPath': '', 'backend': 'cpu', 'lowRam': True, 'idleUnloadSecs': 300}
        speech_mf = {'model': 'irodori-v5-zh-mf', 'language': 'zh', 'steps': 6, 'decoder': 'fast-24k'}

        with patch('app.irodori_tts.subprocess.Popen', side_effect=wrapped_popen):
            # B2: 4 concurrent threads race to call ensure_started -> MUST spawn exactly 1 process & return same URL!
            urls: list[str] = []
            errors: list[Exception] = []

            def caller():
                try:
                    urls.append(manager.ensure_started(iro_cfg, speech_mf, timeout=10.0))
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=caller) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=12.0)
            self.assertEqual(errors, [])
            self.assertEqual(len(urls), 4)
            self.assertEqual(len(set(urls)), 1)
            self.assertEqual(len(seen_cmds), 1)
            if os.name == 'nt':
                self.assertEqual(seen_flags[0], CREATE_NO_WINDOW)

            # B3: Switching MF -> RF on same checkpoints hot-switches via POST /api/model without respawning!
            speech_rf = {'model': 'irodori-v5-zh-rf', 'language': 'zh', 'steps': 16, 'decoder': 'fast-24k'}
            url_rf = manager.ensure_started(iro_cfg, speech_rf, timeout=10.0)
            self.assertEqual(url_rf, urls[0])
            self.assertEqual(len(seen_cmds), 1)
            st = client.status(url_rf)
            self.assertEqual(st['active_model'], 'rf16-nonuniform-vnni')
            self.assertIn('rf16-nonuniform-vnni', st['switches'])

            # Switching decoder restarts server cleanly
            speech_rf_distilled = {**speech_rf, 'decoder': 'distilled-48k'}
            url_restarted = manager.ensure_started(iro_cfg, speech_rf_distilled, timeout=10.0)
            self.assertEqual(len(seen_cmds), 2)
            self.assertNotEqual(url_restarted, url_rf)

            manager.stop()
            self.assertFalse(manager.running)
            self.assertEqual(manager.activity, '')

    def test_b3_i6_dynamic_t_schedule_and_effective_flow_per_lang_and_checkpoint(self):
        # RF dynamic t_schedule_mode per step count
        self.assertEqual(resolve_sampling_params('irodori-v5-zh-rf', 'zh', 14), (14, '', 'nonuniform14'))
        self.assertEqual(resolve_sampling_params('irodori-v5-zh-rf', 'zh', 16), (16, '', 'nonuniform16'))
        self.assertEqual(resolve_sampling_params('irodori-v5-zh-rf', 'zh', 18), (18, '', 'nonuniform18'))
        self.assertEqual(resolve_sampling_params('irodori-v5-zh-rf', 'zh', 20), (20, '', 'nonuniform20'))
        self.assertEqual(resolve_sampling_params('irodori-v5-zh-rf', 'zh', 24), (24, '', 'nonuniform'))
        self.assertEqual(resolve_sampling_params('irodori-v5-zh-rf', 'zh', 32), (32, '', ''))

        # I6: Per-call lang='ja' on zh-mf uses gentle (6/8 steps) or linear (4 steps); zh uses linear
        self.assertEqual(resolve_sampling_params('irodori-v5-zh-mf', 'zh', 6), (6, 'linear', ''))
        self.assertEqual(resolve_sampling_params('irodori-v5-zh-mf', 'ja', 6), (6, 'gentle', ''))
        self.assertEqual(resolve_sampling_params('irodori-v5-ja-mf', 'ja', 4), (4, 'linear', ''))
        self.assertEqual(resolve_sampling_params('irodori-v5-ja-mf', 'ja', 8), (8, 'gentle', ''))

        # I6: RF-only checkpoint fallback with MF model drops MF steps=6 and mf_schedule='linear'
        self.assertEqual(resolve_sampling_params('irodori-v5-zh-mf', 'zh', 6, effective_flow='rf'), (None, '', ''))

        srv = _MockIrodoriServer()
        self.addCleanup(srv.close)
        client = IrodoriTtsClient()
        client.synthesize(srv.url, 'RF20 测试', lang='zh', model_id='irodori-v5-zh-rf', steps=20)
        req_rf20 = [r for r in srv.requests if r['path'] == '/api/synth'][-1]['json']
        self.assertEqual(req_rf20['t_schedule_mode'], 'nonuniform20')
        self.assertNotIn('mf_schedule', req_rf20)

        client.synthesize(srv.url, 'RF32 测试', lang='zh', model_id='irodori-v5-zh-rf', steps=32)
        req_rf32 = [r for r in srv.requests if r['path'] == '/api/synth'][-1]['json']
        self.assertNotIn('t_schedule_mode', req_rf32)

        # OpenAI-only fallback when /api/synth returns 404
        oa_srv = _MockIrodoriServer(openai_only=True)
        self.addCleanup(oa_srv.close)
        out_oa = client.synthesize(oa_srv.url, '回退测试', lang='zh', instructions='轻声')
        self.assertTrue(out_oa['data'].startswith(b'RIFF'))
        oa_req = [r for r in oa_srv.requests if r['path'] == '/v1/audio/speech'][-1]['json']
        self.assertEqual(oa_req['instructions'], '轻声')
        self.assertEqual(oa_req['lang'], 'zh')

    def test_url_confirmation_migration(self):
        from app.irodori_tts import DEFAULT_SERVER_URL, is_irodori_config_ready, normalize_irodori_config
        custom = 'http://192.168.1.5:7865'
        for url, explicit, expected in [
            ('', True, False), (DEFAULT_SERVER_URL, None, False), (DEFAULT_SERVER_URL, True, True),
            ('HTTP://127.0.0.1:7865/', True, True), (custom + '/', None, True), (custom, False, False), ('invalid', True, False),
        ]:
            raw = {'deployMode': 'url', 'serverUrl': url}
            if explicit is not None:
                raw['serverUrlExplicit'] = explicit
            cfg = normalize_irodori_config(raw)
            self.assertEqual(cfg['serverUrlExplicit'], expected)
            self.assertEqual(is_irodori_config_ready(cfg), expected)

    def test_external_drafts_and_round_trip_to_local_speech(self):
        profile = self.dir / 'speech-routing'
        spec = PROVIDERS['speech-irodori']
        with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(profile)}), patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
            c = Controller(ROOT)
            try:
                iro = c.irodoriTts
                iro.configure_dict({'deployMode': 'url'})
                self.assertEqual(iro.account()['baseUrl'], '')
                self.assertFalse(c.store.data['multimodal']['speech']['providerId'])
                local = {'providerId': 'local-v5', 'model': spec.model}
                c.store.data['providers'].append({
                    'id': local['providerId'], 'api': 'plugin', 'pluginId': spec.plugin, 'models': [],
                    'name': spec.title, 'localCapability': 'speech-irodori',
                    'generationCapabilities': ['speech'], 'generationModels': [spec.model],
                })
                self.assertTrue(c.saveMultimodalSettings(json.dumps({'speech': local})))

                def assert_local():
                    result = c._umeko_control.execute({'operation': 'generation.get', 'arguments': {}})
                    self.assertTrue(result['ok'], result)
                    self.assertEqual(result['config']['speech']['providerId'], local['providerId'])
                    self.assertEqual(result['toolSelections']['speech'], {'provider': spec.title, 'model': spec.model})

                with self.assertRaisesRegex(ValueError, 'Haidass'):
                    iro.configure_dict({'activate': True})
                with self.assertRaisesRegex(ValueError, 'Haidass'):
                    c.localCapabilities.enqueue('installProvider', IRODORI_CAPABILITY)
                with self.assertRaisesRegex(ValueError, 'Haidass'):
                    c.saveMultimodalSettings(json.dumps({'speech': {
                        'providerId': iro.account()['id'], 'model': IRODORI_DEFAULT_MODEL,
                    }}), background=True)
                assert_local()
                iro.configure_dict({'deployMode': 'url', 'serverUrl': 'http://127.0.0.1:7865'})
                self.assertTrue(iro.is_ready())
                self.assertTrue(iro.setDefaultVoice('custom_v'))
                assert_local()
                iro.configure_dict({'serverUrl': ' '})
                self.assertFalse(iro.is_ready())
                self.assertFalse(iro.account()['irodori']['serverUrlExplicit'])
                iro.configure_dict({'activate': True, 'serverUrl': 'http://127.0.0.1:7865'})
                self.assertTrue(generation_config(c.store.data)['speech']['irodori'])
                iro.configure_dict({'activate': False, 'toolEnabled': False})
                self.assertFalse(c.store.data['multimodal']['speech']['toolEnabled'])
                iro.configure_dict({'activate': True, 'deployMode': 'managed', 'modelDir': str(self._populate_fake_model_dir()),
                                    'language': 'ja', 'steps': 8, 'expressivePromptEnabled': True,
                                    'expressivePromptExtra': 'soft', 'format': 'opus', 'speed': 1.5})
                self.assertTrue(iro.state['active'])
                changes = []
                iro.changed.connect(lambda: changes.append(iro.state['active']))
                manager = c.localCapabilities
                helper = self._make_fake_serve_script()
                popen = subprocess.Popen

                def start_fixture(cmd, **kwargs):
                    return popen([sys.executable, str(helper), *cmd[1:]], **kwargs)

                with patch('app.irodori_tts.subprocess.Popen', side_effect=start_fixture):
                    iro.server.ensure_started(iro._iro_cfg(), iro._speech_cfg(), timeout=10)
                self.assertTrue(iro.server.running)
                manager._rows = manager._irodori_runtime_rows()
                provider_states = []
                manager.changed.connect(lambda: provider_states.extend(
                    row['state'] for row in manager.providerRows if row['id'] == IRODORI_CAPABILITY))
                self.assertTrue(c.saveMultimodalSettings(json.dumps({'speech': local})))
                self.assertFalse(iro.server.running)
                self.assertIn('installed', provider_states)
                self.assertIn(False, changes)
                self.assertFalse(iro.state['active'])
                assert_local()
                saved = Store(profile).data
                self.assertEqual(saved['multimodal']['speech']['format'], 'wav')
                self.assertEqual(saved['multimodal']['speech']['voice'], '')
                self.assertEqual(selection(saved, 'speech')[0]['id'], local['providerId'])
                self.assertEqual(generation_config(saved)['speech']['provider'], spec.title)
                for api, plugin, model, voice in [('plugin', QWEN_TTS, QWEN_BASE, 'vivian'),
                                                   ('speech', '', 'gpt-4o-mini-tts', 'alloy')]:
                    c.store.data['providers'].append({
                        'id': api, 'api': api, 'pluginId': plugin, 'models': [], 'name': api,
                        'localCapability': 'speech-qwen3' if plugin else '',
                        'generationCapabilities': ['speech'], 'generationModels': [model],
                        'speechVoices': {model: [{'id': voice, 'name': voice}]},
                        'key': 'fixture', 'baseUrl': 'https://example.org/v1',
                    })
                    iro.configure_dict({'activate': True, 'toolEnabled': False})
                    self.assertTrue(c.saveMultimodalSettings(json.dumps({'speech': {'providerId': api, 'model': model}})))
                    speech = c.store.data['multimodal']['speech']
                    self.assertFalse(speech['toolEnabled'])
                    self.assertEqual(speech['voice'], voice)
                    if plugin == QWEN_TTS:
                        self.assertEqual((speech['format'], speech['speed']), ('wav', 1.0))
            finally:
                c.close()

    @contextmanager
    def _legacy_controller(self, url='http://127.0.0.1:7865/'):
        profile = Path(tempfile.mkdtemp(dir=self.dir))
        store = Store(profile)
        store.data['providers'].append({
            'id': 'local-irodori-tts', 'name': 'Irodori-TTS', 'api': 'speech', 'models': [],
            'localCapability': IRODORI_CAPABILITY, 'generationCapabilities': ['speech'],
            'generationModels': [IRODORI_DEFAULT_MODEL],
            'irodori': {'deployMode': 'url', 'serverUrl': url},
        })
        store.data['multimodal']['speech'].update(providerId='local-irodori-tts', model=IRODORI_DEFAULT_MODEL, toolEnabled=True)
        store.save()
        with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(profile)}), patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
            c = Controller(ROOT)
            try:
                yield c
            finally:
                c.close()

    def test_legacy_default_url_never_connects(self):
        for url in ('http://127.0.0.1:7865/', 'HTTP://127.0.0.1:7865', 'Http://127.0.0.1:7865/'):
            with self.subTest(url=url), self._legacy_controller(url) as c:
                with patch('socket.socket.connect', side_effect=AssertionError('unexpected connection')) as connect:
                    self.assertIsNotNone(c.irodoriTts.account())
                    self.assertFalse(c.irodoriTts.is_ready())
                    self.assertIsNone(generation_config(c.store.data)['speech'])
                    with self.assertRaisesRegex(ValueError, '请先填写'):
                        c.irodoriTts.run_test({'checkOnly': True})
                    connect.assert_not_called()

    def test_legacy_pet_requires_ready_service(self):
        with self._legacy_controller() as c:
            pet = c.desktopPlugins.pet.status()['umekoSpeech']
            self.assertFalse(pet['ready'])
            self.assertFalse(pet['irodori'])

    def test_unready_default_voice_stays_provider_local(self):
        with self._legacy_controller() as c:
            previous = c.store.data['multimodal']['speech']['voice']
            added = c.irodoriTts.add_voice_dict({'mode': 'voice_caption', 'name': '旁白',
                                                'voiceCaption': '清晰女声', 'setDefault': True})
            self.assertEqual(c.irodoriTts.account()['irodori']['voice'], added['voice']['id'])
            self.assertEqual(c.store.data['multimodal']['speech']['voice'], previous)
            self.assertIsNone(generation_config(c.store.data)['speech'])

    def test_legacy_draft_requires_explicit_enable(self):
        url = {'deployMode': 'url', 'serverUrl': 'http://127.0.0.1:9012'}
        for draft in ({}, {'activate': False}, {'toolEnabled': True},
                      {'activate': False, 'toolEnabled': True}, {'activate': True}):
            with self.subTest(draft=draft), self._legacy_controller() as c:
                iro = c.irodoriTts
                self.assertTrue(c.store.data['multimodal']['speech']['toolEnabled'])
                self.assertFalse(iro.is_ready())
                iro.configure_dict({**url, **draft})
                self.assertTrue(iro.is_ready())
                activated = draft.get('activate') is True
                self.assertIs(c.store.data['multimodal']['speech']['toolEnabled'], activated)
                self.assertIs(iro.state['active'], activated)
                result = c._umeko_control.execute({'operation': 'generation.get', 'arguments': {}})
                selection = result['toolSelections']['speech']
                if activated:
                    self.assertEqual(selection['provider'], 'Irodori-TTS')
                else:
                    self.assertIsNone(selection)
                    iro.configure_dict({'toolEnabled': True} if draft else {'activate': True})
                iro.configure_dict({'speed': 1.1})
                self.assertTrue(iro.state['active'])
                self.assertIsNotNone(generation_config(c.store.data)['speech'])

    def test_m1_expressive_prompt_mode_off_vs_on_and_i1_managed_readiness(self):
        provider_url = {
            'id': 'local-irodori-tts', 'name': 'Irodori-TTS', 'api': 'speech',
            'presetId': IRODORI_TTS, 'pluginId': IRODORI_TTS, 'localCapability': IRODORI_CAPABILITY,
            'generationCapabilities': ['speech'], 'generationModels': [IRODORI_DEFAULT_MODEL],
            'irodori': {'deployMode': 'url', 'serverUrl': 'http://127.0.0.1:7865', 'serverUrlExplicit': True},
        }
        # Default OFF: ZERO expressive prompt instructions injected!
        data_off = {
            'ui': {'language': 'zh'},
            'providers': [provider_url],
            'multimodal': normalize({'speech': {
                'providerId': provider_url['id'], 'model': IRODORI_DEFAULT_MODEL, 'toolEnabled': True,
                'language': 'zh', 'expressivePromptEnabled': False, 'expressivePromptExtra': 'ignored while off',
            }}),
        }
        cfg_off = generation_config(data_off)['speech']
        self.assertIsNotNone(cfg_off)
        self.assertFalse(cfg_off['expressivePromptEnabled'])
        self.assertNotIn('promptInstructions', cfg_off)

        # Enabled ON: injects exact verified irodori-rs tags (M1) + extra
        data_on = {
            'ui': {'language': 'zh'},
            'providers': [provider_url],
            'multimodal': normalize({'speech': {
                'providerId': provider_url['id'], 'model': IRODORI_DEFAULT_MODEL, 'toolEnabled': True,
                'language': 'zh', 'expressivePromptEnabled': True, 'expressivePromptExtra': '保持克制播音腔',
            }}),
        }
        cfg_on = generation_config(data_on)['speech']
        self.assertTrue(cfg_on['expressivePromptEnabled'])
        guide = cfg_on['promptInstructions']
        for tag in ('<whisper>', '<soft>', '<emphasis>', '<fast>', '<slow>',
                    '[giggle]', '[soft breathy giggle]', '[happy]', '[soft, gentle]', '[determined, dramatic]'):
            self.assertIn(tag, guide)
        for unverified in ('<forceful>', '[笑い]', '[ため息]'):
            self.assertNotIn(unverified, guide)
        self.assertIn('instructions', guide)
        self.assertIn('保持克制播音腔', guide)

        guide_en = build_expressive_prompt_guide('en', 'Keep it concise.')
        for tag in ('<whisper>', '<soft>', '<emphasis>', '<fast>', '<slow>', '[giggle]', '[soft, gentle]'):
            self.assertIn(tag, guide_en)
        self.assertIn('Keep it concise.', guide_en)

        # I1: Managed Irodori with unconfigured/missing assets MUST NOT expose voice_gen
        provider_unready = {
            **provider_url,
            'irodori': {'deployMode': 'managed', 'binaryPath': '', 'modelDir': ''},
        }
        data_unready = {
            'ui': {'language': 'zh'},
            'providers': [provider_unready],
            'multimodal': normalize({'speech': {
                'providerId': provider_unready['id'], 'model': IRODORI_DEFAULT_MODEL, 'toolEnabled': True,
            }}),
        }
        with self.assertRaises(ValueError):
            selection(data_unready, 'speech')
        self.assertIsNone(generation_config(data_unready)['speech'])

    def test_i2_i8_custom_voices_magic_validation_preloaded_skip_and_narrow_retry(self):
        srv = _MockIrodoriServer()
        self.addCleanup(srv.close)
        store = IrodoriVoiceStore(self.dir / 'profile-v')
        client = IrodoriTtsClient()

        # 1. Zero-audio voice_caption preset
        v_cap = store.add_from_caption('夜间旁白', '沉稳低沉的年轻男声', style_caption='语速舒缓', language='zh')
        self.assertEqual(v_cap['mode'], 'voice_caption')
        client.synthesize(srv.url, '晚安', lang='zh', voice_entry=v_cap)
        req_cap = [r for r in srv.requests if r['path'] == '/api/synth'][-1]['json']
        self.assertEqual(req_cap['preset_id'], 'none')
        self.assertEqual(req_cap['voice_caption'], '沉稳低沉的年轻男声')
        self.assertEqual(req_cap['style_caption'], '语速舒缓')

        # 2. I8: Bogus renamed .irospk without IROSPK01 magic header MUST be rejected!
        bogus_spk = self.dir / 'fake.irospk'
        bogus_spk.write_bytes(b'NOT_AN_IROSPK_FILE_PADDING_BYTES_123456')
        with self.assertRaisesRegex(ValueError, 'IROSPK01'):
            store.add_from_irospk('假包', bogus_spk)

        # Valid .irospk import
        spk_src = self.dir / 'hero.irospk'
        spk_src.write_bytes(_make_irospk_bytes(128))
        v_spk = store.add_from_irospk('主角音色', spk_src, language='ja')
        self.assertEqual(v_spk['mode'], 'irospk')

        # I2: Preloaded managed preset skips /api/upload-ref completely!
        client.synthesize(srv.url, 'プリロードテスト', lang='ja', voice_entry=v_spk, preloaded_preset_ids={v_spk['id']})
        self.assertEqual(len([r for r in srv.requests if r['path'] == '/api/upload-ref']), 0)
        self.assertEqual([r for r in srv.requests if r['path'] == '/api/synth'][-1]['json']['preset_id'], v_spk['id'])

        # URL mode uploads once and caches
        client.synthesize(srv.url, 'こんにちは', lang='ja', voice_entry=v_spk)
        upload_reqs = [r for r in srv.requests if r['path'] == '/api/upload-ref']
        self.assertEqual(len(upload_reqs), 1)
        client.synthesize(srv.url, 'もう一度', lang='ja', voice_entry=v_spk)
        self.assertEqual(len([r for r in srv.requests if r['path'] == '/api/upload-ref']), 1)

        # I2: Non-preset-missing HTTP 400 must NOT re-upload!
        srv.fail_non_preset_400 = True
        with self.assertRaises(ValueError):
            client.synthesize(srv.url, 'bad request', lang='ja', voice_entry=v_spk)
        self.assertEqual(len([r for r in srv.requests if r['path'] == '/api/upload-ref']), 1)
        srv.fail_non_preset_400 = False

        # Server forgets preset after restart (HTTP 400 + 未找到角色音色预设) -> re-uploads once and succeeds
        srv.fail_first_preset.add(upload_reqs[0]['id'])
        client.synthesize(srv.url, '再接続', lang='ja', voice_entry=v_spk)
        self.assertEqual(len([r for r in srv.requests if r['path'] == '/api/upload-ref']), 2)

        # 3. Reference WAV with local binary + codec runs cancellable pack-speaker with CREATE_NO_WINDOW
        wav_src = self.dir / 'ref_5s.wav'
        wav_src.write_bytes(_make_wav_bytes(5.0, 48000))
        fake_bin = self.dir / ('iro.exe' if os.name == 'nt' else 'iro')
        fake_codec = self.dir / 'weights.pth'
        fake_bin.write_bytes(b'bin')
        fake_codec.write_bytes(b'codec')
        pack_cmds = []

        def fake_pack(cmd, out_path, **kwargs):
            pack_cmds.append(cmd)
            out_path.write_bytes(_make_irospk_bytes(64))

        with patch('app.irodori_tts._run_cancellable_pack_speaker', side_effect=fake_pack):
            v_packed = store.add_from_wav('打包音色', wav_src, language='zh',
                                          binary_path=str(fake_bin), codec_path=str(fake_codec))
        self.assertEqual(v_packed['mode'], 'irospk')
        self.assertTrue(v_packed['packedFromWav'])
        self.assertEqual(pack_cmds[0][1], 'pack-speaker')

    def test_b7_i8_m4_non_irodori_protection_atomic_validation_and_tool_enabled_preservation(self):
        with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(self.dir / 'b7-prof')}), \
                patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
            c = Controller(ROOT)
            try:
                # Active OpenAI speech provider already configured
                c.store.data['providers'].append({
                    'id': 'oa-speech', 'name': 'OpenAI Speech', 'api': 'speech',
                    'baseUrl': 'https://api.openai.com/v1', 'key': 'sk-test',
                    'generationCapabilities': ['speech'], 'generationModels': ['gpt-4o-mini-tts'],
                })
                c.store.data['multimodal']['speech'].update(
                    providerId='oa-speech', model='gpt-4o-mini-tts', voice='alloy', format='mp3', speed=1.2, toolEnabled=True,
                )
                c.store.save()

                # B7: Configuring Irodori without activate=True MUST NOT touch active OpenAI speech settings!
                c.irodoriTts.configure_dict({
                    'activate': False, 'deployMode': 'url', 'serverUrl': 'http://127.0.0.1:7865',
                    'model': 'irodori-v5-zh-mf', 'voice': 'custom_v', 'format': 'wav', 'speed': 0.9,
                })
                speech = c.store.data['multimodal']['speech']
                self.assertEqual(speech['providerId'], 'oa-speech')
                self.assertEqual(speech['model'], 'gpt-4o-mini-tts')
                self.assertEqual(speech['voice'], 'alloy')
                self.assertEqual(speech['format'], 'mp3')
                self.assertAlmostEqual(speech['speed'], 1.2)

                # I8: Invalid expressivePromptExtra must leave providers & multimodal 100% unchanged!
                before_providers = json.dumps(c.store.data['providers'], sort_keys=True)
                before_multimodal = json.dumps(c.store.data['multimodal'], sort_keys=True)
                with self.assertRaises(ValueError):
                    c.irodoriTts.configure_dict({
                        'activate': True, 'expressivePromptExtra': 'bad\x00control',
                    })
                self.assertEqual(json.dumps(c.store.data['providers'], sort_keys=True), before_providers)
                self.assertEqual(json.dumps(c.store.data['multimodal'], sort_keys=True), before_multimodal)

                # M4: Editing language/steps while Irodori is selected with toolEnabled=False preserves toolEnabled=False!
                c.irodoriTts.configure_dict({'activate': True, 'toolEnabled': False})
                self.assertFalse(c.store.data['multimodal']['speech']['toolEnabled'])
                c.irodoriTts.configure_dict({'language': 'ja', 'steps': 8})
                self.assertEqual(c.store.data['multimodal']['speech']['language'], 'ja')
                self.assertFalse(c.store.data['multimodal']['speech']['toolEnabled'])
            finally:
                c.close()

    def test_b4_b6_live_busy_session_configure_addvoice_test_off_main_thread_and_m3_pruning(self):
        srv = _MockIrodoriServer()
        self.addCleanup(srv.close)
        main_tid = threading.get_ident()
        worker_tids: list[int] = []
        changed_tids: list[int] = []

        with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(self.dir / 'live-prof')}), \
                patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
            c = Controller(ROOT)
            try:
                c.irodoriTts.changed.connect(lambda: changed_tids.append(threading.get_ident()))
                orig_exec = c.irodoriTts._execute_test_snapshot

                def spy_exec(snap):
                    worker_tids.append(threading.get_ident())
                    return orig_exec(snap)

                c.irodoriTts._execute_test_snapshot = spy_exec
                restart_mock = Mock()
                c._restart_pi = restart_mock
                busy_flag = {'busy': True}
                c._models_busy = lambda *_a, **_kw: busy_flag['busy']
                ctrl = c._umeko_control

                # B6: During a LIVE BUSY session, configure -> addVoice -> test all succeed in one turn!
                r_cfg = ctrl.execute({'operation': 'irodoriTts.configure', 'arguments': {'config': {
                    'activate': True, 'deployMode': 'url', 'serverUrl': srv.url, 'language': 'zh',
                }}})
                self.assertTrue(r_cfg['ok'] and r_cfg['status'] == 'applied', r_cfg)
                # Pi must NOT be restarted mid-turn!
                restart_mock.assert_not_called()

                r_voice = ctrl.execute({'operation': 'irodoriTts.addVoice', 'arguments': {'config': {
                    'mode': 'voice_caption', 'name': '直播旁白', 'voiceCaption': '清晰女声', 'setDefault': True,
                }}})
                self.assertTrue(r_voice['ok'] and r_voice['status'] == 'applied', r_voice)

                # B4: irodoriTts.test returns immediately with status='accepted' + jobId and runs off main thread!
                r_test = ctrl.execute({'operation': 'irodoriTts.test', 'arguments': {'config': {'text': '活跃回合测试'}}})
                self.assertTrue(r_test['ok'] and r_test['status'] == 'accepted' and r_test.get('jobId'), r_test)
                job = _wait_job(ctrl, r_test['jobId'])
                self.assertEqual(job['status'], 'done', job)
                self.assertTrue(job['result']['ok'] and Path(job['result']['path']).is_file())

                # Verify test ran off main thread AND every changed signal fired on main thread!
                self.assertTrue(worker_tids and all(tid != main_tid for tid in worker_tids), worker_tids)
                self.assertTrue(changed_tids and all(tid == main_tid for tid in changed_tids), changed_tids)

                # I2: Server preset with is_custom=True (`custom_99`) was filtered out from _combined_voices
                voice_ids = [v['id'] for v in c.irodoriTts.voices]
                self.assertNotIn('custom_99', voice_ids)
                self.assertIn('default_ref', voice_ids)

                # M3: Pruning keeps at most 5 preview WAVs
                for i in range(6):
                    rj = ctrl.execute({'operation': 'irodoriTts.test', 'arguments': {'config': {'text': f'测试 {i}'}}})
                    self.assertEqual(_wait_job(ctrl, rj['jobId'])['status'], 'done')
                previews_dir = c.irodoriTts.voice_store().directory / 'previews'
                self.assertLessEqual(len(list(previews_dir.glob('test-*.wav'))), 5)

                # Once turn becomes idle, deferred _restart_pi fires cleanly!
                busy_flag['busy'] = False
                c.irodoriTts._flush_deferred_pi_restart()
                restart_mock.assert_called_once()
            finally:
                c.close()

    def test_b5_cowork_briefing_narration_and_i9_format_validation_and_i4_uninstall(self):
        srv = _MockIrodoriServer()
        self.addCleanup(srv.close)
        with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(self.dir / 'b5-prof')}), \
                patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
            c = Controller(ROOT)
            try:
                c.irodoriTts.configure_dict({'activate': True, 'deployMode': 'url', 'serverUrl': srv.url, 'language': 'zh'})
                added = c.irodoriTts.add_voice_dict({
                    'mode': 'voice_caption', 'name': '早报主播', 'voiceCaption': '清晰播音腔', 'setDefault': True,
                })
                # I9: Unsupported format ('aac' / 'flac') fails cleanly before calling Irodori backend!
                with self.assertRaisesRegex(ValueError, '不支持此音频格式'):
                    run_generation(c.gateway, {'kind': 'speech', 'text': '测试', 'format': 'aac'})

                # B5: narrators() includes Irodori voice, and Cowork._start_briefing_video synthesize()
                # routes through IrodoriTtsService instead of crashing in providerPlugins.generate!
                n_list = narrators(c.store.data)
                iro_narrator = next((row for row in n_list if row['capability'] == IRODORI_CAPABILITY), None)
                self.assertIsNotNone(iro_narrator)
                self.assertEqual(iro_narrator['id'], added['voice']['id'])

                synthesized_bytes = []

                def fake_render_video(_script, _dest, _ws, synth_fn, _cancelled, **_kw):
                    synthesized_bytes.append(synth_fn('今日早报开场', seed=42))
                    return {'video': 'ok'}

                fake_task = Mock(
                    language='zh', script=self.dir / 's.json', destination=self.dir / 'out.mp4',
                    workspace=self.dir, max_seconds=60, voice=iro_narrator['key'],
                )
                run_ctx = {'task': fake_task, 'voice': iro_narrator, 'cancelled': threading.Event(), 'preparing': False}
                orig_job = c._job
                c._job = lambda _name, fn: fn()
                try:
                    with patch('app.cowork_study.render_video', side_effect=fake_render_video):
                        c.cowork._study._start_briefing_video('vid-iro-1', run_ctx)
                finally:
                    c._job = orig_job
                self.assertTrue(synthesized_bytes and synthesized_bytes[0].startswith(b'RIFF'))
                last_req = [r for r in srv.requests if r['path'] == '/api/synth'][-1]['json']
                self.assertEqual(last_req.get('seed'), 42)
                self.assertEqual(last_req.get('lang'), 'zh')

                # I4: uninstall('speech-irodori') calls _restart_pi and refreshes LocalCapabilities rows!
                restart_mock = Mock()
                c._restart_pi = restart_mock
                c._models_busy = lambda *_a, **_kw: False
                refresh_mock = Mock()
                c.localCapabilities.refresh_irodori_rows = refresh_mock
                c.localCapabilities._deployment.uninstall(IRODORI_CAPABILITY)
                restart_mock.assert_called_once()
                self.assertGreaterEqual(refresh_mock.call_count, 1)
            finally:
                c.close()

    def test_irodori_clone_worker_lifecycle(self):
        wav = self.dir / 'sample.wav'
        wav.write_bytes(_make_wav_bytes())
        with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(self.dir / 'clone')}), \
                patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
            c = Controller(ROOT)
            self.addCleanup(c.close)
            vc = c.voiceCloning
            exited = QSignalSpy(vc._workerExited)
            previous_count = 0

            def generate():
                vc.begin(IRODORI_CAPABILITY)
                vc.importFile(QUrl.fromLocalFile(str(wav)).toString())
                vc.generate('测试音色', 'zh', '', True)

            def wait_exit():
                nonlocal previous_count
                end = time.monotonic() + 3
                while vc.state['busy'] and time.monotonic() < end:
                    APP.processEvents()
                    time.sleep(0.01)
                self.assertFalse(vc.state['busy'], vc.state)
                self.assertFalse(vc.occupies(IRODORI_CAPABILITY))
                self.assertEqual(exited.count() - previous_count, 1)
                previous_count = exited.count()

            generate()
            wait_exit()
            self.assertTrue(vc.state['preview'])
            self.assertTrue(vc.save(), vc.state)

            with patch.object(c.irodoriTts, '_discovered', return_value={'binary': 'iro', 'codec': 'codec'}), \
                    patch('app.irodori_tts._run_cancellable_pack_speaker', side_effect=ValueError('pack failed')):
                generate()
                wait_exit()
                self.assertEqual(vc.state['error'], 'pack failed')

            def pack(*args, cancelled, **kwargs):
                cancelled.wait(3)

            with patch.object(c.irodoriTts, '_discovered', return_value={'binary': 'iro', 'codec': 'codec'}), \
                    patch('app.irodori_tts._run_cancellable_pack_speaker', side_effect=pack):
                generate()
                self.assertTrue(vc.occupies(IRODORI_CAPABILITY))
                vc.cancel()
                wait_exit()
                self.assertFalse(vc.state['preview'])

            with patch('threading.Thread.start', side_effect=RuntimeError('start failed')):
                generate()
            wait_exit()
            self.assertEqual(vc.state['error'], 'start failed')

    def test_i3_m5_voice_cloning_preserves_source_and_48k_sample_rate(self):
        wav_48k = self.dir / 'ref_48k.wav'
        wav_48k.write_bytes(_make_wav_bytes(4.0, 48000))
        with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(self.dir / 'clone-prof')}), \
                patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
            c = Controller(ROOT)
            try:
                vc = c.voiceCloning
                vc.begin(IRODORI_CAPABILITY)
                self.assertEqual(vc.state['limit'], 30)
                # M5: Importing a 48 kHz WAV for Irodori preserves 48 kHz natively!
                vc.importFile(QUrl.fromLocalFile(str(wav_48k)).toString())
                src_path = Path(QUrl(vc.state['source']).toLocalFile())
                self.assertTrue(src_path.is_file())
                with wave.open(str(src_path), 'rb') as wf:
                    self.assertEqual(wf.getframerate(), 48000)
                # I3: discardPreview() when packed=False MUST NOT delete wav_src!
                vc._draft = {'irodori': True, 'packed': False, 'pack': src_path, 'wav_src': src_path}
                vc.discardPreview()
                self.assertTrue(src_path.is_file())
            finally:
                c.close()

    def test_legacy_compat_and_gpt_sovits_startup_auto_download_disabled(self):
        self.assertNotIn('speech-output', STARTUP_SPEECH)
        self.assertIn('speech-input', STARTUP_SPEECH)
        self.assertIn(IRODORI_CAPABILITY, PROVIDERS)

        with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(self.dir / 'startup-prof')}), \
                patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
            c = Controller(ROOT)
            try:
                c.localCapabilities.start_automatic_assets()
                self.assertNotIn('speech-output', c.localCapabilities._startup_speech)
            finally:
                c.close()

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

    def test_end_to_end_agent_umeko_desktop_configure_persist_reload_and_synthesize(self):
        srv = _MockIrodoriServer()
        self.addCleanup(srv.close)
        profile_dir = self.dir / 'agent-profile'
        spk_file = self.dir / 'agent_voice.irospk'
        spk_file.write_bytes(_make_irospk_bytes(64))
        wav_file = self.dir / 'agent_ref.wav'
        wav_file.write_bytes(_make_wav_bytes(4.5, 24000))

        with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(profile_dir)}), \
                patch('app.provider_plugins.BundledProviders.sync', return_value=[]):
            c = Controller(ROOT)
            try:
                ctrl = c._umeko_control
                st0 = ctrl.execute({'operation': 'irodoriTts.status', 'arguments': {}})
                self.assertTrue(st0['ok'])
                self.assertFalse(st0['irodori']['active'])

                cfg_res = ctrl.execute({'operation': 'irodoriTts.configure', 'arguments': {'config': {
                    'activate': True, 'deployMode': 'url', 'serverUrl': srv.url,
                    'language': 'zh', 'model': 'irodori-v5-zh-mf', 'steps': 6,
                    'decoder': 'fast-24k', 'expressivePromptEnabled': True, 'expressivePromptExtra': '轻柔自然',
                }}})
                self.assertTrue(cfg_res['ok'] and cfg_res['irodori']['active'], cfg_res)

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

                # Async connectivity check & test synthesis via jobs.get
                chk = ctrl.execute({'operation': 'irodoriTts.test', 'arguments': {'config': {'checkOnly': True}}})
                self.assertTrue(chk['ok'] and chk['status'] == 'accepted', chk)
                chk_job = _wait_job(ctrl, chk['jobId'])
                self.assertEqual(chk_job['status'], 'done', chk_job)
                self.assertTrue(chk_job['result']['healthy'])

                syn = ctrl.execute({'operation': 'irodoriTts.test', 'arguments': {'config': {'text': '你好世界'}}})
                self.assertTrue(syn['ok'] and syn['status'] == 'accepted', syn)
                syn_job = _wait_job(ctrl, syn['jobId'])
                self.assertEqual(syn_job['status'], 'done', syn_job)
                self.assertTrue(Path(syn_job['result']['path']).is_file() and syn_job['result']['durationMs'] > 0)

                # Full synthesis through unified gateway.generate (with per-call lang & instructions)
                gen_out = run_generation(c.gateway, {
                    'kind': 'speech', 'text': '<emphasis>测试语音</emphasis>',
                    'lang': 'ja', 'instructions': '元気に話す', 'format': 'wav',
                })
                raw_audio = base64.b64decode(gen_out['items'][0]['data'])
                self.assertTrue(raw_audio.startswith(b'RIFF'))
                last_synth = [r for r in srv.requests if r['path'] == '/api/synth'][-1]['json']
                self.assertEqual(last_synth['lang'], 'ja')
                self.assertEqual(last_synth['style_caption'], '元気に話す')
                self.assertEqual(last_synth['mf_schedule'], 'gentle')

                # Desktop pet SpeechPlugins also works with Irodori-TTS
                pet_plugins = SpeechPlugins(profile_dir / 'pet-plugins', c)
                wav_pet, ms_pet, _ = pet_plugins.gen_voice(
                    '桌宠问候', {'engine': 'umeko', 'lang': 'zh', 'instruct': '开心'}, threading.Event()
                )
                self.assertTrue(wav_pet.startswith(b'RIFF') and ms_pet > 0)
            finally:
                c.close()

        # Reload fresh Controller from disk -> verify 100% persistence!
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

                del_res = c2._umeko_control.execute({'operation': 'irodoriTts.deleteVoice', 'arguments': {'id': spk_id}})
                self.assertTrue(del_res['ok'], del_res)
                self.assertEqual(c2.store.data['multimodal']['speech']['voice'], '')
            finally:
                c2.close()


if __name__ == '__main__':
    unittest.main()
