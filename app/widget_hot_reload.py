"""Lock-free hot-reload watcher and loopback HTML web bridge for custom Widgets."""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import secrets
import stat
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from PySide6.QtCore import QObject, QTimer, Signal

from .git_install import _is_link_or_junction

IGNORED_DIRS = frozenset({
    '__pycache__', '.git', '.venv', 'venv', '.mypy_cache', '.pytest_cache',
    'node_modules', '.cache', '.next', 'coverage',
})
BUILD_DIRS = frozenset({'build', 'dist', 'out'})
IGNORED_FILES = frozenset({'.ds_store', 'thumbs.db'})
IGNORED_SUFFIXES = ('.pyc', '.pyo', '.tmp', '.swp', '.swx')

CIRCUIT_WINDOW_SECONDS = 5.0
CIRCUIT_MAX_RELOADS = 5
RECENT_MTIME_WINDOW_NS = 2_000_000_000

_BUILTIN_THEME_PALETTES = {
    'white': {
        'bg': '#ffffff', 'sidebar': '#f7f9fc', 'surface': '#ffffff', 'userBubble': '#f0f5ff',
        'hover': '#edf3ff', 'line': '#e3e8f0', 'ink': '#182238', 'muted': '#667085',
        'accent': '#2864f0', 'accentBg': '#edf3ff', 'selectionBg': '#2864f0', 'selectionText': '#ffffff',
        'button': '#2864f0', 'buttonText': '#ffffff', 'danger': '#c24141',
    },
    'light': {
        'bg': '#fcfcfa', 'sidebar': '#f2f3ef', 'surface': '#ffffff', 'userBubble': '#f0f1ee',
        'hover': '#e9ede7', 'line': '#e5e8e1', 'ink': '#252d28', 'muted': '#828b83',
        'accent': '#365e47', 'accentBg': '#eaf0e8', 'selectionBg': '#315e47', 'selectionText': '#ffffff',
        'button': '#365e47', 'buttonText': '#ffffff', 'danger': '#a25a44',
    },
    'dark': {
        'bg': '#191c1b', 'sidebar': '#141716', 'surface': '#212523', 'userBubble': '#2b302e',
        'hover': '#2a302c', 'line': '#343a36', 'ink': '#e7eae5', 'muted': '#929e95',
        'accent': '#9dc5ac', 'accentBg': '#2b3c31', 'selectionBg': '#a5cdb3', 'selectionText': '#13271a',
        'button': '#8dbd9e', 'buttonText': '#19271e', 'danger': '#e7a791',
    },
    'yanami': {
        'bg': '#f4f7ff', 'sidebar': '#e9effd', 'surface': '#ffffff', 'userBubble': '#e5ecfc',
        'hover': '#dce6fc', 'line': '#d6e1f7', 'ink': '#283957', 'muted': '#7b8dac',
        'accent': '#456fbe', 'accentBg': '#e6edff', 'selectionBg': '#2f5597', 'selectionText': '#ffffff',
        'button': '#4d75c1', 'buttonText': '#ffffff', 'danger': '#a25a44',
    },
    'lemon-yellow': {
        'bg': '#FFFCED', 'sidebar': '#FFF2BF', 'surface': '#FFFFF8', 'userBubble': '#FFF0B1',
        'hover': '#F8E6A3', 'line': '#DED09B', 'ink': '#292719', 'muted': '#635941',
        'accent': '#2D6846', 'accentBg': '#E7F2DC', 'selectionBg': '#CFE6BF', 'selectionText': '#203B26',
        'button': '#F2D474', 'buttonText': '#35280C', 'danger': '#A23432',
    },
}


def resolve_theme_colors(base: str, overrides: dict | None = None) -> dict[str, str]:
    palette = dict(_BUILTIN_THEME_PALETTES.get(base or 'white', _BUILTIN_THEME_PALETTES['white']))
    if isinstance(overrides, dict):
        for key, value in overrides.items():
            if isinstance(key, str) and isinstance(value, str) and value:
                palette[key] = value
    return palette


def _resolve_mono_font() -> str:
    try:
        from PySide6.QtGui import QFontDatabase, QGuiApplication
        if not isinstance(QGuiApplication.instance(), QGuiApplication):
            return 'monospace'
        available = set(QFontDatabase.families())
        for name in ('Cascadia Mono', 'Consolas', 'SF Mono', 'Menlo', 'JetBrains Mono', 'DejaVu Sans Mono'):
            if name in available:
                return name
    except Exception:
        pass
    return 'monospace'

