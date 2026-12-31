"""Host bindings for the built-in Database widget and its session lease.

The manager deliberately keeps the engine dormant while the UI is reading
metadata.  ``bridge.json`` and the per-session trace sidecars are the cold
read format, so opening Settings after a restart does not allocate engine
processes or model memory.
"""
import os
import hashlib
from .database_sources import SourceOperations
from .workbench import allowed_widget
from .database_knowledge import KnowledgeOperations
import json
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from functools import cache
from http.client import HTTPConnection, HTTPException
import re
import shutil
import stat
import sys
import sysconfig
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, Signal, Property, Slot

from .model_groups import GROUP_MODEL, GROUP_PROVIDER

SUPPORTED = sys.platform == 'win32' and sysconfig.get_platform() == 'win-amd64'
TABLE_SUFFIXES = ('.xlsx', '.xls', '.csv')
# measured by the engine side, 2026-12-16; the bridge's START_ERROR is the final guard
HOME_LIMIT, ENGINE_LIMIT, WEIGHTS_LIMIT, EXPORT_LIMIT = 104, 157, 244, 200
HB_HOME_LIMIT = 94
PATH_ERROR = '数据库的数据或组件文件夹路径太长，Windows 无法创建需要的文件。请在 Umeko Desktop 设置的「Umeko 数据缓存目录」里把数据目录迁移到路径更短的文件夹（例如 C:\\Umeko）；如果另行设置过「本地能力管理 → 存储位置」，请一并迁移到路径更短的文件夹，然后再试。'
ASSETS = ('data-qa-engine', 'data-qa-bge-base-zh')
SELECTORS = ('data-qa', *ASSETS)
TOOLS = tuple('mcp__umeko_database__' + name for name in ('add_data_file', 'data_status', 'list_data', 'ask'))
INTERNAL_SERVER = 'umeko_database'


def check_tables(database, record, tables):
    """Use one native check per drop/send, isolating bad files only on failure."""
    if not tables:
        return [], []
    try:
        database.preflight(record, tables)
        return [], []
    except ValueError as error:
        batch_error = str(error)

    def message(item, error):
        return f"{item.get('name') or Path(item['path']).name}：{error}"

    if len(tables) == 1:
        return tables, [message(tables[0], batch_error)]
    rejected, errors = [], []
    for item in tables:
        try:
            database.preflight(record, [item])
        except ValueError as error:
            rejected.append(item)
            errors.append(message(item, error))
    # Storage capacity is checked against the whole batch. A collection
    # may be too large even when every individual file fits.
    return (rejected, errors) if rejected else (tables, [batch_error])


class DatabaseRequestError(RuntimeError):
    """HTTP failure preserving the engine's structured error payload."""
    def __init__(self, status, payload):
        self.status = status
        self.payload = payload if isinstance(payload, dict) else {}
        error = self.payload.get('error')
        detail = error if isinstance(error, dict) else {}
        self.code = next((v for v in (self.payload.get('error_code'), detail.get('code'), error)
                          if isinstance(v, str) and v), '')
        messages = {
            'pdf_no_extractable_text': '该 PDF 未包含可提取的文字（可能是扫描图片），请先 OCR 处理后再导入。',
            'encrypted_document': '该文档已加密或受密码保护，请先取消密码后再导入。',
            'empty_document': '该文档是空的，没有可索引的文字内容。',
            'schema_changed': '原数据表结构已变更，请重新导入预览后再提交。',
            'preview_expired': '导入预览已过期，请重新选择文件生成预览。',
            'preview_not_found': '导入预览已过期，请重新选择文件生成预览。',
        }
        super().__init__(messages.get(self.code) or detail.get('message') or self.payload.get('message')
                         or self.code or '数据库服务请求失败')


LEGACY = dict(bridge_version='0.3.0', protocol_version=3, document_formats=[],
              capabilities=['scopes_v3', 'schema_v1', 'lazy_stdio', 'history_v1'])


def engine_info(engine):
    if engine:
        try:
            info = json.loads(Path(engine).with_name('capabilities.json').read_text('utf8'))
            if isinstance(info, dict) and isinstance(info.get('capabilities'), list):
                return {**LEGACY, **info}
        except (OSError, ValueError):
            pass
    return LEGACY.copy()


def path_fits(path, limit):
    return len(str(Path(path).resolve()).encode('utf-16-le')) <= limit * 2


def remove_deleted_homes(root, homes, deleted, daemon=None):
    # Snapshot metadata before deletion, then act only on successful deletions.
    def writable_retry(function, path, error):
        if not isinstance(error, PermissionError) or function not in (os.unlink, os.rmdir):
            raise error
        if os.name == 'nt':
            os.chmod(path, stat.S_IWRITE)
        else:
            os.chmod(Path(path).parent, stat.S_IRWXU)
        function(path)

    retained = {key for sid, key in homes.items() if sid not in deleted}
    for sid in deleted:
        key = homes.get(sid)
        if not isinstance(key, str) or not re.fullmatch(r'[0-9a-f]{12,32}', key):
            continue
        if daemon and key not in retained:
            # A broken daemon must never block conversation deletion forever.
            # The purge journal is durable, so a later daemon wake can retry it.
            try:
                daemon.worker.submit(daemon.purge, key).result(timeout=getattr(daemon, 'PURGE_TIMEOUT', 2))
            except (FutureTimeout, OSError, RuntimeError):
                # Preserve the retry request even when purge itself failed
                # before it could append to the daemon journal.
                daemon.home.mkdir(parents=True, exist_ok=True)
                journal = daemon.home / 'pending-deletes.json'
                try:
                    queue = json.loads(journal.read_text('utf8')) if journal.exists() else []
                except (OSError, ValueError):
                    queue = []
                if key not in queue:
                    queue.append(key)
                    tmp = journal.with_suffix('.tmp')
                    tmp.write_text(json.dumps(queue), encoding='utf8')
                    tmp.replace(journal)
        if key not in retained:
            (root / f'session-{key}.origins.json').unlink(missing_ok=True)
        folder = root / key
        if key in retained or not folder.exists() or folder.is_symlink() or folder.is_junction():
            continue
        if folder.resolve().parent == root.resolve():
            shutil.rmtree(folder, onexc=writable_retry)


def release(record):
    grant = getattr(record, 'data_grant', None)
    if grant:
        daemon, key, generation, *_ = grant
        record.data_grant = None
        try:
            daemon.worker.submit(daemon.revoke, key, generation)
        except RuntimeError:
            pass
    record.data_learning = set()
    lease = getattr(record, 'data_lease', None)
    if lease:
        server, session, _ = lease
        server.data_grants.revoke(session)
        record.data_lease = None
    record.data_generation = None
    record.data_starting = False


def data_records(pool):
    return [r for r in tuple(pool.records.values()) if getattr(r, 'data_lease', None) or getattr(r, 'data_grant', None)
            or (getattr(r, 'data_requested', False) and r.process)]


def data_busy(records):
    return any(getattr(r, 'busy', False) or getattr(r, "data_learning", None) or getattr(r, 'subagents_active', False) or getattr(r, 'background_jobs_active', False)
               for r in records)


def data_occupancy(pool, database=None):
    """Return the stable local-capability blocker for Database.

    Database rows are session-scoped, so protection is checked on the same
    records that hold a lease or grant.  ``database`` is optional to keep this
    helper usable with the lightweight pools used by management code.
    """
    if database is not None and getattr(database, 'building', False):
        return 'data_building'
    records = data_records(pool) if pool else []
    if data_busy(records) or any(getattr(pool, 'protected', lambda record: False)(r) for r in records):
        return 'data_session'
    return ''


