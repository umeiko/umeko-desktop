"""QuoteMem sidecars and a loopback-only view of the Umeko model gateway."""
from __future__ import annotations

from contextlib import ExitStack
import hashlib
import http.client
import json
import os
from pathlib import Path
import queue
import secrets
import stat
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit

from .gateway import LocalServer, validate_base_url
from .multimodal_settings import (MULTIMODAL_APIS, is_embedding_plugin, is_gemini_chat_provider,
                                  is_generation_plugin, is_openai_chat_provider, provider_models)
from .windows_job import assign_subprocess

SERVICE = 'quotemem-service'
ENGINE = 'quotemem-embedding-engine'
WEIGHTS = 'quotemem-embedding-qwen06'
CHAT_ID = 'umeko-quotemem-chat'
EMBED_ID = 'umeko-quotemem-embedding'
DEFAULTS = dict(enabled=False, keepPrivacyData=False, chatSource='provider', embedSource='default',
                chatProviderId='', chatModelId='', embedProviderId='', embedModelId='',
                chatUrl='', chatModel='', embedUrl='', embedModel='', dimensions=1024,
                sendDimensions=True, chatKeySet=False, embedKeySet=False)


def normalize(raw):
    raw = raw if isinstance(raw, dict) else {}
    settings = {k: raw[k] if type(raw.get(k)) is type(v) else v for k, v in DEFAULTS.items()}
    for role in ('chat', 'embed'):
        sources = ('umeko', 'custom', 'provider', 'default') if role == 'embed' else ('custom', 'provider')
        if settings[role + 'Source'] not in sources:
            raise ValueError('请选择模型来源')
        for field in ('Url', 'Model', 'ProviderId', 'ModelId'):
            key = role + field
            settings[key] = settings[key].strip()
            if any(ord(c) < 32 for c in settings[key]):
                raise ValueError('模型和地址不能包含控制字符')
        if settings[role + 'Source'] == 'provider':
            pair = (settings[role + 'ProviderId'], settings[role + 'ModelId'])
            if not all(pair) and (settings['enabled'] or any(pair) or role == 'embed'):
                raise ValueError('请选择供应商和模型 ID')
        url = settings[role + 'Url']
        if url:
            url = validate_base_url(url)
            parsed = urlsplit(url)
            if parsed.scheme != 'https' and parsed.hostname not in ('localhost', '127.0.0.1', '::1'):
                raise ValueError('第三方 API 请使用 HTTPS，本机回环地址可用 HTTP')
            settings[role + 'Url'] = url
        if settings['enabled'] and settings[role + 'Source'] == 'custom':
            if not url or not settings[role + 'Model']:
                raise ValueError('请填写第三方 API 地址和模型 ID')
            if url.startswith('https://') and not settings[role + 'KeySet']:
                raise ValueError('请填写第三方 API Key')
    if settings['dimensions'] not in (1024, 2048):
        raise ValueError('QuoteMem 仅支持 1024 或 2048 维向量')
    return settings


def supports_role(provider, role, internal_ready=True):
    api = provider.get('api')
    if role == 'chat':
        return (api not in MULTIMODAL_APIS and not is_generation_plugin(provider)
                and (api != 'internal' or internal_ready))
    return role == 'embed' and (api == 'embedding' or is_embedding_plugin(provider)
                                or is_openai_chat_provider(provider) or is_gemini_chat_provider(provider))


def model_ids(data, provider, role):
    """Only inspect one account. No global model or credential list is needed."""
    if role == 'chat' or is_embedding_plugin(provider):
        for row in provider.get('models', []):
            if not row.get('hidden'):
                yield row['alias']
        return
    models = provider_models(provider, 'embedding')
    yield from models
    default = (data.get('multimodal') or {}).get('embedding') or {}
    if (default.get('providerId') == provider['id'] and default.get('model')
            and default['model'] not in models):
        yield default['model']


def default_embedding(data):
    return embedding_selection(data, (data.get('multimodal') or {}).get('embedding') or {})


