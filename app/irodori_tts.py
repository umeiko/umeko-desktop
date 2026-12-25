"""Irodori-TTS v5 local speech provider: managed `iro serve` hosting, HTTP client,
custom voice storage (.irospk / .wav / voice_caption), and expressive prosody guidance.
"""
from __future__ import annotations

from contextlib import suppress
import copy
import hashlib
import io
import json
import logging
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import wave

from PySide6.QtCore import QObject, Property, Qt, Signal, Slot, QUrl

from .multimodal_settings import (
    IRODORI_CAPABILITY,
    IRODORI_DECODERS,
    IRODORI_DEFAULT_MODEL,
    IRODORI_FORMATS,
    IRODORI_LANGUAGES,
    IRODORI_MODELS,
    IRODORI_PROVIDER_ID,
    IRODORI_TTS,
    is_irodori_provider,
    normalize as normalize_multimodal,
    validate_expressive_prompt_extra,
)
from .voice_models import voices_dir
from .windows_job import assign_subprocess, run_managed

LOG = logging.getLogger(__name__)

IRODORI_DEPLOY_MODES = ('managed', 'url')
IRODORI_BACKENDS = ('cpu', 'cuda')
DEFAULT_SERVER_URL = 'http://127.0.0.1:7865'
DEFAULT_IDLE_UNLOAD_SECS = 300
MAX_WAV_BYTES = 32 * 1024 * 1024
MAX_IROSPK_BYTES = 16 * 1024 * 1024
MIN_REF_SECONDS = 3.0
MAX_REF_SECONDS = 30.0
STARTUP_TIMEOUT_SECS = 90.0
SYNTH_TIMEOUT_SECS = 120.0
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

IRODORI_DEFAULTS = {
    'deployMode': 'managed',
    'binaryPath': '',
    'modelDir': '',
    'serverUrl': DEFAULT_SERVER_URL,
    'backend': 'cpu',
    'lowRam': True,
    'idleUnloadSecs': DEFAULT_IDLE_UNLOAD_SECS,
}

IRODORI_MODEL_CATALOG = (
    {
        'id': 'irodori-v5-zh-mf',
        'name': 'Irodori-TTS-v5-Small-ZH-MF (ZH · MeanFlow)',
        'nameZh': 'Irodori-TTS-v5-Small-ZH-MF（中文推荐 · MeanFlow）',
        'language': 'zh',
        'flow': 'mf',
        'defaultSteps': 6,
        'mfSchedule': 'linear',
        'tScheduleMode': '',
        'serveModelCpu': 'mf6-vnni',
        'serveModelCuda': 'mf6-g64',
        'desc': 'Chinese MeanFlow 6-step (or 4-step fast) with Fast-Decoder 24k & built-in Rust G2P.',
        'descZh': '中文推荐：6 步 MeanFlow（也支持 4 步极速）+ Fast-Decoder 24k 与内置 Rust 拼音前端。',
    },
    {
        'id': 'irodori-v5-zh-rf',
        'name': 'Irodori-TTS-v5-Small-ZH-RF (ZH · Rectified Flow)',
        'nameZh': 'Irodori-TTS-v5-Small-ZH-RF（中文高保真 · RF）',
        'language': 'zh',
        'flow': 'rf',
        'defaultSteps': 16,
        'mfSchedule': '',
        'tScheduleMode': 'nonuniform16',
        'serveModelCpu': 'rf16-nonuniform-vnni',
        'serveModelCuda': 'rf16-nonuniform-g64',
        'desc': 'Chinese Rectified Flow full-CFG model for multi-emotion studio clarity.',
        'descZh': '中文全 CFG 精修路线，支持多情绪细腻控制与高保真吐字。',
    },
    {
        'id': 'irodori-v5-ja-mf',
        'name': 'Irodori-TTS-v5-Small-MF (JA · MeanFlow)',
        'nameZh': 'Irodori-TTS-v5-Small-MF（日文极速 · MeanFlow）',
        'language': 'ja',
        'flow': 'mf',
        'defaultSteps': 6,
        'mfSchedule': 'gentle',
        'tScheduleMode': '',
        'serveModelCpu': 'mf6-vnni',
        'serveModelCuda': 'mf6-g64',
        'desc': 'Japanese MeanFlow 6–8 step gentle schedule (Aratako/Irodori-TTS-v5-Small-MF).',
        'descZh': '日文推荐：MeanFlow 6–8 步 gentle 调度，实时高保真。',
    },
    {
        'id': 'irodori-v5-ja-rf',
        'name': 'Irodori-TTS-v5-Small (JA · Rectified Flow)',
        'nameZh': 'Irodori-TTS-v5-Small（日文高保真 · RF）',
        'language': 'ja',
        'flow': 'rf',
        'defaultSteps': 16,
        'mfSchedule': '',
        'tScheduleMode': 'nonuniform16',
        'serveModelCpu': 'rf16-nonuniform-vnni',
        'serveModelCuda': 'rf20-nonuniform-g64',
        'desc': 'Japanese full-CFG Rectified Flow model for expressive tags and studio quality.',
        'descZh': '日文全 CFG 精修模型，支持完整情绪与行内语气标签控制。',
    },
)

IRODORI_MODEL_MAP = {entry['id']: entry for entry in IRODORI_MODEL_CATALOG}

IRODORI_PROSODY_TAGS = (
    {'tag': '<whisper>...</whisper>', 'kind': 'scope', 'labelZh': '轻声耳语', 'labelEn': 'Whisper',
     'exampleZh': '<whisper>这件事先别告诉别人哦。</whisper>',
     'exampleEn': '<whisper>Keep this between us.</whisper>'},
    {'tag': '<soft>...</soft>', 'kind': 'scope', 'labelZh': '柔和轻声', 'labelEn': 'Soft / gentle',
     'exampleZh': '<soft>没关系的，我们慢慢来。</soft>',
     'exampleEn': '<soft>It is alright, take your time.</soft>'},
    {'tag': '<emphasis>...</emphasis>', 'kind': 'scope', 'labelZh': '加重强调', 'labelEn': 'Emphasis',
     'exampleZh': '这次我们<emphasis>一定</emphasis>能做成。',
     'exampleEn': 'We will <emphasis>definitely</emphasis> make it work.'},
    {'tag': '<forceful>...</forceful>', 'kind': 'scope', 'labelZh': '有力坚定', 'labelEn': 'Forceful',
     'exampleZh': '<forceful>立刻停下，检查轴承！</forceful>',
     'exampleEn': '<forceful>Stop right there and check the bearing!</forceful>'},
    {'tag': '<fast>...</fast>', 'kind': 'scope', 'labelZh': '加快语速', 'labelEn': 'Fast pace',
     'exampleZh': '<fast>快快快，车马上就要开了！</fast>',
     'exampleEn': '<fast>Hurry, the train is leaving!</fast>'},
    {'tag': '<slow>...</slow>', 'kind': 'scope', 'labelZh': '放慢语速', 'labelEn': 'Slow pace',
     'exampleZh': '<slow>夜深了，一切都安静下来。</slow>',
     'exampleEn': '<slow>Night fell, and everything went quiet.</slow>'},
    {'tag': '[笑い]', 'kind': 'paralinguistic', 'labelZh': '轻笑', 'labelEn': 'Laugh / chuckle',
     'exampleZh': '[笑い] 没想到这么快就跑通了。',
     'exampleEn': '[笑い] That worked faster than expected.'},
    {'tag': '[ため息]', 'kind': 'paralinguistic', 'labelZh': '叹气', 'labelEn': 'Sigh',
     'exampleZh': '[ため息] 今天终于把问题排查完了。',
     'exampleEn': '[ため息] Finally finished tracking down that bug.'},
)


def build_expressive_prompt_guide(language: str = 'zh', extra: str = '') -> str:
    """Return concise Irodori-TTS expressive prosody guidance grounded in irodori-rs text.rs & server.rs."""
    if language == 'en':
        base = (
            'Irodori-TTS Expressive Prosody Mode is enabled. When calling voice_gen:\n'
            '- Scope tags (always close tags cleanly; never nest): '
            '<whisper>...</whisper>, <soft>...</soft>, <emphasis>...</emphasis>, '
            '<forceful>...</forceful>, <fast>...</fast>, <slow>...</slow>.\n'
            '- Paralinguistic / cue tags (place right before the spoken phrase; never emit tag-only text): '
            '[笑い] (chuckle), [ため息] (sigh), or short bracket cues such as [soft breathy giggle].\n'
            '- Use the optional `instructions` parameter (mapped to Irodori `style_caption`) for overall delivery tone '
            '(e.g., "warm and conversational, slight smile").\n'
            '- Use optional `lang` ("zh", "ja", or "auto") if a clip differs from the default language.\n'
            '- Restraint: use at most 1-2 inline tags per sentence only where emotion or pacing truly shifts; '
            'keep neutral prose plain.'
        )
    else:
        base = (
            '已启用 Irodori-TTS 表现力语气提示词模式。调用 voice_gen 时可按需使用以下控制能力：\n'
            '- 区间语气标签（务必成对闭合，禁止嵌套）：'
            '<whisper>...</whisper>（轻声耳语）、<soft>...</soft>（柔和轻声）、'
            '<emphasis>...</emphasis>（加重强调）、<forceful>...</forceful>（有力坚定）、'
            '<fast>...</fast>（加快语速）、<slow>...</slow>（放慢语速）。\n'
            '- 副语言 / 情绪提示标签（放在对应句子前，切勿只发空标签）：'
            '[笑い]（轻笑）、[ため息]（叹气）等方括号提示。\n'
            '- 整体风格控制：通过可选参数 `instructions`（映射到 Irodori 的 `style_caption`）描述整段语气'
            '（如「温和亲切、略带笑意」或「沉稳清晰的旁白」）。\n'
            '- 语言覆盖：若单条语音与默认语言不同，可传可选参数 `lang`（`zh` / `ja` / `auto`）。\n'
            '- 克制原则：每句话最多使用 1–2 处必要标签，只在情绪或节奏明显变化处点缀，普通陈述保持自然纯文本。'
        )
    cleaned_extra = ''
    if extra:
        try:
            cleaned_extra = validate_expressive_prompt_extra(extra)
        except ValueError:
            cleaned_extra = ''
    if cleaned_extra:
        header = '\n\nAdditional user prosody instructions:\n' if language == 'en' else '\n\n用户附加语气指令：\n'
        return base + header + cleaned_extra
    return base


