"""Bounded media generation using existing provider accounts and image presets.

Successful binary/base64 bodies are deliberately excluded from HTTP diagnostics.
Compatibility retries preserve user options and share provider rejection memory.
"""
from __future__ import annotations

import base64
import binascii
import errno
import http.client
import io
import json
import select
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from umeko_provider_sdk import ProviderError, current_request_cancelled
from umeko_provider_sdk.compatibility import compatible_open, raise_api_error
from umeko_provider_sdk.network import network_scope, proxy_handler, tls_context
from .credentials import cached_provider_key, provider_key
from .multimodal_settings import (
    GENERATION_APIS, IRODORI_LANGUAGES, MULTIMODAL_APIS, image_prompt_instructions,
    is_gemini_chat_provider, is_irodori_provider, is_openai_chat_provider, normalize, speech_options,
)
from .provider_errors import format_http_error, safe_text

MAX_RESPONSE = 48 * 1024 * 1024
MAX_MEDIA = 32 * 1024 * 1024
TIMEOUT = 90
FORMATS = {'mp3': 'audio/mpeg', 'opus': 'audio/ogg', 'aac': 'audio/aac',
           'flac': 'audio/flac', 'wav': 'audio/wav', 'pcm': 'audio/pcm'}


class GenerationCancelled(ConnectionError):
    """A caller cancellation is not a provider failure or a retry request."""


class VideoJobFailed(ProviderError):
    """A terminal remote job failure carries a public, sanitized reason."""


def capabilities(provider):
    api = provider.get('api')
    if api in MULTIMODAL_APIS:
        return [api]
    if api == 'plugin':
        return provider.get('generationCapabilities', [])
    if is_openai_chat_provider(provider):
        return ['image', 'embedding']
    if is_gemini_chat_provider(provider):
        return ['decision', 'embedding', 'image']
    return []


def selection(data, kind):
    if kind not in MULTIMODAL_APIS:
        raise ValueError('不支持的多模态类型 / Unsupported multimodal capability')
    settings = normalize(data.get('multimodal'))[kind]
    provider = next((p for p in data.get('providers', []) if p.get('id') == settings['providerId']), None)
    if not provider or kind not in capabilities(provider):
        raise ValueError('请先在设置中选择支持此生成类型的供应商')
    model = settings.get('model', '').strip()
    if not model:
        raise ValueError('请先配置生成模型 ID')
    irodori = kind == 'speech' and is_irodori_provider(provider)
    reused_chat = provider.get('api') == 'openai' and (is_openai_chat_provider(provider) or is_gemini_chat_provider(provider))
    if not irodori and (provider.get('api') in MULTIMODAL_APIS or reused_chat) and not provider.get('key'):
        raise ValueError('请先配置供应商 API Key')
    if irodori:
        from .irodori_tts import inspect_model_dir, normalize_irodori_config, validate_server_url
        iro_cfg = normalize_irodori_config(provider.get('irodori'))
        if iro_cfg['deployMode'] == 'url':
            validate_server_url(iro_cfg['serverUrl'])
        else:
            discovered = inspect_model_dir(iro_cfg.get('modelDir', ''), iro_cfg.get('binaryPath', ''))
            if not discovered.get('ready'):
                raise ValueError('Irodori-TTS 本地引擎、模型权重、DACVAE 或 tokenizer 尚未配置完成')
    elif provider.get('api') in MULTIMODAL_APIS or reused_chat:
        from .gateway import validate_base_url
        validate_base_url(provider.get('baseUrl', ''))
    if kind == 'image' and (provider.get('api') == 'image' or reused_chat):
        from .image_providers import profile
        profile(provider, model)
    if kind == 'speech' and provider.get('api') != 'plugin' and not irodori and not settings.get('voice', '').strip():
        raise ValueError('请先配置语音 voice')
    if kind == 'speech':
        settings = speech_options(provider, settings)
    return provider, model, settings


