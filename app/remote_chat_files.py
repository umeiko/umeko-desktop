"""Open, attach, copy and reveal server files shown in a remote session's chat.

Tool cards, delivered cards and image previews of a remote project refer to
files on the server. Their rows carry explicit source fields
(``remote_paths.source_fields``); rows indexed before those fields existed are
mapped from the raw tool argument when QML marks them as tool paths. A path
of a remote item is never checked against this PC's file system: a Windows
server path ``C:\\work\\a.py`` may also exist locally with other content.

All server I/O runs through ``RemoteRequests`` on a worker thread; results are
applied only when the request is still the latest one and the user is still on
the session that asked (dsh-remote 1.6.8 ``NativeRemoteLink`` likewise keeps
the remote path as the file identity and downloads a copy for local viewers).
"""
from __future__ import annotations

import time
import uuid
from pathlib import Path

from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

from . import remote_cache, remote_paths, remote_previews
from .chatbox import AUDIO_SUFFIXES, VIDEO_SUFFIXES, media_view
from .document_preview import document_kind
from .remote_requests import RemoteRequests
from .workspace_executor import MAX_PREVIEW_BYTES

IMAGE_SUFFIXES = frozenset(('.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp'))
# Images above this size are not previewed in the viewer (chatbox.py uses the
# same 20 MiB bound); the shared preview read would cut them, so they are
# downloaded whole and opened with the system program instead.
INLINE_IMAGE_BYTES = MAX_PREVIEW_BYTES
COPY_NOTICE = '这是服务器文件的副本，在这里的修改不会写回服务器'


def _kind_for(name: str) -> str:
    suffix = Path(name).suffix.lower()
    if suffix in IMAGE_SUFFIXES:
        return 'image'
    if suffix in AUDIO_SUFFIXES:
        return 'audio'
    if suffix in VIDEO_SUFFIXES:
        return 'video'
    return document_kind(name, '') or 'file'


