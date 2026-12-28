"""Multimodal selections reference existing provider accounts."""
from __future__ import annotations

import copy
import math
import re

GENERATION_APIS = ('image', 'speech', 'video', 'transcription')
MULTIMODAL_APIS = ('image', 'speech', 'video', 'transcription', 'decision', 'embedding')

OPENAI_IMAGE_MODEL_IDS = (
    'gpt-image-2.6-sunburst',
    'gpt-image-2.6-flare',
    'gpt-image-2.5-sunburst',
    'gpt-image-2.5-flare',
    'gpt-image-1.5',
    'gpt-image-1',
    'dall-e-3',
)
# Published image models only. Preview aliases are duplicates of these models.
GEMINI_IMAGE_CATALOG = {
    'gemini-nano-banana-3': ('Nano Banana 3', ('1K', '2K', '4K', '8K')),
    'gemini-nano-banana-2.1': ('Nano Banana 2.1', ('1K', '2K', '4K')),
    'gemini-3.1-flash-image': ('Nano Banana 2', ('512', '1K', '2K', '4K')),
    'gemini-3.1-flash-lite-image': ('Nano Banana 2 Lite', ('1K',)),
    'gemini-3-pro-image': ('Nano Banana Pro', ('1K', '2K', '4K')),
    'gemini-2.5-flash-image': ('Nano Banana', ()),
}
GEMINI_DECISION_MODEL_IDS = ('gemini-decision-2', 'gemini-decision-1')
OPENAI_EMBEDDING_MODEL_IDS = ('text-embedding-3-large', 'text-embedding-3-small')
GEMINI_EMBEDDING_MODEL_IDS = ('gemini-embedding-001',)


def is_openai_chat_provider(provider):
    if not isinstance(provider, dict) or provider.get('api') != 'openai':
        return False
    base = str(provider.get('baseUrl') or '').strip().lower()
    return provider.get('presetId') == 'codex' or '://api.openai.com' in base


def is_gemini_chat_provider(provider):
    if not isinstance(provider, dict) or provider.get('api') != 'openai':
        return False
    base = str(provider.get('baseUrl') or '').strip().lower()
    return provider.get('presetId') == 'gemini' or '://generativelanguage.googleapis.com' in base


def validate_image_prompt_instructions(value):
    if (not isinstance(value, str) or len(value) > 8000
            or any(ord(char) < 32 and char not in '\t\r\n' for char in value)):
        raise ValueError('提示词说明须为不超过 8000 字符的文本 / Prompt instructions must be text of at most 8000 characters')
    return value.replace('\r\n', '\n').replace('\r', '\n').strip()


def validate_expressive_prompt_extra(value):
    if (not isinstance(value, str) or len(value) > 4000
            or any(ord(char) < 32 and char not in '\t\r\n' for char in value)):
        raise ValueError('自定义语气提示词须为不超过 4000 字符的文本 / Expressive prompt extra must be text of at most 4000 characters')
    return value.replace('\r\n', '\n').replace('\r', '\n').strip()


def image_prompt_instructions(provider):
    try:
        return validate_image_prompt_instructions(provider.get('imagePromptInstructions', ''))
    except ValueError:
        return ''