def generation_config(data):
    """Public tool descriptions only; selections are resolved again per request."""
    result = {}
    ui_language = ((data.get('ui') or {}).get('language') if isinstance(data, dict) else None) or 'zh'
    for kind in GENERATION_APIS:
        try:
            provider, model, settings = selection(data, kind)
            if not settings['toolEnabled']:
                result[kind] = None
                continue
            result[kind] = {'provider': provider.get('name', ''), 'model': model}
            if kind == 'image' and (instructions := image_prompt_instructions(provider)):
                result[kind].update(providerId=provider['id'], promptInstructions=instructions)
            if kind == 'speech' and is_irodori_provider(provider):
                result[kind].update(
                    providerId=provider['id'],
                    irodori=True,
                    language=settings.get('language', 'zh'),
                    expressivePromptEnabled=bool(settings.get('expressivePromptEnabled', False)),
                )
                if settings.get('expressivePromptEnabled') is True:
                    from .irodori_tts import build_expressive_prompt_guide
                    guide = build_expressive_prompt_guide(
                        language=ui_language,
                        extra=settings.get('expressivePromptExtra', ''),
                    )
                    if guide:
                        result[kind]['promptInstructions'] = guide
            if kind == 'image' and provider.get('api') != 'plugin':
                from .image_providers import profile
                preset = profile(provider, model)
                result[kind].update(maxCount=preset['maxCount'], formats=list(preset['formats']))
                if preset['protocol'] == 'gemini':
                    result[kind]['sizeTiers'] = preset['sizeTiers']
        except (ValueError, TypeError, KeyError):
            result[kind] = None
    return result


def multimodal_tools_config(data):
    """Public tool availability for video/audio understanding, fast decision, and embeddings."""
    from .model_capabilities import normalize_audio_input, normalize_video_input
    providers = data.get('providers', [])
    settings = normalize(data.get('multimodal'))
    vision_cfg = data.get('auxiliaryVision') or {}
    result = {'video': None, 'audioUnderstanding': None, 'decision': None, 'embedding': None}

    vid_pid = vision_cfg.get('videoProviderId', '')
    vid_model = vision_cfg.get('videoModel', '')
    if vid_pid and vid_model:
        provider = next((p for p in providers if p.get('id') == vid_pid), None)
        model_row = next((m for m in (provider or {}).get('models', [])
                          if m.get('alias') == vid_model and normalize_video_input(m)['videoInput']), None)
        if provider and model_row:
            result['video'] = {
                'enabled': True,
                'providerId': provider['id'],
                'provider': provider.get('name', ''),
                'model': model_row.get('upstream') or vid_model,
                'alias': vid_model,
            }

    aud_cfg = settings.get('audioUnderstanding', {})
    if aud_cfg.get('providerId') and aud_cfg.get('model') and aud_cfg.get('toolEnabled', True):
        provider = next((p for p in providers if p.get('id') == aud_cfg['providerId']), None)
        model_row = next((m for m in (provider or {}).get('models', [])
                          if m.get('alias') == aud_cfg['model'] and normalize_audio_input(m)['audioInput']), None)
        if provider and model_row:
            result['audioUnderstanding'] = {
                'enabled': True,
                'providerId': provider['id'],
                'provider': provider.get('name', ''),
                'model': model_row.get('upstream') or aud_cfg['model'],
                'alias': aud_cfg['model'],
                'autoAnalyze': bool(aud_cfg.get('autoAnalyze', False)),
            }

    try:
        dec_provider, dec_model, dec_settings = selection(data, 'decision')
        if dec_settings.get('toolEnabled', True):
            result['decision'] = {
                'enabled': True,
                'providerId': dec_provider['id'],
                'provider': dec_provider.get('name', ''),
                'model': dec_model,
            }
    except (ValueError, TypeError, KeyError):
        pass

    try:
        emb_provider, emb_model, emb_settings = selection(data, 'embedding')
        result['embedding'] = {
            'providerId': emb_provider['id'],
            'provider': emb_provider.get('name', ''),
            'model': emb_model,
            'dimensions': emb_settings.get('dimensions', ''),
        }
    except (ValueError, TypeError, KeyError):
        pass

    return result


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError('供应商返回重定向；请使用最终服务地址')


