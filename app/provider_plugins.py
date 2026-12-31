"""Local, opt-in Provider packages. The host knows no provider login protocol."""
from __future__ import annotations

from .local_generation_assets import ASR, IMAGE_CAPABILITIES, TTS, ManagedGeneration, ManagedProviderSecrets, missing_capability
from . import qwen_bangdream as bangdream
from .multimodal_settings import IRODORI_TTS, QWEN_BASE, QWEN_TTS, default_speech_voice
from .voice_models import QWEN_DEFAULT_VOICE, qwen_engine

import copy
import hashlib
import importlib
import inspect
import json
import shutil
import sys
import threading
import time
import types
import uuid
from urllib.parse import quote, quote_plus, unquote
from contextlib import contextmanager
from pathlib import Path

from PySide6.QtCore import (QAbstractListModel, QModelIndex, QObject, Property, QSortFilterProxyModel,
                            QStandardPaths, Qt, QUrl, Signal, Slot)
from PySide6.QtGui import QDesktopServices

from umeko_provider_sdk import Provider, ProviderContext, ProviderError, request_scope
from umeko_provider_sdk.packages import PackageValidationError, unpack_package, validate_folder, validate_config
from umeko_provider_sdk.network import network_scope
from .model_capabilities import normalize_model
from .model_reasoning import normalize_reasoning
from .reasoning_detection import metadata_levels
from .model_context import reset_route, provider_limits, record_limits
from .multimodal_settings import (
    clear_selections, image_prompt_instructions, is_embedding_plugin, is_generation_plugin, model_ids, preserve_legacy_speech_voice, provider_models, repair_correction_selection,
    repair_edited_voice, update_speech_voices, validate_image_prompt_instructions,
)
from .storage import protect
from .bundled_providers import BundledProviders, _version


class ProtectedSecrets:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.account = ("plugin:" + self.path.name if sys.platform == "darwin" else
                        "provider:" + hashlib.sha256(str(self.path.resolve()).encode()).hexdigest())
        self._cache = None
        self._stamp = None
        self._redactions = {}

    def _file_stamp(self):
        try:
            stat = self.path.stat()
        except FileNotFoundError:
            return None
        return stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns

    def needs_unlock(self):
        if sys.platform != "darwin":
            return False
        stamp = self._file_stamp()
        return stamp is not None and (self._cache is None or self._stamp != stamp)

    def _read(self):
        stamp = self._file_stamp()
        if self._cache is None or stamp != self._stamp:
            token = self.path.read_text(encoding="utf-8") if stamp else ""
            data = json.loads(protect(token, True, account=self.account)) if stamp else {}
            if not isinstance(data, dict):
                raise ValueError("无效的供应商凭据")
            if sys.platform == "darwin" and token.startswith("keyring:"):
                try:
                    self._write(data, migrating=stamp)
                    return self._cache
                except (OSError, RuntimeError, ValueError):
                    # The old file still works. Retry migration next launch.
                    pass
            self._cache = data
            self._stamp = stamp
            self._redactions.clear()
        return self._cache

    def get(self, name, default=None):
        with self.lock: return copy.deepcopy(self._read().get(name, default))

    def set(self, name, value):
        with self.lock:
            data = dict(self._read())
            data[name] = value
            if data != self._cache:
                self._write(data)

    def delete(self, name):
        with self.lock:
            data = dict(self._read())
            data.pop(name, None)
            if data != self._cache:
                self._write(data)

    def clear(self, keep_credentials=False):
        with self.lock:
            credentials = self._read().get("credentials") if keep_credentials else None
            self._write({"credentials": credentials} if credentials else {})

    def _write(self, data, *, migrating=None):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        # The system keyring may already have the new value if the final write
        # fails. Do not serve the old value from memory after a write attempt.
        self._cache = None
        self._redactions.clear()
        plain = json.dumps(data, ensure_ascii=False)
        protected = protect(plain, account=self.account)
        if migrating and self._file_stamp() != migrating:
            # An edit made while waiting for the macOS prompt takes precedence.
            raise OSError("凭据已更新")
        temp.write_text(protected, encoding="utf-8")
        temp.replace(self.path)
        self._cache = json.loads(plain)
        self._stamp = self._file_stamp()

    @staticmethod
    def variants(value):
        if isinstance(value, dict):
            value = value.values()
        elif isinstance(value, str):
            return {value, quote(value, safe=""), quote_plus(value)} if len(value) >= 3 else set()
        elif not isinstance(value, list):
            return set()
        return {variant for item in value for variant in ProtectedSecrets.variants(item)}

    def redactions(self, public_fields):
        with self.lock:
            values = self._read()
            if public_fields not in self._redactions:
                protected = {key: value for key, value in values.items() if key != "credentials"}
                credentials = values.get("credentials", {})
                protected["credentials"] = ({k: v for k, v in credentials.items() if k not in public_fields}
                                            if isinstance(credentials, dict) else credentials)
                self._redactions[public_fields] = frozenset(self.variants(protected))
            return self._redactions[public_fields]


class ProviderAccountModel(QAbstractListModel):
    AccountRole = Qt.UserRole + 1
    SearchRole = Qt.UserRole + 2

    def __init__(self, parent):
        super().__init__(parent)
        self.rows = []
        self.indices = {}

    def roleNames(self):
        return {self.AccountRole: b"account", self.SearchRole: b"searchText"}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role):
        if not index.isValid() or not 0 <= index.row() < len(self.rows):
            return None
        row = self.rows[index.row()]
        if role == self.AccountRole:
            return row
        if role == self.SearchRole:
            return " ".join(row[key] for key in ("name", "pluginId", "accountLabel"))
        return None

    def sync(self, rows):
        identifiers = {row["id"] for row in rows}
        for index in range(len(self.rows) - 1, -1, -1):
            if self.rows[index]["id"] not in identifiers:
                self.beginRemoveRows(QModelIndex(), index, index)
                self.rows.pop(index)
                self.endRemoveRows()
        indices = {row["id"]: index for index, row in enumerate(self.rows)}
        # Account creation appends and deletion preserves order. Reset only if
        # an external settings load actually reorders the existing accounts.
        if list(indices) != [row["id"] for row in rows if row["id"] in indices]:
            self.beginResetModel()
            self.rows = list(rows)
            self.endResetModel()
        else:
            for index, row in enumerate(rows):
                if index >= len(self.rows) or self.rows[index]["id"] != row["id"]:
                    self.beginInsertRows(QModelIndex(), index, index)
                    self.rows.insert(index, row)
                    self.endInsertRows()
                else:
                    self._update(index, row)
        self.indices = {row["id"]: index for index, row in enumerate(self.rows)}

    def update_activity(self, provider_id, activity):
        index = self.indices.get(provider_id)
        if index is not None:
            self._update(index, {**self.rows[index], **activity})

    def _update(self, index, row):
        previous = self.rows[index]
        if row == previous:
            return
        roles = [self.AccountRole]
        if any(row[key] != previous[key] for key in ("name", "pluginId", "accountLabel")):
            roles.append(self.SearchRole)
        self.rows[index] = row
        changed = self.index(index, 0)
        self.dataChanged.emit(changed, changed, roles)