def embedding_selection(data, selected, *, fixed=False):
    """Identify the vector space independently of how the user selected it."""
    provider_id, model = selected.get('providerId'), selected.get('model')
    if not provider_id or not model:
        return {}
    provider = next((p for p in data.get('providers', []) if p['id'] == provider_id), None)
    if not provider or not supports_role(provider, 'embed'):
        return {}
    upstream = model
    if is_embedding_plugin(provider):
        upstream = next((m['upstream'] for m in provider.get('models', [])
                         if m.get('alias') == model and not m.get('hidden')), None)
        if not upstream:
            return {}
    elif fixed and model not in model_ids(data, provider, 'embed'):
        return {}
    try:
        dimensions = int(selected.get('dimensions') or 1024)
    except (TypeError, ValueError):
        dimensions = 0
    identity = json.dumps([provider_id, (provider.get('baseUrl') or '').rstrip('/'), provider.get('pluginId'),
                           model, upstream, dimensions])
    return dict(providerId=provider_id, providerName=provider.get('name') or provider_id, model=model,
                dimensions=dimensions, fixed=fixed, store='default-' + hashlib.sha256(identity.encode()).hexdigest()[:24])


def store_name(config):
    if config['embedSource'] in ('default', 'provider'):
        return config['selection']['store']
    if config['embedSource'] == 'umeko':
        return 'haidass-qwen06-int8-v1'
    # Never mix vectors from different endpoints, spaces or dimensions.
    fingerprint = json.dumps([config[k] for k in ('embedUrl', 'embedModel', 'dimensions')])
    return 'custom-' + hashlib.sha256(fingerprint.encode()).hexdigest()[:24]


def local_url(url):
    parsed = urlsplit(url)
    if (parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or not parsed.port
            or parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment):
        raise ValueError('无效的本机服务地址')
    return parsed


def request(url, token='', body=None, timeout=2):
    """Never send local bearer tokens through a proxy or follow redirects."""
    parsed = local_url(url)
    conn = http.client.HTTPConnection(parsed.hostname, parsed.port, timeout=timeout)
    try:
        headers = {'Content-Type': 'application/json'}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        conn.request('GET' if body is None else 'POST', parsed.path,
                     None if body is None else json.dumps(body).encode(), headers)
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError(f'本机服务返回 HTTP {response.status}')
        return json.loads(response.read(8 * 1024 * 1024))
    finally:
        conn.close()


class MemoryGateway:
    """Expose two aliases only. No access to other models, tools or the LAN proxy."""
    def __init__(self, gateway, chat_model, embed, selection=None):
        self.gateway, self.chat_model, self.embed = gateway, chat_model, embed
        self.selection = selection
        self.problem = ''

    def models(self, **_):
        return [dict(id=CHAT_ID, object='model', owned_by='umeko')] if self.chat_model else []

    def embedding_models(self):
        return [dict(id=EMBED_ID, object='model', owned_by='umeko')] if self.embed or self.selection else []

    def events(self, alias, messages, tools=None, max_tokens=None, provider_id=None, parameters=None, *, auxiliary=True):
        if not self.chat_model or alias != CHAT_ID:
            raise ValueError('仅允许 QuoteMem 聊天模型')
        provider, model = self.chat_model
        # Even ordinary requests to this restricted server are background extraction.
        return self.gateway.events(model, messages, tools, max_tokens, provider_id=provider,
                                   parameters=parameters, prefer_no_thinking=True, auxiliary=True)

    def complete(self, *args, **kwargs):
        return self.gateway._completion(self.events(*args, **kwargs))

    def embeddings(self, body):
        dimensions = self.selection['dimensions'] if self.selection else 1024
        if (not (self.embed or self.selection) or body.get('model') != EMBED_ID
                or body.get('dimensions', dimensions) != dimensions):
            raise ValueError('QuoteMem 向量模型或维度不匹配')
        if self.selection:
            data = self.gateway.store.data
            current = (embedding_selection(data, self.selection, fixed=True) if self.selection['fixed']
                       else default_embedding(data))
            if current.get('store') != self.selection['store']:
                raise ValueError('嵌入模型已更改，请等待记忆服务重新启动')
            result = self.gateway.embeddings(
                dict(model=current['model'], input=body['input'], dimensions=dimensions),
                provider_id=current['providerId'])
            rows = result.get('data') or []
            if not rows or any(not isinstance(row.get('embedding'), list)
                               or len(row['embedding']) != dimensions for row in rows):
                self.problem = '嵌入模型返回的维度不匹配，请检查向量维度设置'
                raise ValueError(self.problem)
            return {**result, 'model': EMBED_ID}
        url, token, model = self.embed
        try:
            result = request(url + '/embeddings', token, dict(model=model, input=body['input']), timeout=120)
        except (OSError, http.client.HTTPException) as exc:
            raise ValueError('Haidass 推理服务不可用') from exc
        result['model'] = EMBED_ID
        return result