DEFAULTS = {
    'image': {'providerId': '', 'model': '', 'size': '', 'quality': '', 'count': 1, 'format': '', 'toolEnabled': True},
    'speech': {
        'providerId': '',
        'model': '',
        'voice': '',
        'format': 'mp3',
        'speed': 1.0,
        'toolEnabled': True,
        'language': 'zh',
        'steps': 6,
        'decoder': 'fast-24k',
        'expressivePromptEnabled': False,
        'expressivePromptExtra': '',
    },
    'video': {'providerId': '', 'model': '', 'seconds': '', 'size': '', 'toolEnabled': True},
    'transcription': {'providerId': '', 'model': '', 'correctionProviderId': '', 'correctionModel': '',
                      'toolEnabled': False, 'voiceInputEnabled': False, 'microphoneId': ''},
    'audioUnderstanding': {'providerId': '', 'model': '', 'autoAnalyze': False, 'toolEnabled': True},
    'decision': {'providerId': '', 'model': '', 'toolEnabled': True},
    'embedding': {'providerId': '', 'model': '', 'dimensions': ''},
}
IMAGE_FORMATS = ('', 'png', 'jpeg', 'webp')
SPEECH_FORMATS = ('mp3', 'opus', 'aac', 'flac', 'wav', 'pcm')
IRODORI_SERVICE = 'irodori-tts'
IRODORI_CAPABILITY = 'speech-irodori-service'
IRODORI_PROVIDER_ID = 'local-irodori-tts'
IRODORI_MODELS = (
    'irodori-v5-zh-mf',
    'irodori-v5-zh-rf',
    'irodori-v5-ja-mf',
    'irodori-v5-ja-rf',
)
IRODORI_DEFAULT_MODEL = 'irodori-v5-zh-mf'
IRODORI_LANGUAGES = ('zh', 'ja', 'auto')
IRODORI_DECODERS = ('fast-24k', 'distilled-48k', 'dacvae-48k')
IRODORI_FORMATS = ('wav', 'mp3', 'opus', 'pcm')
LOCAL_TTS_PROVIDER = 'umeko-tts-provider'
QWEN_TTS = 'haidass-qwen3-tts'
IRODORI_TTS = 'haidass-irodori-tts'
QWEN_CUSTOM = 'qwen3-tts-0.6b-customvoice'
QWEN_BASE = 'qwen3-tts-0.6b-base'
QWEN_VOICES = ('vivian', 'serena', 'uncle_fu', 'dylan', 'eric', 'ryan', 'aiden', 'ono_anna', 'sohee')


def is_irodori_provider(provider):
    if not isinstance(provider, dict):
        return False
    return (provider.get('localCapability') == IRODORI_CAPABILITY
            or provider.get('pluginId') == IRODORI_SERVICE
            or provider.get('presetId') == IRODORI_SERVICE)


def is_generation_plugin(provider):
    return provider.get('api') == 'plugin' and bool(
        provider.get('generationCapabilities') or provider.get('generationOnly'))


