"""Local preferences and Windows DPAPI protected secrets. No network access."""
from __future__ import annotations

import base64
import copy
from .compaction_policy import DEFAULTS as COMPACTION_DEFAULTS
import ctypes
import json
import logging
import re
import math
import os
import shutil
import hashlib
import tempfile
import threading
import time
import uuid
import sys
from pathlib import Path
from ctypes import wintypes
from .platform_support import data_directory, legacy_data_directory, migrate_profile, normalize_projects
from .data_location import DataLocation, resolve_data_location
from . import mac_credentials
from .credentials import StoredSecret
from .api_keys import make_key
from PySide6.QtCore import QLocale
from .desktop_preferences import DEFAULTS as DESKTOP_DEFAULTS, normalize as desktop_settings
from .multimodal_settings import DEFAULTS as MULTIMODAL_DEFAULTS, normalize as multimodal_settings
from .multimodal_settings import migrate_generation_providers
from .auxiliary_vision import DEFAULTS as VISION_DEFAULTS, normalize as vision_settings


class Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def protect(value: str, decrypt: bool = False, account: str = "") -> str:
    if not value:
        return ""
    if os.name != "nt":
        return keyring_protect(value, decrypt, account)
    raw = base64.b64decode(value) if decrypt else value.encode("utf-8")
    buf = ctypes.create_string_buffer(raw)
    source = Blob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    dest = Blob()
    if decrypt:
        ok = ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(dest))
    else:
        ok = ctypes.windll.crypt32.CryptProtectData(ctypes.byref(source), "Umeko", None, None, None, 1, ctypes.byref(dest))
    if not ok:
        raise OSError("Windows 凭据保护失败")
    try:
        result = ctypes.string_at(dest.pbData, dest.cbData)
        return result.decode("utf-8") if decrypt else base64.b64encode(result).decode("ascii")
    finally:
        ctypes.windll.kernel32.LocalFree(dest.pbData)


def _secure_keyring():
    import keyring
    backend = keyring.get_keyring()
    candidates = getattr(backend, "backends", [backend])
    secure = next((item for item in candidates if type(item).__module__ in (
        "keyring.backends.macOS", "keyring.backends.SecretService", "keyring.backends.kwallet") and item.priority > 0), None)
    if secure is None:
        raise RuntimeError("需要可用且已解锁的系统密钥环（macOS Keychain、Secret Service 或 KWallet）")
    return secure


def keyring_protect(value, decrypt=False, account=""):
    secure = _secure_keyring()
    if sys.platform == "darwin" and type(secure).__module__ == "keyring.backends.macOS":
        return mac_credentials.protect(secure, value, decrypt, account)
    if decrypt:
        if not value.startswith("keyring:"):
            raise RuntimeError("凭据不属于此平台，请在设置中重新输入")
        result = secure.get_password("umeko-desktop", value[8:])
        if result is None:
            raise RuntimeError("系统密钥环中缺少凭据，请检查密钥环或重新配置")
        return result
    account = account or uuid.uuid4().hex
    secure.set_password("umeko-desktop", account, value)
    return "keyring:" + account


def _load_secret(name, token):
    if not isinstance(token, str) or not token:
        return ""
    if token.startswith("macvault:"):
        return StoredSecret(name, token)
    if sys.platform == "darwin" and token.startswith("keyring:"):
        try:
            backend = _secure_keyring()
        except (ImportError, RuntimeError):
            return StoredSecret(name, token)
        if type(backend).__module__ == "keyring.backends.macOS":
            return StoredSecret(name, token)
    return protect(token, True)


LOG = logging.getLogger("umeko.settings")
_MISSING = object()
# Store instances may share a profile. Windows readers can block replacement
# while their file handle is open, even when writers use distinct temp files.
_SETTINGS_LOCK = threading.RLock()
_SESSIONS_LOCK = threading.Lock()


def _retry_windows_lock(operation, *args, **kwargs):
    # Match the short AV/indexer retry window used by pet_packs.
    for attempt in range(5):
        try:
            return operation(*args, **kwargs)
        except PermissionError:
            if os.name != "nt" or attempt == 4:
                raise
            time.sleep(0.05)