def _validate_local_path(raw: str, *, expect_file: bool = False, expect_dir: bool = False, label: str = '路径') -> Path:
    if not isinstance(raw, str) or not raw.strip() or '\0' in raw or any(ord(c) < 32 for c in raw):
        raise ValueError(f'{label}无效 / Invalid path')
    text = raw.strip()
    if text.startswith(('\\\\', '//')):
        raise ValueError(f'{label}必须为本机绝对路径，不能使用网络路径 / Local absolute path required')
    path = Path(text).expanduser()
    if not path.is_absolute():
        raise ValueError(f'{label}必须为本机绝对路径 / Local absolute path required')
    if path.is_symlink():
        raise ValueError(f'{label}不能为符号链接 / Symlinks are not permitted')
    resolved = path.resolve()
    if expect_file and not resolved.is_file():
        raise ValueError(f'找不到文件：{resolved}')
    if expect_dir and not resolved.is_dir():
        raise ValueError(f'找不到目录：{resolved}')
    return resolved


def validate_server_url(raw: str) -> str:
    if not isinstance(raw, str) or not raw.strip() or len(raw.strip()) > 512 or any(ord(c) < 32 for c in raw):
        raise ValueError('Irodori 服务地址无效 / Invalid Irodori server URL')
    url = raw.strip().rstrip('/')
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise ValueError('Irodori 服务地址必须为 http:// 或 https:// 网址 / Server URL must use http:// or https://')
    if parsed.username or parsed.password:
        raise ValueError('服务地址中不能包含账号密码 / Credentials are not allowed in server URL')
    if parsed.query or parsed.fragment:
        raise ValueError('服务地址不能包含查询参数或锚点 / Server URL must not include query or fragment')
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError('服务地址端口无效 / Invalid port in server URL') from exc
    if port is not None and not 1 <= port <= 65535:
        raise ValueError('服务地址端口无效 / Port must be 1–65535')
    return url


def normalize_irodori_config(raw) -> dict:
    result = copy.deepcopy(IRODORI_DEFAULTS)
    if not isinstance(raw, dict):
        return result
    if raw.get('deployMode') in IRODORI_DEPLOY_MODES:
        result['deployMode'] = raw['deployMode']
    if isinstance(raw.get('binaryPath'), str) and '\0' not in raw['binaryPath']:
        result['binaryPath'] = raw['binaryPath'].strip()[:1024]
    if isinstance(raw.get('modelDir'), str) and '\0' not in raw['modelDir']:
        result['modelDir'] = raw['modelDir'].strip()[:1024]
    if isinstance(raw.get('serverUrl'), str) and raw['serverUrl'].strip():
        try:
            result['serverUrl'] = validate_server_url(raw['serverUrl'])
        except ValueError:
            pass
    if raw.get('backend') in IRODORI_BACKENDS:
        result['backend'] = raw['backend']
    if isinstance(raw.get('lowRam'), bool):
        result['lowRam'] = raw['lowRam']
    idle = raw.get('idleUnloadSecs')
    if type(idle) is int and 0 <= idle <= 86400:
        result['idleUnloadSecs'] = idle
    return result


def inspect_model_dir(model_dir: str = '', binary_path: str = '') -> dict:
    """Discover local Irodori-TTS binary, checkpoints, codec, tokenizer, and fast/distilled decoders."""
    found = {
        'binary': '',
        'zhMf': '',
        'zhRf': '',
        'jaMf': '',
        'jaRf': '',
        'codec': '',
        'tokenizer': '',
        'fastDecoder': '',
        'distilledDecoder': '',
        'zhDict': '',
    }
    exe_names = ('iro.exe', 'iro') if os.name == 'nt' else ('iro', 'iro.exe')

    def pick_file(base: Path, candidates: tuple[str, ...]) -> str:
        for rel in candidates:
            candidate = base / rel
            if candidate.is_file() and not candidate.is_symlink():
                return str(candidate)
        return ''

    def pick_dir_with(base: Path, candidates: tuple[str, ...], marker_files: tuple[str, ...]) -> str:
        for rel in candidates:
            candidate = base / rel
            if candidate.is_dir() and not candidate.is_symlink():
                if any((candidate / m).is_file() for m in marker_files):
                    return str(candidate)
        return ''

    if binary_path:
        with suppress(ValueError, OSError):
            bp = _validate_local_path(binary_path, expect_file=True, label='iro 可执行文件')
            found['binary'] = str(bp)

    base = None
    if model_dir:
        with suppress(ValueError, OSError):
            base = _validate_local_path(model_dir, expect_dir=True, label='Irodori 模型目录')

    if base is not None:
        if not found['binary']:
            bin_candidates = tuple(
                rel for prefix in ('', 'bin/', 'target/release/', 'target-cpu/release/')
                for rel in (f'{prefix}{name}' for name in exe_names)
            )
            found['binary'] = pick_file(base, bin_candidates)

        found['zhMf'] = pick_file(base, (
            'Irodori-TTS-v5-Small-ZH-MF/model.safetensors',
            'models/Irodori-TTS-v5-Small-ZH-MF/model.safetensors',
            'zh-mf/model.safetensors',
            'models/zh-mf/model.safetensors',
            'irodori-v5-zh-mf.safetensors',
        ))
        found['zhRf'] = pick_file(base, (
            'Irodori-TTS-v5-Small-ZH-RF/model.safetensors',
            'models/Irodori-TTS-v5-Small-ZH-RF/model.safetensors',
            'zh-rf/model.safetensors',
            'models/zh-rf/model.safetensors',
            'irodori-v5-zh-rf.safetensors',
        ))
        found['jaMf'] = pick_file(base, (
            'Irodori-TTS-v5-Small-MF/model.safetensors',
            'models/Irodori-TTS-v5-Small-MF/model.safetensors',
            'ja-mf/model.safetensors',
            'mf/model.safetensors',
            'models/mf/model.safetensors',
        ))
        found['jaRf'] = pick_file(base, (
            'Irodori-TTS-v5-Small/model.safetensors',
            'models/Irodori-TTS-v5-Small/model.safetensors',
            'ja-rf/model.safetensors',
            'rf/model.safetensors',
            'models/rf/model.safetensors',
            'model.safetensors',
        ))
        found['codec'] = pick_file(base, (
            'Semantic-DACVAE-Japanese-32dim/weights.pth',
            'models/Semantic-DACVAE-Japanese-32dim/weights.pth',
            'codec/weights.pth',
            'models/codec/weights.pth',
            'weights.pth',
        ))
        found['tokenizer'] = pick_dir_with(base, (
            'Irodori-TTS-v5-Small-ZH-MF/tokenizer',
            'models/Irodori-TTS-v5-Small-ZH-MF/tokenizer',
            'Irodori-TTS-v5-Small/tokenizer',
            'models/Irodori-TTS-v5-Small/tokenizer',
            'Irodori-TTS-v5-Small-MF/tokenizer',
            'models/Irodori-TTS-v5-Small-MF/tokenizer',
            'tokenizer',
            'models/tokenizer',
            '.',
        ), ('tokenizer.json',))
        found['fastDecoder'] = pick_dir_with(base, (
            'fast-decoder',
            'models/fast-decoder',
            'Semantic-DACVAE-Japanese-32dim-Fast-Decoder',
            'models/Semantic-DACVAE-Japanese-32dim-Fast-Decoder',
            'fast-decoder-24k',
            'models/fast-decoder-24k',
        ), ('fast_decoder.safetensors', 'fast_decoder_config.json', 'weights.pth'))
        found['distilledDecoder'] = pick_dir_with(base, (
            'dena-distilled-decoder/w768-48k',
            'models/dena-distilled-decoder/w768-48k',
            'w768-48k',
            'models/w768-48k',
            'dena-distilled-decoder/w384-48k',
            'models/dena-distilled-decoder/w384-48k',
            'w384-48k',
            'models/w384-48k',
        ), ('model.safetensors', 'weights.safetensors', 'config.json'))
        found['zhDict'] = pick_file(base, ('zh_dict.txt', 'models/zh_dict.txt'))

    if not found['binary']:
        for name in exe_names:
            on_path = shutil.which(name)
            if on_path:
                found['binary'] = on_path
                break

    has_any_ckpt = bool(found['zhMf'] or found['zhRf'] or found['jaMf'] or found['jaRf'])
    found['ready'] = bool(found['binary'] and has_any_ckpt and found['codec'] and found['tokenizer'])
    return found


def inspect_wav_file(path: Path) -> dict:
    """Validate local WAV reference audio: regular file, <= 32 MiB, PCM WAV, 3–30 s."""
    if not path.is_file() or path.is_symlink():
        raise ValueError('找不到参考 WAV 文件 / Reference WAV file not found')
    size = path.stat().st_size
    if not 44 < size <= MAX_WAV_BYTES:
        raise ValueError('参考 WAV 文件大小需在 32 MB 以内且非空 / Reference WAV must be non-empty and <= 32 MB')
    try:
        with wave.open(str(path), 'rb') as wf:
            channels = wf.getnchannels()
            sample_width = wf.getsampwidth()
            sample_rate = wf.getframerate()
            frames = wf.getnframes()
    except (wave.Error, EOFError, OSError) as exc:
        raise ValueError('无法解析 WAV 音频，请提供标准 PCM WAV 文件 / Invalid WAV audio file') from exc
    if channels not in (1, 2) or sample_width not in (2, 3, 4) or not 8000 <= sample_rate <= 96000:
        raise ValueError('WAV 音频采样率或位深不受支持 / Unsupported WAV sample rate or sample width')
    duration = frames / float(sample_rate)
    if duration < MIN_REF_SECONDS - 0.05:
        raise ValueError(f'参考音频不足 {int(MIN_REF_SECONDS)} 秒（当前 {duration:.1f} 秒），请提供 3–30 秒清晰人声 / Reference audio must be at least 3 seconds')
    if duration > MAX_REF_SECONDS + 0.5:
        raise ValueError(f'参考音频超过 {int(MAX_REF_SECONDS)} 秒（当前 {duration:.1f} 秒），请截取 3–30 秒清晰人声 / Reference audio must be at most 30 seconds')
    return {'durationSec': round(duration, 2), 'sampleRate': sample_rate, 'channels': channels, 'bytes': size}


