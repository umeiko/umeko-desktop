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

IGNORED_DIRS = frozenset({'__pycache__', '.git', '.venv', '.mypy_cache', '.pytest_cache'})
IGNORED_FILES = frozenset({'.DS_Store', 'Thumbs.db'})
IGNORED_SUFFIXES = frozenset({'.pyc', '.pyo', '.tmp', '.swp', '.swx'})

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


def snapshot_widget_tree(root: Path) -> dict[str, tuple[int, int, str]]:
    """Take a lock-free recursive snapshot of files under ``root``.

    Uses ``os.scandir`` inside ``with`` blocks so directory handles close
    immediately (never locking folders on Windows) and tracks newly added
    subdirectories and deleted files automatically.
    """
    result: dict[str, tuple[int, int, str]] = {}
    root = Path(root)
    if not root.is_dir() or _is_link_or_junction(root):
        return result
    stack = [('', root)]
    count = 0
    while stack:
        prefix, folder = stack.pop()
        try:
            with os.scandir(folder) as entries:
                items = list(entries)
        except OSError:
            continue
        for item in items:
            name = item.name
            entry_path = Path(item.path)
            if _is_link_or_junction(entry_path):
                continue
            try:
                is_dir = item.is_dir(follow_symlinks=False)
            except OSError:
                continue
            if is_dir:
                if name in IGNORED_DIRS or name.casefold() in {d.casefold() for d in IGNORED_DIRS}:
                    continue
                next_prefix = f'{prefix}{name}/'
                stack.append((next_prefix, entry_path))
                continue
            if name in IGNORED_FILES or name.casefold() in {f.casefold() for f in IGNORED_FILES}:
                continue
            if any(name.casefold().endswith(suffix) for suffix in IGNORED_SUFFIXES):
                continue
            try:
                info = item.stat(follow_symlinks=False)
            except OSError:
                continue
            if not stat.S_ISREG(info.st_mode):
                continue
            count += 1
            if count > MAX_WATCH_FILES:
                return result
            digest = ''
            if info.st_size <= SMALL_HASH_LIMIT and count <= 256:
                try:
                    digest = hashlib.sha1(entry_path.read_bytes()).hexdigest()
                except OSError:
                    continue
            result[prefix + name] = (info.st_mtime_ns, info.st_size, digest)
    return result


