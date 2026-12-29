"""Use an ASR supplier for recordings and the Pi audio recognition tool."""
from __future__ import annotations

import base64
import binascii
from contextlib import nullcontext
import json
import uuid
from pathlib import Path

from umeko_provider_sdk import ProviderError, current_request_cancelled

from .generation import _Transport, selection
from .request_headers import build

AUDIO_LIMIT = 16 * 1024 * 1024
AUDIO_TYPES = {
    '.wav': 'audio/wav', '.mp3': 'audio/mpeg', '.mpga': 'audio/mpeg',
    '.m4a': 'audio/mp4', '.mp4': 'audio/mp4', '.webm': 'audio/webm',
    '.ogg': 'audio/ogg', '.flac': 'audio/flac',
}


def transcription_selection(data):
    return selection(data, 'transcription')


def recognize(gateway, audio, filename, *, for_tool=False, selected=None, language=''):
    provider, model, settings = selected or transcription_selection(gateway.store.data)
    if for_tool and not settings['toolEnabled']:
        raise ValueError('音频识别工具已关闭')
    if not audio or len(audio) > AUDIO_LIMIT:
        raise ValueError('音频为空或超过 16 MiB')
    extension = Path(filename).suffix.lower()
    mime = AUDIO_TYPES.get(extension)
    if not mime:
        raise ValueError('不支持的音频文件格式')
    try:
        if provider['api'] == 'plugin':
            parameters = {'filename': 'audio' + extension}
            if language:
                parameters['language'] = language
            result = gateway.plugins.transcribe(provider['id'], model, audio, parameters)
            if isinstance(result, dict):
                result = result.get('text')
        else:
            result = _openai_transcription(gateway, provider, model, audio, extension, mime, language)
    except ProviderError as error:
        raise ValueError(str(error)) from None
    if not isinstance(result, str) or len(result) > 100_000:
        raise ValueError('供应商返回了无效的转写结果')
    return result.strip()


def transcribe(gateway, audio_wav, *, language='', selected=None):
    """Transcribe a recording using a frozen selection when one is supplied.

    Voice input owns the lifetime of its selection.  Keeping the optional
    argument here also lets gateway callers pass a GenerationContext snapshot
    without making the legacy direct-call path resolve a context.
    """
    if selected is None:
        selected = transcription_selection(gateway.store.data)
    else:
        # A recording keeps identity and options, never a stale credential.
        from .generation_context import SNAPSHOT_PROVIDER_REMOVED
        original, model, settings = selected
        live = next((p for p in gateway.store.data['providers'] if p['id'] == original['id']), None)
        if not live or any(live.get(k) != original.get(k) for k in ('api', 'baseUrl', 'pluginId')):
            raise ValueError(SNAPSHOT_PROVIDER_REMOVED)
        selected = (live, model, settings)
    provider, model, _ = selected
    text = recognize(gateway, audio_wav, 'audio.wav', selected=selected, language=language)
    return {'text': text, 'provider': provider.get('name', ''), 'model': model}


def recognize_request(gateway, body, *, selected=None):
    filename, data = body.get('filename'), body.get('audio')
    if (not isinstance(filename, str) or len(filename) > 180
            or not isinstance(data, str) or len(data) > (AUDIO_LIMIT + 2) // 3 * 4):
        raise ValueError('无效的音频识别请求')
    try:
        audio = base64.b64decode(data, validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError('音频数据编码无效') from error
    return {'text': recognize(gateway, audio, filename, for_tool=True, selected=selected)}


def _openai_transcription(gateway, provider, model, audio, extension, mime, language=''):
    boundary = 'umeko-' + uuid.uuid4().hex
    language_part = ''
    if language:
        language_part = f'--{boundary}\r\nContent-Disposition: form-data; name="language"\r\n\r\n{language}\r\n'
    payload = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="model"\r\n\r\n{model}\r\n'
        + language_part
        + f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="audio{extension}"'
        f'\r\nContent-Type: {mime}\r\n\r\n'
    ).encode('utf-8') + audio + f'\r\n--{boundary}--\r\n'.encode('ascii')
    headers, omitted = build(gateway.store.data.get('requestHeaders'), provider)
    headers = {name: value for name, value in headers.items() if name.lower() != 'content-type'}
    headers['Content-Type'] = f'multipart/form-data; boundary={boundary}'
    occupancy = (gateway.http_multimodal(provider)
                 if hasattr(gateway, 'http_multimodal') else nullcontext())
    with occupancy:
        with _Transport(provider.get('proxy'), current_request_cancelled(),
                        omitted=omitted - {'content-type'}) as transport:
            response, _ = transport.request(provider['baseUrl'].rstrip('/') + '/audio/transcriptions',
                                            headers, [], payload)
    value = json.loads(response)
    return value.get('text') if isinstance(value, dict) else None