def _wav_duration_ms(wav_bytes: bytes) -> int:
    try:
        with wave.open(io.BytesIO(wav_bytes), 'rb') as wf:
            rate = max(1, wf.getframerate())
            return round(wf.getnframes() * 1000 / rate)
    except (wave.Error, EOFError, OSError):
        return max(0, round(len(wav_bytes) * 8 / 64))


def _is_loopback_host(hostname: str | None) -> bool:
    if not hostname:
        return False
    low = hostname.strip().lower()
    return low in ('127.0.0.1', 'localhost', '::1')


def _build_opener(url: str):
    parsed = urllib.parse.urlsplit(url)
    if _is_loopback_host(parsed.hostname):
        # Never send local `iro serve` traffic through a system HTTP proxy.
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener()


def _free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def _select_checkpoints_for_model(discovered: dict, model_id: str, language: str) -> tuple[str, str]:
    """Return (mf_checkpoint, rf_checkpoint) chosen for the requested model & language."""
    zh_mf = discovered.get('zhMf', '')
    zh_rf = discovered.get('zhRf', '')
    ja_mf = discovered.get('jaMf', '')
    ja_rf = discovered.get('jaRf', '')
    if model_id == 'irodori-v5-ja-mf' or (language == 'ja' and model_id.endswith('-mf')):
        mf = ja_mf or zh_mf
        rf = ja_rf or zh_rf
    elif model_id == 'irodori-v5-ja-rf' or (language == 'ja' and model_id.endswith('-rf')):
        mf = ja_mf or zh_mf
        rf = ja_rf or zh_rf
    else:
        mf = zh_mf or ja_mf
        rf = zh_rf or ja_rf
    return mf, rf


def _serve_model_id(model_id: str, backend: str, steps: int, has_mf: bool, has_rf: bool) -> str:
    spec = IRODORI_MODEL_MAP.get(model_id, IRODORI_MODEL_MAP[IRODORI_DEFAULT_MODEL])
    is_cpu = backend == 'cpu'
    if spec['flow'] == 'mf' and has_mf:
        if steps <= 4:
            return 'mf4-vnni' if is_cpu else 'mf4'
        if steps >= 8:
            return 'mf8-vnni' if is_cpu else 'mf8-g64'
        return 'mf6-vnni' if is_cpu else 'mf6-g64'
    if has_rf:
        if steps <= 14 and is_cpu:
            return 'rf14-ab2-vnni'
        if steps <= 16:
            return 'rf16-nonuniform-vnni' if is_cpu else 'rf16-nonuniform-g64'
        if steps <= 20:
            return 'rf20-nonuniform-vnni' if is_cpu else 'rf20-nonuniform-g64'
        return 'rf24-nonuniform-vnni' if is_cpu else 'rf24-nonuniform-g64'
    return 'mf6-vnni' if is_cpu else 'mf6-g64'


