"""Irodori-TTS v5 local speech provider: managed `iro serve` hosting, HTTP client,
custom voice storage (.irospk / .wav / voice_caption), and expressive prosody guidance.
"""
from __future__ import annotations

from contextlib import suppress
from functools import cache
import copy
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
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import wave

from PySide6.QtCore import QObject, Property, Qt, QTimer, Signal, Slot, QUrl

from .multimodal_settings import (
    IRODORI_CAPABILITY,
    IRODORI_DECODERS,
    IRODORI_DEFAULT_MODEL,
    IRODORI_FORMATS,
    IRODORI_LANGUAGES,
    IRODORI_MODELS,
    IRODORI_PROVIDER_ID,
    IRODORI_SERVICE,
    is_irodori_provider,
    normalize as normalize_multimodal,
    validate_expressive_prompt_extra,
)
from .voice_models import voices_dir
from .windows_job import assign_subprocess

LOG = logging.getLogger(__name__)

IRODORI_DEPLOY_MODES = ('managed', 'url')
IRODORI_BACKENDS = ('cpu', 'cuda')
DEFAULT_SERVER_URL = 'http://127.0.0.1:7865'
DEFAULT_IDLE_UNLOAD_SECS = 300
MAX_WAV_BYTES = 32 * 1024 * 1024
MAX_IROSPK_BYTES = 16 * 1024 * 1024
IROSPK_MAGIC = b'IROSPK01'
IROSPK_MIN_BYTES = 24
MIN_REF_SECONDS = 3.0
MAX_REF_SECONDS = 30.0
STARTUP_TIMEOUT_SECS = 90.0
SYNTH_TIMEOUT_SECS = 120.0
MAX_PREVIEW_FILES = 5
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
IRO_BINARY_NAMES = ('iro.exe',) if os.name == 'nt' else ('iro',)

RF_SCHEDULE_BY_STEPS = {
    12: 'nonuniform12',
    14: 'nonuniform14',
    16: 'nonuniform16',
    18: 'nonuniform18',
    20: 'nonuniform20',
    24: 'nonuniform',
}

IRODORI_DEFAULTS = {
    'deployMode': 'managed',
    'binaryPath': '',
    'modelDir': '',
    'serverUrl': '',
    'serverUrlExplicit': False,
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

# Grounded verbatim in irodori-rs README.md, zh-train/README.md, and crates/iro-model/src/text.rs.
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
    {'tag': '<fast>...</fast>', 'kind': 'scope', 'labelZh': '加快语速', 'labelEn': 'Fast pace',
     'exampleZh': '<fast>快快快，车马上就要开了！</fast>',
     'exampleEn': '<fast>Hurry, the train is leaving!</fast>'},
    {'tag': '<slow>...</slow>', 'kind': 'scope', 'labelZh': '放慢语速', 'labelEn': 'Slow pace',
     'exampleZh': '<slow>夜深了，一切都安静下来。</slow>',
     'exampleEn': '<slow>Night fell, and everything went quiet.</slow>'},
    {'tag': '[giggle]', 'kind': 'paralinguistic', 'labelZh': '轻笑', 'labelEn': 'Giggle',
     'exampleZh': '[giggle] 没想到这么快就跑通了。',
     'exampleEn': '[giggle] That worked faster than expected.'},
    {'tag': '[soft breathy giggle]', 'kind': 'paralinguistic', 'labelZh': '气音轻笑', 'labelEn': 'Soft breathy giggle',
     'exampleZh': '[soft breathy giggle] 这是我们之间的小秘密哦。',
     'exampleEn': '[soft breathy giggle] That is our little secret.'},
    {'tag': '[happy]', 'kind': 'paralinguistic', 'labelZh': '开心明快', 'labelEn': 'Happy',
     'exampleZh': '[happy] 今天真是太顺利啦！',
     'exampleEn': '[happy] Everything went so smoothly today!'},
    {'tag': '[soft, gentle]', 'kind': 'paralinguistic', 'labelZh': '轻柔安抚', 'labelEn': 'Soft & gentle',
     'exampleZh': '[soft, gentle] 辛苦啦，先休息一会儿吧。',
     'exampleEn': '[soft, gentle] You worked hard; take a short break.'},
    {'tag': '[determined, dramatic]', 'kind': 'paralinguistic', 'labelZh': '坚定张力', 'labelEn': 'Determined & dramatic',
     'exampleZh': '[determined, dramatic] 无论遇到什么，我们都不会放弃。',
     'exampleEn': '[determined, dramatic] No matter what happens, we will not give up.'},
)