class _Transport:
    """Retain duplicate socket handles so cancellation also interrupts header waits.

    urllib closes the connection's socket wrapper after constructing a response;
    a duplicate still permits shutdown while that response's file is being read.
    DNS is resolved by the OS, then cancellation is checked before connecting.
    """
    def __init__(self, settings, cancelled, timeout=TIMEOUT, *, omitted=(), memory=None, scope=()):
        self.cancelled = cancelled
        self.timeout = timeout
        self.memory, self.scope = memory, scope
        self.done = threading.Event()
        self.lock = threading.Lock()
        self.handles = []
        owner = self

        class HTTP(http.client.HTTPConnection):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self._create_connection = owner.connect

        class HTTPS(http.client.HTTPSConnection):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self._create_connection = owner.connect

        class HTTPHandler(urllib.request.HTTPHandler):
            def http_open(self, request):
                return self.do_open(HTTP, request)

        class HTTPSHandler(urllib.request.HTTPSHandler):
            def https_open(self, request):
                return self.do_open(HTTPS, request, context=self._context)

        from .request_headers import OmitHeaders
        self.opener = urllib.request.build_opener(proxy_handler(settings),
            HTTPHandler(), HTTPSHandler(context=tls_context(settings)), _NoRedirect(), OmitHeaders(omitted))
        self.watcher = threading.Thread(target=self._watch, daemon=True)

    def check(self):
        if self.cancelled.is_set():
            raise GenerationCancelled('生成已取消')

    def connect(self, address, timeout=TIMEOUT, source_address=None, **kwargs):
        self.check()
        deadline = time.monotonic() + timeout
        failure = None
        for family, kind, protocol, _, sockaddr in socket.getaddrinfo(address[0], address[1], 0, socket.SOCK_STREAM):
            self.check()
            sock = socket.socket(family, kind, protocol)
            try:
                if source_address:
                    sock.bind(source_address)
                sock.setblocking(False)
                status = sock.connect_ex(sockaddr)
                pending = (errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY, 10035, 10036, 10037)
                while status:
                    if status not in pending:
                        raise OSError(status, '供应商连接失败')
                    self.check()
                    if time.monotonic() >= deadline:
                        raise TimeoutError('供应商连接超时')
                    _, ready, errors = select.select([], [sock], [sock], .05)
                    if ready or errors:
                        status = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                self.check()
                sock.settimeout(timeout)
                handle = sock.dup()
                with self.lock:
                    self.handles.append(handle)
                self.check()
                return sock
            except BaseException as exc:
                sock.close()
                if isinstance(exc, GenerationCancelled):
                    raise
                failure = exc
        raise failure or OSError('供应商地址不可用')

    def _watch(self):
        while not self.done.wait(.025):
            if self.cancelled.is_set():
                with self.lock:
                    for handle in self.handles:
                        try:
                            handle.shutdown(socket.SHUT_RDWR)
                        except OSError:
                            pass
                return

    def __enter__(self):
        self.check()
        self.watcher.start()
        return self

    def __exit__(self, *_):
        self.done.set()
        self.watcher.join(timeout=1)
        with self.lock:
            for handle in self.handles:
                handle.close()

    def request(self, url, headers, records, data=None, method=None, *, automatic=()):
        self.check()
        method = method or ('POST' if data is not None else 'GET')
        first_attempt = len(records)
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with compatible_open(self.opener, request, timeout=self.timeout, memory=self.memory,
                                 scope=self.scope, automatic=automatic, records=records,
                                 cancelled=self.cancelled) as response:
                raw = self.read(response, MAX_RESPONSE)
                record = records[-1]
                record['response']['bytes'] = len(raw)
                # Some services report API errors with HTTP 200, including on
                # binary media routes. Keep their JSON cause in diagnostics.
                if (response.headers.get_content_type() == 'application/json'
                        or raw.lstrip().startswith((b'{', b'['))):
                    try:
                        payload = json.loads(raw)
                    except (ValueError, UnicodeError):
                        pass
                    else:
                        raise_api_error(payload)
                record['response']['body'] = ''
                return raw, response.headers
        except urllib.error.HTTPError as exc:
            try:
                record = records[-1]
                record['response'].update(status=exc.code, headers=dict(exc.headers))
                record['response']['body'] = self.read(exc, 64 * 1024, truncate=True).decode('utf-8', 'replace')
            finally:
                exc.close()
            raise ValueError(format_http_error(exc.code, record['response']['body'], exc.headers,
                                              list(headers.values()))) from None
        except Exception:
            self.check()
            raise
        finally:
            for record in records[first_attempt:]:
                request_record = record.get('request', {})
                request_record['url'] = urllib.parse.urlunsplit(
                    urllib.parse.urlsplit(request_record.get('url', url))._replace(query=''))

    def read(self, response, limit, truncate=False):
        declared = response.headers.get('Content-Length')
        if not truncate and declared and int(declared) > limit:
            raise ValueError('生成结果超过大小限制')
        chunks, size = [], 0
        while size <= limit:
            self.check()
            chunk = response.read(min(64 * 1024, limit + 1 - size))
            self.check()
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        if size > limit:
            if not truncate:
                raise ValueError('生成结果超过大小限制')
        return b''.join(chunks)[:limit]