UI_ONLY_SUFFIXES = frozenset({
    '.qml', '.js', '.mjs', '.css', '.html', '.htm', '.svg', '.png', '.jpg',
    '.jpeg', '.webp', '.gif', '.bmp', '.ico', '.avif', '.ttf', '.otf',
    '.woff', '.woff2', '.qss', '.json', '.md', '.txt',
})
MANIFEST_AND_CONFIG_FILES = frozenset({
    'manifest.json', 'config.json', 'config.schema.json',
})
STATIC_WEB_SUFFIXES = frozenset(
    'html htm css js mjs json map svg png jpg jpeg gif webp avif ico bmp '
    'woff woff2 ttf otf eot wasm csv tsv txt mp4 webm mp3 ogg wav'.split()
)
SMALL_HASH_LIMIT = 512 * 1024
RECENT_ASSET_LIMIT = 256
SOURCE_SUFFIXES = ('.qml', '.js', '.mjs', '.css', '.html', '.htm', '.py', '.pyi', '.json', '.qss')
MAX_WATCH_FILES = 2048
MAX_WEB_ASSET_BYTES = 32 * 1024 * 1024
MAX_WEB_POST_BYTES = 128 * 1024


def classify_widget_changes(changed_paths, entry=None) -> str:
    """Classify relative changed paths into ``'ui'`` or ``'full'`` reload.

    Any manifest, config schema/default, Agent doc, Python module, executable,
    or unknown backend asset triggers ``'full'`` (manifest re-validation +
    smooth worker restart + UI reload). Pure UI/asset edits return ``'ui'`` so
    the QML/HTML surface live-reloads without restarting the Python worker.
    """
    if not changed_paths:
        return 'ui'
    entry = entry or {}
    backend_files = set(MANIFEST_AND_CONFIG_FILES)
    for key in ('config', 'configSchema'):
        value = entry.get(key)
        if isinstance(value, str) and value:
            backend_files.add(value.replace('\\', '/').lstrip('./'))
    entrypoint = entry.get('entrypoint', '')
    if isinstance(entrypoint, str) and ':' in entrypoint:
        backend_files.add(entrypoint.partition(':')[0].replace('\\', '/').lstrip('./'))
    agent_doc = (entry.get('agent') or {}).get('document', '') if isinstance(entry.get('agent'), dict) else ''
    if isinstance(agent_doc, str) and agent_doc:
        backend_files.add(agent_doc.replace('\\', '/').lstrip('./'))
    for spec in (entry.get('executables') or {}).values():
        if isinstance(spec, dict):
            for target, rel in spec.items():
                if target not in ('runtime', 'system') and isinstance(rel, str) and rel:
                    backend_files.add(rel.replace('\\', '/').lstrip('./'))
    backend_lower = {item.casefold() for item in backend_files}

    for raw in changed_paths:
        rel = str(raw).replace('\\', '/').lstrip('./')
        lower = rel.casefold()
        if lower in backend_lower or lower.endswith('.py') or lower.endswith('.pyi'):
            return 'full'
        if lower.startswith('vendor/') or lower.startswith('bin/'):
            return 'full'
        suffix = Path(rel).suffix.casefold()
        if suffix not in UI_ONLY_SUFFIXES:
            return 'full'
    return 'ui'


def _declared_build_dirs(entry: dict) -> set[str]:
    """A declared page such as dist/index.html makes dist a source directory."""
    folders = set()
    for key in ('page', 'settingsPage', 'entrypoint', 'config', 'configSchema'):
        path = entry.get(key)
        if isinstance(path, str):
            parts = path.partition(':')[0].replace('\\', '/').removeprefix('./').casefold().split('/')
            for index, part in enumerate(parts[:-1]):
                if part in BUILD_DIRS:
                    folders.add('/'.join(parts[:index + 1]) + '/')
    return folders


_Signature = tuple[int, int, str, int | None]


