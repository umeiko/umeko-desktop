"""Qt and agent adapters for the native versioned asset library."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile
from threading import Lock
from uuid import uuid4

from PySide6.QtCore import QObject, Property, QTimer, QUrl, Signal, Slot
from .legacy_local_assets import scan_generation_assets
from .local_provider_deployment import LocalProviderDeployment, PROVIDERS
from .windows_job import run_managed


OCR_CAPABILITIES = frozenset(('quick-ocr', 'complex-ocr'))
READY = ('installed', 'bundled')


def request_assets(resources, root, operation, *, binary=None, timeout=3660, **arguments):
    executable = 'umeko-local-capabilities.exe' if os.name == 'nt' else 'umeko-local-capabilities'
    if binary is None:
        bundle = getattr(sys, '_MEIPASS', '')
        binary = (Path(bundle) / 'local-capabilities' if bundle else
                  resources / 'build/local-capabilities') / executable
    if not binary.is_file():
        raise ValueError('本地能力组件未构建 / The native local capabilities component has not been built')
    request = {'operation': operation, 'root': str(root), 'resources': str(resources), **arguments}
    result = run_managed([str(binary)], input=json.dumps(request), encoding='utf-8',
                         capture_output=True, timeout=timeout,
                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    try:
        response = json.loads(result.stdout)
    except ValueError:
        raise ValueError('The native asset manager returned an invalid response') from None
    if not response.get('ok'):
        raise ValueError(response.get('error', 'Asset operation failed'))
    return response['result']


def local_path(path):
    local = Path(path)
    if not local.is_absolute() or str(local).startswith(('\\\\', '//')):
        raise ValueError('请选择本机的绝对路径 / Use an absolute local path')
    return local.resolve()


def library_root(profile):
    try:
        selected = json.loads((profile / 'local-capabilities.json').read_text(encoding='utf-8')).get('root', '')
        if selected:
            return local_path(selected)
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return profile.resolve() / 'local-capabilities'


class LocalCapabilities(QObject):
    changed = Signal()
    assetsChanged = Signal()
    refreshRequested = Signal()
    operationFinished = Signal(str, object)

    def __init__(self, backend):
        super().__init__(backend)
        self.b = backend
        self.config_file = backend.store.directory / 'local-capabilities.json'
        self.default_root = backend.store.directory.resolve() / 'local-capabilities'
        self._root = library_root(backend.store.directory)
        self._rows = {}
        self._platform = ''
        self._error = ''
        self._pending = None
        self._pending_login = None
        self._deployment = LocalProviderDeployment(self)
        self._lock = Lock()
        self._refresh_again = False
        self.refreshRequested.connect(self._refresh_after_prepare)
        self.b.jobDone.connect(self._complete)
        QTimer.singleShot(0, self.refresh)

    @Property(str, notify=changed)
    def root(self):
        return str(self._root)

    @Property(bool, notify=changed)
    def busy(self):
        return self._pending is not None

    @Property(str, notify=changed)
    def activeAsset(self):
        return self._pending[1] if self._pending else ''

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
        return [{**row, 'deployable': row['kind'] == 'weights' and row['capability'] in PROVIDERS,
                 'deployed': self._deployment.weight_deployed(row) if row['kind'] == 'weights' else False}
                for row in self.rows if row['capability'] != 'provider-package']

    def connect_providers(self, plugins):
        plugins.changed.connect(self.changed)
        plugins.finished.connect(self._provider_finished)
        plugins.finished.connect(lambda *_: self.refreshRequested.emit())

    def paths(self, identifier):
        row = self._rows.get(identifier, {})
        return row.get('paths', {}) if row.get('state') in READY else {}

    def tts_directory(self, voice):
        return self._request(self._root, 'tts-view', id=voice)['models']

    def snapshot(self, selector=''):
        rows = self.rows
        providers = self.providerRows
        if selector:
            providers = [row for row in providers if row['id'] == selector]
            rows = [row for row in rows if selector in (row['capability'], row['id'])]
            if not rows and not self.busy and not self.error:
                raise ValueError('Unknown local capability or asset')
        return {'root': self.root, 'platform': self._platform, 'assets': rows, 'providers': providers,
                'busy': self.busy, 'activeAsset': self.activeAsset, 'error': self.error}

    def _request(self, root, operation, **arguments):
        return request_assets(self.b.root, root, operation, **arguments)

    def _catalog_snapshot(self, root):
        snapshot = self._request(root, 'list')
        plugins = getattr(self.b, 'providerPlugins', None)
        if plugins is not None:
            accounts = tuple(self.b.store.data['providers'])
            selected = {row['providerId'] for row in self.b.store.data['multimodal'].values()}
            accounts = sorted(accounts, key=lambda account: account['id'] not in selected)
            legacy = scan_generation_assets(self.b.store.directory, plugins, accounts, snapshot)
            for row in snapshot['assets']:
                if paths := legacy.get(row['id']):
                    row['legacyPaths'] = paths
        return snapshot

    def prepare(self, selector, root=None, route=None, *, publish=True):
        """Prepare one capability for the existing synchronous Study tool or the job worker."""
        root = root or self._root
        with self._lock:
            catalog = self._request(root, 'list')
            rows = [row for row in catalog['assets'] if selector in (row['capability'], row['id'])]
            if not rows:
                raise ValueError('Unknown local capability or asset')
            if selector == 'speech-output':
                rows = [row for row in rows if row['id'] in ('tts-engine', 'tts-shared')]
            if any(row['state'] == 'unsupported' for row in rows):
                raise ValueError('This capability is unavailable on the current platform')
            connection = {}
            if route is not None and any(row['state'] not in READY for row in rows):
                options = route(next(row['source']['url'] for row in rows if row['state'] not in READY))
                if not options.get('ok'):
                    raise ValueError('Could not resolve the download route')
                connection = {'proxy': options.get('proxy', ''), 'caFile': options.get('caFile') or None}
            prepared = [row if row['state'] in READY else
                        self._request(root, 'download', id=row['id'], **connection) for row in rows]
        if publish:
            self.refreshRequested.emit()
        return {'assets': prepared}

    def _start(self, selector, action, *, root=None):
        if self._pending:
            raise ValueError('本地能力正在处理另一项操作 / Another asset operation is in progress')
        root = root or self._root
        token = 'local-capabilities:' + uuid4().hex
        self._pending = (token, selector)
        self._error = ''
        self.changed.emit()

        def run():
            try:
                value = action(root)
                return {'snapshot': self._catalog_snapshot(root), **(value or {})}
            except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
                # A batch may have installed some assets before failing.
                return {'snapshot': self._catalog_snapshot(root), 'state': 'error', 'message': str(exc)}
        self.b._job(token, run)
        return True

    @Slot()
    def _refresh_after_prepare(self):
        if self._pending:
            self._refresh_again = True
        else:
            self.refresh()

    @Slot()
    def refresh(self):
        if not self._pending and not self.b._closing:
            self._start('', lambda root: None)

    def enqueue(self, operation, identifier, path=''):
        if operation in ('installProvider', 'uninstallProvider', 'deploy'):
            weight = self._rows.get(identifier, {}) if operation == 'deploy' else {}
            capability = weight.get('capability', '') if operation == 'deploy' else identifier
            if capability not in PROVIDERS or (operation == 'deploy' and weight.get('kind') != 'weights'):
                raise ValueError('未知本地供应商或权重 / Unknown local Provider or weight')
            if self.b._models_busy():
                raise ValueError('请等待当前任务结束后管理供应商')
            if operation == 'uninstallProvider':
                return self._start(identifier, lambda root: {'uninstall': capability})
            provider = next((row for row in self.providerRows if row['id'] == capability), {})
            if not provider.get('available'):
                raise ValueError('当前平台没有可安装的本地供应商')
            spec = PROVIDERS[capability]
            bundled = self._deployment.bundled_source(spec.plugin) if not spec.package else None
            return self._start(identifier, lambda root: self._deployment.prepare(
                capability, root, weight_id=identifier if weight else '', bundled=bundled))
        if operation not in ('download', 'import', 'verify'):
            raise ValueError('Unknown asset operation')
        if operation == 'download':
            return self._start(identifier, lambda root: self.prepare(identifier, root, publish=False))
        arguments = {'id': identifier}
        if operation == 'import':
            local = local_path(path)
            if not local.is_file():
                raise ValueError('请选择要加载的资产文件 / Select a local asset file')
            arguments['path'] = str(local)
        return self._start(identifier, lambda root: {'asset': self._request(root, operation, **arguments)})

    @Slot(str, str, str)
    def perform(self, operation, identifier, url=''):
        try:
            self.enqueue(operation, identifier, QUrl(url).toLocalFile() if url else '')
        except (ValueError, OSError) as exc:
            self._error = str(exc)
            self.changed.emit()

    def change_root(self, path):
        root = local_path(path) if path else self.default_root

        def select(target):
            target.mkdir(parents=True, exist_ok=True)
            with self._lock:
                # Validate the library before recording the new preference.
                self._request(target, 'initialize')
                with NamedTemporaryFile(mode='w', encoding='utf-8', dir=self.config_file.parent,
                                        prefix='.local-capabilities-', delete=False) as temporary:
                    staged = Path(temporary.name)
                    json.dump({'root': str(target)}, temporary, ensure_ascii=False)
                try:
                    staged.replace(self.config_file)
                finally:
                    staged.unlink(missing_ok=True)
            return {'selectedRoot': str(target)}
        return self._start('', select, root=root)

    @Slot(str)
    def chooseRoot(self, url):
        try:
            self.change_root(QUrl(url).toLocalFile() if url else '')
        except (ValueError, OSError) as exc:
            self._error = str(exc)
            self.changed.emit()

    @Slot(str, 'QVariantMap')
    def _complete(self, name, result):
        if not self._pending or name != self._pending[0]:
            return
        if not result['ok']:
            self._finish_operation(name, result)
            return
        value = result['value']
        if value.get('selectedRoot'):
            self._root = Path(value['selectedRoot'])
        old = self._rows
        snapshot = value.pop('snapshot')
        if snapshot['root'] == self.root:
            self._platform = snapshot['platform']
            self._rows = {row['id']: row for row in snapshot['assets']}
        if self._rows != old:
            self.assetsChanged.emit()
        try:
            if deployment := value.get('deployment'):
                identifier = self._deployment.begin(deployment)
                self._pending_login = (name, identifier, deployment)
                self.changed.emit()
                return
            if capability := value.get('uninstall'):
                result['value'] = self._deployment.uninstall(capability)
        except (OSError, RuntimeError, ValueError) as error:
            result = {'ok': False, 'value': str(error)}
        self._finish_operation(name, result)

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
            result = {'ok': True, 'value': self._deployment.finish(identifier, deployment)}
        except (OSError, RuntimeError, ValueError) as error:
            result = {'ok': False, 'value': str(error)}
        self._finish_operation(name, result)

    def _finish_operation(self, name, result):
        active = self.activeAsset
        self._pending = None
        value = result['value']
        self._error = value.get('message', '') if result['ok'] else str(value)
        if active and self._error:
            self.b.toast.emit(self._error)
        self.changed.emit()
        self.operationFinished.emit(name, result)
        if self._refresh_again:
            self._refresh_again = False
            QTimer.singleShot(0, self.refresh)
