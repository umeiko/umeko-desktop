"""Session Widgets and application services, isolated workers and one QML slot."""
from __future__ import annotations
from .text_limits import clip_text
from .workbench import allowed_widget
import copy, hashlib, json, math, os, re, shutil, sys, threading, time, uuid, zipfile
from pathlib import Path
from shiboken6 import isValid
from .git_install import cleanup as cleanup_git_tree, _is_link_or_junction
from PySide6.QtCore import QObject, Property, Signal, Slot, QProcess, QProcessEnvironment, QTimer, QUrl, Qt
from PySide6.QtQml import QQmlComponent, qmlEngine
from .builtin_widgets import WITHHELD_BUILTIN_WIDGETS
from .widget_hot_reload import WidgetHotReloadWatcher, WidgetWebServer

LIMIT=2*1024*1024
IDLE_MS = 60_000
MAX_PENDING_CALLS = 8


def _startup_slot(request):
    operation = request.get('operation')
    if operation in ('call', 'agentCall'):
        return 'rpc'
    if operation == 'session':
        return 'session'
    if operation == 'event' and request['arguments'].get('name') == 'page.visibility':
        return 'visibility'
    return 'other'

def read(path, default=None):
    try:
        if Path(path).stat().st_size>1024*1024:return default
        return json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError,ValueError):return default