if os.name == 'nt':
    import _winapi
    import ctypes
    import struct
    from ctypes import wintypes

    # FILE_FULL_DIR_INFO through EaSize, followed by FileName (UTF-16).
    # Skip FileIndex, creation/access times, allocation size and EaSize.
    _dir_header = struct.Struct('<I20xqqq8xII4x')
    _unix_epoch_ticks = 116444736000000000  # FILETIME ticks since 1601
    _get_dir_info = ctypes.WinDLL('kernel32', use_last_error=True).GetFileInformationByHandleEx
    _get_dir_info.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    _get_dir_info.restype = wintypes.BOOL

    def _windows_entries(folder):
        """Read NTFS ChangeTime in batches. DirEntry.st_ctime is creation time."""
        # FILE_LIST_DIRECTORY, share read/write/delete, backup semantics and
        # OPEN_REPARSE_POINT. Never hold a directory handle between polls.
        handle = _winapi.CreateFile(str(folder), 1, 7, 0, _winapi.OPEN_EXISTING,
                                    0x02000000 | 0x00200000, 0)
        try:
            buf = ctypes.create_string_buffer(65536)
            items = []
            while _get_dir_info(handle, 14, buf, len(buf)):  # FileFullDirectoryInfo
                offset = 0
                while True:
                    step, written, change, size, attrs, length = _dir_header.unpack_from(buf, offset)
                    start = offset + _dir_header.size
                    name = buf[start:start + length].decode('utf-16-le', 'surrogatepass')
                    if name not in ('.', '..') and not (
                        attrs & stat.FILE_ATTRIBUTE_REPARSE_POINT and _is_link_or_junction(Path(folder, name))
                    ):
                        mode = stat.S_IFDIR if attrs & stat.FILE_ATTRIBUTE_DIRECTORY else stat.S_IFREG
                        items.append((name, mode, (written - _unix_epoch_ticks) * 100, size, change))
                    if not step:
                        break
                    offset += step
            error = ctypes.get_last_error()
            if error != 18:  # ERROR_NO_MORE_FILES
                raise ctypes.WinError(error)
            return items
        finally:
            _winapi.CloseHandle(handle)


def _directory_entries(folder):
    """Collect one directory, closing the handle before reading any files."""
    if os.name == 'nt':
        try:
            return _windows_entries(folder)
        except OSError:
            # Some network filesystems do not support FileFullDirectoryInfo.
            pass
    items = []
    with os.scandir(folder) as entries:
        for item in entries:
            try:
                info = item.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            except OSError:
                items.append((item.name, None, 0, 0, None))
                continue
            change = None if os.name == 'nt' else info.st_ctime_ns
            items.append((item.name, info.st_mode, info.st_mtime_ns, info.st_size, change))
    return items


def _recent_digest(path: Path, mtime: int, size: int) -> str | None:
    """Defer a locked or replaced file to the next poll."""
    try:
        # The directory entry may have been replaced since enumeration.
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        with path.open('rb') as stream:
            data = stream.read(size + 1)
            current = os.fstat(stream.fileno())
    except OSError:
        return None
    if (current.st_mtime_ns, current.st_size) != (mtime, size) or len(data) != size:
        return None
    return hashlib.sha1(data).hexdigest()


def snapshot_widget_tree(root: Path, previous: dict[str, _Signature] | None = None,
                         *, entry: dict | None = None) -> dict[str, _Signature]:
    """Take a lock-free recursive snapshot of files under ``root``.

    Rebuild from live entries so deleted paths leave the cache. Read small
    files on recent saves or change-time mismatches and retain their last
    digest when they age out, independent of changes to traversal order.
    """
    result: dict[str, _Signature] = {}
    previous = previous or {}
    now_ns = time.time_ns()
    stack = [('', Path(root))]
    declared = _declared_build_dirs(entry or {})
    new_assets = 0

    def retain_subtree(prefix):
        # A sharing violation or permission failure is not a mass deletion.
        for rel, signature in previous.items():
            if len(result) >= MAX_WATCH_FILES:
                break
            if rel.startswith(prefix):
                result[rel] = signature

    while stack:
        prefix, folder = stack.pop()
        try:
            # Check at descent time: a queued directory can become a junction.
            folder_info = os.lstat(folder)
            if not stat.S_ISDIR(folder_info.st_mode):
                continue
            if os.name == 'nt' and folder_info.st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT:
                continue
            items = _directory_entries(folder)
            items.sort()
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            retain_subtree(prefix)
            continue
        subdirs = []
        for name, mode, mtime, size, change in items:
            if len(result) >= MAX_WATCH_FILES:
                return result
            lower = name.casefold()
            rel = prefix + name
            prev = previous.get(rel)
            if mode is None:
                if prev is not None:
                    result[rel] = prev
                else:
                    retain_subtree(rel + '/')
                continue
            if stat.S_ISDIR(mode):
                if lower in IGNORED_DIRS:
                    continue
                # Some widgets explicitly serve their page from dist/.
                if lower in BUILD_DIRS and rel.casefold() + '/' not in declared:
                    continue
                subdirs.append((rel + '/', os.path.join(folder, name)))
                continue
            if not stat.S_ISREG(mode) or lower in IGNORED_FILES or lower.endswith(IGNORED_SUFFIXES):
                continue
            if prev is not None and change is None:
                change = prev[3]
            recent = size <= SMALL_HASH_LIMIT and abs(now_ns - mtime) <= RECENT_MTIME_WINDOW_NS
            if prev is not None and prev[0] == mtime and prev[1] == size:
                # Never add or drop a digest just because another file moved
                # this path across the initial asset read budget.
                if change != prev[3]:
                    # A save can preserve both mtime and size, even outside
                    # the recent window or beyond the initial digest budget.
                    recent = size <= SMALL_HASH_LIMIT
                elif not recent or not prev[2]:
                    result[rel] = prev
                    continue
            if recent and prev is None and not lower.endswith(SOURCE_SUFFIXES):
                new_assets += 1
                recent = new_assets <= RECENT_ASSET_LIMIT
            digest = ''
            if recent:
                digest = _recent_digest(Path(folder, name), mtime, size)
                if digest is None:
                    if prev is not None:
                        result[rel] = prev
                    continue
            result[rel] = (mtime, size, digest, change)
        # Push subdirs in reverse so alphabetical order is preserved on LIFO pop.
        for sub in reversed(subdirs):
            stack.append(sub)
    return result