def _convert_image(data, target):
    """Best-effort local export. Keep the original if conversion exceeds our limits."""
    from PIL import Image, ImageOps

    try:
        with Image.open(io.BytesIO(data), formats=('PNG', 'JPEG', 'WEBP')) as image:
            # Bound decoded memory separately from the compressed provider response.
            if image.width * image.height > 24_000_000 or getattr(image, 'is_animated', False):
                return None
            ImageOps.exif_transpose(image, in_place=True)
            if target == 'jpeg' and image.has_transparency_data:
                rgba = image.convert('RGBA')
                image = Image.new('RGB', rgba.size, 'white')
                image.paste(rgba, mask=rgba.getchannel('A'))
            elif target == 'jpeg' and image.mode != 'RGB':
                image = image.convert('RGB')
            output = io.BytesIO()
            image.save(output, target, **({'quality': 95} if target != 'png' else {}))
            if 0 < output.tell() <= MAX_MEDIA:
                return output.getvalue()
    except (OSError, ValueError, KeyError, Image.DecompressionBombError):
        return None
    return None


def _media(data, kind, format='', content_type=''):
    if not isinstance(data, bytes) or not data or len(data) > MAX_MEDIA:
        raise ValueError('供应商返回空白、无效或过大的媒体结果')
    if kind == 'image':
        if data.startswith(b'\x89PNG\r\n\x1a\n'):
            mime, extension = 'image/png', 'png'
        elif data.startswith(b'\xff\xd8\xff'):
            mime, extension = 'image/jpeg', 'jpg'
        elif data[:4] == b'RIFF' and data[8:12] == b'WEBP':
            mime, extension = 'image/webp', 'webp'
        elif data[:6] in (b'GIF87a', b'GIF89a'):
            mime, extension = 'image/gif', 'gif'
        else:
            raise ValueError('供应商返回的图片格式不受支持')
        if format in ('png', 'jpeg', 'webp') and mime != 'image/' + format and mime != 'image/gif':
            converted = _convert_image(data, format)
            if converted:
                return _media(converted, kind)
    elif kind == 'video':
        if data[4:8] != b'ftyp' or (content_type and content_type not in ('video/mp4', 'application/octet-stream')):
            raise ValueError('供应商返回的响应不是 MP4 视频')
        mime, extension = 'video/mp4', 'mp4'
    else:
        extension = format or 'mp3'
        mime = FORMATS[extension]
        if content_type and not (content_type.startswith('audio/') or content_type == 'application/octet-stream'):
            raise ValueError('供应商返回的响应不是音频')
    return {'data': base64.b64encode(data).decode('ascii'), 'mimeType': mime, 'extension': extension}


def _video_progress(value, on_progress, transport):
    transport.check()
    if not isinstance(value, dict):
        raise ValueError('供应商返回的视频任务无效')
    job_id, status, progress = value.get('id'), value.get('status'), value.get('progress', 0)
    if (not isinstance(job_id, str) or not job_id or len(job_id) > 200
            or status not in ('queued', 'in_progress', 'completed', 'failed')
            or type(progress) is not int or not 0 <= progress <= 100):
        raise ValueError('供应商返回的视频任务状态无效')
    if on_progress:
        on_progress({'id': job_id, 'status': status, 'progress': progress})
    transport.check()
    return job_id, status


def _delete_video(provider, url, headers, omitted=()):
    """Cancellation cleanup has its own bounded lifetime and no caller stop event.

    A daemon also bounds OS DNS waits, which socket shutdown cannot interrupt.
    Deletion is best effort: some providers only delete terminal jobs.
    """
    stop = threading.Event()
    def delete():
        try:
            with _Transport(provider.get('proxy'), stop, timeout=2, omitted=omitted) as cleanup:
                cleanup.request(url, headers, [], method='DELETE')
        except Exception:
            pass
    worker = threading.Thread(target=delete, daemon=True)
    worker.start()
    worker.join(timeout=2)
    stop.set()


