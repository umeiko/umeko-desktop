"""Agent-only settings for the optional Haidass Irodori speech provider."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile

from .multimodal_settings import IRODORI_TTS

MODEL = 'irodori-tts-v5'
SAKIKO = 'irodori-sakiko'
SAKIKO_VOICE = {'id': SAKIKO, 'name': 'Sakiko Togawa', 'nameZh': '丰川祥子'}
MAX_CONFIG = 64 * 1024
PATH_KEYS = {'checkpoint', 'codec', 'tokenizer', 'zh_checkpoint', 'ja_checkpoint',
             'distilled_decoder', 'fast_decoder'}
NUMBERS = {'threads': (1, 128), 'steps': (1, 64), 'idle_seconds': (10, 3600),
           'speed': (0.5, 2), 'seed': (0, 2**64 - 1)}


def _string(value):
    return isinstance(value, str) and bool(value.strip()) and '\0' not in value


def validate(config):
    if not isinstance(config, dict) or not all(_string(config.get(k)) for k in ('checkpoint', 'codec', 'tokenizer')):
        raise ValueError('请指定 checkpoint、codec 和 tokenizer')
    for key, value in config.items():
        if key in PATH_KEYS:
            valid = _string(value)
        elif key in NUMBERS:
            low, high = NUMBERS[key]
            valid = (type(value) is int or key == 'speed' and type(value) is float) and low <= value <= high
        elif key == 'language':
            valid = value in ('auto', 'zh', 'ja', 'raw')
        elif key == 'backend':
            valid = value in ('cpu', 'auto', 'mlx')
        elif key == 'low_ram':
            valid = type(value) is bool
        elif key == 'voices':
            valid = isinstance(value, dict) and all(
                _string(name) and name != 'default' and isinstance(entry, dict)
                and not set(entry) - {'voice_caption', 'reference', 'style_caption'}
                and not {'reference', 'voice_caption'} <= set(entry)
                and all(_string(s) for s in entry.values())
                and ('reference' not in entry or Path(entry['reference']).suffix.lower() in ('.irospk', '.wav'))
                for name, entry in value.items())
        elif key == 'default_voice':
            voices = config.get('voices')
            valid = _string(value) and isinstance(voices, dict) and value in voices
        else:
            valid = False
        if not valid:
            raise ValueError(f'无效的 Irodori 参数 {key}')
    if 'distilled_decoder' in config and 'fast_decoder' in config:
        raise ValueError('请只指定一个解码器')


def manage(plugins, account, request):
    """Patch one account atomically. Never run a user-specified command or restart Pi."""
    if not isinstance(request, dict) or set(request) - {'settings', 'restart'}:
        raise ValueError('仅支持 settings 和 restart')
    patch = request.get('settings', {})
    restart = request.get('restart', False)
    if type(restart) is not bool or not isinstance(patch, dict):
        raise ValueError('settings 需要对象，restart 需要布尔值')
    with plugins.lock:
        record = plugins._record(account)
        if record.get('pluginId') != IRODORI_TTS:
            raise ValueError('请指定 Haidass Irodori 供应商账号')
        package = plugins._package_path(record)
        directory = plugins._state_path(account)
        path = directory / 'irodori.json'
        if path.is_symlink() or directory.is_symlink():
            raise ValueError('引擎配置不支持符号链接')
        if path.exists() and path.stat().st_size > MAX_CONFIG:
            raise ValueError('引擎配置超过 64 KiB')
        config = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        if not isinstance(config, dict):
            raise ValueError('irodori.json 需要 JSON 对象')
        for key, value in patch.items():
            if value is None:
                config.pop(key, None)
            else:
                config[key] = value
        if path.exists() or patch or restart:
            validate(config)
        if patch or restart:
            # A chat requesting this change is itself busy. Guard actual leases
            # and account management, not every chat that could use speech.
            if plugins.closed or plugins.local_activity(account) in ('running', 'managing', 'stopping'):
                raise ValueError('语音合成或供应商管理进行中，请结束后重试')
            if patch:
                data = (json.dumps(config, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode()
                if len(data) > MAX_CONFIG:
                    raise ValueError('引擎配置超过 64 KiB')
                directory.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=directory, delete=False) as f:
                    temp = Path(f.name)
                    try:
                        f.write(data)
                        f.close()
                        temp.replace(path)
                    finally:
                        temp.unlink(missing_ok=True)
            plugins._invalidate(account)
        return {'path': str(path), 'installer': str(package / 'fetch_weights.py'),
                'settings': config, 'reloadOnNextUse': bool(patch or restart)}


def _managed_reference(entry):
    path = Path(entry.get('reference', ''))
    return path.parent.parent.parent.name == SAKIKO and path.parent.parent.parent.parent.name == 'weights'


def set_reference(plugins, account, key, reference):
    """Merge one voice, preserving other voices and custom engine settings."""
    with plugins.lock:
        config = manage(plugins, account, {})['settings']
        voices = dict(config.get('voices', {}))
        entry = voices.get(key)
        patch = {'voices': voices}
        if reference is None:
            if entry is None:
                return True
            if key == SAKIKO and not _managed_reference(entry):
                return False
            voices.pop(key)
            if config.get('default_voice') == key:
                patch['default_voice'] = None
        else:
            if entry and not (key == SAKIKO and _managed_reference(entry)):
                raise ValueError('已配置同名 Irodori 音色，请先为自定义音色更名')
            voices[key] = {**(entry or {}), 'reference': str(reference)}
        manage(plugins, account, {'settings': patch})
        return True


def bind_library(plugins, account, assets):
    """Follow managed model versions and library moves without changing custom paths."""
    with plugins.lock:
        current = manage(plugins, account, {})['settings']
        changes = {} if current else {'language': 'auto', 'backend': 'auto', 'steps': 14}
        for field, asset, key in (
            ('checkpoint', 'irodori-zh', 'checkpoint'),
            ('codec', 'irodori-codec', 'codec'),
            ('tokenizer', 'irodori-tokenizer', 'tokenizer'),
            ('ja_checkpoint', 'irodori-ja', 'checkpoint'),
        ):
            old = current.get(field)
            if old:
                path = Path(old)
                folder = path if field == 'tokenizer' else path.parent
                if folder.parent.parent.name != asset or folder.parent.parent.parent.name != 'weights':
                    continue
            value = assets.paths(asset).get(key)
            if not value and field != 'ja_checkpoint':
                raise ValueError(f'请在本地能力管理中安装 Irodori 组件 {asset}')
            if field == 'tokenizer':
                value = str(Path(value).parent)
            if old != value:
                changes[field] = value
        entry = current.get('voices', {}).get(SAKIKO)
        if entry and _managed_reference(entry):
            reference = assets.paths(SAKIKO).get('reference')
            if reference and entry['reference'] != reference:
                changes['voices'] = {**current['voices'], SAKIKO: {**entry, 'reference': reference}}
        if changes:
            manage(plugins, account, {'settings': changes})
