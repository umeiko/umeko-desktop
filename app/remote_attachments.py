"""Chat attachments in remote projects.

A remote project's working directory on this computer is an empty mirror, so a
local path in the prompt names nothing the model can read on the server.

* Local files (button, drag and drop, paste; main chat, side chat, sub-agents)
  are uploaded to ``<server home>/.local/share/umeko/attachments/<session>/``
  and the prompt names the server path. The upload runs on a worker thread;
  the composer shows the entry as uploading and sending waits for it.
* Selected text is written to the same server folder, never into the project.
* Files that already live on the server (file tree, version control, change
  review) are attached by their server path without a download.

Local projects share the background fingerprint step, without uploading.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
import threading
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, QEventLoop, Signal, Qt

from . import remote_paths
from .draft_attachments import FILE_CHANGED_TEXT, UNVERIFIED_TEXT, capture_attachment_metadata, local_file_changed
from .remote_requests import RemoteRequests

# The model's remote ``read`` tool fetches a whole file with one fs/readFile
# reply (runtime/remote-workspace-tools.mjs); its base64 must fit the 32 MiB
# WebSocket frame (runtime/remote-transport.mjs maxPayload), which fails from
# about 24 MiB and is then replayed. 20 MiB stays below that. Raise this limit
# once the read tool reads large files in bounded blocks.
UPLOAD_LIMIT_BYTES = 20 * 1024 * 1024
UPLOAD_LIMIT_TEXT = '附件超过 20 MiB，无法上传到服务器'
UPLOADING_TEXT = '附件正在上传到服务器，上传完成后再发送'
FOLDER_TEXT = '远程项目暂不能附加本机文件夹'
UPLOAD_FAILED_TEXT = '附件上传到服务器失败：'
MAX_ATTACHMENTS = 20


def uploading(items) -> bool:
    return any(item.get('uploading') for item in items or ())


def _session_folder_id(record) -> str:
    value = str(getattr(record, 'id', '') or '')
    if not value or value.startswith('pending-'):
        value = str(getattr(record, 'key', '') or '')
    return value or 'draft'


def _upload_timeout(size: int) -> float:
    # The transfer writes 256 KiB pieces with one round trip each; allow about
    # 100 KiB/s plus a fixed minute for connecting and the final hash check.
    return 60.0 + 10.0 * (size // (1024 * 1024) + 1)


def _file_version(handle):
    # mtime can be restored between staging and the worker's first read.
    stat = os.fstat(handle.fileno())
    if os.name != 'nt':
        return stat.st_dev, stat.st_ino, stat.st_ctime_ns
    # Windows st_ctime is creation time. FILE_BASIC_INFO also exposes
    # the filesystem change time, independently of LastWriteTime.
    import ctypes
    import msvcrt
    info = (ctypes.c_longlong * 5)()
    native = ctypes.c_void_p(msvcrt.get_osfhandle(handle.fileno()))
    if not ctypes.windll.kernel32.GetFileInformationByHandleEx(native, 0, ctypes.byref(info), ctypes.sizeof(info)):
        raise ctypes.WinError()
    return stat.st_dev, stat.st_ino, info[3]


def _fingerprint(path, version, size, cancel_event):
    with open(path, 'rb') as handle:
        if _file_version(handle) != version:
            return None
        digest = hashlib.sha256()
        remaining = size
        while remaining:
            if cancel_event.is_set():
                return None
            block = handle.read(min(64 * 1024, remaining))
            if not block:
                return None
            digest.update(block)
            remaining -= len(block)
        if not handle.read(1) and _file_version(handle) == version:
            return digest.hexdigest()
    return None


def cancel_removed(controller):
    service = getattr(controller, '_remote_attachment_service', None)
    if service is not None:
        service.cancel_removed()


def fingerprints_ready(controller, items, *, current=None, scope=None):
    service = getattr(controller, '_remote_attachment_service', None)
    if service is None:
        return True
    pending = [item for item in items if id(item) in service._local and not item.get('uploading')]
    if not pending or current is None:
        return service.wait_for_local(items)
    owner = scope()
    cache = getattr(controller, '_draft_cache', None)
    revision = (cache.get(owner) or {}).get('revision') if cache and owner else None
    # Existing fingerprints are compared without writing a new revision.
    writes = sum(not item.get('sha256') for item in pending)
    identity = [(id(item), item.get('id')) for item in items]
    if not service.wait_for_local(items) or scope() != owner:
        return False
    live = current()
    if identity != [(id(item), item.get('id')) for item in live]:
        return False
    return revision is None or (cache.get(owner) or {}).get('revision') == revision + writes


class RemoteAttachments(QObject):
    fingerprinted = Signal(object)
    localFinished = Signal()

    def __init__(self, controller):
        super().__init__(controller)
        self.b = controller
        self._requests = RemoteRequests(self)
        self._requests.finished.connect(self._finished)
        self._uploads: dict[str, tuple] = {}
        workers = self._workers = set()
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='attachment',
                                        initializer=lambda: workers.add(threading.current_thread()))
        self._local = {}
        self.fingerprinted.connect(self._finish_local, Qt.QueuedConnection)

    def _start_fingerprint(self, item, holder, notify, persist):
        path = item['path']
        with open(path, 'rb', buffering=0) as handle:
            version = _file_version(handle)
        cancel = threading.Event()
        future = self._pool.submit(_fingerprint, path, version, item['size'], cancel)
        self._local[id(item)] = item, holder, notify, future, cancel, persist
        future.add_done_callback(lambda done: self.fingerprinted.emit((id(item), done))
                                 if not cancel.is_set() else None)
        return future

    def cancel_removed(self):
        for key, (item, holder, _, future, cancel, _) in list(self._local.items()):
            if not any(entry is item for entry in holder()):
                del self._local[key]
                cancel.set()
                future.cancel()
                self.localFinished.emit()

    def stage_local(self, items, holder, notify, *, persist=None):
        for item in items:
            if (not item.get('path') or item.get('kind') not in ('image', 'file')
                    or item.get('sha256') or item.get('unavailable') or id(item) in self._local
                    or item.get('source') == 'remote' or item.get('environment')):
                continue
            if 'size' not in item:
                item.update(capture_attachment_metadata(item))
            if item.get('size', UPLOAD_LIMIT_BYTES + 1) > UPLOAD_LIMIT_BYTES:
                continue
            try:
                self._start_fingerprint(item, holder, notify, persist)
            except OSError:
                item['unavailable'] = True
                continue

    def verify_restored(self, holder, notify):
        """Compare persisted fingerprints off the GUI thread, retaining the original."""
        for item in holder():
            if (not item.get('restoredLocal') or not item.get('localFile') or not item.get('sha256')
                    or item.get('unavailable') or id(item) in self._local):
                continue
            try:
                if not 0 <= item.get('size', -1) <= UPLOAD_LIMIT_BYTES:
                    raise ValueError
                self._start_fingerprint(item, holder, notify, None)
            except (OSError, ValueError):
                item.update(unavailable=True, uploadError=UNVERIFIED_TEXT)

    def _finish_local(self, result):
        key, future = result
        job = self._local.get(key)
        if job is None or job[3] is not future:
            return
        del self._local[key]
        self.localFinished.emit()
        item, holder, notify, _, _, persist = job
        if not any(entry is item for entry in holder()):
            return
        try:
            digest = future.result()
        except OSError:
            digest = None
        if not digest and item.get('uploading'):
            return  # The upload callback reports the failure.
        if item.get('sha256'):
            if digest != item['sha256']:
                item.update(unavailable=True, uploadError=FILE_CHANGED_TEXT)
                notify()
            return
        if digest:
            item['sha256'] = digest
            # Save the draft revision without rebuilding the composer's chip model.
            if persist is not None:
                persist()
                return
        else:
            item.update(unavailable=True, uploadError=FILE_CHANGED_TEXT)
        notify()

    def wait_for_local(self, items):
        # Preserve synchronous send results for all composers while still
        # servicing paint and timer events during an early Send.
        keys = [id(item) for item in items if not item.get('uploading')]
        if not any(key in self._local for key in keys):
            return True
        loop = QEventLoop()
        # Listen for delivery on this thread. The worker may already have
        # posted its result before Send connected the wait loop.
        self.localFinished.connect(loop.quit)
        try:
            while any(key in self._local for key in keys):
                if loop.exec(QEventLoop.ExcludeUserInputEvents) or getattr(self.b, '_closing', False):
                    return False
        finally:
            self.localFinished.disconnect(loop.quit)
        return keys == [id(item) for item in items if not item.get('uploading')] and not any(item.get('unavailable') for item in items)

    # ----- helpers -----------------------------------------------------------
    def remote_for(self, workspace):
        return self.b._remote_project_for_workspace(workspace) if workspace else None

    def _service_call(self, remote, op, timeout=60.0, **values):
        return self.b._remote_service.call('workspaceOp', {
            'name': remote['environment'], 'op': op, 'cwd': remote['remotePath'], **values}, timeout=timeout)

    def _target(self, remote, session_id, name):
        """A new subfolder per entry, so equal file names never overwrite each other."""
        platform = remote.get('platform', 'linux')
        folder = self.b._workspace_executor.attachments_dir(remote, session_id)
        return remote_paths.join(remote_paths.join(folder, uuid.uuid4().hex[:12], platform), name, platform)

    def _draft_revision(self, record):
        """Capture the current source revision for a remote upload job."""
        cache = getattr(self.b, '_draft_cache', None)
        scope_fn = getattr(self.b, '_draft_scope', None)
        if cache is None or not callable(scope_fn):
            return 0
        try:
            state = cache.get(scope_fn(record)) or {}
            value = state.get('revision', 0)
            return value if type(value) is int and value >= 0 else 0
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
            return 0

    # ----- local files -------------------------------------------------------
    def stage(self, record, holder, notify, *, restoring=False, persist=None) -> bool:
        """Upload the local file entries just added to ``holder()`` (a remote record's list).

        Call after the existing code appended entries. Each new local entry
        becomes an uploading placeholder; folders and files above the limit are
        removed with a message. Return whether notify ran synchronously.
        """
        remote = self.remote_for(getattr(record, 'workspace', ''))
        if not remote:
            self.stage_local(holder(), holder, notify, persist=persist)
            return False
        items = holder()
        changed = False
        source_revision = self._draft_revision(record)
        def reject(item, message):
            if restoring:
                item.update(uploadError=message, retryable=True)
            else:
                items.remove(item)
            self.b.toast.emit(message)

        for item in list(items):
            # A persisted upload has ``source=local`` and ``localFile=True``.
            # It must be staged again after restart.  Only server-backed
            # references are already usable by a remote runtime.
            if (not item.get('localFile') or item.get('uploading') or item.get('unavailable')
                    or item.get('source') == 'remote' or item.get('environment')
                    or (item.get('retryable') and not restoring)):
                continue  # web links and server files stay as they are
            local = str(item.get('path') or '')
            if item.get('kind') == 'folder':
                reject(item, FOLDER_TEXT)
                changed = True
                continue
            if not restoring and any(other is not item and other.get('localPath') == local for other in items):
                items.remove(item); changed = True
                continue
            try:
                stat = os.stat(local)
                if local_file_changed(item, stat):
                    item.update(uploadError=FILE_CHANGED_TEXT, retryable=False, unavailable=True)
                    self.b.toast.emit(FILE_CHANGED_TEXT)
                    changed = True
                    continue
                size = stat.st_size
            except (OSError, ValueError, TypeError):
                reject(item, '无法读取附件')
                changed = True
                continue
            if size > UPLOAD_LIMIT_BYTES:
                reject(item, UPLOAD_LIMIT_TEXT)
                changed = True
                continue
            fingerprint = None
            if (restoring or item.get('restoredLocal')) and not item.get('sha256'):
                item.update(uploadError=UNVERIFIED_TEXT, retryable=False, unavailable=True)
                self.b.toast.emit(UNVERIFIED_TEXT)
                changed = True
                continue
            if not item.get('sha256'):
                item.update(capture_attachment_metadata(item))
                try:
                    fingerprint = self._start_fingerprint(item, holder, notify, persist)
                except (OSError, KeyError):
                    reject(item, '无法读取附件')
                    changed = True
                    continue
            item.pop('uploadError', None)
            item.pop('retryable', None)
            item.update(uploading=True, source='local', localPath=local)
            changed = True
            name = Path(local).name
            session_id = _session_folder_id(record)

            def upload(remote=remote, local=local, name=name, size=size, session_id=session_id,
                       mtime=stat.st_mtime_ns, expected_sha256=item.get('sha256'), pending=fingerprint):
                if pending is not None:
                    expected_sha256 = pending.result()
                    if not expected_sha256:
                        return {'ok': False, 'changed': True}

                def matches(handle):
                    current = os.fstat(handle.fileno())
                    return current.st_size == size and current.st_mtime_ns == mtime

                with open(local, 'rb') as handle:
                    if not matches(handle):
                        return {'ok': False, 'changed': True}
                    data = handle.read(size + 1)
                    if (not matches(handle) or len(data) != size
                            or (expected_sha256 is not None and hashlib.sha256(data).hexdigest() != expected_sha256)):
                        return {'ok': False, 'changed': True}

                target = self._target(remote, session_id, name)
                result = self._service_call(remote, 'upload', timeout=_upload_timeout(size),
                                            path=target, localPath=local, verifiedData=data)
                return {**result, 'serverPath': target, 'sha256': expected_sha256} if result.get('ok') else result

            request = self._requests.submit('attachment-upload:' + item['id'], record.key, upload)
            self._uploads[request] = (record, holder, notify, item['id'], remote,
                                      source_revision, local, restoring)
        if changed:
            notify()
        return changed

    def restore(self, record, holder, notify) -> bool:
        """Re-stage local references restored into a remote composer.

        Draft state stores the original local path so an offline restart can
        keep the user's text.  Once the remote service is reachable, sending
        the draft calls this method and uploads those references again.  The
        normal ``stage`` limits, duplicate checks, and missing-file handling
        remain the single source of truth.
        """
        remote = self.remote_for(getattr(record, 'workspace', ''))
        if not remote:
            return False
        items = holder() if callable(holder) else getattr(record, 'attachments', ())
        if not any(isinstance(item, dict) and item.get('localFile') for item in items):
            return False
        self.stage(record, holder if callable(holder) else lambda: record.attachments, notify, restoring=True)
        return True

    def _finished(self, kind, request_id, session_key, result):
        job = self._uploads.pop(request_id, None)
        if job is None:
            return
        record, holder, notify, item_id, remote, source_revision, local_path, restoring = job
        if session_key != record.key:
            return
        items = holder()
        item = next((row for row in items if row.get('id') == item_id), None)
        if item is None:
            return  # removed by the user, or the session moved on
        # A delayed result may belong to an older source revision.  Keep the
        # current attachment only when its local reference is unchanged.  Text
        # edits alone do not invalidate an upload of the same attachment.
        if str(item.get('path') or item.get('localPath') or '') != str(local_path):
            return
        current_revision = self._draft_revision(record)
        if source_revision and current_revision and current_revision < source_revision:
            return
        if result.get('changed'):
            item.pop('uploading', None)
            item.update(uploadError=FILE_CHANGED_TEXT, retryable=False, unavailable=True)
            self.b.toast.emit(FILE_CHANGED_TEXT)
        elif result.get('ok'):
            server = result['serverPath']
            if result.get('sha256'):
                item['sha256'] = result['sha256']
            item.pop('uploading', None)
            item.pop('localFile', None)
            item.pop('restoredLocal', None)
            item.pop('url', None)
            item.update(path=server, localPath=item.get('localPath', ''), **remote_paths.source_fields(remote, server))
        else:
            if restoring:
                item.pop('uploading', None)
                item.update(uploadError=str(result.get('error') or 'upload')[:240], retryable=True)
            else:
                items.remove(item)
            if record is self.b._view:
                self.b.toast.emit(UPLOAD_FAILED_TEXT + str(result.get('error') or '')[:240])
        notify()

    # ----- files already on the server --------------------------------------
    def attach_server_file(self, record, relative) -> bool:
        """Add a project file on the server to ``record``'s composer by its server path."""
        remote = self.remote_for(getattr(record, 'workspace', ''))
        if not remote or not isinstance(relative, str):
            return False
        platform = remote.get('platform', 'linux')
        try:
            server = remote_paths.resolve_in_workspace(remote['remotePath'], relative, platform)
        except ValueError:
            return False
        if not remote_paths.rel_path_under(remote['remotePath'], server):
            return False  # outside the project, or the project folder itself
        if record.busy and record.phase != 'running':
            self.b.toast.emit('Pi 加载完成后可添加附件')
            return False
        if any(item.get('path') == server for item in record.attachments):
            return True
        if len(record.attachments) >= MAX_ATTACHMENTS:
            self.b.toast.emit('一次最多添加 20 个附件')
            return False
        record.attachments.append({'id': uuid.uuid4().hex, 'name': remote_paths.base_name(server), 'path': server,
                                   'kind': 'file', **remote_paths.source_fields(remote, server)})
        if record is self.b._view:
            self.b.attachmentsChanged.emit()
        return True

    # ----- selected text -----------------------------------------------------
    def selection_writer(self, workspace, record, name_hint=""):
        """Return ``write(text) -> item`` for a worker thread: server folder for remote projects."""
        remote = self.remote_for(workspace)
        if not remote:
            from .selection_attachment import write_selection
            return lambda text: write_selection(workspace, text, name_hint)
        session_id = _session_folder_id(record)

        def write(text):
            from .selection_attachment import selection_stem
            if not text.strip():
                return None
            name = selection_stem(name_hint or text) + '.md'
            target = self._target(remote, session_id, name)
            result = self._service_call(remote, 'writeFile', path=target, content=text)
            if not result.get('ok'):
                raise OSError(str(result.get('error') or '无法写入服务器'))
            return {'id': name, 'name': name, 'path': target, 'kind': 'file', **remote_paths.source_fields(remote, target)}
        return write

    def discard(self, item) -> None:
        """Remove an unused selection file (worker thread). Never touches a local path for a server entry."""
        if item.get('source') == 'remote':
            remote = {'environment': item.get('environment', ''), 'remotePath': remote_paths.dirname(item['path'], item.get('platform'))}
            if remote['environment']:
                self._service_call(remote, 'remove', path=item['path'], recursive=False, force=True)
            return
        Path(item['path']).unlink(missing_ok=True)

    def close(self):
        self._requests.close()
        for key, (_, _, _, future, cancel, _) in list(self._local.items()):
            if future.done():
                self._finish_local((key, future))
            else:
                cancel.set()
                future.cancel()
        self._local.clear()
        self.localFinished.emit()
        self._pool.shutdown(wait=False, cancel_futures=True)
        deadline = time.monotonic() + 0.04
        for worker in tuple(self._workers):
            worker.join(max(0, deadline - time.monotonic()))


def stage_pane_attachments(pane, record, key, holder, emit, *, already_saved=False):
    """Publish new attachments even for panes without persistent drafts."""
    from copy import deepcopy

    def save():
        if getattr(record, 'draft_deleted', False):
            return
        persist = getattr(pane, '_persist_draft', None)
        if persist is not None:
            persist(key, attachments=deepcopy(holder()))

    def changed():
        if getattr(record, 'draft_deleted', False):
            return
        save()
        emit()

    if not service(pane.controller).stage(record, holder, changed, persist=save):
        if already_saved:
            emit()
        else:
            changed()


def service(controller) -> RemoteAttachments:
    """The controller's single instance, created on first use."""
    current = getattr(controller, '_remote_attachment_service', None)
    if current is None:
        current = RemoteAttachments(controller)
        controller._remote_attachment_service = current
    return current