class RemoteChatFiles(QObject):
    #: request id, media row of the downloaded copy (path = cache file, plus serverPath/display/truncated)
    opened = Signal(str, 'QVariantMap')
    loadingChanged = Signal()

    def __init__(self, controller):
        super().__init__(controller)
        self.c = controller
        self._requests = RemoteRequests(self)
        self._requests.finished.connect(self._finished)
        self._loading = ''
        self._video = ''

    @Slot(str)
    def holdVideo(self, path):
        """Prevent eviction of the active playback copy until the overlay closes."""
        if self._video:
            remote_cache.release(self._video)
        self._video = path
        if path:
            remote_cache.mark_in_use(path)

    # ----- session helpers ---------------------------------------------------
    def _executor(self):
        return self.c._workspace_executor

    def _current(self):
        view = self.c._view
        workspace = getattr(view, 'workspace', '') or ''
        return view, workspace, (self.c._remote_project_for_workspace(workspace) if workspace else None)

    def _remote_of(self, info: dict) -> dict:
        _, _, current = self._current()
        if current and current.get('environment') == info['environment']:
            return current
        return {'environment': info['environment'], 'host': info['host'], 'platform': info['platform'],
                'remotePath': remote_paths.dirname(info['serverPath'], info['platform'])}

    def describe_item(self, item) -> dict:
        """Remote facts of a chat item, or ``{}`` for a local one. Pure; never touches the network."""
        if not isinstance(item, dict) or item.get('kind') == 'web':
            return {}
        if item.get('source') == 'local':
            return {}
        _, workspace, current = self._current()
        if item.get('source') == 'remote' and isinstance(item.get('serverPath'), str) and item['serverPath']:
            platform = str(item.get('platform') or (current or {}).get('platform') or 'linux')
            info = {'source': 'remote', 'serverPath': item['serverPath'], 'platform': platform,
                    'environment': str(item.get('environment') or (current or {}).get('environment') or ''),
                    'host': str(item.get('host') or item.get('environment') or (current or {}).get('host') or '')}
            if not info['environment']:
                return {}
        elif item.get('toolPath') and current:
            # A tool row indexed before rows carried source fields: the tool ran
            # on the server, so its raw argument is a server-side path.
            raw = item.get('rawPath') or item.get('path')
            if not isinstance(raw, str) or not raw.strip():
                return {}
            try:
                server = remote_paths.server_path_for(current, raw, mirror_dir=workspace,
                                                      home_dir=self._executor().cached_home(current))
            except ValueError:
                return {}
            info = {'source': 'remote', 'serverPath': server, 'platform': current.get('platform') or 'linux',
                    'environment': current['environment'], 'host': current.get('host') or current['environment']}
            if isinstance(item.get('rawPath'), str) and item['rawPath'].strip().startswith(('~', '@~')):
                info['rawPath'] = item['rawPath']
        else:
            return {}
        info['display'] = remote_paths.display(info, info['serverPath'])
        info['copyPath'] = remote_paths.native_separators(info['serverPath'], info['platform'])
        info['name'] = remote_paths.base_name(info['serverPath'])
        return info

    def _cache_root(self) -> Path:
        return Path(self.c.store.directory) / 'cache' / 'remote-previews'

    def remember_copy(self, item, *, replace: bool = True) -> bool:
        """Register the local copy behind a delivered server file in ``remote_previews``.

        ``submit_to_chatbox`` and the generation tools download or write the
        copy in the runtime (``chatbox.mjs``, ``generation.mjs``), so the
        executor never recorded it. Once registered, the preview pane shows
        ``host:server path`` and "open the full file" fetches the server file,
        the same as for copies the executor reads. Only an existing file in the
        preview cache is accepted. ``replace=False`` keeps an entry the
        executor already recorded for this copy (it knows whether it is cut).
        """
        item = dict(item or {})
        path = item.get('path')
        if item.get('source') != 'remote' or not isinstance(path, str) or not path:
            return False
        info = self.describe_item(item)
        if not info:
            return False
        try:
            local = Path(path).resolve()
            if not local.is_relative_to(self._cache_root().resolve()) or not local.is_file():
                return False
            size = item.get('serverBytes')
            size = int(size) if isinstance(size, (int, float)) else local.stat().st_size
            if local.suffix.lower() in VIDEO_SUFFIXES and (item.get('truncated') or local.stat().st_size != size):
                return False
        except (OSError, ValueError):
            return False
        known = remote_previews.lookup(local)
        if not replace and known and known.get('serverPath') == info['serverPath']:
            return True
        remote_previews.remember(local, self._remote_of(info), info['serverPath'], display=info['display'],
                                 truncated=False, size=size)
        return True

    # ----- QML API -----------------------------------------------------------
    @Property(bool, notify=loadingChanged)
    def loading(self):
        return bool(self._loading)

    @Slot('QVariantMap', result='QVariantMap')
    def describe(self, item):
        return self.describe_item(dict(item or {}))

    @Slot('QVariantMap', result=bool)
    def useCopy(self, item):
        """True when the whole server file is already copied here and can be shown as is.

        The runtime sets ``serverBytes`` on delivered items whose copy it holds,
        and :meth:`open` on rows it fetched. The copy is registered so the
        preview pane shows the server path. Items without ``serverBytes`` or
        whose copy was cleaned up are fetched again with :meth:`open`.
        """
        item = dict(item or {})
        if not isinstance(item.get('serverBytes'), (int, float)):
            return False
        return self.remember_copy(item, replace=False)

    @Slot('QVariantMap', str, result=str)
    def open(self, item, mode):
        """Fetch the server file of ``item`` in the background; ``''`` when the item is local.

        ``mode`` ``preview``: text/code/markdown, images and videos open in Umeko's
        viewers, other files as a read-only copy in the system program,
        folders in the file tree. ``external``: always the system program.
        ``draft``: preview only, never hand an unsent attachment to the OS.
        """
        info = self.describe_item(dict(item or {}))
        if not info:
            return ''
        view, workspace, _ = self._current()
        remote = self._remote_of(info)
        executor = self._executor()
        draft = mode == 'draft'
        mode = 'external' if mode == 'external' else 'preview'

        def work():
            server = info['serverPath']
            if info.get('rawPath'):
                server = remote_paths.server_path_for(remote, info['rawPath'], mirror_dir=workspace,
                                                      home_dir=executor.remote_home(remote))
            stat = executor.stat_server_path(remote, server)
            if not stat.get('ok'):
                return stat
            if not stat.get('exists', True):
                return {'ok': False, 'missing': True, 'serverPath': server, 'display': remote_paths.display(remote, server)}
            if stat.get('isDirectory'):
                return {'ok': True, 'action': 'folder', 'serverPath': server}
            kind = _kind_for(remote_paths.base_name(server))
            size = int(stat.get('size') or 0)
            if mode == 'preview' and (kind in ('markdown', 'code', 'text') or (kind == 'image' and size <= INLINE_IMAGE_BYTES)):
                result = executor.preview_server_file(remote, server)
                if result.get('ok'):
                    result.update(action='preview', kind=kind, draft=draft)
                return result
            if draft and kind != 'video':
                return {'ok': False, 'unsupportedPreview': True}
            result = executor.download_server_file(remote, server)
            if result.get('ok'):
                # A video needs the full file, even when its index is at the end.
                preview_video = mode == 'preview' and kind == 'video'
                result.update(action='preview' if preview_video else 'external', kind=kind)
            return result

        request_id = self._requests.submit('open', view.key, work)
        self._loading = request_id
        self.loadingChanged.emit()
        self.c.toast.emit('正在读取服务器文件…')
        return request_id

    @Slot('QVariantMap', result=bool)
    def attach(self, item):
        """Attach a server file by its server path; nothing is downloaded."""
        info = self.describe_item(dict(item or {}))
        if not info:
            return False
        view = self.c._view
        if view.busy and view.phase != 'running':
            self.c.toast.emit('Pi 加载完成后可添加附件')
            return True
        if any(row.get('path') == info['serverPath'] for row in view.attachments):
            return True
        if len(view.attachments) >= 20:
            self.c.toast.emit('一次最多添加 20 个附件')
            return True
        view.attachments.append({
            'id': uuid.uuid4().hex, 'name': info['name'], 'kind': 'folder' if (item or {}).get('kind') == 'folder' else 'file',
            'path': info['serverPath'], 'display': info['display'],
            **remote_paths.source_fields(info, info['serverPath']),
        })
        self.c.attachmentsChanged.emit()
        return True

    @Slot('QVariantMap', result=bool)
    def reveal(self, item):
        info = self.describe_item(dict(item or {}))
        if not info:
            return False
        self.c._desktop_plugins.revealServerPath(info['serverPath'])
        return True

    @Slot('QVariantMap', result=str)
    def copyPath(self, item):
        info = self.describe_item(dict(item or {}))
        if not info:
            return ''
        self.c.copy(info['copyPath'])
        return info['copyPath']

    # ----- results -----------------------------------------------------------
    def _finished(self, kind, request_id, session_key, result):
        if kind != 'open':
            return
        if request_id == self._loading:
            self._loading = ''
            self.loadingChanged.emit()
        if session_key != self.c._view.key or getattr(self.c, '_closing', False):
            return  # The user moved to another session; never show it there.
        result = result if isinstance(result, dict) else {'ok': False, 'error': str(result)}
        if not result.get('ok'):
            # Fixed texts so the English UI can translate them (I18n.t looks up whole strings).
            if result.get('missing'):
                self.c.toast.emit('服务器上没有这个文件')
            elif result.get('unsupportedPreview'):
                self.c.toast.emit('暂不支持预览此附件')
            elif result.get('tooLarge'):
                self.c.toast.emit('文件超过 512 MiB，无法完整下载')
            else:
                self.c.toast.emit('无法读取服务器文件')
            return
        action = result.get('action')
        if action == 'folder':
            self.c._desktop_plugins.revealServerPath(result['serverPath'])
            return
        if action == 'external':
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(result['localPath'])):
                self.c.toast.emit('无法打开，请检查文件关联')
                return
            self.c.toast.emit(COPY_NOTICE)
            return
        rows = media_view([{
            'path': result['localPath'], 'kind': result.get('kind') or 'file', 'title': result.get('name'),
            # A fresh copy may replace an older one at the same cache path.
            'modified': str(time.time_ns()),
            **{key: result.get(key) for key in ('source', 'environment', 'host', 'platform', 'serverPath', 'display')},
        }])
        if not rows:
            return
        row = rows[0]
        if result.get('draft') and row['kind'] == 'image' and not row.get('preview'):
            self.c.toast.emit(row.get('previewNote') or '图片暂不可预览')
            return
        row['truncated'] = bool(result.get('truncated'))
        row['serverBytes'] = int(result.get('size') or 0)
        self.opened.emit(request_id, row)
