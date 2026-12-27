"""Desktop pet speech engines. Only the settings UI may install executable ZIPs."""
import base64
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import wave
import zipfile
from pathlib import Path

from umeko_provider_sdk import request_scope

from .pet_voice import _build_envelope
from .local_generation_assets import TTS
from .multimodal_settings import IRODORI_CAPABILITY, IRODORI_SERVICE, QWEN_TTS, is_irodori_provider

LOCAL_SPEECH = {('speech-irodori', 'haidass-irodori-tts'), ('speech-output', TTS), ('speech-qwen3', QWEN_TTS), (IRODORI_CAPABILITY, IRODORI_SERVICE)}
QWEN_SAMPLES = {
    'chinese': '你好，今天过得怎么样？', 'english': 'Hi, how is your day going?',
    'japanese': 'こんにちは、今日はどうだった？', 'korean': '안녕하세요, 오늘 하루 어땠어요?',
    'german': 'Hallo, wie war dein Tag?', 'french': 'Bonjour, comment se passe ta journée ?',
    'russian': 'Привет, как прошёл твой день?', 'portuguese': 'Olá, como foi o seu dia?',
    'spanish': 'Hola, ¿qué tal tu día?', 'italian': 'Ciao, come è andata la giornata?',
}
BUILTINS = {'bibibobo': '叽叽喳喳', 'umeko': 'Umeko 语音合成'}


def inspect_zip(path):
    if path.stat().st_size > 1024**2:
        raise ValueError('语音插件 ZIP 不能超过 1 MB')
    try:
        with zipfile.ZipFile(path) as z:
            if sorted(z.namelist()) != ['manifest.json', 'voice.py'] or any(
                    item.file_size > 512 * 1024 or item.flag_bits & 1 for item in z.infolist()):
                raise ValueError('请将 manifest.json 和 voice.py 放在 ZIP 根目录，每个文件不超过 512 KB')
            data = json.loads(z.read('manifest.json'))
            code = z.read('voice.py')
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError('无法读取语音插件 ZIP 或说明文件') from exc
    if (not isinstance(data, dict) or data.get('apiVersion') != 1
            or not isinstance(data.get('id'), str) or not re.fullmatch('[a-z][a-z0-9-]{0,47}', data['id'])
            or data['id'] in BUILTINS or not isinstance(data.get('name'), str)
            or not 1 <= len(data['name'].strip()) <= 40 or not code):
        raise ValueError('插件标识、名称或接口版本无效')
    return data, code


def is_speech_provider(provider):
    if not isinstance(provider, dict):
        return False
    if provider.get('api') == 'speech':
        return True
    if provider.get('api') != 'plugin':
        return False
    return ('speech' in (provider.get('generationCapabilities') or [])
            or (provider.get('localCapability'), provider.get('pluginId')) in LOCAL_SPEECH)