def retire_idle(pool):
    records = data_records(pool)
    if data_busy(records) or any(getattr(pool, 'protected', lambda _: False)(r) for r in records):
        raise ValueError('Database 正在被相关对话使用，请先结束对应任务。')
    # retire() clears record.process synchronously.
    processes = tuple(r.process for r in records if getattr(r, 'process', None))
    for record in records:
        pool.retire(record)
        record.data_requested = False
    return processes



class DaemonProcess:
    """Keep the process handle until the exit watcher has finished."""
    def __init__(self, job, engine, home, env, secret):
        import msvcrt
        from .bash_job_windows import launch, environment_block
        from .windows_job import close_handle
        self.done = threading.Event()
        reader, writer = os.pipe()
        with os.fdopen(writer, 'wb') as pipe, os.fdopen(reader, 'rb'), open(os.devnull, 'wb') as sink:
            handles = [msvcrt.get_osfhandle(fd) for fd in (reader, sink.fileno())]
            for h in handles:
                os.set_handle_inheritable(h, True)
            info = launch({'args': [str(engine), 'daemon', '--host-managed', str(home)],
                           'cwd': str(engine.parent)}, job, *handles, env=environment_block(env))
            self.pid = info.pid

            def watch():
                from .bash_job_windows import wait_process
                wait_process(info.process, 0xffffffff)
                close_handle(info.process)
                self.done.set()

            threading.Thread(target=watch, daemon=True).start()
            pipe.write(json.dumps({'admin_token': secret}).encode() + b'\n')

    def poll(self):
        return 1 if self.done.is_set() else None


class SharedDataDaemon:
    """Only the FIFO worker touches process state, grants or the purge journal."""
    PURGE_TIMEOUT = 2.0

    def __init__(self, home):
        self.home = home
        self.worker = ThreadPoolExecutor(1, thread_name_prefix='data-daemon')
        self.active_tokens = {}
        self.proc = self.job = self.port = self.admin = None
        self.config = None
        self.closed = threading.Event()
        self.on_restart = self.on_health = None
        self.health_info = None
        self.journal = home / 'ephemeral-docs.json'
        try:
            entries = json.loads(self.journal.read_text('utf8'))
            self.ephemeral = frozenset((k, d) for k, d in entries
                                       if re.fullmatch('[a-zA-Z0-9_-]+', k)
                                       and re.fullmatch('[a-zA-Z0-9_-]+', d))
        except (OSError, ValueError, TypeError):
            self.ephemeral = frozenset()
        self.stale = self.ephemeral

    def _save_documents(self, entries):
        tmp = self.journal.with_suffix('.tmp')
        tmp.write_text(json.dumps(sorted(entries)), 'utf8')
        tmp.replace(self.journal)
        self.ephemeral = entries

    def track_document(self, key, doc_id):
        try:
            self._save_documents(self.ephemeral | {(key, doc_id)})
        except OSError:
            self.request('DELETE', f'/admin/sessions/{key}/documents/{doc_id}', timeout=30)
            raise

    def cleanup_documents(self, key=None):
        if not self.live() or 'documents_v1' not in (self.health_info or {}).get('capabilities', []):
            self.stale |= {(k, d) for k, d in self.ephemeral if k == key}
            return
        for session, doc_id in self.ephemeral if key is not None else self.stale:
            if key is not None and session != key:
                continue
            try:
                self.request('DELETE', f'/admin/sessions/{session}/documents/{doc_id}', timeout=30)
            except DatabaseRequestError as exc:
                if exc.code not in ('document_not_found', 'doc_not_found', 'unknown_session'):
                    self.stale |= {(session, doc_id)}
                    continue
            except (OSError, HTTPException):
                self.stale |= {(session, doc_id)}
                continue
            self._save_documents(self.ephemeral - {(session, doc_id)})
            self.stale -= {(session, doc_id)}

    @staticmethod
    def _scopes(scopes):
        if scopes is None:
            return []
        if isinstance(scopes, dict):
            scopes = [scopes]
        if not isinstance(scopes, (list, tuple)) or len(scopes) > 8:
            raise ValueError('数据库服务请求失败')
        result = []
        seen = set()
        for row in scopes:
            if not isinstance(row, dict):
                raise ValueError('数据库服务请求失败')
            key, kind = row.get('id'), row.get('kind')
            if (not isinstance(key, str) or not re.fullmatch('global|[0-9a-f]{12,32}', key)
                    or kind not in ('global', 'project') or (kind == 'global') != (key == 'global')):
                raise ValueError('数据库服务请求失败')
            if key not in seen:
                seen.add(key)
                result.append(dict(id=key, kind=kind))
        return result

    def request(self, method, path, body=None, timeout=5, headers=None):
        client = HTTPConnection('127.0.0.1', self.port, timeout=timeout)
        try:
            request_headers = {'Authorization': 'Bearer ' + self.admin,
                               'Content-Type': 'application/json'}
            if headers:
                request_headers.update({str(key): str(value) for key, value in headers.items()})
            client.request(method, path, json.dumps(body) if body else None,
                           request_headers)
            response = client.getresponse()
            raw = response.read()
            try:
                payload = json.loads(raw.decode('utf-8')) if raw else {}
            except (UnicodeError, ValueError):
                payload = {'error': raw.decode('utf-8', errors='replace') if raw else ''}
            if not 200 <= response.status < 300:
                raise DatabaseRequestError(response.status, payload)
            return payload
        finally:
            client.close()

    def json_request(self, method, path, body=None, timeout=10, headers=None):
        return self.request(method, path, body, timeout, headers)

    def live(self):
        return self.proc is not None and self.proc.poll() is None

    def stop(self):
        if self.job is None:
            return
        from .bash_job_windows import cleanup
        from .windows_job import close_handle
        try:
            if self.live() and self.port:
                try:
                    self.request('POST', '/retire', timeout=2)
                    self.proc.done.wait(2)
                except (OSError, RuntimeError, HTTPException):
                    pass
            if cleanup(self.job)['remaining']:
                raise RuntimeError('数据库服务未能完全退出')
        finally:
            close_handle(self.job)
            self.proc = self.job = self.port = self.admin = None

    def retire(self):
        self.stale |= self.ephemeral
        self.cleanup_documents()
        self.active_tokens.clear()
        self.config = None
        self.stop()

    def monitor(self, proc):
        proc.done.wait()
        if not self.closed.is_set():
            try:
                self.worker.submit(self.recover, proc)
            except RuntimeError:
                pass

    def recover(self, proc=None):
        if (proc is None or proc is self.proc) and self.active_tokens and not self.live():
            config = self.config
            if not config:
                return
            self.ensure(*config)
            if self.on_restart:
                self.on_restart()

    def ensure(self, engine, weights):
        if self.live():
            return
        from .windows_job import create_kill_on_close_job
        self.stop()
        self.config = engine, weights
        self.home.mkdir(parents=True, exist_ok=True)
        env = {k:v for k,v in os.environ.items() if not k.upper().startswith('RUBIK_')}
        bypass = ','.join(filter(None, [env.pop('NO_PROXY', ''), env.pop('no_proxy', ''), '127.0.0.1,localhost,::1']))
        env['NO_PROXY'] = bypass  # CreateProcessW resolves both spellings case-insensitively.
        try:
            idle = int(env.get('UMEKO_DATABASE_EMBED_IDLE_SECONDS', '180'))
        except ValueError:
            idle = 180
        env.update(RUBIK_HOME=str(self.home), RUBIK_HB_HOME=str(self.home.parent / 'hb'),
                   RUBIK_WEIGHTS=str(weights), RUBIK_EMBED_MODEL='bge-base-zh-v1.5',
                   OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', MKL_NUM_THREADS='1', NUMEXPR_NUM_THREADS='1',
                   RUBIK_EMBED_IDLE_SECONDS=str(idle if idle > 0 else 180), RUBIK_DISABLE_STARTUP_WARM='1',
                   RUBIK_KNOWLEDGE_CACHE_BUDGET_BYTES='134217728', RUBIK_KNOWLEDGE_CACHE_IDLE_S='300',
                   RUBIK_KNOWLEDGE_CACHE_CAPACITY='4', RUBIK_STRICT_SOURCE_CHAT_MODEL='1',
                   RUBIK_ADMIN_ONLY='1',
                   RUBIK_DISABLE_ASSIST_BACKFILL='1')
        self.admin = secrets.token_urlsafe(32)
        self.job = create_kill_on_close_job()
        try:
            self.proc = DaemonProcess(self.job, Path(engine), self.home, env, self.admin)
            deadline = time.monotonic() + 45
            while self.live() and not self.closed.is_set() and time.monotonic() < deadline:
                try:
                    info = json.loads((self.home / 'service.json').read_text('utf8'))
                    if info.get('pid') == self.proc.pid and info.get('shared') and 30000 <= info['port'] < 40000:
                        self.port = info['port']
                        self.health_info = self.request('GET', '/health', timeout=2)
                        if self.on_health:
                            self.on_health()
                        break
                except (OSError, ValueError, KeyError, HTTPException):
                    pass
                self.proc.done.wait(.075)
            else:
                raise RuntimeError('数据库服务启动失败')
            self._drain_pending_journal()
            self.cleanup_documents()
            for key, grant in self.active_tokens.items():
                self.register(key, grant)
            threading.Thread(target=self.monitor, args=(self.proc,), daemon=True).start()
        except Exception:
            self.stop()
            raise

    def register(self, key, grant, headers=None):
        generation, token, exports, scopes = grant
        body = dict(session_id=key, token=token, export_dir=str(exports), read_scopes=self._scopes(scopes))
        self.request('POST', '/admin/sessions', body, 30, headers)
        self.active_tokens[key] = grant

    def activate(self, engine, weights, key, grant):
        self.ensure(engine, weights)
        self.register(key, grant)

    def _queue_pending_delete(self, key):
        self.home.mkdir(parents=True, exist_ok=True)
        path = self.home / 'pending-deletes.json'
        try:
            queue = json.loads(path.read_text('utf8')) if path.exists() else []
            if not isinstance(queue, list):
                queue = []
        except (OSError, UnicodeError, ValueError):
            queue = []
        if key not in queue:
            queue.append(key)
            tmp = path.with_suffix('.tmp')
            tmp.write_text(json.dumps(queue), encoding='utf8')
            tmp.replace(path)

    def _drain_pending_journal(self):
        path = self.home / 'pending-deletes.json'
        if not path.exists():
            return
        try:
            queue = json.loads(path.read_text('utf8'))
            queue = [key for key in queue if isinstance(key, str)] if isinstance(queue, list) else []
        except (OSError, UnicodeError, ValueError):
            queue = []
        remaining = []
        deadline = time.monotonic() + self.PURGE_TIMEOUT
        for key in queue:
            if not re.fullmatch('[0-9a-f]{12,32}', key):
                continue
            if time.monotonic() >= deadline:
                remaining.append(key)
                continue
            try:
                self.request('DELETE', f'/admin/sessions/{key}', timeout=self.PURGE_TIMEOUT)
            except (OSError, RuntimeError, HTTPException):
                remaining.append(key)
        if remaining:
            path.write_text(json.dumps(remaining), encoding='utf8')
        else:
            try:
                path.unlink()
            except OSError:
                pass

    def revoke(self, key, gen):
        if self.active_tokens.get(key, (None,))[0] != gen:
            return
        del self.active_tokens[key]
        if self.live():
            try:
                self.request('DELETE', f'/admin/sessions/{key}/token')
            except (OSError, RuntimeError, HTTPException):
                self.stop()
                self.recover()

    def purge(self, key):
        self.active_tokens.pop(key, None)
        if self.live():
            try:
                self.request('DELETE', f'/admin/sessions/{key}', timeout=self.PURGE_TIMEOUT)
                return
            except (OSError, RuntimeError, HTTPException):
                self.stop()
        self._queue_pending_delete(key)
        self.recover()

    def close(self):
        self.closed.set()
        try:
            self.worker.submit(self.retire).result(timeout=self.PURGE_TIMEOUT + 1)
        except FutureTimeout:
            # Keep the queued retirement alive while the last bounded request exits.
            pass
        finally:
            self.worker.shutdown(wait=False)