class WidgetHotReloadWatcher(QObject):
    """Debounced, lock-free recursive watcher for custom user Widgets only."""

    reloadTriggered = Signal(str, str, list)
    circuitTripped = Signal(str, str)

    def __init__(self, parent=None, *, poll_ms=350, debounce_ms=250):
        super().__init__(parent)
        self._poll_ms = max(30, int(poll_ms))
        self._debounce_ms = max(20, int(debounce_ms))
        self._circuit_max = CIRCUIT_MAX_RELOADS
        self._watched: dict[str, dict] = {}
        self._pending: dict[str, dict[str, _Signature | None]] = {}
        self._timers: dict[str, QTimer] = {}
        self._reload_history: dict[str, deque[float]] = {}
        self._poll = QTimer(self)
        self._poll.setInterval(self._poll_ms)
        self._poll.timeout.connect(self._scan)

    @property
    def watched_ids(self) -> set[str]:
        return set(self._watched)

    def set_timings(self, *, poll_ms=None, debounce_ms=None, circuit_max=None):
        if poll_ms is not None:
            self._poll_ms = max(10, int(poll_ms))
            self._poll.setInterval(self._poll_ms)
        if debounce_ms is not None:
            self._debounce_ms = max(10, int(debounce_ms))
            for timer in self._timers.values():
                timer.setInterval(self._debounce_ms)
        if circuit_max is not None:
            self._circuit_max = max(1, int(circuit_max))

    def watch(self, identifier: str, path: Path, entry: dict):
        if not identifier or not isinstance(entry, dict) or entry.get('builtin'):
            return
        folder = Path(path)
        self._watched[identifier] = {
            'path': folder,
            'entry': dict(entry),
            'snapshot': snapshot_widget_tree(folder, entry=entry),
        }
        self._reload_history[identifier] = deque()
        self._pending.pop(identifier, None)
        if identifier in self._timers:
            self._timers[identifier].stop()
        if not self._poll.isActive():
            self._poll.start()

    def refresh_baseline(self, identifier: str, path: Path, entry: dict):
        record = self._watched.get(identifier)
        if record is None:
            return
        if entry.get('builtin'):
            self.unwatch(identifier)
            return
        folder = Path(path)
        if record['path'] != folder:
            # Package directory moved (e.g., version upgrade); reset baseline.
            self._watched[identifier] = {
                'path': folder,
                'entry': dict(entry),
                'snapshot': snapshot_widget_tree(folder, entry=entry),
            }
            self._pending.pop(identifier, None)
            if identifier in self._timers:
                self._timers[identifier].stop()
        else:
            # A manifest edit can make a build directory enter/leave scope.
            # Baseline only those paths, preserving concurrent saves elsewhere.
            old = _declared_build_dirs(record['entry'])
            new = _declared_build_dirs(entry)
            removed, added = tuple(old - new), tuple(new - old)
            if removed:
                baseline = record['snapshot']
                for rel in list(baseline):
                    if rel.casefold().startswith(removed):
                        del baseline[rel]
            if added:
                baseline = record['snapshot']
                visible = snapshot_widget_tree(folder, previous=baseline, entry=entry)
                for rel, signature in visible.items():
                    if rel.casefold().startswith(added):
                        baseline[rel] = signature
            record['entry'] = dict(entry)

    def unwatch(self, identifier: str):
        self._watched.pop(identifier, None)
        self._pending.pop(identifier, None)
        self._reload_history.pop(identifier, None)
        timer = self._timers.pop(identifier, None)
        if timer is not None:
            timer.stop()
            # The timeout lambda owns a reference to this watcher. Release it
            # now, not inside Qt's deferred destruction of the child timer.
            timer.timeout.disconnect()
            timer.deleteLater()
        if not self._watched and self._poll.isActive():
            self._poll.stop()

    def close(self):
        for identifier in list(self._watched):
            self.unwatch(identifier)

    def poll_now(self):
        """Force an immediate directory scan (useful for deterministic tests)."""
        self._scan()

    def _scan(self):
        for identifier, record in list(self._watched.items()):
            previous = record['snapshot']
            current = snapshot_widget_tree(record['path'], previous=previous, entry=record['entry'])
            if current == previous:
                continue
            changed = {
                rel for rel in set(previous) | set(current)
                if previous.get(rel) != current.get(rel)
            }
            record['snapshot'] = current
            if not changed:
                continue
            # Keep only net changes since debounce began. Paths created and
            # removed during a long save burst must not accumulate or turn a
            # UI edit into a backend restart.
            bucket = self._pending.setdefault(identifier, {})
            for rel in changed:
                original = bucket.setdefault(rel, previous.get(rel))
                if original == current.get(rel):
                    del bucket[rel]
            timer = self._timers.get(identifier)
            if not bucket:
                self._pending.pop(identifier)
                if timer is not None:
                    timer.stop()
                continue
            if timer is None:
                timer = QTimer(self)
                timer.setSingleShot(True)
                timer.setInterval(self._debounce_ms)
                timer.timeout.connect(lambda wid=identifier: self._flush(wid))
                self._timers[identifier] = timer
            timer.start(self._debounce_ms)

    def _flush(self, identifier: str):
        changed = sorted(self._pending.pop(identifier, {}))
        record = self._watched.get(identifier)
        if not changed or record is None:
            return
        now = time.monotonic()
        history = self._reload_history.setdefault(identifier, deque())
        while history and now - history[0] > CIRCUIT_WINDOW_SECONDS:
            history.popleft()
        if len(history) >= self._circuit_max:
            self.unwatch(identifier)
            self.circuitTripped.emit(
                identifier,
                '热重载在 5 秒内连续触发超过 5 次，已自动暂停监听，请检查插件是否持续改写自身目录',
            )
            return
        history.append(now)
        kind = classify_widget_changes(changed, record['entry'])
        self.reloadTriggered.emit(identifier, kind, changed)