class IrodoriVoiceStore:
    """Private per-account custom voice registry under <profile>/speech-voices/<account_hash>/."""

    def __init__(self, profile_dir: Path, account_id: str = IRODORI_PROVIDER_ID):
        self.profile_dir = Path(profile_dir)
        self.account_id = account_id
        self.directory = voices_dir(self.profile_dir, account_id)
        self.index_path = self.directory / 'irodori-voices.json'
        self._lock = threading.Lock()

    def _read_unlocked(self) -> list[dict]:
        if not self.index_path.is_file():
            return []
        try:
            raw = json.loads(self.index_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return []
        if not isinstance(raw, list):
            return []
        clean = []
        for row in raw:
            if not isinstance(row, dict) or not isinstance(row.get('id'), str) or not row['id']:
                continue
            mode = row.get('mode')
            if mode not in ('irospk', 'wav', 'voice_caption'):
                continue
            item = dict(row)
            if mode in ('irospk', 'wav'):
                fname = item.get('filename', '')
                if not isinstance(fname, str) or not fname or '/' in fname or '\\' in fname or '..' in fname:
                    continue
                target = self.directory / fname
                if not target.is_file():
                    continue
                item['filePath'] = str(target)
            clean.append(item)
        return clean

    def _write_unlocked(self, rows: list[dict]) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        stored = [{k: v for k, v in row.items() if k != 'filePath'} for row in rows]
        fd, tmp_name = tempfile.mkstemp(prefix='.irodori-voices-', dir=str(self.directory))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as fh:
                json.dump(stored, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            tmp_path.replace(self.index_path)
        finally:
            tmp_path.unlink(missing_ok=True)

    def list(self) -> list[dict]:
        with self._lock:
            return copy.deepcopy(self._read_unlocked())

    def get(self, voice_id: str) -> dict | None:
        if not isinstance(voice_id, str) or not voice_id:
            return None
        with self._lock:
            for row in self._read_unlocked():
                if row['id'] == voice_id:
                    return copy.deepcopy(row)
        return None

    @staticmethod
    def _validate_name(name: str) -> str:
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 60 or any(ord(c) < 32 for c in name):
            raise ValueError('音色名称需为 1–60 个有效字符 / Voice name must be 1–60 valid characters')
        return name.strip()

    @staticmethod
    def _validate_lang(language: str) -> str:
        lang = (language or 'zh').strip().lower()
        if lang not in IRODORI_LANGUAGES:
            raise ValueError('语言须为 zh、ja 或 auto / Language must be zh, ja or auto')
        return lang

    def add_from_caption(self, name: str, voice_caption: str, *, style_caption: str = '', language: str = 'zh') -> dict:
        clean_name = self._validate_name(name)
        lang = self._validate_lang(language)
        if (not isinstance(voice_caption, str) or not 1 <= len(voice_caption.strip()) <= 500
                or any(ord(c) < 32 and c not in '\t\r\n' for c in voice_caption)):
            raise ValueError('声线描述（voice_caption）需为 1–500 字符 / voice_caption must be 1–500 characters')
        clean_style = ''
        if style_caption:
            if (not isinstance(style_caption, str) or len(style_caption.strip()) > 500
                    or any(ord(c) < 32 and c not in '\t\r\n' for c in style_caption)):
                raise ValueError('风格描述（style_caption）不能超过 500 字符 / style_caption must be <= 500 characters')
            clean_style = style_caption.strip()
        entry = {
            'id': 'iro_cap_' + secrets.token_hex(6),
            'name': clean_name,
            'nameZh': clean_name,
            'mode': 'voice_caption',
            'language': lang,
            'voiceCaption': voice_caption.strip(),
            'styleCaption': clean_style,
            'durationSec': 0.0,
            'createdAt': int(time.time()),
        }
        with self._lock:
            rows = self._read_unlocked()
            rows.append(entry)
            self._write_unlocked(rows)
        return copy.deepcopy(entry)

    def add_from_irospk(self, name: str, source_path: str | Path, *, language: str = 'zh') -> dict:
        clean_name = self._validate_name(name)
        lang = self._validate_lang(language)
        src = _validate_local_path(str(source_path), expect_file=True, label='.irospk 音色包')
        if src.suffix.lower() != '.irospk':
            raise ValueError('请选择扩展名为 .irospk 的音色包文件 / File must have .irospk extension')
        size = src.stat().st_size
        if not 0 < size <= MAX_IROSPK_BYTES:
            raise ValueError('.irospk 音色包文件为空或超过 16 MB / Invalid .irospk file size')
        voice_id = 'iro_spk_' + secrets.token_hex(6)
        filename = f'{voice_id}.irospk'
        self.directory.mkdir(parents=True, exist_ok=True)
        dest = self.directory / filename
        shutil.copyfile(src, dest)
        entry = {
            'id': voice_id,
            'name': clean_name,
            'nameZh': clean_name,
            'mode': 'irospk',
            'language': lang,
            'filename': filename,
            'filePath': str(dest),
            'bytes': size,
            'durationSec': 0.0,
            'createdAt': int(time.time()),
        }
        with self._lock:
            rows = self._read_unlocked()
            rows.append(entry)
            self._write_unlocked(rows)
        return copy.deepcopy(entry)

    def add_from_wav(
        self,
        name: str,
        wav_path: str | Path,
        *,
        language: str = 'zh',
        binary_path: str = '',
        codec_path: str = '',
    ) -> dict:
        """Enroll a 3-30 s WAV reference (no transcript required).
        Packs to portable `.irospk` using `iro pack-speaker` when local binary & codec exist,
        otherwise stores the validated `.wav` for `/api/upload-ref`."""
        clean_name = self._validate_name(name)
        lang = self._validate_lang(language)
        src = _validate_local_path(str(wav_path), expect_file=True, label='参考 WAV 音频')
        if src.suffix.lower() != '.wav':
            raise ValueError('参考音频必须为 .wav 文件 / Reference audio must be a .wav file')
        info = inspect_wav_file(src)
        voice_id = 'iro_wav_' + secrets.token_hex(6)
        self.directory.mkdir(parents=True, exist_ok=True)

        packed = False
        filename = f'{voice_id}.wav'
        dest = self.directory / filename

        if binary_path and codec_path:
            bin_file = _validate_local_path(binary_path, expect_file=True, label='iro 可执行文件')
            codec_file = _validate_local_path(codec_path, expect_file=True, label='DACVAE 编解码器')
            spk_name = f'{voice_id}.irospk'
            spk_dest = self.directory / spk_name
            cmd = [
                str(bin_file),
                'pack-speaker',
                '--codec', str(codec_file),
                '--ref-wav', str(src),
                '--name', clean_name,
                '--max-ref-seconds', '30.0',
                '-o', str(spk_dest),
            ]
            proc = run_managed(
                cmd,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=120,
                creationflags=CREATE_NO_WINDOW,
            )
            if proc.returncode == 0 and spk_dest.is_file() and spk_dest.stat().st_size > 0:
                packed = True
                filename = spk_name
                dest = spk_dest
            else:
                spk_dest.unlink(missing_ok=True)
                err = (proc.stderr or proc.stdout or b'').decode('utf-8', 'replace').strip()[-300:]
                raise ValueError(f'iro pack-speaker 打包音色失败：{err or f"exit {proc.returncode}"}')
        else:
            shutil.copyfile(src, dest)

        entry = {
            'id': voice_id,
            'name': clean_name,
            'nameZh': clean_name,
            'mode': 'irospk' if packed else 'wav',
            'language': lang,
            'filename': filename,
            'filePath': str(dest),
            'bytes': dest.stat().st_size,
            'durationSec': info['durationSec'],
            'packedFromWav': packed,
            'createdAt': int(time.time()),
        }
        with self._lock:
            rows = self._read_unlocked()
            rows.append(entry)
            self._write_unlocked(rows)
        return copy.deepcopy(entry)

    def delete(self, voice_id: str) -> dict:
        if not isinstance(voice_id, str) or not voice_id.strip():
            raise ValueError('音色 ID 无效 / Invalid voice ID')
        with self._lock:
            rows = self._read_unlocked()
            target = next((r for r in rows if r['id'] == voice_id), None)
            if target is None:
                raise ValueError('未找到要删除的自定义音色 / Custom voice not found')
            remaining = [r for r in rows if r['id'] != voice_id]
            self._write_unlocked(remaining)
        fname = target.get('filename', '')
        if fname and '/' not in fname and '\\' not in fname and '..' not in fname:
            with suppress(OSError):
                (self.directory / fname).unlink(missing_ok=True)
        return target

    def write_presets_json(self, output_path: Path) -> Path | None:
        """Export local file-backed custom voices as an `iro serve --presets-json` manifest."""
        rows = self.list()
        presets = {}
        for row in rows:
            if row['mode'] in ('irospk', 'wav') and row.get('filePath') and Path(row['filePath']).is_file():
                presets[row['id']] = {
                    'name': row['name'],
                    'subtitle': f"Umeko custom ({row['mode']})",
                    'badge': '.irospk' if row['mode'] == 'irospk' else 'WAV',
                    'ref_type': 'ref_latents' if row['mode'] == 'irospk' else 'ref_wavs',
                    'total_sec': float(row.get('durationSec') or 0.0),
                    'ref_paths': [row['filePath']],
                }
        if not presets:
            return None
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(presets, ensure_ascii=False, indent=2), encoding='utf-8')
        return output_path


class IrodoriTtsClient:
    """HTTP client for `iro serve` (/health, /api/status, /api/presets, /api/upload-ref, /api/synth, /v1/audio/speech)."""

    def __init__(self):
        self._upload_lock = threading.Lock()
        # (base_url, path, mtime_ns, size) -> remote preset_id
        self._uploaded_presets: dict[tuple[str, str, int, int], str] = {}

    def _request(
        self,
        url: str,
        *,
        method: str = 'GET',
        data: bytes | None = None,
        headers: dict | None = None,
        timeout: float = 15.0,
        cancelled: threading.Event | None = None,
    ) -> tuple[bytes, dict]:
        if cancelled is not None and cancelled.is_set():
            raise ConnectionError('语音合成已取消 / Speech synthesis cancelled')
        req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
        opener = _build_opener(url)
        try:
            with opener.open(req, timeout=timeout) as resp:
                if cancelled is not None and cancelled.is_set():
                    raise ConnectionError('语音合成已取消 / Speech synthesis cancelled')
                body = resp.read()
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                return body, resp_headers
        except urllib.error.HTTPError as exc:
            err_body = ''
            with suppress(OSError):
                err_body = exc.read(4096).decode('utf-8', 'replace')
            detail = err_body
            with suppress(ValueError):
                parsed = json.loads(err_body)
                if isinstance(parsed, dict):
                    err_obj = parsed.get('error')
                    if isinstance(err_obj, dict) and err_obj.get('message'):
                        detail = str(err_obj['message'])
                    elif isinstance(err_obj, str) and err_obj:
                        detail = err_obj
            raise ValueError(f'Irodori-TTS HTTP {exc.code}: {detail or exc.reason}') from exc
        except urllib.error.URLError as exc:
            raise ConnectionError(f'无法连接 Irodori-TTS 服务（{url}）：{exc.reason}') from exc

    def health(self, base_url: str, timeout: float = 5.0) -> dict:
        base = validate_server_url(base_url)
        body, _ = self._request(f'{base}/health', timeout=timeout)
        data = json.loads(body.decode('utf-8'))
        if not isinstance(data, dict) or data.get('status') != 'ok':
            raise ValueError('Irodori-TTS 健康检查未返回 ok 状态')
        return data

    def status(self, base_url: str, timeout: float = 5.0) -> dict:
        base = validate_server_url(base_url)
        body, _ = self._request(f'{base}/api/status', timeout=timeout)
        data = json.loads(body.decode('utf-8'))
        if not isinstance(data, dict):
            raise ValueError('Irodori-TTS /api/status 返回格式无效')
        return data

    def presets(self, base_url: str, timeout: float = 5.0) -> list[dict]:
        base = validate_server_url(base_url)
        try:
            body, _ = self._request(f'{base}/api/presets', timeout=timeout)
            data = json.loads(body.decode('utf-8'))
            voices = data.get('voices', []) if isinstance(data, dict) else []
        except (ValueError, ConnectionError):
            body, _ = self._request(f'{base}/v1/audio/voices', timeout=timeout)
            data = json.loads(body.decode('utf-8'))
            voices = data.get('voices', []) if isinstance(data, dict) else []
        return [row for row in voices if isinstance(row, dict) and row.get('id')]

    def unload(self, base_url: str, timeout: float = 5.0) -> dict:
        base = validate_server_url(base_url)
        body, _ = self._request(f'{base}/api/unload', method='POST', data=b'{}',
                                headers={'Content-Type': 'application/json'}, timeout=timeout)
        return json.loads(body.decode('utf-8'))

    def switch_model(self, base_url: str, model_id: str, timeout: float = 60.0) -> dict:
        base = validate_server_url(base_url)
        payload = json.dumps({'model': model_id}).encode('utf-8')
        body, _ = self._request(f'{base}/api/model', method='POST', data=payload,
                                headers={'Content-Type': 'application/json'}, timeout=timeout)
        return json.loads(body.decode('utf-8'))

    def upload_reference(self, base_url: str, file_path: Path, display_name: str = '',
                         *, force: bool = False, timeout: float = 30.0) -> str:
        base = validate_server_url(base_url)
        stat = file_path.stat()
        cache_key = (base, str(file_path.resolve()), stat.st_mtime_ns, stat.st_size)
        if not force:
            with self._upload_lock:
                cached = self._uploaded_presets.get(cache_key)
                if cached:
                    return cached
        safe_stem = re.sub(r'[^A-Za-z0-9._-]+', '_', display_name or file_path.stem).strip('_') or 'voice'
        ext = file_path.suffix.lower()
        upload_name = f'{safe_stem}{ext}'
        query = urllib.parse.urlencode({'name': upload_name})
        raw_bytes = file_path.read_bytes()
        body, _ = self._request(
            f'{base}/api/upload-ref?{query}',
            method='POST',
            data=raw_bytes,
            headers={'Content-Type': 'application/octet-stream'},
            timeout=timeout,
        )
        data = json.loads(body.decode('utf-8'))
        preset_id = data.get('id') if isinstance(data, dict) else None
        if not isinstance(preset_id, str) or not preset_id:
            raise ValueError('Irodori-TTS /api/upload-ref 未返回有效的音色 preset_id')
        with self._upload_lock:
            self._uploaded_presets[cache_key] = preset_id
        return preset_id

    def invalidate_uploads(self, base_url: str = '') -> None:
        with self._upload_lock:
            if not base_url:
                self._uploaded_presets.clear()
            else:
                norm = base_url.rstrip('/')
                for key in [k for k in self._uploaded_presets if k[0] == norm]:
                    self._uploaded_presets.pop(key, None)

    def synthesize(
        self,
        base_url: str,
        text: str,
        *,
        lang: str = 'zh',
        model_id: str = IRODORI_DEFAULT_MODEL,
        voice: str = '',
        voice_entry: dict | None = None,
        instructions: str = '',
        steps: int | None = None,
        speed: float = 1.0,
        response_format: str = 'wav',
        auto_qc: bool = False,
        cancelled: threading.Event | None = None,
        timeout: float = SYNTH_TIMEOUT_SECS,
    ) -> dict:
        base = validate_server_url(base_url)
        clean_lang = lang if lang in IRODORI_LANGUAGES else 'auto'
        clean_fmt = response_format if response_format in IRODORI_FORMATS else 'wav'
        clamped_speed = max(0.5, min(2.0, float(speed or 1.0)))
        duration_scale = max(0.5, min(2.0, 1.0 / clamped_speed))
        spec = IRODORI_MODEL_MAP.get(model_id, IRODORI_MODEL_MAP[IRODORI_DEFAULT_MODEL])

        preset_id = 'none'
        voice_caption = None
        style_caption = instructions.strip() if isinstance(instructions, str) and instructions.strip() else None
        uploaded_file: Path | None = None

        if voice_entry is not None:
            if voice_entry['mode'] == 'voice_caption':
                preset_id = 'none'
                voice_caption = voice_entry['voiceCaption']
                if not style_caption and voice_entry.get('styleCaption'):
                    style_caption = voice_entry['styleCaption']
            elif voice_entry['mode'] in ('irospk', 'wav') and voice_entry.get('filePath'):
                uploaded_file = Path(voice_entry['filePath'])
                preset_id = self.upload_reference(base, uploaded_file, voice_entry.get('name', ''))
        elif voice and voice != 'default':
            preset_id = voice
        else:
            # Prefer a non-"none" preset on the server when available, else "default".
            preset_id = 'default'

        def build_payload(active_preset: str) -> dict:
            payload: dict = {
                'text': text,
                'lang': clean_lang,
                'preset_id': active_preset,
                'duration_scale': duration_scale,
                'response_format': clean_fmt,
                'auto_qc': bool(auto_qc),
            }
            if voice_caption:
                payload['voice_caption'] = voice_caption
            if style_caption:
                payload['style_caption'] = style_caption
            if isinstance(steps, int) and 1 <= steps <= 64:
                payload['steps'] = steps
            if spec['mfSchedule']:
                payload['mf_schedule'] = spec['mfSchedule']
            if spec['tScheduleMode']:
                payload['t_schedule_mode'] = spec['tScheduleMode']
            return payload

        started = time.monotonic()
        try:
            raw, headers = self._request(
                f'{base}/api/synth',
                method='POST',
                data=json.dumps(build_payload(preset_id), ensure_ascii=False).encode('utf-8'),
                headers={'Content-Type': 'application/json'},
                timeout=timeout,
                cancelled=cancelled,
            )
        except ValueError as exc:
            # If the server restarted and lost an in-memory uploaded ref, re-upload once.
            if uploaded_file is not None and '400' in str(exc):
                preset_id = self.upload_reference(base, uploaded_file, voice_entry.get('name', ''), force=True)
                raw, headers = self._request(
                    f'{base}/api/synth',
                    method='POST',
                    data=json.dumps(build_payload(preset_id), ensure_ascii=False).encode('utf-8'),
                    headers={'Content-Type': 'application/json'},
                    timeout=timeout,
                    cancelled=cancelled,
                )
            elif 'HTTP 404' in str(exc):
                # OpenAI-compatible fallback if an external server exposes only /v1/audio/speech.
                oa_payload = {
                    'model': 'irodori',
                    'input': text,
                    'voice': preset_id,
                    'lang': clean_lang,
                    'response_format': clean_fmt,
                    'speed': clamped_speed,
                }
                if style_caption:
                    oa_payload['instructions'] = style_caption
                if voice_caption:
                    oa_payload['voice_caption'] = voice_caption
                raw, headers = self._request(
                    f'{base}/v1/audio/speech',
                    method='POST',
                    data=json.dumps(oa_payload, ensure_ascii=False).encode('utf-8'),
                    headers={'Content-Type': 'application/json'},
                    timeout=timeout,
                    cancelled=cancelled,
                )
            else:
                raise

        latency_ms = round((time.monotonic() - started) * 1000, 1)
        content_type = (headers.get('content-type') or '').split(';', 1)[0].strip()
        sample_rate = 0
        with suppress(ValueError):
            sample_rate = int(headers.get('x-iro-sample-rate', '0'))
        duration_ms = _wav_duration_ms(raw) if clean_fmt == 'wav' else max(0, round(len(raw) * 8 / 64))
        return {
            'data': raw,
            'format': clean_fmt,
            'contentType': content_type or ('audio/wav' if clean_fmt == 'wav' else 'application/octet-stream'),
            'sampleRate': sample_rate,
            'durationMs': duration_ms,
            'latencyMs': latency_ms,
            'serverModel': headers.get('x-iro-model', model_id),
        }


class IrodoriServerManager:
    """Managed `iro serve` process host with CREATE_NO_WINDOW, Job Object cleanup,
    dynamic loopback port, `/health` readiness wait, and `--idle-unload-secs`."""

    def __init__(self, profile_dir: Path, client: IrodoriTtsClient):
        self.profile_dir = Path(profile_dir)
        self.client = client
        self._lock = threading.Lock()
        self._process: subprocess.Popen | None = None
        self._port: int = 0
        self._signature: tuple | None = None
        self._log_file = None
        self._log_path = self.profile_dir / 'logs' / 'irodori-tts.log'
        self._active_calls = 0

    @property
    def running(self) -> bool:
        with self._lock:
            return self._process is not None and self._process.poll() is None

    @property
    def base_url(self) -> str:
        with self._lock:
            if self._process is not None and self._process.poll() is None and self._port:
                return f'http://127.0.0.1:{self._port}'
            return ''

    @property
    def activity(self) -> str:
        with self._lock:
            if self._active_calls > 0:
                return 'running'
            if self._process is not None and self._process.poll() is None:
                return 'loaded'
            return ''

    def begin_call(self) -> None:
        with self._lock:
            self._active_calls += 1

    def end_call(self) -> None:
        with self._lock:
            self._active_calls = max(0, self._active_calls - 1)

    def build_command(
        self,
        iro_cfg: dict,
        speech_cfg: dict,
        discovered: dict,
        port: int,
        presets_json: Path | None = None,
    ) -> list[str]:
        binary = discovered.get('binary', '')
        if not binary:
            raise ValueError('未找到 iro 可执行文件，请在设置中指定 iro.exe / iro 路径或放入模型目录')
        codec = discovered.get('codec', '')
        tokenizer = discovered.get('tokenizer', '')
        if not codec:
            raise ValueError('模型目录中缺少 DACVAE 编解码器（Semantic-DACVAE-Japanese-32dim/weights.pth）')
        if not tokenizer:
            raise ValueError('模型目录中缺少 tokenizer 目录（需包含 tokenizer.json）')
        model_id = speech_cfg.get('model') or IRODORI_DEFAULT_MODEL
        language = speech_cfg.get('language') or 'zh'
        steps = speech_cfg.get('steps') or 6
        decoder = speech_cfg.get('decoder') or 'fast-24k'
        mf_ckpt, rf_ckpt = _select_checkpoints_for_model(discovered, model_id, language)
        if not mf_ckpt and not rf_ckpt:
            raise ValueError('模型目录中未找到 Irodori-TTS v5 权重文件（model.safetensors）')

        backend = iro_cfg.get('backend', 'cpu')
        serve_model = _serve_model_id(model_id, backend, steps, bool(mf_ckpt), bool(rf_ckpt))
        cache_dir = self.profile_dir / 'cache' / 'irodori-speakers'
        upload_dir = self.profile_dir / 'cache' / 'irodori-uploads'
        cache_dir.mkdir(parents=True, exist_ok=True)
        upload_dir.mkdir(parents=True, exist_ok=True)

        cmd = [
            binary, 'serve',
            '--host', '127.0.0.1',
            '--port', str(port),
            '--backend', backend,
            '--model', serve_model,
            '--codec', codec,
            '--tokenizer', tokenizer,
            '--upload-dir', str(upload_dir),
            '--speaker-cache-dir', str(cache_dir),
            '--no-warmup',
        ]
        idle = int(iro_cfg.get('idleUnloadSecs', DEFAULT_IDLE_UNLOAD_SECS))
        if idle > 0:
            cmd += ['--idle-unload-secs', str(idle)]
        if backend == 'cpu':
            cmd.append('--vnni')
            if iro_cfg.get('lowRam', True):
                cmd.append('--low-ram')
        if mf_ckpt:
            cmd += ['--mf-checkpoint', mf_ckpt]
        if rf_ckpt:
            cmd += ['--rf-checkpoint', rf_ckpt]
        if decoder == 'fast-24k' and discovered.get('fastDecoder'):
            cmd += ['--fast-decoder', discovered['fastDecoder']]
        elif decoder == 'distilled-48k' and discovered.get('distilledDecoder'):
            cmd += ['--distilled-decoder', discovered['distilledDecoder']]
            if backend == 'cpu':
                cmd.append('--dac-vnni')
        if discovered.get('zhDict'):
            cmd += ['--zh-dict', discovered['zhDict']]
        if presets_json is not None and presets_json.is_file():
            cmd += ['--presets-json', str(presets_json)]
        return cmd

    def _tail_log(self, max_chars: int = 400) -> str:
        try:
            text = self._log_path.read_text(encoding='utf-8', errors='replace')
            return text.strip()[-max_chars:]
        except OSError:
            return ''

    def ensure_started(
        self,
        iro_cfg: dict,
        speech_cfg: dict,
        voice_store: IrodoriVoiceStore | None = None,
        *,
        timeout: float = STARTUP_TIMEOUT_SECS,
        cancelled: threading.Event | None = None,
    ) -> str:
        discovered = inspect_model_dir(iro_cfg.get('modelDir', ''), iro_cfg.get('binaryPath', ''))
        mf_ckpt, rf_ckpt = _select_checkpoints_for_model(
            discovered, speech_cfg.get('model') or IRODORI_DEFAULT_MODEL, speech_cfg.get('language') or 'zh'
        )
        sig = (
            discovered.get('binary', ''),
            mf_ckpt,
            rf_ckpt,
            discovered.get('codec', ''),
            discovered.get('tokenizer', ''),
            discovered.get('fastDecoder', ''),
            discovered.get('distilledDecoder', ''),
            iro_cfg.get('backend', 'cpu'),
            bool(iro_cfg.get('lowRam', True)),
            int(iro_cfg.get('idleUnloadSecs', DEFAULT_IDLE_UNLOAD_SECS)),
            speech_cfg.get('decoder', 'fast-24k'),
        )
        with self._lock:
            if (self._process is not None and self._process.poll() is None
                    and self._signature == sig and self._port):
                url = f'http://127.0.0.1:{self._port}'
                try:
                    self.client.health(url, timeout=2.0)
                    return url
                except (ConnectionError, ValueError):
                    pass
            self._stop_unlocked()
            port = _free_loopback_port()
            presets_json = None
            if voice_store is not None:
                presets_json = voice_store.write_presets_json(self.profile_dir / 'cache' / 'irodori-presets.json')
            cmd = self.build_command(iro_cfg, speech_cfg, discovered, port, presets_json=presets_json)
            self._log_path.parent.mkdir(parents=True, exist_ok=True)
            log_handle = open(self._log_path, 'wb')
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=log_handle,
                    stderr=subprocess.STDOUT,
                    creationflags=CREATE_NO_WINDOW,
                )
                assign_subprocess(proc)
            except OSError as exc:
                log_handle.close()
                raise ValueError(f'无法启动 iro serve：{exc}') from exc
            self._process = proc
            self._log_file = log_handle
            self._port = port
            self._signature = sig
            url = f'http://127.0.0.1:{port}'

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if cancelled is not None and cancelled.is_set():
                self.stop()
                raise ConnectionError('Irodori-TTS 启动已取消')
            if proc.poll() is not None:
                tail = self._tail_log()
                self.stop()
                raise ValueError(f'iro serve 启动后异常退出（code={proc.returncode}）：{tail}')
            try:
                self.client.health(url, timeout=1.5)
                return url
            except (ConnectionError, ValueError):
                time.sleep(0.15)
        tail = self._tail_log()
        self.stop()
        raise ValueError(f'等待 iro serve 就绪超时（{int(timeout)}s）：{tail}')

    def _stop_unlocked(self) -> None:
        proc = self._process
        old_url = f'http://127.0.0.1:{self._port}' if self._port else ''
        self._process = None
        self._port = 0
        self._signature = None
        if proc is not None:
            if proc.poll() is None:
                with suppress(OSError):
                    proc.terminate()
                try:
                    proc.wait(timeout=4.0)
                except subprocess.TimeoutExpired:
                    with suppress(OSError):
                        proc.kill()
                    with suppress(subprocess.TimeoutExpired, OSError):
                        proc.wait(timeout=2.0)
        if self._log_file is not None:
            with suppress(OSError):
                self._log_file.close()
            self._log_file = None
        if old_url:
            self.client.invalidate_uploads(old_url)

    def stop(self) -> None:
        with self._lock:
            self._stop_unlocked()

    def close(self) -> None:
        self.stop()


