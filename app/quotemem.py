"""Settings, asset readiness and lifecycle for the optional desktop memory service."""
from collections import Counter
from html import unescape
import re
import subprocess
import threading

from PySide6.QtCore import QObject, Property, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

from .provider_plugins import ProtectedSecrets
from .quotemem_service import (DEFAULTS, ENGINE, SERVICE, WEIGHTS, child_environment, default_embedding,
                               embedding_selection, model_ids, normalize, supervise, supports_role)
from .windows_job import run_managed


class QuoteMem(QObject):
    changed = Signal()
    injectionsChanged = Signal()
    _progress = Signal(object, str, object)
    _console = Signal(object, str)

    def __init__(self, backend):
        super().__init__(backend)
        self.b = backend
        self.root = backend.store.directory / 'quotemem'
        self.vault = ProtectedSecrets(self.root / 'credentials.enc')
        self._thread = self._stop = self._target = None
        # ``openConsole`` runs outside the service thread.  Keep its lifetime
        # separate from ``_thread`` because the service can exit while the CLI
        # is still finishing its one-time-code request.
        self._console_jobs = 0
        self._console_lock = threading.Lock()
        self._switch_timer = QTimer(self, singleShot=True)
        self._switch_timer.timeout.connect(self.refresh)
        self._client = {}
        self._status = 'off'
        self._injections = {}
        self._uses_engine = False
        self._error = ''
        saved = backend.store.data.get('quoteMem')
        if isinstance(saved, dict) and saved.get('chatSource', 'umeko') == 'umeko':
            # Older profiles had no dedicated extraction model. Keep the other
            # settings, but require an explicit choice before sending any text.
            if saved.get('enabled'):
                self._error = '请为记忆提炼与审核选择供应商和模型 ID 后重新启用'
            saved = dict(saved, enabled=False, chatSource='provider', chatProviderId='', chatModelId='')
        try:
            self._settings = normalize(saved)
        except ValueError as error:
            self._settings = dict(DEFAULTS)
            self._error = str(error)
        self._progress.connect(self._update)
        self._console.connect(self._show_console)
        self._default = {}
        backend.changed.connect(self.refresh)
        backend.localCapabilities.assetsChanged.connect(self.refresh)
        self.refresh()

    @Property('QVariantMap', notify=changed)
    def settings(self):
        return dict(self._settings)

    def _providers(self, role):
        ready = getattr(getattr(self.b, 'adapter', None), 'ready', True) is not False
        return (p for p in self.b.store.data.get('providers', []) if supports_role(p, role, ready))

    @Slot(str, result='QVariantList')
    def providers(self, role):
        rows = []
        for provider in self._providers(role):
            label = provider.get('name') or provider['id']
            account = provider.get('accountLabel')
            rows.append(dict(id=provider['id'], label=f'{label} ({account})' if account else label))
        labels = Counter(row['label'] for row in rows)
        for row in rows:
            if labels[row['label']] > 1:
                row['label'] += ' · ' + row['id']
        return rows

    @Slot(str, str, result='QStringList')
    def modelIds(self, role, provider_id):
        provider = next((p for p in self._providers(role) if p['id'] == provider_id), None)
        if not provider:
            return []
        return list(dict.fromkeys(model_ids(self.b.store.data, provider, role)))

    def _available(self, config, role):
        provider = next((p for p in self._providers(role) if p['id'] == config[role + 'ProviderId']), None)
        return bool(provider and config[role + 'ModelId'] in model_ids(self.b.store.data, provider, role))

    def _paths(self):
        return {key: self.b.localCapabilities.paths(key) for key in (SERVICE, ENGINE, WEIGHTS)}

    @Property('QVariantMap', notify=changed)
    def state(self):
        paths = self._paths()
        return dict(phase=self._status, error=self._error, service=bool(paths[SERVICE]), defaultEmbedding=self._default,
                    embedding=bool(paths[ENGINE] and paths[WEIGHTS]), updatePending=self._switch_timer.isActive())

    def client(self, record):
        # Only direct, local, built-in Pi desktop prompts are eligible.
        if not self._client or any(getattr(record, k, None) for k in (
                'terminal_owned', 'external_pi', 'global_agent', 'im_channel', 'cowork', 'agent_task_id')):
            return None
        if self.b._remote_project_for_workspace(record.workspace):
            return None
        return dict(self._client)

    # Transient inspection only. Never add recall text to message data, search
    # indexes or settings. Pi keeps the user timestamp when rebuilding history.
    @Property('QVariantMap', notify=injectionsChanged)
    def injectionKeys(self):
        return {key: kind for key, (kind, _, _) in self._injections.items()}

    @Slot(str, result=str)
    def injection(self, key):
        return self._injections.get(key, (None, ''))[1]

    @Slot(str, result=str)
    def injectionPreview(self, key):
        # QuoteMem 0.6.2 escapes these text nodes. Show them without the
        # surrounding model instructions, keeping the full prompt available.
        kind, raw, _ = self._injections.get(key, (None, '', []))
        blocks = re.findall(r'^<(said-recently|memory)(?: [^<>\n]*)?>\n([^<]*)\n</\1>$', raw, re.MULTILINE)
        return '\n\n'.join(unescape(body) for _, body in blocks) or ('' if kind == 'forget' else raw)

    @Slot(str, result='QVariantList')
    def forgetReceipts(self, key):
        return self._injections.get(key, (None, '', []))[2]

    def record_injection(self, record, event):
        session, stamp, text = event.get('sessionId'), event.get('timestamp'), event.get('context')
        if (not self._settings['enabled'] or not self._client or event.get('url') != self._client['url']
                or event.get('instance') != self._client.get('instance')
                or not session or session != record.id or not isinstance(stamp, int) or stamp <= 0
                or not isinstance(text, str) or not text.strip() or len(text) > 65536):
            return
        key = f'{session}/{stamp}'
        if key in self._injections:
            return
        if len(self._injections) >= 128:
            del self._injections[next(iter(self._injections))]
        kind = 'forget' if event.get('kind') == 'forget' else 'recall'
        receipts = event.get('receipts') if kind == 'forget' else None
        self._injections[key] = (kind, text, receipts if isinstance(receipts, list) else [])
        self.injectionsChanged.emit()

    def clear_injections(self, sessions=None):
        removed = [key for key in self._injections if sessions is None or key.partition('/')[0] in sessions]
        for key in removed:
            del self._injections[key]
        if removed:
            self.injectionsChanged.emit()

    def occupancy_reason(self, asset):
        """Return the user-facing occupancy key for a QuoteMem asset."""
        running = bool(self._thread and self._thread.is_alive())
        if running and (asset == SERVICE or (asset in (ENGINE, WEIGHTS) and self._uses_engine)):
            return 'memory_running'
        with self._console_lock:
            console_jobs = self._console_jobs
        if asset == SERVICE and console_jobs > 0:
            return 'memory_console'
        return ''

    def occupies(self, asset):
        return bool(self.occupancy_reason(asset))

    @Slot('QVariantMap', result=bool)
    def save(self, fields):
        # The form never receives stored keys. A URL change invalidates its saved key.
        previous = self._settings
        values = {**previous, **fields}
        updates = {}
        for role in ('chat', 'embed'):
            key = str(fields.get(role + 'Key') or '').strip()
            url = str(values[role + 'Url']).strip().rstrip('/')
            remove = fields.get(role + 'Clear') or url != previous[role + 'Url']
            values[role + 'KeySet'] = previous[role + 'KeySet'] and not remove
            if key or (remove and previous[role + 'KeySet']):
                updates[role] = {'url': url, 'value': key}
                values[role + 'KeySet'] = bool(key)
        try:
            config = normalize(values)
            if config['enabled'] and any(config[r + 'Source'] == 'provider' and not self._available(config, r)
                                         for r in ('chat', 'embed')):
                raise ValueError('已选模型不可用，请重新选择供应商和模型 ID')
            if updates:
                original = self.vault.get('api', {})
                updated = {**original, **updates}
                if updated != original:
                    self.vault.set('api', updated)
            self.b.store.data['quoteMem'] = config
            try:
                self.b.store.save()
            except Exception:
                self.b.store.data['quoteMem'] = previous
                if updates and updated != original:
                    self.vault.set('api', original)
                raise
        except Exception as exc:
            # Native credential backends can raise platform-specific exceptions.
            self.b.toast.emit(str(exc) if type(exc) is ValueError else '无法保存长期记忆配置，请检查凭据存储')
            return False
        self._settings = config
        self._error = ''
        if updates or self._status == 'failed':
            self._target = None
        self.refresh()
        return True

    @Slot()
    def openConsole(self):
        client = self._client
        if not client:
            return
        # A verified update may be waiting for the old service's last user.
        python = self._target[1][SERVICE]['engine']
        # The bundled CLI verifies the listener before minting a one-time code.
        # Do not put the service token in URLs, process arguments or logs.
        with self._console_lock:
            was_empty = self._console_jobs == 0
            self._console_jobs += 1
        if was_empty:
            self.changed.emit()

        def issue():
            link = ''
            try:
                try:
                    proc = run_managed([python, '-I', '-B', '-X', 'utf8', '-m', 'quotemem', 'open',
                                        '--no-window', '--url', client['url'], '--data-dir', client['data']],
                                       env=child_environment(), capture_output=True, timeout=25, check=True,
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                    value = proc.stdout.decode().strip()
                    if re.fullmatch(re.escape(client['url']) + r'/console/#code=[0-9a-f]{64}', value):
                        link = value
                except (OSError, ValueError, subprocess.SubprocessError):
                    pass
                self._console.emit(client, link)
            finally:
                # This is deliberately in the worker's finally path.  The
                # service may already have stopped, but the console request is
                # still an active operation until this thread exits.
                with self._console_lock:
                    self._console_jobs -= 1
                    became_empty = self._console_jobs == 0
                if became_empty:
                    self.changed.emit()
        try:
            thread = threading.Thread(target=issue, daemon=True, name='QuoteMemConsole')
            thread.start()
        except Exception:
            with self._console_lock:
                self._console_jobs -= 1
                became_empty = self._console_jobs == 0
            if became_empty:
                self.changed.emit()
            raise

    @Slot(object, str)
    def _show_console(self, client, link):
        if self._client == client and (not link or not QDesktopServices.openUrl(QUrl(link))):
            self.b.toast.emit('无法打开 QuoteMem 管理页，请检查服务状态')

    @Slot()
    def restart(self):
        self._target = None
        self.refresh()

    @Slot()
    def refresh(self):
        self._switch_timer.stop()
        if getattr(self.b, '_closing', False):
            return
        self._default = default_embedding(self.b.store.data)
        config = dict(self._settings)
        paths = self._paths()
        if config['embedSource'] != 'umeko':
            paths = {SERVICE: paths[SERVICE]}
        data = self.b.store.data
        if config['embedSource'] == 'default':
            config['selection'] = self._default
        elif config['embedSource'] == 'provider':
            config['selection'] = embedding_selection(data, dict(providerId=config['embedProviderId'],
                model=config['embedModelId'], dimensions=config['dimensions']), fixed=True)
        unavailable = ((config['chatSource'] == 'provider' and not self._available(config, 'chat'))
                       or (config['embedSource'] == 'provider' and not config['selection']))
        target = (config, paths, unavailable)
        if self._target == target:
            self.changed.emit()
            return
        # A versioned service install does not replace files of the running process.
        # Keep its URL, token and hooks alive for existing turns. Explicit config
        # changes (including disabling memory) still take effect immediately.
        if (self._target and paths[SERVICE] and self.occupies(SERVICE)
                and self._target == (config, {**paths, SERVICE: self._target[1][SERVICE]}, unavailable)):
            pool = self.b._pool
            if any(pool.protected(record) for record in pool.records.values()):
                self._switch_timer.start(3000)
                self.changed.emit()
                return
        self._client = {}
        self.clear_injections()
        if self._stop:
            self._stop.set()
        if self._thread and self._thread.is_alive():
            self._target = None
            self._status = 'stopping'
            self.changed.emit()
            return
        self._target = target
        if not config['enabled']:
            self._status = 'off'
        elif unavailable:
            self._status = 'unavailable'
            self._error = ''
        elif config['embedSource'] == 'default' and self._default.get('dimensions') not in (1024, 2048):
            self._status = 'embedding'
            self._error = ''
        elif not all(paths.values()):
            self._status = 'missing'
        else:
            self._status = 'starting'
            self._error = ''
            self._stop = stop = threading.Event()
            self._uses_engine = ENGINE in paths
            self._thread = threading.Thread(target=self._run, args=(config, paths, stop),
                                            name='QuoteMem', daemon=True)
            self._thread.start()
        self.changed.emit()

    def _run(self, config, paths, stop):
        error = ''
        try:
            keys = self.vault.get('api', {}) if any(config[r + 'Source'] == 'custom' and
                    config[r + 'KeySet'] for r in ('chat', 'embed')) else {}
            supervise(self.b.gateway, self.root, config, keys, paths, stop,
                      lambda client: self._progress.emit(stop, 'ready', client))
        except ValueError as exc:
            error = str(exc)
        except Exception:
            error = '无法启动长期记忆，请检查本地能力、凭据存储和数据目录'
        finally:
            self._progress.emit(stop, 'finished', error)

    @Slot(object, str, object)
    def _update(self, stop, event, result):
        if stop is not self._stop or self.b._closing:
            return
        if event == 'finished':
            self._thread = self._stop = None
            self._client = {}
            if stop.is_set():
                self._target = None
                self.refresh()
                return
            # Cancel any pending cleanup or retry if a ready service exited.
            stop.set()
            self._status = 'failed'
            self._error = result
        elif not stop.is_set():
            self._status = 'ready'
            self._client = result
            self.b.localCapabilities.quote_mem_ready(self._target[1][SERVICE], stop)
        self.changed.emit()

    def close(self):
        self._switch_timer.stop()
        self._client = {}
        if self._stop:
            self._stop.set()
        if self._thread:
            self._thread.join(timeout=6)