def _openai_video(provider, base, payload, transport, records, on_progress, poll_interval, headers=None, omitted=()):
    headers = headers if headers is not None else {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + provider_key(provider),
               'User-Agent': 'Umeko-Desktop'}
    job_id = None
    try:
        raw, _ = transport.request(base + '/videos', headers, records, json.dumps(payload).encode())
        value = json.loads(raw)
        # Keep a known ID even if the progress callback cancels this request.
        if isinstance(value, dict) and isinstance(value.get('id'), str) and value['id']:
            job_id = value['id']
        while True:
            received_id, status = _video_progress(value, on_progress, transport)
            if received_id != job_id:
                raise ValueError('供应商返回的视频任务 ID 不匹配')
            url = base + '/videos/' + urllib.parse.quote(job_id, safe='')
            if status == 'failed':
                error = value.get('error')
                reason = error.get('message') if isinstance(error, dict) else None
                raise VideoJobFailed('视频生成失败：' + (reason if isinstance(reason, str) and reason.strip() else '供应商未提供原因'))
            if status == 'completed':
                raw, response_headers = transport.request(url + '/content', headers, records)
                transport.check()
                return [_media(raw, 'video', content_type=response_headers.get_content_type())]
            if transport.cancelled.wait(poll_interval):
                transport.check()
            raw, _ = transport.request(url, headers, records)
            value = json.loads(raw)
    except Exception:
        if transport.cancelled.is_set():
            if job_id:
                _delete_video(provider, base + '/videos/' + urllib.parse.quote(job_id, safe=''), headers, omitted)
            raise GenerationCancelled('生成已取消') from None
        raise


