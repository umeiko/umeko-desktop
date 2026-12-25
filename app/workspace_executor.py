"""Single workspace execution layer shared by all desktop plugins.

Local workspaces execute directly on this machine; remote workspaces forward
through the desktop RemoteServiceClient (Codex exec-server over SSH).
"""
from __future__ import annotations

import base64
import hashlib
import os
import posixpath
import ntpath
import re
import shutil
import subprocess
import threading
from pathlib import Path

from . import remote_cache, remote_paths, remote_previews
from .pi_runtime import CREATE_NO_WINDOW

MAX_PREVIEW_BYTES = 10 * 1024 * 1024
# One readFile reply carries at most this many bytes (base64 adds a third, so
# a reply stays well under the 32 MiB WebSocket frame of remote-transport.mjs).
DOWNLOAD_CHUNK_BYTES = 8 * 1024 * 1024
# Largest file the desktop downloads whole for a system program.
MAX_DOWNLOAD_BYTES = 512 * 1024 * 1024
_SESSION_ID = re.compile(r'[A-Za-z0-9._-]{1,128}')


class _Download:
    """One whole-file download in flight; later requests for the same file wait on ``done``."""

    def __init__(self):
        self.done = threading.Event()
        self.result: dict = {}


def _safe_file_name(name: str) -> str:
    return ''.join(ch if ch not in '<>:"/\\|?*' else '_' for ch in name)[:120] or 'preview.txt'


def preview_limit(name: str) -> int:
    """Bytes to fetch for previewing the server file ``name``.

    Plain text and logs use the short preview. Paged source, Markdown,
    PDF, sheets and images can use the full remote preview budget.
    The desktop fetches HTML separately as a complete, chunked download.
    """
    from .document_preview import READ_LIMIT, document_kind
    kind = document_kind(str(name or ''), '')
    if kind == 'text':
        return READ_LIMIT
    return MAX_PREVIEW_BYTES