class DesktopPlugins(QObject):
    changed=Signal()
    sessionChanged=Signal()
    pageChanged=Signal()
    reviewCardsChanged=Signal()
    scheduledSessionsChanged=Signal()
    requested=Signal()
    importRequested=Signal()
    gitImportRequested=Signal()
    dismissed=Signal()
    inputRequested=Signal()
    hotReloaded=Signal(str,str,bool,str)
    response=Signal(str,"QVariantMap")
    managed=Signal(str,"QVariantMap")
    gitPluginPreview=Signal("QVariantMap")
    gitPreviewChanged=Signal()
    gitPluginFinished=Signal(str,bool,str)
    gitProgressChanged=Signal()
    event=Signal(str,"QVariantMap")
    hostResponse=Signal(str,str,"QVariantMap")
    serverNoticesChanged=Signal()
    def __init__(self, backend):
        super().__init__(backend)
        self.b=backend;self.root=backend.store.directory/'desktop-plugins';self.registry=self.root/'settings.json'
        self._icons=read(backend.root/'plugin-runtime/umeko_plugin_sdk/icons.json',[]) or []
        self.settings=read(self.registry,{}) or {};self.entries={}
        self._builtin_ids=set(WITHHELD_BUILTIN_WIDGETS)
        builtin_entries={}
        for folder in (backend.root/'umeko-plugins').glob('*'):
            if folder.name in WITHHELD_BUILTIN_WIDGETS:continue
            m=read(folder/'manifest.json',{}) or {}
            if m.get('kind')=='umeko-plugin' and m.get('apiVersion')==1 and m.get('id')==folder.name:
                self._builtin_ids.add(folder.name)
                builtin_entries[folder.name]={**m,'builtin':True}
        for identifier,record in self.settings.get('installed',{}).items():
            if identifier in self._builtin_ids:continue
            if re.fullmatch('[a-z0-9][a-z0-9-]{0,63}',identifier) and re.fullmatch(r'\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?(?:\+[A-Za-z0-9.-]+)?',record.get('version','')):
                self.entries[identifier]={**record,'builtin':False}
        self.entries.update(builtin_entries)
        self._qml_engine=None
        self._ui_revisions={}
        self._reload_states={}
        self._web_server=None
        self._hot_watcher=WidgetHotReloadWatcher(self)
        self._hot_watcher.reloadTriggered.connect(self._on_hot_reload_detected)
        self._hot_watcher.circuitTripped.connect(self._on_hot_reload_circuit_tripped)
        self._review_loops={};self._review_requests={}
        self._review_cards = {}
        self._scheduled_sessions = set()
        self._scheduled_session_details = {}
        self._cards_request = ''
        self._cards_refresh = QTimer(self)
        self._cards_refresh.setSingleShot(True)
        self._cards_refresh.timeout.connect(self._load_review_cards)
        self.response.connect(self.review_response)
        self._retiring_workers = set()
        self._management = {}
        self.workers={};self._failed_services=set();self.application_token='application:'+uuid.uuid4().hex;self._page='';self._selection='';self._error='';self._session={};self.storage_key='';self._busy=False;self._status='';self.closed=False
        self.refresh=QTimer(self);self.refresh.setSingleShot(True);self.refresh.setInterval(200);self.refresh.timeout.connect(self.synchronize)
        backend.viewChanged.connect(self.synchronize)
        backend.chatChanged.connect(lambda: self.refresh.start() if not self.refresh.isActive() else None)
        database = getattr(backend, 'database', None)
        if database is not None:
            database.installedChanged.connect(self.changed.emit)
        from .widget_channel import WidgetChannel
        self.bridge=WidgetChannel(self)
        self._host = None
        tasks = getattr(backend, '_task_records', None)
        if tasks is not None:
            tasks.changed.connect(self._task_records_changed)
        from .desktop_reminders import DesktopReminders
        self.reminders = DesktopReminders(self)
        from .desktop_pet import DesktopPet
        self._pet=DesktopPet(self)
        self._pet_imports={}
        self._git_staging_root=self.root/'git-staging'
        self._git_jobs={}
        self._git_previews={}
        self._git_preview={}
        self._git_progress_token=''
        self._git_progress_percent=-1
        self._git_progress_text=''
        self._git_progress_lock=threading.Lock()
        self._git_progress_pending={}
        self._git_progress_queued=set()
        scheduler = getattr(backend, '_startup_scheduler', None)
        # Standalone hosts without startup phases expect synchronous registration
        # of all application services, including ownership of the scheduler lock.
        self._on_demand = scheduler is not None
        self._defer_subprocess_autostart = scheduler is not None
        if scheduler is not None:
            scheduler.schedule(2, 'desktop_plugins_git_cleanup', self._cleanup_git_staging)
        else:
            self._cleanup_git_staging()
        # A tiny import may complete before begin_import returns its token.
        # Deliver after call_for has registered that token's pending request.
        self._pet.imported.connect(self.pet_imported, Qt.QueuedConnection)
        from .global_agents import GlobalAgents
        self.global_agents=GlobalAgents(self)
        from .widget_tools import WidgetTools
        self.widget_tools=WidgetTools(self)
        self.response.connect(self.widget_tools.complete)
        from .pet_assistant import PetAssistant
        self._pet.assistant = PetAssistant(self._pet)
        for identifier, enabled_watch in list(self.settings.get('hotReload', {}).items()):
            if enabled_watch and identifier in self.entries and not self.is_builtin(identifier):
                self._hot_watcher.watch(identifier, self.path(identifier), self.entries[identifier])
        self.synchronize()
        if scheduler is not None:
            scheduler.schedule(1, 'desktop_plugin_workers', self._start_deferred_workers)

    @property
    def _host_services(self):
        # Observation only applies to ready workers. Initialization requests
        # capabilities before a worker can become ready.
        if self._host is None:
            from .widget_host import WidgetHost
            self._host = WidgetHost(self)
        return self._host

    def _autostart(self, identifier):
        if self._on_demand and identifier in ('terminal', 'change-review') and self.is_builtin(identifier):
            return
        self.start(identifier)

    @Slot()
    def prepareSessionMenu(self):
        # Give the popup a frame before each spawn. Page and RPC entry points
        # still start their worker immediately if a click wins the race.
        if self._on_demand and not self.closed:
            QTimer.singleShot(16, self, lambda: self._warm_menu_worker('terminal'))

    def _warm_menu_worker(self, identifier):
        if self.closed:
            return
        if (identifier in self.entries and self.is_builtin(identifier)
                and self.enabled(identifier) and self.session_enabled(identifier)
                and allowed_widget(self.b._view, identifier)):
            self.start(identifier)
            worker = self.workers.get(identifier)
            if worker and worker['ready']:
                self._touch_idle(identifier, worker)
        if identifier == 'terminal':
            QTimer.singleShot(16, self, lambda: self._warm_menu_worker('change-review'))

    def _start_deferred_workers(self):
        if self.closed:
            return
        self._defer_subprocess_autostart = False
        for identifier, e in self.entries.items():
            if self.enabled(identifier) and (self.application(identifier) or not e.get('page') and self.session_enabled(identifier)):
                self._autostart(identifier)

    def is_builtin(self, identifier):
        return identifier in getattr(self, '_builtin_ids', ()) or bool(self.entries.get(identifier, {}).get('builtin'))

    def _page_type(self, identifier):
        entry = self.entries.get(identifier, {})
        if not entry or self.is_builtin(identifier):
            return 'qml'
        page = str(entry.get('page') or '').lower()
        return 'html' if page.endswith(('.html', '.htm')) else 'qml'

    def _reload_state(self, identifier):
        states = getattr(self, '_reload_states', None)
        if states is None:
            states = {}
            self._reload_states = states
        return states.setdefault(identifier, {
            'lastReloadAt': 0.0, 'lastReloadKind': '', 'reloadCount': 0,
            'manifestError': '', 'workerError': '', 'uiError': '',
        })

    def _reload_error(self, identifier):
        state = getattr(self, '_reload_states', {}).get(identifier)
        if not state:
            return ''
        for key in ('manifestError', 'workerError', 'uiError'):
            if state.get(key):
                return state[key]
        return ''

    def hot_reload_enabled(self, identifier):
        if identifier not in self.entries or self.is_builtin(identifier):
            return False
        return bool(self.settings.get('hotReload', {}).get(identifier, False))

    def reload_status(self, identifier):
        if identifier not in self.entries:
            raise ValueError('Widget ID 不存在')
        entry = self.entries[identifier]
        builtin = self.is_builtin(identifier)
        state = self._reload_states.get(identifier, {})
        worker = self.workers.get(identifier, {})
        return {
            'id': identifier,
            'name': entry.get('name', identifier),
            'version': entry.get('version', ''),
            'builtin': builtin,
            'editable': not builtin,
            'lifecycle': entry.get('lifecycle', 'session'),
            'pageType': self._page_type(identifier),
            'enabled': self.enabled(identifier),
            'sessionEnabled': self.session_enabled(identifier),
            'open': self._page == identifier,
            'running': bool(worker.get('ready')),
            'starting': identifier in self.workers and not worker.get('ready'),
            'hotReload': self.hot_reload_enabled(identifier),
            'uiRevision': self._ui_revisions.get(identifier, 0),
            'reloadCount': int(state.get('reloadCount', 0)),
            'lastReloadAt': float(state.get('lastReloadAt', 0.0)),
            'lastReloadKind': str(state.get('lastReloadKind', '')),
            'error': self._reload_error(identifier) or (self._error if self._page == identifier else ''),
            'manifestError': str(state.get('manifestError', '')),
            'workerError': str(state.get('workerError', '')),
            'uiError': str(state.get('uiError', '')),
            'packageDir': '' if builtin else str(self.path(identifier)),
        }

    def attach_qml_engine(self, engine):
        self._qml_engine = engine

    def _resolve_qml_engine(self, anchor=None):
        if anchor is not None and isValid(anchor):
            engine = qmlEngine(anchor)
            if engine is not None and isValid(engine):
                return engine
        if self._qml_engine is not None and isValid(self._qml_engine):
            return self._qml_engine
        engine = qmlEngine(self)
        return engine if engine is not None and isValid(engine) else None

    @Slot(QObject)
    def clearQmlCache(self, anchor=None):
        engine = self._resolve_qml_engine(anchor)
        if engine is not None and isValid(engine):
            engine.collectGarbage()
            engine.trimComponentCache()

    @Slot(QObject, str, str, result=str)
    def checkQmlPage(self, anchor, identifier, url):
        if not identifier or identifier not in self.entries or self.is_builtin(identifier) or not url:
            return ''
        engine = self._resolve_qml_engine(anchor)
        if engine is None:
            return ''
        comp = QQmlComponent(engine, QUrl(url))
        error = clip_text(comp.errorString().strip(), 1000) if comp.isError() else ''
        comp.deleteLater()
        state = self._reload_state(identifier)
        if state.get('uiError', '') != error:
            state['uiError'] = error
            self.changed.emit()
        return error

    @Slot(str, str)
    def reportUiError(self, identifier, error):
        if not identifier or identifier not in self.entries or self.is_builtin(identifier):
            return
        text = clip_text(str(error or '').strip(), 1000)
        state = self._reload_state(identifier)
        if state.get('uiError', '') != text:
            state['uiError'] = text
            self.changed.emit()

    @Slot(str, str, result=str)
    def assetUrl(self, identifier, relative_path):
        if identifier not in self.entries or not isinstance(relative_path, str) or not relative_path:
            return ''
        sdk = str(self.b.root / 'plugin-runtime')
        if sdk not in sys.path:
            sys.path.insert(0, sdk)
        from umeko_plugin_sdk.packages import relative as safe_relative
        try:
            rel = safe_relative(relative_path)
            root = self.path(identifier).resolve()
            target = (root / rel).resolve()
            if _is_link_or_junction(root / rel) or not target.is_relative_to(root) or not target.is_file():
                return ''
        except Exception:
            return ''
        url = QUrl.fromLocalFile(str(target)).toString()
        rev = self._ui_revisions.get(identifier, 0)
        return f'{url}?rev={rev}' if rev else url

    def _web_url_for(self, identifier):
        if not identifier or identifier not in self.entries or self.is_builtin(identifier):
            return ''
        if self._page_type(identifier) != 'html':
            return ''
        entry = self.entries[identifier]
        if self._web_server is None:
            self._web_server = WidgetWebServer(self)
        return self._web_server.open(identifier, self.path(identifier), entry['page'])

    @Slot(str, bool, result=bool)
    def setHotReload(self, identifier, enabled):
        if identifier not in self.entries:
            self._status = 'Widget ID 不存在'
            self.changed.emit()
            return False
        if self.is_builtin(identifier):
            self._status = '内置官方插件不可修改或开启热重载'
            self.changed.emit()
            return False
        value = bool(enabled)
        old = copy.deepcopy(self.settings)
        self.settings.setdefault('hotReload', {})[identifier] = value
        if not self.save():
            self.settings = old
            return False
        if value:
            self._hot_watcher.watch(identifier, self.path(identifier), self.entries[identifier])
        else:
            self._hot_watcher.unwatch(identifier)
        self._status = '已开启热重载监听' if value else '已关闭热重载监听'
        self.changed.emit()
        if self._page == identifier:
            self.pageChanged.emit()
        return True

    def _on_hot_reload_detected(self, identifier, kind, changed_paths):
        if self.closed or identifier not in self.entries or self.is_builtin(identifier):
            return
        if not self.hot_reload_enabled(identifier):
            return
        self.reload_widget(identifier, mode=kind, changed_paths=changed_paths)

    def _on_hot_reload_circuit_tripped(self, identifier, message):
        if self.closed or identifier not in self.entries or self.is_builtin(identifier):
            return
        self.settings.setdefault('hotReload', {})[identifier] = False
        self.save()
        state = self._reload_state(identifier)
        state['uiError'] = message
        state['lastReloadAt'] = time.time()
        state['lastReloadKind'] = 'ui'
        self._status = self.entries[identifier]['name'] + '：' + message
        if self._page == identifier:
            self._error = message
            self.pageChanged.emit()
        self.changed.emit()
        self.hotReloaded.emit(identifier, 'ui', False, message)

    @Slot(str, result=bool)
    def reloadWidget(self, identifier):
        return bool(self.reload_widget(identifier, mode='full').get('ok'))

    @Slot(str, str, result=bool)
    def reloadWidgetMode(self, identifier, mode='auto'):
        return bool(self.reload_widget(identifier, mode=mode).get('ok'))

    def _windows_sandbox_enabled(self):
        sandbox = getattr(self.b, 'windowsSandbox', None)
        return bool(sandbox is not None and sandbox.state.get('enabled'))

    @staticmethod
    def _resolve_output_path(path: Path) -> Path:
        """Resolve a possibly non-existent destination path fail-closed."""
        if os.path.lexists(path):
            if _is_link_or_junction(path):
                raise ValueError('导出目标路径不能是符号链接或目录联接')
            return path.resolve(strict=True)
        missing = []
        cursor = path
        while not os.path.lexists(cursor):
            missing.append(cursor.name)
            parent = cursor.parent
            if parent == cursor:
                raise ValueError('导出路径无效')
            cursor = parent
        for ancestor in (cursor, *cursor.parents):
            if os.path.lexists(ancestor) and _is_link_or_junction(ancestor):
                raise ValueError('导出目标路径的上级目录不能包含符号链接或目录联接')
        resolved = cursor.resolve(strict=True)
        for segment in reversed(missing):
            resolved = resolved / segment
        return resolved

    @staticmethod
    def _peek_archive_id(archive_path: str) -> str:
        """Inertly read a ZIP's manifest ID without extracting or running code."""
        try:
            with zipfile.ZipFile(archive_path) as stream:
                infos = stream.infolist()
                if len(infos) > 2048:
                    return ''
                candidates = []
                for info in infos:
                    if info.is_dir():
                        continue
                    norm = info.orig_filename.replace('\\', '/').strip('/')
                    parts = [p for p in norm.split('/') if p and p != '.']
                    if parts and parts[-1] == 'manifest.json' and len(parts) <= 2:
                        candidates.append(info)
                if len(candidates) != 1 or candidates[0].file_size > 65536:
                    return ''
                with stream.open(candidates[0]) as fh:
                    raw = fh.read(65537)
                if len(raw) > 65536:
                    return ''
                manifest = json.loads(raw.decode('utf-8-sig'))
                identifier = manifest.get('id', '') if isinstance(manifest, dict) else ''
                if isinstance(identifier, str) and re.fullmatch('[a-z0-9][a-z0-9-]{0,63}', identifier):
                    return identifier
        except (OSError, ValueError, zipfile.BadZipFile):
            return ''
        return ''

    def reload_widget(self, identifier, *, mode='auto', changed_paths=None):
        if identifier not in self.entries:
            return {'ok': False, 'error': 'Widget ID 不存在'}
        if self.is_builtin(identifier):
            self._status = '内置官方插件不可热重载'
            self.changed.emit()
            return {'ok': False, 'error': '内置官方插件不可热重载'}
        if mode not in ('auto', 'ui', 'full'):
            return {'ok': False, 'error': 'mode 必须为 auto、ui 或 full'}
        state = self._reload_state(identifier)
        if mode == 'ui':
            self._ui_revisions[identifier] = self._ui_revisions.get(identifier, 0) + 1
            state['uiError'] = ''
            state['lastReloadAt'] = time.time()
            state['lastReloadKind'] = 'ui'
            state['reloadCount'] = int(state.get('reloadCount', 0)) + 1
            if self._page == identifier and not state.get('manifestError') and not state.get('workerError'):
                self._error = ''
            self._status = self.entries[identifier]['name'] + '：界面已热重载'
            if self._page == identifier:
                self.pageChanged.emit()
            self.changed.emit()
            self.hotReloaded.emit(identifier, 'ui', True, '')
            return {
                'ok': True, 'id': identifier, 'mode': 'ui',
                'uiRevision': self._ui_revisions[identifier],
                'enabled': self.enabled(identifier),
                'sessionEnabled': self.session_enabled(identifier),
                'changedPaths': list(changed_paths or ()),
            }

        sdk = str(self.b.root / 'plugin-runtime')
        if sdk not in sys.path:
            sys.path.insert(0, sdk)
        from umeko_plugin_sdk.packages import validate as validate_package, validate_config
        folder = self.path(identifier)
        try:
            manifest, defaults, schema = validate_package(folder, ignore_junk=True)
            if manifest['id'] != identifier or manifest['id'] in self._builtin_ids:
                raise ValueError('热重载时不能更改插件 ID 或覆盖内置插件')
            if manifest['version'] != self.entries[identifier].get('version'):
                raise ValueError('热重载时不能修改版本号，请通过重新导入更新版本')
            saved_configs = self.settings.get('config', {})
            if identifier in saved_configs:
                validate_config(saved_configs[identifier], schema)
        except Exception as error:
            message = clip_text(str(error), 1000)
            state['manifestError'] = message
            state['lastReloadAt'] = time.time()
            state['lastReloadKind'] = 'full'
            if self._page == identifier:
                if self._web_server is not None:
                    self._web_server.revoke()
                self._error = message
                self.pageChanged.emit()
            self._status = self.entries[identifier]['name'] + '：' + message
            self.changed.emit()
            self.hotReloaded.emit(identifier, 'full', False, message)
            return {
                'ok': False, 'id': identifier, 'mode': 'full',
                'error': message,
                'enabled': self.enabled(identifier),
                'sessionEnabled': self.session_enabled(identifier),
            }

        was_enabled = self.enabled(identifier)
        was_session_enabled = self.session_enabled(identifier)
        was_application = self.application(identifier)
        old_perms = set(self.entries[identifier].get('permissions', ()))
        was_open = self._page == identifier
        old_tools = self.has_session_tools(identifier)
        old_global = self.has_global_tools(identifier)

        new_lifecycle = manifest.get('lifecycle', 'session')
        new_perms = set(manifest.get('permissions', ()))
        escalated_lifecycle = (not was_application) and (new_lifecycle == 'application')
        escalated_perms = bool(new_perms - old_perms)
        sandbox_blocked = self._windows_sandbox_enabled() and ('process.execute' in new_perms)
        app_cap_exceeded = (
            was_enabled and new_lifecycle == 'application'
            and sum(self.application(k) and self.enabled(k) for k in self.entries if k != identifier) >= 8
        )
        must_disable = escalated_lifecycle or escalated_perms or sandbox_blocked or app_cap_exceeded

        if was_open and (not manifest.get('page') or must_disable):
            self.closePage()
            was_open = False

        old_process = self.workers.get(identifier, {}).get('process')
        self.stop(identifier)
        if old_process is not None:
            self._reap_worker(old_process, 500)

        self.entries[identifier] = {**manifest, 'builtin': False}
        self.settings.setdefault('config', {}).setdefault(identifier, defaults)
        if must_disable:
            self.settings.setdefault('enabled', {})[identifier] = False
        self.save()
        self._failed_services.discard(identifier)
        state['manifestError'] = ''
        state['workerError'] = ''
        state['uiError'] = ''
        state['lastReloadAt'] = time.time()
        state['lastReloadKind'] = 'full'
        state['reloadCount'] = int(state.get('reloadCount', 0)) + 1
        if was_open:
            self._error = ''
        if self._web_server is not None and (self._page != identifier or self._page_type(identifier) != 'html'):
            self._web_server.revoke()
        self._ui_revisions[identifier] = self._ui_revisions.get(identifier, 0) + 1
        self._hot_watcher.refresh_baseline(identifier, folder, self.entries[identifier])
        effective_enabled = False if must_disable else was_enabled
        should_start = effective_enabled and (
            was_open
            or self.application(identifier)
            or (was_session_enabled and not manifest.get('page'))
        )
        if should_start:
            self.start(identifier)
            if was_open:
                self.send(identifier, {'id': uuid.uuid4().hex, 'operation': 'event',
                                       'arguments': {'name': 'page.visibility', 'data': {'visible': True}}})
        self._refresh_trusted_widget(identifier)
        if old_tools or self.has_session_tools(identifier):
            self.widget_tools.session_tools_changed(include_global=old_global or self.has_global_tools(identifier))
        if sandbox_blocked:
            self._status = self.entries[identifier]['name'] + '：沙箱模式下含进程执行权限的插件已停用'
        elif escalated_lifecycle or escalated_perms:
            self._status = self.entries[identifier]['name'] + '：权限或生命周期已提升，已暂停启用，请重新确认'
        elif app_cap_exceeded:
            self._status = self.entries[identifier]['name'] + '：应用级后台服务最多同时启用 8 个，已暂停启用'
        else:
            self._status = self.entries[identifier]['name'] + '：已热重载'
        if was_open:
            self.pageChanged.emit()
        self.changed.emit()
        self.hotReloaded.emit(identifier, 'full', True, '')
        return {
            'ok': True, 'id': identifier, 'mode': 'full',
            'version': manifest['version'],
            'uiRevision': self._ui_revisions[identifier],
            'enabled': self.enabled(identifier),
            'sessionEnabled': self.session_enabled(identifier),
            'changedPaths': list(changed_paths or ()),
        }

    def export_package(self, identifier, destination_zip, *, overwrite=True):
        if identifier not in self.entries:
            raise ValueError('Widget ID 不存在')
        if self.is_builtin(identifier):
            raise ValueError('不能导出内置官方插件')
        raw_dest = str(destination_zip)
        if raw_dest.startswith('\\\\') or raw_dest.startswith('//'):
            raise ValueError('导出路径不支持网络共享路径（UNC）')
        dest = Path(destination_zip)
        if dest.drive.startswith('\\\\') or dest.drive.startswith('//'):
            raise ValueError('导出路径不支持网络共享路径（UNC）')
        if not dest.is_absolute():
            raise ValueError('导出路径必须是绝对路径')
        if dest.suffix.lower() != '.zip':
            raise ValueError('导出目标路径必须以 .zip 结尾')
        try:
            resolved_dest = self._resolve_output_path(dest)
            protected_roots = (self.b.root.resolve(strict=True), self.b.store.directory.resolve())
        except OSError as error:
            raise ValueError('无法校验导出路径安全性') from error
        for protected in protected_roots:
            if resolved_dest == protected or resolved_dest.is_relative_to(protected):
                raise ValueError('不能将插件导出到应用安装目录或配置目录内部')
        sdk = str(self.b.root / 'plugin-runtime')
        if sdk not in sys.path:
            sys.path.insert(0, sdk)
        from umeko_plugin_sdk.packages import export_package as pack_zip
        return pack_zip(self.path(identifier), dest, overwrite=overwrite)

    @Slot(str, str, result=bool)
    def exportPlugin(self, identifier, url):
        local = QUrl(url).toLocalFile() if isinstance(url, str) and url.startswith('file:') else str(url or '')
        if not local:
            self._status = '请选择导出 ZIP 的保存位置'
            self.changed.emit()
            return False
        if not local.lower().endswith('.zip'):
            local += '.zip'
        try:
            self.export_package(identifier, local)
        except Exception as error:
            self._status = clip_text(str(error), 1000)
            self.changed.emit()
            self.b.toast.emit(self._status)
            return False
        self._status = '插件已导出为 ZIP'
        self.changed.emit()
        self.b.toast.emit(self._status)
        return True
    @Property(QObject, notify=pageChanged)
    def agentConversation(self):
        return self.global_agents.presentation if self._page == 'global-agents' else None

    @Slot(str, result=bool)
    def isGlobalAgentRequest(self, request_id):
        # Replies carry only a request ID. Use the original route, even
        # when another sender's message arrived more recently.
        row = self.global_agents.requests.get(request_id, {})
        return any(str(row.get(key, '')).startswith('agent:') for key in ('source', 'target'))

    @Slot(str, result=QObject)
    def selectConversation(self, identifier):
        if self._page != 'global-agents' or not self.enabled('global-agents'):
            return None
        try:
            return self.global_agents.select_conversation(identifier)
        except (ValueError, OSError) as error:
            self.b.toast.emit(str(error))
            return None

    @Slot(result=bool)
    def openPetAssistantSettings(self):
        assistant = self._pet.assistant.status()
        if not assistant['bound'] or not self.openPage('global-agents'):
            return False
        self._selection = assistant['id']
        self.pageChanged.emit()
        return True

    @Slot(result=str)
    def takePetAssistantSettings(self):
        if self._page != 'global-agents':
            return ''
        identifier, self._selection = self._selection, ''
        if identifier:
            self.pageChanged.emit()
        return identifier

    @Slot(str, result='QVariantList')
    def groupChatAttachments(self, raw):
        if (self._page != 'global-agents' or not self.enabled('global-agents')
                or not self.entries.get('global-agents', {}).get('builtin')):
            return []
        group = self.global_agents.group_chat
        try:
            return group.stage_files(json.loads(raw)) if raw else group.paste_files()
        except (OSError, ValueError):
            return []

    @Slot(str, result='QVariantList')
    def globalAgentAttachments(self, raw):
        if (self._page != 'global-agents' or not self.enabled('global-agents')
                or not self.entries.get('global-agents', {}).get('builtin')):
            return []
        try:
            return self.global_agents.stage_attachments(json.loads(raw))
        except (TypeError, ValueError, OSError) as error:
            self.b.toast.emit(str(error))
            return []

    @Slot(str, result='QVariantMap')
    def globalAgentDraft(self, identifier):
        if (not self.enabled('global-agents') or not isinstance(identifier, str)
                or not identifier or identifier not in self.global_agents.agents):
            return {}
        try:
            return self.global_agents.draft_snapshot(identifier)
        except (TypeError, ValueError, OSError):
            return {}

    @Slot(str, str, result=bool)
    def saveGlobalAgentDraft(self, identifier, raw):
        if (not self.enabled('global-agents') or not isinstance(identifier, str)
                or not identifier or identifier not in self.global_agents.agents):
            return False
        try:
            payload = json.loads(raw) if isinstance(raw, str) else {}
            return bool(self.global_agents.save_draft(identifier, payload))
        except (TypeError, ValueError, OSError):
            return False

    @Slot(result=bool)
    def flushGlobalAgentDrafts(self):
        try:
            return bool(self.global_agents.flush_drafts())
        except (TypeError, ValueError, OSError):
            return False

    def _task_records_changed(self):
        if self._page == 'task-records':
            self.event.emit('tasks.changed', {})

    @Property('QVariantMap', notify=scheduledSessionsChanged)
    def scheduledSessions(self):
        return dict.fromkeys(getattr(self, '_scheduled_sessions', ()), True)

    @Property('QVariantMap', notify=scheduledSessionsChanged)
    def scheduledSessionDetails(self):
        return copy.deepcopy(getattr(self, '_scheduled_session_details', {}))

    def _set_scheduled_sessions(self, sessions, *, clear_details=False):
        current = getattr(self, '_scheduled_sessions', set())
        details = getattr(self, '_scheduled_session_details', {})
        changed = sessions != current
        self._scheduled_sessions = sessions
        if clear_details and details:
            self._scheduled_session_details = {}
            changed = True
        if changed:
            self.scheduledSessionsChanged.emit()

    def _update_scheduled_session_details(self, updated, removed):
        current_details = getattr(self, '_scheduled_session_details', {})
        next_details = dict(current_details)
        for sid in removed:
            if isinstance(sid, str):
                next_details.pop(sid, None)
        for sid, info in updated.items():
            if not isinstance(sid, str) or not sid or not isinstance(info, dict):
                continue
            state = info.get('state')
            if state not in ('active', 'paused'):
                continue
            active_count = info.get('activeCount', 0)
            paused_count = info.get('pausedCount', 0)
            next_at = info.get('nextAt', 0)
            if (type(active_count) is not int or active_count < 0
                    or type(paused_count) is not int or paused_count < 0
                    or type(next_at) not in (int, float) or not math.isfinite(next_at) or next_at < 0):
                continue
            next_details[sid] = {
                'state': state,
                'activeCount': active_count,
                'pausedCount': paused_count,
                'nextAt': int(next_at),
            }
        if next_details != current_details:
            self._scheduled_session_details = next_details
            self.scheduledSessionsChanged.emit()

    @Property('QVariantMap', notify=reviewCardsChanged)
    def reviewCards(self):
        return self._review_cards

    def _set_review_cards(self, cards):
        if cards != self._review_cards:
            self._review_cards = cards
            self.reviewCardsChanged.emit()

    def _load_review_cards(self):
        if not self.closed and self.enabled('change-review') and self._session.get('workspace'):
            if self._on_demand and 'change-review' not in self.workers:
                # Without saved checkpoints there are no historical cards.
                try:
                    with os.scandir(self.worker_state('change-review')) as entries:
                        if not any(entry.name.startswith('checkpoint-') for entry in entries):
                            return
                except FileNotFoundError:
                    return
                except OSError:
                    pass
            self._cards_request = self.call_for('change-review', 'cards', '{}')

    @Slot(str, str)
    def openReview(self, loop, path):
        card = next((row for row in self._review_cards.values() if row['loopId'] == loop), None)
        if not card or not self.openPage('change-review'):
            return
        # The page may still be loading or already displaying another turn.
        self._selection = json.dumps({'loopId': loop, 'checkpointId': card['checkpointId'],
                                      'path': path, 'request': uuid.uuid4().hex})
        self.pageChanged.emit()

    @staticmethod
    def _review_time(record):
        # The final assistant timestamp survives Pi history reloads, grouping
        # of adjacent tool steps, and the transition from draft to session.
        for row in reversed(getattr(record, 'messages', ())):
            if row.get('role') == 'user':
                break
            if row.get('role') == 'assistant' and not row.get('customType') and row.get('timestamp'):
                return row['timestamp']
        return None

    def review_response(self,request,value):
        if request and request == self._cards_request:
            self._cards_request = ''
            if value.get('ok'):
                self._set_review_cards(value['result'])
            return
        target=self._review_requests.pop(request,None)
        if target:self.b._pool.write(target[0],{'type':'loop_review_response','id':target[1]})
    def review_event(self,record,event):
        kind=event.get('type');identifier='change-review'
        if kind=='exit':
            loop=self._review_loops.pop(record.key,None)
            if loop and self.enabled(identifier):
                snap = self.bridge.snapshot(record)
                t_ms = 30000 if snap.get('remoteWorkspace') else 10000
                self.call_for(identifier,'finish',json.dumps({'loopId':loop,'reason':'exited','messageTime':self._review_time(record)}),timeout_ms=t_ms,session=snap)
            return
        if kind!='loop_review':return
        phase=event.get('phase')
        if phase not in ('begin','finish') or not isinstance(event.get('loopId'),str):return
        if phase=='begin':self._review_loops[record.key]=event['loopId']
        else:self._review_loops.pop(record.key,None)
        request=''
        if identifier in self.entries and self.enabled(identifier):
            snap = self.bridge.snapshot(record)
            t_ms = 30000 if snap.get('remoteWorkspace') else 10000
            args = {'loopId': event['loopId'], 'reason': event.get('reason', 'completed'), 'title': event.get('title', '')}
            if phase == 'finish':
                args['messageTime'] = self._review_time(record)
            request = self.call_for(identifier, phase, json.dumps(args), timeout_ms=t_ms, session=snap)
        if request:self._review_requests[request]=(record,event.get('id'))
        else:self.b._pool.write(record,{'type':'loop_review_response','id':event.get('id')})
    def checkpoint_locked(self,workspace):
        return self._host_services.workspace_locked(workspace)
    def path(self, identifier):
        e=self.entries[identifier]
        return self.b.root/'umeko-plugins'/identifier if e.get('builtin') else self.root/'packages'/identifier/e['version']
    def application(self,identifier):return self.entries.get(identifier,{}).get('lifecycle','session')=='application'

    def worker_state(self, identifier):
        scope = 'application' if self.application(identifier) else hashlib.sha256(self.storage_key.encode()).hexdigest()
        return self.root / 'state' / identifier / scope

    @Slot(str, str, result=str)
    def downloadAction(self, action, raw):
        """Handle the active page's local downloads without granting access to other files."""
        identifier = self._page
        if (not identifier or not self.enabled(identifier) or action not in ('preview', 'reveal', 'open')
                or 'process.execute' not in self.entries[identifier].get('permissions', ())):
            return '该插件无法打开下载文件'
        try:
            root = self.worker_state(identifier) / 'downloads'
            path = Path(raw)
            if (not path.is_absolute() or '..' in path.parts or not path.is_relative_to(root)
                    or (os.name == 'nt' and ':' in raw[len(path.drive):])):
                return '仅能访问本插件的下载文件'
            root = root.absolute()
            # Reject redirects through links or junctions, including the downloads directory.
            if root.resolve(strict=True) != root or path.resolve(strict=True) != path or not path.is_file():
                return '下载文件不可用'
        except (OSError, RuntimeError, ValueError):
            return '下载文件已移动或不存在，请重新下载'
        suffix = path.suffix.lower()
        if action == 'preview':
            if suffix in {'.html', '.htm', '.xhtml'}:
                return '网页文件请在文件管理器中查看'
            self.b.widgetDocumentRequested.emit(str(path), path.name, 'file', identifier)
        elif action == 'reveal':
            self.b.openChatboxPath(str(path), True)
        else:
            if suffix not in {'.txt', '.md', '.csv', '.tsv', '.json', '.log', '.pdf', '.rtf',
                              '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx', '.odt', '.ods', '.odp',
                              '.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.avif', '.heic',
                              '.mp3', '.m4a', '.wav', '.mp4', '.mov', '.mkv', '.zip', '.7z', '.rar'}:
                return '请在文件管理器中确认此类型的文件'
            self.b.openChatboxPath(str(path), False)
        return ''
    def _native_page(self, identifier):
        """Return whether a built-in page is hosted directly by QML.

        Native pages have no worker process and are deliberately exempt from
        the per-session worker limit.  Keep this predicate central so adding a
        host-owned page cannot accidentally prefix a ``file://`` URL or start
        a plugin subprocess.
        """
        return (identifier in ('web-browser', 'database')
                and self.entries.get(identifier, {}).get('builtin', False))

    @staticmethod
    def _database_value(database, name, fallback=False):
        """Read either a Qt property or the transitional Python method."""
        value = getattr(database, name, fallback) if database is not None else fallback
        try:
            return value() if callable(value) else value
        except (TypeError, RuntimeError):
            return fallback

    def _database_supported(self):
        check = getattr(getattr(self.b, 'database', None), '_session_supported', None)
        return check(getattr(self.b, '_view', None)) if check else True

    def _database_installed(self):
        return bool(self._database_value(getattr(self.b, 'database', None), 'installed', False))

    def _database_global_enabled(self):
        # This is the Widget's application-level switch.  DatabaseManager's
        # default-for-new-chats preference is intentionally independent.
        return bool(self.settings.get('enabled', {}).get('database', True))

    def _database_session_enabled(self):
        database = getattr(self.b, 'database', None)
        value = getattr(database, 'sessionEnabled', None) if database is not None else None
        if value is None:
            value = getattr(database, 'enabled', False) if database is not None else False
        try:
            return bool(value() if callable(value) else value)
        except (TypeError, RuntimeError):
            return False

    # Compatibility for callers and third-party widgets that used the old
    # browser-specific helper.
    def _native_browser(self, identifier):
        return self._native_page(identifier)
    def enabled(self,identifier):
        if identifier not in self.entries:return False
        if identifier == 'database':
            return self._database_installed() and self._database_global_enabled()
        default = identifier not in ('task-records', 'system-prompt', 'widget-market') and (not self.application(identifier)
            or identifier in ('desktop-pet','global-agents','scheduled-tasks','terminal','change-review') and self.entries[identifier].get('builtin',False))
        return self.settings.get('enabled',{}).get(identifier,default)
    @Property(QObject,constant=True)
    def pet(self):return self._pet
    @Property(QObject,constant=True)
    def hostServices(self):return self._host_services
    @Slot(str,str,result=str)
    def requestHost(self,operation,raw):
        limit = 6 * 1024 * 1024 if self._page == 'pi-manager' and operation == 'pi.mcpCheck' else 16384
        if len(raw.encode("utf-8")) > limit:return ""
        try:args=json.loads(raw)
        except ValueError:return ''
        return self._host_services.request_for(self._page,{'operation':operation,'arguments':args,'session':self._session},page=True)
    def session_enabled(self,identifier):
        view = getattr(self.b, '_view', None)
        if not allowed_widget(view, identifier):
            return False
        if identifier == 'database':
            return self._database_session_enabled()
        if self.application(identifier):return self.enabled(identifier)
        sessions=self.settings.get('sessions',{})
        return identifier in sessions[self.storage_key] if self.storage_key in sessions else (
            bool(getattr(view, 'workbench', None)) or self.entries[identifier].get('builtin',False))
    def session_enabled_for(self, identifier, record):
        if not allowed_widget(record, identifier):
            return False
        if identifier == 'database':
            return self.b.database.enabled_for(record)
        if self.application(identifier):
            return self.enabled(identifier)
        sessions = self.settings.get('sessions', {})
        for key in (record.id, 'draft:' + record.key):
            if key and key in sessions:
                return identifier in sessions[key]
        return bool(getattr(record, 'workbench', None)) or self.entries[identifier].get('builtin', False)

    def skills_enabled(self,record):
        """Resolve the caller's Widget preference, including background chats."""
        identifier='skill-manager'
        if not allowed_widget(record, identifier):return False
        if identifier not in self.entries or not self.enabled(identifier) or record.global_agent:return False
        sessions=self.settings.get('sessions',{})
        for key in (record.id,'draft:'+record.key):
            if key and key in sessions:return identifier in sessions[key]
        return self.entries[identifier].get('builtin',False)
    def prompt_sources(self, record):
        """Cached declarations only; resolve the requesting chat, never the visible page."""
        policy = getattr(record, '_plugin_policy', None)
        restricted = policy is not None and 'umeko_desktop' not in policy.get('allowedTools', ())
        sources = []
        for identifier, entry in sorted(self.entries.items()):
            agent = entry.get('agent', {})
            text = agent.get('prompt', '') if isinstance(agent, dict) else ''
            if not isinstance(text, str) or not text.strip() or len(text.encode('utf-8')) > 8192:
                continue
            if restricted and re.search(r'\b(?:umeko_desktop|widgets\.(?:call|docs|list|result))\b', text):
                continue
            if not self.enabled(identifier):continue
            if not self.session_enabled_for(identifier, record):continue
            if not self.application(identifier) and record.global_agent:continue
            sources.append({'id': identifier, 'name': entry.get('name', identifier), 'text': text})
        return sources

    def system_prompt_enabled(self, record):
        identifier = 'system-prompt'
        if not allowed_widget(record, identifier):return False
        if identifier not in self.entries or not self.enabled(identifier):return False
        sessions = self.settings.get('sessions', {})
        for key in (record.id, 'draft:' + record.key):
            if key and key in sessions:return identifier in sessions[key]
        return self.entries[identifier].get('builtin', False)
    @Property('QVariantList',notify=changed)
    def rows(self):
        # The native page becomes available when both assets are installed.
        entries = ((k, e) for k, e in self.entries.items()
                   if k != 'database' or self._database_installed())
        return sorted([{**e,**self.icon_for(k),'lifecycle':e.get('lifecycle','session'),'enabled':self.enabled(k),'sessionEnabled':self.session_enabled(k),'hasPage':bool(e.get('page')),'running':bool(self.workers.get(k,{}).get('ready')),'starting':k in self.workers and not self.workers[k]['ready'],'hotReload':self.hot_reload_enabled(k),'uiRevision':self._ui_revisions.get(k,0),'reloadError':self._reload_error(k),'pageType':self._page_type(k)} for k,e in entries],key=lambda e:e['name'])
    @Property('QVariantList',constant=True)
    def iconCatalog(self):return self._icons
    def icon_for(self,identifier):
        if identifier == 'side-chat' and self.entries[identifier].get('builtin'):
            return {'iconGlyph': 'side-chat', 'iconSource': ''}
        icon=self.entries[identifier].get('icon','puzzle')
        if isinstance(icon,str):
            return {'iconGlyph':next((row['glyph'] for row in self._icons if row['id']==icon),'puzzle'),'iconSource':''}
        if isinstance(icon,dict) and isinstance(icon.get('path'),str):
            root=self.path(identifier).resolve();path=(root/icon['path']).resolve()
            if path.is_relative_to(root) and path.is_file():
                result = {'iconGlyph': 'puzzle', 'iconSource': QUrl.fromLocalFile(str(path)).toString()}
                if self.entries[identifier].get('builtin'):
                    tint = (path.parent / 'tint' / path.name).resolve()
                    if tint.is_relative_to(root) and tint.is_file():
                        result['tintIconSource'] = QUrl.fromLocalFile(str(tint)).toString()
                return result
        return {'iconGlyph':'puzzle','iconSource':''}
    @Property('QVariantList',notify=changed)
    def sessionPlugins(self):
        side = getattr(self.b, 'sideChat', None)
        rows = [e for e in self.rows if e['id'] != 'database' or (
            allowed_widget(self.b._view, 'database') and self._database_supported())]
        pages = [e for e in rows if e['enabled'] and e['sessionEnabled'] and e['hasPage']
                 and (e['id'] != 'side-chat' or side and side.available(self.b._view))]
        # Database is a built-in native page.  Keep its row visible while the
        # component is installed so its inline session switch remains usable
        # even when the switch itself is off.
        database = next((e for e in rows if e['id'] == 'database' and e['enabled'] and e['hasPage']), None)
        if database and not any(e['id'] == 'database' for e in pages):
            pages.append(database)
        # Keep the messaging connector last in the launcher, independent of locale.
        return sorted(pages, key=lambda e: e['id'] == 'im-bot')
    def recent_key(self):return os.path.normcase(os.path.abspath(self._session.get('workspace') or '.'))
    @Property('QVariantMap',notify=changed)
    def recentPlugin(self):
        available=self.sessionPlugins
        identifier=self.settings.get('recentPages',{}).get(self.recent_key())
        fallback=next((e for e in available if not self.application(e['id'])),available[0] if available else {})
        return next((e for e in available if e['id']==identifier),fallback)
    @Property('QVariantMap',notify=sessionChanged)
    def session(self):
        result=dict(self._session)
        if self._page == 'pi-manager' and self.entries.get(self._page, {}).get('builtin'):
            result['remoteWorkspaceEnabled'] = self.b.store.data['desktop']['remoteWorkspaceEnabled']
        if self._page in ('pi-manager', 'skill-manager') and self.entries.get(self._page, {}).get('builtin'):
            role = getattr(self.b._view, 'cowork', '')
            result['cowork'] = bool(role)
            if role:
                result['coworkRevision'] = self.b.cowork.revision(role)
        if "session.read" not in self.entries.get(self._page,{}).get("permissions",[]):result.pop("messages",None)
        return result
    @Property('QVariantMap',notify=pageChanged)
    def page(self):
        if not self._page or self._page not in self.entries:return {}
        e=self.entries[self._page];worker=self.workers.get(self._page)
        if not e.get('page'):return {}
        if self._native_page(self._page):
            return {'id': self._page, 'title': e['name'], 'builtin': True,
                    **self.icon_for(self._page), 'loading': False, 'error': '',
                    'uiRevision': 0, 'hotReload': False, 'pageType': 'qml'}
        page_type = self._page_type(self._page)
        web_url = self._web_url_for(self._page) if page_type == 'html' else ''
        return {'id':self._page,'title':e['name'],'builtin':e.get('builtin',False),**self.icon_for(self._page),'url':QUrl.fromLocalFile(str(self.path(self._page)/e['page'])).toString(),'selection':self._selection,'config':self.settings.get('config',{}).get(self._page,read(self.path(self._page)/e.get('config','config.json'),{})),'error':self._error or self._reload_error(self._page),'loading':not worker or not worker['ready'],'uiRevision':self._ui_revisions.get(self._page,0),'hotReload':self.hot_reload_enabled(self._page),'pageType':page_type,'webUrl':web_url}
    @Property(bool,notify=changed)
    def busy(self):return self._busy
    @Property(str,notify=changed)
    def status(self):return self._status
    @Property('QVariantMap',notify=gitPreviewChanged)
    def gitPreview(self):return dict(self._git_preview)
    @Property(int,notify=gitProgressChanged)
    def gitProgressPercent(self):return int(self._git_progress_percent)
    @Property(str,notify=gitProgressChanged)
    def gitProgressText(self):return self._git_progress_text
    @Property(str,notify=gitProgressChanged)
    def gitProgressToken(self):return self._git_progress_token
    @Slot(str,result='QVariantMap')
    def details(self,identifier):
        if identifier not in self.entries:return {}
        e=self.entries[identifier];path=self.path(identifier)
        readme = 'README.en.md' if identifier in ('skill-manager', 'im-bot') and e.get('builtin') and getattr(self.b, 'language', 'zh') == 'en' else e.get('readme', 'README.md')
        try:
            with (path/readme).open('r',encoding='utf-8') as f:doc=f.read(65536)
        except OSError:doc=''
        config=self.settings.get('config',{}).get(identifier,read(path/e.get('config','config.json'),{}))
        return {**e,'readmeText':doc,'configText':json.dumps(config,ensure_ascii=False,indent=2),'settingsUrl':QUrl.fromLocalFile(str(path/e['settingsPage'])).toString() if e.get('settingsPage') else '','hotReload':self.hot_reload_enabled(identifier),'uiRevision':self._ui_revisions.get(identifier,0),'reloadError':self._reload_error(identifier),'pageType':self._page_type(identifier),'packageDir':'' if self.is_builtin(identifier) else str(path)}
    @Slot(str,str,str,result=str)
    def settingsCall(self,identifier,method,raw):
        return self.call_for(identifier,method,raw)
    def save(self):
        try:
            self.root.mkdir(parents=True,exist_ok=True)
            data={**self.settings,'installed':{k:e for k,e in self.entries.items() if not e.get('builtin')}}
            temporary=self.registry.with_suffix('.tmp');temporary.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8');temporary.replace(self.registry);return True
        except OSError:self._status='插件设置保存失败';self.changed.emit();return False
    def worker_session(self, identifier, source):
        if not allowed_widget(self.b._view, identifier):
            return {'token': '', 'id': '', 'workspace': '', 'title': '', 'busy': False, 'messages': []}
        if identifier == 'scheduled-tasks' and self.entries[identifier].get('builtin'):
            info = self._host_services.scheduled_service().metadata()
            return {**source, 'timerGlobalTargets':info['global_targets'], 'timerTimeZone':info['time_zone']}
        return source

    def scheduled_targets_changed(self):
        worker = self.workers.get('scheduled-tasks')
        if not worker or not worker.get('ready'):return
        info = self._host_services.scheduled_service().metadata()
        signature = tuple((row['id'], row['name']) for row in info['global_targets'])
        if signature == getattr(self, '_timer_targets_signature', None):return
        self._timer_targets_signature = signature
        self.send('scheduled-tasks', {'id':uuid.uuid4().hex, 'operation':'event',
            'arguments':{'name':'scheduledTasks.targetsChanged', 'data':info}})

    def synchronize(self):
        if self.closed:return
        view=self.b._view
        key=view.id or 'draft:'+view.key
        switched=self._session.get('token')!=view.key or self._session.get('workspace')!=view.workspace
        if switched:
            if self._page!="global-agents" or not allowed_widget(view, self._page): self.closePage()
            for identifier in list(self.workers):
                if not self.application(identifier):self.stop(identifier)
            self.storage_key=key
        elif key!=self.storage_key:
            sessions=self.settings.setdefault('sessions',{})
            if self.storage_key in sessions:sessions[key]=sessions.pop(self.storage_key);self.save()
            self.storage_key=key;switched=True
        messages=[{'role':m.get('role',''),'text':clip_text(m.get('text',''), 2000)} for m in view.messages[-8:]]
        remote_ws = self.b._remote_project_for_workspace(view.workspace) if hasattr(self.b, '_remote_project_for_workspace') else None
        value={'token':view.key,'id':view.id,'workspace':view.workspace,'title':view.title,'busy':view.busy,'messages':messages,
               'leafId':getattr(view,'search_leaf',''), **({'remoteWorkspace':remote_ws} if remote_ws else {})}
        if value==self._session:return
        self._session=value;self.sessionChanged.emit()
        if switched:
            self._cards_request = ''
            self._set_review_cards({})
            if view.id and self.enabled('change-review') and allowed_widget(view, 'change-review'):
                self._cards_refresh.start(60)
            self.changed.emit()
        for identifier in list(self.workers):self.send(identifier,{'id':uuid.uuid4().hex,'operation':'session','arguments':{'session':self.worker_session(identifier,value)}})
        for identifier,e in self.entries.items():
            if self.enabled(identifier) and (self.application(identifier) or not e.get('page') and self.session_enabled(identifier)):
                if self._defer_subprocess_autostart and not (identifier in ('desktop-pet', 'global-agents') and e.get('builtin')):
                    continue
                self._autostart(identifier)
    @Slot(str,bool)
    def setEnabled(self,identifier,value):
        if identifier not in self.entries:return
        if identifier == 'database':
            old = copy.deepcopy(self.settings)
            self.settings.setdefault('enabled', {})['database'] = bool(value)
            if not self.save():
                self.settings = old
                return
            if not value and self._page == 'database':
                self.closePage()
            self.b.database.widget_changed()
            self.changed.emit()
            return
        if value and self.application(identifier) and sum(self.application(k) and self.enabled(k) for k in self.entries if k!=identifier)>=8:
            self.b.toast.emit('应用级后台服务最多同时启用 8 个');return
        was_enabled = self.enabled(identifier)
        old=copy.deepcopy(self.settings);self.settings.setdefault('enabled',{})[identifier]=value
        if not self.save():self.settings=old;return
        if value:self._failed_services.discard(identifier)
        if not value:
            if self._page==identifier:self.closePage()
            self.stop(identifier)
            if identifier == 'task-records':
                self._clear_prepared_tasks(self.b._pool.records.values())
        elif self.session_enabled(identifier) and (self.application(identifier) or not self.entries[identifier].get('page')):
            self._autostart(identifier)
        if identifier == 'change-review' and value:
            self._cards_refresh.start(0)
        if identifier=='skill-manager' and old.get('enabled',{}).get(identifier,True)!=value:self.b._skills_widget_changed()
        if was_enabled != value:
            self._refresh_trusted_widget(identifier)
        if was_enabled != value and self.has_session_tools(identifier):
            self.widget_tools.session_tools_changed(include_global=self.has_global_tools(identifier))
        self.changed.emit()
    @Slot(str,bool)
    def setSessionEnabled(self,identifier,value):
        if identifier not in self.entries:return
        if getattr(self.b._view, 'workbench', None) and (
                self.application(identifier) or not allowed_widget(self.b._view, identifier)):return
        if identifier == 'database':
            database = getattr(self.b, 'database', None)
            setter = getattr(database, 'setSessionEnabled', None) if database else None
            if callable(setter):
                setter(bool(value))
                self.changed.emit()
            return
        if self.application(identifier):self.setEnabled(identifier,value);return
        # Native Pi can promote the session identity before the 200 ms UI
        # notification catches up. Persist this action under the current ID.
        self.synchronize()
        was_enabled = self.session_enabled(identifier)
        selected=[k for k in self.entries if not self.application(k) and self.session_enabled(k) and k!=identifier]
        if value:selected.append(identifier)
        # The browser reuses the existing web pane and never starts a plugin worker.
        if sum(not self._native_page(k) for k in selected) > 8:
            self.b.toast.emit('每个会话最多启用 8 个 Umeko 插件');return
        old=copy.deepcopy(self.settings);self.settings.setdefault('sessions',{})[self.storage_key]=selected
        if not self.save():self.settings=old;return
        if not value:
            if self._page==identifier:self.closePage()
            self.stop(identifier)
            if identifier == 'task-records':
                self._clear_prepared_tasks((self.b._view,))
        elif self.enabled(identifier) and not self.entries[identifier].get('page'):self.start(identifier)
        if identifier=='skill-manager':self.b._skills_widget_changed(self.b._view)
        if was_enabled != value and self.has_session_tools(identifier):
            self.widget_tools.session_tools_changed(self.b._view)
        self.changed.emit()
    def has_session_tools(self, identifier):
        return any(tool['scope'] in ('session', 'global') for tool in self.widget_tools.declarations(identifier))

    def has_global_tools(self, identifier):
        return any(tool['scope'] == 'global' for tool in self.widget_tools.declarations(identifier))

    def _clear_prepared_tasks(self, records):
        ledger = getattr(self.b, '_task_records', None)
        if ledger:
            for record in records:
                if getattr(record, 'prepared_task', ''):
                    ledger.clear(record)
    @Slot(str,result=bool)
    def openPage(self,identifier):
        if not allowed_widget(self.b._view, identifier):return False
        if self.closed or (identifier == 'database' and not self._database_supported()):return False
        # Chat notifications are debounced; bind a newly opened page immediately.
        self.synchronize()
        native_page = self._native_page(identifier) if identifier in self.entries else False
        session_allowed = self.session_enabled(identifier) if identifier in self.entries else False
        # Database remains a useful native settings/status panel while its
        # session tools are switched off.  The panel displays the disabled
        # state and its own switch can re-enable the session without routing a
        # worker call through this manager.
        # Data Analysis also hosts first-use setup before the native tools exist.
        setup = identifier == 'database' and getattr(getattr(self.b, 'database', None), 'analysisPanel', False)
        if (identifier not in self.entries or not (self.enabled(identifier) or setup)
                or (not session_allowed and identifier != 'database')
                or not self.entries[identifier].get('page')):return False
        if identifier == 'side-chat' and self.entries[identifier].get('builtin'):
            if not self.b.sideChat.available(self.b._view):return False
            recent=self.settings.setdefault('recentPages',{})
            if recent.get(self.recent_key())!=identifier:
                recent[self.recent_key()]=identifier;self.save();self.changed.emit()
            self.b.sideChat.open()
            return True
        if not self.is_builtin(identifier):
            state = getattr(self, '_reload_states', {}).get(identifier)
            if state and state.get('uiError'):
                state['uiError'] = ''
                revs = getattr(self, '_ui_revisions', None)
                if revs is not None:
                    revs[identifier] = revs.get(identifier, 0) + 1
        if self._page==identifier and not self._error and not self._reload_error(identifier) and (native_page or identifier in self.workers):return True
        self._failed_services.discard(identifier)
        self.closePage();self._page=identifier;self._error=''
        recent=self.settings.setdefault('recentPages',{})
        if recent.get(self.recent_key())!=identifier:
            recent[self.recent_key()]=identifier;self.save();self.changed.emit()
        if not native_page:
            self.start(identifier)
            self.send(identifier,{'id':uuid.uuid4().hex,'operation':'event','arguments':{'name':'page.visibility','data':{'visible':True}}})
        self.sessionChanged.emit();self.pageChanged.emit();self.requested.emit();return True
    @Slot()
    def closePage(self):
        if not self._page:return
        old=self._page;self._page='';self._selection='';self._error=''
        web_server = getattr(self, '_web_server', None)
        if web_server is not None:
            web_server.revoke()
        voice = getattr(self.b, 'voiceInput', None)
        if old == 'global-agents' and voice is not None:
            voice.cancelDestination('global')
        self.send(old,{'id':uuid.uuid4().hex,'operation':'event','arguments':{'name':'page.visibility','data':{'visible':False}}})
        if not self.application(old):self.stop(old)
        self.sessionChanged.emit();self.pageChanged.emit();self.dismissed.emit()
    def command(self):
        if getattr(sys,'frozen',False):return sys.executable,['--umeko-plugin-worker']
        return sys.executable,['-B',str(self.b.root/'plugin-runtime/worker.py')]
    def process(self):
        from .windows_job import manage_qprocess
        process=manage_qprocess(QProcess(self));env=QProcessEnvironment.systemEnvironment()
        for key in env.keys():
            if re.search(r'(API_KEY|ACCESS_TOKEN|SECRET_KEY|PASSWORD|_AK|_SK)$',key,re.I):env.remove(key)
        env.insert('PYTHONDONTWRITEBYTECODE','1');process.setProcessEnvironment(env);return process
    def start(self,identifier):
        if self.closed or identifier in self.workers or identifier in self._failed_services:return
        if identifier in ('desktop-pet','global-agents') and self.entries[identifier].get('builtin'):
            service=self._pet if identifier=='desktop-pet' else self.global_agents
            self.workers[identifier]={'service':service,'ready':True,'pending':set(),'token':self.application_token}
            service.start();self.changed.emit();return
        application=self.application(identifier)
        p=self.process();w={'process':p,'buffer':b'','stderr':bytearray(),'pending':set(),'queue':[],'ready':False,'token':self.application_token if application else self._session['token']};self.workers[identifier]=w
        def initialize():
            e=self.entries[identifier];config=self.settings.get('config',{}).get(identifier,read(self.path(identifier)/e.get('config','config.json'),{}))
            state=self.worker_state(identifier)
            p.write(self.frame({'id':'initialize','operation':'initialize','arguments':{'path':str(self.path(identifier)),'stateDir':str(state),'config':config,'session':self.worker_session(identifier,self._session),'hostCapabilities':self._host_services.capabilities,'runtimes':self._host_services.runtimes()}}))
        def read_stderr():
            chunk=bytes(p.readAllStandardError())
            if chunk and len(w['stderr'])<4100:
                w['stderr'].extend(chunk[:4100-len(w['stderr'])])
        p.started.connect(initialize);p.readyReadStandardOutput.connect(lambda:self.receive(identifier,w));p.readyReadStandardError.connect(read_stderr)
        def failed(*_):
            if self.workers.get(identifier) is not w:return
            if identifier == 'scheduled-tasks':self._set_scheduled_sessions(set(), clear_details=True)
            self.workers.pop(identifier);self._host_services.stop(identifier)
            # Retain a full code point of lookahead at the byte cap.
            stderr = w['stderr'].decode('utf-8', 'replace')
            if len(w['stderr']) > 4096:
                stderr = clip_text(stderr, len(w['stderr'][:4096].decode('utf-8', 'ignore')))
            stderr_lines=[line.strip() for line in stderr.splitlines() if line.strip()]
            detail=clip_text(stderr_lines[-1], 400) if stderr_lines and not self.is_builtin(identifier) else ''
            error=f'插件进程已停止：{detail}' if detail else '插件进程已停止，重新启用可重试'
            if not self.is_builtin(identifier):
                self._reload_state(identifier)['workerError']=error
            if self.application(identifier):self._failed_services.add(identifier)
            if self._page==identifier:self._error=error
            else:self._status=self.entries[identifier]['name']+'：'+error
            for request in w['pending']:self.response.emit(request,{'ok':False,'error':error})
            self.pageChanged.emit();self.changed.emit();p.deleteLater()
        p.finished.connect(failed);p.errorOccurred.connect(failed)
        program,args=self.command();p.start(program,args)
        def timeout():
            if self.workers.get(identifier) is w and not w['ready']:
                if self.application(identifier):self._failed_services.add(identifier)
                if self._page==identifier:self._error='插件启动超时'
                else:self._status=self.entries[identifier]['name']+'：插件启动超时'
                self.stop(identifier);self.pageChanged.emit()
        timeout_timer = QTimer(p)
        timeout_timer.setSingleShot(True)
        timeout_timer.timeout.connect(timeout)
        timeout_timer.start(20000)
        if self._on_demand and self.is_builtin(identifier) and identifier in ('terminal', 'change-review'):
            timer = QTimer(p)
            timer.setSingleShot(True)
            timer.setTimerType(Qt.PreciseTimer)
            timer.setInterval(IDLE_MS)
            timer.timeout.connect(lambda: self._probe_idle(identifier, w))
            w['idle_timer'] = timer

    def _can_reclaim(self, identifier, w):
        return (not self.closed and self.workers.get(identifier) is w
                and self._page != identifier and w['ready'] and not w['pending'] and not w['queue']
                and not any(key[0] == identifier for key in self._host_services.requests)
                and not any(lock['widget'] == identifier for lock in self._host_services.checkpoint_locks.values())
                and not (identifier == 'change-review' and self._review_loops))

    def _probe_idle(self, identifier, w):
        if not self._can_reclaim(identifier, w):
            return
        # This barrier runs behind every earlier command on the worker thread.
        # Only actual activity invalidates the answer. Session snapshots are passive.
        w['probe'] = uuid.uuid4().hex
        w['process'].write(self.frame({'operation': 'idle', 'id': w['probe']}))

    def frame(self,request):return (json.dumps(request,ensure_ascii=True)+'\n').encode()
    def _touch_idle(self, identifier, w):
        if 'idle_timer' in w:
            w.pop('probe', None)
            if self._page == identifier:
                w['idle_timer'].stop()
            else:
                w['idle_timer'].start()

    def send(self,identifier,request):
        w=self.workers.get(identifier)
        if not w or 'service' in w:return False
        if request.get('operation') != 'session':
            self._touch_idle(identifier, w)
        if not w['ready']:
            # Keep chronological order, with independent capacity for calls and state.
            slot = _startup_slot(request)
            queue = w['queue']
            if slot in ('session', 'visibility'):
                queue[:] = [item for item in queue if _startup_slot(item) != slot]
            elif sum(_startup_slot(item) == slot for item in queue) >= (MAX_PENDING_CALLS if slot == 'rpc' else 16):
                return False
            queue.append(request)
            return True
        return w['process'].write(self.frame(request)) >= 0
    def stop(self,identifier, *, idle=False):
        if identifier == 'scheduled-tasks':self._set_scheduled_sessions(set(), clear_details=True)
        if identifier == 'change-review' and not idle:
            self._cards_refresh.stop()
            self._cards_request = ''
            self._set_review_cards({})
        self._host_services.stop(identifier)
        self.bridge.stop_notifications(identifier)
        w=self.workers.pop(identifier,None)
        if not w:return
        for request in w['pending']:self.response.emit(request,{'ok':False,'error':'插件任务已取消'})
        if 'service' in w:
            w['service'].stop();self.changed.emit();return
        p=w['process']
        if p.state() != QProcess.NotRunning:
            self._retiring_workers.add(p)
            def retired(*_):
                self._retiring_workers.discard(p)
            p.finished.connect(retired)
            p.errorOccurred.connect(retired)
            p.destroyed.connect(retired)
        if p.state()==QProcess.Starting:p.kill()
        else:
            p.closeWriteChannel()
            if os.name=='nt':
                def terminate_tree():
                    if not isValid(p) or p.state()==QProcess.NotRunning:return
                    import subprocess
                    subprocess.Popen([str(Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/taskkill.exe'),'/PID',str(p.processId()),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                QTimer.singleShot(100,p,terminate_tree)
            else:p.terminate()
        p.finished.connect(p.deleteLater)
        if p.state()==QProcess.NotRunning:p.deleteLater()
        else:QTimer.singleShot(400,p,p.kill)
        self.changed.emit()
    @Slot(str,str,result=str)
    def call(self,method,raw):
        return self.call_for(self._page,method,raw)
    def call_for(self,identifier,method,raw,*,agent=False,timeout_ms=20000,session=None):
        # The channel and direct tool dispatcher have already checked the caller.
        # A background application call must not inherit the foreground chat's scope.
        background = (agent and session and session.get('token') != getattr(self.b._view, 'key', None)
                      and identifier in self.entries and self.application(identifier))
        if not background and not allowed_widget(self.b._view, identifier):return ''
        # Import verifies every Opus clip for both settings and agent requests.
        if identifier == 'desktop-pet' and method == 'importAppearance':
            timeout_ms = max(timeout_ms, 180000)
        if (identifier not in self.entries or not self.enabled(identifier)
                or (not background and not self.session_enabled(identifier) and identifier != 'database')):return ''
        if agent and method not in self.entries[identifier].get('agent',{}).get('methods',{}):return ''
        if identifier == 'database' and self._native_page(identifier):
            if not agent or method != 'manage':
                return ''
            from .database_widget import request
            return request(self, raw, session, timeout_ms)
        self.start(identifier)
        w=self.workers.get(identifier)
        if not w or len(raw)>65536 or len(method)>128:return ''
        if len(w['pending']) >= MAX_PENDING_CALLS:
            self._status = '插件请求队列已满，请稍后重试'
            self.changed.emit()
            return ''
        try:args=json.loads(raw)
        except ValueError:return ''
        if not isinstance(args,dict):return ''
        request=uuid.uuid4().hex;w['pending'].add(request)
        if 'service' in w:
            def respond(value):
                if self.workers.get(identifier) is w and request in w['pending']:
                    w['pending'].remove(request)
                    self.response.emit(request,value)

            def invoke():
                if self.workers.get(identifier) is not w:return
                try:
                    if identifier=='global-agents' and method in ('inspectWorktree', 'groupChatHistory', 'groupChatSearch', 'groupChatSaveFile'):
                        w['service'].handle(method,args,agent=agent,session=session or self._session,reply=respond)
                        return
                    result=w['service'].handle(method,args,agent=agent,session=session or self._session) if identifier=='global-agents' else w['service'].handle(method,args)
                    if identifier=='desktop-pet' and method=='importAppearance':
                        self._pet_imports[result['importId']]=(request,w);return
                    value={'ok':True,'result':result}
                except (ValueError,OSError,TypeError) as error:value={'ok':False,'error':str(error)}
                respond(value)
            QTimer.singleShot(0,self,invoke)
            def service_timeout():
                if method == 'inspectWorktree':
                    error = '检查工作树超时，请重试。'
                elif method in ('groupChatHistory', 'groupChatSearch'):
                    error = '读取群聊超时，请重试。'
                elif method == 'groupChatSaveFile':
                    error = '保存附件超时，请检查目标文件。'
                else:
                    error = '桌宠操作超时，可通过 status 查看导入结果'
                respond({'ok':False,'error':error})
            QTimer.singleShot(timeout_ms,self,service_timeout)
            return request
        snapshot={**(session or self._session),'language':getattr(self.b,'language','zh')}
        if identifier == 'scheduled-tasks' and self.entries[identifier].get('builtin'):
            try:snapshot = self._host_services.scheduled_service().capture(snapshot)
            except ValueError as error:
                w['pending'].discard(request)
                QTimer.singleShot(0,self,lambda message=str(error): self.response.emit(request,{'ok':False,'error':message}))
                return request
        if not self.send(identifier,{'id':request,'operation':'agentCall' if agent else 'call','arguments':{'method':method,'arguments':args,'session':snapshot}}):
            w['pending'].discard(request)
            self._status = '插件请求无法入队，请稍后重试'
            self.changed.emit()
            return ''
        def timeout():
            if self.workers.get(identifier) is w and request in w['pending']:
                if self.application(identifier):self._failed_services.add(identifier)
                if self._page==identifier:self._error='插件操作超时，已停止'
                else:self._status=self.entries[identifier]['name']+'：插件操作超时，已停止'
                self.stop(identifier);self.pageChanged.emit()
        QTimer.singleShot(timeout_ms,self,timeout);return request
    def pet_imported(self,token,result):
        pending=self._pet_imports.pop(token,None)
        if pending:
            request,worker=pending
            if self.workers.get('desktop-pet') is worker and request in worker['pending']:
                worker['pending'].discard(request)
                self.response.emit(request,{'ok':True,'result':{'appearance':result['appearance']['id'],'appearances':self._pet.appearances}} if result['ok'] else result)
    def receive(self,identifier,w):
        if self.workers.get(identifier) is not w:return
        w['buffer']+=bytes(w['process'].readAllStandardOutput())
        if len(w['buffer'])>LIMIT:
            if self._page==identifier:self._error='插件输出超过限制'
            else:self._status=self.entries[identifier]['name']+'：插件输出超过限制'
            if self.application(identifier):self._failed_services.add(identifier)
            self.stop(identifier);self.pageChanged.emit();return
        while b'\n' in w['buffer']:
            raw,w['buffer']=w['buffer'].split(b'\n',1)
            try:value=json.loads(raw)
            except ValueError:continue
            if not isinstance(value,dict):continue
            if value.get('type')=='event':
                if self.application(identifier) or w['token']==self._session.get('token'):self.host_event(identifier,value)
                continue
            request=value.get('id')
            if request=='initialize':
                if not value.get('ok'):
                    error=value.get('error','插件启动失败')
                    if not self.is_builtin(identifier):
                        self._reload_state(identifier)['workerError']=error
                    if self._page==identifier:self._error=error
                    else:self._status=self.entries[identifier]['name']+'：'+error
                    if self.application(identifier):self._failed_services.add(identifier)
                    self.stop(identifier);self.pageChanged.emit();return
                w['ready']=True
                if 'idle_timer' in w and self._page != identifier:
                    w['idle_timer'].start()
                if not self.is_builtin(identifier):
                    self._reload_state(identifier)['workerError']=''
                    if self._page==identifier and not self._reload_state(identifier).get('manifestError'):
                        self._error=''
                queue=w['queue'];w['queue']=[]
                for item in queue:self.send(identifier,item)
                if notice := self.widget_tools.ready(identifier, self.entries[identifier]):
                    self._status = notice
                    self.b.toast.emit(notice)
                if identifier == 'scheduled-tasks':
                    self._timer_targets_signature = None
                    self.scheduled_targets_changed()
                self.pageChanged.emit();self.changed.emit()
            elif request and request == w.get('probe'):
                w.pop('probe')
                if value.get('ok') and value.get('result') is True and self._can_reclaim(identifier, w):
                    self.stop(identifier, idle=True)
                    return
            elif request in w['pending']:
                w['pending'].remove(request)
                if 'idle_timer' in w and self._page != identifier:
                    w['idle_timer'].start()
                self.response.emit(request,value)
    def host_event(self,identifier,event):
        kind=event.get('event');args=event.get('arguments',{});perms=self.entries[identifier].get('permissions',[])
        if not isinstance(args,dict):return
        if kind == 'terminal.exited' and identifier == 'terminal':
            w = self.workers.get(identifier)
            if w and 'idle_timer' in w and self._page != identifier:
                w.pop('probe', None)
                w['idle_timer'].start()
            return
        if kind=='host.request':
            if not self._host_services.request_for(identifier,args) and isinstance(args.get('id'),str) and re.fullmatch('[a-f0-9]{32}',args['id']):
                self.send(identifier,{'id':uuid.uuid4().hex,'operation':'event','arguments':{'name':'host.response','data':{'requestId':args['id'],'operation':args.get('operation'),'ok':False,'error':'Host request queue is full or unavailable'}}})
            return
        if kind=='agent.notify':
            if 'session.write' in perms:self.bridge.notify(identifier,args)
            return
        if kind=='widget.event':
            if (identifier == 'scheduled-tasks' and self.entries[identifier].get('builtin')
                    and args.get('topic') == 'scheduledTasks.sessions'):
                data = args.get('data')
                if isinstance(data, dict) and isinstance(data.get('ids'), list) and type(data.get('enabled')) is bool:
                    ids = {key for key in data['ids'] if isinstance(key, str) and key}
                    current = getattr(self, '_scheduled_sessions', set())
                    self._set_scheduled_sessions(current | ids if data['enabled'] else current - ids)
                return
            if (identifier == 'scheduled-tasks' and self.entries[identifier].get('builtin')
                    and args.get('topic') == 'scheduledTasks.sessionDetails'):
                data = args.get('data')
                if isinstance(data, dict):
                    updated = data.get('updated') if isinstance(data.get('updated'), dict) else {}
                    removed = data.get('removed') if isinstance(data.get('removed'), list) else []
                    self._update_scheduled_session_details(updated, removed)
                return
            if (identifier == 'change-review' and args.get('topic') == 'review.changed'
                    and isinstance(args.get('data'), dict) and not args['data'].get('active')):
                # A background turn can evict an old temporary review.
                self._cards_refresh.start(0)
            target=args.get('session')
            if target is not None and (not isinstance(target,dict) or target.get('token')!=self._session.get('token') or target.get('workspace')!=self._session.get('workspace')):return
            if identifier==self._page and isinstance(args.get('topic'),str) and 0<len(args['topic'])<=80 and isinstance(args.get('data'),dict) and len(json.dumps(args['data'],ensure_ascii=False).encode('utf-8'))<=65536:
                self.event.emit(args['topic'],args['data'])
            return
        if self.application(identifier) and kind!='notification':
            target=args.get('session',{})
            if not isinstance(target,dict) or target.get('token')!=self._session.get('token'):return
        if kind=='page.open':
            if 'session.write' in perms:self.openPage(identifier)
            return
        if kind=='session.draft':
            if 'session.write' not in perms:return
            target=args.get('session',{});text=args.get('text','')
            if not isinstance(target,dict) or target.get('token')!=self._session.get('token') or not isinstance(text,str) or not text.strip() or len(text)>16000:return
            draft=getattr(self.b._view,'draft','')
            self.b.setDraft(draft+(chr(10) if draft and not draft.endswith(chr(10)) else '')+text)
            self.b.editorText.emit(self.b._view.draft)
            return
        if kind in ('files.copy','file.openWith','file.open','file.reveal') and self._session.get('remoteWorkspace'):
            # A remote project's local folder is an empty mirror: never open,
            # reveal or copy from it. Remote pages use remote.open and the file tree.
            return
        if kind=='remote.open':
            if 'workspace.read' in perms:self._open_remote(args)
            return
        if kind=='remote.preview':
            if 'workspace.read' in perms:self._open_remote(args,preview=identifier)
            return
        if kind in ('files.copy','file.openWith'):
            if 'workspace.read' not in perms or not self._session.get('workspace'):return
            from . import plugin_file_actions
            root=Path(self._session['workspace']).resolve()
            if kind=='files.copy':
                values=args.get('paths',[])
                if not isinstance(values,list) or not 1<=len(values)<=100:return
                paths=[Path(value).resolve() for value in values if isinstance(value,str)]
                if len(paths)!=len(values) or any(not path.is_relative_to(root) or not path.exists() for path in paths):return
                if args.get('cut') and 'workspace.write' not in perms:return
                plugin_file_actions.copy_files(paths,bool(args.get('cut')))
            else:
                path=Path(args.get('path','')).resolve()
                if path.is_relative_to(root) and path.is_file():plugin_file_actions.open_with(path)
            return
        if kind=='explorer.reveal':
            if 'workspace.read' in perms and isinstance(args.get('path'),str):self._reveal_in_file_tree(args['path'])
            return
        if kind in ('file.open','file.reveal'):
            if 'workspace.read' not in perms or not self._session.get('workspace'):return
            root=Path(self._session['workspace']).resolve();path=Path(args.get('path','')).resolve()
            if not path.is_relative_to(root):return
            if kind=='file.open':
                if path.is_file():self.b.openChatboxPath(str(path),False)
            elif kind=='file.reveal':
                if path.exists():self.b.openChatboxPath(str(path),True)
                elif path.parent.is_relative_to(root) and path.parent.is_dir():self.b.openChatboxPath(str(path.parent),False)
            return
        if kind=='notification':self.b.toast.emit(clip_text(str(args.get('message','')), 1000));return
        if kind in ('session.send','session.attach') and 'session.write' not in perms:return
        if kind == 'session.attach' and args.get('kind') == 'terminal':
            target = args.get('session')
            view = self.b._view
            if (identifier != 'terminal' or not self.entries[identifier].get('builtin')
                    or not isinstance(target, dict) or target.get('token') != view.key
                    or target.get('workspace') != view.workspace):
                return
            from .message_attachments import terminal_attachment
            item = terminal_attachment(args)
            if not item:
                return
            existing = next((row for row in view.attachments if row.get('kind') == 'terminal'
                             and row['path'] == item['path']), None)
            if existing is not None:
                existing.update(item)
            elif len(view.attachments) >= 20:
                self.b.toast.emit('一次最多添加 20 个附件')
                return
            else:
                view.attachments.append({**item, 'id': uuid.uuid4().hex})
            self.b.attachmentsChanged.emit()
            self.inputRequested.emit()
            return
        if kind=='session.send':
            text=args.get('text','')
            if isinstance(text,str) and text.strip() and len(text)<=32000:(self.b.steer if args.get('steering') else self.b.send)(text)
        if kind=='session.attach' and 'workspace.read' in perms and self._session.get('remoteWorkspace') and 'relative' in args:
            # A file already on the server is attached by its server path.
            from .remote_attachments import service as remote_attachments
            if not remote_attachments(self.b).attach_server_file(self.b._view,args['relative']):self.b.toast.emit('无法附加该服务器文件')
            return
        if kind in ('session.attach','preview.file') and 'workspace.read' in perms:
            if not self._session.get('workspace'):return
            root=Path(self._session['workspace']).resolve();path=Path(args.get('path','')).resolve()
            preview_cache=(self.b.store.directory/'cache'/'remote-previews').resolve()
            allowed_root=path.is_relative_to(root) or (bool(self._session.get('remoteWorkspace')) and path.is_relative_to(preview_cache))
            if not allowed_root or not path.is_file():return
            if kind=='session.attach':self.b.attachChatboxFile(str(path))
            else:self.b.widgetDocumentRequested.emit(str(path),path.name,'file',identifier)
    def _open_remote(self,args,preview=''):
        remote=self._session.get('remoteWorkspace');relative=args.get('relative')
        if not remote or not isinstance(relative,str):return
        from . import remote_paths
        from .remote_open import service as remote_open
        try:server=remote_paths.resolve_in_workspace(remote['remotePath'],relative,remote.get('platform','linux'))
        except ValueError:return
        if not remote_paths.rel_path_under(remote['remotePath'],server):return
        if preview:
            # Read on the host, not inside the plugin call: a slow connection
            # must not run into the 20 s plugin operation timeout.
            target=args.get('session')
            if isinstance(target,dict) and target.get('token')==self._session.get('token'):
                remote_open(self.b).preview(remote,server,preview,self._session.get('token',''))
            return
        remote_open(self.b).open(remote,server,'openWith' if args.get('mode')=='openWith' else 'default')
    @Property('QStringList',notify=serverNoticesChanged)
    def serverNotices(self):
        """Notices of server downloads and preview reads still running; the window keeps them up."""
        service=getattr(self.b,'_remote_open_service',None)
        return service.notices() if service is not None else []
    @Slot(str,result='QVariantMap')
    def remotePreview(self,path):
        """Server source of a preview copy: display ``host:path``, truncated, size; empty for local files."""
        from . import remote_previews
        info=remote_previews.lookup(path)
        return {key:info[key] for key in ('display','serverPath','truncated','size','shown')} if info else {}
    @Slot(str)
    def openPreviewFile(self,path):
        """Open the full file behind a preview: a remote copy downloads the whole server file first."""
        from . import remote_previews
        info=remote_previews.lookup(path)
        if info:
            from .remote_open import service as remote_open
            remote_open(self.b).open(info['remote'],info['serverPath'],'default')
        else:self.b.openChatboxPath(path,False)
    @Slot(str,str)
    def holdPreviewCopy(self,owner,path):
        """``owner`` (a viewer) shows ``path`` now, ``''`` once it closed: a remote copy it shows is kept out of the cache cleanup."""
        from . import remote_cache
        held=self.__dict__.setdefault('_held_copies',{})
        previous=held.pop(owner,'')
        if previous:remote_cache.release(previous)
        if not path:return
        root=(Path(self.b.store.directory)/'cache'/'remote-previews').resolve()
        try:local=Path(path).resolve()
        except (OSError,ValueError):return
        if local.is_relative_to(root):
            remote_cache.mark_in_use(local);held[owner]=str(local)
    @Slot(str,result=bool)
    def revealServerPath(self,path):
        """Open the file-tree page and select ``path`` there.

        In a remote session ``path`` may be a server path (absolute or relative
        to the project), a local mirror path or ``~/...``; it is mapped with
        ``remote_paths`` and selected relative to ``remotePath``. In a local
        session it must be inside the project folder, as before.
        """
        return self._reveal_in_file_tree(path)
    def _reveal_in_file_tree(self,raw):
        if self.closed or not isinstance(raw,str) or not raw.strip():return False
        self.synchronize()
        workspace=self._session.get('workspace')
        if not workspace:return False
        remote=self._session.get('remoteWorkspace')
        if remote:
            from . import remote_paths
            try:server=remote_paths.server_path_for(remote,raw,mirror_dir=workspace)
            except ValueError:return False
            relative=remote_paths.rel_path_under(remote['remotePath'],server)
            if relative is None:
                self.b.toast.emit('该文件不在当前远程项目中');return False
        else:
            root=Path(workspace).resolve();path=(root/raw).resolve()
            if not path.is_relative_to(root):return False
            relative=path.relative_to(root).as_posix()
            if relative=='.':relative=''
        if not self.openPage('file-tree'):self.b.toast.emit('请先启用文件树插件');return False
        if self._selection==relative and relative:
            # Same item again: clear first so the page sees a change and scrolls to it.
            self._selection='';self.pageChanged.emit()
        self._selection=relative;self.pageChanged.emit()
        return True
    def manage(self,request,done,*,git_token=None):
        if self._busy or self.closed:return ''
        token=uuid.uuid4().hex
        p=self.process();output=bytearray()
        self._management[p] = git_token
        self._busy=True;self._status='正在处理插件…'
        p.readyReadStandardOutput.connect(lambda:output.extend(bytes(p.readAllStandardOutput())) if len(output)<=LIMIT else p.kill())
        p.readyReadStandardError.connect(lambda:p.readAllStandardError())
        p.started.connect(lambda:(p.write(self.frame(request)),p.closeWriteChannel()))
        def finish(*_):
            if p not in self._management:return
            del self._management[p]
            try:result=json.loads(output)
            except ValueError:result={'ok':False,'error':'插件管理进程失败，请检查 Python 运行环境'}
            self._busy=False;self._status='操作已完成' if result.get('ok') else result.get('error','插件操作失败')
            if not self.closed:
                applied=done(result)
                if applied is False:result={'ok':False,'error':self._status or '插件设置未能保存'}
                self.changed.emit();self.b.toast.emit(self._status)
            # MarketJobs needs completion to clean its ZIP after shutdown too;
            # UI changes and toasts above remain suppressed when closed.
            self.managed.emit(token,result)
            p.deleteLater()
        p.finished.connect(finish);p.errorOccurred.connect(finish)
        program,args=self.command();p.start(program,args);QTimer.singleShot(30000,p,p.kill)
        self.changed.emit()
        return token

    @staticmethod
    def _reap_worker(process, grace=0):
        if not isValid(process) or process.state()==QProcess.NotRunning:return
        if grace and process.waitForFinished(grace):return
        if os.name == 'nt' and process.processId():
            # A virtualenv launcher can have a child holding the staging files.
            import subprocess
            try:
                subprocess.run([str(Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/taskkill.exe'),
                    '/PID',str(process.processId()),'/T','/F'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                    timeout=3,creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except (OSError, subprocess.TimeoutExpired):pass
        process.kill()
        process.waitForFinished(1000)

    def _cancel_management(self, token):
        for process, owner in list(self._management.items()):
            if owner == token:
                # kill/wait can synchronously emit both errorOccurred and finished.
                del self._management[process]
                self._reap_worker(process)
                process.deleteLater()
                return True
        return False

    def _cleanup_git_staging(self):
        root = self._git_staging_root
        if _is_link_or_junction(root):
            return
        active_tokens = set(self._git_jobs) | set(self._git_previews)
        active_paths = set()
        for job in self._git_jobs.values():
            if job.get('root'):
                active_paths.add(Path(job['root']).resolve())
        for preview in self._git_previews.values():
            for key in ('root', 'staging'):
                if preview.get(key):
                    active_paths.add(Path(preview[key]).resolve())
        try:
            root.mkdir(parents=True, exist_ok=True)
            for child in root.iterdir():
                if child.name in active_tokens:
                    continue
                try:
                    resolved = child.resolve()
                except OSError:
                    resolved = None
                if resolved is not None and any(
                    resolved == active or resolved in active.parents or active in resolved.parents
                    for active in active_paths
                ):
                    continue
                if child.is_dir() and not child.is_symlink():
                    cleanup_git_tree(child)
                elif child.exists():
                    child.unlink(missing_ok=True)
        except OSError:
            pass

    def _cleanup_git_token(self, token):
        job = self._git_jobs.pop(token, None)
        if job:
            job['cancel'].set()
            if self.closed and job.get('thread'):
                job['thread'].join(timeout=6)
        preview = self._git_previews.pop(token, None)
        paths = []
        if preview:
            paths.extend((preview.get('staging'), preview.get('root')))
        if job:
            paths.append(job.get('root'))
        for value in paths:
            if value:
                path = Path(value)
                if path.name == token and path.parent == self._git_staging_root:
                    cleanup_git_tree(path)
        if self._git_preview.get('token') == token:
            self._git_preview = {}
            self.gitPreviewChanged.emit()
        if self._git_progress_token == token and token not in self._git_jobs:
            with self._git_progress_lock:
                self._git_progress_pending.pop(token, None)
                self._git_progress_queued.discard(token)
            self._git_progress_token = ''
            self._git_progress_percent = -1
            self._git_progress_text = ''
            self.gitProgressChanged.emit()

    def _set_git_progress(self, token, text, percent=-1):
        # The token check prevents a queued callback from a cancelled install
        # changing the next install's progress bar.
        job = self._git_jobs.get(token)
        if job and token == self._git_progress_token and not job['cancel'].is_set():
            self._git_progress_text = clip_text(str(text), 1000)
            try:
                value = int(percent)
            except (TypeError, ValueError):
                value = -1
            self._git_progress_percent = max(-1, min(100, value))
            self._status = self._git_progress_text
            self.gitProgressChanged.emit()
            self.changed.emit()

    def _queue_git_progress(self, token, text, percent, post):
        """Coalesce a burst of Git stderr frames before crossing into Qt."""
        if token not in self._git_jobs:
            return
        with self._git_progress_lock:
            self._git_progress_pending[token] = (text, percent)
            if token in self._git_progress_queued:
                return
            self._git_progress_queued.add(token)
        def deliver():
            with self._git_progress_lock:
                self._git_progress_queued.discard(token)
                value = self._git_progress_pending.pop(token, None)
            if value is not None:
                self._set_git_progress(token, *value)
        post(deliver)

    def _git_clone_finished(self, token, result, error):
        job = self._git_jobs.get(token)
        if not job:
            return
        if error or job['cancel'].is_set():
            was_cancelled = job['cancel'].is_set()
            self._cleanup_git_token(token)
            self._busy = False
            self._status = 'Git 安装已取消' if was_cancelled else clip_text(str(error), 1000)
            self.gitPluginFinished.emit(token, False, self._status)
            self.changed.emit()
            return
        try:
            staging, target, commit, display_url = result
            staging = Path(staging).resolve()
            target = Path(target).resolve()
            token_root = Path(job['root']).resolve()
            if not staging.is_relative_to(token_root) or not target.is_relative_to(staging):
                raise ValueError('Git 临时目录位置无效')
            job.update({'staging': str(staging), 'target': str(target), 'commit': str(commit or ''),
                        'display_url': str(display_url or job.get('display_url',''))})
            # Keep validation in the inert worker process. It is bounded by the
            # same file and symlink caps as ZIP import and never runs plugin code.
            self._busy = False
            def inspected(value):
                if token not in self._git_jobs:
                    return
                try:
                    if not value.get('ok'):
                        raise ValueError(value.get('error','插件检查失败'))
                    manifest = value['result']['manifest']
                    identifier = manifest['id']
                    if self.is_builtin(identifier):
                        raise ValueError('不能覆盖内置官方插件')
                    source = job['source']
                    preview = {'ok': True, 'token': token, 'id': identifier,
                               'digest': manifest['digest'],
                               'name': manifest.get('name',''), 'version': manifest.get('version',''),
                               'description': manifest.get('description',''),
                               'permissions': list(manifest.get('permissions', [])),
                               'sourceUrl': job['display_url'], 'commit': job['commit'],
                               'subdir': getattr(source, 'subdir', '') or '',
                               'replacing': bool(identifier in self.entries and not self.entries[identifier].get('builtin')),
                               'staging': job['staging'], 'target': job['target'], 'root': job['root']}
                    self._git_previews[token] = preview
                    self._git_preview = {k:v for k,v in preview.items() if k not in ('staging','target','root')}
                    self._git_jobs.pop(token, None)
                    self._status = '已完成检查，请确认安装'
                    self.gitPreviewChanged.emit();self.gitPluginPreview.emit(dict(self._git_preview));self.changed.emit()
                except Exception as validation_error:
                    self._cleanup_git_token(token);self._busy = False
                    self._status = clip_text(str(validation_error), 1000)
                    self.gitPluginFinished.emit(token, False, self._status)
                    self.changed.emit()
            if not self.manage({'id':'inspect_directory','operation':'inspect_directory','arguments':{'path':str(target)}},
                               inspected, git_token=token):
                raise ValueError('插件检查失败')
        except Exception as error:
            self._cleanup_git_token(token)
            self._busy = False
            self._status = clip_text(str(error), 1000)
            self.gitPluginFinished.emit(token, False, self._status)
            self.changed.emit()

    @Slot(str, result=str)
    def inspectGitPlugin(self, url):
        if self.closed or self._busy:
            return ''
        try:
            from .git_install import clone_git_source, parse_git_source, sanitize_git_url
            source = parse_git_source(str(url))
        except Exception as error:
            self._status = clip_text(str(error), 1000);self.changed.emit();return ''
        token = uuid.uuid4().hex
        root = self._git_staging_root/token
        try:
            if _is_link_or_junction(root.parent):
                raise OSError
            root.mkdir(parents=True)
        except OSError:
            self._status = 'Git 临时目录位置无效'
            self.changed.emit()
            return ''
        cancel = threading.Event()
        display_url = sanitize_git_url(str(url))
        self._git_jobs[token] = {'cancel': cancel, 'root': str(root), 'source': source,
                                 'display_url': display_url}
        self._git_progress_token = token
        self._git_progress_percent = -1
        self._git_progress_text = '正在从 Git 获取插件…'
        self.gitProgressChanged.emit()
        self._busy = True;self._status = '正在从 Git 获取插件…';self.changed.emit()
        def post(callback):
            try:
                QTimer.singleShot(0, self, callback)
            except RuntimeError:
                cancel.set()
        def run():
            try:
                def progress_detail(text, percent=-1):
                    self._queue_git_progress(token, text, percent, post)
                result = clone_git_source(source, parent=root, cancel=cancel,
                                         progress=lambda text: progress_detail(text, -1),
                                         progress_detail=progress_detail)
                error = None
            except Exception as caught:
                result = None;error = caught
            if not cancel.is_set():
                post(lambda:self._git_clone_finished(token,result,error))
            if cancel.is_set():
                cleanup_git_tree(root)
        thread = threading.Thread(target=run, name='umeko-git-plugin', daemon=True)
        self._git_jobs[token]['thread'] = thread
        thread.start()
        return token

    @Slot(str, result=bool)
    def cancelGitPlugin(self, token):
        token = str(token)
        known = token in self._git_jobs or token in self._git_previews
        if not known:return False
        active = self._cancel_management(token) or token in self._git_jobs
        self._cleanup_git_token(token)
        if active or not self._busy:
            self._busy = False;self._status = 'Git 安装已取消';self.changed.emit()
        return True

    @Slot(str, result=bool)
    def confirmGitPlugin(self, token):
        token = str(token);preview = self._git_previews.get(token)
        if not preview or self._busy or self.closed:return False
        if preview['replacing']:
            worker = self.workers.get(preview['id'], {}).get('process')
            self.stop(preview['id'])
            if worker is not None:
                self._reap_worker(worker, 1000)
        def done(result):
            success = False
            try:
                if not result.get('ok'):
                    return
                replacing = bool(preview['replacing'])
                if self._apply_import_result(result, disable=not replacing) is False:
                    return False
                if not replacing:
                    self._status = '插件已导入，默认保持停用'
                success = True
            finally:
                self._cleanup_git_token(token)
                self.gitPluginFinished.emit(token, success, self._status)
        request = {'id':'install_directory','operation':'install_directory','arguments':
                   {'path':preview['target'],'destination':str(self.root/'packages'),
                    'reserved':sorted(self._builtin_ids),
                    'configs':self.settings.get('config',{}),
                    'expected':{k:preview[k] for k in ('id','version','name','description','permissions','digest')},
                    'replace':preview['replacing']}}
        if not self.manage(request, done, git_token=token):
            self._cleanup_git_token(token)
            return False
        return True

    def _refresh_trusted_widget(self, identifier, *, uninstall=False):
        store = getattr(self.b, 'store', None)
        trusted = getattr(store, 'data', {}).get('trustedDirectImWidgets', [])
        if not isinstance(trusted, list) or identifier not in trusted:
            return
        if uninstall:
            trusted.remove(identifier)
            if callable(getattr(store, 'save', None)):
                store.save()
        # A replacement may remove the last channel tool or permission.
        for record in self.global_agents.records.values():
            record.stale = True

    def _apply_import_result(self, result, disable=False):
        if not result.get('ok'):return
        value=result['result'];m={**value['manifest'],'builtin':False};identifier=m['id']
        if identifier in self._builtin_ids or self.entries.get(identifier,{}).get('builtin'):
            self._status='不能覆盖内置官方插件';return False
        old=copy.deepcopy(self.entries);options=copy.deepcopy(self.settings)
        was_installed = identifier in self.entries and not self.entries[identifier].get('builtin')
        was_enabled = self.enabled(identifier) if was_installed else None
        was_session_enabled = self.session_enabled(identifier) if was_installed else False
        was_application = self.application(identifier) if was_installed else False
        old_perms = set(self.entries[identifier].get('permissions', ())) if was_installed else set()
        was_open = self._page == identifier if was_installed else False
        was_hot_reload = self.hot_reload_enabled(identifier) if was_installed else False
        old_path=self.path(identifier) if was_installed else None
        old_tools = self.has_session_tools(identifier)
        old_global = self.has_global_tools(identifier)
        new_lifecycle = m.get('lifecycle', 'session')
        new_perms = set(m.get('permissions', ()))
        escalated = was_installed and (((not was_application) and new_lifecycle == 'application') or bool(new_perms - old_perms))
        sandbox_blocked = self._windows_sandbox_enabled() and ('process.execute' in new_perms)
        app_cap_exceeded = (
            was_installed and bool(was_enabled) and new_lifecycle == 'application'
            and sum(self.application(k) and self.enabled(k) for k in self.entries if k != identifier) >= 8
        )
        must_disable = escalated or sandbox_blocked or app_cap_exceeded
        effective_enabled = False if must_disable else bool(was_enabled)
        if self._page==identifier and not (was_installed and effective_enabled and m.get('page')):
            self.closePage()
            was_open = False
        self.stop(identifier);self.entries[identifier]=m;self.settings.setdefault('config',{}).setdefault(identifier,value['config'])
        if was_installed:
            if must_disable:
                self.settings.setdefault('enabled',{})[identifier]=False
            elif was_enabled is not None:
                self.settings.setdefault('enabled',{})[identifier]=was_enabled
        elif disable or self.application(identifier) or sandbox_blocked:
            self.settings.setdefault('enabled',{})[identifier]=False
        if not self.save():self.entries=old;self.settings=options;return False
        self._refresh_trusted_widget(identifier)
        if old_path and old_path!=self.path(identifier):shutil.rmtree(old_path,ignore_errors=True)
        if old_tools or self.has_session_tools(identifier):self.widget_tools.session_tools_changed(include_global=old_global or self.has_global_tools(identifier))
        if was_installed:
            self._failed_services.discard(identifier)
            state=self._reload_state(identifier)
            state['manifestError']='';state['workerError']='';state['uiError']=''
            self._ui_revisions[identifier]=self._ui_revisions.get(identifier,0)+1
            if was_hot_reload:
                self._hot_watcher.watch(identifier,self.path(identifier),self.entries[identifier])
            keep_open = was_open and effective_enabled and bool(m.get('page'))
            if keep_open:
                self._error=''
            if self._web_server is not None and (not keep_open or self._page_type(identifier) != 'html'):
                self._web_server.revoke()
            should_restart = effective_enabled and (
                keep_open or self.application(identifier) or (was_session_enabled and not m.get('page'))
            )
            if should_restart:
                self.start(identifier)
                if keep_open:
                    self.send(identifier,{'id':uuid.uuid4().hex,'operation':'event','arguments':{'name':'page.visibility','data':{'visible':True}}})
            if keep_open:
                self.pageChanged.emit()
            if sandbox_blocked:
                self._status='插件已更新；沙箱模式下含进程执行权限的插件已停用'
            elif escalated:
                self._status='插件已更新；因权限或生命周期提升已停用，请重新确认后启用'
            elif app_cap_exceeded:
                self._status='插件已更新；应用级后台服务已达上限，请手动启用'
            else:
                self._status='插件已更新并重新加载' if effective_enabled else '插件已更新'
        else:
            if sandbox_blocked:
                self._status='插件已导入；沙箱模式下含进程执行权限的插件默认保持停用'
            else:
                self._status='后台服务已导入，请启用以随应用运行' if self.application(identifier) else '插件已导入，可在当前会话启用'
    @Slot(str,result=str)
    def importZip(self,url):
        if self._busy or self.closed:return ''
        path=QUrl(url).toLocalFile()
        if not path:self._status='请选择本机插件 ZIP 文件';self.changed.emit();return ''
        target_id = self._peek_archive_id(path)
        if target_id and target_id in self.entries and not self.is_builtin(target_id):
            worker = self.workers.get(target_id, {}).get('process')
            self.stop(target_id)
            if worker is not None:
                self._reap_worker(worker, 1000)
        return self.manage({'id':'install','operation':'install','arguments':{'archive':path,'destination':str(self.root/'packages'),'reserved':sorted(self._builtin_ids),'configs':self.settings.get('config',{}),'replace':True}},self._apply_import_result)
    @Slot(str,str,result=str)
    def saveConfig(self,identifier,raw):
        if identifier not in self.entries or len(raw)>65536:return ''
        try:value=json.loads(raw);assert isinstance(value,dict)
        except (ValueError,AssertionError):self._status='请输入有效的 JSON 配置对象';self.changed.emit();return ''
        if identifier=='desktop-pet' and self.entries[identifier].get('builtin'):
            token=uuid.uuid4().hex
            def apply():
                try:result={'ok':True,'result':self._pet.configure(value)}
                except (ValueError,OSError) as error:result={'ok':False,'error':str(error)}
                self._status='操作已完成' if result['ok'] else result['error'];self.changed.emit();self.managed.emit(token,result)
            QTimer.singleShot(0,self,apply);return token
        def done(result):
            if not result.get('ok'):return
            old=copy.deepcopy(self.settings);self.settings.setdefault('config',{})[identifier]=value
            if not self.save():self.settings=old;return False
            if self.entries[identifier].get('liveConfig') is True:
                if identifier in self.workers:
                    self.send(identifier,{'id':uuid.uuid4().hex,'operation':'configure','arguments':{'config':value}})
                if self._page==identifier:self.pageChanged.emit()
                return
            if self._page==identifier:self.closePage()
            self.stop(identifier)
            if self.application(identifier) and self.enabled(identifier):self._failed_services.discard(identifier);self.start(identifier)
        return self.manage({'id':'config','operation':'config','arguments':{'path':str(self.path(identifier)),'config':value}},done)
    @Slot(str,result=bool)
    def uninstall(self,identifier):
        if identifier not in self.entries or self.entries[identifier].get('builtin') or self._busy:return False
        old=copy.deepcopy(self.entries);options=copy.deepcopy(self.settings)
        old_tools = self.has_session_tools(identifier)
        old_global = self.has_global_tools(identifier)
        if self._page==identifier:self.closePage()
        self._hot_watcher.unwatch(identifier)
        self.stop(identifier);del self.entries[identifier];self.settings.get('config',{}).pop(identifier,None)
        self.settings.get('enabled',{}).pop(identifier,None)
        self.settings.get('hotReload',{}).pop(identifier,None)
        self._ui_revisions.pop(identifier,None)
        self._reload_states.pop(identifier,None)
        for key,ids in self.settings.get('sessions',{}).items():self.settings['sessions'][key]=[item for item in ids if item!=identifier]
        if not self.save():self.entries=old;self.settings=options;return False
        self._refresh_trusted_widget(identifier, uninstall=True)
        if old_tools:
            self.widget_tools.session_tools_changed(include_global=old_global)
        import shutil;shutil.rmtree(self.root/'packages'/identifier,ignore_errors=True);self.changed.emit();return True
    @Slot(str,result=bool)
    def exportSdk(self,url):
        path=QUrl(url).toLocalFile()
        if not path:return False
        for relative in ('desktop-plugin-resources/umeko-plugin-sdk.zip','build/desktop-plugin-resources/umeko-plugin-sdk.zip'):
            source=self.b.root/relative
            if source.is_file():
                try:
                    from PySide6.QtCore import QSaveFile,QIODevice
                    target=QSaveFile(path)
                    if target.open(QIODevice.WriteOnly) and target.write(source.read_bytes())>=0:return target.commit()
                except OSError:return False
        self.b.toast.emit('无法导出插件 SDK，请重新构建插件开发资源');return False
    def close(self):
        if self.closed:return
        self.closed=True;self.refresh.stop()
        self.bridge.discard_call_replies()
        self._hot_watcher.close()
        if self._web_server is not None:
            self._web_server.close()
            self._web_server = None
        for process, owner in list(self._management.items()):
            if owner is not None:
                self._cancel_management(owner)
            else:
                self._reap_worker(process, 1500)
        self._busy = False
        for token in list(self._git_jobs) + list(self._git_previews):
            self._cleanup_git_token(token)
        self._cleanup_git_staging()
        self.reminders.close()
        self.global_agents.close()
        self._pet.close()
        processes=list(self._retiring_workers)+[w["process"] for w in self.workers.values() if 'process' in w]
        for identifier in list(self.workers):self.stop(identifier)
        for process in processes:
            self._reap_worker(process, 1500)