def generate(gateway, body, on_progress=None, *, poll_interval=2.0, selected=None):
    if not isinstance(body, dict):
        raise ValueError('生成请求必须是对象')
    kind = body.get('kind')
    if kind not in ('image', 'speech', 'video'):
        raise ValueError('不支持的生成类型')
    data = gateway.store.data if selected is None else selected
    provider, model, defaults = selection(data, kind)
    saved = data.get('explicitFields', (data.get('multimodal') or {}).get(kind) or {})
    if not defaults['toolEnabled']:
        raise ValueError('对应的生成工具已关闭')
    text = body.get('text' if kind == 'speech' else 'prompt')
    if not isinstance(text, str) or not text.strip():
        raise ValueError('生成内容不能为空')
    if len(text) > 100_000:
        raise ValueError('生成内容过长')
    fields = {'image': ('size', 'quality', 'count', 'format'),
              'speech': ('voice', 'format', 'speed', 'lang', 'instructions'), 'video': ('seconds', 'size')}
    options = {key: body.get(key, defaults.get(key)) for key in fields[kind]}
    options = {key: value for key, value in options.items() if value is not None and value != ''}
    irodori = kind == 'speech' and is_irodori_provider(provider)
    seed_omitted = False
    if kind == 'image':
        if 'seed' in body:
            if type(body['seed']) is not int or not 0 <= body['seed'] < 2**31:
                raise ValueError('图片 seed 必须为 0 到 2147483647 的整数')
            options['seed'] = body['seed']
        if type(options.get('count', 1)) is not int or not 1 <= options.get('count', 1) <= 10:
            raise ValueError('图片数量必须为 1 到 10')
        if options.get('format', '') not in ('', 'png', 'jpeg', 'webp'):
            raise ValueError('图片格式必须为 png、jpeg 或 webp')
    elif kind == 'speech':
        from .multimodal_settings import speech_output_limits
        allowed_formats, (min_speed, max_speed) = speech_output_limits(provider)
        req_format = options.get('format', allowed_formats[0] if allowed_formats else 'mp3')
        if req_format not in FORMATS or (allowed_formats and req_format not in allowed_formats):
            raise ValueError(f'当前语音供应商不支持此音频格式：{req_format}（支持：{", ".join(allowed_formats)}）')
        voice = options.get('voice', '')
        if not isinstance(voice, str) or (provider.get('api') != 'plugin' and not irodori and not voice.strip()):
            raise ValueError('请先配置语音 voice')
        speed = options.get('speed', 1)
        if type(speed) not in (int, float) or not min_speed <= speed <= max_speed:
            raise ValueError(f'语速必须在 {min_speed} 到 {max_speed} 之间')
        if 'lang' in options:
            if not isinstance(options['lang'], str) or options['lang'].strip().lower() not in IRODORI_LANGUAGES:
                raise ValueError('语言覆盖必须为 zh、ja 或 auto')
            options['lang'] = options['lang'].strip().lower()
        if 'instructions' in options:
            instr = options['instructions']
            if (not isinstance(instr, str) or len(instr.strip()) > 1000
                    or any(ord(c) < 32 and c not in '\t\r\n' for c in instr)):
                raise ValueError('语音风格指令须为不超过 1000 字符的文本')
            options['instructions'] = instr.strip()
    else:
        if type(poll_interval) not in (int, float) or not 0 <= poll_interval <= 60:
            raise ValueError('视频轮询间隔无效')
        if 'seconds' in options and (not isinstance(options['seconds'], str) or not options['seconds'].isdigit()
                                     or len(options['seconds']) > 4 or int(options['seconds']) <= 0):
            raise ValueError('视频 seconds 必须为正整数字符串')
        if 'size' in options:
            size = options['size']
            if (not isinstance(size, str) or len(size) > 30 or len(size.split('x')) != 2
                    or any(not part.isdigit() or int(part) <= 0 for part in size.split('x'))):
                raise ValueError('视频 size 必须为 WIDTHxHEIGHT')
    for key in ('size', 'quality', 'voice'):
        if key in options and (not isinstance(options[key], str) or len(options[key]) > 200):
            raise ValueError('生成参数无效：' + key)
    cancelled = current_request_cancelled()
    records = []
    request = {'transport': provider['api'], 'model': model, 'kind': kind,
               'parameters': options, 'input': text}
    # Media calls on a shared chat account say nothing about chat parameter support.
    update_notice = provider['api'] in GENERATION_APIS or bool(provider.get('generationOnly'))
    try:
        from contextlib import nullcontext
        occupancy = nullcontext() if provider['api'] == 'plugin' else gateway.http_multimodal(provider)
        with occupancy, network_scope(provider.get('proxy'), records):
            if cancelled.is_set():
                raise GenerationCancelled('生成已取消')
            if irodori:
                iro_service = getattr(gateway, 'irodori_tts', None)
                if iro_service is not None:
                    synth = iro_service.synthesize_for_generation(provider, model, text, options, cancelled=cancelled)
                else:
                    from .irodori_tts import (
                        IrodoriTtsClient, IrodoriVoiceStore, normalize_irodori_config,
                    )
                    iro_cfg = normalize_irodori_config(provider.get('irodori'))
                    if iro_cfg['deployMode'] != 'url':
                        raise ValueError('Irodori-TTS 本地托管服务尚未初始化')
                    store_dir = getattr(gateway.store, 'directory', None)
                    voice_id = options.get('voice', '')
                    voice_entry = (IrodoriVoiceStore(store_dir, provider['id']).get(voice_id)
                                   if store_dir and voice_id else None)
                    synth = IrodoriTtsClient().synthesize(
                        iro_cfg['serverUrl'],
                        text,
                        lang=options.get('lang') or defaults.get('language', 'zh'),
                        model_id=model,
                        voice=voice_id,
                        voice_entry=voice_entry,
                        instructions=options.get('instructions', ''),
                        steps=defaults.get('steps'),
                        speed=options.get('speed', 1.0),
                        response_format=options.get('format', 'wav'),
                        cancelled=cancelled,
                    )
                items = [_media(synth['data'], 'speech', synth['format'], synth['contentType'])]
            elif provider['api'] == 'plugin':
                if gateway.plugins is None:
                    raise ProviderError('供应商插件不可用')
                if kind == 'video':
                    def plugin_progress(value):
                        if cancelled.is_set():
                            raise GenerationCancelled('生成已取消')
                        if on_progress:
                            on_progress(value)
                    values = gateway.plugins.generate(provider['id'], kind, model, text, options, on_progress=plugin_progress)
                else:
                    values = gateway.plugins.generate(provider['id'], kind, model, text, options)
                if not isinstance(values, list) or not 1 <= len(values) <= (options.get('count', 1) if kind == 'image' else 1):
                    raise ValueError('供应商返回的媒体列表无效')
                items = [_media(value['data'], kind, options.get('format', ''), value.get('mimeType', '')) for value in values]
            else:
                from .gateway import validate_base_url
                base = validate_base_url(provider['baseUrl'])
                payload = {'model': model}
                image_path = '/images/generations'
                gemini_image = kind == 'image' and (
                    is_gemini_chat_provider(provider) or provider.get('imageProtocol') == 'gemini')
                if kind == 'image':
                    if provider.get('api') == 'image' or gemini_image:
                        from .image_providers import request as image_request
                        image_path, payload = image_request(provider, model, text, options)
                    else:
                        payload.update(prompt=text, n=options.get('count', 1))
                        payload.update({k: options[k] for k in ('size', 'quality', 'seed') if k in options})
                        if options.get('format'):
                            payload['output_format'] = options['format']
                elif kind == 'speech':
                    payload.update(input=text, voice=options['voice'], response_format=options.get('format', 'mp3'), speed=options.get('speed', 1))
                    if options.get('instructions'):
                        payload['instructions'] = options['instructions']
                else:
                    payload.update(prompt=text, **options)
                automatic = set()
                # Only implicit defaults may be dropped on a parameter-specific rejection.
                if kind == 'image' and 'seed' in options and body.get('automaticSeed') is True:
                    automatic.add('generationConfig.seed' if gemini_image else
                                  'parameters.seed' if provider.get('imageProtocol') == 'dashscope' else 'seed')
                if kind == 'image' and 'count' not in body and 'count' not in saved:
                    automatic.add('n')
                elif kind == 'speech':
                    for setting, parameter in (('format', 'response_format'), ('speed', 'speed')):
                        if setting not in body and setting not in saved:
                            automatic.add(parameter)
                from .request_headers import build
                if gemini_image:
                    from .multimodal_understanding import _gemini_headers, _gemini_native_base
                    base = _gemini_native_base(base)
                    request_headers, omitted = _gemini_headers(provider)
                else:
                    request_headers, omitted = build(gateway.store.data.get('requestHeaders'), provider)
                with _Transport(provider.get('proxy'), cancelled, omitted=omitted,
                                memory=getattr(gateway, 'compatibility', None),
                                scope=(provider['id'], provider['baseUrl'], model)) as transport:
                    if kind == 'video':
                        items = _openai_video(provider, base, payload, transport, records, on_progress, poll_interval, request_headers, omitted)
                    else:
                        raw, headers = transport.request(base + (image_path if kind == 'image' else '/audio/speech'),
                            request_headers,
                            records, json.dumps(payload).encode(), automatic=automatic)
                    if kind == 'speech':
                        items = [_media(raw, kind, options.get('format', 'mp3'), headers.get_content_type())]
                    elif kind == 'image':
                        if 'seed' in options:
                            sent = records[-1]['request']['body']
                            seed_omitted = 'seed' not in sent.get('generationConfig', sent.get('parameters', sent))
                        result = json.loads(raw)
                        from .image_providers import response as image_response
                        values = image_response(provider, result)
                        if not isinstance(values, list) or not 1 <= len(values) <= options.get('count', 1):
                            raise ValueError('供应商返回的图片列表无效')
                        items = []
                        for value in values:
                            if not isinstance(value, dict):
                                raise ValueError('供应商返回的图片条目无效')
                            if value.get('b64_json'):
                                try:
                                    data = base64.b64decode(value['b64_json'], validate=True)
                                except (ValueError, TypeError, binascii.Error):
                                    raise ValueError('供应商返回的图片 base64 无效') from None
                            else:
                                url = value.get('url', '')
                                parsed = urllib.parse.urlsplit(url)
                                if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
                                    raise ValueError('供应商返回的图片 URL 无效')
                                data, _ = transport.request(url, {'User-Agent': 'Umeko-Desktop'}, records)
                            transport.check()
                            items.append(_media(data, kind, options.get('format', '')))
                            if sum(len(item['data']) for item in items) > MAX_RESPONSE * 4 // 3:
                                raise ValueError('生成结果总大小超过限制')
            if sum(len(item['data']) for item in items) > MAX_RESPONSE * 4 // 3:
                raise ValueError('生成结果总大小超过限制')
            if cancelled.is_set():
                raise GenerationCancelled('生成已取消')
            if update_notice:
                gateway.diagnostics.compatibility(provider, request, records)
            return {'items': items, 'provider': provider.get('name', ''), 'model': model,
                    **({'seedOmitted': True} if seed_omitted else {})}
    except GenerationCancelled:
        raise
    except Exception as exc:
        if cancelled.is_set():
            raise GenerationCancelled('生成已取消') from None
        failure = gateway.diagnostics.failure(provider, request, records[-1]['response'] if records else {}, exc,
                                              records, update_notice=update_notice)
        if isinstance(exc, VideoJobFailed):
            secrets = [cached_provider_key(provider)] + [value for call in records for value in call.get('request', {}).get('headers', {}).values()]
            failure.args = (safe_text(str(exc), secrets) + ' ' + str(failure),)
        raise failure from None