def is_embedding_plugin(provider):
    return provider.get('api') == 'plugin' and provider.get('generationCapabilities') == ['embedding']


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
        if is_embedding_plugin(provider):
            continue
        if 'generationModels' not in provider:
            provider['generationModels'] = list(dict.fromkeys(
                row['upstream'] for row in provider.get('models') or []
                if isinstance(row, dict) and isinstance(row.get('upstream'), str) and row['upstream']))
        provider['models'] = []
    if selected_generation:
        fallback = next((row for row in providers if row.get('models') and not is_generation_plugin(row)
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
        if kind == 'embedding' and is_embedding_plugin(provider):
            return [model['alias'] for model in provider.get('models', []) if model.get('hidden') is not True]
        if 'generationModels' in provider:
            models = provider['generationModels']
            return list(provider.get('speechVoices', {})) if kind == 'speech' and not models else models
        return [model['upstream'] for model in provider.get('models', [])]
    if kind == 'image' and is_openai_chat_provider(provider):
        return list(OPENAI_IMAGE_MODEL_IDS)
    if kind == 'image' and is_gemini_chat_provider(provider):
        return list(GEMINI_IMAGE_CATALOG)
    if kind == 'decision' and is_gemini_chat_provider(provider):
        return list(GEMINI_DECISION_MODEL_IDS)
    if kind == 'embedding':
        if provider.get('api') == 'embedding':
            return provider.get('generationModels', [])
        if is_openai_chat_provider(provider):
            return list(OPENAI_EMBEDDING_MODEL_IDS)
        if is_gemini_chat_provider(provider):
            return list(GEMINI_EMBEDDING_MODEL_IDS)
    return provider.get('imageModels' if kind == 'image' else 'generationModels', [])


def speech_voices(provider):
    return {**(provider.get('speechVoices') or {}), **(provider.get('speechVoiceLists') or {})}


def update_speech_voices(provider, edits, models):
    from umeko_provider_sdk.packages import validate_speech_voices
    patch = validate_speech_voices(edits, ('speech',), allow_empty=True)
    if any(model not in models for model in patch):
        raise ValueError('请先配置音色对应的模型')
    return {model: rows for model, rows in {**(provider.get('speechVoiceLists') or {}), **patch}.items() if model in models}


def default_speech_voice(provider, model):
    voices = speech_voices(provider).get(model, [])
    if is_irodori_provider(provider):
        return voices[0]['id'] if voices else ''
    return voices[0]['id'] if voices and (provider.get('api') != 'plugin' or provider.get('localCapability') == 'speech-qwen3') else ''


def speech_output_limits(provider):
    if is_irodori_provider(provider):
        return IRODORI_FORMATS, (.5, 2.)
    if provider.get('pluginId') == QWEN_TTS:
        return ('wav',), (1., 1.)
    # The released local TTS worker accepts only WAV and speeds from .5 to 2.
    if provider.get('pluginId') in (LOCAL_TTS_PROVIDER, IRODORI_TTS):
        return ('wav',), (.5, 2)
    return SPEECH_FORMATS, (.25, 4)


def speech_options(provider, values):
    formats, (slowest, fastest) = speech_output_limits(provider)
    return {**values, 'format': values['format'] if values['format'] in formats else formats[0],
            'speed': min(fastest, max(slowest, values['speed']))}


def preserve_legacy_speech_voice(data):
    row = normalize(data.get('multimodal'))['speech']
    model, voice = row['model'], row['voice']
    if not model or not voice or len(model) > 200 or len(voice) > 200:
        return
    provider = next((p for p in data['providers'] if p['id'] == row['providerId']), None)
    if not provider or (provider.get('api') != 'speech' and (
            provider.get('api') != 'plugin' or 'speech' not in provider.get('generationCapabilities', []))):
        return
    voices = speech_voices(provider).get(model, [])
    if len(voices) < 100 and not any(item['id'] == voice for item in voices):
        provider['speechVoiceLists'] = {**(provider.get('speechVoiceLists') or {}),
                                        model: [*voices, {'id': voice, 'name': voice[:80]}]}


def repair_edited_voice(row, provider, edits):
    if row['providerId'] != provider['id'] or row['model'] not in edits:
        return row
    if row['voice'] in {voice['id'] for voice in speech_voices(provider).get(row['model'], [])}:
        return row
    return {**row, 'voice': default_speech_voice(provider, row['model'])}


def clear_selections(settings, provider_ids, *, disable_tools=()):
    cleared = {}
    for kind, row in settings.items():
        if row['providerId'] in provider_ids:
            updated = {**row, 'providerId': '', 'model': ''}
            if row['providerId'] in disable_tools and 'toolEnabled' in updated:
                updated['toolEnabled'] = False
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
            elif kind == 'speech' and key == 'steps':
                if type(item) is not int or not 1 <= item <= 64:
                    raise ValueError('推理步数应为 1–64 的整数 / Inference steps must be an integer from 1 to 64')
            elif key == 'speed':
                if type(item) not in (int, float) or not math.isfinite(item) or not .25 <= item <= 4:
                    raise ValueError('语速应为 0.25–4 / Speech speed must be 0.25–4')
            elif kind == 'speech' and key == 'expressivePromptExtra':
                item = validate_expressive_prompt_extra(item)
            else:
                if not isinstance(item, str) or len(item) > 512 or any(ord(c) < 32 for c in item):
                    raise ValueError('多模态设置文本无效 / Invalid generation settings text')
                item = item.strip()
                if kind == 'speech' and key == 'language' and item not in IRODORI_LANGUAGES:
                    raise ValueError('语音语言须为 zh、ja 或 auto / Speech language must be zh, ja or auto')
                if kind == 'speech' and key == 'decoder' and item not in IRODORI_DECODERS:
                    raise ValueError('解码器须为 fast-24k、distilled-48k 或 dacvae-48k / Invalid speech decoder')
                if kind == 'video' and key == 'seconds' and item:
                    if not re.fullmatch(r'[0-9]+', item) or int(item) <= 0:
                        raise ValueError('视频时长应为正整数秒或留空 / Video duration must be positive integer seconds or blank')
                if kind == 'video' and key == 'size' and item:
                    if not re.fullmatch(r'[0-9]+x[0-9]+', item) or any(int(n) <= 0 for n in item.split('x')):
                        raise ValueError('视频分辨率应为正整数宽x高或留空 / Video resolution must be positive WIDTHxHEIGHT or blank')
                if kind == 'embedding' and key == 'dimensions' and item:
                    if not re.fullmatch(r'[0-9]+', item) or int(item) <= 0 or int(item) > 65536:
                        raise ValueError('向量维度应为 1–65536 的正整数或留空 / Embedding dimensions must be a positive integer or blank')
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