_SDK_JS = """(function() {
  if (window.umeko) return;
  const scripts = document.getElementsByTagName("script");
  const current = document.currentScript || scripts[scripts.length - 1];
  const src = current ? current.getAttribute("src") || "" : "";
  let token = "";
  try {
    const match = new URL(src, window.location.href).pathname.match(/^\\/([^/]+)\\/(?:.*\\/)?_umeko\\/sdk\\.js$/);
    if (match) token = match[1];
  } catch (e) {}
  if (!token) {
    const parts = (window.location.pathname || "").split("/");
    if (parts.length > 1 && parts[1]) token = parts[1];
  }
  const base = token ? "/" + token + "/_umeko" : "/_umeko";
  const postHeaders = { "Content-Type": "application/json", "X-Umeko-Bridge": "1" };
  let eventSeq = 0;
  const listeners = new Set();
  function applyTheme(colors, theme) {
    if (!colors || typeof colors !== "object") return;
    const root = document.documentElement.style;
    const map = {
      bg: "--umeko-bg", surface: "--umeko-surface", sidebar: "--umeko-sidebar",
      ink: "--umeko-ink", muted: "--umeko-muted", line: "--umeko-line",
      hover: "--umeko-hover", accent: "--umeko-accent", accentBg: "--umeko-accent-bg",
      danger: "--umeko-danger", button: "--umeko-button", buttonText: "--umeko-button-text"
    };
    for (const [k, cssVar] of Object.entries(map)) {
      if (colors[k]) root.setProperty(cssVar, String(colors[k]));
    }
    if (theme && theme.fontFamily) root.setProperty("--umeko-font", theme.fontFamily);
    if (theme && theme.monoFont) root.setProperty("--umeko-mono", theme.monoFont);
  }
  async function getState() {
    const res = await fetch(base + "/state", { cache: "no-store" });
    const data = await res.json();
    if (data && data.colors) applyTheme(data.colors, data.theme);
    return data;
  }
  async function call(method, args) {
    const res = await fetch(base + "/call", {
      method: "POST",
      headers: postHeaders,
      body: JSON.stringify({ method: String(method || ""), arguments: args || {} })
    });
    return await res.json();
  }
  async function saveConfig(config) {
    const res = await fetch(base + "/config", {
      method: "POST",
      headers: postHeaders,
      body: JSON.stringify({ config: config || {} })
    });
    return await res.json();
  }
  async function reload() {
    const res = await fetch(base + "/reload", {
      method: "POST",
      headers: postHeaders,
      body: "{}"
    });
    return await res.json();
  }
  function onEvent(fn) {
    if (typeof fn === "function") listeners.add(fn);
    return function() { listeners.delete(fn); };
  }
  async function pollEvents() {
    try {
      const res = await fetch(base + "/events?after=" + eventSeq, { cache: "no-store" });
      if (!res.ok) return;
      const payload = await res.json();
      if (payload && Array.isArray(payload.events)) {
        for (const item of payload.events) {
          if (item.seq > eventSeq) eventSeq = item.seq;
          for (const fn of listeners) {
            try { fn(item.topic, item.data); } catch (e) {}
          }
        }
      }
    } catch (e) {}
  }
  window.umeko = { call, saveConfig, getState, onEvent, reload };
  getState().catch(() => {});
  setInterval(pollEvents, 400);
})();
"""