class WidgetHotReloadWatcher(QObject):
    """Debounced, lock-free recursive watcher for custom user Widgets only."""

    reloadTriggered = Signal(str, str, list)

    def __init__(self, parent=None, *, poll_ms=150, debounce_ms=250):
        super().__init__(parent)
        self._poll_ms = max(30, int(poll_ms))
        self._debounce_ms = max(20, int(debounce_ms))
        self._watched: dict[str, dict] = {}
        self._pending: dict[str, set[str]] = {}
        self._timers: dict[str, QTimer] = {}
        self._poll = QTimer(self)
        self._poll.setInterval(self._poll_ms)
        self._poll.timeout.connect(self._scan)

    @property
    def watched_ids(self) -> set[str]:
        return set(self._watched)

    def set_timings(self, *, poll_ms=None, debounce_ms=None):
        if poll_ms is not None:
            self._poll_ms = max(10, int(poll_ms))
            self._poll.setInterval(self._poll_ms)
        if debounce_ms is not None:
            self._debounce_ms = max(10, int(debounce_ms))
            for timer in self._timers.values():
                timer.setInterval(self._debounce_ms)

    def watch(self, identifier: str, path: Path, entry: dict):
        if not identifier or not isinstance(entry, dict) or entry.get('builtin'):
            return
        folder = Path(path)
        self._watched[identifier] = {
            'path': folder,
            'entry': dict(entry),
            'snapshot': snapshot_widget_tree(folder),
        }
        self._pending.pop(identifier, None)
        if identifier in self._timers:
            self._timers[identifier].stop()
        if not self._poll.isActive():
            self._poll.start()

    def refresh_baseline(self, identifier: str, path: Path, entry: dict):
        if identifier not in self._watched:
            return
        if entry.get('builtin'):
            self.unwatch(identifier)
            return
        folder = Path(path)
        self._watched[identifier] = {
            'path': folder,
            'entry': dict(entry),
            'snapshot': snapshot_widget_tree(folder),
        }
        self._pending.pop(identifier, None)
        if identifier in self._timers:
            self._timers[identifier].stop()

    def unwatch(self, identifier: str):
        self._watched.pop(identifier, None)
        self._pending.pop(identifier, None)
        timer = self._timers.pop(identifier, None)
        if timer is not None:
            timer.stop()
            timer.deleteLater()
        if not self._watched and self._poll.isActive():
            self._poll.stop()

    def close(self):
        self._poll.stop()
        for timer in list(self._timers.values()):
            timer.stop()
            timer.deleteLater()
        self._timers.clear()
        self._pending.clear()
        self._watched.clear()

    def poll_now(self):
        """Force an immediate directory scan (useful for deterministic tests)."""
        self._scan()

    def _scan(self):
        for identifier, record in list(self._watched.items()):
            current = snapshot_widget_tree(record['path'])
            previous = record['snapshot']
            if current == previous:
                continue
            changed = {
                rel for rel in set(previous) | set(current)
                if previous.get(rel) != current.get(rel)
            }
            record['snapshot'] = current
            if not changed:
                continue
            bucket = self._pending.setdefault(identifier, set())
            bucket.update(changed)
            timer = self._timers.get(identifier)
            if timer is None:
                timer = QTimer(self)
                timer.setSingleShot(True)
                timer.setInterval(self._debounce_ms)
                timer.timeout.connect(lambda wid=identifier: self._flush(wid))
                self._timers[identifier] = timer
            timer.start(self._debounce_ms)

    def _flush(self, identifier: str):
        changed = sorted(self._pending.pop(identifier, set()))
        record = self._watched.get(identifier)
        if not changed or record is None:
            return
        kind = classify_widget_changes(changed, record['entry'])
        self.reloadTriggered.emit(identifier, kind, changed)


