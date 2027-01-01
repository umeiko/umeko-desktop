"""Qt and agent adapters for the native versioned asset library."""
from __future__ import annotations

from contextlib import suppress
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryFile
from threading import Event, Lock, RLock, Thread
from time import monotonic
from time import time_ns
from uuid import uuid4

from PySide6.QtCore import QObject, Property, Qt, QTimer, QUrl, Signal, Slot
from . import irodori, local_capability_updates as updates, qwen_bangdream as bangdream
from . import webview
from .capability_errors import CLEANUP_PENDING, FILE_IN_USE, NativeCapabilityError
from .quotemem_updates import CHECK_FAILED, SERVICE, QuoteMemUpdates
from .legacy_local_assets import remove_legacy_asset, scan_generation_assets
from .local_library_migration import clean_source, move_library, validate_library_target
from .local_provider_deployment import DEFAULT_VOICE, LocalProviderDeployment, PROVIDERS, STARTUP_SPEECH
from .multimodal_settings import IRODORI_CAPABILITY, is_irodori_provider
from .voice_models import CLONE_ASSETS, QWEN_DEFAULT_ASSET, QWEN_VOICE_PREFIX
from .update_proxy import system_proxy
from .windows_job import assign_subprocess, run_managed


IRODORI_SHARED_WEIGHTS = frozenset(('irodori-zh', 'irodori-ja', 'irodori-codec', 'irodori-tokenizer'))
OCR_CAPABILITIES = frozenset(('quick-ocr', 'complex-ocr'))
READY = ('installed', 'bundled')
DOWNLOAD_OPERATIONS = ('download', 'update', 'installProvider', 'deploy')
REMOVALS = ('remove', 'removeLegacy', 'uninstallProvider')
QUICK_OPERATIONS = ('initialize', 'list', 'get')
REMOTE_ENGINE_PREFIX = 'remote-engine-'
REMOTE_ENGINE_IDS = frozenset(f'{REMOTE_ENGINE_PREFIX}{system}-{arch}'
                              for system in ('windows', 'linux') for arch in ('x64', 'arm64'))
DIAGNOSTIC_LOG_ENV = 'UMEKO_LOCAL_CAPABILITIES_DIAGNOSTICS'
MESSAGES = {
    'file_in_use': FILE_IN_USE,
    'cleanup_pending': CLEANUP_PENDING,
    'data_building': 'Database 正在构建数据，完成后可删除。',
    'data_session': 'Database 正在被相关对话使用，请先结束对应任务。',
    'memory_running': '长期记忆服务正在运行，请先在设置中关闭后再操作。',
    'memory_console': '长期记忆管理控制台正在打开，请稍后再操作。',
    'voice_input_running': '正在使用语音输入，请先结束录音或识别。',
    'speech_running': '正在生成语音，完成后可操作。',
    'voice_cloning_running': '正在克隆音色，完成后可操作。',
    'image_running': '正在生成图片，完成后可操作。',
    'provider_managing': '供应商正在登录或刷新，请稍后操作。',
    'provider_stopping': '正在释放本地能力，请稍后操作。',
    'provider_running': '此能力正在使用，请等待调用结束。',
    'video_rendering': '正在生成演示视频，完成后可删除。',
    'ocr_running': '正在识别文档，完成后可删除。',
    'pdf_translating': '正在翻译 PDF，完成后可删除。',
    'remote_uploading': '正在向远程主机上传引擎，完成后可删除。',
    'webview_loaded': '内嵌网页预览组件已在当前运行中加载，删除后需重启应用生效。',
    'queued_target_changed': '排队的删除目标版本或状态已变化，已取消旧删除请求。',
    'data_operation_busy': '正在管理 Database 组件，请稍后再构建数据。',
    'not_removable': '只能删除此资产库安装的组件',
    'tasks': '请等待当前任务结束后管理供应商',
}
PACKAGES = (*PROVIDERS, *sorted(OCR_CAPABILITIES), 'data-qa', 'quotemem', 'quotemem-embedding',
            'remote-engine', 'pdf-translate', 'presentation-video', 'html-preview', 'html-slides', 'computer-use')
PACKAGE_OWNERS = {spec.package: key for key, spec in PROVIDERS.items() if spec.package}


def _diagnostic(event):
    if target := os.environ.get(DIAGNOSTIC_LOG_ENV):
        with suppress(OSError), open(target, 'a', encoding='utf-8') as log:
            log.write(f'local-capabilities timestamp_ms={time_ns() // 1_000_000} {event}\n')


def _trace_job_done(name, result):
    if name.startswith('local-capabilities:'):
        _diagnostic(f'job_done_emitted token={name} ok={result["ok"]}')


def _invalid_response(operation, returncode):
    code = str(returncode)
    if os.name == 'nt':
        code = f'0x{returncode & 0xffffffff:08X}'
    return ValueError(f'本地能力组件未返回有效结果 / Invalid asset manager response ({operation}, exit {code})')


def _read_result(executable, request, timeout):
    # A Windows process started concurrently can inherit an open pipe writer.
    # Read the result after the helper exits without waiting for that writer.
    with TemporaryFile() as source, TemporaryFile() as output:
        source.write(json.dumps(request).encode('utf-8'))
        source.seek(0)
        process = run_managed([str(executable)], stdin=source, stdout=output,
                              stderr=subprocess.DEVNULL, timeout=timeout,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        output.seek(0)
        try:
            response = json.load(output)
        except ValueError:
            raise _invalid_response(request['operation'], process.returncode) from None
        return response, process.returncode


def _read_download(executable, request, timeout, progress, cancel=None):
    activity = Event()
    control = ["--control"] if cancel is not None else []
    response = {}
    with subprocess.Popen([str(executable), *control], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, text=True, encoding='utf-8',
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
        assign_subprocess(process)

        def read_output():
            for line in process.stdout:
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message, dict):
                    if 'progress' in message:
                        activity.set()
                        progress(message['progress'])
                    elif 'ok' in message:
                        response.update(message)
                        return

        reader = Thread(target=read_output, daemon=True)
        reader.start()
        try:
            try:
                process.stdin.write(json.dumps({**request, 'progress': True}) + '\n')
                process.stdin.flush()
                if cancel is None:
                    process.stdin.close()
            except BrokenPipeError:
                # A child that exits during startup can close stdin before it reads the request.
                pass
            deadline = monotonic() + timeout
            while process.poll() is None:
                if activity.is_set():
                    activity.clear()
                    deadline = monotonic() + timeout
                if cancel is not None and cancel.is_set() and not process.stdin.closed:
                    with suppress(OSError):
                        process.stdin.write('cancel\n')
                        process.stdin.close()
                if monotonic() >= deadline:
                    raise subprocess.TimeoutExpired(executable, timeout)
                with suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=0.1)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            reader.join()
    return response, process.returncode


def request_assets(resources, root, operation, *, binary=None, timeout=None, on_progress=None, cancel=None, **arguments):
    from . import native_diagnostics
    executable = 'umeko-local-capabilities.exe' if os.name == 'nt' else 'umeko-local-capabilities'
    if binary is None:
        bundle = getattr(sys, '_MEIPASS', '')
        binary = (Path(bundle) / 'local-capabilities' if bundle else
                  resources / 'build/local-capabilities') / executable
    if not binary.is_file():
        native_diagnostics.record_fallback(
            'local-capabilities',
            stage='missing',
            path=binary,
            reason='Native executable not found',
            detail=f'Expected path: {binary}',
            increment_failures=False,
        )
        raise ValueError('本地能力组件未构建 / The native local capabilities component has not been built')
    request = {'operation': operation, 'root': str(root), 'resources': str(resources), **arguments}
    if operation == 'download' and on_progress is None:
        on_progress = lambda _update: None
    if timeout is None:
        timeout = 15 if operation in QUICK_OPERATIONS else 120 if on_progress else 3660
    try:
        if on_progress is None:
            response, returncode = _read_result(binary, request, timeout)
        else:
            response, returncode = _read_download(binary, request, timeout, on_progress, cancel)
    except subprocess.TimeoutExpired:
        native_diagnostics.record_fallback(
            'local-capabilities',
            stage='runtime',
            path=binary,
            reason=f'Timed out ({operation}, {timeout}s)',
        )
        raise ValueError(f'本地能力组件响应超时 / Asset manager timed out ({operation}, {timeout}s)') from None
    except OSError as exc:
        native_diagnostics.record_fallback(
            'local-capabilities',
            stage='spawn',
            path=binary,
            reason=f'{type(exc).__name__}: {exc}',
            detail=f'operation={operation}',
        )
        raise
    if not isinstance(response, dict) or not isinstance(response.get('ok'), bool):
        native_diagnostics.record_fallback(
            'local-capabilities',
            stage='runtime',
            path=binary,
            reason=f'Invalid response for {operation} (code={returncode})',
        )
        raise _invalid_response(operation, returncode)
    if not response['ok']:
        raise NativeCapabilityError(response.get('code') or 'error', response.get('error') or 'Asset operation failed')
    if returncode or 'result' not in response:
        native_diagnostics.record_fallback(
            'local-capabilities',
            stage='runtime',
            path=binary,
            reason=f'Non-zero exit or missing result for {operation} (code={returncode})',
        )
        raise _invalid_response(operation, returncode)
    native_diagnostics.record_ok('local-capabilities', path=binary, detail=f'Last op: {operation}')
    return response['result']