class DatabaseManager(KnowledgeOperations, SourceOperations):
    """Own the private engine and marshal worker completions back to Qt."""
    changed = Signal()
    installedChanged = Signal()
    sourcesChanged = Signal()
    historyCleared = Signal()
    viewRequested = Signal(str, str)
    tracesChanged = Signal()
    traceRowsReady = Signal(str, 'QVariantList')
    _completed = Signal(object, object, object)
    _restarted = Signal()

    def __init__(self, backend):
        super().__init__(backend if isinstance(backend, QObject) else None)
        self.b = backend
        self.manager = backend.localCapabilities
        self.private_root = Path(backend.store.directory) / 'cowork' / 'data-private'
        self.daemon = SharedDataDaemon(self.private_root / 'shared')
        self._completed.connect(self._finish)
        self._restarted.connect(self._restart)
        self.daemon.on_restart = self._restarted.emit
        self._rows = {}
        self._pending = set()
        self._build_grants = {}
        self._starter_deadlines = {}
        self._asks = {}
        self._trace_request = 0
        self._writes = 0
        self._closed = False
        self._daemon_epoch = 0
        self._start_operations = 0
        self._last_error = ''
        self._installed = self.installed
        self._init_knowledge()
        self._disk = self._engine_info()
        self.daemon.on_health = self.changed.emit
        if hasattr(self.manager, 'assetsChanged'):
            self.manager.assetsChanged.connect(self._assets)
        self.timer = QTimer(self)
        self.timer.setInterval(1500)
        self.timer.timeout.connect(self._poll)
        self.renewal = QTimer(self)
        self.renewal.setInterval(300000)
        self.renewal.timeout.connect(self._renew)

    def _start_begin(self):
        self._start_operations += 1
        self.changed.emit()

    def _start_end(self, error=None):
        self._start_operations = max(0, self._start_operations - 1)
        if error:
            self._last_error = str(error)
        elif self.daemon.live():
            self._last_error = ''
        self.changed.emit()

    def _submit(self, fn, done):
        if self._closed:
            return

        def complete(task):
            error = task.exception()
            if not self._closed:
                self._completed.emit(done, None if error else task.result(), error)
        try:
            task = self.daemon.worker.submit(fn)
        except RuntimeError:
            if not self._closed:
                raise
            return
        task.add_done_callback(complete)

    @Slot(object, object, object)
    def _finish(self, done, result, error):
        if not self._closed:
            done(result, error)

    def _current(self):
        return getattr(self.b, '_view', None)

    def _records(self):
        return tuple(getattr(getattr(self.b, '_pool', None), 'records', {}).values())

    def widget_changed(self):
        for record in self._records():
            enabled = self.enabled_for(record)
            if not enabled:
                release(record)
            self._send(record, 'database_set_enabled', enabled=enabled)
        self.changed.emit()

    def upload_documents_for_turn(self, key, items, workdir=None, workspace=None):
        """FIFO worker transaction. Publish attachments only after the whole batch succeeds."""
        if self.b.store.data['agent'].get('safeMode'):
            raise ValueError('安全模式下数据库暂停使用。关闭安全模式后即可继续。')
        if not key or not self.supportsDocuments:
            raise ValueError('当前本地数据引擎版本较旧，更新组件后可使用参考文档与业务规则功能。')
        endpoint = f'/admin/sessions/{key}/documents'
        uploaded = []
        name = ''
        try:
            for item in items:
                name = item.get('name') or Path(str(item.get('path') or '')).name
                path = self._local_path(item.get('path'))
                if item.get('databaseUsage') not in ('turn_ref', 'library'):
                    raise ValueError('数据库服务请求失败')
                self._knowledge_preflight('document-check', path)
                doc = self._admin_work('session', key, 'POST', endpoint,
                                       dict(path=path, display_name=name), timeout=180,
                                       workdir=workdir, workspace=workspace)
                doc_id = doc['id']
                if item['databaseUsage'] == 'turn_ref':
                    self.daemon.track_document(key, doc_id)
                uploaded.append((doc_id, name))
        except Exception as exc:
            self.rollback_documents(key, uploaded)
            raise ValueError(f'{name}：{exc}') from exc
        return uploaded

    def rollback_documents(self, key, uploaded):
        """Undo only this unsent batch, preserving earlier clarification references."""
        for doc_id, _ in reversed(uploaded):
            pair = (key, doc_id)
            try:
                self.daemon.request('DELETE', f'/admin/sessions/{key}/documents/{doc_id}', timeout=30)
                if pair in self.daemon.ephemeral:
                    self.daemon._save_documents(self.daemon.ephemeral - {pair})
                self.daemon.stale -= {pair}
            except (OSError, RuntimeError, HTTPException):
                self.daemon.stale |= {pair}
                if pair not in self.daemon.ephemeral:
                    self.daemon._save_documents(self.daemon.ephemeral | {pair})

    def cleanup_documents(self, record):
        key = self._key(record)
        record.database_turn_daemon = None
        if key:
            self.daemon.worker.submit(self.daemon.cleanup_documents, key)

    def _engine_info(self):
        return engine_info((self.manager.paths(ASSETS[0]) or {}).get('engine') if self.installed else None)

    @Property(bool, notify=changed)
    def engineVersionMismatch(self):
        health = self.daemon.health_info if self.daemon.live() else None
        if health is None:
            return False
        version = health.get('bridge_version') or (health.get('versions') or {}).get('bridge') or '0.3.0'
        return version != self._disk['bridge_version']

    @Property('QStringList', notify=changed)
    def capabilities(self):
        caps = self._disk['capabilities']
        if self.daemon.live() and self.daemon.health_info is not None:
            online = self.daemon.health_info.get('capabilities', LEGACY['capabilities']) or []
            caps = [c for c in caps if c in online]
        return list(caps)

    @Property(bool, notify=changed)
    def supportsDocuments(self):
        return 'documents_v1' in self.capabilities

    @Property(bool, notify=changed)
    def supportsKnowledge(self):
        return 'knowledge_v1' in self.capabilities

    @Property(bool, notify=changed)
    def supportsKnowledgePreview(self):
        return 'knowledge_preview_v1' in self.capabilities

    @Property(bool, notify=changed)
    def supportsMultisourceAsk(self):
        return 'multisource_ask_v1' in self.capabilities

    def _assets(self):
        self._disk = self._engine_info()
        if self.installed != self._installed:
            self._installed = self.installed
            self.installedChanged.emit()
            self.widget_changed()
        else:
            self.changed.emit()

    @Property(bool, constant=True)
    def supported(self):
        return SUPPORTED

    @Property(bool, notify=installedChanged)
    def installed(self):
        return self.supported and all(self.manager.paths(a) for a in ASSETS)

    @Property(str, notify=changed)
    def version(self):
        return ' · '.join(str(row.get('version', '')) for row in self.manager.displayAssets
                          if row.get('id') in ASSETS)

    @Property(bool, notify=changed)
    def defaultEnabled(self):
        return bool(self.b.store.data['desktop'].get('databaseDefaultEnabled', True))

    @Slot(bool)
    def setDefaultEnabled(self, enabled):
        self.b.store.data['desktop']['databaseDefaultEnabled'] = enabled
        self.b.store.save()
        self.changed.emit()

    def _meta(self, record):
        return self.b.store.data['sessionMeta'].get(record.id, {})

    def _remote_workspace(self, workspace):
        lookup = getattr(self.b, "_remote_project_for_workspace", None)
        return bool(lookup(workspace)) if callable(lookup) else False

    def _session_supported(self, record):
        return (record is not None and not getattr(record, "external_pi", False)
                and not self._remote_workspace(getattr(record, "workspace", "")))

    @Property(bool, notify=changed)
    def sessionSupported(self):
        return self._session_supported(self._current())

    @Property(str, notify=changed)
    def unavailableReason(self):
        return self._unavailable_reason(self._current())

    def _unavailable_reason(self, record):
        workspace = getattr(record, 'workspace', '') if record else ''
        if self._remote_workspace(workspace):
            return '远程工作区暂不支持本地数据库。'
        if record is not None and getattr(record, 'external_pi', False):
            return '外部 Pi 会话暂不支持本地数据库。'
        if self.b.store.data.get('agent', {}).get('safeMode'):
            return '安全模式下数据库暂停使用。关闭安全模式后即可继续。'
        return ''

    @Property(str, notify=changed)
    def lastError(self):
        return self._last_error

    @Property(bool, notify=changed)
    def guideDismissed(self):
        return bool(self.b.store.data.setdefault('desktop', {}).get('databaseGuideDismissed', False))

    @Property(bool, notify=changed)
    def firstQuerySucceeded(self):
        return bool(self.b.store.data.setdefault('desktop', {}).get('databaseFirstSuccess', False))

    @Slot(bool)
    def setGuideDismissed(self, dismissed):
        value = bool(dismissed)
        desktop = self.b.store.data.setdefault('desktop', {})
        if bool(desktop.get('databaseGuideDismissed', False)) != value:
            desktop['databaseGuideDismissed'] = value
            self.b.store.save()
            self.changed.emit()

    def _eligible(self, record):
        if not self._session_supported(record) or not allowed_widget(record, 'database'):
            return False
        plugins = getattr(self.b, '_desktop_plugins', None)
        return not ((plugins and not plugins.settings.get('enabled', {}).get('database', True))
                    or self._meta(record).get('pluginSession') or getattr(record, 'global_agent', '')
                    or getattr(record, 'terminal_owned', False))

    def _is_analysis(self, record):
        cowork = getattr(self.b, '_cowork', None)
        return bool(getattr(record, 'cowork', '') and cowork and cowork.is_data_analysis(record))

    def _analysis_available(self, record):
        return (self.supported and self._is_analysis(record) and self._eligible(record)
                and not getattr(record, 'history_only', False))

    @Property(bool, notify=changed)
    def analysisAvailable(self):
        """Offer the Rubik switch even before the optional components exist."""
        return self._analysis_available(self._current())

    def _analysis_requested(self, record):
        # A regular chat's database default must not opt a Coworker into downloads.
        if record.database_enabled is not None:
            return record.database_enabled
        return self._meta(record).get('databaseEnabled') is True

    def analysis_panel(self, record):
        return (self._analysis_available(record) and self._analysis_requested(record)
                and not self.b.store.data['agent'].get('safeMode'))

    @Property(bool, notify=changed)
    def analysisPanel(self):
        return self.analysis_panel(self._current())

    def needs_analysis_setup(self, record):
        return self.analysis_panel(record) and not self.installed

    @Property(bool, notify=changed)
    def analysisAutoSetup(self):
        return self.needs_analysis_setup(self._current())

    def enabled_for(self, record):
        if self._is_analysis(record):
            return self.analysis_panel(record) and self.installed
        if not self.installed or self.b.store.data['agent'].get('safeMode') or not self._eligible(record):
            return False
        if record.database_enabled is None:
            record.database_enabled = self._meta(record).get('databaseEnabled', self.defaultEnabled)
        return record.database_enabled

    @Property(bool, notify=changed)
    def sessionEnabled(self):
        return self.enabled_for(self._current())

    def _send(self, record, kind, **fields):
        if getattr(record, 'process', None):
            self.b._write_pi(dict(type=kind, **fields), record)

    @Slot(bool)
    def setSessionEnabled(self, enabled):
        record = self._current()
        # Data Analysis exposes the same per-chat preference before the first download.
        if not self._session_supported(record) or not (self._analysis_available(record) or self.installed):
            return
        previous = self.enabled_for(record)
        record.database_enabled = enabled
        if record.id:
            self.b.store.data['sessionMeta'].setdefault(record.id, {})['databaseEnabled'] = enabled
            self.b.store.save()
        active = self.enabled_for(record)
        if not active:
            record.staged_starter = None
            release(record)
        if previous != active:
            self._send(record, 'database_set_enabled', enabled=active)
            plugins = getattr(self.b, '_desktop_plugins', None)
            if getattr(plugins, 'widget_tools', None):
                plugins.widget_tools.session_tools_changed(record)
        self.changed.emit()

    @property
    def building(self):
        if self._writes or any(self._building(rows) for rows in self._rows.values()):
            return True
        for grant, (scope, key, source) in self._build_grants.items():
            if grant in self._starter_deadlines:
                continue
            if source is None:
                return True
            rows = self._rows.get((scope, key), ())
            row = next((item for item in rows if item.get('source_id') == source), None)
            if row is None or row.get('state') not in ('ready', 'failed', 'paused'):
                return True
        return False

    @Property(str, notify=changed)
    def status(self):
        if self._start_operations:
            return 'starting'
        if self.building:
            return 'learning'
        if self.daemon.live():
            return 'running'
        if self._last_error:
            return 'error'
        return 'ready'

    def scope_id(self, workspace=None):
        path = Path(workspace or self.b.store.default_workspace).resolve()
        return hashlib.sha256(os.path.normcase(str(path)).encode('utf-8')).hexdigest()[:16]

    @Property(str, notify=changed)
    def workspaceScopeId(self):
        workspace = getattr(self._current(), 'workspace', '')
        return '' if self._remote_workspace(workspace) else self.scope_id(workspace)

    @Property('QVariantList', notify=changed)
    def projects(self):
        active = getattr(self._current(), 'workspace', '') or self.b.store.default_workspace
        projects = {}
        for item in [dict(path=str(active)), *self.b.store.data.get('projects', [])]:
            if (path := item.get('path')) and not self._remote_workspace(path):
                key = self.scope_id(path)
                projects[key] = dict(id=key, workspace=str(path), name=item.get('name') or Path(path).name or str(path))
        return list(projects.values())

    def _key(self, record, create=False):
        if not record:
            return ''
        key = getattr(record, 'data_qa_id', '') or self._meta(record).get('dataQaId', '')
        if not re.fullmatch('[0-9a-f]{12,32}', str(key)):
            if not create:
                return ''
            key = uuid4().hex[:16]
            if record.id:
                self.b.store.data['sessionMeta'].setdefault(record.id, {})['dataQaId'] = key
                self.b.store.save()
        record.data_qa_id = key
        return key

    @Property(str, notify=changed)
    def sessionId(self):
        return self._key(self._current())

    def _scope_key(self, scope, scope_id, create=False):
        if scope == 'session':
            record = self._current()
            if scope_id and scope_id != self._key(record):
                if create:
                    raise ValueError('当前会话已切换，请重新选择资料。')
                return ''
            return self._key(record, create)
        if scope == 'global':
            return 'global'
        if scope == 'project':
            if scope_id and any(p['id'] == scope_id for p in self.projects):
                return scope_id
            if not create:
                return ''
        raise ValueError('数据库服务请求失败')

    @staticmethod
    def _read(path, default):
        try:
            return json.loads(path.read_text('utf8'))
        except (OSError, ValueError):
            return default

    def _origins_path(self, scope, key):
        # Older engines expose only the display name after import. Keep the
        # original location separately from engine-managed copies and indexes.
        return self.private_root / f'{scope}-{key}.origins.json'

    def remember_source(self, scope, key, kind, uid, filename=None):
        if not uid or not re.fullmatch('[a-zA-Z0-9_-]+', key):
            return
        path = self._origins_path(scope, key)
        origins = self._read(path, {})
        if not isinstance(origins, dict):
            origins = {}
        ref = f'{kind}:{uid}'
        try:
            if filename:
                source = Path(filename).resolve()
                stat = source.stat()
                origins[ref] = dict(path=str(source), size=stat.st_size, modified=stat.st_mtime_ns)
            else:
                origins.pop(ref, None)
            if not origins:
                path.unlink(missing_ok=True)
                return
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix('.tmp')
            tmp.write_text(json.dumps(origins, ensure_ascii=False), 'utf8')
            tmp.replace(path)
        except (OSError, RuntimeError, ValueError):
            # Losing the optional locator must not turn an accepted import into a retry.
            return

    def remember_table_import(self, record, event):
        """MCP imports bypass the widget's addSource route. Match only a returned ID."""
        key = self._key(record)
        args = event.get('args')
        if not key or not isinstance(args, dict) or not isinstance(args.get('path'), str):
            return
        filename = Path(args['path'])
        if not filename.is_absolute() or filename.suffix.lower() not in TABLE_SUFFIXES:
            return
        result = event.get('result')
        try:
            if isinstance(result, str):
                result = json.loads(result)
            if isinstance(result, dict) and isinstance(result.get('result'), str):
                result = json.loads(result['result'])
        except (ValueError, RecursionError):
            return
        if isinstance(result, dict) and isinstance(result.get('source_id'), str):
            self.remember_source('session', key, 'table', result['source_id'], filename)

    def _source_locations(self, scope, key, kind):
        if not key or self._scope_key(scope, key) != key:
            return
        rows = self.documentsFor(scope, key) if kind == 'document' else self.sourcesFor(scope, key)
        origins = self._read(self._origins_path(scope, key), {})
        cold = None
        for row in rows:
            uid = row.get('source_id')
            if kind == 'document':
                uid = row.get('id') or row.get('document_id') or row.get('doc_id')
            origin = origins.get(f'{kind}:{uid}', {}) if isinstance(origins, dict) else {}
            if not isinstance(origin, dict):
                origin = {}
            raw = (origin.get('path') or row.get('original_path') or row.get('source_path')
                   or row.get('file_path') or row.get('path') or row.get('file'))
            if kind == 'table' and self.daemon.live() and not (isinstance(raw, str) and Path(raw).is_absolute()):
                if cold is None:
                    cold = {r.get('source_id'): r for r in self._cold(scope, key, self._read_catalog())}
                cached = cold.get(uid, {})
                raw = cached.get('original_path') or cached.get('source_path') or cached.get('path')
            if uid and isinstance(raw, str) and Path(raw).is_absolute():
                yield uid, Path(raw), origin

    def existing_document(self, filename):
        try:
            location = Path(filename).resolve(strict=True)
            stat = location.stat()
            for scope, key in (('session', self.sessionId), ('project', self.workspaceScopeId), ('global', 'global')):
                for _, path, origin in self._source_locations(scope, key, 'document'):
                    if (path == location and origin.get('size', stat.st_size) == stat.st_size
                            and origin.get('modified', stat.st_mtime_ns) == stat.st_mtime_ns):
                        return True
        except (OSError, RuntimeError, ValueError):
            pass
        return False

    def _source_file(self, scope, key, kind, uid):
        if kind in ('table', 'document'):
            for identifier, path, _ in self._source_locations(scope, key, kind):
                if identifier != uid:
                    continue
                try:
                    if path.is_file() and not path.resolve().is_relative_to(self.private_root.resolve()):
                        return path
                except (OSError, RuntimeError, ValueError):
                    pass
        return None

    def _reveal_file(self, path):
        from .plugin_file_actions import reveal_file
        try:
            if path and reveal_file(path):
                return True
        except (OSError, RuntimeError, ValueError):
            pass
        self.b.toast.emit("无法定位原文件，请检查文件是否已移动或重新添加资料。")
        return False

    @Slot(str, str, str, str, result=bool)
    def revealSource(self, scope, key, kind, uid):
        return self._reveal_file(self._source_file(scope, key, kind, uid))

    @Slot(str, str, str, str, result='QVariantMap')
    def previewSource(self, scope, key, kind, uid):
        from .document_preview import document_kind
        path = self._source_file(scope, key, kind, uid)
        if path:
            suffix = path.suffix.lower()
            preview = document_kind(path, suffix[1:] if suffix in ('.xlsx', '.pdf') else 'file')
            if preview and (preview != 'pdf' or self.b.webviewAvailable):
                return dict(path=str(path), kind=preview)
        self._reveal_file(path)
        return {}

    def _read_catalog(self):
        return self._read(self.daemon.home / 'bridge.json', {})

    def _cold(self, scope, key, doc):
        if not isinstance(doc, dict):
            return []
        bucket = doc.get('sessions' if scope == 'session' else 'scopes', {})
        rows = bucket.get(key, {}) if isinstance(bucket, dict) else {}
        rows = rows.get('sources', rows.get('files', rows)) if isinstance(rows, dict) else rows
        flat = False
        if not rows:
            rows = doc.get('sources', {})
            flat = isinstance(rows, list)
            if isinstance(rows, dict):
                flat = key not in rows
                rows = rows.get(key, rows)
        if isinstance(rows, dict):
            rows = [dict(v, source_id=v.get('source_id') or v.get('source') or k,
                         progress=v.get('progress', v.get('progress_pct', 0)),
                         state=v.get('state') or ('ready' if v.get('ready') else 'failed' if v.get('error') else 'paused')) for k, v in rows.items()
                    if isinstance(v, dict) and ('scope_id' in v or 'name' in v)]
        if not isinstance(rows, list):
            return []
        result = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            if row.get('scope_id', row.get('session_id', 'global' if flat else key)) != key:
                continue
            if row.get('scope', scope) != scope:
                continue
            result.append(self._normalize_source(row))
        return result

    @staticmethod
    def _building(rows):
        return any(r.get('pending_rebuild') or r.get('state') in ('received', 'reading', 'learning', 'rebuilding', 'resuming') for r in rows)

    @staticmethod
    def _normalize_source(row):
        if 'starters' not in row and 'suggested_questions' not in row:
            return row
        values = row.get('starters') or row.get('suggested_questions') or []
        questions = [s for s in values if isinstance(s, str) and s.strip()] if isinstance(values, (list, tuple)) else []
        return dict(row, starters=questions[:5])

    def refresh_session_sources(self, record):
        # A completed import changes bridge metadata before the next chat turn.
        # Read the owning session even if another chat is now selected.
        key = self._key(record)
        if key:
            self._refresh('session', key)

    def _refresh(self, scope, key, *, tables_only=False):
        pair = (scope, key)
        if not key or pair in self._pending or not self.daemon.live():
            return
        if not tables_only and (self.supportsDocuments or self.supportsKnowledge):
            self._refresh_knowledge(scope, key)
        epoch = self._daemon_epoch
        self._pending.add(pair)
        group = 'sessions' if scope == 'session' else 'scopes'
        def fetch():
            return self.daemon.request('GET', f'/admin/{group}/{key}/sources')['sources']
        def done(rows, error):
            if epoch != self._daemon_epoch:
                return
            self._pending.discard(pair)
            if error:
                self.finish_builds(scope, key, [])
                return
            old = self._rows.get(pair)
            rows = [self._normalize_source(row) for row in rows if isinstance(row, dict)]
            self._rows[pair] = rows
            self.finish_builds(scope, key, rows)
            if tables_only and self._building(old or []) and not self._building(rows) and self.supportsKnowledge:
                # A changed schema can invalidate field descriptions.
                self._refresh_knowledge(scope, key)
            if self._building(rows):
                self.timer.start()
            if rows != old:
                self.sourcesChanged.emit()
                self.changed.emit()
        self._submit(fetch, done)

    def _poll(self):
        now = time.monotonic()
        for grant, deadline in tuple(self._starter_deadlines.items()):
            if now >= deadline:
                self._release_build(grant)
        active = {(scope, key) for scope, key, _ in self._build_grants.values()}
        active.update(pair for pair, rows in self._rows.items() if self._building(rows))
        if not self.daemon.live():
            self.close_builds()
            active.clear()
        if not active:
            self.timer.stop()
        # Waiting for starter questions does not change library documents
        # or rules. Avoid two extra admin calls per scope on every timer tick.
        for scope, key in active:
            if (scope, key) in self._rows:
                self._refresh(scope, key, tables_only=True)
            else:
                self._refresh(scope, key)

    @Slot(str, str, result='QVariantList')
    def sourcesFor(self, scope, scope_id):
        return self._sources_for(scope, scope_id, self._read_catalog)

    def _sources_for(self, scope, scope_id, read_catalog):
        key = self._scope_key(scope, scope_id)
        if not key:
            return []
        if not self.daemon.live():
            return self._cold(scope, key, read_catalog())
        if (scope, key) not in self._rows:
            self._refresh(scope, key)
        return self._rows.get((scope, key), [])

    @Property(int, notify=sourcesChanged)
    def globalSourceCount(self):
        return len(self.sourcesFor('global', 'global'))

    @Property(int, notify=changed)
    def projectSourceCount(self):
        return len(self.sourcesFor('project', self.workspaceScopeId))

    @Property(int, notify=changed)
    def readySourceCount(self):
        # Share one cold snapshot across scopes, never across property reads.
        read_catalog = cache(self._read_catalog)
        total = 0
        for scope, scope_id in (('session', self.sessionId),
                                ('project', self.workspaceScopeId),
                                ('global', 'global')):
            total += sum(1 for row in self._sources_for(scope, scope_id, read_catalog)
                         if isinstance(row, dict) and row.get('state') == 'ready')
            if self.supportsDocuments:
                total += len(self.documentsFor(scope, scope_id))
        return total

    @Slot(str, str, str)
    def addSource(self, path, scope, scope_id):
        self.mutate('add', scope, scope_id, path)

    @Slot(str, str, str)
    def rebuildSource(self, source_id, scope, scope_id):
        self.mutate('rebuild', scope, scope_id, source_id)

    @Slot(str, str, str)
    def deleteSource(self, source_id, scope, scope_id):
        self.mutate('delete', scope, scope_id, source_id)

    @Slot(str, str, str)
    def stageStarter(self, question, source_id, scope):
        record = self._current()
        if not record:
            return
        record.staged_starter = (str(question), str(source_id), str(scope))


    @Slot(str, str)
    def refreshSources(self, scope, scope_id):
        if key := self._scope_key(scope, scope_id):
            self._refresh(scope, key)

    def _engine_paths(self):
        blocks_capability = getattr(self.manager, 'blocks_capability', None)
        if callable(blocks_capability) and blocks_capability('data-qa'):
            raise ValueError('正在管理 Database 组件，请稍后再构建数据。')
        if getattr(self.manager, '_migration', {}).get('state') in ('waiting', 'scanning', 'copying', 'cleaning'):
            raise ValueError('正在管理 Database 组件，请稍后再构建数据。')
        if not self.installed:
            raise ValueError('未安装')
        engine = self.manager.paths(ASSETS[0])['engine']
        weights = self.manager.paths(ASSETS[1])['weights']
        if not all(path_fits(p, limit) for p, limit in (
                (self.daemon.home, HOME_LIMIT), (self.private_root / 'hb', HB_HOME_LIMIT),
                (Path(engine).parent, ENGINE_LIMIT), (weights, WEIGHTS_LIMIT))):
            raise ValueError(PATH_ERROR)
        return engine, weights

    def _activate(self, record, generation):
        if not self.enabled_for(record):
            raise ValueError((self.unavailableReason if record is self._current() else self._unavailable_reason(record))
                             or '当前对话已关闭数据库，打开上方开关即可继续查数。')
        engine, weights = self._engine_paths()
        work = Path(record.workspace or self.b.store.default_workspace).resolve()
        priv = self.private_root.resolve()
        if priv.is_relative_to(work) or work.is_relative_to(priv):
            raise ValueError('当前工作区包含数据库的内部数据目录，请换一个工作区。')
        release(record)
        key = self._key(record, True)
        exports = work / 'exports' / key
        session_token = secrets.token_urlsafe(32)
        scopes = [dict(id='global', kind='global'), dict(id=self.scope_id(work), kind='project')]
        record.data_generation = generation
        record.data_grant = (self.daemon, key, generation, session_token, exports)
        self._start_begin()
        def activate():
            self.daemon.activate(engine, weights, key, (generation, session_token, exports, scopes))
        def ready(_, error):
            self._start_end(error)
            if getattr(record, 'data_generation', None) != generation:
                return
            try:
                if error:
                    raise RuntimeError('数据库服务启动失败')
                server = self.b.private_server
                token = server.data_grants.issue(key, record.provider, record.model)
                record.data_lease = (server, key, token)
                if not self.renewal.isActive():
                    self.renewal.start()
                folder = Path(sys._MEIPASS) if hasattr(sys, '_MEIPASS') else self.b.root / 'build'
                launcher = folder / 'local-capabilities' / 'umeko-data-launcher.exe'
                env = dict(RUBIK_SHARED_MODE='1', UMEKO_DATA_SESSION_ID=key, RUBIK_SESSION_TOKEN=session_token,
                           RUBIK_HOME=str(self.daemon.home), RUBIK_HB_HOME=str(self.private_root / 'hb'),
                           RUBIK_EXPORT_DIR=str(exports), UMEKO_STAGE_EXPORT='0' if path_fits(exports, EXPORT_LIMIT) else '1',
                           RUBIK_WEIGHTS=str(weights), RUBIK_EMBED_MODEL='bge-base-zh-v1.5',
                           RUBIK_CHAT_URL=f'http://127.0.0.1:{server.port}/v1',
                           RUBIK_CHAT_KEY=token, RUBIK_CHAT_MODEL=record.model)
                self._send(record, 'database_activate_response', id=generation,
                           launcher=str(launcher), engine=str(engine), workspace=str(work), env=env)
                self.changed.emit()
                self._history(record)
            except (RuntimeError, ValueError, OSError) as exc:
                self._last_error = str(error or exc)
                self.changed.emit()
                release(record)
                self._send(record, 'database_activate_response', id=generation, error=str(exc))
        self._submit(activate, ready)

    def handle_event(self, record, event):
        kind = event['type']
        if kind == 'database_activate':
            try:
                self._activate(record, event['id'])
            except (ValueError, RuntimeError, OSError) as exc:
                self._last_error = str(exc)
                self.changed.emit()
                self._send(record, 'database_activate_response', id=event['id'], error=str(exc))
        elif kind == 'database_rollback':
            if event.get('id') == getattr(record, 'data_generation', None):
                release(record)
        elif kind == 'database_trace':
            self._capture(record, event)
        elif kind == 'database_reset_transport':
            release(record)
        elif kind == 'database_set_enabled' and record is self._current():
            self.setSessionEnabled(bool(event.get('enabled')))

    def _renew(self):
        for r in self._records():
            lease = getattr(r, 'data_lease', None)
            if lease and not lease[0].data_grants.renew(*lease[1:]):
                self.reset(r)

    def reset(self, record):
        release(record)
        self._send(record, 'database_reset_transport')

    def _restart(self):
        self._rows.clear()
        self._knowledge_rows.clear()
        self.knowledgeChanged.emit()
        for record in self._records():
            if getattr(record, 'data_lease', None):
                self.reset(record)
        self._last_error = ''
        self.changed.emit()
        self.sourcesChanged.emit()

    def workspace_changed(self, identifier, workspace):
        for r in self._records():
            if r.id == identifier:
                r.workspace = workspace
                self.reset(r)
        self.changed.emit()
        self.sourcesChanged.emit()

    def purge_session(self, identifier, key):
        if key and re.fullmatch('[0-9a-f]{12,32}', key):
            homes = {sid: meta.get('dataQaId') for sid, meta in self.b.store.data['sessionMeta'].items()
                     if isinstance(meta, dict) and isinstance(meta.get('dataQaId'), str)}
            homes[identifier] = key
            remove_deleted_homes(self.private_root, homes, {identifier}, self.daemon)
        if re.fullmatch('[a-zA-Z0-9_-]+', identifier or ''):
            (self.private_root / (identifier + '.database-traces.json')).unlink(missing_ok=True)

    @Slot(str)
    def copySql(self, sql):
        from PySide6.QtGui import QGuiApplication
        self.b._copy_request += 1
        QGuiApplication.clipboard().setText(sql)
        self.b.toast.emit('已复制 SQL')

    def _trace_path(self, record):
        if getattr(record, 'file', ''):
            path = Path(record.file)
            return path.with_name(path.stem + '.database-traces.json')
        return self.private_root / ((record.id or record.key) + '.database-traces.json')

    def _traces(self, path):
        rows = self._read(path, [])
        return rows.get('items', []) if isinstance(rows, dict) else rows if isinstance(rows, list) else []

    def _cold_history(self, record):
        return self._read_history(self._key(record))

    def _read_history(self, key):
        """Read v0.3.0 engine history without waking the daemon.

        The promoted bridge stores one JSON object per line in
        ``shared/history/<session-id>.jsonl`` and returns newest-first pages
        from the admin endpoint.  A cold UI follows the same ordering.
        """
        if not key:
            return []
        path = self.daemon.home / 'history' / (key + '.jsonl')
        try:
            lines = path.read_bytes().splitlines()
        except OSError:
            return []
        rows = []
        for line in reversed(lines):
            if not line.strip():
                continue
            try:
                row = json.loads(line.decode('utf8'))
            except (UnicodeError, ValueError, RecursionError):
                continue
            if isinstance(row, dict):
                rows.append(row)
        return rows

    @staticmethod
    def _reconcile(rows, incoming):
        # Bridge events use milliseconds. The engine persists Unix seconds.
        merged = {}
        for row in [*rows, *incoming]:
            if not isinstance(row, dict):
                continue
            stamp = row.get('timestamp')
            if isinstance(stamp, (float, int)) and stamp < 100_000_000_000:
                stamp = int(stamp * 1000)
            # Engine errors prior to SQL execution have no run_id. Re-reading
            # the same history page must not add a second copy of that event.
            identity = row.get('run_id') or (stamp, row.get('scope_id'), row.get('source_id'),
                                              row.get('question'), row.get('status'), str(row.get('error')))
            item = merged.setdefault(identity, {})
            item.update({k: v for k, v in row.items() if v is not None})
            if stamp is not None:
                item['timestamp'] = stamp
        # A transport without a structured result can only identify the call.
        # Ignore those empty provisional entries left by earlier desktop builds.
        result = [r for r in merged.values() if not (str(r.get('run_id', '')).startswith('call_')
                  and r.get('mode') != 'documents' and not r.get('citations') and not r.get('answer_preview')
                  and not r.get('sql') and not r.get('source_id') and not r.get('error'))]
        return sorted(result, key=lambda r: r.get('timestamp') or 0, reverse=True)

    @Slot(str, result='QVariantList')
    def traceRows(self, session_id):
        record = self._current()
        if not record:
            return []
        rows = self._traces(self._trace_path(record))
        return self._reconcile(rows, [] if self.daemon.live() else self._cold_history(record))

    @Property(str, notify=changed)
    def traceSession(self):
        # A new chat has no engine session ID until its first database write.
        return getattr(self._current(), 'key', '')

    @Slot(result=bool)
    def clearHistory(self):
        record = self._current()
        if not record:
            return False
        # Only the two logs belong to this action. Leave exports, indexes,
        # saved rules and the chat transcript alone.
        key = self._key(record)
        record.database_history_epoch = getattr(record, 'database_history_epoch', 0) + 1
        self._trace_request += 1
        try:
            if key:
                (self.daemon.home / 'history' / (key + '.jsonl')).unlink(missing_ok=True)
            self._trace_path(record).unlink(missing_ok=True)
        except OSError:
            self.b.toast.emit("无法清空查询记录，请稍后重试。")
            self.tracesChanged.emit()
            return False
        self.historyCleared.emit()
        self.tracesChanged.emit()
        return True

    @Slot()
    def loadTraceRows(self):
        record = self._current()
        if not record:
            return
        self._trace_request += 1
        request = self._trace_request
        session = self.traceSession
        path = self._trace_path(record)
        cold_key = '' if self.daemon.live() else self._key(record)

        def read():
            return self._reconcile(self._traces(path), self._read_history(cold_key))

        def done(rows, error):
            if request == self._trace_request and record is self._current():
                self.traceRowsReady.emit(session, rows or [])

        self._submit(read, done)

    def _merge(self, record, incoming):
        path = self._trace_path(record)
        rows = self._reconcile(self._traces(path), incoming)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(rows, ensure_ascii=False), 'utf8')
        tmp.replace(path)
        if not self.firstQuerySucceeded and any(isinstance(r, dict) and r.get('status') in ('success', 'ok') for r in incoming):
            self.b.store.data.setdefault('desktop', {})['databaseFirstSuccess'] = True
            self.b.store.save()
            self.changed.emit()
        if record is self._current():
            self.tracesChanged.emit()

    def _capture(self, record, event):
        key = (record.key, event['id'])
        if event.get('phase') == 'start':
            self._asks[key] = event.get('args') or {}
            return
        args = self._asks.pop(key, {}) or event.get('args') or {}
        data = event.get('result')
        if not isinstance(data, dict):
            data = {'status': 'failed'}
        if isinstance(data.get('data'), dict):
            data = {**data, **data['data']}
        row = {k: data[k] for k in ('source_id', 'scope', 'scope_id', 'sql', 'row_count', 'duration_ms', 'error',
                                    'mode', 'used_sources', 'source_ids', 'sql_frames', 'citations',
                                    'applied_rules', 'rule_proposal', 'description_proposal', 'answer_preview')
               if k in data}
        row.update(run_id=data.get('run_id') or event['id'], timestamp=event.get('timestamp'),
                   question=args.get('question', ''), source_name=data.get('source_name') or data.get('source'),
                   csv_path=data.get('csv_path') or data.get('csv'),
                   status=data.get('status') or ('failed' if event.get('isError') else
                           'clarification' if data.get('clarification') else 'success'))
        if row['status'] in ('success', 'ok') and not self.firstQuerySucceeded:
            self.b.store.data.setdefault('desktop', {})['databaseFirstSuccess'] = True
            self.b.store.save()
            self.changed.emit()
        record.database_clarification = (data.get('run_id') or '') if row['status'] in (
            'clarify', 'clarification') else ''
        if (data.get('run_id') or data.get('sql') or data.get('error') or data.get('mode') == 'documents'
                or data.get('citations') or data.get('answer_preview')):
            self._merge(record, [row])
        self._history(record)
        for scope, scope_id in [('session', self._key(record)), ('project', self.scope_id(record.workspace)), ('global', 'global')]:
            self._refresh(scope, scope_id)

    def _history(self, record):
        key = self._key(record)
        if not key or not self.daemon.live():
            return
        generation = getattr(record, 'data_generation', None)
        epoch = getattr(record, 'database_history_epoch', 0)
        def fetch():
            rows = []
            while True:
                page = self.daemon.request('GET', f'/admin/sessions/{key}/history?limit=50&offset={len(rows)}')
                items = page.get('items') or []
                rows.extend(items)
                if not items or len(rows) >= page['total']:
                    return rows
        def done(rows, error):
            if (rows and generation == getattr(record, 'data_generation', None)
                    and epoch == getattr(record, 'database_history_epoch', 0)):
                self._merge(record, rows)
        self._submit(fetch, done)

    def retire_daemon(self):
        self._daemon_epoch += 1
        self._pending.clear()
        self._rows.clear()
        self.close_previews()
        self.close_builds()
        self.timer.stop()
        self.daemon.worker.submit(self.daemon.retire).result(timeout=10)
        self.sourcesChanged.emit()
        self.changed.emit()

    def close(self):
        if self._closed:
            return
        self._closed = True
        self.timer.stop()
        self.renewal.stop()
        self.close_previews()
        self.close_builds()
        for record in self._records():
            release(record)
        self.daemon.close()