class WidgetWebServer(QObject):
    """Lazy loopback-only HTTP server and RPC bridge for custom HTML Widgets."""

    _dispatchRequested = Signal(str, str, object, object)

    def __init__(self, manager):
        super().__init__(manager)
        self.m = manager
        self._lock = threading.Lock()
        self._closed = False
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._widget_id = ''
        self._root: Path | None = None
        self._token = ''
        self._events: deque[dict] = deque(maxlen=128)
        self._event_seq = 0
        self._pending_calls: dict[str, tuple[threading.Event, dict]] = {}
        self._pending_managed: dict[str, tuple[threading.Event, dict]] = {}
        self._dispatchRequested.connect(self._handle_on_main)
        manager.response.connect(self._on_response)
        manager.managed.connect(self._on_managed)
        manager.event.connect(self._on_widget_event)

    def _ensure_started(self):
        if self._server is not None:
            return
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def _valid_host(self):
                if owner._server is None:
                    return False
                expected_host = f'127.0.0.1:{owner._server.server_port}'
                return self.headers.get('Host') == expected_host

            def _authorized(self, parts):
                with owner._lock:
                    widget_id, root, token = owner._widget_id, owner._root, owner._token
                if not widget_id or root is None or len(parts) < 3 or not secrets.compare_digest(parts[1], token):
                    return '', None, ''
                return widget_id, root, token

            def _valid_post_origin(self):
                if owner._server is None:
                    return False
                expected = f'http://127.0.0.1:{owner._server.server_port}'
                origin = self.headers.get('Origin')
                if origin is not None and origin != expected:
                    return False
                sec_fetch = self.headers.get('Sec-Fetch-Site')
                if sec_fetch is not None and sec_fetch.lower() not in ('same-origin', 'none'):
                    return False
                if self.headers.get('X-Umeko-Bridge') != '1':
                    return False
                ctype = (self.headers.get('Content-Type') or '').split(';', 1)[0].strip().lower()
                if ctype != 'application/json':
                    return False
                return True

            def _send_json(self, status_code, payload, *, send_body=True):
                raw = json.dumps(payload, ensure_ascii=False).encode('utf-8')
                self.send_response(status_code)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(raw)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Referrer-Policy', 'no-referrer')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.end_headers()
                if send_body:
                    self.wfile.write(raw)

            def do_GET(self):
                self._serve_get(True)

            def do_HEAD(self):
                self._serve_get(False)

            def _serve_get(self, send_body):
                if not self._valid_host():
                    self.send_error(403)
                    return
                parsed = urlsplit(self.path)
                parts = unquote(parsed.path).split('/')
                widget_id, root, _ = self._authorized(parts)
                if not widget_id or root is None:
                    self.send_error(404)
                    return
                relative = parts[2:]
                if len(relative) >= 2 and relative[-2:] == ['_umeko', 'sdk.js']:
                    data = _SDK_JS.encode('utf-8')
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/javascript; charset=utf-8')
                    self.send_header('Content-Length', str(len(data)))
                    self.send_header('Cache-Control', 'no-store')
                    self.send_header('Referrer-Policy', 'no-referrer')
                    self.send_header('X-Content-Type-Options', 'nosniff')
                    self.end_headers()
                    if send_body:
                        self.wfile.write(data)
                    return
                if relative == ['_umeko', 'state']:
                    payload = owner._invoke_main('state', widget_id, {})
                    self._send_json(200 if payload.get('ok', True) else 400, payload, send_body=send_body)
                    return
                if relative == ['_umeko', 'events']:
                    query = parse_qs(parsed.query)
                    try:
                        after = int(query.get('after', ['0'])[0])
                    except ValueError:
                        after = 0
                    with owner._lock:
                        rows = [item for item in owner._events if item['seq'] > after]
                    self._send_json(200, {'ok': True, 'events': rows}, send_body=send_body)
                    return
                if any(
                    not part or part.startswith('.') or '\\' in part or '\0' in part
                    or ':' in part or part.endswith(('.', ' '))
                    for part in relative
                ):
                    self.send_error(404)
                    return
                try:
                    current = root
                    for segment in relative:
                        current = current / segment
                        if _is_link_or_junction(current):
                            raise OSError('Blocked symlink or junction')
                    target = current.resolve(strict=True)
                    if not target.is_relative_to(root) or target.suffix.lower().lstrip('.') not in STATIC_WEB_SUFFIXES:
                        raise OSError('Blocked static path')
                    info = target.lstat()
                    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_WEB_ASSET_BYTES:
                        raise OSError('Blocked file size or type')
                    data = target.read_bytes()
                    is_html = target.suffix.lower() in ('.html', '.htm')
                    ctype = 'text/html; charset=utf-8' if is_html else (
                        mimetypes.guess_type(target.name)[0] or 'application/octet-stream'
                    )
                    self.send_response(200)
                    self.send_header('Content-Type', ctype)
                    self.send_header('Content-Length', str(len(data)))
                    self.send_header('Cache-Control', 'no-store')
                    self.send_header('Referrer-Policy', 'no-referrer')
                    self.send_header('X-Content-Type-Options', 'nosniff')
                    if is_html:
                        self.send_header('X-Frame-Options', 'SAMEORIGIN')
                        self.send_header(
                            'Content-Security-Policy',
                            "default-src 'self' 'unsafe-inline' data: blob:; connect-src 'self'; object-src 'none'; frame-ancestors 'self'",
                        )
                    self.end_headers()
                    if send_body:
                        self.wfile.write(data)
                except (OSError, ValueError):
                    if not self.wfile.closed:
                        try:
                            self.send_error(404)
                        except OSError:
                            pass

            def _drain_small_body(self):
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                except ValueError:
                    return
                if 0 < length <= MAX_WEB_POST_BYTES:
                    try:
                        self.rfile.read(length)
                    except OSError:
                        pass

            def do_POST(self):
                if not self._valid_host():
                    self._drain_small_body()
                    self.send_error(403)
                    return
                parsed = urlsplit(self.path)
                parts = unquote(parsed.path).split('/')
                widget_id, root, _ = self._authorized(parts)
                if not widget_id or root is None or not self._valid_post_origin():
                    self._drain_small_body()
                    self.send_error(403)
                    return
                relative = parts[2:]
                if relative not in (['_umeko', 'call'], ['_umeko', 'config'], ['_umeko', 'reload']):
                    self._drain_small_body()
                    self.send_error(404)
                    return
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                except ValueError:
                    self._send_json(400, {'ok': False, 'error': 'Invalid Content-Length'})
                    return
                if not 0 <= length <= MAX_WEB_POST_BYTES:
                    self._send_json(413, {'ok': False, 'error': 'Request body too large'})
                    return
                raw = self.rfile.read(length) if length else b'{}'
                try:
                    body = json.loads(raw.decode('utf-8'))
                    if not isinstance(body, dict):
                        raise ValueError('Expected JSON object')
                except ValueError:
                    self._send_json(400, {'ok': False, 'error': 'Invalid JSON body'})
                    return
                action = relative[1]
                payload = owner._invoke_main(action, widget_id, body)
                self._send_json(200 if payload.get('ok') else 400, payload)

            def log_message(self, *_):
                pass

        self._server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, name='umeko-widget-web', daemon=True)
        self._thread.start()

    def open(self, identifier: str, root: Path, entry_page: str) -> str:
        self._ensure_started()
        resolved_root = Path(root).resolve()
        rel = str(entry_page).replace('\\', '/').lstrip('./')
        with self._lock:
            if self._widget_id != identifier or self._root != resolved_root or not self._token:
                self._token = secrets.token_urlsafe(32)
                self._widget_id = identifier
                self._root = resolved_root
                self._events.clear()
                self._event_seq = 0
            token = self._token
        encoded = '/'.join(quote(segment, safe='') for segment in rel.split('/'))
        return f'http://127.0.0.1:{self._server.server_port}/{token}/{encoded}'

    def revoke(self):
        with self._lock:
            self._widget_id = ''
            self._root = None
            self._token = ''
            self._events.clear()
            waiters = list(self._pending_calls.values()) + list(self._pending_managed.values())
            self._pending_calls.clear()
            self._pending_managed.clear()
        for event, box in waiters:
            box['result'] = {'ok': False, 'error': 'Widget page closed'}
            event.set()

    def close(self):
        with self._lock:
            self._closed = True
        self.revoke()
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
            self._thread = None

    def _on_widget_event(self, topic, data):
        with self._lock:
            if not self._widget_id or self.m._page != self._widget_id:
                return
            self._event_seq += 1
            self._events.append({'seq': self._event_seq, 'topic': topic, 'data': data})

    def _on_response(self, request_id, value):
        with self._lock:
            waiter = self._pending_calls.pop(request_id, None)
        if waiter is not None:
            waiter[1]['result'] = dict(value)
            waiter[0].set()

    def _on_managed(self, token, value):
        with self._lock:
            waiter = self._pending_managed.pop(token, None)
        if waiter is not None:
            waiter[1]['result'] = dict(value)
            waiter[0].set()

    def _invoke_main(self, action: str, widget_id: str, body: dict, timeout=22.0) -> dict:
        event = threading.Event()
        box: dict = {}
        with self._lock:
            if self._closed:
                return {'ok': False, 'error': 'Widget web bridge closed'}
        try:
            self._dispatchRequested.emit(action, widget_id, body, (event, box))
        except RuntimeError:
            return {'ok': False, 'error': 'Widget web bridge closed'}
        try:
            if not event.wait(timeout=timeout):
                return {'ok': False, 'error': 'Widget web bridge timed out'}
            return box.get('result', {'ok': False, 'error': 'Widget web bridge failed'})
        finally:
            pending_kind = box.get('_pending_kind')
            pending_key = box.get('_pending_key')
            if pending_kind and pending_key:
                with self._lock:
                    if pending_kind == 'call':
                        self._pending_calls.pop(pending_key, None)
                    elif pending_kind == 'managed':
                        self._pending_managed.pop(pending_key, None)

    def _handle_on_main(self, action, widget_id, body, waiter):
        event, box = waiter
        try:
            if self.m.closed or self._closed or self.m._page != widget_id or self.m.is_builtin(widget_id):
                box['result'] = {'ok': False, 'error': 'Widget page is no longer active'}
                event.set()
                return
            if action == 'state':
                page = self.m.page
                theme_style = getattr(self.m.b, 'themeStyle', {}) or {}
                config = getattr(self.m.b, 'config', {}) or {}
                base_theme = theme_style.get('base') or config.get('theme') or 'light'
                colors = resolve_theme_colors(base_theme, theme_style.get('colors'))
                box['result'] = {
                    'ok': True,
                    'id': widget_id,
                    'session': self.m.session,
                    'config': page.get('config', {}),
                    'language': getattr(self.m.b, 'language', 'zh'),
                    'uiRevision': page.get('uiRevision', 0),
                    'hotReload': page.get('hotReload', False),
                    'colors': colors,
                    'theme': {
                        'base': base_theme,
                        'fontFamily': config.get('fontFamily', ''),
                        'monoFont': _resolve_mono_font(),
                        'fontScale': getattr(self.m.b, 'fontScale', 1.0),
                    },
                }
                event.set()
                return
            if action == 'reload':
                result = self.m.reload_widget(widget_id, mode='full')
                box['result'] = result
                event.set()
                return
            if action == 'config':
                cfg = body.get('config')
                if not isinstance(cfg, dict):
                    box['result'] = {'ok': False, 'error': 'config must be a JSON object'}
                    event.set()
                    return
                token = self.m.saveConfig(widget_id, json.dumps(cfg, ensure_ascii=False))
                if not token:
                    box['result'] = {'ok': False, 'error': self.m.status or 'Could not save config'}
                    event.set()
                    return
                with self._lock:
                    box['_pending_kind'] = 'managed'
                    box['_pending_key'] = token
                    self._pending_managed[token] = (event, box)
                return
            if action == 'call':
                method = body.get('method', '')
                arguments = body.get('arguments', {})
                if not isinstance(method, str) or not method or not isinstance(arguments, dict):
                    box['result'] = {'ok': False, 'error': 'Invalid call method or arguments'}
                    event.set()
                    return
                req_id = self.m.call_for(widget_id, method, json.dumps(arguments, ensure_ascii=False))
                if not req_id:
                    box['result'] = {'ok': False, 'error': 'Widget could not accept request'}
                    event.set()
                    return
                with self._lock:
                    box['_pending_kind'] = 'call'
                    box['_pending_key'] = req_id
                    self._pending_calls[req_id] = (event, box)
                return
            box['result'] = {'ok': False, 'error': 'Unknown bridge action'}
            event.set()
        except Exception as error:
            box['result'] = {'ok': False, 'error': str(error)[:1000]}
            event.set()