def make_irodori_provider_record(
    existing: dict | None = None,
    *,
    irodori_cfg: dict | None = None,
    voices: list[dict] | None = None,
) -> dict:
    """Create or update the canonical `local-irodori-tts` provider record."""
    cfg = normalize_irodori_config(irodori_cfg if irodori_cfg is not None else (existing or {}).get('irodori'))
    voice_rows = [
        {'id': row['id'], 'name': row.get('name') or row['id'], 'nameZh': row.get('nameZh') or row.get('name') or row['id']}
        for row in (voices or [])
    ]
    voice_lists = {model: copy.deepcopy(voice_rows) for model in IRODORI_MODELS}
    base = {
        **(existing or {}),
        'id': (existing or {}).get('id') or IRODORI_PROVIDER_ID,
        'name': 'Irodori-TTS',
        'api': 'speech',
        'presetId': IRODORI_TTS,
        'pluginId': IRODORI_TTS,
        'localCapability': IRODORI_CAPABILITY,
        'generationCapabilities': ['speech'],
        'generationModels': list(IRODORI_MODELS),
        'models': [],
        'baseUrl': cfg['serverUrl'] if cfg['deployMode'] == 'url' else DEFAULT_SERVER_URL,
        'key': '',
        'proxy': (existing or {}).get('proxy', {'mode': 'direct', 'url': ''}),
        'irodori': cfg,
        'speechVoiceLists': voice_lists,
    }
    return base