class ProviderPlugins(QObject):
    changed = Signal()
    packageActivityChanged = Signal()
    _leaseActivityChanged = Signal()
    accountActivityChanged = Signal(str)
    accountDetailsChanged = Signal(str)
    finished = Signal(str, object)
    progress = Signal(str, object, object)
    refreshReady = Signal(str)
    loginProgress = Signal(str, object, str)

    def __init__(self, controller):
        super().__init__(controller)
        self.c = controller
        assets = getattr(controller, 'localCapabilities', None)
        self._managed_generation = ManagedGeneration(assets) if assets is not None else None
        self.root = controller.store.directory / "provider-plugins"
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.clients, self.leases, self.busy, self.status = {}, {}, set(), {}
        self._paused_local = set()
        # A pause is a management transaction lease.  Keep ownership separate
        # from the compatibility set above so old callers can still inspect it.
        self._pause_owners = {}
        self._legacy_pause_owner = object()
        self._stopping_local = set()
        self._metadata_lock = threading.Lock()
        self._manifest_cache, self._secret_stores = {}, {}
        self._client_locks = {}
        self._chat_accounts = ProviderAccountModel(self)
        self._filtered_accounts = QSortFilterProxyModel(self)
        self._filtered_accounts.setSourceModel(self._chat_accounts)
        self._filtered_accounts.setFilterCaseSensitivity(Qt.CaseInsensitive)
        self._filtered_accounts.setFilterRole(ProviderAccountModel.SearchRole)
        self._import_error = {}
        self._client_tokens, self._pending_refresh = {}, {}
        self._client_plugins = {}
        self._login_cancels = {}
        self.closed = False
        self.finished.connect(self._finished)
        self.progress.connect(self._progress)
        self.refreshReady.connect(self._drain_refresh)
        self._leaseActivityChanged.connect(self.packageActivityChanged, Qt.QueuedConnection)
        self.loginProgress.connect(self._login_progress)
        self.c.changed.connect(self._drain_pending_refresh)
        self.bundled = BundledProviders(self)
        self.bundle_errors = self.bundled.sync()
        self._recover_speech_catalogs()
        preserve_legacy_speech_voice(self.c.store.data)
        self._distinguish_accounts()
        self._sync_chat_accounts()
        self.changed.connect(self._sync_chat_accounts)
        self.changed.connect(self.packageActivityChanged)
        if assets is not None and hasattr(assets, 'assetsChanged'):
            assets.assetsChanged.connect(self._reconcile_irodori)

    def _reconcile_irodori(self):
        """Phase-two catalog loading may finish after provider initialization."""
        assets = self._managed_generation.assets
        if self.closed or not all(assets.paths(key) for key in ('irodori-zh', 'irodori-codec', 'irodori-tokenizer')):
            return
        for record in self.c.store.data['providers']:
            if record.get('pluginId') != IRODORI_TTS or record.get('localCapability') != 'speech-irodori':
                continue
            from .irodori import bind_library
            try:
                bind_library(self, record['id'], assets)
            except (OSError, ValueError, RuntimeError, ProviderError) as exc:
                # A leased account can retry on the next generate call.
                self.c.toast.emit(self._public_error(record['id'], exc))

    def _recover_speech_catalogs(self):
        """Fill catalogs for accounts imported before speechVoices was stored."""
        catalogs = {}
        for record in self.c.store.data['providers']:
            if record.get('api') != 'plugin' or 'speech' not in record.get('generationCapabilities', []) or record.get('speechVoices'):
                continue
            key = record.get('pluginId'), record.get('pluginVersion')
            if key not in catalogs:
                try:
                    _, (manifest, _, _) = self._package(record)
                    catalogs[key] = manifest.get('speechVoices')
                except (ValueError, OSError, RuntimeError):
                    catalogs[key] = None
            if catalogs[key]:
                record['speechVoices'] = copy.deepcopy(catalogs[key])

    @Property("QVariantList", notify=changed)
    def availableBundles(self):
        try: return self.bundled.available()
        except (ProviderError, OSError, ValueError): return []

    @Slot(str, result=bool)
    def installBundled(self, plugin_id):
        try:
            if self.bundled.install(plugin_id): self._notify(save=False)
            self.c.toast.emit("供应商插件已安装")
            return True
        except (ProviderError, OSError, ValueError) as exc:
            self.c.toast.emit(str(exc))
            return False

    def _record(self, provider_id):
        record = next((p for p in self.c.store.data["providers"] if p["id"] == provider_id and p["api"] == "plugin"), None)
        if not record:
            raise ProviderError("参数 id 需要供应商/账号 ID（provider/account ID），不能使用插件包 ID；"
                                "包操作使用 plugin 参数。请通过 plugins.list 查看 accounts[].id 和 packages[].id")
        return record

    def _package_path(self, record):
        # Saved settings are also validated before using their path components.
        import re
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,63}", record.get("pluginId", "")) or not re.fullmatch(r"\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?", record.get("pluginVersion", "")):
            raise ProviderError("供应商包信息无效，请重新导入")
        return self.root / "packages" / record["pluginId"] / record["pluginVersion"]

    def _package(self, record):
        path = self._package_path(record)
        return path, validate_folder(path)

    def _manifest(self, record):
        path = self._package_path(record)
        with self._metadata_lock:
            manifest = self._manifest_cache.get(path)
        if manifest is None:
            _, (manifest, _, _) = self._package(record)
            with self._metadata_lock:
                self._manifest_cache[path] = manifest
        return manifest

    def require_package(self, plugin_id, version):
        message = ("参数 plugin 需要已安装的插件包 ID（package ID），不能使用供应商/账号 ID 或 ZIP 文件名；"
                   "参数 version 需要该包的已安装版本。请通过 plugins.list 查看 packages[].id 和 packages[].version；"
                   "账号操作的 id 使用 accounts[].id")
        try:
            path = self._package_path({"pluginId": plugin_id, "pluginVersion": version})
        except ProviderError:
            raise ProviderError(message) from None
        if not path.is_dir(): raise ProviderError(message)
        return path

    def _accounts(self, plugin_id, version):
        return [p for p in self.c.store.data["providers"] if p.get("api") == "plugin"
                and p.get("pluginId") == plugin_id and p.get("pluginVersion") == version]

    @Property("QVariantMap", notify=changed)
    def importError(self):
        return self._import_error

    def _voice_cloning_uses(self, provider_id, owner=None):
        cloning = (self.c._voice_cloning if hasattr(self.c, '_voice_cloning') else getattr(self.c, 'voiceCloning', None))
        occupies = getattr(cloning, 'occupies', None)
        return callable(occupies) and occupies(asset_id=provider_id, owner=owner)

    def _account_in_use(self, provider_id, owner=None, *, automatic_login=None):
        paused = provider_id in self._paused_local
        owned_pause = paused and owner is not None and self._pause_owners.get(provider_id) == owner
        # Login holds exclusive management access and takes one worker lease.
        login = (provider_id == automatic_login and provider_id in self.busy
                 and provider_id in self._login_cancels)
        models_busy = getattr(self.c, '_models_busy', None)
        return ((provider_id in self.busy and not login) or (paused and not owned_pause)
                or provider_id in self._stopping_local or self.leases.get(provider_id, 0) > int(login)
                or self._voice_cloning_uses(provider_id, owner)
                or (callable(models_busy) and models_busy(provider_id)))

    def blocks_update(self, automatic_login):
        with self.lock:
            return any(self._account_in_use(p['id'], automatic_login=automatic_login)
                       for p in self.c.store.data['providers'] if p['api'] == 'plugin')

    def local_activity(self, identifier):
        if identifier in self._stopping_local or identifier in self._paused_local:
            return 'stopping'
        if identifier in self.busy:
            return 'managing'
        if self.leases.get(identifier):
            return 'running'
        return 'loaded' if identifier in self.clients else ''

    def interrupt_local(self, identifiers):
        with self.lock:
            for identifier in identifiers:
                state = self.local_activity(identifier)
                if state not in ('running', 'loaded'):
                    continue
                self._stopping_local.add(identifier)
                if state == 'loaded':
                    try:
                        threading.Thread(target=self._finish_stop, args=(identifier,), daemon=True).start()
                    except RuntimeError:
                        self._stopping_local.discard(identifier)
                        self.c.toast.emit("释放本地能力失败，请稍后重试")
                elif client := self.clients.get(identifier):
                    client.context.cancelled.set()
        self.packageActivityChanged.emit()

    def _finish_stop(self, identifier):
        with self.lock:
            client = self._detach_client(identifier, preserve_refresh=True)
        try:
            if client is not None:
                client.close()
        except Exception:
            self.c.toast.emit("释放本地能力失败，请稍后重试")
        finally:
            with self.lock:
                self._stopping_local.discard(identifier)
            self._leaseActivityChanged.emit()
            self.refreshReady.emit(identifier)

    def pause_local(self, identifiers, owner=None):
        identifiers = tuple(identifiers)
        if owner is None:
            owner = self._legacy_pause_owner
        with self.lock:
            if any(self._account_in_use(key, owner=owner) for key in identifiers):
                raise ProviderError("此能力正在使用，请等待调用结束。")
            for key in identifiers:
                previous = self._pause_owners.get(key)
                if previous is not None and previous != owner:
                    raise ProviderError("本地能力正在停用，请稍后重试")
            for key in identifiers:
                self._paused_local.add(key)
                self._pause_owners[key] = owner
        self.packageActivityChanged.emit()
        return owner

    def close_paused_clients(self, identifiers):
        for identifier in identifiers:
            with self.lock:
                if identifier not in self._paused_local:
                    raise ProviderError("本地能力未停用")
                client = self._detach_client(identifier, preserve_refresh=True)
            if client is not None:
                client.close()

    def resume_local(self, identifiers, owner=None):
        if owner is None:
            owner = self._legacy_pause_owner
        with self.lock:
            for key in identifiers:
                if self._pause_owners.get(key) == owner:
                    self._paused_local.discard(key)
                    self._pause_owners.pop(key, None)
        self.packageActivityChanged.emit()
        for key in identifiers:
            self._drain_refresh(key)

    @Property('QStringList', notify=packageActivityChanged)
    def busyPackages(self):
        with self.lock:
            return sorted({f"{p['pluginId']}/{p['pluginVersion']}" for p in self.c.store.data["providers"]
                           if p["api"] == "plugin" and self._account_in_use(p["id"])})

    @Property("QVariantList", notify=changed)
    def packages(self):
        rows = []
        accounts_by_package = {}
        for account in self.c.store.data["providers"]:
            if account.get("api") == "plugin":
                key = account.get("pluginId"), account.get("pluginVersion")
                accounts_by_package.setdefault(key, []).append(account)
        for path in sorted((self.root / "packages").glob("*/*")):
            if not path.is_dir() or path.is_symlink() or path.parent.is_symlink(): continue
            record = {"pluginId": path.parent.name, "pluginVersion": path.name}
            try: self._package_path(record)
            except ProviderError: continue
            accounts = accounts_by_package.get((path.parent.name, path.name), ())
            row = {"id": path.parent.name, "version": path.name, "name": path.parent.name,
                   "description": "", "accountCount": len(accounts), "valid": False,
                   "generationCapabilities": list(dict.fromkeys(
                       kind for account in accounts for kind in account.get("generationCapabilities", []))),
                   "busy": any(self._account_in_use(p["id"]) for p in accounts)}
            try:
                manifest = self._manifest(record)
                row.update(name=manifest["name"], description=manifest["description"], valid=True,
                           generationCapabilities=manifest["generationCapabilities"])
            except (OSError, ValueError, RuntimeError): pass
            rows.append(row)
        return rows

    @staticmethod
    def _available_account_name(name, taken):
        suffix = 2
        candidate = name
        while candidate.casefold() in taken:
            candidate = f"{name} · {suffix}"
            suffix += 1
        return candidate

    def _distinguish_accounts(self):
        names = {}
        for record in self.c.store.data["providers"]:
            if record["api"] == "plugin":
                taken = names.setdefault(record.get("pluginId"), set())
                record["name"] = self._available_account_name(record.get("name") or record.get("pluginId", record["id"]), taken)
                taken.add(record["name"].casefold())

    def _create_account(self, manifest, name=None):
        names = {p["name"].casefold() for p in self.c.store.data["providers"] if p.get("pluginId") == manifest["id"]}
        return self._new_account(manifest, self._available_account_name(name or manifest["name"], names))

    @staticmethod
    def _new_account(manifest, name=None):
        capabilities = list(manifest.get("generationCapabilities", []))
        instructions = image_prompt_instructions(manifest) if 'image' in capabilities else ''
        return {"id": uuid.uuid4().hex, "api": "plugin", "name": name or manifest["name"],
                "pluginId": manifest["id"], "pluginVersion": manifest["version"],
                "key": "", "baseUrl": "", "models": [],
                "generationCapabilities": capabilities,
                **({"generationOnly": True, "generationModels": model_ids(manifest.get("defaultGenerationModels", []))}
                   if capabilities else {}),
                **({"speechVoices": manifest["speechVoices"]} if "speechVoices" in manifest else {}),
                **({'imagePromptInstructions': instructions} if instructions else {})}

    @Slot(str, str, result=bool)
    def addAccount(self, plugin_id, version):
        try:
            with self.lock:
                self.require_package(plugin_id, version)
                manifest = self._manifest({"pluginId": plugin_id, "pluginVersion": version})
                previous = self.c.store.data["providers"]
                self.c.store.data["providers"] = previous + [self._create_account(manifest)]
                try: self.c.store.save()
                except Exception:
                    self.c.store.data["providers"] = previous
                    raise
                self._notify(save=False, restart=False)
            return True
        except (ProviderError, OSError, ValueError) as exc:
            self.c.toast.emit(str(exc))
            return False

    def _forget_package(self, path):
        with self._metadata_lock:
            self._manifest_cache.pop(path, None)
        namespace = "_umeko_provider_" + hashlib.sha256(str(path).encode()).hexdigest()[:24]
        for name in list(sys.modules):
            if name == namespace or name.startswith(namespace + "."):
                sys.modules.pop(name, None)
        vendor = str(path / "vendor")
        sys.path[:] = [entry for entry in sys.path if entry != vendor]
        importlib.invalidate_caches()

    def _retire_package(self, path):
        if not path.exists(): return None
        packages = (self.root / "packages").resolve()
        if path.is_symlink() or not path.resolve().is_relative_to(packages) or path.resolve() == packages:
            raise ProviderError("插件包路径超出安装目录，无法清理")
        retired = self.root / "retired" / uuid.uuid4().hex
        retired.parent.mkdir(parents=True, exist_ok=True)
        path.rename(retired)
        with self._metadata_lock:
            self._manifest_cache.pop(path, None)
        return retired

    def _clean_retired(self, path):
        if path and not path.is_symlink() and path.resolve().parent == (self.root / "retired").resolve():
            # Locked native dependencies can be retained here without blocking reinstall.
            shutil.rmtree(path, ignore_errors=True)

    def _secrets(self, provider_id):
        # IDs are generated by the host; never use an arbitrary caller path.
        self._record(provider_id)
        with self._metadata_lock:
            if provider_id not in self._secret_stores:
                path = self.root / "secrets" / (hashlib.sha256(provider_id.encode()).hexdigest() + ".dat")
                self._secret_stores[provider_id] = ProtectedSecrets(path)
            return self._secret_stores[provider_id]

    def _config_path(self, provider_id):
        return self.root / "config" / (hashlib.sha256(provider_id.encode()).hexdigest() + ".json")

    def _state_path(self, provider_id):
        return self.root / "state" / hashlib.sha256(provider_id.encode()).hexdigest()

    def _client(self, provider_id):
        with self.lock:
            self._record(provider_id)
            lock = self._client_locks.setdefault(provider_id, threading.Lock())
        with lock:
            if self.closed: raise ProviderError("应用正在关闭")
            if provider_id in self.clients: return self.clients[provider_id]
            record = self._record(provider_id)
            path, (manifest, defaults, schema) = self._package(record)
            config_path = self._config_path(provider_id)
            config = json.loads(config_path.read_text(encoding="utf-8")) if config_path.exists() else defaults
            validate_config(config, schema)
            state_dir = self._state_path(provider_id)
            state_dir.mkdir(parents=True, exist_ok=True)
            namespace = "_umeko_provider_" + hashlib.sha256(str(path).encode()).hexdigest()[:24]
            with self.lock:
                if namespace not in sys.modules:
                    module = types.ModuleType(namespace)
                    module.__path__ = [str(path)]
                    sys.modules[namespace] = module
                vendor = path / "vendor"
                if vendor.is_dir() and str(vendor) not in sys.path: sys.path.append(str(vendor))
            entry, factory = manifest["entrypoint"].split(":")
            token = object()
            self._client_tokens[provider_id] = token
            def notify(event):
                if not self.closed:
                    self.progress.emit(provider_id, token, event)
            try:
                implementation = importlib.import_module(namespace + "." + entry[:-3].replace("/", "."))
                downloads = QStandardPaths.writableLocation(QStandardPaths.DownloadLocation)
                secrets = self._secrets(provider_id)
                if manifest['id'] in (ASR, TTS, QWEN_TTS) and self._managed_generation is not None:
                    if manifest['id'] == QWEN_TTS and record.get('localCapability') == 'speech-qwen3':
                        qwen_engine(path, self._managed_generation.assets.platform)
                    secrets = ManagedProviderSecrets(secrets, self._managed_generation.assets, manifest['id'])
                client = getattr(implementation, factory)(ProviderContext(
                    config, state_dir, secrets, profile_dir=self.c.store.directory.resolve(),
                    downloads_dir=Path(downloads) if downloads else None,
                    language=self.c.language, notify=notify))
            except ImportError:
                raise ProviderError("供应商依赖缺失，请让插件作者将依赖放入包内 vendor 目录") from None
            if not isinstance(client, Provider): raise ProviderError("供应商实现必须继承 umeko_provider_sdk.Provider")
            with self.lock:
                if not self.closed:
                    self.clients[provider_id] = client
                    self._client_plugins[provider_id] = (manifest['id'], record.get('localCapability'))
                    return client
            client.close()
            raise ProviderError("应用正在关闭")

    @contextmanager
    def _lease(self, provider_id, management=False, owner=None):
        with self.lock:
            if self.closed: raise ProviderError("应用正在关闭")
            if provider_id in self._paused_local and (not management or owner != self._pause_owners.get(provider_id)):
                raise ProviderError("本地能力正在停用，请稍后重试")
            if provider_id in self._stopping_local:
                raise ProviderError("本地能力正在停用，请稍后重试")
            if provider_id in self.busy and not management: raise ProviderError("供应商正在登录或刷新，请稍后重试")
            count = self.leases.get(provider_id, 0) + 1
            self.leases[provider_id] = count
        if count == 1:
            self._leaseActivityChanged.emit()
        try:
            with network_scope(self._record(provider_id).get('proxy')):
                client = self._client(provider_id)
                if provider_id in self._stopping_local:
                    raise ProviderError("本地能力正在停用，请稍后重试")
                yield client
        finally:
            with self.lock:
                count = self.leases[provider_id] - 1
                self.leases[provider_id] = count
                stopping = not count and provider_id in self._stopping_local
            if stopping:
                self._finish_stop(provider_id)
            if not self.closed:
                self.refreshReady.emit(provider_id)
                if not count and not stopping:
                    self._leaseActivityChanged.emit()

    def events(self, provider_id, model, messages, tools, max_tokens, parameters):
        if is_generation_plugin(self._record(provider_id)):
            raise ProviderError("此供应商仅支持对应的多模态功能")
        with self._lease(provider_id) as client:
            yield from client.events(model, messages, tools, max_tokens, parameters)

    def embeddings(self, provider_id, model, inputs, parameters):
        _, (manifest, _, _) = self._package(self._record(provider_id))
        if manifest.get('generationCapabilities') != ['embedding']:
            raise ProviderError('该供应商未声明向量嵌入能力')
        with self._lease(provider_id) as client:
            try:
                return client.embeddings(model, inputs, parameters)
            except ProviderError as error:
                raise ProviderError(self._public_error(provider_id, error)) from None

    def generate(self, provider_id, kind, model, text, parameters, on_progress=None, *, local_speech=None):
        record = self._record(provider_id)
        _, (manifest, _, _) = self._package(record)
        if local_speech is not None:
            from .local_provider_deployment import PROVIDERS
            spec = PROVIDERS.get(local_speech)
            if (not spec or kind != 'speech' or spec.kind != kind or record.get('localCapability') != local_speech
                    or record.get('pluginId') != spec.plugin or manifest['id'] != spec.plugin):
                raise ProviderError('Local speech provider unavailable')
        if kind not in manifest.get('generationCapabilities', []):
            raise ProviderError('该供应商未声明此生成能力')
        if (kind == 'speech' and manifest['id'] == IRODORI_TTS and record.get('localCapability') == 'speech-irodori'
                and self._managed_generation and self._managed_generation.assets.rows):
            from .irodori import bind_library
            bind_library(self, provider_id, self._managed_generation.assets)
        with self._lease(provider_id) as client:
            # The account can change between voice selection and client creation.
            if local_speech is not None and (self.clients.get(provider_id) is not client or
                                             self._client_plugins.get(provider_id) != (spec.plugin, local_speech)):
                raise ProviderError('Local speech client unavailable')
            if kind == 'video':
                return client.generate_video(model, text, parameters, on_progress=on_progress)
            method = client.generate_image if kind == 'image' else client.generate_speech
            plugin = manifest['id']
            capability = {TTS:'speech-output', QWEN_TTS:'speech-qwen3'}.get(plugin, IMAGE_CAPABILITIES.get(plugin))
            if self._managed_generation is None or not capability:
                return method(model, text, parameters)
            if plugin == QWEN_TTS and record.get('localCapability') == capability:
                # The upstream default speaker (Vivian) belongs to CustomVoice.
                if model == bangdream.MODEL:
                    parameters = bangdream.synthesis_parameters(
                        parameters, manifest['version'], self._managed_generation.assets.platform,
                        client.context.config)
                elif model == QWEN_BASE and not parameters.get('voice'):
                    parameters = {**parameters, 'voice': default_speech_voice(record, QWEN_BASE) or QWEN_DEFAULT_VOICE}
            credentials = self._secrets(provider_id).get('credentials', {})
            try:
                with self._managed_generation.use(plugin, manifest['version'], client, credentials, parameters,
                                                  managed=record.get('localCapability') == capability, account_id=provider_id):
                    return method(model, text, parameters)
            except ProviderError as error:
                voice = parameters.get('voice', '') if plugin == TTS else ''
                replacement = missing_capability(error, capability or 'speech-output',
                                                 self.c.language, voice)
                if replacement is not None:
                    raise replacement from None
                raise

    def transcribe(self, provider_id, model, audio, parameters):
        _, (manifest, _, _) = self._package(self._record(provider_id))
        if 'transcription' not in manifest.get('generationCapabilities', []):
            raise ProviderError('该供应商未声明语音转写能力')
        with self._lease(provider_id) as client:
            params = list(inspect.signature(client.transcribe_audio).parameters)
            try:
                if len(params) >= 3 and params[2] == 'filename':
                    filename = parameters.get('filename', 'audio.wav') if isinstance(parameters, dict) else str(parameters)
                    return client.transcribe_audio(model, audio, filename)
                return client.transcribe_audio(model, audio, parameters)
            except ProviderError as error:
                if manifest['id'] == ASR and (replacement := missing_capability(error, 'speech-input', self.c.language)):
                    raise replacement from None
                raise

    @contextmanager
    def transcription_stream(self, provider_id, model, parameters):
        _, (manifest, _, _) = self._package(self._record(provider_id))
        if 'transcription' not in manifest.get('generationCapabilities', []):
            raise ProviderError('该供应商未声明语音转写能力')
        with self._lease(provider_id) as client:
            try:
                session = client.open_transcription_stream(model, parameters)
            except ProviderError as error:
                if manifest['id'] == ASR and (replacement := missing_capability(error, 'speech-input', self.c.language)):
                    raise replacement from None
                raise
            try:
                yield session
            finally:
                if session is not None and hasattr(session, 'close'):
                    try:
                        session.close()
                    except Exception:
                        pass

    def _idle(self, provider_id, owner=None):
        if self.closed: raise ProviderError("应用正在关闭")
        if self._account_in_use(provider_id, owner=owner):
            raise ProviderError("该供应商仍有任务运行，结束后可修改")

    def _detach_client(self, provider_id, *, preserve_refresh=False):
        self._client_tokens.pop(provider_id, None)
        self._client_plugins.pop(provider_id, None)
        if not preserve_refresh:
            self._pending_refresh.pop(provider_id, None)
        return self.clients.pop(provider_id, None)

    def manage_speech_engine(self, provider_id, raw):
        from .irodori import manage
        return manage(self, provider_id, json.loads(raw))

    def _invalidate(self, provider_id):
        client = self._detach_client(provider_id)
        if client: client.close()

    def _notify(self, save=True, restart=True):
        if save: self.c.store.save()
        if restart: self.c._restart_pi()
        self.changed.emit()
        self.c.changed.emit()

    def _revoke_generation_context(self, provider_id):
        contexts = getattr(getattr(self.c, 'gateway', None), 'generation_contexts', None)
        if contexts is not None:
            contexts.revoke_provider(provider_id)

    def _card_fields(self, provider_id):
        # Import remains inert. Only an already activated provider supplies fields.
        client = self.clients.get(provider_id)
        if client is None: return []
        fields = client.card_fields()
        if not isinstance(fields, list) or len(fields) > 50:
            raise ProviderError("供应商额外字段无效")
        import re
        result, seen = [], set()
        for field in fields:
            key = field.get("key") if isinstance(field, dict) else None
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,127}", key) or key in seen:
                raise ProviderError("供应商额外字段无效")
            seen.add(key)
            item = {name: self._public_message(provider_id, field.get(name, ""), limit=1000)
                    for name in ("label", "hint", "message")}
            item.update(key=key, link=self._public_url(provider_id, field["link"]) if field.get("link") else "")
            item.update(hasValue=bool(field.get("hasValue")))
            result.append(item)
        return result

    def _public_message(self, provider_id, value, sensitive=None, *, limit=2000):
        if not isinstance(value, str) or len(value) > 65536:
            raise ProviderError("供应商卡片信息无效")
        record = self._record(provider_id)
        try:
            fields = self._manifest(record).get("auth", {}).get("fields", ())
        except (OSError, ValueError, RuntimeError):
            fields = ()
        public = frozenset(field["key"] for field in fields if field.get("secret") is False)
        secrets = self._secrets(provider_id).redactions(public) | ProtectedSecrets.variants(sensitive)
        # Replace before truncating: a long credential must not leave a visible prefix.
        for secret in sorted(secrets, key=len, reverse=True): value = value.replace(secret, "***")
        return value[:limit]

    def _public_url(self, provider_id, value, sensitive=None):
        if not isinstance(value, str) or len(value) > 2000:
            raise ProviderError("供应商操作链接无效")
        url = QUrl(value)
        if (not url.isValid() or url.scheme().lower() not in ("http", "https")
                or not url.host() or url.userInfo()
                or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in value)):
            raise ProviderError("供应商操作链接无效")
        # Also catch percent-encoded credentials and mixed-case escapes in URLs.
        decoded = value
        for _ in range(3):
            if self._public_message(provider_id, decoded, sensitive, limit=None) != decoded:
                raise ProviderError("供应商操作链接无效")
            decoded = unquote(decoded)
        return value

    def _management_result(self, provider_id, result, sensitive=None):
        if not isinstance(result, dict): raise ProviderError("供应商卡片信息无效")
        public = {key: result[key] for key in ("models",) if key in result}
        for key, limit in (("message", 2000), ("label", 100)):
            if key in result: public[key] = self._public_message(provider_id, result[key], sensitive, limit=limit)
        if result.get("url"): public["url"] = self._public_url(provider_id, result["url"], sensitive)
        return public

    def _public_error(self, provider_id, error, sensitive=None):
        try: return self._public_message(provider_id, str(error), sensitive,
                                         limit=1000 if str(error).startswith('供应商返回 HTTP ') else 400)
        except Exception: return "供应商操作失败，请检查插件配置、依赖与网络"

    def _card_actions(self, provider_id):
        client = self.clients.get(provider_id)
        if client is None: return []
        actions = client.card_actions()
        if not isinstance(actions, list) or len(actions) > 50:
            raise ProviderError("供应商卡片操作无效")
        import re
        result, seen = [], set()
        for action in actions:
            key = action.get("key") if isinstance(action, dict) else None
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,127}", key) or key in seen:
                raise ProviderError("供应商卡片操作无效")
            seen.add(key)
            label = self._public_message(provider_id, action.get("label"))
            if not label.strip(): raise ProviderError("供应商卡片操作无效")
            item = {"key": key, "label": label, "hint": self._public_message(provider_id, action.get("hint", ""))}
            if action.get("url"): item["url"] = self._public_url(provider_id, action["url"])
            result.append(item)
        return result

    def _card_result(self, provider_id, result):
        if not isinstance(result, dict): raise ProviderError("供应商卡片信息无效")
        public = {"message": self._public_message(provider_id, result.get("message", ""))}
        if "refreshModels" in result and not isinstance(result["refreshModels"], bool):
            raise ProviderError("供应商卡片信息无效")
        public["refreshModels"] = result.get("refreshModels", False)
        if result.get("url"): public["url"] = self._public_url(provider_id, result["url"])
        return public

    @Slot(str, object, object)
    def _progress(self, provider_id, token, event):
        if self.closed or self._client_tokens.get(provider_id) is not token: return
        try:
            public = self._card_result(provider_id, event)
            if public["message"]:
                self.status[provider_id] = public["message"]
                self._emit_activity(provider_id)
            self.accountDetailsChanged.emit(provider_id)
            if public["refreshModels"]:
                self._pending_refresh[provider_id] = public["message"]
                self._drain_refresh(provider_id)
        except (ProviderError, OSError, ValueError):
            # Background events never open URLs or expose invalid plugin output.
            return

    def _drain_refresh(self, provider_id):
        with self.lock:
            if self.closed or provider_id not in self._pending_refresh or self._account_in_use(provider_id):
                return
            message = self._pending_refresh.pop(provider_id)
            self._submit(provider_id, "refresh", lambda client: {
                "models": client.list_models(refresh=True), "message": message})

    @Slot()
    def _drain_pending_refresh(self):
        if self.closed: return
        for provider_id in list(self._pending_refresh): self._drain_refresh(provider_id)

    def _activity(self, record):
        identifier = record["id"]
        cancel = self._login_cancels.get(identifier)
        return {"busy": identifier in self.busy,
                "status": self.status.get(identifier, record.get("accountLabel", "尚未登录")),
                "loginCancellable": cancel is not None and not cancel.is_set()}

    def _sync_chat_accounts(self):
        self._chat_accounts.sync([
            {"id": p["id"], "name": p["name"], "pluginId": p.get("pluginId", ""),
             "accountLabel": p.get("accountLabel", ""), **self._activity(p)}
            for p in self.c.store.data["providers"]
            if p["api"] == "plugin" and (not is_generation_plugin(p) or is_embedding_plugin(p))
        ])

    def _emit_activity(self, provider_id):
        activity = self.accountActivity(provider_id)
        if activity:
            self._chat_accounts.update_activity(provider_id, activity)
            self.accountActivityChanged.emit(provider_id)

    @Slot(str, result="QVariantMap")
    def accountActivity(self, provider_id):
        try:
            return self._activity(self._record(provider_id))
        except ProviderError:
            return {}

    @Property(QObject, constant=True)
    def chatAccounts(self):
        return self._chat_accounts

    @Property(int, notify=changed)
    def chatAccountCount(self):
        return self._chat_accounts.rowCount()

    @Property(QObject, constant=True)
    def filteredChatAccounts(self):
        return self._filtered_accounts

    @Slot(str)
    def filterChatAccounts(self, query):
        self._filtered_accounts.setFilterFixedString(query.strip())

    @Slot(str, str, result=bool)
    def renameAccount(self, provider_id, name):
        try:
            record = self._record(provider_id)
            name = name.strip()
            if not name or len(name) > 100 or any(ord(char) < 32 for char in name):
                raise ProviderError("账号名称无效")
            if name == record["name"]:
                return True
            if any(p["id"] != provider_id and p.get("pluginId") == record["pluginId"]
                   and p["name"].casefold() == name.casefold() for p in self.c.store.data["providers"]):
                raise ProviderError("账号名称已存在")
            previous = record["name"]
            record["name"] = name
            try:
                self.c.store.save()
            except (OSError, RuntimeError):
                record["name"] = previous
                raise
            self._notify(save=False, restart=False)
            return True
        except (OSError, RuntimeError, ValueError) as exc:
            self.c.toast.emit(str(exc))
            return False

    @Property("QVariantList", notify=changed)
    def rows(self):
        rows = [self._account_row(record) for record in self.c.store.data["providers"] if record["api"] == "plugin"]
        for row in rows:
            if "generationModels" in row:
                # Preserve the management API's model lookup for older clients.
                models = dict.fromkeys(model for ids in row["generationModels"].values() for model in ids)
                row["models"] = [{"upstream": model, "alias": model} for model in models]
        return rows

    @Property("QVariantList", notify=changed)
    def chatRows(self):
        return [self._account_row(record) for record in self.c.store.data["providers"]
                if record["api"] == "plugin" and (not is_generation_plugin(record) or is_embedding_plugin(record))]

    @Slot(str, result="QVariantList")
    def accountRows(self, provider_id):
        try:
            return [self._account_row(self._record(provider_id))]
        except ProviderError:
            return []

    @Slot(str)
    def loadSavedLogin(self, provider_id):
        try:
            self._secrets(provider_id).get("credentials", {})
        except (OSError, ValueError, RuntimeError):
            self.c.toast.emit("无法读取已保存的登录信息，请检查系统钥匙串")
        else:
            self.accountDetailsChanged.emit(provider_id)

    def _account_row(self, record):
        identifier = record["id"]
        row = {"id": identifier, "name": record["name"], "version": record["pluginVersion"], "description": "",
               "models": copy.deepcopy(record["models"]), "fields": [], "cardFields": [], "cardActions": [],
               "cardStatus": "", **self._activity(record)}
        if is_generation_plugin(record) and not is_embedding_plugin(record):
            row["generationModels"] = {kind: provider_models(record, kind)
                                       for kind in record.get("generationCapabilities", [])}
        try:
            manifest = self._manifest(record)
            row["description"] = manifest.get("description", "")
            row["cardFields"] = self._card_fields(identifier)
            row["cardActions"] = self._card_actions(identifier)
            client = self.clients.get(identifier)
            if record.get("localCapability") == "speech-qwen3" and self._managed_generation:
                assets = self._managed_generation.assets
                installed = [name for key, name in (('qwen3-tts-base', 'Base'), ('qwen3-tts-custom', 'CustomVoice'),
                                                    (bangdream.ASSET, 'BanG Dream!')) if assets.paths(key)]
                if assets.paths("qwen3-tts-tokenizer") and installed:
                    row["cardStatus"] = "Qwen3-TTS · " + " + ".join(installed)
                else:
                    row["cardStatus"] = "请在本地能力管理中准备 Qwen3-TTS 权重"
                return row
            if client:
                row["cardStatus"] = self._public_message(identifier, client.card_status())
            fields = manifest.get("auth", {}).get("fields", [])
            if not fields:
                return row
            vault = self._secrets(identifier)
            row["loginLocked"] = vault.needs_unlock()
            values = {} if row["loginLocked"] else vault.get("credentials", {})
            for field in fields:
                row["fields"].append({**field, "secret": bool(field.get("secret")),
                    "value": "" if field.get("secret") else values.get(field["key"], ""),
                    "hasValue": bool(values.get(field["key"]))})
        except (OSError, ValueError, RuntimeError):
            row["status"] = "包或凭据不可用，请检查系统密钥环或重新登录"
        return row

    def _submit(self, provider_id, action, function, sensitive=None, *, background=False):
        cancel = threading.Event() if action == "login" else None
        with self.lock:
            self._idle(provider_id)
            self.busy.add(provider_id)
            if cancel is not None: self._login_cancels[provider_id] = cancel
        self.status[provider_id] = {"login": "正在登录…", "card-secret": "正在保存密钥并刷新模型…", "card-action": "正在执行供应商操作…"}.get(action, "正在刷新模型…")
        self.changed.emit()
        def work():
            client = None
            def cancelled():
                return cancel is not None and (cancel.is_set() or (client is not None and client.context.cancelled.is_set()))
            try:
                with self._lease(provider_id, management=True) as client:
                    if cancel is None:
                        result = function(client)
                    else:
                        previous = client.context.report_status
                        last_report = float("-inf")
                        def report(message):
                            nonlocal last_report
                            now = time.monotonic()
                            if now - last_report >= 0.1 and not cancelled():
                                last_report = now
                                self.loginProgress.emit(provider_id, cancel, self._public_message(provider_id, message, sensitive))
                        client.context.report_status = report
                        try:
                            with request_scope(cancel):
                                result = {} if cancelled() else function(client)
                        finally:
                            client.context.report_status = previous
                    result = {} if cancelled() else self._management_result(provider_id, result, sensitive)
                payload = {"cancelled": True} if cancelled() else {"action": action, "result": result}
            except ProviderError as exc:
                # Include every protected field and newly submitted, not-yet-saved values.
                payload = {"cancelled": True} if cancelled() else {"error": self._public_error(provider_id, exc, sensitive)}
                if cancelled() and client is not None and client.context.cancelled.is_set():
                    payload["message"] = self._public_error(provider_id, exc, sensitive)
            except Exception:
                payload = {"cancelled": True} if cancelled() else {"error": "供应商操作失败，请检查插件配置、依赖与网络"}
            if background:
                payload['background'] = True
            if not self.closed: self.finished.emit(provider_id, payload)
        threading.Thread(target=work, daemon=True).start()

    @Slot(str, object, str)
    def _login_progress(self, provider_id, cancel, message):
        if self.closed or self._login_cancels.get(provider_id) is not cancel or cancel.is_set(): return
        self.status[provider_id] = message
        self._emit_activity(provider_id)

    @Slot(str, result=bool)
    def cancelLogin(self, provider_id):
        cancel = self._login_cancels.get(provider_id)
        if cancel is None or cancel.is_set(): return False
        cancel.set()
        self.status[provider_id] = "正在取消登录…"
        self.changed.emit()
        return True

    @Slot(str, result=bool)
    def importZip(self, url):
        return bool(self._import_zip(url))

    @Slot(str, result=str)
    @Slot(str, bool, result=str)
    def importChatZip(self, url, allow_embedding=True):
        return self._import_zip(url, chat_only=True, allow_embedding=allow_embedding)

    @Slot(str, str, result=str)
    def importGenerationZip(self, url, kind):
        return self._import_zip(url, kind)

    def _import_zip(self, url, kind=None, *, chat_only=False, allow_embedding=True,
                    expected=None, local_capability='', display_name='', upgrade_account='', background=False,
                    owner=None):
        staging = self.root / "staging" / uuid.uuid4().hex
        self._import_error = {}
        try:
            path = QUrl(url).toLocalFile()
            if not path: raise ProviderError("请选择本机 ZIP 文件")
            manifest, _, schema = unpack_package(path, staging)
            if expected is not None and (manifest['id'], manifest['version']) != expected:
                raise ProviderError('本地能力中的供应商标识或版本与 ZIP 不一致')
            if chat_only and manifest['generationCapabilities']:
                if not allow_embedding:
                    raise ProviderError("请选择支持聊天的供应商 ZIP")
                if manifest['generationCapabilities'] != ['embedding']:
                    raise ProviderError("请在对应的多模态设置中导入此供应商 ZIP")
            if kind is not None and kind not in manifest['generationCapabilities']:
                raise ProviderError("这个 ZIP 不支持当前的多模态类型")
            destination = self.root / "packages" / manifest["id"] / manifest["version"]
            with self.lock:
                exists = destination.exists()
                if exists:
                    def digest(folder):
                        return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                                for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
                    if digest(destination) != digest(staging): raise ProviderError("该插件版本已安装但内容不同；请先卸载插件，再安装修正版")
                installed = not exists
                previous = self.c.store.data["providers"]
                upgrade = None
                if upgrade_account:
                    upgrade = self._record(upgrade_account)
                    if (not local_capability or expected is None or upgrade['pluginId'] != manifest['id']
                            or _version(upgrade['pluginVersion']) >= _version(manifest['version'])):
                        raise ProviderError('当前供应商账号无法升级到这个版本')
                    self._idle(upgrade_account, owner=owner)
                    config = self._config_path(upgrade_account)
                    if config.exists():
                        validate_config(json.loads(config.read_text(encoding='utf-8')), schema)
                try:
                    if installed:
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        staging.rename(destination)
                    default = upgrade or next((row for row in previous if local_capability
                                    and row['id'] == 'bundled-' + manifest['id']
                                    and row.get('pluginVersion') == manifest['version']
                                    and not row.get('accountLabel') and not row.get('generationModelLists')
                                    and not any(self._secrets(row['id']).get('credentials', {}).values())
                                    and not any(cfg['providerId'] == row['id']
                                                for cfg in self.c.store.data['multimodal'].values())), None)
                    record = dict(default) if default else self._create_account(manifest, display_name)
                    if upgrade:
                        self._invalidate(upgrade_account)
                        record["models"] = copy.deepcopy(record.get("models", []))
                        reset_route(record)
                        record['pluginVersion'] = manifest['version']
                        if display_name and upgrade['name'] == manifest['name']:
                            names = {row['name'].casefold() for row in previous if row is not upgrade
                                     and row.get('pluginId') == manifest['id']}
                            record['name'] = self._available_account_name(display_name, names)
                        if 'image' in manifest['generationCapabilities'] and (instructions := image_prompt_instructions(manifest)):
                            record.setdefault('imagePromptInstructions', instructions)
                    if local_capability:
                        record['localCapability'] = local_capability
                    self.c.store.data["providers"] = (
                        [record if row is default else row for row in previous] if default else previous + [record])
                    self.c.store.save()
                except Exception:
                    self.c.store.data["providers"] = previous
                    if installed and destination.exists() and not staging.exists():
                        destination.rename(staging)
                    raise
                self._notify(save=False, restart=False)
            if local_capability:
                return record['id']
            if kind is None and is_generation_plugin(record) and not is_embedding_plugin(record):
                self.c.toast.emit("供应商已导入，请在对应的多模态设置中登录并刷新模型")
            else:
                self.c.toast.emit("供应商已导入，请在当前页面登录并刷新模型")
            return record["id"]
        except Exception as exc:
            self._import_error = {"message": str(exc) if isinstance(exc, ProviderError) else "无法导入供应商包，请检查 ZIP 和 manifest.json"}
            if isinstance(exc, PackageValidationError):
                self._import_error.update(entry=exc.entry, rule=exc.rule, detail=exc.detail, conflict=exc.conflict)
            self.changed.emit()
            if not background: self.c.toast.emit("供应商导入失败，请查看错误详情")
            return ""
        finally:
            if not staging.is_symlink() and staging.resolve().parent == (self.root / "staging").resolve():
                shutil.rmtree(staging, ignore_errors=True)

    @Slot(str, str, result=bool)
    def login(self, provider_id, raw, *, background=False):
        try:
            manifest = self._manifest(self._record(provider_id))
            submitted = json.loads(raw)
            saved = self._secrets(provider_id).get("credentials", {})
            fields = manifest.get("auth", {}).get("fields", [])
            changed_identity = any(not f.get("secret") and str(submitted.get(f["key"], "")) != saved.get(f["key"], "") for f in fields)
            credentials = {}
            for field in fields:
                key = field["key"]
                value = str(submitted.get(key, ""))
                if not value and field.get("secret") and not changed_identity: value = saved.get(key, "")
                if field.get("required", True) and not value: raise ProviderError("请填写" + field["label"])
                credentials[key] = value
            def authenticate(client):
                details = client.authenticate(credentials) or {}
                if client.context.request_cancelled.is_set() or client.context.cancelled.is_set(): return {}
                models = client.list_models(refresh=True)
                if client.context.request_cancelled.is_set() or client.context.cancelled.is_set(): return {}
                self._secrets(provider_id).set("credentials", credentials)
                return {"models": models, "label": details.get("label", "已登录")}
            self._submit(provider_id, "login", authenticate,
                         {f["key"]: credentials[f["key"]] for f in fields if f.get("secret")}, background=background)
            return True
        except (ValueError, RuntimeError, OSError) as exc:
            if not background: self.c.toast.emit(str(exc))
            return False

    @Slot(str, result=bool)
    def refreshModels(self, provider_id):
        try:
            self._submit(provider_id, "refresh", lambda client: {"models": client.list_models(refresh=True)})
            return True
        except (ProviderError, OSError) as exc:
            self.c.toast.emit(str(exc))
            return False

    @Slot(str, str, str, result=bool)
    def saveCardSecret(self, provider_id, key, value):
        try:
            self._record(provider_id)
            if key not in {field["key"] for field in self._card_fields(provider_id)}:
                raise ProviderError("供应商额外字段不可用")
            if not value.strip(): raise ProviderError("请输入密钥")
            if len(value) > 65536: raise ProviderError("密钥内容过长")
            def update(client):
                details = client.set_card_secret(key, value) or {}
                return {"models": client.list_models(refresh=True), "message": details.get("message", "")}
            self._submit(provider_id, "card-secret", update, value)
            return True
        except (ProviderError, ValueError, OSError) as exc:
            self.c.toast.emit(self._public_error(provider_id, exc, value))
            return False

    @Slot(str, str, result=bool)
    def cardAction(self, provider_id, key):
        try:
            self._record(provider_id)
            if key not in {item["key"] for item in self._card_actions(provider_id)}:
                raise ProviderError("供应商卡片操作不可用")
            def execute(client):
                result = self._card_result(provider_id, client.card_action(key))
                if result.pop("refreshModels"): result["models"] = client.list_models(refresh=True)
                return result
            self._submit(provider_id, "card-action", execute)
            return True
        except (ProviderError, ValueError, OSError) as exc:
            self.c.toast.emit(self._public_error(provider_id, exc))
            return False

    def context_limits(self, provider_id, upstream):
        with self._lease(provider_id) as client:
            lookup = getattr(client, "context_limits", None)
            limits = provider_limits(lookup(upstream)) if callable(lookup) else {}
            if limits:
                return limits
            return next((provider_limits(m) for m in client.list_models(refresh=True)
                         if isinstance(m, dict) and (m.get("id") or m.get("upstream")) == upstream), {})

    def _models(self, record, rows):
        if not isinstance(rows, list) or len(rows) > 2000: raise ProviderError("供应商返回的模型列表无效")
        previous = {m["upstream"]: m for m in record["models"]}
        taken = {m["alias"] for p in self.c.store.data["providers"] if p["id"] != record["id"] for m in p["models"]}
        models, ids = [], set()
        for row in rows:
            if not isinstance(row, dict): raise ProviderError("供应商模型条目必须为对象")
            upstream = row.get("id") or row.get("upstream")
            if not isinstance(upstream, str) or not upstream.strip() or upstream in ids: raise ProviderError("模型 ID 缺失或重复")
            ids.add(upstream)
            old = previous.get(upstream, {})
            alias = old.get("alias", upstream)
            if alias in taken: alias = record["id"][:8] + "/" + upstream
            if alias in taken or any(c.isspace() for c in alias): raise ProviderError("供应商模型别名无效")
            taken.add(alias)
            metadata = {"upstream": upstream, "hidden": old.get("hidden", False)}
            for key in ("providerContextWindow", "contextDetection"):
                if key in old:
                    metadata[key] = copy.deepcopy(old[key])
            record_limits(metadata, provider_limits(row), "plugin")
            reported = metadata.get("providerContextWindow")
            sources = {}
            for key, automatic in (("contextWindow", "contextWindowAuto"), ("vision", "visionAuto")):
                sources[key + "Source"] = "auto"
                if key == "contextWindow" and reported is not None:
                    sources[key + "Source"] = "provider"
                if key in row and key != "contextWindow":
                    metadata.update({key: row[key], automatic: False})
                    sources[key + "Source"] = "provider"
                if old.get(automatic) is False and old.get(key + "Source") != "provider":
                    metadata.update({key: old[key], automatic: False})
                    sources[key + "Source"] = "custom"
            reasoning = normalize_reasoning({}, old)
            declared = metadata_levels(row)
            if declared is not None:
                reasoning['reasoningDetection'] = {'state': 'known', 'source': 'metadata', 'levels': list(declared), 'verified': True}
                if reasoning['reasoningLevelsAuto']:
                    reasoning['reasoningLevels'] = list(declared)
            elif reasoning['reasoningLevelsAuto']:
                reasoning['reasoningDetection']['state'] = 'unknown'
            metadata.update(reasoning)
            models.append({"upstream": upstream, "alias": alias, **normalize_model(metadata), **sources})
        return models

    @staticmethod
    def modelSettings(row, previous=None):
        previous = previous or {}
        # Older plugin editors submit the full provider record with only the
        # numeric field edited. New editors explicitly send the automatic bit.
        if (row.get("contextWindowSource") == "provider" and row.get("contextWindowAuto")
                and row.get("contextWindow") != previous.get("contextWindow")):
            row = {**row, "contextWindowAuto": False}
        result = normalize_model(row, previous)
        for key, automatic in (("contextWindow", "contextWindowAuto"), ("vision", "visionAuto")):
            unchanged = result[key] == previous.get(key) and result[automatic] == previous.get(automatic)
            result[key + "Source"] = previous.get(key + "Source", "custom") if unchanged else ("auto" if result[automatic] else "custom")
        return result

    @Slot(str, object)
    def _finished(self, provider_id, payload):
        if self.closed: return
        background = payload.get('background', False)
        with self.lock: self.busy.discard(provider_id)
        cancel = self._login_cancels.pop(provider_id, None)
        if payload.get("cancelled") or (cancel is not None and cancel.is_set()):
            client = self.clients.get(provider_id)
            if client is not None and client.context.cancelled.is_set(): self._invalidate(provider_id)
            self.status[provider_id] = payload.get("message") or "登录已取消"
            self.changed.emit()
            return
        if "error" in payload:
            self.status[provider_id] = payload["error"]
            self.changed.emit()
            if not background: self.c.toast.emit(payload["error"])
            self._drain_refresh(provider_id)
            return
        try:
            record = self._record(provider_id)
            result = payload["result"]
            if cancel is not None or ("label" in result and result["label"] != record.get("accountLabel")):
                reset_route(record)
            if "models" in result:
                if is_generation_plugin(record) and not is_embedding_plugin(record):
                    rows = result["models"]
                    if not isinstance(rows, list):
                        raise ProviderError("供应商返回的模型列表无效")
                    record["generationModels"] = model_ids(
                        [row.get("id") or row.get("upstream") if isinstance(row, dict) else None for row in rows],
                        limit=2000)
                else:
                    record["models"] = self._models(record, result["models"])
            if "label" in result: record["accountLabel"] = result["label"]
            self.status[provider_id] = result.get("message") or record.get("accountLabel", "已连接")
            if "models" in result:
                self.repair_selection(provider_id)
                self._notify(restart=not background)
                if (not is_generation_plugin(record) and self.c.store.data.get("selectedProvider") == provider_id
                        and hasattr(self.c, '_reasoning_discovery')):
                    self.c._reasoning_discovery.ensure(provider_id, self.c.store.data["selectedModel"])
            else: self.changed.emit()
            if result.get("url"): QDesktopServices.openUrl(QUrl(self._public_url(provider_id, result["url"])))
            if not background:
                self.c.toast.emit(result.get("message") or ("供应商操作已完成" if payload["action"] == "card-action" else "可用模型已更新"))
        except (ProviderError, ValueError, OSError) as exc:
            payload["error"] = str(exc)
            self.status[provider_id] = str(exc)
            self.changed.emit()
            if not background: self.c.toast.emit(str(exc))
        self._drain_refresh(provider_id)

    def repair_selection(self, preferred=""):
        data = self.c.store.data
        repair_correction_selection(data)
        usable = [(p["id"], m["alias"]) for p in data["providers"]
                  if p["api"] != "internal" and not is_generation_plugin(p)
                  for m in p["models"] if m.get("hidden") is not True]
        current = data["selectedProvider"], data["selectedModel"]
        if current in usable:
            return
        preferred = preferred or current[0]
        provider, model = next((row for row in usable if row[0] == preferred), next(iter(usable), ("", "")))
        data.update(selectedProvider=provider, selectedModel=model)

    @Slot(str, result=str)
    def configJson(self, provider_id):
        try:
            _, (_, defaults, _) = self._package(self._record(provider_id))
            path = self._config_path(provider_id)
            return json.dumps(json.loads(path.read_text(encoding="utf-8")) if path.exists() else defaults, ensure_ascii=False, indent=2)
        except (OSError, ValueError, ProviderError): return "{}"

    @Slot(str, str, result=bool)
    def saveConfig(self, provider_id, raw):
        try:
            with self.lock:
                self._idle(provider_id)
                _, (_, _, schema) = self._package(self._record(provider_id))
                config = json.loads(raw)
                validate_config(config, schema)
                path = self._config_path(provider_id)
                path.parent.mkdir(parents=True, exist_ok=True)
                temp = path.with_suffix(".tmp")
                temp.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
                temp.replace(path)
                self._invalidate(provider_id)
                self._secrets(provider_id).clear(keep_credentials=True)
                reset_route(self._record(provider_id))
                self.c.store.save()
                self.status[provider_id] = "配置已更新，请重新登录"
                self.changed.emit()
            self.c.toast.emit("插件配置已保存，请重新登录以应用")
            return True
        except (RuntimeError, ValueError, OSError) as exc:
            self.c.toast.emit(str(exc))
            return False

    @Slot(str, str, result=bool)
    def saveModels(self, provider_id, raw):
        try:
            with self.lock:
                self._idle(provider_id)
                record = self._record(provider_id)
                if is_generation_plugin(record):
                    raise ProviderError("此供应商仅支持对应的多模态功能")
                rows = json.loads(raw)
                ids = {m["upstream"] for m in record["models"]}
                if len(rows) != len(ids) or {r["upstream"] for r in rows} != ids: raise ProviderError("请通过刷新获取模型 ID")
                taken = {m["alias"] for p in self.c.store.data["providers"] if p["id"] != provider_id for m in p["models"]}
                previous = {m["upstream"]: m for m in record["models"]}
                models = []
                for row in rows:
                    alias = row["alias"].strip() or row["upstream"]
                    if not alias or alias in taken or any(c.isspace() for c in alias): raise ProviderError("别名不能重复或包含空白")
                    taken.add(alias)
                    models.append({"upstream": row["upstream"], "alias": alias, **self.modelSettings(row, previous.get(row["upstream"]))})
                record["models"] = models
                self.repair_selection(provider_id)
                self._notify()
            self.c.toast.emit("模型设置已保存")
            return True
        except (ProviderError, ValueError, KeyError, TypeError, OSError) as exc:
            self.c.toast.emit(str(exc))
            return False

    @Slot(str, str, str, result=bool)
    def saveGenerationModels(self, provider_id, kind, raw, *, background=False, owner=None):
        try:
            value = json.loads(raw)
            models = model_ids(value.get('models') if isinstance(value, dict) else value)
            edits = value.get('speechVoiceLists', {}) if kind == 'speech' and isinstance(value, dict) else {}
            with self.lock:
                self._idle(provider_id, owner=owner)
                record = self._record(provider_id)
                if kind not in record.get('generationCapabilities', []):
                    raise ProviderError('这个 ZIP 不支持当前的多模态类型')
                data = self.c.store.data
                previous = data['providers']
                previous_settings = data['multimodal']
                overrides = {**record.get('generationModelLists', {}), kind: models}
                replacement = {**record, 'generationModelLists': overrides}
                if kind == 'speech':
                    replacement['speechVoiceLists'] = update_speech_voices(record, edits, models)
                if kind == 'image' and isinstance(value, dict) and 'imagePromptInstructions' in value:
                    replacement['imagePromptInstructions'] = validate_image_prompt_instructions(value['imagePromptInstructions'])
                row = previous_settings[kind]
                if row['providerId'] == provider_id and row['model'] not in models:
                    data['multimodal'] = {**previous_settings, kind: {**row, 'providerId': '', 'model': ''}}
                elif edits:
                    data['multimodal'] = {**previous_settings, kind: repair_edited_voice(row, replacement, edits)}
                data['providers'] = [replacement if p['id'] == provider_id else p for p in previous]
                try:
                    self.c.store.save()
                except (OSError, RuntimeError):
                    data['providers'] = previous
                    data['multimodal'] = previous_settings
                    raise
                self._notify(save=False, restart=not background)
            if not background: self.c.toast.emit('模型设置已保存')
            return True
        except (ValueError, RuntimeError, OSError) as error:
            if not background: self.c.toast.emit(str(error))
            return False

    @Slot(str)
    def remove(self, provider_id, *, owner=None):
        try:
            with self.lock:
                self._idle(provider_id, owner=owner)
                data = self.c.store.data
                previous = data["providers"]
                selection = {key: data[key] for key in ("selectedProvider", "selectedModel", "multimodal") if key in data}
                record = self._record(provider_id)
                self._invalidate(provider_id)
                secrets = self._secrets(provider_id)
                data["providers"] = [p for p in previous if p["id"] != provider_id]
                try:
                    if "multimodal" in selection:
                        data["multimodal"] = clear_selections(selection["multimodal"], {provider_id},
                                                            disable_tools={provider_id} if record.get('localCapability') else ())
                    self.repair_selection()
                    self.c.store.save()
                except Exception:
                    data["providers"] = previous
                    data.update(selection)
                    raise
                secrets.clear()
                with self._metadata_lock:
                    self._secret_stores.pop(provider_id, None)
                self._client_locks.pop(provider_id, None)
                self.status.pop(provider_id, None)
                self.leases.pop(provider_id, None)
                self._revoke_generation_context(provider_id)
                self._notify(save=False)
        except (RuntimeError, OSError) as exc: self.c.toast.emit(str(exc))

    @Slot(str, str, result=bool)
    def uninstall(self, plugin_id, version, *, owner=None):
        try:
            with self.lock:
                path = self.require_package(plugin_id, version)
                accounts = self._accounts(plugin_id, version)
                for account in accounts: self._idle(account["id"], owner=owner)
                data = self.c.store.data
                previous = data["providers"]
                selection = {key: data[key] for key in ("selectedProvider", "selectedModel", "multimodal") if key in data}
                previous_bundles = copy.deepcopy(data.get("bundledProviders"))
                secrets = [self._secrets(p["id"]) for p in accounts]
                for account in accounts: self._invalidate(account["id"])
                retired = self._retire_package(path)
                data["providers"] = [p for p in previous if p not in accounts]
                try:
                    if "multimodal" in selection:
                        data["multimodal"] = clear_selections(selection["multimodal"], {p["id"] for p in accounts},
                                                            disable_tools={p["id"] for p in accounts if p.get('localCapability')})
                    self.bundled.mark_uninstalled(plugin_id, version)
                    self.repair_selection()
                    self.c.store.save()
                except Exception:
                    data["providers"] = previous
                    data.update(selection)
                    if previous_bundles is None: data.pop("bundledProviders", None)
                    else: data["bundledProviders"] = previous_bundles
                    if retired: retired.rename(path)
                    raise
                self._forget_package(path)
                for vault in secrets: vault.clear()
                with self._metadata_lock:
                    for account in accounts:
                        identifier = account["id"]
                        self._secret_stores.pop(identifier, None)
                        self._client_locks.pop(identifier, None)
                        self.status.pop(identifier, None)
                        self.leases.pop(identifier, None)
                        self._revoke_generation_context(identifier)
                self._clean_retired(retired)
                self._notify(save=False)
            self.c.toast.emit("插件已卸载，可以重新安装")
            return True
        except (ProviderError, OSError) as exc:
            self.c.toast.emit(str(exc))
            return False

    @Slot(str, str, result=bool)
    def exportResource(self, kind, url):
        names = {"sdk": "umeko-provider-sdk-0.2.1.zip", "skill": "develop-umeko-provider.zip"}
        try:
            if kind not in names: raise ProviderError("未知开发资源")
            source = self.c.root / "provider-resources" / names[kind]
            if not source.exists(): source = self.c.root / "build/provider-resources" / names[kind]
            target = QUrl(url).toLocalFile()
            if not target: raise ProviderError("请选择本机保存位置")
            shutil.copyfile(source, target)
            self.c.toast.emit("开发资源已导出")
            return True
        except (ProviderError, OSError) as exc:
            self.c.toast.emit(str(exc) if isinstance(exc, ProviderError) else "开发资源导出失败，请检查保存位置或重新构建资源")
            return False

    @Slot(str, result=str)
    def resourceFile(self, kind):
        name = "umeko-provider-sdk-0.2.1.zip" if kind == "sdk" else "develop-umeko-provider.zip"
        folder = QStandardPaths.writableLocation(QStandardPaths.DownloadLocation) or str(Path.home())
        return QUrl.fromLocalFile(str(Path(folder) / name)).toString()

    def close(self):
        with self.lock:
            self.closed = True
            self._client_tokens.clear()
            self._client_plugins.clear()
            self._pending_refresh.clear()
            for cancel in self._login_cancels.values(): cancel.set()
            for client in self.clients.values(): client.close()
            self.clients.clear()
            with self._metadata_lock:
                self._secret_stores.clear()
                self._manifest_cache.clear()