def child_environment():
    # In particular, do not inherit provider keys, proxy variables, PYTHONHOME or
    # QUOTEMEM_* from a shell or a separately installed QuoteMem instance.
    return {k: v for k, v in os.environ.items() if k.upper() in {
        'PATH', 'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'TMPDIR', 'HOME', 'USERPROFILE', 'USER',
        'LANG', 'LC_ALL', 'LOCALAPPDATA', 'APPDATA', 'SYSTEMDRIVE', 'COMSPEC'}}


def environment(settings, credentials, data, base='', token=''):
    env = child_environment()
    # The desktop owns versioned installs, verification and retirement. QuoteMem
    # 0.7+ must not independently replace this service or its matching hooks.
    env.update(QUOTEMEM_AUTO_UPDATE='off', QUOTEMEM_DATA_DIR=str(data),
               QUOTEMEM_CHAT_STRUCTURED_OUTPUT='json_object',
               QUOTEMEM_CHAT_REASONING='none', QUOTEMEM_EMBED_PROVIDER='custom')
    if settings['chatSource'] == 'provider':
        env.update(QUOTEMEM_HOST_BASE_URL=base, QUOTEMEM_HOST_MODEL=CHAT_ID, QUOTEMEM_HOST_TOKEN=token)
    if settings['embedSource'] != 'custom':
        env.update(QUOTEMEM_EMBED_BASE_URL=base, QUOTEMEM_EMBED_MODEL=EMBED_ID, QUOTEMEM_EMBED_API_KEY=token)
    else:
        env['QUOTEMEM_EMBED_SEND_DIMENSIONS'] = str(settings['sendDimensions']).lower()
    for role in ('chat', 'embed'):
        if settings[role + 'Source'] == 'custom':
            key = credentials.get(role, {})
            url = settings[role + 'Url']
            if settings[role + 'KeySet'] and (key.get('url') != url or not key.get('value')):
                raise ValueError('请重新填写该地址的 API Key')
            prefix = 'QUOTEMEM_' + role.upper() + '_'
            env[prefix + 'PROVIDER'] = 'custom'
            env[prefix + 'BASE_URL'] = url
            env[prefix + 'MODEL'] = settings[role + 'Model']
            # Avoid the upstream fallback to the chat key for local keyless embeddings.
            env[prefix + 'API_KEY'] = key['value'] if settings[role + 'KeySet'] else 'local-no-key'
    return env


def close_process(process):
    if process.stdin:
        try:
            process.stdin.close()
        except BrokenPipeError:
            pass
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=4)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    if process.stdout:
        process.stdout.close()