def _write_atomic(path: Path, text: str):
    payload = text.encode("utf-8")
    stream = tempfile.NamedTemporaryFile(
        mode="wb", dir=path.parent, prefix=path.name + ".", suffix=".tmp", delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        _retry_windows_lock(temporary.replace, path)
    except BaseException:
        try:
            _retry_windows_lock(temporary.unlink, missing_ok=True)
        except OSError:
            LOG.warning("Could not remove temporary file %s", temporary)
        raise


def merge_external(base, ours, theirs):
    """Three-way merge of settings: keep in-memory edits, take every field that
    was edited outside the app since the last read or write (disk wins)."""
    if not (isinstance(ours, dict) and isinstance(theirs, dict)):
        return copy.deepcopy(theirs)
    base = base if isinstance(base, dict) else {}
    result = copy.deepcopy(ours)
    for key in set(base) | set(theirs):
        if key not in theirs:
            result.pop(key, None)
        elif base.get(key, _MISSING) != theirs[key]:
            result[key] = merge_external(base.get(key), ours[key], theirs[key]) if key in ours else copy.deepcopy(theirs[key])
    return result


def _assign(container, key, value):
    """Replace a value in place so live references (for example the proxy key
    list) keep pointing at the current settings."""
    current = container.get(key, _MISSING)
    if isinstance(current, dict) and isinstance(value, dict):
        for name in list(current):
            if name not in value:
                del current[name]
        for name, item in value.items():
            _assign(current, name, item)
    elif isinstance(current, list) and isinstance(value, list):
        current[:] = value
    else:
        container[key] = value


def trusted_direct_widgets(value):
    if not isinstance(value, list):
        LOG.warning('Ignoring non-list trustedDirectImWidgets')
        return []
    return list(dict.fromkeys(item for item in value if isinstance(item, str)
                              and re.fullmatch(r'[a-z0-9][a-z0-9-]{0,63}', item)))


DEFAULTS = {
    "trustedDirectImWidgets": [],
    "projects": [], "activeProject": "", "removedProjects": [], "sessionMeta": {},
    "fontFamily": "",
    "employeeId": "", "password": "", "workspace": "", "dark": False, "theme": "white", "themeVariant": "", "themeRepositories": [], "character": "yanami", "previousCharacter": "yanami",
    "selectedProvider": "", "selectedModel": "", "selectedModelGroup": False,
    "modelGroup": {"enabled": False, "members": [], "routing": "failover"},
    "providers": [],
    "multimodal": MULTIMODAL_DEFAULTS,
    "auxiliaryVision": VISION_DEFAULTS,
    "desktop": DESKTOP_DEFAULTS,
    "agent": {"compaction": dict(COMPACTION_DEFAULTS), "maxTokens": 32768, "maxContextImages": 3, "outputLimitDefaultVersion": 1, "instructions": "", "autoCompaction": True,
              "asyncAutoCompaction": False,
              "agentDir": "", "skillPaths": [], "extensionPaths": [], "safeMode": False, "toolPermissionMode": "auto",
              "automaticWorktrees": False,
              "npmRegistry": "", "npmUserconfig": "", "npmCafile": "",
              "windowsSandboxEnabled": False, "windowsSandboxAllowNetwork": False},
    "server": {"port": 8787, "openai": True, "anthropic": True, "lan": False, "keys": []},
    "update": {"channel": "release", "customUrl": "", "autoDownload": True, "deletePackageAfterInstall": True, "deletePackageDefaultVersion": 1},
    "ui": {"sidebarWidth": 244, "sidebarCollapsed": False, "lineSpacing": "standard", "sessionCacheSize": 3,
           "iconStyle": "line", "coworkSidebarView": "feature", "coworkCollapsed": []},
}


class Store:
    @property
    def default_workspace(self):
        return self.directory / 'workspace'

    def __init__(self, directory: Path | None = None, *, location=None):
        if directory is not None:
            self.location = DataLocation(Path(directory), Path(directory))
        else:
            self.location = location or resolve_data_location()
            if (self.location.directory == self.location.anchor and self.location.unavailable is None
                    and not os.environ.get("UMEKO_DATA_DIR")):
                migrate_profile(legacy_data_directory(), self.location.directory)
        self.directory = self.location.directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "settings.json"
        self.data = copy.deepcopy(DEFAULTS)
        self._protected = {}
        self._pending_server_token = None
        self._serialized = None
        # Text last read from or written to disk; save() compares against it to
        # notice edits made by other programs while the app is running.
        self._disk_text = None
        self.external_change = None
        saved = {}
        settings_recovered = False
        if self.path.exists():
            try:
                with _SETTINGS_LOCK:
                    self._disk_text = self.path.read_text(encoding="utf-8")
                loaded = json.loads(self._disk_text)
                if not isinstance(loaded, dict):
                    raise ValueError("settings.json root must be a JSON object")
                saved = loaded
            except (OSError, UnicodeError, ValueError) as error:
                LOG.warning("Failed to parse settings.json (%s); backing up and falling back to defaults", error)
                settings_recovered = True
                try:
                    backup = self.path.with_name(f"settings.corrupt-{uuid.uuid4().hex[:8]}.json")
                    shutil.copy2(self.path, backup)
                except OSError:
                    pass
                saved = {}
        if saved:
            self.data.update(copy.deepcopy(saved))
            self.data['trustedDirectImWidgets'] = trusted_direct_widgets(self.data['trustedDirectImWidgets'])
            # Preserve explicit legacy light/dark choices; new profiles use white.
            self.data["theme"] = saved.get("theme", ("dark" if saved["dark"] else "light") if "dark" in saved else DEFAULTS["theme"])
            saved_server = saved.get("server")
            if not isinstance(saved_server, dict):
                saved_server = {}
            self.data["server"] = {**copy.deepcopy(DEFAULTS["server"]), **saved_server}
            saved_agent = saved.get("agent")
            self.data["agent"] = {**copy.deepcopy(DEFAULTS["agent"]), **(saved_agent if isinstance(saved_agent, dict) else {})}
            upd = saved.get("update")
            self.data["update"] = {**copy.deepcopy(DEFAULTS["update"]), **(upd if isinstance(upd, dict) else {})}
            if self.data["update"].get("channel") not in ("release", "custom"):
                self.data["update"]["channel"] = "release"
            if not isinstance(self.data["update"].get("customUrl"), str):
                self.data["update"]["customUrl"] = ""
            if not isinstance(self.data["update"].get("autoDownload"), bool):
                self.data["update"]["autoDownload"] = DEFAULTS["update"]["autoDownload"]
            if not isinstance(self.data["update"].get("deletePackageAfterInstall"), bool):
                self.data["update"]["deletePackageAfterInstall"] = DEFAULTS["update"]["deletePackageAfterInstall"]
            ui = saved.get("ui")
            self.data["ui"] = {**DEFAULTS["ui"], **(ui if isinstance(ui, dict) else {})}
            width = self.data["ui"]["sidebarWidth"]
            if type(width) not in (int, float) or not math.isfinite(width):
                width = DEFAULTS["ui"]["sidebarWidth"]
            self.data["ui"]["sidebarWidth"] = max(200, min(480, round(width)))
            self.data["ui"]["sidebarCollapsed"] = self.data["ui"]["sidebarCollapsed"] is True
            if self.data["ui"]["coworkSidebarView"] not in ("feature", "time"):
                self.data["ui"]["coworkSidebarView"] = "feature"
            collapsed = self.data["ui"]["coworkCollapsed"]
            # Copy the list so the module default is never shared or mutated.
            self.data["ui"]["coworkCollapsed"] = list(dict.fromkeys(
                value for value in collapsed if isinstance(value, str) and value)) if isinstance(collapsed, list) else []
            raw_password = self.data.get("password", "")
            try:
                self.data["password"] = _load_secret("password", raw_password)
            except (OSError, RuntimeError, ValueError, TypeError) as error:
                LOG.warning("Failed to decrypt saved password; clearing unreadable credential: %s", error)
                self.data["password"] = ""
            if "keys" in saved_server and isinstance(saved_server.get("keys"), list):
                # Proxy credentials are verifiers only; complete keys are never
                # recoverable from this profile after their creation dialog closes.
                clean_keys = []
                for row in self.data["server"]["keys"]:
                    if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not isinstance(row.get("digest"), str):
                        continue
                    try:
                        bytes.fromhex(row["digest"])
                    except ValueError:
                        continue
                    row.setdefault("enabled", True)
                    row.setdefault("lastUsedAt", "")
                    clean_keys.append(row)
                self.data["server"]["keys"] = clean_keys
            else:
                raw_token = saved_server.get("token", "")
                try:
                    legacy = protect(raw_token, True) if isinstance(raw_token, str) else ""
                except (OSError, RuntimeError, ValueError, TypeError) as error:
                    LOG.warning("Failed to decrypt legacy server token: %s", error)
                    legacy = ""
                    if sys.platform == "darwin" and isinstance(raw_token, str) and raw_token.startswith("keyring:"):
                        self._pending_server_token = raw_token
                try:
                    self.data["server"]["keys"] = [make_key(value=legacy)] if legacy else []
                except ValueError:
                    self.data["server"]["keys"] = []
            self.data["server"].pop("token", None)
            raw_providers = self.data.get("providers")
            clean_providers = []
            if isinstance(raw_providers, list):
                for p in raw_providers:
                    if not isinstance(p, dict) or not isinstance(p.get("id"), str) or not p["id"]:
                        continue
                    raw_key = p.get("key", "")
                    try:
                        p["key"] = _load_secret("provider:" + p["id"], raw_key)
                    except (OSError, RuntimeError, ValueError, TypeError) as error:
                        LOG.warning("Failed to decrypt provider %s key; clearing unreadable credential: %s", p["id"], error)
                        p["key"] = ""
                    clean_providers.append(p)
            self.data["providers"] = clean_providers
        if not isinstance(self.data.get("sessionMeta"), dict):
            self.data["sessionMeta"] = {}
        else:
            self.data["sessionMeta"] = {
                str(k): v for k, v in self.data["sessionMeta"].items() if isinstance(v, dict)
            }
        if not isinstance(self.data.get("projects"), list):
            self.data["projects"] = []
        if not isinstance(self.data.get("removedProjects"), list):
            self.data["removedProjects"] = []
        else:
            self.data["removedProjects"] = [v for v in self.data["removedProjects"] if isinstance(v, str)]
        if not isinstance(self.data.get("providers"), list):
            self.data["providers"] = []
        if not isinstance(self.data.get("modelGroup"), dict):
            self.data["modelGroup"] = copy.deepcopy(DEFAULTS["modelGroup"])
        if self.data.get("themeVariant") not in ("", "light", "dark"):
            self.data["themeVariant"] = ""
        if not isinstance(self.data.get("themeRepositories"), list):
            self.data["themeRepositories"] = []
        # Retain the encrypted references read from disk. Ordinary UI saves
        # must not rewrite unchanged secrets through Secret Service/Keychain.
        self._namespace = hashlib.sha256(str(self.directory.resolve()).encode()).hexdigest()[:24]
        saved_password = saved.get('password', '')
        self._remember_secret('password', self.data.get('password', ''), saved_password if isinstance(saved_password, str) else '')
        raw_saved_providers = saved.get('providers', [])
        saved_keys = {
            p['id']: (p.get('key', '') if isinstance(p.get('key', ''), str) else '')
            for p in (raw_saved_providers if isinstance(raw_saved_providers, list) else [])
            if isinstance(p, dict) and isinstance(p.get('id'), str)
        }
        for provider in self.data['providers']:
            self._remember_secret('provider:' + provider['id'], provider.get('key', ''), saved_keys.get(provider['id'], ''))
        from .compaction_policy import validate
        try:
            options = validate(self.data['agent'].get('compaction', {}))
        except ValueError:
            options = {}
        self.data['agent']['compaction'] = {**COMPACTION_DEFAULTS, **options}
        image_limit = self.data['agent'].get('maxContextImages', 3)
        self.data['agent']['maxContextImages'] = max(1, image_limit) if type(image_limit) is int else 3
        self.data['desktop'] = desktop_settings(self.data.get('desktop'))
        self.data['multimodal'] = multimodal_settings(self.data.get('multimodal'))
        migrate_generation_providers(self.data)
        try:
            self.data['auxiliaryVision'] = vision_settings(self.data.get('auxiliaryVision', {}))
        except (ValueError, TypeError):
            self.data['auxiliaryVision'] = copy.deepcopy(VISION_DEFAULTS)
        saved_agent_dict = saved.get('agent') if isinstance(saved.get('agent'), dict) else {}
        output_default_migrated = saved_agent_dict.get('outputLimitDefaultVersion') != 1
        if output_default_migrated:
            if self.data['agent']['maxTokens'] == 8192:
                self.data['agent']['maxTokens'] = 32768
            self.data['agent']['outputLimitDefaultVersion'] = 1
        saved_update_dict = saved.get('update') if isinstance(saved.get('update'), dict) else {}
        delete_package_default_migrated = saved_update_dict.get('deletePackageDefaultVersion') != 1
        if delete_package_default_migrated:
            self.data['update']['deletePackageAfterInstall'] = True
            self.data['update']['deletePackageDefaultVersion'] = 1
        ui = self.data['ui']
        cache_size = ui.get('sessionCacheSize', 3)
        ui['sessionCacheSize'] = cache_size if type(cache_size) is int and 0 <= cache_size <= 2147483647 else 3
        if ui.get('language') not in ('zh', 'en'):
            preferred = QLocale.system().uiLanguages()
            system_language = preferred[0] if preferred else QLocale.system().name()
            ui['language'] = os.environ.get('UMEKO_LANGUAGE') or ('zh' if system_language.lower().startswith('zh') else 'en')
            if ui['language'] not in ('zh', 'en'): ui['language'] = 'en'
        old_ui = saved.get('ui') if isinstance(saved.get('ui'), dict) else {}
        if ui.get('iconStyle') not in ('color', 'line', 'full', 'custom'):
            ui['iconStyle'] = DEFAULTS['ui']['iconStyle']
        scale = old_ui.get('fontScale', saved.get('fontScale', ui.get('fontScale', 1.)))
        ui['fontScale'] = max(.3, min(2., float(scale))) if type(scale) in (int, float) and math.isfinite(scale) else 1.
        line_spacing = old_ui.get('lineSpacing')
        line_spacing_migrated = line_spacing not in ('compact', 'standard', 'relaxed')
        ui['lineSpacing'] = 'standard' if line_spacing_migrated else line_spacing
        projects_migrated = normalize_projects(self.data)
        saved_server_dict = saved.get("server") if isinstance(saved.get("server"), dict) else {}
        if not self.path.exists() or settings_recovered or "keys" not in saved_server_dict or output_default_migrated or delete_package_default_migrated or projects_migrated or line_spacing_migrated:
            self.save()

    def _remember_secret(self, name, value, protected):
        if isinstance(value, StoredSecret):
            self._protected.pop(name, None)
            return
        if protected or not value:
            self._protected[name] = (hashlib.sha256(value.encode('utf-8')).digest(), protected)

    def _protect_secret(self, name, value):
        if isinstance(value, StoredSecret):
            if name != value.account:
                raise ValueError("供应商凭据与账号不匹配")
            return value.token
        fingerprint = hashlib.sha256(value.encode('utf-8')).digest()
        cached = self._protected.get(name)
        if cached is not None and cached[0] == fingerprint:
            return cached[1]
        account = name if sys.platform == 'darwin' else self._namespace + ':' + name
        protected = protect(value, account=account)
        self._protected[name] = fingerprint, protected
        return protected

    def _serialize(self):
        """Return a detached snapshot, including nested session metadata."""
        with _SETTINGS_LOCK:
            saved = copy.deepcopy(self.data)
            self._protect_fields(saved)
            return saved

    def _protect_fields(self, saved):
        if self._pending_server_token and not saved['server'].get('keys'):
            saved['server'].pop('keys', None)
            saved['server']['token'] = self._pending_server_token
        saved['password'] = self._protect_secret('password', saved.get('password', ''))
        protected_rows = set()
        for provider in saved['providers']:
            if id(provider) in protected_rows:
                continue
            provider['key'] = self._protect_secret('provider:' + provider['id'], provider.get('key', ''))
            protected_rows.add(id(provider))

    def _absorb_external(self, saved):
        """Merge edits another program wrote to settings.json since our last
        read or write into memory. Returns the disk form to write, the changed
        top-level keys and whether an unreadable external copy was set aside."""
        try:
            current = self.path.read_text(encoding='utf-8')
        except FileNotFoundError:
            return saved, [], False
        if current == getattr(self, '_disk_text', None):
            return saved, [], False
        try:
            theirs = json.loads(current)
            if not isinstance(theirs, dict):
                raise ValueError('settings must be a JSON object')
        except ValueError as error:
            copy_path = self.path.with_name('settings.external-invalid.json')
            copy_path.write_text(current, encoding='utf-8')
            LOG.warning('settings.json was changed outside Umeko but is not valid JSON (%s); kept a copy at %s', error, copy_path)
            return saved, [], True
        try:
            base = json.loads(self._disk_text) if getattr(self, '_disk_text', None) else {}
        except ValueError:
            base = {}
        merged = merge_external(base, saved, theirs)
        if 'trustedDirectImWidgets' in merged:
            merged['trustedDirectImWidgets'] = trusted_direct_widgets(merged['trustedDirectImWidgets'])
        migrate_generation_providers(merged)
        changed = []
        for key in sorted(set(merged) | set(saved)):
            if merged.get(key, _MISSING) == saved.get(key, _MISSING):
                continue
            if key not in merged:
                if key in DEFAULTS:
                    merged[key] = copy.deepcopy(DEFAULTS[key])
                    _assign(self.data, key, copy.deepcopy(DEFAULTS[key]))
                else:
                    self.data.pop(key, None)
                changed.append(key)
                continue
            value = copy.deepcopy(merged[key])
            try:
                if key == 'password':
                    value = _load_secret('password', value)
                elif key == 'providers':
                    if not isinstance(value, list) or not all(isinstance(row, dict) and isinstance(row.get('id'), str) for row in value):
                        raise ValueError('providers must be a list of objects with an id')
                    for row in value:
                        row['key'] = _load_secret('provider:' + row['id'], row.get('key', ''))
            except (OSError, RuntimeError, ValueError, TypeError) as error:
                LOG.warning('Ignored the external change to %s in settings.json: %s', key, error)
                merged[key] = saved[key]
                continue
            if key == 'password':
                self._remember_secret('password', value, merged[key])
            elif key == 'providers':
                for row, stored in zip(value, merged[key]):
                    self._remember_secret('provider:' + row['id'], row['key'], stored.get('key', ''))
            _assign(self.data, key, value)
            changed.append(key)
        if changed:
            LOG.warning('settings.json was changed outside Umeko; merged the external values of: %s', ', '.join(changed))
        else:
            self._disk_text = current
        return merged, changed, False

    def save(self):
        with _SETTINGS_LOCK:
            # A provider row can also be referenced by a nested extension.
            # Deepcopy preserves those aliases so protection covers every path.
            if self.data['providers'] or self._pending_server_token:
                saved = self._serialize()
            else:
                # Only the top-level password changes in this synchronous view.
                saved = self.data.copy()
                saved['providers'] = []
                self._protect_fields(saved)
            saved, changed, invalid = self._absorb_external(saved)
            # Users edit pluginSessionProfiles directly in settings.json.
            text = json.dumps(saved, ensure_ascii=False, indent=2)
            if not changed and not invalid and text == self._serialized and self.path.exists():
                return
            _write_atomic(self.path, text)
            self._serialized = text
            if self._pending_server_token and saved["server"].get("keys"):
                self._pending_server_token = None
            self._disk_text = text
        if (changed or invalid) and callable(getattr(self, 'external_change', None)):
            self.external_change(changed, invalid)

    def load_sessions(self):
        path = self.directory / "sessions.json"
        if not path.exists():
            return []
        try:
            with _SESSIONS_LOCK:
                text = path.read_text(encoding="utf-8", errors="replace")
            raw_sessions = json.loads(text)
            if not isinstance(raw_sessions, list):
                raise ValueError("sessions.json root must be a JSON array")
        except (OSError, ValueError) as error:
            LOG.warning("Failed to load sessions.json (%s); preserving backup and continuing with empty catalog", error)
            try:
                backup = self.directory / f"sessions.corrupt-{uuid.uuid4().hex[:8]}.json"
                shutil.copy2(path, backup)
            except OSError:
                pass
            return []
        legacy = self.directory / "sessions-legacy.json"
        if any(isinstance(session, dict) and "history" in session for session in raw_sessions) and not legacy.exists():
            try:
                shutil.copy2(path, legacy)
            except OSError:
                pass
        cleaned = []
        seen_ids = set()
        skipped = 0
        for item in raw_sessions:
            if not isinstance(item, dict):
                skipped += 1
                continue
            sid = item.get("id")
            if not isinstance(sid, str) or not sid.strip() or sid in seen_ids:
                skipped += 1
                continue
            session = dict(item)
            session["id"] = sid
            title = session.get("title")
            session["title"] = title if isinstance(title, str) else ("" if title is None else str(title))
            workspace = session.get("workspace")
            if not isinstance(workspace, str) or "\0" in workspace:
                session["workspace"] = ""
            file_path = session.get("file")
            if file_path is not None and (not isinstance(file_path, str) or "\0" in file_path):
                session["file"] = ""
            cowork = session.get("cowork")
            if cowork is not None and not isinstance(cowork, str):
                session.pop("cowork", None)
            if "history" in session and not isinstance(session["history"], list):
                session.pop("history", None)
            seen_ids.add(sid)
            cleaned.append(session)
        if skipped:
            LOG.warning("Skipped %d incompatible session entry/entries while loading sessions.json", skipped)
        return cleaned

    def save_sessions(self, sessions):
        path = self.directory / "sessions.json"
        text = json.dumps(sessions, ensure_ascii=False, separators=(',', ':'))
        with _SESSIONS_LOCK:
            _write_atomic(path, text)