def _sniff_audio_ext(data: bytes, hint: str = '') -> str:
    if data[:4] == b'RIFF' and data[8:12] == b'WAVE':
        return 'wav'
    if data[:4] == b'OggS':
        return 'ogg'
    if data[:4] == b'fLaC':
        return 'flac'
    if data[:3] == b'ID3' or (len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        return 'mp3'
    if hint in ('mp3', 'opus', 'aac', 'flac', 'wav', 'ogg', 'm4a'):
        return hint
    return ''


def audio_info(wav, ext=''):
    if not isinstance(wav, bytes) or not wav or len(wav) > 16 * 1024**2:
        raise ValueError('返回的音频数据无效或超过 16 MB')
    detected = _sniff_audio_ext(wav, ext)
    if detected == 'wav':
        try:
            with wave.open(io.BytesIO(wav)) as f:
                rate, channels, frames = f.getframerate(), f.getnchannels(), f.getnframes()
                if f.getsampwidth() != 2 or channels not in (1, 2) or not 8000 <= rate <= 96000 or not 0 < frames <= rate * 120:
                    raise ValueError('请返回不超过 120 秒的 PCM 16 位单声道或双声道 WAV')
                pcm = f.readframes(frames)
                if len(pcm) != frames * channels * 2:
                    raise ValueError('WAV 数据不完整')
        except (wave.Error, EOFError) as exc:
            raise ValueError('无法读取插件返回的 WAV 音频') from exc
        return wav, round(frames * 1000 / rate), _build_envelope(pcm, rate, channels, 0, 2)
    if detected in ('ogg', 'mp3', 'opus', 'aac', 'flac', 'm4a'):
        # Compressed audio (e.g. Ogg Opus decoded natively by Rust, or MP3/AAC played via Qt FFmpeg fallback).
        # Provide a safe fallback duration estimate when container duration isn't pre-parsed.
        est_ms = max(800, min(120_000, round(len(wav) * 8 / 64)))
        return wav, est_ms, []
    raise ValueError('无法读取供应商返回的音频数据')


def run_plugin(code, content, options, cancelled):
    with tempfile.TemporaryDirectory(prefix='umeko-pet-voice-') as name:
        folder = Path(name)
        (folder / 'voice.py').write_bytes(code)
        (folder / 'request.json').write_text(json.dumps(dict(content=content, options=options)), encoding='utf-8')
        args = ['--umeko-pet-voice'] if getattr(sys, 'frozen', False) else ['-I', str(Path(__file__).with_name('pet_voice_worker.py'))]
        env = {k: v for k, v in os.environ.items() if k.upper() in
               ('PATH', 'SYSTEMROOT', 'HOME', 'TEMP', 'TMP', 'TMPDIR', 'LANG', 'USERPROFILE', 'WINDIR')}
        with subprocess.Popen([sys.executable, *args, name], cwd=name, env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as child:
            for _ in range(300):
                if cancelled.is_set():
                    break
                try:
                    result = child.wait(timeout=.1)
                except subprocess.TimeoutExpired:
                    continue
                if result:
                    error = folder / 'error.txt'
                    raise ValueError(error.read_text(encoding='utf8')[:300] if error.exists() else '语音插件运行失败')
                output = folder / 'output.wav'
                if output.stat().st_size > 16 * 1024**2:
                    raise ValueError('语音插件返回的音频过大')
                return output.read_bytes()
            child.kill()
            child.wait()
            raise ValueError('语音插件已取消或运行超时')


class SpeechPlugins:
    def __init__(self, directory, backend):
        self.b = backend
        self.directory = directory
        self.names = dict(BUILTINS)
        for path in directory.glob('*.zip'):
            try:
                meta, _ = inspect_zip(path)
                if meta['id'] == path.stem:
                    self.names[path.stem] = meta['name']
            except (OSError, ValueError):
                continue

    def install(self, path):
        self.directory.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.directory) as staging:
            package = Path(staging) / 'package.zip'
            with path.open('rb') as source:
                package.write_bytes(source.read(1024**2 + 1))
            meta, _ = inspect_zip(package)
            key = meta['id']
            if key in self.names:
                raise ValueError('已安装同名插件，请先移除旧版')
            package.replace(self.directory / (key + '.zip'))
            self.names[key] = meta['name']
            return key

    def remove(self, key):
        if key not in self.names or key in BUILTINS:
            raise ValueError('只能移除已导入的插件')
        (self.directory / (key + '.zip')).unlink(missing_ok=True)
        del self.names[key]

    def gen_voice(self, content, options, cancelled):
        engine = options['engine']
        if engine == 'umeko':
            data = self.b.store.data
            speech = data['multimodal']['speech']
            identifier = speech.get('providerId') or ''
            provider = next(
                (p for p in data.get('providers', []) if p.get('id') == identifier and is_speech_provider(p)),
                None,
            )
            if not speech.get('toolEnabled') or provider is None:
                raise ValueError('请先在「多模态能力 → 语音生成」中启用语音合成供应商')
            with request_scope(cancelled):
                if provider.get('api') == 'plugin':
                    params = dict(voice=speech.get('voice', ''), speed=speech.get('speed', 1.0), format='wav')
                    if provider.get('pluginId') == QWEN_TTS:
                        for key in ('language', 'instruct'):
                            if options.get(key):
                                params[key] = options[key]
                    items = self.b.providerPlugins.generate(identifier, 'speech', speech['model'], content, params)
                    if not items or not isinstance(items[0], dict):
                        raise ValueError('语音供应商没有返回音频')
                    return audio_info(items[0].get('data'), str(items[0].get('extension') or 'wav'))
                # Irodori-TTS or OpenAI-compatible / third-party HTTP speech API provider via unified generation pipeline.
                from .generation import generate as run_generation
                saved_fmt = str(speech.get('format') or 'mp3').strip() or 'mp3'
                body = {
                    'kind': 'speech',
                    'text': content,
                    'voice': speech.get('voice', ''),
                    'speed': speech.get('speed', 1.0),
                    'format': 'wav',
                }
                if is_irodori_provider(provider):
                    if options.get('lang') in ('zh', 'ja', 'auto'):
                        body['lang'] = options['lang']
                    if options.get('instructions') or options.get('instruct'):
                        body['instructions'] = str(options.get('instructions') or options.get('instruct'))
                try:
                    result = run_generation(self.b.gateway, body)
                except ValueError:
                    if saved_fmt == 'wav' or is_irodori_provider(provider):
                        raise
                    body['format'] = saved_fmt
                    result = run_generation(self.b.gateway, body)
                items = (result or {}).get('items') if isinstance(result, dict) else None
                if not items or not isinstance(items[0], dict) or not items[0].get('data'):
                    raise ValueError('语音供应商没有返回音频')
                raw = base64.b64decode(items[0]['data'])
                return audio_info(raw, str(items[0].get('extension') or body['format']))
        if engine not in self.names or engine in BUILTINS:
            raise ValueError('未知的语音插件')
        _, code = inspect_zip(self.directory / (engine + '.zip'))
        return audio_info(run_plugin(code, content, options, cancelled))