_SDK_JS = """(function() {
  if (window.umeko) return;
  const scripts = document.getElementsByTagName("script");
  const current = document.currentScript || scripts[scripts.length - 1];
  const src = current ? current.getAttribute("src") || "" : "";
  const tokenMatch = new URL(src, window.location.href).pathname.match(/^\\/([^/]+)\\/_umeko\\/sdk\\.js$/);
  const base = tokenMatch ? "/" + tokenMatch[1] + "/_umeko" : "/_umeko";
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
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ method: String(method || ""), arguments: args || {} })
    });
    return await res.json();
  }
  async function saveConfig(config) {
    const res = await fetch(base + "/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ config: config || {} })
    });
    return await res.json();
  }
  async function reload() {
    const res = await fetch(base + "/reload", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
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
            def _authorized(self, parts):
                with owner._lock:
                    widget_id, root, token = owner._widget_id, owner._root, owner._token
                if not widget_id or root is None or len(parts) < 3 or not secrets.compare_digest(parts[1], token):
                    return '', None, ''
                return widget_id, root, token

            def _same_origin(self):
                origin = self.headers.get('Origin')
                if not origin:
                    return True
                expected = f'http://127.0.0.1:{owner._server.server_port}'
                return origin == expected

            def _send_json(self, status_code, payload):
                raw = json.dumps(payload, ensure_ascii=False).encode('utf-8')
                self.send_response(status_code)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(raw)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Referrer-Policy', 'no-referrer')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                self._serve_get(True)

            def do_HEAD(self):
                self._serve_get(False)

            def _serve_get(self, send_body):
                parsed = urlsplit(self.path)
                parts = unquote(parsed.path).split('/')
                widget_id, root, _ = self._authorized(parts)
                if not widget_id or root is None:
                    self.send_error(404)
                    return
                relative = parts[2:]
                if relative == ['_umeko', 'sdk.js']:
                    data = _SDK_JS.encode('utf-8')
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/javascript; charset=utf-8')
                    self.send_header('Content-Length', str(len(data)))
                    self.send_header('Cache-Control', 'no-store')
                    self.send_header('X-Content-Type-Options', 'nosniff')
                    self.end_headers()
                    if send_body:
                        self.wfile.write(data)
                    return
                if relative == ['_umeko', 'state']:
                    payload = owner._invoke_main('state', widget_id, {})
                    self._send_json(200 if payload.get('ok', True) else 400, payload)
                    return
                if relative == ['_umeko', 'events']:
                    query = parse_qs(parsed.query)
                    try:
                        after = int(query.get('after', ['0'])[0])
                    except ValueError:
                        after = 0
                    with owner._lock:
                        rows = [item for item in owner._events if item['seq'] > after]
                    self._send_json(200, {'ok': True, 'events': rows})
                    return
                if any(not part or part.startswith('.') or '\\' in part or '\0' in part for part in relative):
                    self.send_error(404)
                    return
                try:
                    candidate = root.joinpath(*relative)
                    if _is_link_or_junction(candidate):
                        raise OSError('Blocked symlink')
                    target = candidate.resolve(strict=True)
                    if not target.is_relative_to(root) or target.suffix.lower().lstrip('.') not in STATIC_WEB_SUFFIXES:
                        raise OSError('Blocked static path')
                    info = target.lstat()
                    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_WEB_ASSET_BYTES:
                        raise OSError('Blocked file size or type')
                    data = target.read_bytes()
                    ctype = 'text/html; charset=utf-8' if target.suffix.lower() in ('.html', '.htm') else (
                        mimetypes.guess_type(target.name)[0] or 'application/octet-stream'
                    )
                    self.send_response(200)
                    self.send_header('Content-Type', ctype)
                    self.send_header('Content-Length', str(len(data)))
                    self.send_header('Cache-Control', 'no-store')
                    self.send_header('Referrer-Policy', 'no-referrer')
                    self.send_header('X-Content-Type-Options', 'nosniff')
                    self.end_headers()
                    if send_body:
                        self.wfile.write(data)
                except (OSError, ValueError):
                    if not self.wfile.closed:
                        try:
                            self.send_error(404)
                        except OSError:
                            pass

            def do_POST(self):
                parsed = urlsplit(self.path)
                parts = unquote(parsed.path).split('/')
                widget_id, root, _ = self._authorized(parts)
                if not widget_id or root is None or not self._same_origin():
                    self.send_error(403)
                    return
                relative = parts[2:]
                if relative not in (['_umeko', 'call'], ['_umeko', 'config'], ['_umeko', 'reload']):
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
        self._dispatchRequested.emit(action, widget_id, body, (event, box))
        if not event.wait(timeout=timeout):
            return {'ok': False, 'error': 'Widget web bridge timed out'}
        return box.get('result', {'ok': False, 'error': 'Widget web bridge failed'})

    def _handle_on_main(self, action, widget_id, body, waiter):
        event, box = waiter
        try:
            if self.m.closed or self.m._page != widget_id or self.m.is_builtin(widget_id):
                box['result'] = {'ok': False, 'error': 'Widget page is no longer active'}
                event.set()
                return
            if action == 'state':
                page = self.m.page
                theme_style = getattr(self.m.b, 'themeStyle', {}) or {}
                config = getattr(self.m.b, 'config', {}) or {}
                box['result'] = {
                    'ok': True,
                    'id': widget_id,
                    'session': self.m.session,
                    'config': page.get('config', {}),
                    'language': getattr(self.m.b, 'language', 'zh'),
                    'uiRevision': page.get('uiRevision', 0),
                    'hotReload': page.get('hotReload', False),
                    'colors': theme_style.get('colors', {}),
                    'theme': {
                        'base': theme_style.get('base', config.get('theme', 'light')),
                        'fontFamily': config.get('fontFamily', ''),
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
                    self._pending_calls[req_id] = (event, box)
                return
            box['result'] = {'ok': False, 'error': 'Unknown bridge action'}
            event.set()
        except Exception as error:
            box['result'] = {'ok': False, 'error': str(error)[:1000]}
            event.set()