def build_expressive_prompt_guide(language: str = 'zh', extra: str = '') -> str:
    """Return concise Irodori-TTS expressive prosody guidance grounded in irodori-rs."""
    if language == 'en':
        base = (
            'Irodori-TTS Expressive Prosody Mode is enabled. When calling voice_gen:\n'
            '- Scope tags (always close tags cleanly; never nest): '
            '<whisper>...</whisper>, <soft>...</soft>, <emphasis>...</emphasis>, '
            '<fast>...</fast>, <slow>...</slow>.\n'
            '- Bracket paralinguistic / emotion cues (place right before the spoken phrase; never emit tag-only text): '
            '[giggle], [soft breathy giggle], [happy], [soft, gentle], [determined, dramatic].\n'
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
            '<emphasis>...</emphasis>（加重强调）、<fast>...</fast>（加快语速）、<slow>...</slow>（放慢语速）。\n'
            '- 副语言 / 情绪方括号提示（放在对应句子前，切勿只发空标签）：'
            '[giggle]（轻笑）、[soft breathy giggle]（气音轻笑）、[happy]（开心明快）、'
            '[soft, gentle]（轻柔安抚）、[determined, dramatic]（坚定张力）。\n'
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


def _is_link_or_junction(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
    except OSError:
        return True
    isjunction = getattr(os.path, 'isjunction', None)
    if isjunction is not None:
        try:
            if isjunction(str(path)):
                return True
        except OSError:
            return True
    return False


def _has_symlink_or_junction_ancestor(path: Path) -> bool:
    """Reject symlinks and Windows junctions on the target or any ancestor directory."""
    # On macOS, /var, /tmp and /etc are standard OS symlinks to /private/*.
    macos_system_links = {Path('/var'), Path('/tmp'), Path('/etc')} if sys.platform == 'darwin' else set()
    for candidate in (path, *path.parents):
        if candidate in macos_system_links:
            continue
        if _is_link_or_junction(candidate):
            return True
    return False


def _validate_local_path(raw: str, *, expect_file: bool = False, expect_dir: bool = False, label: str = '路径') -> Path:
    if not isinstance(raw, str) or not raw.strip() or '\0' in raw or any(ord(c) < 32 for c in raw):
        raise ValueError(f'{label}无效 / Invalid path')
    text = raw.strip()
    if text.startswith(('\\\\', '//')):
        raise ValueError(f'{label}必须为本机绝对路径，不能使用网络路径 / Local absolute path required')
    path = Path(text).expanduser()
    if not path.is_absolute():
        raise ValueError(f'{label}必须为本机绝对路径 / Local absolute path required')
    # Model roots may be redirected. Standalone imports keep strict file validation.
    if not expect_dir and _has_symlink_or_junction_ancestor(path):
        raise ValueError(f'{label}及其上级目录不能包含符号链接或目录联接 / Symlinks and junctions are not permitted')
    resolved = path.resolve()
    if str(resolved).startswith(('\\\\', '//')):
        raise ValueError(f'{label}必须为本机路径 / Local path required')
    if expect_file and not resolved.is_file():
        raise ValueError(f'找不到文件：{resolved}')
    if expect_dir and not resolved.is_dir():
        raise ValueError(f'找不到目录：{resolved}')
    return resolved


def _is_allowed_iro_binary_name(path: Path) -> bool:
    if os.name == 'nt':
        return path.name.lower() == 'iro.exe'
    return path.name == 'iro'


def _validate_iro_binary_path(raw: str) -> Path:
    resolved = _validate_local_path(raw, expect_file=True, label='iro 可执行文件')
    if not _is_allowed_iro_binary_name(resolved):
        expected = 'iro.exe' if os.name == 'nt' else 'iro'
        raise ValueError(
            f'iro 可执行文件名必须严格为 {expected}，禁止指定脚本或其他程序 / '
            f'Binary filename must be exactly {expected}'
        )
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


IRODORI_NOT_READY = (
    'Irodori-TTS 外部服务尚未配置完成：请先配置本机 iro 可执行文件与完整模型目录，'
    '或填写已运行的外部 iro serve 服务地址；如需一键本地语音，请在本地能力管理中安装「Haidass Irodori-TTS v5」。'
)


def is_irodori_url_ready(cfg: dict) -> bool:
    if cfg.get('deployMode') != 'url' or not cfg.get('serverUrlExplicit'):
        return False
    try:
        validate_server_url(cfg.get('serverUrl', ''))
    except ValueError:
        return False
    return True


def is_irodori_config_ready(cfg: dict, discovered=None) -> bool:
    if cfg.get('deployMode') == 'url':
        return is_irodori_url_ready(cfg)
    if discovered is None:
        discovered = inspect_model_dir(cfg.get('modelDir', ''), cfg.get('binaryPath', ''))
    return bool(discovered.get('ready'))


def _require_external_url(cfg: dict) -> None:
    if cfg['deployMode'] == 'url' and not is_irodori_url_ready(cfg):
        raise ValueError('请先填写正在运行的外部 Irodori-TTS（iro serve）服务地址')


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
            explicit = raw.get('serverUrlExplicit')
            parsed = urllib.parse.urlsplit(result['serverUrl'])
            endpoint = (parsed.scheme.lower(), (parsed.hostname or '').lower(), parsed.port, parsed.path.rstrip('/'))
            legacy_default = endpoint == ('http', '127.0.0.1', 7865, '')
            result['serverUrlExplicit'] = explicit if isinstance(explicit, bool) else not legacy_default
        except ValueError:
            pass
    if raw.get('backend') in IRODORI_BACKENDS:
        result['backend'] = raw['backend']
    if isinstance(raw.get('lowRam'), bool):
        result['lowRam'] = raw['lowRam']
    idle = raw.get('idleUnloadSecs')
    if type(idle) is int and 0 <= idle <= 86400:
        result['idleUnloadSecs'] = idle
    # Optional saved Irodori-only speech defaults when another speech provider is active.
    if raw.get('language') in IRODORI_LANGUAGES:
        result['language'] = raw['language']
    if raw.get('model') in IRODORI_MODELS:
        result['model'] = raw['model']
    steps = raw.get('steps')
    if type(steps) is int and 1 <= steps <= 64:
        result['steps'] = steps
    if raw.get('decoder') in IRODORI_DECODERS:
        result['decoder'] = raw['decoder']
    if isinstance(raw.get('expressivePromptEnabled'), bool):
        result['expressivePromptEnabled'] = raw['expressivePromptEnabled']
    if isinstance(raw.get('expressivePromptExtra'), str):
        with suppress(ValueError):
            result['expressivePromptExtra'] = validate_expressive_prompt_extra(raw['expressivePromptExtra'])
    if isinstance(raw.get('voice'), str) and len(raw['voice']) <= 200 and not any(ord(c) < 32 for c in raw['voice']):
        result['voice'] = raw['voice'].strip()
    if raw.get('format') in IRODORI_FORMATS:
        result['format'] = raw['format']
    sp = raw.get('speed')
    if type(sp) in (int, float) and math.isfinite(sp) and 0.5 <= sp <= 2.0:
        result['speed'] = float(sp)
    return result


def _library_roots(profile=None, root=None):
    from .data_location import resolve_data_location
    from .local_capabilities import library_root
    from .platform_support import data_directory

    profile = Path(profile or resolve_data_location().directory)
    roots = [Path(root) if root else library_root(profile), profile / 'local-capabilities']
    if not os.environ.get('UMEKO_DATA_DIR'):
        roots.append(data_directory().parent / 'local-capabilities')
    return tuple(dict.fromkeys(roots))


def inspect_model_dir(model_dir: str = '', binary_path: str = '', *, profile=None, root=None, catalog=None) -> dict:
    """An explicit directory is exclusive. Otherwise prefer the active library per asset."""
    warnings = []
    diagnostics = []

    def warn(message, template, *args, **metadata):
        if message not in warnings:
            warnings.append(message)
            diagnostics.append({'template': template, 'args': [str(arg) for arg in args], **metadata})

    bases = (model_dir,) if model_dir else _library_roots(profile, root)
    found = _empty_discovery()
    for raw in bases:
        try:
            base = _validate_local_path(str(raw), expect_dir=True, label='Irodori 模型目录')
        except (ValueError, OSError, RuntimeError) as exc:
            if raw == bases[0]:
                warn(str(exc), '无法访问 Irodori 模型目录：%1', raw)
            continue
        for key, value in _inspect_base(base, warn, catalog or {}).items():
            if not found.get(key):
                found[key] = value

    if binary_path:
        found['binary'] = ''
        try:
            found['binary'] = str(_validate_iro_binary_path(binary_path))
        except (ValueError, OSError, RuntimeError) as exc:
            warn(str(exc), '找不到有效的 iro 可执行文件：%1', binary_path)
    elif not found['binary']:
        for name in IRO_BINARY_NAMES:
            if on_path := shutil.which(name):
                try:
                    found['binary'] = str(_validate_iro_binary_path(on_path))
                    break
                except (ValueError, OSError, RuntimeError) as exc:
                    warn(str(exc), '找不到有效的 iro 可执行文件：%1', on_path)

    missing = [key for key in ('binary', 'codec', 'tokenizer') if not found[key]]
    if not any(found[key] for key in ('zhMf', 'zhRf', 'jaMf', 'jaRf')):
        missing.append('model.safetensors')
    if missing:
        detail = ', '.join(missing)
        warn(f"Missing or invalid files in {bases[0]}: {detail}",
             '请检查 Irodori 目录 %1，以下文件缺失、为空或不可用：%2', bases[0], detail, missingItems=missing)
    found['diagnostics'] = diagnostics
    found['ready'] = not missing
    found['discoveryWarning'] = '\n'.join(warnings)
    return found


def _empty_discovery():
    return {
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


def _inspect_base(base, warn, catalog):
    from .app_about import version_key

    found = _empty_discovery()

    # Resolve the trusted root once. Never follow a redirected child, even
    # when a link points to a directory whose expected marker is absent.
    @cache
    def safe(path):
        if path == base:
            return True
        if not path.is_relative_to(base) or not safe(path.parent):
            return False
        try:
            if _is_link_or_junction(path):
                warn(f'Unsafe link: {path}', '请移除目录内的链接：%1', path)
                return False
            if not path.resolve(strict=True).is_relative_to(base):
                warn(f'Outside model directory: {path}', '路径超出模型目录：%1', path)
                return False
            return True
        except FileNotFoundError:
            return False
        except (ValueError, OSError, RuntimeError) as exc:
            warn(f'{path}: {exc}', '无法访问路径：%1', path)
        return False

    def valid_file(path):
        try:
            size = path.stat().st_size
            if not path.is_file() or not size:
                return False
            with path.open('rb') as stream:
                if not stream.read(1):
                    return False
            # A selected directory may itself be the managed asset leaf.
            relative = path.parts[-5:]
            if len(relative) != 5 or relative[0].lower() != 'weights' or relative[3].lower() != 'all':
                return True
            if relative[1] in ('irodori-zh', 'irodori-ja') and path.name != 'model.safetensors':
                return True
            row = catalog.get(path.parent)
            if row:
                expected = (row.get('source') or {}).get('bytes')
                if row.get('state') != 'installed' or (expected and size != expected):
                    return False
            # Native installs record per-file sizes and mark failed verification.
            if (path.parent / 'asset.invalid').exists():
                return False
            metadata = path.parent / 'asset.json'
            if not metadata.exists():
                return True
            if not safe(metadata) or not metadata.is_file() or metadata.stat().st_size > 8 * 1024 * 1024:
                return False
            saved = json.loads(metadata.read_text(encoding='utf-8'))
            return (saved['id'] == relative[1] and saved['version'] == relative[2]
                    and saved['files'][path.name]['bytes'] == size)
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def pick_file(base, candidates):
        for rel in candidates:
            path = base / rel
            if safe(path) and valid_file(path):
                return str(path)
        return ''

    def pick_dir(candidates, markers, match=any):
        for rel in candidates:
            directory = base / rel
            if match(pick_file(directory, (marker,)) for marker in markers):
                return str(directory)
        return ''

    def managed(asset, filename):
        folder = base / 'weights' / ('irodori-' + asset)
        if not safe(folder):
            return ()
        try:
            versions = sorted((v for v in folder.iterdir() if version_key(v.name)),
                              key=lambda v: version_key(v.name), reverse=True)
        except OSError as exc:
            warn(f'{folder}: {exc}', '无法访问路径：%1', folder)
            return ()
        return tuple(v / 'all' / filename for v in versions)

    def clones(*suffixes, filename='model.safetensors'):
        return tuple(f'{prefix}Irodori-TTS-v5-Small-{suffix}/{filename}'
                     for suffix in suffixes for prefix in ('', 'models/'))

    binary = pick_file(base, (prefix + name for prefix in ('', 'bin/', 'target/release/', 'target-cpu/release/')
                              for name in IRO_BINARY_NAMES))
    if binary:
        try:
            found['binary'] = str(_validate_iro_binary_path(binary))
        except (ValueError, OSError, RuntimeError) as exc:
            warn(str(exc), '找不到有效的 iro 可执行文件：%1', binary)

    found['zhMf'] = pick_file(base, (
        'Irodori-TTS-v5-Small-ZH-MF/model.safetensors',
        'models/Irodori-TTS-v5-Small-ZH-MF/model.safetensors',
        'zh-mf/model.safetensors',
        'models/zh-mf/model.safetensors',
        'irodori-v5-zh-mf.safetensors',
    ))
    found['zhRf'] = pick_file(base, (
        *managed('zh', 'model.safetensors'), *clones('ZH'),
        'Irodori-TTS-v5-Small-ZH-RF/model.safetensors',
        'models/Irodori-TTS-v5-Small-ZH-RF/model.safetensors',
        'zh-rf/model.safetensors',
        'models/zh-rf/model.safetensors',
        'irodori-v5-zh-rf.safetensors',
    ))
    found['jaMf'] = pick_file(base, (
        *managed('ja', 'model.safetensors'), *clones('JA-MF'),
        'Irodori-TTS-v5-Small-MF/model.safetensors',
        'models/Irodori-TTS-v5-Small-MF/model.safetensors',
        'ja-mf/model.safetensors',
        'mf/model.safetensors',
        'models/mf/model.safetensors',
    ))
    found['jaRf'] = pick_file(base, (
        *clones('JA-RF', 'JA'),
        'Irodori-TTS-v5-Small/model.safetensors',
        'models/Irodori-TTS-v5-Small/model.safetensors',
        'ja-rf/model.safetensors',
        'rf/model.safetensors',
        'models/rf/model.safetensors',
    ))
    if checkpoint := pick_file(base, ('model.safetensors',)):
        tags = re.split(r'[^a-z0-9]+', base.name.lower())
        key = ('zh' if 'zh' in tags else 'ja') + ('Mf' if 'mf' in tags else 'Rf')
        if base.name.lower() == 'all' and base.parent.parent.parent.name.lower() == 'weights':
            asset = base.parents[1].name.lower()
            key = {'irodori-zh': 'zhRf', 'irodori-ja': 'jaMf'}.get(asset, key)
        found[key] = found[key] or checkpoint
    found['codec'] = pick_file(base, (
        *managed('codec', 'weights.pth'),
        'Semantic-DACVAE-Japanese-32dim/weights.pth',
        'models/Semantic-DACVAE-Japanese-32dim/weights.pth',
        'codec/weights.pth',
        'models/codec/weights.pth',
        'weights.pth',
    ))
    found['tokenizer'] = pick_dir((
        *managed('tokenizer', ''),
        *clones('ZH', 'ZH-RF', 'JA', 'JA-RF', 'JA-MF', filename='tokenizer'),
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
    # Fast-Decoder 24k requires exported safetensors + JSON config (not raw weights.pth).
    found['fastDecoder'] = pick_dir((
        'fast-decoder',
        'models/fast-decoder',
        'Semantic-DACVAE-Japanese-32dim-Fast-Decoder',
        'models/Semantic-DACVAE-Japanese-32dim-Fast-Decoder',
        'fast-decoder-24k',
        'models/fast-decoder-24k',
    ), ('fast_decoder.safetensors', 'fast_decoder_config.json'), match=all)
    found['distilledDecoder'] = pick_dir((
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
    return found


def inspect_wav_file(path: Path) -> dict:
    """Validate local WAV reference audio: regular file, <= 32 MiB, PCM WAV, 3–30 s."""
    resolved = _validate_local_path(str(path), expect_file=True, label='参考 WAV 文件')
    size = resolved.stat().st_size
    if not 44 < size <= MAX_WAV_BYTES:
        raise ValueError('参考 WAV 文件大小需在 32 MB 以内且非空 / Reference WAV must be non-empty and <= 32 MB')
    try:
        with wave.open(str(resolved), 'rb') as wf:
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


def _validate_irospk_bytes(path: Path) -> int:
    size = path.stat().st_size
    if not IROSPK_MIN_BYTES <= size <= MAX_IROSPK_BYTES:
        raise ValueError('.irospk 音色包文件大小无效（需为 24 B – 16 MB） / Invalid .irospk file size')
    with open(path, 'rb') as fh:
        header = fh.read(len(IROSPK_MAGIC))
    if header != IROSPK_MAGIC:
        raise ValueError('无效的 .irospk 音色包文件（缺少 IROSPK01 文件头） / Invalid .irospk voice pack header')
    return size


def _wav_duration_ms(wav_bytes: bytes) -> int:
    try:
        with wave.open(io.BytesIO(wav_bytes), 'rb') as wf:
            rate = max(1, wf.getframerate())
            return round(wf.getnframes() * 1000 / rate)
    except (wave.Error, EOFError, OSError):
        return max(0, round(len(wav_bytes) * 8 / 64))


def _prune_old_previews(previews_dir: Path, keep: int = MAX_PREVIEW_FILES) -> None:
    try:
        files = [p for p in previews_dir.glob('test-*.wav') if p.is_file()]
        if len(files) <= keep:
            return
        files.sort(key=lambda p: p.stat().st_mtime_ns, reverse=True)
        for stale in files[keep:]:
            with suppress(OSError):
                stale.unlink(missing_ok=True)
    except OSError:
        pass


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
    lang = IRODORI_MODEL_MAP.get(model_id, {}).get('language', language)
    prefix = 'ja' if lang == 'ja' else 'zh'
    return discovered.get(prefix + 'Mf', ''), discovered.get(prefix + 'Rf', '')


def _effective_flow_for_checkpoints(model_id: str, has_mf: bool, has_rf: bool) -> str:
    spec = IRODORI_MODEL_MAP.get(model_id, IRODORI_MODEL_MAP[IRODORI_DEFAULT_MODEL])
    if spec['flow'] == 'mf':
        if has_mf:
            return 'mf'
        if has_rf:
            return 'rf'
        return 'mf'
    if has_rf:
        return 'rf'
    if has_mf:
        return 'mf'
    return 'rf'


def _serve_model_id(model_id: str, backend: str, steps: int | None, has_mf: bool, has_rf: bool) -> str:
    flow = _effective_flow_for_checkpoints(model_id, has_mf, has_rf)
    is_cpu = backend == 'cpu'
    if flow == 'mf':
        eff_steps = steps if isinstance(steps, int) and 1 <= steps <= 64 else 6
        if eff_steps <= 4:
            return 'mf4-vnni' if is_cpu else 'mf4'
        if eff_steps >= 8:
            return 'mf8-vnni' if is_cpu else 'mf8-g64'
        return 'mf6-vnni' if is_cpu else 'mf6-g64'
    eff_steps = steps if isinstance(steps, int) and 1 <= steps <= 64 else 16
    if eff_steps <= 14 and is_cpu:
        return 'rf14-ab2-vnni'
    if eff_steps <= 16:
        return 'rf16-nonuniform-vnni' if is_cpu else 'rf16-nonuniform-g64'
    if eff_steps <= 20:
        return 'rf20-nonuniform-vnni' if is_cpu else 'rf20-nonuniform-g64'
    return 'rf24-nonuniform-vnni' if is_cpu else 'rf24-nonuniform-g64'


def resolve_sampling_params(
    model_id: str,
    lang: str,
    steps: int | None,
    *,
    effective_flow: str = '',
) -> tuple[int | None, str, str]:
    """Compute `(effective_steps, mf_schedule, t_schedule_mode)` for `/api/synth`."""
    spec = IRODORI_MODEL_MAP.get(model_id, IRODORI_MODEL_MAP[IRODORI_DEFAULT_MODEL])
    flow = effective_flow if effective_flow in ('mf', 'rf') else spec['flow']
    eff_steps = steps if (isinstance(steps, int) and 1 <= steps <= 64) else None

    # Avoid forwarding MF-only step counts (e.g. 4/6/8) to an RF-only fallback engine and vice versa.
    if flow != spec['flow']:
        if spec['flow'] == 'mf' and flow == 'rf' and (eff_steps is None or eff_steps <= 8):
            eff_steps = None
        elif spec['flow'] == 'rf' and flow == 'mf' and (eff_steps is None or eff_steps >= 12):
            eff_steps = None

    if flow == 'mf':
        is_ja = (lang == 'ja') or (lang == 'auto' and spec['language'] == 'ja')
        if is_ja:
            mf_schedule = 'linear' if (eff_steps is not None and eff_steps <= 4) else 'gentle'
        else:
            mf_schedule = 'linear'
        return eff_steps, mf_schedule, ''

    t_schedule = RF_SCHEDULE_BY_STEPS.get(eff_steps, '') if eff_steps is not None else ''
    return eff_steps, '', t_schedule


class _IrodoriHttpError(ValueError):
    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail
        super().__init__(f'Irodori-TTS HTTP {status_code}: {detail}')


def _is_preset_missing_error(detail: str) -> bool:
    low = (detail or '').lower()
    return ('未找到角色音色预设' in detail) or ('preset not found' in low) or ('unknown preset' in low)


def _run_cancellable_pack_speaker(
    cmd: list[str],
    out_path: Path,
    *,
    timeout: float = 120.0,
    cancelled: threading.Event | None = None,
) -> None:
    env = {k: v for k, v in os.environ.items() if k not in ('UMEKO_OBS_URL', 'UMEKO_LOG_FILE', 'TTS_DATA_DIR')}
    with subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        creationflags=CREATE_NO_WINDOW,
    ) as child:
        assign_subprocess(child)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if cancelled is not None and cancelled.is_set():
                child.kill()
                child.communicate()
                out_path.unlink(missing_ok=True)
                raise ValueError('已取消 / Cancelled')
            try:
                out, err = child.communicate(timeout=0.25)
                if child.returncode != 0 or not out_path.is_file() or out_path.stat().st_size == 0:
                    out_path.unlink(missing_ok=True)
                    detail = (err or out or b'').decode('utf-8', 'replace').strip()[-300:]
                    raise ValueError(f'iro pack-speaker 打包音色失败：{detail or f"exit {child.returncode}"}')
                _validate_irospk_bytes(out_path)
                return
            except subprocess.TimeoutExpired:
                continue
        child.kill()
        child.communicate()
        out_path.unlink(missing_ok=True)
        raise ValueError('iro pack-speaker 打包超时，请稍后重试 / pack-speaker timed out')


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

    def commit_entry(self, entry: dict) -> dict:
        with self._lock:
            rows = self._read_unlocked()
            rows.append(entry)
            self._write_unlocked(rows)
        return copy.deepcopy(entry)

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
        return self.commit_entry(entry)

    def add_from_irospk(self, name: str, source_path: str | Path, *, language: str = 'zh') -> dict:
        clean_name = self._validate_name(name)
        lang = self._validate_lang(language)
        src = _validate_local_path(str(source_path), expect_file=True, label='.irospk 音色包')
        if src.suffix.lower() != '.irospk':
            raise ValueError('请选择扩展名为 .irospk 的音色包文件 / File must have .irospk extension')
        size = _validate_irospk_bytes(src)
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
        return self.commit_entry(entry)

    def prepare_wav_enrollment(
        self,
        name: str,
        wav_path: str | Path,
        *,
        language: str = 'zh',
        binary_path: str = '',
        codec_path: str = '',
    ) -> dict:
        """Main-thread validation for WAV voice enrollment (returns a self-contained worker plan)."""
        clean_name = self._validate_name(name)
        lang = self._validate_lang(language)
        src = _validate_local_path(str(wav_path), expect_file=True, label='参考 WAV 音频')
        if src.suffix.lower() != '.wav':
            raise ValueError('参考音频必须为 .wav 文件 / Reference audio must be a .wav file')
        info = inspect_wav_file(src)
        bin_file = ''
        codec_file = ''
        if binary_path and codec_path:
            bin_file = str(_validate_iro_binary_path(binary_path))
            codec_file = str(_validate_local_path(codec_path, expect_file=True, label='DACVAE 编解码器'))
        return {
            'voiceId': 'iro_wav_' + secrets.token_hex(6),
            'name': clean_name,
            'language': lang,
            'sourcePath': str(src),
            'durationSec': info['durationSec'],
            'binaryPath': bin_file,
            'codecPath': codec_file,
            'directory': str(self.directory),
        }

    @staticmethod
    def execute_wav_enrollment(plan: dict, *, cancelled: threading.Event | None = None) -> dict:
        """Pure worker-safe step: pack to `.irospk` via `iro pack-speaker` or copy WAV."""
        directory = Path(plan['directory'])
        directory.mkdir(parents=True, exist_ok=True)
        voice_id = plan['voiceId']
        src = Path(plan['sourcePath'])
        packed = False
        filename = f'{voice_id}.wav'
        dest = directory / filename

        if plan.get('binaryPath') and plan.get('codecPath'):
            spk_name = f'{voice_id}.irospk'
            spk_dest = directory / spk_name
            cmd = [
                plan['binaryPath'],
                'pack-speaker',
                '--codec', plan['codecPath'],
                '--ref-wav', str(src),
                '--name', plan['name'],
                '--max-ref-seconds', '30.0',
                '-o', str(spk_dest),
            ]
            _run_cancellable_pack_speaker(cmd, spk_dest, timeout=120.0, cancelled=cancelled)
            packed = True
            filename = spk_name
            dest = spk_dest
        else:
            shutil.copyfile(src, dest)

        return {
            'id': voice_id,
            'name': plan['name'],
            'nameZh': plan['name'],
            'mode': 'irospk' if packed else 'wav',
            'language': plan['language'],
            'filename': filename,
            'filePath': str(dest),
            'bytes': dest.stat().st_size,
            'durationSec': plan['durationSec'],
            'packedFromWav': packed,
            'createdAt': int(time.time()),
        }

    def add_from_wav(
        self,
        name: str,
        wav_path: str | Path,
        *,
        language: str = 'zh',
        binary_path: str = '',
        codec_path: str = '',
    ) -> dict:
        """Enroll a 3-30 s WAV reference (no transcript required)."""
        plan = self.prepare_wav_enrollment(
            name, wav_path, language=language, binary_path=binary_path, codec_path=codec_path,
        )
        entry = self.execute_wav_enrollment(plan)
        return self.commit_entry(entry)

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

    def write_presets_json(self, output_path: Path) -> tuple[Path | None, frozenset[str]]:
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
            return None, frozenset()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(presets, ensure_ascii=False, indent=2), encoding='utf-8')
        return output_path, frozenset(presets.keys())


class IrodoriTtsClient:
    """HTTP client for `iro serve` (/health, /api/status, /api/presets, /api/model, /api/upload-ref, /api/synth, /v1/audio/speech)."""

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
            raise _IrodoriHttpError(exc.code, detail or str(exc.reason)) from exc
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
        seed: int | None = None,
        auto_qc: bool = False,
        effective_flow: str = '',
        preloaded_preset_ids: frozenset[str] | set[str] = frozenset(),
        cancelled: threading.Event | None = None,
        timeout: float = SYNTH_TIMEOUT_SECS,
    ) -> dict:
        base = validate_server_url(base_url)
        clean_lang = lang if lang in IRODORI_LANGUAGES else 'auto'
        clean_fmt = response_format if response_format in IRODORI_FORMATS else 'wav'
        clamped_speed = max(0.5, min(2.0, float(speed or 1.0)))
        duration_scale = max(0.5, min(2.0, 1.0 / clamped_speed))
        eff_steps, mf_schedule, t_schedule_mode = resolve_sampling_params(
            model_id, clean_lang, steps, effective_flow=effective_flow,
        )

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
                entry_id = voice_entry.get('id', '')
                if entry_id and entry_id in preloaded_preset_ids:
                    preset_id = entry_id
                else:
                    preset_id = self.upload_reference(base, uploaded_file, voice_entry.get('name', ''))
        elif voice and voice != 'default':
            preset_id = voice
        else:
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
            if eff_steps is not None:
                payload['steps'] = eff_steps
            if mf_schedule:
                payload['mf_schedule'] = mf_schedule
            if t_schedule_mode:
                payload['t_schedule_mode'] = t_schedule_mode
            if isinstance(seed, int) and seed >= 0:
                payload['seed'] = seed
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
        except _IrodoriHttpError as exc:
            # Re-upload once ONLY when the server reports HTTP 400 preset-not-found (e.g. after server restart).
            if uploaded_file is not None and exc.status_code == 400 and _is_preset_missing_error(exc.detail):
                preset_id = self.upload_reference(base, uploaded_file, voice_entry.get('name', ''), force=True)
                raw, headers = self._request(
                    f'{base}/api/synth',
                    method='POST',
                    data=json.dumps(build_payload(preset_id), ensure_ascii=False).encode('utf-8'),
                    headers={'Content-Type': 'application/json'},
                    timeout=timeout,
                    cancelled=cancelled,
                )
            elif exc.status_code == 404:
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
                if isinstance(seed, int) and seed >= 0:
                    oa_payload['seed'] = seed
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
    """Managed `iro serve` process host with serialized startup, CREATE_NO_WINDOW, Job Object cleanup,
    dynamic loopback port, `/health` readiness wait, hot model switch (`/api/model`), and `--idle-unload-secs`."""

    def __init__(self, profile_dir: Path, client: IrodoriTtsClient):
        self.profile_dir = Path(profile_dir)
        self.client = client
        self._lock = threading.Lock()
        self._start_lock = threading.Lock()
        self._process: subprocess.Popen | None = None
        self._port: int = 0
        self._base_sig: tuple | None = None
        self._active_serve_model: str = ''
        self._preloaded_preset_ids: frozenset[str] = frozenset()
        self._log_file = None
        self._log_path = self.profile_dir / 'logs' / 'irodori-tts.log'
        self._active_calls = 0
        self._call_paths = {}
        self.asset_catalog = {}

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
    def preloaded_preset_ids(self) -> frozenset[str]:
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                return self._preloaded_preset_ids
            return frozenset()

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
            self._call_paths.pop(threading.get_ident(), None)
            self._active_calls = max(0, self._active_calls - 1)

    def active_paths(self):
        with self._lock:
            paths = set().union(*self._call_paths.values())
            return paths, self._active_calls > len(self._call_paths)

    def bind_call_paths(self, paths):
        with self._lock:
            self._call_paths[threading.get_ident()] = tuple(path for path in paths if path)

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
        binary = str(_validate_iro_binary_path(binary))
        codec = discovered.get('codec', '')
        tokenizer = discovered.get('tokenizer', '')
        if not codec:
            raise ValueError('模型目录中缺少 DACVAE 编解码器（Semantic-DACVAE-Japanese-32dim/weights.pth）')
        if not tokenizer:
            raise ValueError('模型目录中缺少 tokenizer 目录（需包含 tokenizer.json）')
        language = speech_cfg.get('language') or 'zh'
        model_id = speech_cfg.get('model') or f'irodori-v5-{language}-mf'
        steps = speech_cfg.get('steps')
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

    def _stop_if_current(self, proc: subprocess.Popen) -> None:
        with self._lock:
            if self._process is proc:
                self._stop_unlocked()
                return
        # If superseded externally, ensure this orphaned proc is terminated cleanly without touching self._process.
        if proc.poll() is None:
            with suppress(OSError):
                proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                with suppress(OSError):
                    proc.kill()
                with suppress(subprocess.TimeoutExpired, OSError):
                    proc.wait(timeout=1.0)

    def ensure_started(
        self,
        iro_cfg: dict,
        speech_cfg: dict,
        voice_store: IrodoriVoiceStore | None = None,
        *,
        discovered: dict | None = None,
        timeout: float = STARTUP_TIMEOUT_SECS,
        cancelled: threading.Event | None = None,
    ) -> str:
        # Serialize startup across spawn + /health wait so concurrent callers share one server instance.
        with self._start_lock:
            if cancelled is not None and cancelled.is_set():
                raise ConnectionError('Irodori-TTS 启动已取消')
            if discovered is None:
                discovered = inspect_model_dir(iro_cfg.get('modelDir', ''), iro_cfg.get('binaryPath', ''),
                                               profile=self.profile_dir, catalog=self.asset_catalog)
            language = speech_cfg.get('language') or 'zh'
            model_id = speech_cfg.get('model') or f'irodori-v5-{language}-mf'
            steps = speech_cfg.get('steps')
            mf_ckpt, rf_ckpt = _select_checkpoints_for_model(discovered, model_id, language)
            backend = iro_cfg.get('backend', 'cpu')
            serve_model = _serve_model_id(model_id, backend, steps, bool(mf_ckpt), bool(rf_ckpt))
            base_sig = (
                discovered.get('binary', ''),
                mf_ckpt,
                rf_ckpt,
                discovered.get('codec', ''),
                discovered.get('tokenizer', ''),
                discovered.get('fastDecoder', ''),
                discovered.get('distilledDecoder', ''),
                discovered.get('zhDict', ''),
                backend,
                bool(iro_cfg.get('lowRam', True)),
                int(iro_cfg.get('idleUnloadSecs', DEFAULT_IDLE_UNLOAD_SECS)),
                speech_cfg.get('decoder', 'fast-24k'),
            )

            existing_url = ''
            same_base = False
            active_model = ''
            with self._lock:
                if self._process is not None and self._process.poll() is None and self._port:
                    existing_url = f'http://127.0.0.1:{self._port}'
                    same_base = (self._base_sig == base_sig)
                    active_model = self._active_serve_model

            if existing_url and same_base:
                try:
                    self.client.health(existing_url, timeout=2.0)
                    if active_model == serve_model:
                        return existing_url
                    # Hot-switch model on running server via POST /api/model when base checkpoints match.
                    try:
                        self.client.switch_model(existing_url, serve_model, timeout=min(60.0, timeout))
                        with self._lock:
                            if self._base_sig == base_sig and self._process is not None and self._process.poll() is None:
                                self._active_serve_model = serve_model
                        return existing_url
                    except (ConnectionError, ValueError):
                        pass
                except (ConnectionError, ValueError):
                    pass

            with self._lock:
                self._stop_unlocked()
                port = _free_loopback_port()
                presets_json = None
                preloaded_ids: frozenset[str] = frozenset()
                if voice_store is not None:
                    presets_json, preloaded_ids = voice_store.write_presets_json(
                        self.profile_dir / 'cache' / 'irodori-presets.json'
                    )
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
                self._base_sig = base_sig
                self._active_serve_model = serve_model
                self._preloaded_preset_ids = preloaded_ids
                url = f'http://127.0.0.1:{port}'

            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if cancelled is not None and cancelled.is_set():
                    self._stop_if_current(proc)
                    raise ConnectionError('Irodori-TTS 启动已取消')
                with self._lock:
                    still_mine = (self._process is proc)
                if not still_mine:
                    self._stop_if_current(proc)
                    raise ConnectionError('Irodori-TTS 启动已被停止')
                if proc.poll() is not None:
                    tail = self._tail_log()
                    self._stop_if_current(proc)
                    raise ValueError(f'iro serve 启动后异常退出（code={proc.returncode}）：{tail}')
                try:
                    self.client.health(url, timeout=1.5)
                    return url
                except (ConnectionError, ValueError):
                    time.sleep(0.15)
            tail = self._tail_log()
            self._stop_if_current(proc)
            raise ValueError(f'等待 iro serve 就绪超时（{int(timeout)}s）：{tail}')

    def _stop_unlocked(self) -> None:
        proc = self._process
        old_url = f'http://127.0.0.1:{self._port}' if self._port else ''
        self._process = None
        self._port = 0
        self._base_sig = None
        self._active_serve_model = ''
        self._preloaded_preset_ids = frozenset()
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
        'presetId': IRODORI_SERVICE,
        'pluginId': IRODORI_SERVICE,
        'localCapability': IRODORI_CAPABILITY,
        'generationCapabilities': ['speech'],
        'generationModels': list(IRODORI_MODELS),
        'models': [],
        'baseUrl': cfg['serverUrl'] if cfg['deployMode'] == 'url' else '',
        'key': '',
        'proxy': (existing or {}).get('proxy', {'mode': 'direct', 'url': ''}),
        'irodori': cfg,
        'speechVoiceLists': voice_lists,
    }
    return base


class IrodoriTtsService(QObject):
    """Qt + Agent service managing Irodori-TTS configuration, process hosting, voices, and async jobs."""

    changed = Signal()
    testFinished = Signal('QVariantMap')
    voiceAdded = Signal(bool, str)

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
        self._pi_restart_pending: bool = False
        self._pi_restart_timer = QTimer(self)
        self._pi_restart_timer.setInterval(250)
        self._pi_restart_timer.timeout.connect(self._flush_deferred_pi_restart)
        controller.changed.connect(self.changed)

    def _restart_pi_or_defer(self) -> None:
        if getattr(self.b, '_closing', False):
            return
        if not self.b._models_busy():
            self._pi_restart_pending = False
            self._pi_restart_timer.stop()
            self.b._restart_pi()
            return
        self._pi_restart_pending = True
        if not self._pi_restart_timer.isActive():
            self._pi_restart_timer.start()

    @Slot()
    def _flush_deferred_pi_restart(self) -> None:
        if getattr(self.b, '_closing', False) or not self._pi_restart_pending:
            self._pi_restart_timer.stop()
            return
        if self.b._models_busy():
            return
        self._pi_restart_pending = False
        self._pi_restart_timer.stop()
        self.b._restart_pi()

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

    def _is_selected_provider(self) -> bool:
        acct = self.account()
        speech = self._speech_cfg()
        return bool(acct and speech.get('providerId') == acct['id'])

    def _is_active(self) -> bool:
        return self._is_selected_provider() and bool(self._speech_cfg().get('toolEnabled'))

    @property
    def activity(self) -> str:
        return self.server.activity

    def _discovered(self, cfg: dict | None = None, *, root=None) -> dict:
        c = cfg or self._iro_cfg()
        manager = getattr(self.b, 'localCapabilities', None)
        return inspect_model_dir(c.get('modelDir', ''), c.get('binaryPath', ''),
                                 profile=self.b.store.directory, root=root or getattr(manager, 'root', None),
                                 catalog=self.server.asset_catalog)

    def is_ready(self) -> bool:
        cfg = self._iro_cfg()
        return is_irodori_url_ready(cfg) if cfg['deployMode'] == 'url' else bool(self._discovered(cfg).get('ready'))

    def uses_managed_asset(self, directory: Path) -> bool:
        paths, resolving = self.server.active_paths()
        if resolving:
            cfg = self._iro_cfg()
            if cfg['deployMode'] == 'managed':
                found = self._discovered(cfg)
                speech = self._speech_cfg() if self._is_selected_provider() else cfg
                paths.update(_select_checkpoints_for_model(found, speech.get('model', ''), speech.get('language', 'zh')))
                paths.update((found['codec'], found['tokenizer']))
        return any(path and Path(path).is_relative_to(directory) for path in paths)

    def show_external(self) -> bool:
        cfg = self._iro_cfg()
        return bool(cfg['serverUrlExplicit'] or cfg['binaryPath'] or cfg['modelDir'] or self._is_selected_provider()
                    or self.server.running or self.activity)

    def snapshot(self, *, root=None) -> dict:
        cfg = self._iro_cfg()
        speech = self._speech_cfg()
        discovered = self._discovered(cfg, root=root)
        acct = self.account()
        selected = self._is_selected_provider()
        active = self._is_active()
        eff_voice = speech['voice'] if selected else cfg.get('voice', '')
        eff_model = (
            speech['model'] if selected and speech['model'] in IRODORI_MODELS
            else cfg.get('model', IRODORI_DEFAULT_MODEL)
        )
        eff_lang = speech['language'] if selected else cfg.get('language', speech['language'])
        eff_steps = speech['steps'] if selected else cfg.get('steps', speech['steps'])
        eff_decoder = speech['decoder'] if selected else cfg.get('decoder', speech['decoder'])
        eff_expr = speech['expressivePromptEnabled'] if selected else cfg.get('expressivePromptEnabled', speech['expressivePromptEnabled'])
        eff_extra = speech['expressivePromptExtra'] if selected else cfg.get('expressivePromptExtra', speech['expressivePromptExtra'])
        eff_fmt = speech['format'] if selected and speech['format'] in IRODORI_FORMATS else cfg.get('format', 'wav')
        eff_speed = speech['speed'] if selected else cfg.get('speed', speech['speed'])
        voices = self._combined_voices(eff_voice)
        ready = is_irodori_config_ready(cfg, discovered)
        return {
            'configured': acct is not None,
            'discoveryWarning': discovered.get('discoveryWarning', ''),
            'active': active and ready,
            'ready': ready,
            'running': self.server.running,
            'activity': self.activity,
            'providerId': acct['id'] if acct else IRODORI_PROVIDER_ID,
            'deployMode': cfg['deployMode'],
            'binaryPath': cfg['binaryPath'],
            'modelDir': cfg['modelDir'],
            'serverUrl': self.server.base_url if cfg['deployMode'] == 'managed' and self.server.running else cfg['serverUrl'],
            'configuredServerUrl': cfg['serverUrl'] if cfg['serverUrlExplicit'] else '',
            'backend': cfg['backend'],
            'lowRam': cfg['lowRam'],
            'idleUnloadSecs': cfg['idleUnloadSecs'],
            'language': eff_lang,
            'model': eff_model,
            'steps': eff_steps,
            'decoder': eff_decoder,
            'expressivePromptEnabled': eff_expr,
            'expressivePromptExtra': eff_extra,
            'voice': eff_voice,
            'format': eff_fmt,
            'speed': eff_speed,
            'toolEnabled': speech['toolEnabled'] if selected else False,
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
            # Skip server-side uploaded custom mirrors (`is_custom: true` / `custom_N`) to avoid phantom duplicates.
            if not pid or pid == 'none' or pid in seen or preset.get('is_custom') is True:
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
        snap = self.snapshot()
        return snap['voices']

    @Property('QVariantList', constant=True)
    def modelCatalog(self):
        return [dict(row) for row in IRODORI_MODEL_CATALOG]

    @Property('QVariantList', constant=True)
    def prosodyTags(self):
        return [dict(row) for row in IRODORI_PROSODY_TAGS]

    @Property(bool, constant=True)
    def testAudioMuted(self):
        return os.environ.get('UMEKO_PET_TEST_MUTE') == '1'

    @Slot(str, result=str)
    def urlToLocalPath(self, raw_url: str) -> str:
        text = str(raw_url or '').strip()
        if not text:
            return ''
        if text.startswith('file:'):
            return QUrl(text).toLocalFile()
        return text

    @Slot()
    def clearError(self) -> None:
        if self._last_error:
            self._last_error = ''
            self.changed.emit()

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
        """Validate all fields atomically, persist, and apply Irodori-TTS deployment & speech settings."""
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

        existing_acct = self.account()
        old_iro = normalize_irodori_config((existing_acct or {}).get('irodori'))
        old_multimodal = copy.deepcopy(self.b.store.data['multimodal'])
        old_speech = normalize_multimodal(old_multimodal)['speech']
        new_iro = dict(old_iro)

        # ---- Phase 1: Validate EVERY field before mutating any store state ----
        if 'deployMode' in patch:
            if patch['deployMode'] not in IRODORI_DEPLOY_MODES:
                raise ValueError('部署模式须为 managed 或 url / deployMode must be managed or url')
            new_iro['deployMode'] = patch['deployMode']
        if 'binaryPath' in patch:
            raw_bin = patch['binaryPath']
            if not isinstance(raw_bin, str):
                raise ValueError('binaryPath 必须为字符串')
            new_iro['binaryPath'] = str(_validate_iro_binary_path(raw_bin)) if raw_bin.strip() else ''
        if 'modelDir' in patch:
            raw_dir = patch['modelDir']
            if not isinstance(raw_dir, str):
                raise ValueError('modelDir 必须为字符串')
            new_iro['modelDir'] = str(_validate_local_path(raw_dir, expect_dir=True, label='Irodori 模型目录')) if raw_dir.strip() else ''
        if 'serverUrl' in patch:
            raw_url = patch['serverUrl']
            if not isinstance(raw_url, str):
                raise ValueError('serverUrl 必须为字符串')
            new_iro['serverUrl'] = validate_server_url(raw_url) if raw_url.strip() else ''
            new_iro['serverUrlExplicit'] = bool(new_iro['serverUrl'])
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

        activate = patch.get('activate')
        if activate is not None and type(activate) is not bool:
            raise ValueError('activate 必须为布尔值')

        validated_speech: dict = {}
        if 'model' in patch:
            if patch['model'] not in IRODORI_MODELS:
                raise ValueError('不支持的 Irodori 模型 ID：' + str(patch['model']))
            validated_speech['model'] = patch['model']
        if 'language' in patch:
            if patch['language'] not in IRODORI_LANGUAGES:
                raise ValueError('语音语言须为 zh、ja 或 auto')
            validated_speech['language'] = patch['language']
        if 'steps' in patch:
            if type(patch['steps']) is not int or not 1 <= patch['steps'] <= 64:
                raise ValueError('推理步数须为 1–64 的整数')
            validated_speech['steps'] = patch['steps']
        if 'decoder' in patch:
            if patch['decoder'] not in IRODORI_DECODERS:
                raise ValueError('解码器须为 fast-24k、distilled-48k 或 dacvae-48k')
            validated_speech['decoder'] = patch['decoder']
        if 'expressivePromptEnabled' in patch:
            if type(patch['expressivePromptEnabled']) is not bool:
                raise ValueError('expressivePromptEnabled 必须为布尔值')
            validated_speech['expressivePromptEnabled'] = patch['expressivePromptEnabled']
        if 'expressivePromptExtra' in patch:
            validated_speech['expressivePromptExtra'] = validate_expressive_prompt_extra(patch['expressivePromptExtra'])
        if 'defaultVoice' in patch or 'voice' in patch:
            v = patch.get('defaultVoice', patch.get('voice', ''))
            if not isinstance(v, str) or len(v) > 200 or any(ord(c) < 32 for c in v):
                raise ValueError('音色 ID 无效')
            validated_speech['voice'] = v.strip()
        if 'format' in patch:
            if patch['format'] not in IRODORI_FORMATS:
                raise ValueError('Irodori 输出格式须为 wav、mp3、opus 或 pcm')
            validated_speech['format'] = patch['format']
        if 'speed' in patch:
            sp = patch['speed']
            if type(sp) not in (int, float) or not math.isfinite(sp) or not 0.5 <= sp <= 2.0:
                raise ValueError('Irodori 语速须在 0.5–2.0 之间')
            validated_speech['speed'] = float(sp)
        if 'toolEnabled' in patch:
            if type(patch['toolEnabled']) is not bool:
                raise ValueError('toolEnabled 必须为布尔值')
            validated_speech['toolEnabled'] = patch['toolEnabled']

        # Persist Irodori-specific defaults inside provider['irodori'] so non-active edits are never lost.
        for key in ('language', 'model', 'steps', 'decoder', 'expressivePromptEnabled',
                    'expressivePromptExtra', 'voice', 'format', 'speed'):
            if key in validated_speech:
                new_iro[key] = validated_speech[key]

        acct_id = existing_acct['id'] if existing_acct is not None else IRODORI_PROVIDER_ID
        current_provider_id = old_speech.get('providerId', '')
        was_selected_provider = existing_acct is not None and current_provider_id == acct_id
        old_discovered = self._discovered(old_iro)
        was_ready = is_irodori_config_ready(old_iro, old_discovered)
        new_discovered = self._discovered(new_iro)
        new_ready = is_irodori_config_ready(new_iro, new_discovered)
        should_activate = activate is True
        if should_activate and not new_ready:
            raise ValueError(IRODORI_NOT_READY)

        # ---- Phase 2: Atomic mutation & rollback-safe save ----
        from .generation import generation_config
        old_providers = copy.deepcopy(self.b.store.data['providers'])
        old_gen_cfg = generation_config(self.b.store.data)
        old_ckpts = _select_checkpoints_for_model(
            old_discovered,
            old_speech.get('model') if was_selected_provider else old_iro.get('model', IRODORI_DEFAULT_MODEL),
            old_speech.get('language') if was_selected_provider else old_iro.get('language', 'zh'),
        )

        voices = self._combined_voices()
        new_acct = make_irodori_provider_record(existing_acct, irodori_cfg=new_iro, voices=voices)

        speech_patch: dict = {}
        if should_activate or was_selected_provider:
            if should_activate:
                speech_patch['providerId'] = new_acct['id']
                # Never silently flip toolEnabled=False back to True unless explicitly activating or setting toolEnabled.
                if 'toolEnabled' in validated_speech:
                    speech_patch['toolEnabled'] = validated_speech['toolEnabled']
                else:
                    speech_patch['toolEnabled'] = True
            elif was_selected_provider and not was_ready and activate is not True:
                # A stale selection must not enable speech when a draft becomes usable.
                speech_patch['toolEnabled'] = False
            elif 'toolEnabled' in validated_speech:
                speech_patch['toolEnabled'] = validated_speech['toolEnabled']

            for key in ('model', 'language', 'steps', 'decoder', 'expressivePromptEnabled',
                        'expressivePromptExtra', 'voice', 'format', 'speed'):
                if key in validated_speech:
                    speech_patch[key] = validated_speech[key]
                elif should_activate and not was_selected_provider and key in new_iro:
                    speech_patch[key] = new_iro[key]

            if should_activate and speech_patch.get('model', old_speech.get('model')) not in IRODORI_MODELS:
                lang_hint = speech_patch.get('language', old_speech.get('language', 'zh'))
                speech_patch['model'] = 'irodori-v5-ja-mf' if lang_hint == 'ja' else IRODORI_DEFAULT_MODEL
            if should_activate and speech_patch.get('format', old_speech.get('format')) not in IRODORI_FORMATS:
                speech_patch['format'] = 'wav'

        try:
            if existing_acct is not None:
                self.b.store.data['providers'] = [
                    new_acct if p.get('id') == existing_acct['id'] else p for p in old_providers
                ]
            else:
                self.b.store.data['providers'] = [*old_providers, new_acct]
            if speech_patch:
                merged_speech = {**old_multimodal['speech'], **speech_patch}
                self.b.store.data['multimodal'] = normalize_multimodal({**old_multimodal, 'speech': merged_speech})
            self.b.store.save()
        except Exception:
            self.b.store.data['providers'] = old_providers
            self.b.store.data['multimodal'] = old_multimodal
            raise

        # Stop managed server if switched to URL mode, launch params/decoder changed, or selected checkpoints changed.
        new_speech = self._speech_cfg()
        new_ckpts = _select_checkpoints_for_model(
            new_discovered,
            new_speech.get('model') if self._is_selected_provider() else new_iro.get('model', IRODORI_DEFAULT_MODEL),
            new_speech.get('language') if self._is_selected_provider() else new_iro.get('language', 'zh'),
        )
        old_decoder = old_speech.get('decoder') if was_selected_provider else old_iro.get('decoder', 'fast-24k')
        new_decoder = new_speech.get('decoder') if self._is_selected_provider() else new_iro.get('decoder', 'fast-24k')
        if (new_iro['deployMode'] != 'managed'
                or any(new_iro[k] != old_iro[k] for k in ('binaryPath', 'modelDir', 'backend', 'lowRam', 'idleUnloadSecs'))
                or new_decoder != old_decoder
                or new_ckpts != old_ckpts
                or new_discovered.get('zhDict', '') != old_discovered.get('zhDict', '')):
            self.server.stop()

        self._last_error = ''
        if generation_config(self.b.store.data) != old_gen_cfg:
            self._restart_pi_or_defer()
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

    def will_spawn_pack_speaker(self, config: dict) -> bool:
        if not isinstance(config, dict) or config.get('mode') != 'wav':
            return False
        discovered = self._discovered()
        return bool(discovered.get('binary') and discovered.get('codec'))

    def _finalize_added_voice(self, entry: dict, *, set_default: bool) -> dict:
        from .generation import generation_config
        old_gen_cfg = generation_config(self.b.store.data)
        if self.account() is None:
            self.configure_dict({'activate': False})
        self._sync_provider_voices()
        if set_default:
            acct = self.account()
            speech = self._speech_cfg()
            if acct is not None:
                iro_data = dict(acct.get('irodori') or {})
                iro_data['voice'] = entry['id']
                updated = make_irodori_provider_record(acct, irodori_cfg=iro_data, voices=self._combined_voices(entry['id']))
                self.b.store.data['providers'] = [
                    updated if p.get('id') == acct['id'] else p for p in self.b.store.data['providers']
                ]
            if acct and speech.get('providerId') == acct['id'] and self.is_ready():
                self.b.store.data['multimodal']['speech']['voice'] = entry['id']
        self.b.store.save()
        if generation_config(self.b.store.data) != old_gen_cfg:
            self._restart_pi_or_defer()
        self._last_error = ''
        self.changed.emit()
        self.b.changed.emit()
        return {'voice': entry, 'voices': self.snapshot()['voices']}

    def add_voice_dict(self, config: dict) -> dict:
        if not isinstance(config, dict):
            raise ValueError('音色配置必须为对象 / Voice config must be an object')
        mode = config.get('mode')
        if mode not in ('wav', 'irospk', 'voice_caption'):
            raise ValueError('mode 须为 wav、irospk 或 voice_caption')
        name = config.get('name', '')
        language = config.get('language', self.snapshot().get('language', 'zh'))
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
        return self._finalize_added_voice(entry, set_default=set_default)

    def start_add_voice_job(self, config: dict, on_done) -> None:
        """Main-thread validate WAV enrollment, execute `iro pack-speaker`/copy off-thread, commit on main thread."""
        if not isinstance(config, dict) or config.get('mode') != 'wav':
            raise ValueError('Async addVoice job requires mode=wav')
        name = config.get('name', '')
        language = config.get('language', self.snapshot().get('language', 'zh'))
        set_default = bool(config.get('setDefault', False))
        store = self.voice_store()
        discovered = self._discovered()
        plan = store.prepare_wav_enrollment(
            name,
            config.get('path', ''),
            language=language,
            binary_path=discovered.get('binary', '') if discovered.get('codec') else '',
            codec_path=discovered.get('codec', '') if discovered.get('binary') else '',
        )
        self._busy = True
        self._last_error = ''
        self.changed.emit()

        token = 'irodori-tts:voice:' + secrets.token_hex(6)

        def worker():
            return IrodoriVoiceStore.execute_wav_enrollment(plan)

        def on_job_done(job_name, payload):
            if job_name != token:
                return
            self.b.jobDone.disconnect(on_job_done)
            self._busy = False
            if getattr(self.b, '_closing', False):
                on_done({'ok': False, 'error': '应用正在关闭'})
                return
            try:
                if not payload.get('ok'):
                    raise ValueError(str(payload.get('value', '添加音色失败')))
                entry = store.commit_entry(payload['value'])
                final = {'ok': True, 'status': 'applied', **self._finalize_added_voice(entry, set_default=set_default)}
            except Exception as exc:
                self._last_error = str(exc)
                self.changed.emit()
                final = {'ok': False, 'error': str(exc)}
            on_done(final)

        self.b.jobDone.connect(on_job_done, Qt.ConnectionType.QueuedConnection)
        try:
            self.b._job(token, worker)
        except RuntimeError as exc:
            self.b.jobDone.disconnect(on_job_done)
            self._busy = False
            self._last_error = str(exc)
            self.changed.emit()
            raise

    def delete_voice(self, voice_id: str) -> dict:
        from .generation import generation_config
        old_gen_cfg = generation_config(self.b.store.data)
        removed = self.voice_store().delete(voice_id)
        self._sync_provider_voices()
        acct = self.account()
        if acct is not None and (acct.get('irodori') or {}).get('voice') == voice_id:
            iro_data = dict(acct.get('irodori') or {})
            iro_data['voice'] = ''
            updated = make_irodori_provider_record(acct, irodori_cfg=iro_data, voices=self._combined_voices(''))
            self.b.store.data['providers'] = [
                updated if p.get('id') == acct['id'] else p for p in self.b.store.data['providers']
            ]
        if self._is_selected_provider() and self.b.store.data['multimodal']['speech'].get('voice') == voice_id:
            self.b.store.data['multimodal']['speech']['voice'] = ''
        self.b.store.save()
        if generation_config(self.b.store.data) != old_gen_cfg:
            self._restart_pi_or_defer()
        self.changed.emit()
        self.b.changed.emit()
        return {'removed': removed, 'voices': self.snapshot()['voices']}

    @Slot(str, str, str, bool, result=bool)
    def addVoiceFromWav(self, name: str, path_or_url: str, language: str = 'zh', set_default: bool = True) -> bool:
        if self._busy:
            return False
        local = self.urlToLocalPath(path_or_url)
        try:
            def finished(result):
                ok = bool(result.get('ok'))
                err = '' if ok else str(result.get('error') or '添加音色失败')
                if not ok:
                    self.b.toast.emit(err)
                self.voiceAdded.emit(ok, err)

            self.start_add_voice_job(
                {'mode': 'wav', 'name': name, 'path': local, 'language': language, 'setDefault': set_default},
                finished,
            )
            return True
        except (ValueError, OSError, RuntimeError) as exc:
            self._last_error = str(exc)
            self.changed.emit()
            self.b.toast.emit(str(exc))
            self.voiceAdded.emit(False, str(exc))
            return False

    @Slot(str, str, str, bool, result=bool)
    def importIrospk(self, name: str, path_or_url: str, language: str = 'zh', set_default: bool = True) -> bool:
        try:
            local = self.urlToLocalPath(path_or_url)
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
        return self.saveConfig(json.dumps({'voice': voice_id}))

    def _resolve_base_url(
        self,
        iro_cfg: dict,
        speech_cfg: dict,
        voice_store: IrodoriVoiceStore | None = None,
        *,
        cancelled: threading.Event | None = None,
    ) -> tuple[str, str, frozenset[str]]:
        """Return `(base_url, effective_flow, preloaded_preset_ids)` without touching Qt or store.data."""
        language = speech_cfg.get('language') or 'zh'
        model_id = speech_cfg.get('model') or f'irodori-v5-{language}-mf'
        if iro_cfg['deployMode'] == 'url':
            _require_external_url(iro_cfg)
            url = validate_server_url(iro_cfg['serverUrl'])
            self.server.bind_call_paths(())
            return url, '', frozenset()
        discovered = inspect_model_dir(iro_cfg.get('modelDir', ''), iro_cfg.get('binaryPath', ''),
                                       profile=self.server.profile_dir, catalog=self.server.asset_catalog)
        mf_ckpt, rf_ckpt = _select_checkpoints_for_model(discovered, model_id, language)
        self.server.bind_call_paths((mf_ckpt, rf_ckpt, discovered['codec'], discovered['tokenizer']))
        eff_flow = _effective_flow_for_checkpoints(model_id, bool(mf_ckpt), bool(rf_ckpt))
        url = self.server.ensure_started(
            iro_cfg, speech_cfg, voice_store if voice_store is not None else self.voice_store(),
            discovered=discovered, cancelled=cancelled,
        )
        return url, eff_flow, self.server.preloaded_preset_ids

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
            raise ValueError(f'Irodori-TTS 不支持音频格式：{fmt}（支持：{", ".join(IRODORI_FORMATS)}）')
        seed = options.get('seed') if isinstance(options.get('seed'), int) else None
        store = IrodoriVoiceStore(self.b.store.directory, provider.get('id') or IRODORI_PROVIDER_ID)
        voice_entry = store.get(voice_id) if voice_id else None

        self.server.begin_call()
        try:
            base_url, eff_flow, preloaded_ids = self._resolve_base_url(
                iro_cfg, {**speech_cfg, 'model': model, 'language': lang}, store, cancelled=cancelled,
            )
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
                seed=seed,
                effective_flow=eff_flow,
                preloaded_preset_ids=preloaded_ids,
                cancelled=cancelled,
            )
        finally:
            self.server.end_call()

    def _prepare_test_snapshot(self, config: dict | None = None) -> dict:
        """Snapshot all config & voice state strictly on the Qt main thread before worker execution."""
        opts = config if isinstance(config, dict) else {}
        check_only = bool(opts.get('checkOnly', False))
        snap = self.snapshot()
        iro_cfg = self._iro_cfg()
        _require_external_url(iro_cfg)
        speech_cfg = {
            'language': snap['language'],
            'model': snap['model'],
            'steps': snap['steps'],
            'decoder': snap['decoder'],
            'voice': snap['voice'],
            'format': snap['format'],
            'speed': snap['speed'],
        }
        lang = str(opts.get('lang') or speech_cfg['language'] or 'zh').strip().lower()
        if lang not in IRODORI_LANGUAGES:
            raise ValueError('lang 须为 zh、ja 或 auto')
        voice_id = str(opts.get('voice') if 'voice' in opts else speech_cfg['voice']).strip()
        instructions = str(opts.get('instructions') or '').strip()
        model = str(opts.get('model') or speech_cfg['model'] or IRODORI_DEFAULT_MODEL).strip()
        if model not in IRODORI_MODELS:
            model = IRODORI_DEFAULT_MODEL
        default_text = (
            'こんにちは、Irodori-TTS の音声テストです。' if lang == 'ja'
            else '你好，这是 Irodori-TTS 本地语音合成测试。'
        )
        text = str(opts.get('text') or default_text).strip()
        if not check_only and (not text or len(text) > 1000):
            raise ValueError('测试文本需为 1–1000 字符')
        store = self.voice_store()
        voice_entry = store.get(voice_id) if voice_id else None
        return {
            'checkOnly': check_only,
            'iroCfg': iro_cfg,
            'speechCfg': {**speech_cfg, 'model': model, 'language': lang},
            'lang': lang,
            'voiceId': voice_id,
            'voiceEntry': voice_entry,
            'instructions': instructions,
            'model': model,
            'text': text,
            'voiceStore': store,
            'previewsDir': store.directory / 'previews',
        }

    def _execute_test_snapshot(self, snap: dict) -> tuple[dict, dict, list[dict]]:
        """Worker-thread-safe test execution: ZERO Qt calls, ZERO store.data access."""
        iro_cfg = snap['iroCfg']
        speech_cfg = snap['speechCfg']
        started = time.monotonic()
        self.server.begin_call()
        try:
            base_url, eff_flow, preloaded_ids = self._resolve_base_url(iro_cfg, speech_cfg, snap['voiceStore'])
            health = self.client.health(base_url, timeout=5.0)
            presets: list[dict] = []
            with suppress(ConnectionError, ValueError):
                presets = self.client.presets(base_url, timeout=5.0)

            result = {
                'ok': True,
                'healthy': True,
                'serverUrl': base_url,
                'deployMode': iro_cfg['deployMode'],
                'backend': health.get('backend', iro_cfg['backend']),
                'activeModel': health.get('active_model', snap['model']),
                'sampleRate': int(health.get('sample_rate') or 0),
                'presets': [p for p in presets if p.get('is_custom') is not True],
                'latencyMs': round((time.monotonic() - started) * 1000, 1),
            }
            if snap['checkOnly']:
                return result, health, presets

            synth = self.client.synthesize(
                base_url,
                snap['text'],
                lang=snap['lang'],
                model_id=snap['model'],
                voice=snap['voiceId'],
                voice_entry=snap['voiceEntry'],
                instructions=snap['instructions'],
                steps=speech_cfg.get('steps'),
                speed=speech_cfg.get('speed', 1.0),
                response_format='wav',
                effective_flow=eff_flow,
                preloaded_preset_ids=preloaded_ids,
            )
            previews_dir: Path = snap['previewsDir']
            previews_dir.mkdir(parents=True, exist_ok=True)
            out_path = previews_dir / f'test-{secrets.token_hex(6)}.wav'
            out_path.write_bytes(synth['data'])
            _prune_old_previews(previews_dir, MAX_PREVIEW_FILES)
            result.update({
                'path': str(out_path),
                'url': QUrl.fromLocalFile(str(out_path)).toString(),
                'durationMs': synth['durationMs'],
                'latencyMs': synth['latencyMs'],
                'sampleRate': synth['sampleRate'] or result['sampleRate'],
                'model': snap['model'],
                'voice': snap['voiceId'],
                'lang': snap['lang'],
            })
            return result, health, presets
        finally:
            self.server.end_call()

    def _apply_test_result(self, result: dict, health: dict | None, presets: list[dict] | None) -> None:
        """Apply test results and emit Qt signals strictly on the Qt main thread."""
        if result.get('ok'):
            if health is not None:
                self._last_health = health
            if presets is not None:
                self._server_presets = presets
            self._last_error = ''
        else:
            self._last_error = str(result.get('error') or '连接测试失败')
        self._last_test = dict(result)
        self.changed.emit()

    def run_test(self, config: dict | None = None) -> dict:
        """Synchronous controlled connectivity check & optional short test synthesis (main-thread safe)."""
        snap = self._prepare_test_snapshot(config)
        result, health, presets = self._execute_test_snapshot(snap)
        self._apply_test_result(result, health, presets)
        return result

    def start_test_job(self, config: dict | None, on_done) -> None:
        """Run connectivity/synthesis test off the Qt main thread and apply results on the main thread."""
        snap = self._prepare_test_snapshot(config)
        token = 'irodori-tts:test:' + secrets.token_hex(6)

        def worker():
            return self._execute_test_snapshot(snap)

        def on_job_done(job_name, payload):
            if job_name != token:
                return
            self.b.jobDone.disconnect(on_job_done)
            if getattr(self.b, '_closing', False):
                on_done({'ok': False, 'healthy': False, 'error': '应用正在关闭'})
                return
            if payload.get('ok') and isinstance(payload.get('value'), tuple) and len(payload['value']) == 3:
                result, health, presets = payload['value']
                self._apply_test_result(result, health, presets)
                on_done(result)
            else:
                err = str(payload.get('value', '测试失败'))
                fail = {'ok': False, 'healthy': False, 'error': err}
                self._apply_test_result(fail, None, None)
                on_done(fail)

        self.b.jobDone.connect(on_job_done, Qt.ConnectionType.QueuedConnection)
        try:
            self.b._job(token, worker)
        except RuntimeError as exc:
            self.b.jobDone.disconnect(on_job_done)
            raise

    @Slot(bool, str, str)
    def runTestAsync(self, check_only: bool = True, voice_id: str = '', text: str = '') -> None:
        if self._testing:
            return
        opts: dict = {'checkOnly': bool(check_only)}
        if voice_id:
            opts['voice'] = voice_id
        if text:
            opts['text'] = text
        self._testing = True
        self._last_error = ''
        self.changed.emit()

        def finished(result):
            self._testing = False
            self.changed.emit()
            self.testFinished.emit(result)

        try:
            self.start_test_job(opts, finished)
        except (ValueError, OSError, RuntimeError) as exc:
            self._testing = False
            fail = {'ok': False, 'healthy': False, 'error': str(exc)}
            self._apply_test_result(fail, None, None)
            self.testFinished.emit(fail)

    def close(self) -> None:
        self._pi_restart_pending = False
        with suppress(RuntimeError):
            self._pi_restart_timer.stop()
        self.server.close()