def local_path(path):
    local = Path(path)
    if not local.is_absolute() or str(local).startswith(('\\\\', '//')):
        raise ValueError('请选择本机的绝对路径 / Use an absolute local path')
    return local.resolve()


def _library_settings(profile):
    try:
        settings = json.loads((profile / 'local-capabilities.json').read_text(encoding='utf-8'))
        selected = settings.get('root')
        disabled = settings.get('disabledStartup', [])
        return (local_path(selected) if selected else profile.resolve() / 'local-capabilities',
                {key for key in (disabled if isinstance(disabled, list) else ())
                 if isinstance(key, str) and (key == SERVICE or key in STARTUP_SPEECH or key.startswith(REMOTE_ENGINE_PREFIX))})
    except (OSError, ValueError, TypeError, AttributeError):
        return profile.resolve() / 'local-capabilities', set()


def library_root(profile):
    return _library_settings(profile)[0]


class LocalCapabilities(QObject):
    changed = Signal()
    activityChanged = Signal()
    assetsChanged = Signal()
    downloadsChanged = Signal()
    downloadEvents = Signal(str, object)
    migrationChanged = Signal()
    migrationProgress = Signal(str, float)
    refreshRequested = Signal()
    operationFinished = Signal(str, object)
    _legacyScanDone = Signal(object)

    def __init__(self, backend):
        super().__init__(backend)
        self.b = backend
        self.config_file = backend.store.directory / 'local-capabilities.json'
        self.default_root = backend.store.directory.resolve() / 'local-capabilities'
        self._root, self._disabled_startup = _library_settings(backend.store.directory)
        self._rows = {}
        self._pins = updates.read_pins(self.config_file)
        self._online = {}
        self._checked = False
        self._cua_latest = ''
        self._platform = ''
        self._error = ''
        self._pending = None
        self._paused_accounts = ()
        self._pause_owner = None
        self._lease_lock = RLock()
        self._leases = {}
        self.runtime_occupancy = {
            cap: (lambda asset, key=cap: self._lease_reason(key, asset))
            for cap in (*OCR_CAPABILITIES, 'remote-engine')
        }
        self.runtime_occupancy['html-preview'] = lambda _: (
            'webview_loaded' if webview.managed_webengine_loaded() else '')
        self.assetsChanged.connect(self.activityChanged)
        self._pending_login = None
        self._pending_automatic = False
        self._startup_speech = []
        self._waiting_speech = {}
        self._startup_enabled = False
        self._remote_attempted = None
        self._finish_data = lambda: None
        self._startup_timer = QTimer(self, singleShot=True)
        self._startup_timer.timeout.connect(self._advance_startup_assets)
        self._quote_updates = QuoteMemUpdates(self)
        self._download_active = ''
        self._download_queue = {}
        self._queued_removals = {}
        self._import_files = {}
        self._cancel_transfer = None
        self._delivery_lock = RLock()
        self._download_progress = {}
        self._download_failed = {}
        self._download_paused = set()
        self._migration = {}
        self._migration_cleanup = None
        self._migration_timer = QTimer(self)
        self._migration_timer.setSingleShot(True)
        self._migration_timer.timeout.connect(self._advance_migration)
        self.migrationProgress.connect(self._migration_progress)
        self.downloadEvents.connect(self._on_download_events)
        self._deployment = LocalProviderDeployment(self)
        self._lock = Lock()
        self._refresh_again = False
        self._legacy_scan_running = False
        self._legacy_scan_next = None
        self.refreshRequested.connect(self._refresh_after_prepare)
        if os.environ.get(DIAGNOSTIC_LOG_ENV):
            # This observer runs in the emitting thread and only records diagnostics.
            self.b.jobDone.connect(_trace_job_done, Qt.ConnectionType.DirectConnection)
        self.b.jobDone.connect(self._complete, Qt.ConnectionType.QueuedConnection)
        self._legacyScanDone.connect(self._finish_legacy_scan, Qt.ConnectionType.QueuedConnection)
        scheduler = getattr(backend, '_startup_scheduler', None)
        if scheduler is not None:
            store_data = getattr(getattr(backend, 'store', None), 'data', {}) or {}
            early_needed = bool(
                store_data.get('remoteEnvironments')
                or (store_data.get('database') or {}).get('defaultEnabled')
            )
            scheduler.schedule(1 if early_needed else 2, 'local_capabilities_refresh', self.refresh)
        else:
            QTimer.singleShot(0, self.refresh)

    @Property(str, notify=changed)
    def root(self):
        return str(self._root)

    @Property(bool, notify=changed)
    def defaultLocation(self):
        return self._root == self.default_root

    @Property(bool, notify=changed)
    def busy(self):
        return getattr(self, '_pending', None) is not None or bool(getattr(self, '_download_queue', None))

    def blocks_update(self):
        # User requests may be waiting behind an automatic operation.
        migration = getattr(self, 'migration', None)
        state = migration.get('state') if isinstance(migration, dict) else None
        if getattr(self, '_download_queue', None) or (state and state not in ('done', 'incomplete', 'failed')):
            return True
        if getattr(self, '_pending_automatic', False):
            return False
        return bool(getattr(self, '_pending_login', None)) or (
            getattr(self, 'busy', False) and getattr(self, 'activeOperation', '') != 'refresh')

    def automatic_login_account(self):
        login = getattr(self, '_pending_login', None)
        if getattr(self, '_pending_automatic', False) and login:
            return login[1]
        return None

    @Property('QVariantMap', notify=downloadsChanged)
    def downloads(self):
        return {'active': self._download_active, 'queued': list(self._download_queue),
                'removing': [key for key, action in self._download_queue.items() if action in REMOVALS],
                'waiting': list(self._waiting_speech),
                'deploying': self.activeAsset if self._pending_automatic and not self._download_active else '',
                'progress': self._download_progress, 'failed': self._download_failed, 'paused': sorted(self._download_paused)}

    @Property('QVariantMap', notify=migrationChanged)
    def migration(self):
        return getattr(self, '_migration', {})

    @Slot(str, float)
    def _migration_progress(self, state, fraction):
        with self._lease_lock:
            self._migration = {**self._migration, 'state': state, 'fraction': fraction}
        self.migrationChanged.emit()

    @Slot(str, object)
    def _on_download_events(self, token, changes):
        if not self.b._closing and self._pending and self._pending[0] == token:
            self._download_progress.update(changes)
            self.downloadsChanged.emit()

    def close(self):
        self._startup_timer.stop()
        # Synchronize with the reader only for signal delivery, never network I/O.
        with self._delivery_lock:
            if self._cancel_transfer is not None:
                self._cancel_transfer.set()

    def deliver_job_result(self, token, result):
        with self._delivery_lock:
            if not self.b._closing:
                self.b.jobDone.emit(token, result)

    def _report_download(self, token, changes):
        with self._delivery_lock:
            if not self.b._closing and self._pending and self._pending[0] == token:
                self.downloadEvents.emit(token, changes)

    @Property(str, notify=changed)
    def platform(self):
        return self._platform

    @Property(str, notify=changed)
    def activeAsset(self):
        pending = getattr(self, '_pending', None)
        return pending[1] if pending else ''

    @Property(str, notify=changed)
    def activeOperation(self):
        if getattr(self, '_pending_login', None):
            return 'installProvider'
        pending = getattr(self, '_pending', None)
        return pending[2] if pending else ''

    @Property(str, notify=changed)
    def error(self):
        return self._error

    @Property('QVariantList', notify=changed)
    def rows(self):
        return list(self._rows.values())

    @Property('QVariantList', notify=changed)
    def providerRows(self):
        return self._deployment.provider_rows(self._rows) if self._rows else []

    @Property('QVariantList', notify=changed)
    def displayAssets(self):
        iro = getattr(self.b, 'irodoriTts', None)
        show_external = iro is not None and iro.show_external()
        required = [r for r in self.rows if r['capability'] == 'data-qa']
        supported = len(required) == 2 and all(r['state'] != 'unsupported' for r in required)
        speakers = {
            bangdream.ASSET: [[key, en, zh] for key, (en, zh) in bangdream.VOICES.items()],
            irodori.SAKIKO: [[irodori.SAKIKO, irodori.SAKIKO_VOICE['name'], irodori.SAKIKO_VOICE['nameZh']]],
        }
        for row in self._rows.values():
            if row['id'].startswith(QWEN_VOICE_PREFIX):
                speakers[row['id']] = [[row['id'].removeprefix(QWEN_VOICE_PREFIX), row['names'][1], row['names'][0]]]
        return [{**updates.managed_copy(row), 'speakers': speakers.get(row['id'], []),
                 'optional': self._deployment.optional(row),
                 'defaultVoice': row['id'] in (DEFAULT_VOICE, QWEN_DEFAULT_ASSET),
                 'deployed': self._deployment.weight_deployed(row) if row['kind'] == 'weights' else False}
                for row in self.rows if row['capability'] != 'provider-package'
                and (show_external or row['capability'] != IRODORI_CAPABILITY)
                and (supported or row['capability'] != 'data-qa')]

    def connect_providers(self, plugins):
        plugins.changed.connect(self.changed)
        plugins.packageActivityChanged.connect(self.notify_provider_activity)
        plugins.finished.connect(self._provider_finished)
        plugins.finished.connect(self._refresh_after_provider)

    def _refresh_after_provider(self, _identifier, payload):
        # Model discovery only changes provider metadata (plugins.changed).
        # Keep the native scan for logins, package actions and unknown results.
        if payload.get('action') == 'refresh' and self._rows and not self._error:
            return
        self.refreshRequested.emit()

    @Slot()
    def notify_provider_activity(self):
        # Chat updates also signal packageActivityChanged. Only invalidate
        # QML when the scope or state of a protected resource changes.
        from .database import data_occupancy
        if not hasattr(self.b, '_pool') or not hasattr(self.b, '_voice_input'):
            return
        accounts = tuple(dict.fromkeys(key for cap in PROVIDERS
                                       for key in self._affected(cap, operation='installProvider')))
        signature = (self._tasks(), self.b._models_busy(),
                     data_occupancy(self.b._pool, self.b.database),
                     tuple((key, self._activity(key), bool(self.b.providerPlugins._account_in_use(key)))
                           for key in accounts))
        if signature != getattr(self, '_provider_signature', None):
            self._provider_signature = signature
            self.activityChanged.emit()

    def _managed_accounts(self):
        accounts = {}
        for row in self.b.store.data['providers']:
            if is_irodori_provider(row):
                accounts.setdefault(IRODORI_CAPABILITY, row['id'])
                continue
            capability = row.get('localCapability')
            if capability in PROVIDERS and row.get('pluginId') == PROVIDERS[capability].plugin:
                accounts.setdefault(capability, row['id'])
        return accounts

    def _activity(self, identifier):
        iro = getattr(self.b, 'irodoriTts', None)
        if iro is not None:
            acct = iro.account()
            if acct and acct['id'] == identifier:
                return iro.activity
        if getattr(getattr(self.b, 'voiceInput', None), 'active_provider', '') == identifier:
            return 'running'
        return self.b.providerPlugins.local_activity(identifier)

    def _capability(self, identifier):
        return PACKAGE_OWNERS.get(identifier) or self._rows.get(identifier, {}).get('capability', identifier)

    def blocks_capability(self, capability_id):
        """Only operations changing this library or this capability exclude new consumers."""
        return (self.activeOperation in ('moveRoot', 'setRoot') or
                bool(self._migration.get('state') == 'waiting') or
                (self.activeOperation not in ('', 'list', 'verify', 'checkUpdates') and
                 self._capability(self.activeAsset) == capability_id))

    def _lease_reason(self, capability, asset=''):
        with self._lease_lock:
            return next((reason for cap, key, _, reason in self._leases.values()
                         if cap == capability and (not asset or not key or key == asset)), '')

    def acquire_runtime_lease(self, capability, asset_id='', owner='', reason=''):
        with self._lease_lock:
            if self.blocks_capability(capability):
                raise ValueError('本地能力正在处理另一项操作 / Another asset operation is in progress')
            if capability in OCR_CAPABILITIES and not asset_id:
                keys = [key for key, row in self._rows.items() if row['capability'] == capability]
                expected = 'ocr_running'
            elif capability == 'remote-engine' and asset_id in REMOTE_ENGINE_IDS:
                # The transport can still use a packaged or cached executor. It
                # must bypass all managed paths when no lease was issued.
                if not self.paths(asset_id).get('asset'):
                    return {'unmanaged': True}
                if self._capability(asset_id) != capability:
                    raise ValueError('Invalid runtime lease target')
                keys = [asset_id]
                expected = 'remote_uploading'
            else:
                raise ValueError('Invalid runtime lease target')
            if reason and reason != expected:
                raise ValueError('Invalid runtime lease reason')
            paths = {}
            for key in keys:
                current = self.paths(key)
                if not current:
                    raise ValueError('Missing local capability asset')
                paths.update(current)
            if not paths:
                raise ValueError('Missing local capability paths')
            first = not self._lease_reason(capability, asset_id)
            token = uuid4().hex
            self._leases[token] = (capability, asset_id, owner, expected)
        if first:
            self.activityChanged.emit()
        return {'leaseId': token, 'paths': paths}

    def release_runtime_lease(self, lease_id, owner=''):
        with self._lease_lock:
            lease = self._leases.get(lease_id)
            if not lease or lease[2] != owner:
                return False
            del self._leases[lease_id]
            last = not self._lease_reason(*lease[:2])
        if last:
            self.activityChanged.emit()
        return True

    def release_runtime_owner(self, owner):
        if not owner:
            return
        with self._lease_lock:
            targets = set()
            for token, lease in list(self._leases.items()):
                if lease[2] == owner:
                    targets.add(lease[:2])
                    del self._leases[token]
            changed = any(not self._lease_reason(*target) for target in targets)
        if changed:
            self.activityChanged.emit()

    def _affected(self, capability, asset=None, operation=None):
        if capability not in PROVIDERS or not self.b.store.data.get('providers'):
            return ()
        return tuple(self._deployment.affected_accounts(capability, asset, operation))

    def _root_accounts(self):
        return tuple(dict.fromkeys(key for cap in PROVIDERS for key in self._affected(cap)))

    def _tasks(self):
        pool = getattr(self.b, '_pool', None)
        return bool(pool and any(pool.protected(record) for record in pool.records.values()))

    def _reason(self, capability, asset, operation):
        if capability == 'data-qa':
            from .database import data_occupancy
            return data_occupancy(getattr(self.b, '_pool', None), getattr(self.b, 'database', None))
        # QuoteMem installs updates alongside the running version and
        # retires it only after the replacement service reports readiness.
        if capability == 'quotemem' and operation in ('update', 'updatePackage'):
            return ''
        if capability in ('quotemem', 'quotemem-embedding'):
            from .quotemem_service import SERVICE, ENGINE, WEIGHTS
            memory = getattr(self.b, 'quoteMem', None)
            keys = (asset,) if asset else ((SERVICE,) if capability == 'quotemem' else (ENGINE, WEIGHTS))
            if memory:
                return next((reason for key in keys if (reason := memory.occupancy_reason(key))), '')
        if capability in ('presentation-video', 'pdf-translate'):
            study = getattr(getattr(self.b, 'cowork', None), 'study', None)
            if study:
                return study.occupancy_reason(capability)
        if hook := self.runtime_occupancy.get(capability):
            return hook(asset)
        return ''

    def operation_blocker(self, operation, identifier=None):
        """Read occupancy without starting services, reading credentials or retiring sessions."""
        identifier = identifier or ''
        capability = self._capability(identifier)
        asset = identifier if identifier != capability else ''

        def result(reason='', stop_account=''):
            return dict(blocked=bool(reason and reason != 'webview_loaded'), reason=reason,
                        message=MESSAGES.get(reason, ''), capability=capability, assetId=asset,
                        canStop=bool(stop_account), stopAccount=stop_account)

        if operation in ('moveRoot', 'setRoot'):
            for key in PACKAGES:
                blocker = self.operation_blocker('manage', key)
                if blocker['blocked']:
                    return blocker
            if self._tasks() or getattr(self.b, '_models_busy', lambda: False)():
                return result('tasks')
            return result()
        if operation in ('download', 'verify'):
            return result()
        if operation == 'remove':
            row = updates.managed_copy(self._rows.get(identifier, {}))
            if not row.get('removable') or row.get('capability') in ('provider-package', 'html-slides'):
                return result('not_removable')
        if capability == 'speech-irodori' and asset in IRODORI_SHARED_WEIGHTS:
            iro = getattr(self.b, 'irodoriTts', None)
            if iro is not None and iro.activity == 'running':
                target = updates.managed_copy(self._rows[asset]).get('directory')
                directory = Path(target) if target else self._root / 'weights' / asset
                if iro.uses_managed_asset(directory.resolve()):
                    return result('speech_running')
        if reason := self._reason(capability, asset, operation):
            return result(reason)
        voice = getattr(self.b, 'voiceInput', None)
        cloning = (self.b._voice_cloning if hasattr(self.b, '_voice_cloning') else getattr(self.b, 'voiceCloning', None)) if capability in CLONE_ASSETS else None
        if cloning and (reason := cloning.occupancy_reason(capability, asset or None)):
            return result(reason)
        for account in self._affected(capability, asset or None, operation):
            # VoiceInput sets the frozen id before becoming active and
            # returns an empty id outside the recording/transcription session.
            if getattr(voice, 'active_provider', '') == account and getattr(voice, 'active', True):
                return result('voice_input_running', account)
            state = self._activity(account)
            if state == 'managing':
                return result('provider_managing')
            if state == 'stopping':
                return result('provider_stopping')
            if state == 'running':
                reason = {'speech': 'speech_running', 'image': 'image_running',
                          'transcription': 'voice_input_running'}[PROVIDERS[capability].kind]
                return result(reason, account)
            if cloning and (reason := cloning.occupancy_reason(capability, account)):
                return result(reason)
            if self.b.providerPlugins._account_in_use(account):
                return result('provider_running')
        return result()

    @Property('QVariantMap', notify=activityChanged)
    def activity(self):
        packages = {key: self.operation_blocker('updatePackage', key) for key in PACKAGES}
        assets = {key: self.operation_blocker('remove', key) for key in self._rows}
        operations = {'remove': assets, 'updatePackage': packages,
                      'update': {**packages, **{k: self.operation_blocker('update', k) for k in self._rows}},
                      'removeLegacy': {k: self.operation_blocker('removeLegacy', k)
                                       for k, row in self._rows.items() if row.get('legacyPaths')},
                      'deploy': {k: self.operation_blocker('deploy', k)
                                 for k, row in self._rows.items() if row.get('kind') == 'weights'}}
        for op in ('installProvider', 'uninstallProvider'):
            operations[op] = {key: self.operation_blocker(op, key) for key in PROVIDERS}
        for op in ('moveRoot', 'setRoot'):
            operations[op] = self.operation_blocker(op)
        operations['migrate'] = operations['removeLegacy']
        priority = ('', 'loaded', 'stopping', 'managing', 'running')
        providers = {cap: max((self._activity(key) for key in self._affected(cap)),
                              default='', key=priority.index) for cap in PROVIDERS}
        return {'providers': providers,
                'tasks': self._tasks(),
                'assetBlockers': assets, 'packageBlockers': packages, 'operationBlockers': operations}

    def _interrupt(self, identifiers):
        iro = getattr(self.b, 'irodoriTts', None)
        if iro is not None:
            acct = iro.account()
            if acct and acct['id'] in identifiers:
                iro.stopServer()
        if self.b.voiceInput.active_provider in identifiers:
            self.b.voiceInput.cancel()
        self.b.providerPlugins.interrupt_local(identifiers)

    def paths(self, identifier, *, version=None):
        row = self._rows.get(identifier, {})
        if version is not None and version != row.get('version'):
            return row.get('previousPaths', {}).get(version, {})
        if identifier == SERVICE and version is None and row.get('state') not in READY:
            return row.get('previousPaths', {}).get(self._quote_updates.installed, {})
        return row.get('paths', {}) if row.get('state') in READY else {}

    def remote_engine_paths(self):
        result = {}
        for identifier, row in self._rows.items():
            if identifier.startswith(REMOTE_ENGINE_PREFIX) and row.get('state') in READY:
                asset = row.get('paths', {}).get('asset')
                if asset:
                    result[identifier.removeprefix(REMOTE_ENGINE_PREFIX)] = asset
        return result

    def tts_directory(self, voice):
        return self._request(self._root, 'tts-view', id=voice)['models']

    def _irodori_runtime_rows(self, root=None):
        iro = getattr(self.b, 'irodoriTts', None)
        if iro is None:
            return {}
        snap = iro.snapshot(root=root) if root else iro.snapshot()
        discovered = snap.get('discovered') or {}
        url_mode = snap.get('deployMode') == 'url'
        engine_ready = snap.get('ready', False) if url_mode else bool(discovered.get('binary'))
        has_ckpt = bool(discovered.get('zhMf') or discovered.get('zhRf') or discovered.get('jaMf') or discovered.get('jaRf'))
        weights_ready = snap.get('ready', False) if url_mode else bool(has_ckpt and discovered.get('codec') and discovered.get('tokenizer'))
        engine_paths = {'serverUrl': snap['configuredServerUrl']} if url_mode else (
            {'engine': discovered['binary']} if discovered.get('binary') else {})
        weight_paths = {'serverUrl': snap['configuredServerUrl']} if url_mode else {
            k: v for k, v in discovered.items() if k not in ('binary', 'discoveryWarning') and isinstance(v, str) and v
        }
        return {
            'irodori-tts-engine': {
                'id': 'irodori-tts-engine',
                'capability': IRODORI_CAPABILITY,
                'kind': 'engines',
                'version': '5.0.0',
                'names': ['外部服务 / 手动导入的 iro 引擎', 'External service / manual iro binary'],
                'state': 'installed' if engine_ready else 'missing',
                'paths': engine_paths,
                'recommended': False,
                'removable': False,
            },
            'irodori-tts-weights': {
                'id': 'irodori-tts-weights',
                'capability': IRODORI_CAPABILITY,
                'kind': 'weights',
                'version': '5.0.0',
                'names': ['外部服务 / 自备模型目录', 'External service / manual model directory'],
                'state': 'installed' if weights_ready else 'missing',
                'paths': weight_paths,
                'recommended': False,
                'removable': False,
            },
        }

    def refresh_irodori_rows(self):
        if not self._rows:
            return
        iro_rows = self._irodori_runtime_rows()
        if not iro_rows:
            return
        updated = dict(self._rows)
        updated.update(iro_rows)
        if updated != self._rows:
            self._rows = updated
            self.assetsChanged.emit()
        # Selection affects providerRows even when the engine and weights are unchanged.
        self.changed.emit()

    def snapshot(self, selector=''):
        if selector == IRODORI_CAPABILITY or (selector and selector.startswith('irodori-tts-')):
            iro_rows = self._irodori_runtime_rows()
            rows = [row for row in iro_rows.values() if selector in (row['capability'], row['id'])]
            providers = [row for row in self._deployment.provider_rows({**self._rows, **iro_rows}) if row['id'] == IRODORI_CAPABILITY]
            iro = getattr(self.b, 'irodoriTts', None)
            return {'root': self.root, 'platform': self._platform, 'assets': rows, 'providers': providers,
                    'busy': self.busy, 'activeAsset': self.activeAsset, 'error': self.error,
                    **({'irodori': iro.snapshot()} if iro is not None else {})}
        rows = self.rows
        providers = self.providerRows
        if selector:
            providers = [row for row in providers if row['id'] == selector]
            rows = [row for row in rows if selector in (row['capability'], row['id'])]
            if not rows and not self.busy and not self.error:
                raise ValueError('Unknown local capability or asset')
        return {'root': self.root, 'platform': self._platform, 'assets': rows, 'providers': providers,
                'busy': self.busy, 'activeAsset': self.activeAsset, 'error': self.error}

    @Property('QVariantMap', notify=changed)
    def availableUpdates(self):
        return updates.available(self._rows, self.providerRows, self._online)

    @Property(bool, notify=changed)
    def updatesChecked(self):
        return self._checked

    @Property('QVariantMap', notify=changed)
    def quoteMemUpdate(self):
        return self._quote_updates.state()

    @Slot(bool)
    def setQuoteMemAutoUpdate(self, enabled):
        try:
            self._set_startup_asset(SERVICE, enabled)
            self._quote_updates.schedule()
        except OSError as exc:
            self.b.toast.emit(str(exc))
        self.changed.emit()

    @Slot()
    def checkQuoteMemUpdate(self):
        self._quote_updates.check()

    def quote_mem_ready(self, paths, stop):
        self._quote_updates.service_ready(paths, stop)

    @Property(str, notify=changed)
    def cuaLatest(self):
        return self._cua_latest

    def _cua_release(self, root):
        return self._request(root, 'check-cua', systemProxy=system_proxy('https://api.github.com/'), timeout=32)

    @Slot()
    def checkCuaUpdate(self):
        if self.busy or self.b._closing:
            return
        self._checked = False
        self._cua_latest = ''
        self._online.pop('umeko-cua', None)
        self._start('', lambda root: {'cuaRelease': self._cua_release(root)}, operation='checkCuaUpdate')

    @Slot()
    def restoreBundledCua(self):
        if self.busy or self.b._closing or 'umeko-cua' not in self._pins:
            return
        pins = {key: pin for key, pin in self._pins.items() if key != 'umeko-cua'}

        def restore(root, report):
            # Keep the active pin until the offline package passes verification.
            self.prepare('umeko-cua', root, publish=False, report=report, pins=pins)
            row = self._request(root, 'verify', id='umeko-cua', updates=pins)
            if row['state'] != 'installed' or not row['source']['url'].startswith('bundle:'):
                raise ValueError('本地能力版本已变化，请重新检查更新')
            return {'snapshot': self._request(root, 'list', updates=pins), 'restoredCua': pins}

        self._start('umeko-cua', restore, operation='download')

    @Slot()
    def checkUpdates(self):
        if self.busy or self.b._closing:
            return
        self._checked = False
        include_memory = bool(self._quote_updates.installed)
        include_cua = self._rows.get('umeko-cua', {}).get('state') == 'installed'
        self._cua_latest = ''
        self._online.pop('umeko-cua', None)

        def check(root):
            try:
                proxy = system_proxy('https://raw.githubusercontent.com/')
                result = self._request(root, 'check-updates', systemProxy=proxy, timeout=32)
            except (OSError, RuntimeError, ValueError) as exc:
                if not include_memory and not include_cua:
                    raise
                result = {'message': str(exc)}
            if include_cua:
                try:
                    result['cuaRelease'] = self._cua_release(root)
                except (OSError, RuntimeError, ValueError) as exc:
                    result['message'] = result.get('message') or str(exc)
            if include_memory:
                try:
                    result['quoteRelease'] = self._quote_updates.fetch(root)
                except (OSError, RuntimeError, ValueError):
                    result['quoteError'] = CHECK_FAILED
                    result['message'] = result.get('message') or CHECK_FAILED
            return result

        self._start('', check, operation='checkUpdates')

    def _request(self, root, operation, **arguments):
        if self._pins:
            arguments.setdefault('updates', self._pins)
        return request_assets(self.b.root, root, operation, **arguments)

    def _catalog_snapshot(self, root):
        _diagnostic('catalog_request')
        snapshot = self._request(root, 'list')
        _diagnostic('catalog_response')
        return snapshot

    def _scan_legacy_assets(self, snapshot):
        # Credential and filesystem lookups are optional enrichment. Keep one
        # scan in flight and retain only the latest snapshot while it runs.
        self._legacy_scan_next = snapshot
        if self._legacy_scan_running:
            return
        plugins = getattr(self.b, 'providerPlugins', None)
        self._legacy_scan_next = None
        if plugins is None:
            return
        self._legacy_scan_running = True

        def scan():
            _diagnostic('legacy_scan_start')
            try:
                accounts = tuple(self.b.store.data['providers'])
                selected = {row['providerId'] for row in self.b.store.data['multimodal'].values()}
                accounts = sorted(accounts, key=lambda account: account['id'] not in selected)
                sources = scan_generation_assets(self.b.store.directory, plugins, accounts, snapshot)
            except Exception as exc:
                _diagnostic(f'legacy_scan_failed type={type(exc).__name__}')
                sources = None
            _diagnostic('legacy_scan_done')
            self._legacyScanDone.emit(sources)

        worker = Thread(target=scan, daemon=True)
        try:
            worker.start()
        except RuntimeError as exc:
            self._legacy_scan_running = False
            _diagnostic(f'legacy_scan_failed type={type(exc).__name__}')

    @Slot(object)
    def _finish_legacy_scan(self, sources):
        self._legacy_scan_running = False
        if self.b._closing:
            return
        if self._legacy_scan_next is not None:
            self._scan_legacy_assets(self._legacy_scan_next)
            return
        if sources is None:
            return
        rows = {}
        for identifier, row in self._rows.items():
            item = dict(row)
            if paths := sources.get(identifier):
                item['legacyPaths'] = paths
            else:
                item.pop('legacyPaths', None)
            rows[identifier] = item
        if rows != self._rows:
            with self._lease_lock:
                self._rows = rows
            self.assetsChanged.emit()
            self.changed.emit()

    def prepare(self, selector, root=None, route=None, *, publish=True, report=None, pins=None, cancel=None):
        """Prepare one capability for the existing synchronous Study tool or the job worker."""
        if report and cancel is None and self._pending:
            # Include automatic speech and remote-engine downloads in the
            # same native --control protocol as user-paused data downloads.
            cancel = self._cancel_transfer
        with self._lock:
            if self.b._closing or (cancel is not None and cancel.is_set()):
                raise InterruptedError('Local capability preparation cancelled')
            if root is None and self._migration.get('state') in ('scanning', 'copying', 'verifying', 'activating'):
                raise ValueError('正在迁移本地能力，请稍后重试')
            root = root or self._root
            overrides = {'updates': pins} if pins is not None else {}
            catalog = self._request(root, 'list', **overrides)
            rows = [row for row in catalog['assets'] if selector in (row['capability'], row['id'])]
            if not rows:
                raise ValueError('Unknown local capability or asset')
            if selector == 'speech-output':
                rows = [row for row in rows if row['id'] in ('tts-engine', 'tts-shared', DEFAULT_VOICE)]
            elif selector in ('speech-qwen3', 'speech-irodori'):
                rows = [row for row in rows if not self._deployment.optional(row)]
            if any(row['state'] == 'unsupported' for row in rows):
                raise ValueError('This capability is unavailable on the current platform')
            if selector == 'data-qa' and any(row['state'] not in READY for row in rows):
                self._request(root, 'data-qa-space')
            connection = {}
            if route is not None and any(row['state'] not in READY for row in rows):
                options = route(next(row['source']['url'] for row in rows if row['state'] not in READY))
                if not options.get('ok'):
                    raise ValueError('Could not resolve the download route')
                field = 'systemProxy' if options.get('mode') == 'system' else 'proxy'
                connection = {field: options.get('proxy', ''), 'caFile': options.get('caFile') or None}
            if report:
                report({row['id']: {'state': 'queued', 'total': row['source']['bytes'],
                                    'bytes': row.get('partialBytes', 0)}
                        for row in rows if row['state'] not in READY})
                if selector == 'data-qa':
                    report({row['id']: {'state':'done','bytes':row['source']['bytes'],'total':row['source']['bytes']}
                            for row in rows if row['state'] in READY})
            prepared = []
            preferred_routes = {}
            for row in rows:
                if cancel is not None and cancel.is_set():
                    raise InterruptedError('Local capability preparation cancelled')
                if row['state'] in READY:
                    prepared.append(row)
                    continue
                identifier = row['id']
                options = dict(connection)
                if cancel is not None:
                    options['cancel'] = cancel
                proxy = options.get('systemProxy', '')
                if 'systemProxy' in options:
                    options['preferDirect'] = preferred_routes.get(proxy) == 'direct'
                if route is None:
                    proxy = system_proxy(row['source']['url'])
                    options.update(systemProxy=proxy, preferDirect=preferred_routes.get(proxy) == 'direct')
                if report:
                    options['on_progress'] = lambda update: report({identifier: update})
                asset = self._request(root, 'download', id=identifier, **overrides, **options)
                if proxy and asset.get('downloadRoute'):
                    preferred_routes[proxy] = asset['downloadRoute']
                prepared.append(asset)
                if report:
                    report({identifier: {'state': 'done', 'total': row['source']['bytes'],
                                         'bytes': row['source']['bytes']}})
        if publish:
            self.refreshRequested.emit()
        return {'assets': prepared}

    def _start(self, selector, action, *, operation, automatic=False, pause=()):
        download = operation in DOWNLOAD_OPERATIONS
        token = 'local-capabilities:' + uuid4().hex
        # Commit the operation reservation under the same lock as path acquisition.
        with self._lease_lock:
            if self._pending:
                raise ValueError('本地能力正在处理另一项操作 / Another asset operation is in progress')
            root = self._root
            if operation in ('setRoot', 'moveRoot') and self._leases:
                raise ValueError(MESSAGES[next(iter(self._leases.values()))[3]])
            if operation not in ('list', 'verify', 'checkUpdates'):
                cap = self._capability(selector)
                if reason := self._lease_reason(cap, selector if cap != selector else ''):
                    raise ValueError(MESSAGES[reason])
            self._pending = (token, selector, operation)
        if pause:
            owner = object()
            try:
                self.b.providerPlugins.pause_local(pause, owner=owner)
            except Exception:
                with self._lease_lock:
                    self._pending = None
                raise
            self._pause_owner = owner
            self._paused_accounts = pause
        self._pending_automatic = automatic
        if download:
            self._cancel_transfer = Event()
            self._download_active = selector
            self._download_paused.discard(selector)
            if selector.startswith('data-qa'):
                self._download_paused.difference_update(('data-qa','data-qa-engine','data-qa-bge-base-zh'))
            self._download_failed.pop(selector, None)
            self.downloadsChanged.emit()
        self._error = ''
        self.changed.emit()

        def run():
            try:
                if pause:
                    self.b.providerPlugins.close_paused_clients(pause)
                if download:
                    value = action(root, lambda update: self._report_download(token, update))
                else:
                    value = action(root)
                if value and 'snapshot' in value:
                    return value
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
                if download and self._cancel_transfer and self._cancel_transfer.is_set():
                    value = {'state': 'paused'}
                else:
                    value = {'state': 'error', 'message': str(exc)}
                    if isinstance(exc, NativeCapabilityError):
                        value['code'] = exc.code
            if self.b._closing:
                return value
            try:
                snapshot = self._catalog_snapshot(root)
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
                if not value or value.get('state') != 'error':
                    raise
                snapshot = None
            _diagnostic(f'worker_done token={token}')
            return {'snapshot': snapshot, **(value or {})}
        try:
            self.b._job(token, run)
        except RuntimeError as exc:
            self._finish_operation(token, self._completion_error(exc))
            return False
        return True

    def start_automatic_assets(self):
        """Only the primary desktop instance starts background downloads."""
        if self._startup_enabled:
            return
        scheduler = getattr(self.b, '_startup_scheduler', None)
        if scheduler is not None:
            scheduler.run_now('local_capabilities_refresh')
        self._startup_enabled = True
        self._quote_updates.schedule()
        self._startup_speech = [key for key in STARTUP_SPEECH if key not in self._disabled_startup]
        if self.b.store.data.get('desktop', {}).get('remoteWorkspaceEnabled', True):
            self._remote_attempted = set()
        self._startup_timer.start(1500)

    def remote_workspace_changed(self, enabled):
        if not self._startup_enabled or enabled == (self._remote_attempted is not None):
            return
        self._remote_attempted = set() if enabled else None
        if enabled:
            self._startup_timer.start(0)

    def _next_remote_engine(self):
        if self._remote_attempted is None:
            return ''
        # Catalog order is for target servers, independent of the desktop OS.
        return next((key for key, row in self._rows.items()
                     if row.get('capability') == 'remote-engine' and key.startswith(REMOTE_ENGINE_PREFIX)
                     and row.get('state') in ('missing', 'incomplete')
                     and key not in self._disabled_startup and key not in self._remote_attempted), '')

    def _advance_startup_assets(self):
        if self.b._closing:
            return
        if self.busy or self._migration.get('state') == 'waiting':
            self._startup_timer.start(1000)
            return
        if self._waiting_speech and self._speech_deployment_idle():
            capability = min(self._waiting_speech, key=lambda key: not self._waiting_speech[key][2])
            root, deployment, identifier = self._waiting_speech.pop(capability)
            self.downloadsChanged.emit()
            if root == self._root and self._deployment.startup_assets_ready(capability, deployment):
                self._apply_startup_speech(capability, deployment, identifier)
            else:
                self._startup_timer.start(0)
            return
        while self._startup_speech:
            capability = self._startup_speech.pop(0)
            try:
                bundled = self._deployment.startup_source(capability)
            except (OSError, RuntimeError, ValueError) as error:
                self._download_failed[capability] = str(error)
                self.downloadsChanged.emit()
                continue
            if bundled is None:
                continue
            self._start(capability, lambda root, report: self._deployment.prepare(
                capability, root, bundled=bundled, report=report), operation='installProvider', automatic=True)
            return
        if identifier := self._next_remote_engine():
            # Yield to explicit operations between assets. A failed download can be
            # retried manually without repeatedly blocking the queue this launch.
            self._remote_attempted.add(identifier)
            self._download_asset(identifier, automatic=True)
        elif self._waiting_speech:
            self._startup_timer.start(1000)

    def _download_asset(self, identifier, *, automatic=False):
        route = None
        if identifier == 'data-qa' or self._rows.get(identifier, {}).get('capability') == 'data-qa':
            network = self.b.cowork.webNetwork
            scope = network.coding_scope
            route = lambda url: network.route({'scope': scope, 'url': url})
        return self._start(identifier, lambda root, report: self.prepare(
            identifier, root, route=route, publish=False, report=report), operation='download', automatic=automatic)

    def _speech_deployment_idle(self):
        pool = self.b._pool
        plugins = self.b.providerPlugins
        return not (self.b.voiceInput.active or plugins.busy or any(plugins.leases.copy().values())
                    or any(pool.protected(record) for record in pool.records.values()))

    def _apply_startup_speech(self, capability, deployment, identifier):
        name = 'local-capabilities:' + uuid4().hex
        with self._lease_lock:
            self._pending = (name, capability, 'installProvider')
        self._pending_automatic = True
        self.downloadsChanged.emit()
        self.changed.emit()
        try:
            if identifier:
                value = self._deployment.finish(identifier, deployment, automatic=True)
                result = {'ok': True, 'value': value}
            else:
                self._begin_deployment(name, deployment)
                return
        except Exception as error:
            result = self._completion_error(error)
        self._finish_operation(name, result)

    def _defer_startup_speech(self, name, deployment, identifier=''):
        self._waiting_speech[deployment['capability']] = (self._root, deployment, identifier)
        self.downloadsChanged.emit()
        self._finish_operation(name, {'ok': True, 'value': {}})

    def _begin_deployment(self, name, deployment):
        identifier = self._deployment.begin(deployment, automatic=self._pending_automatic)
        self._pending_login = (name, identifier, deployment)
        self.changed.emit()

    @Slot()
    def _refresh_after_prepare(self):
        if self._pending:
            self._refresh_again = True
        else:
            self.refresh()

    @Slot()
    def ensureRefreshed(self):
        """Recheck files on demand, including after changes outside the app."""
        scheduler = getattr(self.b, '_startup_scheduler', None)
        if scheduler is not None and scheduler.run_now('local_capabilities_refresh'):
            return
        self._refresh_after_prepare()

    @Slot()
    def refresh(self):
        scheduler = getattr(self.b, '_startup_scheduler', None)
        if scheduler is not None:
            scheduler.cancel('local_capabilities_refresh')
        if not self._pending and not self.b._closing:
            self._start('', lambda root: None, operation='refresh')

    def enqueue(self, operation, identifier, path='', *, automatic=False):
        if self._pending:
            raise ValueError('本地能力正在处理另一项操作 / Another asset operation is in progress')
        if operation == 'updatePackage':
            operation = 'update'
        if operation in (*REMOVALS, 'update', 'deploy', 'installProvider', 'import', 'migrate'):
            blocker = self.operation_blocker(operation, identifier)
            if blocker['blocked']:
                raise ValueError(blocker['message'])
        if operation == 'update':
            # A row action targets one asset, but still needs its owning account
            # for activity checks, pausing, and activation of the verified ZIP.
            capability = self._capability(identifier)
            plan = (self._quote_updates.plan() if capability == 'quotemem'
                    else self.availableUpdates.get(capability, {}))
            if identifier != capability:
                plan = {identifier: plan[identifier]} if identifier in plan else {}
            if not plan:
                raise ValueError('本地能力版本已变化，请重新检查更新')
            self._cancel_startup_speech(capability)
            for key in (capability, *plan):
                self._download_failed.pop(key, None)
            return self._start(identifier, lambda root, report: updates.download(
                self, root, plan, self._online, report), operation=operation, automatic=automatic,
                pause=self._affected(capability, identifier if identifier != capability else None, operation))
        if operation in ('installProvider', 'uninstallProvider', 'deploy'):
            weight = self._rows.get(identifier, {}) if operation == 'deploy' else {}
            capability = weight.get('capability', '') if operation == 'deploy' else identifier
            if capability not in PROVIDERS or (operation == 'deploy' and weight.get('kind') != 'weights'):
                raise ValueError('未知本地供应商或权重 / Unknown local Provider or weight')
            if operation == 'uninstallProvider':
                self._cancel_startup_speech(capability)
                return self._start(identifier, lambda root: {'uninstall': capability}, operation=operation,
                                   pause=() if capability == IRODORI_CAPABILITY else self._affected(capability, operation=operation))
            if capability == IRODORI_CAPABILITY:
                iro = getattr(self.b, 'irodoriTts', None)
                if iro is None:
                    raise ValueError('Irodori-TTS 服务不可用')
                if not iro.is_ready():
                    from .irodori_tts import IRODORI_NOT_READY
                    raise ValueError(IRODORI_NOT_READY)
                iro.configure_dict({'activate': True, 'toolEnabled': True})
                return self._start(identifier, lambda root: {'irodoriActivated': True}, operation=operation)
            provider = next((row for row in self.providerRows if row['id'] == capability), {})
            if not provider.get('available'):
                raise ValueError('当前平台没有可安装的本地供应商')
            spec = PROVIDERS[capability]
            bundled = self._deployment.bundled_source(spec.plugin) if not spec.package else None
            self._cancel_startup_speech(capability)
            return self._start(identifier, lambda root, report: self._deployment.prepare(
                capability, root, weight_id=identifier if weight else '', bundled=bundled, report=report),
                operation=operation)
        if operation == 'migrate':
            row = self._rows.get(identifier, {})
            paths = row.get('legacyPaths', {})
            if not paths or not row.get('source') or row['state'] in READY:
                raise ValueError('没有可迁移的旧版文件')

            def migrate(root):
                anchor, raw = next(iter(paths.items()))
                path = local_path(raw)
                if not path.exists():
                    raise ValueError('找不到旧版文件，请刷新后重试')
                return {'asset': self._request(root, 'migrate', id=identifier, path=str(path), anchor=anchor)}

            return self._start(identifier, migrate, operation=operation,
                               pause=self._affected(row['capability'], identifier, operation))
        if operation == 'import' and identifier == 'data-qa':
            files = self._import_files.pop(identifier, [])
            if not files:
                raise ValueError('这个文件不是数据库需要的组件压缩包，或者版本不对。')
            return self._start(identifier, lambda root: self._request(root, 'import-batch', paths=files),
                               operation=operation)
        if operation == 'removeLegacy':
            row = self._rows.get(identifier, {})
            paths = row.get('legacyPaths', {})
            if not paths:
                raise ValueError('没有可删除的旧版文件')
            pause = self._affected(row['capability'], identifier, operation)

            def remove_legacy(_root):
                result = remove_legacy_asset(identifier, paths, profile=self.b.store.directory)
                return {'removedLegacy': identifier, 'cleanupPending': result['cleanupPending']}

            return self._start(identifier, remove_legacy, operation=operation, pause=pause)
        if operation not in ('download', 'import', 'verify', 'remove'):
            raise ValueError('Unknown asset operation')
        if operation == 'download':
            return self._download_asset(identifier)
        if operation == 'remove':
            row = updates.managed_copy(self._rows.get(identifier, {}))
            finish = self._data_retirement() if row.get('capability') == 'data-qa' else None
            if identifier in STARTUP_SPEECH.get(row['capability'], ()):
                self._cancel_startup_speech(row['capability'])
            def remove(root):
                if finish:
                    finish()
                options = {'installedVersion': row['installedVersion']} if row['installedVersion'] else {}
                return {'asset': self._request(root, 'remove', id=identifier, **options), 'removed': identifier}
            return self._start(identifier, remove, operation=operation,
                pause=self._affected(row['capability'], identifier, operation))
        arguments = {'id': identifier}
        if operation == 'verify':
            installed = updates.managed_copy(self._rows.get(identifier, {}))
            if installed['installedVersion']:
                arguments['installedVersion'] = installed['installedVersion']
        if operation == 'import':
            local = local_path(path or self._import_files.pop(identifier, ''))
            if not local.is_file():
                raise ValueError('请选择要加载的资产文件 / Select a local asset file')
            arguments['path'] = str(local)
        return self._start(identifier, lambda root: {'asset': self._request(root, operation, **arguments)},
                           operation=operation,
                           pause=self._affected(self._capability(identifier), identifier, operation)
                           if operation == 'import' else ())

    def _cancel_startup_speech(self, capability):
        if self._waiting_speech.pop(capability, None):
            self.downloadsChanged.emit()
        if capability in self._startup_speech:
            self._startup_speech.remove(capability)

    def _set_startup_asset(self, capability, enabled):
        if capability != SERVICE and capability not in STARTUP_SPEECH and not capability.startswith(REMOTE_ENGINE_PREFIX):
            return
        if enabled == (capability not in self._disabled_startup):
            return
        disabled = self._disabled_startup - {capability} if enabled else self._disabled_startup | {capability}
        self._write_settings(self._root, disabled)
        self._disabled_startup = disabled

    @Slot(str)
    def openAssetDirectory(self, identifier):
        row = updates.managed_copy(self._rows.get(identifier, {}))
        paths = [row.get('directory'), *row.get('legacyPaths', {}).values()]
        if row.get('state') == 'bundled':
            paths.extend(row.get('paths', {}).values())
        for value in paths:
            if not value:
                continue
            try:
                path = local_path(value)
                if path.exists():
                    self.b.openChatboxPath(str(path if path.is_dir() else path.parent), False)
                    return
            except (OSError, ValueError, RuntimeError):
                continue
        self.b.toast.emit('文件已移动或不存在')

    @Slot(str, str)
    def stopCapability(self, capability, identifier):
        if not identifier or identifier not in self._affected(capability):
            self._error = '供应商已变更，请重新选择'
        else:
            self._error = ''
            self._interrupt((identifier,))
        self.changed.emit()

    def _removal_target(self, operation, identifier):
        row = updates.managed_copy(self._rows.get(identifier, {}))
        if operation == 'uninstallProvider':
            affected = set(self._affected(identifier, operation=operation))
            accounts = tuple(sorted((a['id'], a.get('pluginVersion', ''), a.get('localCapability', ''))
                                    for a in self.b.store.data['providers']
                                    if a['id'] in affected))
            return self._root, accounts
        if operation == 'removeLegacy':
            return self._root, tuple(sorted(row.get('legacyPaths', {}).items()))
        return self._root, row.get('directory'), row['installedVersion'], row.get('removable'), row.get('state')

    @Slot(str, str)
    @Slot(str, str, str)
    def perform(self, operation, identifier, url=''):
        try:
            if operation in REMOVALS and self.busy and not self._download_active:
                raise ValueError('本地能力正在处理另一项操作 / Another asset operation is in progress')
            if self.busy and operation == 'import':
                if identifier != 'data-qa':
                    self._import_files[identifier] = QUrl(url).toLocalFile()
                self._download_queue[identifier] = operation
                self.downloadsChanged.emit()
                return
            if self.busy and operation in (*DOWNLOAD_OPERATIONS, *REMOVALS):
                if identifier != self._download_active and identifier not in self._download_queue:
                    self._download_queue[identifier] = operation
                    if operation in REMOVALS:
                        self._queued_removals[identifier] = self._removal_target(operation, identifier)
                    self._download_failed.pop(identifier, None)
                    self.downloadsChanged.emit()
                return
            self.enqueue(operation, identifier, QUrl(url).toLocalFile() if url else '')
        except (ValueError, OSError, RuntimeError) as exc:
            self._error = str(exc)
            self.changed.emit()

    @Slot('QVariantList')
    def importDataFiles(self, urls):
        self._import_files['data-qa'] = [QUrl(url).toLocalFile() for url in urls]
        self.perform('import', 'data-qa')

    @Slot()
    def cancelDataDownload(self):
        if self._download_active in ('data-qa', 'data-qa-engine', 'data-qa-bge-base-zh') and self._cancel_transfer:
            self._cancel_transfer.set()

    def _save_root(self, snapshot, target):
        if snapshot['root'] != str(target) or not snapshot['platform'] or not snapshot['assets']:
            raise ValueError('本地能力目录与请求不匹配 / Asset library root mismatch')
        self._write_settings(target, self._disabled_startup)

    def _write_settings(self, target, disabled, *, pins=None):
        temporary = NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.config_file.parent,
                                      prefix='.local-capabilities-', delete=False)
        staged = Path(temporary.name)
        try:
            with temporary:
                selected = '' if target == self.default_root else str(target)
                settings = {'root': selected, 'disabledStartup': sorted(disabled)}
                active = self._pins if pins is None else pins
                if active:
                    settings['updates'] = active
                json.dump(settings, temporary, ensure_ascii=False)
                temporary.flush()
                os.fsync(temporary.fileno())
            staged.replace(self.config_file)
        finally:
            staged.unlink(missing_ok=True)

    def _data_retirement(self):
        from .database import retire_idle
        pool = getattr(self.b, '_pool', None)
        qa = getattr(self.b, 'database', None)
        if not pool:
            return lambda: None
        if qa and qa.building:
            raise ValueError(MESSAGES['data_building'])
        exits = []
        for process in retire_idle(pool):
            event = Event()
            process.finished.connect(lambda *_, e=event: e.set())
            if process.state() != process.ProcessState.NotRunning:
                exits.append(event)

        def finish():
            if any(not event.wait(8) for event in exits):
                raise ValueError('会话进程尚未退出，未更改组件库')
            if qa:
                qa.retire_daemon()
        return finish

    def _check_memory_move(self):
        memory = getattr(self.b, 'quoteMem', None)
        if memory and (reason := memory.occupancy_reason('quotemem-service')):
            raise ValueError(MESSAGES[reason])

    def change_root(self, path):
        blocker = self.operation_blocker('setRoot')
        if blocker['blocked']:
            raise ValueError(blocker['message'])
        if self.busy or self._migration.get('state') == 'waiting':
            raise ValueError('本地能力正在处理另一项操作 / Another asset operation is in progress')
        target = local_path(path) if path else self.default_root
        with self._lease_lock:
            self._migration = {}
        self.migrationChanged.emit()

        finish = self._data_retirement()
        def select(_source):
            finish()
            with self._lock:
                snapshot = self._request(target, 'initialize')
                self._save_root(snapshot, target)
            return {'selectedRoot': str(target), 'snapshot': snapshot}
        return self._start('', select, operation='setRoot', pause=self._root_accounts())

    @Slot(str, result=str)
    def migrationDestination(self, url):
        path = QUrl(url).toLocalFile()
        if not path:
            return ''
        target = Path(path)
        return str(target if target.name else target / 'Umeko-LocalCapabilities')

    @Slot(str)
    @Slot(str, bool)
    def moveRoot(self, path, interrupt=False):
        try:
            self._check_memory_move()
            if self._migration.get('state') == 'waiting' or (self.busy and not self._download_active):
                raise ValueError('本地能力正在处理另一项操作 / Another asset operation is in progress')
            target = local_path(path)
            self._error = ''
            if interrupt:
                validate_library_target(self._root, target)
                self._interrupt(tuple(key for key in self._root_accounts()
                                      if self._activity(key) == 'running'))
            self._finish_data = self._data_retirement()
            with self._lease_lock:
                self._migration = {'target': str(target), 'source': self.root}
            self._migration_progress('waiting', 0)
            self._advance_migration()
        except (ValueError, OSError, RuntimeError) as exc:
            self._error = str(exc)
            self.changed.emit()

    @Slot()
    def cancelPendingMove(self):
        if self._migration.get('state') == 'waiting':
            self._migration_timer.stop()
            with self._lease_lock:
                self._migration = {}
            self.migrationChanged.emit()

    def _advance_migration(self):
        if self.b._closing:
            return
        if self._migration_cleanup:
            if not self._speech_deployment_idle():
                self._migration_progress('waiting-cleanup', .97)
                self._migration_timer.start(1000)
                return
            source, entries = self._migration_cleanup
            self._migration_cleanup = None
            self._migration_progress('cleaning', .98)

            def clean():
                active = library_root(self.b.store.directory) == self._root and self._root.is_dir()
                return {'snapshot': None, 'cleaned': active and clean_source(source, entries)}

            self.b._job(self._pending[0], clean)
            return
        if self._migration.get('state') != 'waiting':
            return
        if self.busy or not self._speech_deployment_idle():
            self._migration_timer.start(1000)
            return
        if self.operation_blocker('moveRoot')['blocked']:
            self._migration_timer.start(1000)
            return
        accounts = self._root_accounts()
        if any(self._activity(key) == 'stopping' for key in accounts):
            self._migration_timer.start(250)
            return
        target = Path(self._migration['target'])

        def move(source):
            self._finish_data()
            with self._lock:
                return move_library(source, target, self._catalog_snapshot(source), self._request,
                                    self._save_root, self.migrationProgress.emit)
        try:
            if self._start('', move, operation='moveRoot', pause=accounts):
                self._migration_progress('scanning', 0)
            else:
                self._migration_progress('failed', 0)
        except (RuntimeError, ValueError):
            self._migration_timer.start(500)

    @Slot(str)
    def chooseRoot(self, url):
        try:
            self.change_root(QUrl(url).toLocalFile() if url else '')
        except (ValueError, OSError) as exc:
            self._error = str(exc)
            self.changed.emit()

    @Slot(str, 'QVariantMap')
    @Slot(str, object)
    def _complete(self, name, result):
        # A queued result may arrive after shutdown. Do not restart discovery for a closed profile.
        if not name.startswith('local-capabilities:') or self.b._closing:
            return
        _diagnostic(f'completion_received token={name}')
        if not self._pending or name != self._pending[0]:
            _diagnostic(f'completion_ignored token={name}')
            return
        snapshot = None
        try:
            if result['ok']:
                value = dict(result['value'])
                snapshot = value.pop('snapshot')
                if 'updates' in value:
                    self._online = value.pop('updates')
                    self._checked = True
                if release := value.pop('cuaRelease', None):
                    self._online.update(release['updates'])
                    self._cua_latest = release['latest']
                if 'restoredCua' in value:
                    pins = value.pop('restoredCua')
                    self._write_settings(self._root, self._disabled_startup, pins=pins)
                    self._pins = pins
                    self._online.pop('umeko-cua', None)
                    self._cua_latest = ''
                if release := value.pop('quoteRelease', None):
                    self._quote_updates.receive(release)
                if error := value.pop('quoteError', ''):
                    self._quote_updates.error = error
                if plan := value.pop('updated', None):
                    self._activate_update(snapshot, plan, value.pop('pins'))
                self._apply_catalog(snapshot, value.get('selectedRoot'))
                if cleanup := value.pop('cleanup', None):
                    self._migration_cleanup = cleanup
                    self.changed.emit()
                    self._scan_legacy_assets(snapshot)
                    self._advance_migration()
                    return
                if 'cleaned' in value:
                    self._migration_progress('done' if value['cleaned'] else 'incomplete', 1)
                result = {'ok': True, 'value': value}
                if deployment := value.get('deployment'):
                    if self._pending_automatic:
                        self._defer_startup_speech(name, deployment)
                    else:
                        self._begin_deployment(name, deployment)
                    if snapshot is not None:
                        self._scan_legacy_assets(snapshot)
                    return
                if capability := value.get('uninstall'):
                    result['value'] = self._deployment.uninstall(capability, owner=self._pause_owner)
                    self._set_startup_asset(capability, False)
                if identifier := value.get('removed'):
                    row = self._rows[identifier]
                    if identifier in STARTUP_SPEECH.get(row['capability'], ()):
                        self._set_startup_asset(row['capability'], False)
                    if row['capability'] == 'remote-engine':
                        self._set_startup_asset(identifier, False)
                    self._deployment.unregister_removed_voice(row, owner=self._pause_owner)
                if value.get('cleanupPending') or (value.get('asset') or {}).get('cleanupPending'):
                    self.b.toast.emit(MESSAGES['cleanup_pending'])
                if not self._pending_automatic and self.activeOperation in ('download', 'import'):
                    for key in tuple(self._disabled_startup):
                        row = self._rows.get(key, {})
                        if (row.get('capability') == 'remote-engine' and row.get('state') in READY
                                and self.activeAsset in (key, 'remote-engine')):
                            self._set_startup_asset(key, True)
        except Exception as exc:
            result = self._completion_error(exc)
        finally:
            self._resume_accounts()
        self._finish_operation(name, result)
        if snapshot is not None and result['ok']:
            self._scan_legacy_assets(snapshot)

    def _activate_update(self, snapshot, plan, pins):
        rows = {row['id']: row for row in snapshot['assets']}
        for key, item in plan.items():
            row = rows[key]
            if row.get('state') != 'installed' or row['version'] != item['version']:
                raise ValueError('本地能力版本已变化，请重新检查更新')
        if pins:
            selected = {**self._pins, **pins}
            self._write_settings(self._root, self._disabled_startup, pins=selected)
        try:
            for key, item in plan.items():
                if item['providerId']:
                    self._deployment.upgrade(item['capability'], item['providerId'], rows[key], owner=self._pause_owner)
        except Exception:
            if pins:
                self._write_settings(self._root, self._disabled_startup)
            raise
        if pins:
            self._pins = selected
            for key in pins:
                self._online.pop(key, None)

    def _apply_catalog(self, snapshot, selected_root):
        if snapshot is None:
            return
        root = Path(selected_root) if selected_root else self._root
        if snapshot['root'] != str(root):
            raise ValueError('本地能力目录与请求不匹配 / Asset library root mismatch')
        platform = snapshot['platform']
        rows = {row['id']: row for row in snapshot['assets']}
        iro = getattr(self.b, 'irodoriTts', None)
        if iro is not None:
            # Publish one snapshot for both settings and synthesis workers.
            weights = root.resolve() / 'weights'
            iro.server.asset_catalog = {
                weights / key / row['version'] / 'all': row
                for key, row in rows.items() if key in IRODORI_SHARED_WEIGHTS and row.get('version')
            }
        iro_rows = self._irodori_runtime_rows(selected_root)
        if iro_rows:
            for key, value in iro_rows.items():
                rows.setdefault(key, value)
        if root == self._root:
            for identifier, row in rows.items():
                if paths := self._rows.get(identifier, {}).get('legacyPaths'):
                    rows[identifier] = {**row, 'legacyPaths': paths}
        old = self._rows
        if selected_root or rows.get('umeko-cua', {}).get('state') != 'installed':
            self._cua_latest = ''
            self._online.pop('umeko-cua', None)
        self._platform = platform
        with self._lease_lock:
            self._rows = rows
        if all(rows.get(key, {}).get('state') in READY for key in ('data-qa-engine','data-qa-bge-base-zh')):
            self._download_paused.difference_update(('data-qa','data-qa-engine','data-qa-bge-base-zh'))
        if selected_root:
            self._root = root
            if self._remote_attempted is not None:
                self._remote_attempted.clear()
            for capability in self._waiting_speech:
                if capability not in self._startup_speech:
                    self._startup_speech.append(capability)
            self._waiting_speech.clear()
            self._download_failed.clear()
            self.downloadsChanged.emit()
        if rows != old:
            self.assetsChanged.emit()
        if selected_root or rows != old:
            if iro := getattr(self.b, 'irodoriTts', None):
                iro.changed.emit()

    @staticmethod
    def _completion_error(error):
        kind = type(error).__name__
        _diagnostic(f'completion_failed type={kind}')
        message = (str(error) if isinstance(error, (OSError, RuntimeError, ValueError))
                   else f'无法应用本地能力结果 / Could not apply asset manager result ({kind})')
        return {'ok': False, 'value': message}

    @Slot(str, object)
    def _provider_finished(self, identifier, payload):
        pending = self._pending_login
        if not pending or identifier != pending[1]:
            return
        name, _, deployment = pending
        self._pending_login = None
        try:
            if payload.get('cancelled') or payload.get('error'):
                raise ValueError(payload.get('error') or '供应商安装已取消')
            if self._pending_automatic:
                # A new turn can start while the Provider logs in.
                self._defer_startup_speech(name, deployment, identifier)
                return
            result = {'ok': True, 'value': self._deployment.finish(identifier, deployment)}
            self._set_startup_asset(deployment['capability'], True)
        except Exception as error:
            result = self._completion_error(error)
        self._finish_operation(name, result)

    def _resume_accounts(self):
        if self._paused_accounts:
            self.b.providerPlugins.resume_local(self._paused_accounts, owner=self._pause_owner)
            self._pause_owner = None
            self._paused_accounts = ()

    def _finish_operation(self, name, result):
        self._resume_accounts()
        active = self.activeAsset
        operation = self.activeOperation
        automatic = self._pending_automatic
        with self._lease_lock:
            self._pending = None
        self._pending_automatic = False
        value = result['value']
        self._error = value.get('message', '') if result['ok'] else str(value)
        if result['ok'] and value.get('missing'):
            self._error = ("Still missing: %1" if self.b.language == "en" else "还缺这些文件：%1").replace('%1', ', '.join(value['missing']))
        if self._error and self._migration.get('state') in ('scanning', 'copying', 'verifying', 'activating', 'cleaning'):
            self._migration_progress('failed', 0)
        _diagnostic(f'completion_finished token={name} ok={result["ok"]}')
        if self._download_active and operation in DOWNLOAD_OPERATIONS:
            if result['ok'] and value.get('state') == 'paused':
                self._download_paused.add(self._download_active)
                self._error = ''
            elif self._error:
                self._download_failed[self._download_active] = self._error
            self._download_active = ''
            self._download_progress.clear()
            self.downloadsChanged.emit()
        elif automatic and active:
            if self._error:
                self._download_failed[active] = self._error
            self.downloadsChanged.emit()
        self._quote_updates.finished(operation, active, automatic, self._error)
        if operation == 'cleanupQuoteMem':
            self._quote_updates.cleanup_finished(value, self._error)
        if automatic and operation in ('checkQuoteMem', 'cleanupQuoteMem'):
            self._error = ''
        if active and self._error and not automatic:
            self.b.toast.emit(self._error)
        self.changed.emit()
        self.operationFinished.emit(name, result)
        QTimer.singleShot(0, self._start_next_download)
        if not self._startup_timer.isActive() and (
                self._startup_speech or self._waiting_speech or self._next_remote_engine()):
            self._startup_timer.start(0)

    @Slot()
    def _start_next_download(self):
        if self._pending or self.b._closing:
            return
        while self._download_queue:
            identifier = next((key for key, action in self._download_queue.items() if action in REMOVALS),
                              next(iter(self._download_queue)))
            operation = self._download_queue.pop(identifier)
            self.downloadsChanged.emit()
            try:
                target = self._queued_removals.pop(identifier, None)
                if operation in REMOVALS and target != self._removal_target(operation, identifier):
                    raise ValueError(MESSAGES['queued_target_changed'])
                self.enqueue(operation, identifier)
                return
            except (ValueError, OSError, RuntimeError) as error:
                self._error = str(error)
                if operation in REMOVALS:
                    self.b.toast.emit(self._error)
                else:
                    self._download_failed[identifier] = self._error
                self.downloadsChanged.emit()
                self.changed.emit()
        if self._refresh_again:
            self._refresh_again = False
            self.refresh()