def launch(stack, args, env, pipe=False, *, stderr=subprocess.DEVNULL):
    process = subprocess.Popen(args, env=env, stdin=subprocess.PIPE if pipe else subprocess.DEVNULL,
                               stdout=subprocess.PIPE if pipe else subprocess.DEVNULL, stderr=stderr,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    stack.callback(close_process, process)
    assign_subprocess(process)
    return process


START_ERRORS = {
    'schema_mismatch': '当前 QuoteMem 无法打开此版本的记忆库。请保留原目录，在下方下载兼容更新。若已是最新版，请检查记忆库版本或备份。',
    'storage_full': '记忆库所在磁盘空间不足，无法升级。请释放空间后重新启动 QuoteMem。',
    'provider_unavailable': '模型服务不可用，请检查服务地址、模型 ID 和 API Key',
    'schema_invalid': 'QuoteMem 配置无效，请检查模型地址和向量维度',
    'port_in_use': 'QuoteMem 端口已被占用，请重新启动记忆服务',
}


def _service_errors(stream, errors):
    # Drain throughout the service lifetime. Never log or forward arbitrary
    # stderr, which can contain credentials, provider responses or user data.
    with stream:
        while line := stream.readline(8192):
            try:
                event = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(event, dict) and event.get('code') in ('workspace_unsafe', 'workspace_locked', *START_ERRORS):
                errors.add(event['code'])


def _launch_service(stack, args, env):
    process = launch(stack, args, env, stderr=subprocess.PIPE)
    errors = set()
    reader = threading.Thread(target=_service_errors, args=(process.stderr, errors), daemon=True)
    reader.start()
    return process, reader, errors


def _remove_empty_store(root, data):
    # The previous Windows launcher created the leaf with CPython's 0700
    # ACL. QuoteMem only accepts its own user-only ACL. Never change an
    # existing database's permissions, follow junctions or remove contents.
    if data.parent != root:
        return False
    try:
        for folder in (root, data):
            info = folder.lstat()
            if (not stat.S_ISDIR(info.st_mode)
                    or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                return False
        data.rmdir()  # Atomically refuses a nonempty directory.
    except OSError:
        return False
    return True


def start_embedding(stack, paths, stop):
    weights = Path(paths[WEIGHTS]['weights'])
    args = [paths[ENGINE]['engine'], 'serve', '--model-dir', str(weights.parent), '--weights', str(weights),
            '--precision', 'int8', '--truncate', '--threads', str(min(4, os.cpu_count() or 1))]
    process = launch(stack, args, {k: v for k, v in os.environ.items() if k.upper() in
                     ('PATH', 'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'TMPDIR')}, pipe=True)
    token = secrets.token_urlsafe(40)
    process.stdin.write((token + '\n').encode())
    process.stdin.flush()
    reply = queue.Queue()
    threading.Thread(target=lambda: reply.put(process.stdout.readline(4096)), daemon=True).start()
    deadline = time.monotonic() + 90
    while not stop.is_set() and time.monotonic() < deadline:
        try:
            line = reply.get(timeout=.15)
        except queue.Empty:
            continue
        if line:
            info = json.loads(line)
            local_url(info['base_url'])
            if info['dimensions'] == 1024:
                return process, (info['base_url'], token, info['model'])
        break
    raise ValueError('Haidass 向量引擎启动失败，请校验引擎与权重')


def _hold_installation(stack, engine):
    """Keep the version in use until the service and its children have exited."""
    version = next((p for p in Path(engine).parents if p.parent.name == SERVICE), None)
    if version is None:
        return
    # Windows file sharing excludes the cleaner's exclusive open. On macOS
    # use a shared flock, paired with Rust's nonblocking exclusive lock.
    lock = version / '.install.lock'
    # Legacy copies without this marker are never cleanup candidates.
    if not lock.is_file():
        return
    handle = stack.enter_context(lock.open('rb'))
    if os.name != 'nt':
        import fcntl
        fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)


def _store_port(data):
    # Pending hook jobs belong to a service URL and user. Keep the address across restarts.
    hint = data.with_suffix('.port')
    try:
        info = hint.lstat()
        if data.is_dir() and stat.S_ISREG(info.st_mode) and 0 < info.st_size <= 5:
            value = hint.read_bytes()
            if value.isdigit() and 1024 <= int(value) <= 65535:
                return int(value)
    except OSError:
        pass
    return 0


def _remember_port(data, port):
    try:
        with tempfile.TemporaryDirectory(dir=data.parent) as tmp:
            hint = Path(tmp) / 'port'
            hint.write_text(str(port), encoding='ascii')
            hint.replace(data.with_suffix('.port'))
    except OSError:
        pass  # Failure to save a port hint must not prevent startup.


def supervise(gateway, root, config, credentials, paths, stop, publish):
    """One worker owns both children and the temporary scoped listener."""
    with ExitStack() as stack:
        _hold_installation(stack, paths[SERVICE]['engine'])
        data = root / store_name(config)
        # QuoteMem creates the store itself with platform-specific private permissions.
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        chat_model = (config['chatProviderId'], config['chatModelId']) if config['chatSource'] == 'provider' else None
        engine = embed = None
        if config['embedSource'] == 'umeko':
            engine, embed = start_embedding(stack, paths, stop)
        selection = config.get('selection')
        view = MemoryGateway(gateway, chat_model, embed, selection)
        base = token = ''
        if chat_model or embed or selection:
            token = secrets.token_urlsafe(40)
            server = LocalServer(view, 0, token,
                                 protocols={'openai': True, 'anthropic': False})
            stack.callback(server.close)
            base = f'http://127.0.0.1:{server.port}/v1'
        if stop.is_set():
            return
        env = environment(config, credentials, data, base, token)
        dims = selection['dimensions'] if selection else (1024 if embed else config['dimensions'])
        port = _store_port(data)
        args = [paths[SERVICE]['engine'], '-I', '-B', '-X', 'utf8', '-m', 'quotemem',
                'serve', '--port', str(port), '--embedding-dimensions', str(dims),
                '--privacy-data', 'keep' if config.get('keepPrivacyData') is True else 'off']
        can_repair = os.name == 'nt' and data.is_dir()
        process, reader, errors = _launch_service(stack, args, env)
        deadline = time.monotonic() + 300
        ready = False
        while not stop.wait(1 if ready else .3):
            if view.problem:
                raise ValueError(view.problem)
            if engine and engine.poll() is not None:
                raise ValueError('Haidass 向量引擎已退出，请重新启动')
            if process.poll() is not None:
                reader.join(timeout=1)
                if 'workspace_unsafe' in errors:
                    if can_repair and not ready and not stop.is_set() and _remove_empty_store(root, data):
                        can_repair = False
                        process, reader, errors = _launch_service(stack, args, env)
                        continue
                    raise ValueError('QuoteMem 无法验证记忆目录的所有者或访问权限。请检查目录权限，保留已有数据。')
                if 'workspace_locked' in errors:
                    raise ValueError('记忆库正被其他 QuoteMem 进程占用，请关闭占用后重新启动。')
                if port and not ready and 'port_in_use' in errors and not stop.is_set():
                    port = 0
                    args[args.index('--port') + 1] = '0'
                    process, reader, errors = _launch_service(stack, args, env)
                    continue
                for code, message in START_ERRORS.items():
                    if code in errors:
                        raise ValueError(message)
                raise ValueError('QuoteMem 已退出，请校验服务包、模型 ID 和 API 配置')
            if ready:
                continue
            if time.monotonic() >= deadline:
                raise ValueError('QuoteMem 就绪超时，请检查记忆提炼模型和嵌入模型是否可用')
            try:
                record = json.loads((data / 'service.json').read_text(encoding='utf-8'))
                url = record['url']
                address = local_url(url)
                if record['pid'] != process.pid or not (data / 'token').is_file():
                    continue
                if request(url + '/agent/ready').get('ready') is not True:
                    continue
            except (KeyError, OSError, ValueError, http.client.HTTPException):
                continue
            ready = True
            if port != address.port:
                _remember_port(data, address.port)
            publish({'url': url, 'data': str(data), 'hooks': paths[SERVICE]['hooks'],
                     'instance': secrets.token_hex(8)})