def transfer_timeout(size: int) -> float:
    """Seconds to wait for one read of ``size`` bytes from the server.

    A slow server uplink needs about 6 s per MiB (measured: a 12 MiB file took
    about 75 s); allow 10 s per MiB on top of a fixed minute.
    """
    return 60.0 + 10.0 * (max(0, int(size)) // (1024 * 1024) + 1)


def _replace_cache_file(target: Path, raw: bytes, *, read_only: bool = False) -> Path:
    """Write ``raw`` as the copy ``target``; returns the path used (``name (2).ext`` when the old copy is locked)."""
    return remote_cache.write_bytes(target, raw, read_only=read_only)


class WorkspaceExecutor:
    def __init__(self, controller, *, transcript_lookup: bool = True):
        self._controller = controller
        self._home_cache: dict = {}
        self._home_lock = threading.Lock()
        # Whole-file downloads in flight: (environment, server path, limit) -> _Download.
        self._downloads: dict = {}
        self._downloads_lock = threading.Lock()
        if transcript_lookup and callable(getattr(controller, '_remote_project_for_workspace', None)):
            # Tool rows of remote sessions are presented with server paths
            # (transcripts.tool_view); the desktop's executor answers which
            # remote project a session folder belongs to.
            from . import transcripts
            transcripts.set_remote_lookup(self.transcript_remote)

    def transcript_remote(self, cwd: str) -> dict | None:
        """Remote project of a session folder plus the server home if already known."""
        remote = self._controller._remote_project_for_workspace(cwd)
        if not remote:
            return None
        home = self.cached_home(remote)
        return {**remote, 'home': home} if home else remote

    def _remote_info(self, session: dict | None) -> dict | None:
        if not isinstance(session, dict):
            return None
        remote = session.get('remoteWorkspace')
        if isinstance(remote, dict) and remote.get('environment') and remote.get('remotePath'):
            return remote
        workspace = session.get('workspace', '')
        if workspace:
            lookup = getattr(self._controller, '_remote_project_for_workspace', None)
            if callable(lookup):
                return lookup(workspace)
        return None

    def _local_root(self, session: dict) -> Path:
        raw = str((session or {}).get('workspace') or '')
        if not raw:
            raise ValueError('A workspace directory is required')
        root = Path(raw).resolve()
        if not root.is_dir():
            raise ValueError('Workspace directory does not exist')
        return root

    def _local_resolve(self, root: Path, relative: str = '.') -> Path:
        target = (root / str(relative or '.')).resolve()
        if not target.is_relative_to(root):
            raise ValueError('Path is outside the current workspace')
        return target

    def _remote_resolve(self, remote: dict, relative: str = '.', *, allow_outside: bool = False) -> str:
        platform = remote.get('platform', 'linux')
        root = remote['remotePath']
        target = remote_paths.resolve_in_workspace(root, relative, platform)
        if not allow_outside and not remote_paths.within(root, target):
            raise ValueError('Path is outside the remote workspace')
        return target

    def _service(self):
        return self._controller._remote_service

    # ----- Internal entries for the desktop itself -------------------------
    # These are plain methods, not ``execute()`` operations, so plugin host
    # requests (``widget_host.WORKSPACE_OPERATIONS``) cannot reach them. They
    # accept an explicit server path that may lie outside ``remotePath``:
    # tool-card paths the model used and the Umeko attachments folder.

    def remote_for(self, session: dict | None) -> dict | None:
        """The remote project of ``session`` or ``None`` for a local one."""
        return self._remote_info(session)

    def _cache_path(self, env_name: str, server_path: str, platform: str, *, full_copy: bool = False) -> Path:
        name = (ntpath.basename(server_path) if platform == 'windows' else posixpath.basename(server_path)) or 'preview.txt'
        digest = hashlib.sha256(f"{env_name}:{server_path}".encode('utf-8')).hexdigest()[:16]
        root = self._controller.store.directory / 'cache' / 'remote-previews'
        # Whole-file copies handed to system programs live apart from previews:
        # a preview may be truncated, and a program may keep its copy locked.
        return (root / 'open' / digest if full_copy else root / digest) / _safe_file_name(name)

    def _explicit_target(self, remote: dict, server_path: str) -> str:
        platform = remote.get('platform', 'linux')
        target = remote_paths.resolve_in_workspace(remote['remotePath'], server_path, platform)
        if not target or target in ('/', '') or re.fullmatch(r'[A-Za-z]:\\', target):
            raise ValueError('A server file path is required')
        return target

    def _described(self, remote: dict, target: str, result: dict) -> dict:
        result.update(serverPath=target, display=remote_paths.display(remote, target),
                      **{key: value for key, value in remote_paths.source_fields(remote, target).items() if key != 'serverPath'})
        return result

    def _cache_root(self) -> Path:
        return self._controller.store.directory / 'cache' / 'remote-previews'

    def _handed_out(self, path: Path) -> None:
        """The copy is shown or opened now: it becomes the most recently used one, then the cache is brought under its cap.

        Viewers that keep showing the copy hold it with ``remote_cache.mark_in_use``
        and let go with ``remote_cache.release``; a copy nobody holds is cleaned
        up least recently used first.
        """
        remote_cache.touch(path)
        remote_cache.trim(self._cache_root())

    def preview_server_file(self, remote: dict, server_path: str, *, max_bytes: int | None = None) -> dict:
        """Copy the start of an explicit server file into ``cache/remote-previews``.

        ``max_bytes`` defaults to :func:`preview_limit` for the file name.
        Blocking; call it from a worker thread (``remote_requests.RemoteRequests``).
        """
        try:
            target = self._explicit_target(remote, server_path)
        except ValueError as error:
            return {'ok': False, 'error': str(error)}
        env_name, platform = remote['environment'], remote.get('platform', 'linux')
        if max_bytes is None:
            if Path(target).suffix.lower() in ('.html', '.htm'):
                # Don't execute a truncated document. The full-file path
                # checks transfer size and writes each chunk directly to disk.
                result = self.download_server_file(remote, target)
                if result.get('ok'):
                    remote_previews.remember(result['localPath'], remote, target, display=result['display'],
                                             truncated=False, size=result['size'])
                return result
            max_bytes = preview_limit(remote_paths.base_name(target))
        max_bytes = max(1, min(int(max_bytes), MAX_PREVIEW_BYTES))
        res = self._service().call('workspaceOp', {
            'name': env_name, 'op': 'readFile', 'cwd': remote['remotePath'], 'path': target, 'maxBytes': max_bytes,
        }, timeout=transfer_timeout(max_bytes))
        if not res.get('ok'):
            return res
        raw = base64.b64decode(res.get('dataBase64', ''))
        local_file = _replace_cache_file(self._cache_path(env_name, target, platform), raw)
        self._handed_out(local_file)
        remote_previews.remember(local_file, remote, target, display=remote_paths.display(remote, target),
                                 truncated=bool(res.get('truncated')), size=res.get('size', len(raw)))
        return self._described(remote, target, {
            'ok': True, 'localPath': str(local_file), 'name': local_file.name,
            'size': res.get('size', len(raw)), 'truncated': bool(res.get('truncated')),
        })

    def download_server_file(self, remote: dict, server_path: str, *, max_total: int = MAX_DOWNLOAD_BYTES) -> dict:
        """Download a whole server file in chunks into a read-only cache copy.

        Never returns a truncated copy: a file larger than ``max_total`` or one
        that changes size during the transfer is an error. The size is checked
        with ``stat`` before any data is read. Only one download per server
        file runs at a time: a request for a file that is already being
        downloaded waits for that transfer and gets its result (Go's
        ``singleflight.Group.Do`` works the same way).
        """
        try:
            target = self._explicit_target(remote, server_path)
        except ValueError as error:
            return {'ok': False, 'error': str(error)}
        key = (remote['environment'], target, int(max_total))
        with self._downloads_lock:
            flight = self._downloads.get(key)
            leader = flight is None
            if leader:
                flight = self._downloads[key] = _Download()
        if not leader:
            flight.done.wait()
            return dict(flight.result)
        try:
            flight.result = self._download_server_file(remote, target, max_total)
        except BaseException as error:
            flight.result = {'ok': False, 'error': str(error) or type(error).__name__}
            raise
        finally:
            with self._downloads_lock:
                self._downloads.pop(key, None)
            flight.done.set()
        return dict(flight.result)

    def _download_server_file(self, remote: dict, target: str, max_total: int) -> dict:
        env_name, platform = remote['environment'], remote.get('platform', 'linux')
        info = self._service().call('workspaceOp', {
            'name': env_name, 'op': 'stat', 'cwd': remote['remotePath'], 'path': target, 'followSymlinks': True,
        }, timeout=30.0)
        if not info.get('ok'):
            return info
        if info.get('exists') is False:
            return {'ok': False, 'missing': True, 'error': 'No such file on the server', 'serverPath': target}
        if info.get('isFile') is False:
            return {'ok': False, 'error': 'Remote path is not a regular file.', 'serverPath': target}
        known = info.get('size')
        if isinstance(known, (int, float)) and known > max_total:
            # Refuse before any data is transferred.
            return {'ok': False, 'error': f'File is too large to download ({int(known)} bytes, limit {max_total} bytes)',
                    'size': int(known), 'limit': max_total, 'tooLarge': True}
        destination = self._cache_path(env_name, target, platform, full_copy=True)
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Each chunk goes straight to this request's own temp file: memory use
        # stays at one chunk, and parallel downloads never share a file.
        temp = remote_cache.temp_path(destination)
        try:
            with open(temp, 'wb', buffering=0) as output:
                offset, size = 0, None
                while True:
                    res = self._service().call('workspaceOp', {
                        'name': env_name, 'op': 'readFile', 'cwd': remote['remotePath'], 'path': target,
                        'maxBytes': DOWNLOAD_CHUNK_BYTES, 'offset': offset,
                    }, timeout=transfer_timeout(DOWNLOAD_CHUNK_BYTES))
                    if not res.get('ok'):
                        return res
                    total = int(res.get('size', 0))
                    if size is None:
                        size = total
                        if size > max_total:
                            return {'ok': False, 'error': f'File is too large to download ({size} bytes, limit {max_total} bytes)',
                                    'size': size, 'limit': max_total, 'tooLarge': True}
                    elif total != size:
                        return {'ok': False, 'error': 'The server file changed during download'}
                    raw = base64.b64decode(res.get('dataBase64', ''))
                    output.write(raw)
                    offset += len(raw)
                    if offset >= size or not res.get('truncated'):
                        break
                    if not raw:
                        return {'ok': False, 'error': 'The server returned no data before the end of the file'}
            if offset != size:
                return {'ok': False, 'error': 'The server file changed during download'}
            local_file = remote_cache.install(temp, destination, read_only=True)
        finally:
            temp.unlink(missing_ok=True)
        self._handed_out(local_file)
        return self._described(remote, target, {
            'ok': True, 'localPath': str(local_file), 'name': local_file.name, 'size': size, 'truncated': False, 'readOnly': True,
        })

    def stat_server_path(self, remote: dict, server_path: str) -> dict:
        """Metadata of an explicit server path (``exists`` is False when missing). Blocking."""
        try:
            target = self._explicit_target(remote, server_path)
        except ValueError as error:
            return {'ok': False, 'error': str(error)}
        res = self._service().call('workspaceOp', {
            'name': remote['environment'], 'op': 'stat', 'cwd': remote['remotePath'], 'path': target, 'followSymlinks': True,
        }, timeout=30.0)
        if res.get('ok'):
            res = self._described(remote, target, dict(res))
        return res

    def cached_home(self, remote: dict | None) -> str:
        """The server home if :meth:`remote_home` already fetched it; never blocks on the network."""
        if not remote:
            return ''
        with self._home_lock:
            return self._home_cache.get((remote.get('environment'), remote.get('host', '')), '')

    def remote_home(self, remote: dict, *, refresh: bool = False) -> str:
        """Home folder of the server user, from ``workspace.home``, cached per environment."""
        key = (remote['environment'], remote.get('host', ''))
        with self._home_lock:
            cached = self._home_cache.get(key)
        if cached and not refresh:
            return cached
        res = self._service().call('workspaceOp', {'name': remote['environment'], 'op': 'home'}, timeout=30.0)
        home = str(res.get('home') or '') if res.get('ok') else ''
        if not home:
            raise ValueError(str(res.get('error') or 'Remote home directory is unavailable'))
        home = remote_paths.normalize(home, remote.get('platform', 'linux'))
        with self._home_lock:
            self._home_cache[key] = home
        return home

    def attachments_dir(self, remote: dict, session_id: str) -> str:
        """``<server home>/.local/share/umeko/attachments/<session id>`` (Windows: ``\\`` separators)."""
        if not isinstance(session_id, str) or not _SESSION_ID.fullmatch(session_id) or session_id in ('.', '..'):
            raise ValueError('A valid session id is required')
        platform = remote.get('platform', 'linux')
        home = self.remote_home(remote)
        return remote_paths.normalize(remote_paths.join_rel(home, f'.local/share/umeko/attachments/{session_id}', platform), platform)

    def execute(self, session: dict, operation: str, args: dict | None = None) -> dict:
        args = dict(args or {})
        remote = self._remote_info(session)
        if remote:
            return self._execute_remote(remote, operation, args)
        return self._execute_local(session, operation, args)

    def _execute_remote(self, remote: dict, operation: str, args: dict) -> dict:
        env_name = remote['environment']
        platform = remote.get('platform', 'linux')
        root = remote['remotePath']
        timeout = max(5.0, min(float(args.get('timeoutMs', 30000)) / 1000.0 + 15.0, 240.0))

        if operation == 'workspace.sshTarget':
            res = self._service().call('workspaceOp', {'name': env_name, 'op': 'sshTarget'}, timeout=20.0)
            if res.get('ok'):
                res['remotePath'] = root
            return res

        if operation == 'workspace.home':
            return self._service().call('workspaceOp', {'name': env_name, 'op': 'home'}, timeout=30.0)

        if operation == 'workspace.exec':
            cwd = self._remote_resolve(remote, args.get('cwd', '.'), allow_outside=bool(args.get('allowOutside')))
            payload = {
                'name': env_name,
                'op': 'exec',
                'cwd': cwd,
                'env': args.get('env') if isinstance(args.get('env'), dict) else {},
                'timeoutMs': int(args.get('timeoutMs', 30000)),
                'maxOutputBytes': int(args.get('maxOutputBytes', 1024 * 1024)),
            }
            if isinstance(args.get('argv'), list):
                payload['argv'] = [str(item) for item in args['argv']]
            elif isinstance(args.get('command'), str):
                payload['command'] = args['command']
            else:
                return {'ok': False, 'error': 'argv or command is required'}
            return self._service().call('workspaceOp', payload, timeout=timeout)

        if operation == 'workspace.readDir':
            target = self._remote_resolve(remote, args.get('path', '.'), allow_outside=bool(args.get('allowOutside')))
            return self._service().call('workspaceOp', {
                'name': env_name, 'op': 'readDir', 'cwd': root, 'path': target,
                'withMetadata': bool(args.get('withMetadata', False)),
            }, timeout=30.0)

        if operation == 'workspace.stat':
            target = self._remote_resolve(remote, args.get('path', '.'), allow_outside=bool(args.get('allowOutside')))
            return self._service().call('workspaceOp', {
                'name': env_name, 'op': 'stat', 'cwd': root, 'path': target,
                'followSymlinks': args.get('followSymlinks', True) is not False,
            }, timeout=30.0)

        if operation == 'workspace.readFile':
            target = self._remote_resolve(remote, args.get('path', ''), allow_outside=bool(args.get('allowOutside')))
            max_bytes = max(1, min(int(args.get('maxBytes', 512 * 1024)), 2 * 1024 * 1024))
            return self._service().call('workspaceOp', {
                'name': env_name, 'op': 'readFile', 'cwd': root, 'path': target, 'maxBytes': max_bytes,
            }, timeout=60.0)

        if operation == 'workspace.writeFile':
            target = self._remote_resolve(remote, args.get('path', ''), allow_outside=bool(args.get('allowOutside')))
            payload = {'name': env_name, 'op': 'writeFile', 'cwd': root, 'path': target}
            if isinstance(args.get('dataBase64'), str):
                payload['dataBase64'] = args['dataBase64']
            else:
                payload['content'] = str(args.get('content', ''))
            return self._service().call('workspaceOp', payload, timeout=60.0)

        if operation == 'workspace.mkdir':
            target = self._remote_resolve(remote, args.get('path', ''), allow_outside=bool(args.get('allowOutside')))
            return self._service().call('workspaceOp', {'name': env_name, 'op': 'mkdir', 'cwd': root, 'path': target}, timeout=30.0)

        if operation == 'workspace.remove':
            target = self._remote_resolve(remote, args.get('path', ''), allow_outside=bool(args.get('allowOutside')))
            if remote_paths.rel_path_under(root, target) == '':
                return {'ok': False, 'error': 'Cannot remove the workspace root'}
            return self._service().call('workspaceOp', {
                'name': env_name, 'op': 'remove', 'cwd': root, 'path': target,
                'recursive': args.get('recursive', True) is not False,
                'force': args.get('force', True) is not False,
            }, timeout=60.0)

        if operation == 'workspace.rename':
            source = self._remote_resolve(remote, args.get('path', ''))
            dest = self._remote_resolve(remote, args.get('destination', ''))
            if remote_paths.rel_path_under(root, source) == '' or remote_paths.rel_path_under(root, dest) == '':
                return {'ok': False, 'error': 'Cannot rename the workspace root'}
            return self._service().call('workspaceOp', {
                'name': env_name, 'op': 'rename', 'cwd': root, 'path': source, 'destination': dest,
            }, timeout=30.0)

        if operation == 'workspace.previewFile':
            target = self._remote_resolve(remote, args.get('path', ''))
            requested = args.get('maxBytes', preview_limit(remote_paths.base_name(target)))
            max_bytes = max(1, min(int(requested), MAX_PREVIEW_BYTES))
            res = self._service().call('workspaceOp', {
                'name': env_name, 'op': 'readFile', 'cwd': root, 'path': target, 'maxBytes': max_bytes,
            }, timeout=transfer_timeout(max_bytes))
            if not res.get('ok'):
                return res
            raw = base64.b64decode(res.get('dataBase64', ''))
            local_file = _replace_cache_file(self._cache_path(env_name, target, platform), raw)
            self._handed_out(local_file)
            remote_previews.remember(local_file, remote, target, display=remote_paths.display(remote, target),
                                     truncated=bool(res.get('truncated')), size=res.get('size', len(raw)))
            return {'ok': True, 'localPath': str(local_file), 'name': local_file.name, 'size': res.get('size', len(raw)), 'truncated': bool(res.get('truncated'))}

        return {'ok': False, 'error': 'Unknown workspace operation: ' + operation}

    def _execute_local(self, session: dict, operation: str, args: dict) -> dict:
        root = self._local_root(session)
        if operation == 'workspace.sshTarget':
            return {'ok': False, 'error': 'Current workspace is local'}
        if operation == 'workspace.home':
            return {'ok': True, 'home': str(Path.home()), 'cwd': str(root), 'platform': 'windows' if os.name == 'nt' else 'linux'}
        if operation == 'workspace.exec':
            cwd = self._local_resolve(root, args.get('cwd', '.'))
            env = {k: v for k, v in os.environ.items() if not k.upper().endswith(('API_KEY', 'ACCESS_TOKEN', 'SECRET_KEY', 'PASSWORD', '_AK', '_SK'))}
            env.update(GIT_TERMINAL_PROMPT='0', GIT_OPTIONAL_LOCKS='0', PAGER='cat', GIT_PAGER='cat')
            if isinstance(args.get('env'), dict):
                for k, v in args['env'].items():
                    if isinstance(k, str) and isinstance(v, str):
                        env[k] = v
            timeout_s = max(1.0, min(float(args.get('timeoutMs', 30000)) / 1000.0, 240.0))
            max_bytes = max(1024, min(int(args.get('maxOutputBytes', 1024 * 1024)), 4 * 1024 * 1024))
            argv = args.get('argv')
            if isinstance(argv, list) and argv:
                cmd = [str(item) for item in argv]
            elif isinstance(args.get('command'), str) and args['command'].strip():
                cmd = ['powershell.exe', '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', args['command']] if os.name == 'nt' else ['/bin/sh', '-c', args['command']]
            else:
                return {'ok': False, 'error': 'argv or command is required'}
            try:
                from .windows_job import run_managed
                proc = run_managed(cmd, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout_s, creationflags=CREATE_NO_WINDOW)
            except subprocess.TimeoutExpired:
                return {'ok': True, 'stdout': '', 'stderr': '', 'exitCode': None, 'timedOut': True, 'truncated': False}
            except OSError as error:
                return {'ok': False, 'error': str(error)}
            out = proc.stdout[:max_bytes]
            err = proc.stderr[:max_bytes]
            return {
                'ok': True,
                'stdout': out.decode('utf-8', 'replace'),
                'stderr': err.decode('utf-8', 'replace'),
                'exitCode': proc.returncode,
                'timedOut': False,
                'truncated': len(proc.stdout) > max_bytes or len(proc.stderr) > max_bytes,
            }
        if operation == 'workspace.readDir':
            target = self._local_resolve(root, args.get('path', '.'))
            entries = []
            for entry in os.scandir(target):
                row = {'name': entry.name, 'path': str(Path(entry.path)), 'isDirectory': entry.is_dir(follow_symlinks=False), 'isFile': entry.is_file(follow_symlinks=False)}
                if args.get('withMetadata'):
                    try:
                        st = entry.stat(follow_symlinks=False)
                        row.update(size=st.st_size, modifiedAtMs=int(st.st_mtime * 1000), isSymlink=entry.is_symlink())
                    except OSError:
                        pass
                entries.append(row)
            return {'ok': True, 'path': str(target), 'entries': entries}
        if operation == 'workspace.stat':
            target = self._local_resolve(root, args.get('path', '.'))
            if not target.exists():
                return {'ok': True, 'exists': False, 'path': str(target)}
            st = target.stat() if args.get('followSymlinks', True) is not False else target.lstat()
            return {'ok': True, 'exists': True, 'path': str(target), 'isDirectory': target.is_dir(), 'isFile': target.is_file(), 'isSymlink': target.is_symlink(), 'size': st.st_size, 'modifiedAtMs': int(st.st_mtime * 1000)}
        if operation == 'workspace.readFile':
            target = self._local_resolve(root, args.get('path', ''))
            max_bytes = max(1, min(int(args.get('maxBytes', 512 * 1024)), 2 * 1024 * 1024))
            size = target.stat().st_size
            with target.open('rb') as handle:
                raw = handle.read(max_bytes)
            return {'ok': True, 'path': str(target), 'dataBase64': base64.b64encode(raw).decode('ascii'), 'size': size, 'truncated': size > len(raw)}
        if operation == 'workspace.writeFile':
            target = self._local_resolve(root, args.get('path', ''))
            target.parent.mkdir(parents=True, exist_ok=True)
            raw = base64.b64decode(args['dataBase64']) if isinstance(args.get('dataBase64'), str) else str(args.get('content', '')).encode('utf-8')
            target.write_bytes(raw)
            return {'ok': True, 'path': str(target)}
        if operation == 'workspace.mkdir':
            target = self._local_resolve(root, args.get('path', ''))
            target.mkdir(parents=True, exist_ok=True)
            return {'ok': True, 'path': str(target)}
        if operation == 'workspace.remove':
            target = self._local_resolve(root, args.get('path', ''))
            if target == root:
                return {'ok': False, 'error': 'Cannot remove the workspace root'}
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            elif target.exists() or target.is_symlink():
                target.unlink()
            return {'ok': True, 'path': str(target)}
        if operation == 'workspace.rename':
            source = self._local_resolve(root, args.get('path', ''))
            dest = self._local_resolve(root, args.get('destination', ''))
            source.rename(dest)
            return {'ok': True, 'path': str(source), 'destination': str(dest)}
        if operation == 'workspace.previewFile':
            target = self._local_resolve(root, args.get('path', ''))
            return {'ok': True, 'localPath': str(target), 'name': target.name, 'size': target.stat().st_size, 'truncated': False}
        return {'ok': False, 'error': 'Unknown workspace operation: ' + operation}
