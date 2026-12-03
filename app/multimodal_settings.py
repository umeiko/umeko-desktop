"""Multimodal selections reference existing provider accounts."""
from __future__ import annotations

import copy
import math
import re

MULTIMODAL_APIS = ('image', 'speech', 'video', 'transcription')

DEFAULTS = {
    'image': {'providerId': '', 'model': '', 'size': '', 'quality': '', 'count': 1, 'format': '', 'toolEnabled': True},
    'speech': {'providerId': '', 'model': '', 'voice': '', 'format': 'mp3', 'speed': 1.0, 'toolEnabled': True},
    'video': {'providerId': '', 'model': '', 'seconds': '', 'size': '', 'toolEnabled': True},
    'transcription': {'providerId': '', 'model': '', 'correctionProviderId': '', 'correctionModel': '',
                      'toolEnabled': False, 'voiceInputEnabled': False, 'microphoneId': ''},
}
IMAGE_FORMATS = ('', 'png', 'jpeg', 'webp')
SPEECH_FORMATS = ('mp3', 'opus', 'aac', 'flac', 'wav', 'pcm')


def is_generation_plugin(provider):
    return provider.get('api') == 'plugin' and bool(
        provider.get('generationCapabilities') or provider.get('generationOnly'))


def migrate_generation_providers(data):
    """Move legacy generation IDs out of chat mappings, keeping account identity."""
    providers = data.get('providers')
    if not isinstance(providers, list) or not all(isinstance(row, dict) for row in providers):
        return
    selected = data.get('selectedProvider')
    selected_generation = False
    for provider in providers:
        if not is_generation_plugin(provider):
            continue
        selected_generation = selected_generation or (bool(selected) and provider.get('id') == selected)
        provider['generationOnly'] = True
        if 'generationModels' not in provider:
            provider['generationModels'] = list(dict.fromkeys(
                row['upstream'] for row in provider.get('models') or []
                if isinstance(row, dict) and isinstance(row.get('upstream'), str) and row['upstream']))
        provider['models'] = []
    if selected_generation:
        fallback = next((row for row in providers if row.get('models')
                         and row.get('api') not in ('internal', *MULTIMODAL_APIS)), None)
        data.update(selectedProvider=fallback['id'] if fallback else '',
                    selectedModel=fallback['models'][0]['alias'] if fallback else '')


def model_ids(value, *, limit=128):
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError('生成模型列表无效')
    models = []
    for name in value:
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 200 or any(ord(c) < 32 for c in name):
            raise ValueError('请输入有效的模型 ID')
        models.append(name.strip())
    if len(models) != len(set(models)):
        raise ValueError('模型 ID 不能重复')
    return models


def provider_models(provider, kind):
    """Return generation IDs without modifying a provider's chat model mappings."""
    if provider.get('api') == 'plugin':
        overrides = provider.get('generationModelLists', {})
        if kind in overrides:
            return overrides[kind]
        if 'generationModels' in provider:
            return provider['generationModels']
        return [model['upstream'] for model in provider.get('models', [])]
    return provider.get('imageModels' if kind == 'image' else 'generationModels', [])


def clear_selections(settings, provider_ids):
    cleared = {}
    for kind, row in settings.items():
        if row['providerId'] in provider_ids:
            updated = {**row, 'providerId': '', 'model': ''}
            if kind == 'transcription':
                updated['voiceInputEnabled'] = False
            cleared[kind] = updated
        else:
            cleared[kind] = row
    return cleared


def repair_correction_selection(data):
    settings = data.get('multimodal', {})
    row = settings.get('transcription', {})
    if not row.get('correctionProviderId'):
        return
    provider = next((p for p in data['providers'] if p['id'] == row['correctionProviderId']), None)
    if (not provider or provider['api'] in MULTIMODAL_APIS or is_generation_plugin(provider)
            or not any(m['alias'] == row['correctionModel'] for m in provider['models'])):
        data['multimodal'] = {**settings, 'transcription': {**row, 'correctionProviderId': '', 'correctionModel': ''}}


def validate(value):
    """Validate a settings patch before merging it into the saved selections."""
    if not isinstance(value, dict) or set(value) - set(DEFAULTS):
        raise ValueError('多模态设置无效 / Invalid multimodal settings')
    result = {}
    for kind, row in value.items():
        if not isinstance(row, dict) or set(row) - set(DEFAULTS[kind]):
            raise ValueError('多模态设置字段无效 / Invalid generation settings fields')
        clean = {}
        for key, item in row.items():
            if isinstance(DEFAULTS[kind][key], bool):
                if type(item) is not bool:
                    raise ValueError('多模态开关必须为布尔值 / Invalid multimodal switch')
            elif key == 'count':
                if type(item) is not int or not 1 <= item <= 10:
                    raise ValueError('图片数量应为 1–10 / Image count must be 1–10')
            elif key == 'speed':
                if type(item) not in (int, float) or not math.isfinite(item) or not .25 <= item <= 4:
                    raise ValueError('语速应为 0.25–4 / Speech speed must be 0.25–4')
            else:
                if not isinstance(item, str) or len(item) > 512 or any(ord(c) < 32 for c in item):
                    raise ValueError('多模态设置文本无效 / Invalid generation settings text')
                item = item.strip()
                if kind == 'video' and key == 'seconds' and item:
                    if not re.fullmatch(r'[0-9]+', item) or int(item) <= 0:
                        raise ValueError('视频时长应为正整数秒或留空 / Video duration must be positive integer seconds or blank')
                if kind == 'video' and key == 'size' and item:
                    if not re.fullmatch(r'[0-9]+x[0-9]+', item) or any(int(n) <= 0 for n in item.split('x')):
                        raise ValueError('视频分辨率应为正整数宽x高或留空 / Video resolution must be positive WIDTHxHEIGHT or blank')
                if key == 'format' and item not in (IMAGE_FORMATS if kind == 'image' else SPEECH_FORMATS):
                    raise ValueError('生成格式无效 / Invalid generation format')
            clean[key] = item
        result[kind] = clean
    return result


def normalize(value):
    """Old profiles need no migration action; invalid optional values use defaults."""
    result = copy.deepcopy(DEFAULTS)
    if not isinstance(value, dict):
        return result
    for kind, default in DEFAULTS.items():
        row = value.get(kind)
        if not isinstance(row, dict):
            continue
        for key in default:
            if key not in row:
                continue
            try:
                result[kind].update(validate({kind: {key: row[key]}})[kind])
            except ValueError:
                pass
    return result