class IrodoriTtsService(QObject):
    """Qt + Agent service managing Irodori-TTS configuration, process hosting, voices, and tests."""

    changed = Signal()
    testFinished = Signal('QVariantMap')

    def __init__(self, controller):
        super().__init__(controller)
        self.b = controller
        self.client = IrodoriTtsClient()
        self.server = IrodoriServerManager(controller.store.directory, self.client)
        self._last_health: dict = {}
        self._server_presets: list[dict] = []
        self._last_error: str = ''
        self._testing: bool = False
        self._busy: bool = False
        self._last_test: dict = {}
        controller.changed.connect(self.changed)

    def account(self) -> dict | None:
        return next((p for p in self.b.store.data.get('providers', []) if is_irodori_provider(p)), None)

    def voice_store(self) -> IrodoriVoiceStore:
        acct = self.account()
        acct_id = acct['id'] if acct else IRODORI_PROVIDER_ID
        return IrodoriVoiceStore(self.b.store.directory, acct_id)

    def _iro_cfg(self) -> dict:
        acct = self.account()
        return normalize_irodori_config((acct or {}).get('irodori'))

    def _speech_cfg(self) -> dict:
        return normalize_multimodal(self.b.store.data.get('multimodal'))['speech']

    def _is_active(self) -> bool:
        acct = self.account()
        speech = self._speech_cfg()
        return bool(acct and speech.get('providerId') == acct['id'] and speech.get('toolEnabled'))

    @property
    def activity(self) -> str:
        return self.server.activity

    def _discovered(self, cfg: dict | None = None) -> dict:
        c = cfg or self._iro_cfg()
        return inspect_model_dir(c.get('modelDir', ''), c.get('binaryPath', ''))

    def is_ready(self) -> bool:
        cfg = self._iro_cfg()
        if cfg['deployMode'] == 'url':
            try:
                validate_server_url(cfg['serverUrl'])
                return True
            except ValueError:
                return False
        return bool(self._discovered(cfg).get('ready'))

    def snapshot(self) -> dict:
        cfg = self._iro_cfg()
        speech = self._speech_cfg()
        discovered = self._discovered(cfg)
        acct = self.account()
        active = self._is_active()
        voices = self._combined_voices(speech.get('voice', ''))
        ready = self.is_ready()
        return {
            'configured': acct is not None,
            'active': active,
            'ready': ready,
            'running': self.server.running,
            'activity': self.activity,
            'providerId': acct['id'] if acct else IRODORI_PROVIDER_ID,
            'deployMode': cfg['deployMode'],
            'binaryPath': cfg['binaryPath'],
            'modelDir': cfg['modelDir'],
            'serverUrl': self.server.base_url if cfg['deployMode'] == 'managed' and self.server.running else cfg['serverUrl'],
            'configuredServerUrl': cfg['serverUrl'],
            'backend': cfg['backend'],
            'lowRam': cfg['lowRam'],
            'idleUnloadSecs': cfg['idleUnloadSecs'],
            'language': speech['language'],
            'model': speech['model'] if active and speech['model'] in IRODORI_MODELS else IRODORI_DEFAULT_MODEL,
            'steps': speech['steps'],
            'decoder': speech['decoder'],
            'expressivePromptEnabled': speech['expressivePromptEnabled'],
            'expressivePromptExtra': speech['expressivePromptExtra'],
            'voice': speech['voice'] if active else '',
            'format': speech['format'] if speech['format'] in IRODORI_FORMATS else 'wav',
            'speed': speech['speed'],
            'toolEnabled': speech['toolEnabled'],
            'discovered': discovered,
            'health': copy.deepcopy(self._last_health),
            'lastTest': copy.deepcopy(self._last_test),
            'error': self._last_error,
            'testing': self._testing,
            'busy': self._busy,
            'voices': voices,
            'models': self._model_rows(discovered),
            'prosodyTags': list(IRODORI_PROSODY_TAGS),
        }

    def _model_rows(self, discovered: dict) -> list[dict]:
        rows = []
        avail_map = {
            'irodori-v5-zh-mf': bool(discovered.get('zhMf')),
            'irodori-v5-zh-rf': bool(discovered.get('zhRf')),
            'irodori-v5-ja-mf': bool(discovered.get('jaMf')),
            'irodori-v5-ja-rf': bool(discovered.get('jaRf')),
        }
        for entry in IRODORI_MODEL_CATALOG:
            rows.append({**entry, 'localAvailable': avail_map.get(entry['id'], False)})
        return rows

    def _combined_voices(self, default_voice: str = '') -> list[dict]:
        rows = []
        seen = set()
        for item in self.voice_store().list():
            seen.add(item['id'])
            rows.append({**item, 'custom': True, 'isDefault': item['id'] == default_voice})
        for preset in self._server_presets:
            pid = preset.get('id', '')
            if not pid or pid == 'none' or pid in seen:
                continue
            seen.add(pid)
            rows.append({
                'id': pid,
                'name': preset.get('name') or pid,
                'nameZh': preset.get('name') or pid,
                'mode': 'server_preset',
                'language': 'auto',
                'durationSec': float(preset.get('total_sec') or 0.0),
                'custom': False,
                'isDefault': pid == default_voice,
            })
        return rows

    @Property('QVariantMap', notify=changed)
    def state(self):
        return self.snapshot()

    @Property('QVariantList', notify=changed)
    def voices(self):
        return self._combined_voices(self._speech_cfg().get('voice', ''))

    @Property('QVariantList', constant=True)
    def modelCatalog(self):
        return [dict(row) for row in IRODORI_MODEL_CATALOG]

    @Property('QVariantList', constant=True)
    def prosodyTags(self):
        return [dict(row) for row in IRODORI_PROSODY_TAGS]

    @Property(bool, constant=True)
    def testAudioMuted(self):
        return os.environ.get('UMEKO_PET_TEST_MUTE') == '1'

    def _sync_provider_voices(self) -> None:
        acct = self.account()
        if not acct:
            return
        voices = self._combined_voices()
        updated = make_irodori_provider_record(acct, irodori_cfg=acct.get('irodori'), voices=voices)
        self.b.store.data['providers'] = [
            updated if p.get('id') == acct['id'] else p for p in self.b.store.data['providers']
        ]

    def _notify_local_capabilities(self) -> None:
        lc = getattr(self.b, 'localCapabilities', None)
        if lc is not None and hasattr(lc, 'refresh_irodori_rows'):
            lc.refresh_irodori_rows()

    def configure_dict(self, patch: dict) -> dict:
        """Validate, persist, and apply Irodori-TTS deployment & speech settings."""
        if not isinstance(patch, dict):
            raise ValueError('Irodori 配置必须为对象 / Irodori config must be a JSON object')
        allowed = {
            'activate', 'deployMode', 'binaryPath', 'modelDir', 'serverUrl',
            'backend', 'lowRam', 'idleUnloadSecs',
            'language', 'model', 'steps', 'decoder',
            'expressivePromptEnabled', 'expressivePromptExtra',
            'voice', 'defaultVoice', 'format', 'speed', 'toolEnabled',
        }
        unknown = set(patch) - allowed
        if unknown:
            raise ValueError('未知的 Irodori 配置字段：' + ', '.join(sorted(unknown)))
        if self.b._models_busy():
            raise ValueError('请等待当前任务结束后修改语音配置')

        existing_acct = self.account()
        old_iro = normalize_irodori_config((existing_acct or {}).get('irodori'))
        new_iro = dict(old_iro)
        if 'deployMode' in patch:
            if patch['deployMode'] not in IRODORI_DEPLOY_MODES:
                raise ValueError('部署模式须为 managed 或 url / deployMode must be managed or url')
            new_iro['deployMode'] = patch['deployMode']
        if 'binaryPath' in patch:
            raw_bin = patch['binaryPath']
            if not isinstance(raw_bin, str):
                raise ValueError('binaryPath 必须为字符串')
            if raw_bin.strip():
                new_iro['binaryPath'] = str(_validate_local_path(raw_bin, expect_file=True, label='iro 可执行文件'))
            else:
                new_iro['binaryPath'] = ''
        if 'modelDir' in patch:
            raw_dir = patch['modelDir']
            if not isinstance(raw_dir, str):
                raise ValueError('modelDir 必须为字符串')
            if raw_dir.strip():
                new_iro['modelDir'] = str(_validate_local_path(raw_dir, expect_dir=True, label='Irodori 模型目录'))
            else:
                new_iro['modelDir'] = ''
        if 'serverUrl' in patch:
            raw_url = patch['serverUrl']
            if not isinstance(raw_url, str):
                raise ValueError('serverUrl 必须为字符串')
            new_iro['serverUrl'] = validate_server_url(raw_url) if raw_url.strip() else DEFAULT_SERVER_URL
        if 'backend' in patch:
            if patch['backend'] not in IRODORI_BACKENDS:
                raise ValueError('计算后端须为 cpu 或 cuda / backend must be cpu or cuda')
            new_iro['backend'] = patch['backend']
        if 'lowRam' in patch:
            if type(patch['lowRam']) is not bool:
                raise ValueError('lowRam 必须为布尔值')
            new_iro['lowRam'] = patch['lowRam']
        if 'idleUnloadSecs' in patch:
            val = patch['idleUnloadSecs']
            if type(val) is not int or not 0 <= val <= 86400:
                raise ValueError('空闲自动卸载时间须为 0–86400 的整数秒 / idleUnloadSecs must be 0..86400')
            new_iro['idleUnloadSecs'] = val

        from .generation import generation_config
        old_providers = copy.deepcopy(self.b.store.data['providers'])
        old_multimodal = copy.deepcopy(self.b.store.data['multimodal'])
        old_gen_cfg = generation_config(self.b.store.data)

        voices = self._combined_voices()
        new_acct = make_irodori_provider_record(existing_acct, irodori_cfg=new_iro, voices=voices)
        if existing_acct is not None:
            self.b.store.data['providers'] = [
                new_acct if p.get('id') == existing_acct['id'] else p for p in self.b.store.data['providers']
            ]
        else:
            self.b.store.data['providers'] = [*self.b.store.data['providers'], new_acct]

        speech_patch = {}
        activate = patch.get('activate')
        if activate is not None and type(activate) is not bool:
            self.b.store.data['providers'] = old_providers
            raise ValueError('activate 必须为布尔值')

        should_activate = bool(activate) or (
            activate is not False and (
                existing_acct is None
                or old_multimodal['speech'].get('providerId') in ('', new_acct['id'])
            )
        )
        if should_activate:
            speech_patch['providerId'] = new_acct['id']
            speech_patch.setdefault('toolEnabled', True)

        if 'model' in patch:
            if patch['model'] not in IRODORI_MODELS:
                self.b.store.data['providers'] = old_providers
                raise ValueError('不支持的 Irodori 模型 ID：' + str(patch['model']))
            speech_patch['model'] = patch['model']
        elif should_activate and old_multimodal['speech'].get('model') not in IRODORI_MODELS:
            lang_hint = patch.get('language', old_multimodal['speech'].get('language', 'zh'))
            speech_patch['model'] = 'irodori-v5-ja-mf' if lang_hint == 'ja' else IRODORI_DEFAULT_MODEL

        if 'language' in patch:
            if patch['language'] not in IRODORI_LANGUAGES:
                self.b.store.data['providers'] = old_providers
                raise ValueError('语音语言须为 zh、ja 或 auto')
            speech_patch['language'] = patch['language']
        if 'steps' in patch:
            if type(patch['steps']) is not int or not 1 <= patch['steps'] <= 64:
                self.b.store.data['providers'] = old_providers
                raise ValueError('推理步数须为 1–64 的整数')
            speech_patch['steps'] = patch['steps']
        if 'decoder' in patch:
            if patch['decoder'] not in IRODORI_DECODERS:
                self.b.store.data['providers'] = old_providers
                raise ValueError('解码器须为 fast-24k、distilled-48k 或 dacvae-48k')
            speech_patch['decoder'] = patch['decoder']
        if 'expressivePromptEnabled' in patch:
            if type(patch['expressivePromptEnabled']) is not bool:
                self.b.store.data['providers'] = old_providers
                raise ValueError('expressivePromptEnabled 必须为布尔值')
            speech_patch['expressivePromptEnabled'] = patch['expressivePromptEnabled']
        if 'expressivePromptExtra' in patch:
            speech_patch['expressivePromptExtra'] = validate_expressive_prompt_extra(patch['expressivePromptExtra'])
        if 'defaultVoice' in patch or 'voice' in patch:
            v = patch.get('defaultVoice', patch.get('voice', ''))
            if not isinstance(v, str) or len(v) > 200 or any(ord(c) < 32 for c in v):
                self.b.store.data['providers'] = old_providers
                raise ValueError('音色 ID 无效')
            speech_patch['voice'] = v.strip()
        if 'format' in patch:
            if patch['format'] not in IRODORI_FORMATS:
                self.b.store.data['providers'] = old_providers
                raise ValueError('Irodori 输出格式须为 wav、mp3、opus 或 pcm')
            speech_patch['format'] = patch['format']
        elif should_activate and old_multimodal['speech'].get('format') not in IRODORI_FORMATS:
            speech_patch['format'] = 'wav'
        if 'speed' in patch:
            sp = patch['speed']
            if type(sp) not in (int, float) or not math.isfinite(sp) or not 0.5 <= sp <= 2.0:
                self.b.store.data['providers'] = old_providers
                raise ValueError('Irodori 语速须在 0.5–2.0 之间')
            speech_patch['speed'] = float(sp)
        if 'toolEnabled' in patch:
            if type(patch['toolEnabled']) is not bool:
                self.b.store.data['providers'] = old_providers
                raise ValueError('toolEnabled 必须为布尔值')
            speech_patch['toolEnabled'] = patch['toolEnabled']

        try:
            merged_speech = {**old_multimodal['speech'], **speech_patch}
            self.b.store.data['multimodal'] = normalize_multimodal({**old_multimodal, 'speech': merged_speech})
            self.b.store.save()
        except Exception:
            self.b.store.data['providers'] = old_providers
            self.b.store.data['multimodal'] = old_multimodal
            raise

        # Stop managed server if switched to URL mode or launch settings changed.
        if (new_iro['deployMode'] != 'managed'
                or any(new_iro[k] != old_iro[k] for k in ('binaryPath', 'modelDir', 'backend', 'lowRam', 'idleUnloadSecs'))):
            self.server.stop()

        self._last_error = ''
        if generation_config(self.b.store.data) != old_gen_cfg:
            self.b._restart_pi()
        self._notify_local_capabilities()
        self.changed.emit()
        self.b.changed.emit()
        return self.snapshot()

    @Slot(str, result=bool)
    def saveConfig(self, raw_json: str) -> bool:
        try:
            patch = json.loads(raw_json)
            self.configure_dict(patch)
            return True
        except (ValueError, OSError, RuntimeError) as exc:
            self._last_error = str(exc)
            self.changed.emit()
            self.b.toast.emit(str(exc))
            return False

    @Slot(result=bool)
    def activate(self) -> bool:
        return self.saveConfig(json.dumps({'activate': True, 'toolEnabled': True}))

    @Slot()
    def stopServer(self) -> None:
        self.server.stop()
        self._notify_local_capabilities()
        self.changed.emit()

    def add_voice_dict(self, config: dict) -> dict:
        if not isinstance(config, dict):
            raise ValueError('音色配置必须为对象 / Voice config must be an object')
        mode = config.get('mode')
        if mode not in ('wav', 'irospk', 'voice_caption'):
            raise ValueError('mode 须为 wav、irospk 或 voice_caption')
        name = config.get('name', '')
        language = config.get('language', self._speech_cfg().get('language', 'zh'))
        set_default = bool(config.get('setDefault', False))
        store = self.voice_store()
        if mode == 'voice_caption':
            entry = store.add_from_caption(
                name,
                config.get('voiceCaption', ''),
                style_caption=config.get('styleCaption', ''),
                language=language,
            )
        elif mode == 'irospk':
            entry = store.add_from_irospk(name, config.get('path', ''), language=language)
        else:
            discovered = self._discovered()
            entry = store.add_from_wav(
                name,
                config.get('path', ''),
                language=language,
                binary_path=discovered.get('binary', '') if discovered.get('codec') else '',
                codec_path=discovered.get('codec', '') if discovered.get('binary') else '',
            )
        # Ensure provider account exists and reflects updated voices.
        if self.account() is None:
            self.configure_dict({'activate': False})
        self._sync_provider_voices()
        if set_default:
            acct = self.account()
            speech = self._speech_cfg()
            speech_update = {'voice': entry['id']}
            if acct and not speech.get('providerId'):
                speech_update.update(providerId=acct['id'], model=IRODORI_DEFAULT_MODEL, format='wav', toolEnabled=True)
            self.b.store.data['multimodal']['speech'].update(speech_update)
        self.b.store.save()
        self.changed.emit()
        self.b.changed.emit()
        return {'voice': entry, 'voices': self._combined_voices(self._speech_cfg().get('voice', ''))}

    def delete_voice(self, voice_id: str) -> dict:
        removed = self.voice_store().delete(voice_id)
        self._sync_provider_voices()
        if self.b.store.data['multimodal']['speech'].get('voice') == voice_id:
            self.b.store.data['multimodal']['speech']['voice'] = ''
        self.b.store.save()
        self.changed.emit()
        self.b.changed.emit()
        return {'removed': removed, 'voices': self._combined_voices(self._speech_cfg().get('voice', ''))}

    @Slot(str, str, str, bool, result=bool)
    def addVoiceFromWav(self, name: str, path_or_url: str, language: str = 'zh', set_default: bool = True) -> bool:
        try:
            local = QUrl(path_or_url).toLocalFile() if str(path_or_url).startswith('file:') else path_or_url
            self.add_voice_dict({'mode': 'wav', 'name': name, 'path': local, 'language': language, 'setDefault': set_default})
            self._last_error = ''
            self.changed.emit()
            return True
        except (ValueError, OSError, RuntimeError) as exc:
            self._last_error = str(exc)
            self.changed.emit()
            self.b.toast.emit(str(exc))
            return False

    @Slot(str, str, str, bool, result=bool)
    def importIrospk(self, name: str, path_or_url: str, language: str = 'zh', set_default: bool = True) -> bool:
        try:
            local = QUrl(path_or_url).toLocalFile() if str(path_or_url).startswith('file:') else path_or_url
            self.add_voice_dict({'mode': 'irospk', 'name': name, 'path': local, 'language': language, 'setDefault': set_default})
            self._last_error = ''
            self.changed.emit()
            return True
        except (ValueError, OSError, RuntimeError) as exc:
            self._last_error = str(exc)
            self.changed.emit()
            self.b.toast.emit(str(exc))
            return False

    @Slot(str, str, str, str, bool, result=bool)
    def addVoiceCaption(self, name: str, voice_caption: str, style_caption: str = '',
                        language: str = 'zh', set_default: bool = True) -> bool:
        try:
            self.add_voice_dict({
                'mode': 'voice_caption',
                'name': name,
                'voiceCaption': voice_caption,
                'styleCaption': style_caption,
                'language': language,
                'setDefault': set_default,
            })
            self._last_error = ''
            self.changed.emit()
            return True
        except (ValueError, OSError, RuntimeError) as exc:
            self._last_error = str(exc)
            self.changed.emit()
            self.b.toast.emit(str(exc))
            return False

    @Slot(str, result=bool)
    def deleteVoice(self, voice_id: str) -> bool:
        try:
            self.delete_voice(voice_id)
            self._last_error = ''
            self.changed.emit()
            return True
        except (ValueError, OSError, RuntimeError) as exc:
            self._last_error = str(exc)
            self.changed.emit()
            self.b.toast.emit(str(exc))
            return False

    @Slot(str, result=bool)
    def setDefaultVoice(self, voice_id: str) -> bool:
        return self.saveConfig(json.dumps({'voice': voice_id, 'activate': True}))

    def _resolve_base_url(self, iro_cfg: dict, speech_cfg: dict, *, cancelled: threading.Event | None = None) -> str:
        if iro_cfg['deployMode'] == 'url':
            return validate_server_url(iro_cfg['serverUrl'])
        return self.server.ensure_started(iro_cfg, speech_cfg, self.voice_store(), cancelled=cancelled)

    def synthesize_for_generation(
        self,
        provider: dict,
        model: str,
        text: str,
        options: dict,
        cancelled: threading.Event | None = None,
    ) -> dict:
        iro_cfg = normalize_irodori_config(provider.get('irodori'))
        speech_cfg = self._speech_cfg()
        voice_id = str(options.get('voice') or speech_cfg.get('voice') or '').strip()
        lang = str(options.get('lang') or speech_cfg.get('language') or 'zh').strip().lower()
        instructions = str(options.get('instructions') or '').strip()
        steps = options.get('steps', speech_cfg.get('steps'))
        speed = float(options.get('speed', speech_cfg.get('speed', 1.0)))
        fmt = str(options.get('format') or speech_cfg.get('format') or 'wav').strip().lower()
        if fmt not in IRODORI_FORMATS:
            fmt = 'wav'
        voice_entry = self.voice_store().get(voice_id) if voice_id else None

        self.server.begin_call()
        try:
            base_url = self._resolve_base_url(iro_cfg, {**speech_cfg, 'model': model, 'language': lang}, cancelled=cancelled)
            return self.client.synthesize(
                base_url,
                text,
                lang=lang,
                model_id=model,
                voice=voice_id,
                voice_entry=voice_entry,
                instructions=instructions,
                steps=steps if isinstance(steps, int) else None,
                speed=speed,
                response_format=fmt,
                cancelled=cancelled,
            )
        finally:
            self.server.end_call()

    def run_test(self, config: dict | None = None) -> dict:
        """Controlled connectivity check & optional short test synthesis."""
        opts = config if isinstance(config, dict) else {}
        check_only = bool(opts.get('checkOnly', False))
        iro_cfg = self._iro_cfg()
        speech_cfg = self._speech_cfg()
        lang = str(opts.get('lang') or speech_cfg.get('language') or 'zh').strip().lower()
        if lang not in IRODORI_LANGUAGES:
            raise ValueError('lang 须为 zh、ja 或 auto')
        voice_id = str(opts.get('voice') if 'voice' in opts else speech_cfg.get('voice', '')).strip()
        instructions = str(opts.get('instructions') or '').strip()
        model = str(opts.get('model') or speech_cfg.get('model') or IRODORI_DEFAULT_MODEL).strip()
        if model not in IRODORI_MODELS:
            model = IRODORI_DEFAULT_MODEL

        started = time.monotonic()
        base_url = self._resolve_base_url(iro_cfg, {**speech_cfg, 'model': model, 'language': lang})
        health = self.client.health(base_url, timeout=5.0)
        presets = []
        with suppress(ConnectionError, ValueError):
            presets = self.client.presets(base_url, timeout=5.0)
        self._last_health = health
        self._server_presets = presets
        self._last_error = ''

        result = {
            'ok': True,
            'healthy': True,
            'serverUrl': base_url,
            'deployMode': iro_cfg['deployMode'],
            'backend': health.get('backend', iro_cfg['backend']),
            'activeModel': health.get('active_model', model),
            'sampleRate': int(health.get('sample_rate') or 0),
            'presets': presets,
            'latencyMs': round((time.monotonic() - started) * 1000, 1),
        }
        if check_only:
            self._last_test = dict(result)
            self.changed.emit()
            return result

        default_text = (
            'こんにちは、Irodori-TTS の音声テストです。' if lang == 'ja'
            else '你好，这是 Irodori-TTS 本地语音合成测试。'
        )
        text = str(opts.get('text') or default_text).strip()
        if not text or len(text) > 1000:
            raise ValueError('测试文本需为 1–1000 字符')
        voice_entry = self.voice_store().get(voice_id) if voice_id else None
        synth = self.client.synthesize(
            base_url,
            text,
            lang=lang,
            model_id=model,
            voice=voice_id,
            voice_entry=voice_entry,
            instructions=instructions,
            steps=speech_cfg.get('steps'),
            speed=speech_cfg.get('speed', 1.0),
            response_format='wav',
        )
        previews_dir = self.voice_store().directory / 'previews'
        previews_dir.mkdir(parents=True, exist_ok=True)
        out_path = previews_dir / f'test-{secrets.token_hex(6)}.wav'
        out_path.write_bytes(synth['data'])
        result.update({
            'path': str(out_path),
            'url': QUrl.fromLocalFile(str(out_path)).toString(),
            'durationMs': synth['durationMs'],
            'latencyMs': synth['latencyMs'],
            'sampleRate': synth['sampleRate'] or result['sampleRate'],
            'model': model,
            'voice': voice_id,
            'lang': lang,
        })
        self._last_test = dict(result)
        self.changed.emit()
        return result

    @Slot(bool, str, str)
    def runTestAsync(self, check_only: bool = True, voice_id: str = '', text: str = '') -> None:
        if self._testing:
            return
        self._testing = True
        self._last_error = ''
        self.changed.emit()

        def worker():
            try:
                opts: dict = {'checkOnly': bool(check_only)}
                if voice_id:
                    opts['voice'] = voice_id
                if text:
                    opts['text'] = text
                return self.run_test(opts)
            except Exception as exc:
                return {'ok': False, 'healthy': False, 'error': str(exc)}

        def on_done(name, payload):
            if name != token:
                return
            self.b.jobDone.disconnect(on_done)
            self._testing = False
            val = payload.get('value') if payload.get('ok') else {'ok': False, 'error': str(payload.get('value', '测试失败'))}
            if not isinstance(val, dict):
                val = {'ok': False, 'error': str(val)}
            if not val.get('ok'):
                self._last_error = str(val.get('error') or '连接测试失败')
            self._last_test = dict(val)
            self.changed.emit()
            self.testFinished.emit(val)

        token = 'irodori-test:' + secrets.token_hex(6)
        self.b.jobDone.connect(on_done, Qt.ConnectionType.QueuedConnection)
        try:
            self.b._job(token, worker)
        except RuntimeError as exc:
            self.b.jobDone.disconnect(on_done)
            self._testing = False
            self._last_error = str(exc)
            self.changed.emit()

    def close(self) -> None:
        self.server.close()
