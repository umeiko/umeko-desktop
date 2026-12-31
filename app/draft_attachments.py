"""Small, restart-safe attachment helpers used by composer drafts.

The composer keeps only references in its draft store.  Image bytes are
prepared immediately before a prompt is sent, so a restart never has to
recreate a Qt object or read a large base64 value from the state database.
"""

from __future__ import annotations

import base64
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import urlsplit


MAX_ATTACHMENTS = 20
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_IMAGE_PIXELS = 40_000_000
MAX_IMAGE_EDGE = 2560

# These are the only fields that have a useful meaning after a restart.  In
# particular, ``data`` and ``preview`` are deliberately excluded.
PERSISTED_ATTACHMENT_FIELDS = frozenset({
    "id", "kind", "path", "name", "url", "localFile", "localPath", "sessionId",
    "source", "environment", "remotePath", "platform", "initialFolder", "host", "serverPath",
    "databaseUsage", "databaseSource", "unavailable", "uploadError", "retryable", "size", "mtimeNs", "sha256",
})


def _server_path(path, platform):
    if platform == "windows":
        return PureWindowsPath(path).is_absolute()
    if platform:
        return PurePosixPath(path).is_absolute() and "\\" not in path and not path.startswith("//")
    return PurePosixPath(path).is_absolute() or PureWindowsPath(path).is_absolute()


def _has_control(value):
    return any(ord(c) < 0x20 or 0x7f <= ord(c) <= 0x9f for c in value)


def _consistent_reference(item, kind, path):
    for key in ("path", "localPath", "serverPath", "remotePath", "url"):
        if key not in item:
            continue
        value = item[key]
        if (not isinstance(value, str) or not value.strip() or _has_control(value)
                or ".." in value.replace("\\", "/").split("/")):
            return False
    for key in ("initialFolder", "host"):
        value = item.get(key)
        if isinstance(value, str) and _has_control(value):
            return False
    source = item.get("source")
    if source not in (None, "local", "remote"):
        return False
    if kind in ("web", "terminal"):
        return (not item.get("localFile") and not _is_remote(item)
                and not any(k in item for k in ("remotePath", "serverPath", "localPath"))
                and (item.get("url", path) == path if kind == "web" else "url" not in item))
    if _is_remote(item):
        if (source == "local" or item.get("localFile") or not _server_path(path, item.get("platform"))
                or any(item.get(k, path) != path for k in ("serverPath", "remotePath", "url"))):
            return False
        # Uploaded files may retain a separate local preview beside the server path.
        return "localPath" not in item or (item.get("serverPath") == path
                                           and Path(item["localPath"]).is_absolute())
    if ("remotePath" in item or "serverPath" in item or item.get("localPath", path) != path
            or (item.get("platform") and not _server_path(path, item["platform"]))):
        return False
    if item.get("url", path) != path:
        from PySide6.QtCore import QUrl
        url = QUrl(item["url"])
        return url.isLocalFile() and Path(url.toLocalFile()) == Path(path)
    return True


def remote_dispatch_ready(controller, record, items):
    """Only resolved references belonging to this server may enter its prompt."""
    if not items or not getattr(record, "workspace", ""):
        return True
    resolver = getattr(controller, "_remote_project_for_workspace", None)
    remote = resolver(record.workspace) if callable(resolver) else None
    if not remote:
        return True
    platform = remote.get("platform", "linux")
    for item in items:
        ref = persistable_attachment(item)
        if not ref or item.get("uploading") or item.get("uploadError") or item.get("unavailable"):
            return False
        if ref["kind"] in ("web", "terminal"):
            continue
        if (ref.get("source") != "remote" or ref.get("environment") != remote["environment"]
                or ref.get("platform", platform) != platform or not _server_path(ref["path"], platform)
                or item.get("path") != ref["path"]):
            return False
    return True


def persistable_attachment(item, *, strict_local=False):
    """Return a bounded JSON-friendly attachment reference.

    Invalid values are dropped instead of allowing a Qt object, bytes, or an
    upload task to enter the draft database.
    """
    if not isinstance(item, dict):
        return None
    # A draft is untrusted persisted input.  Reject embedded control bytes
    # before any path or URL handling so they cannot survive a restart or
    # become an argument to a later sender.
    if any(isinstance(value, str) and "\x00" in value for value in item.values()):
        return None
    kind = item.get("kind")
    if type(kind) is not str or kind not in {"file", "folder", "image", "web", "terminal", "session"}:
        return None
    if kind == "session":
        from .message_attachments import session_attachment
        if not session_attachment(item):
            return None
    identifier = item.get("id")
    if not isinstance(identifier, str) or not identifier.strip():
        return None
    path = item.get("path")
    if kind == "web":
        path = path or item.get("url")
    elif _is_remote(item):
        path = path or item.get("serverPath") or item.get("remotePath")
    if not isinstance(path, str) or not path.strip() or path.lower().startswith("data:"):
        return None
    if not _consistent_reference(item, kind, path):
        return None
    if kind == "web":
        try:
            url = urlsplit(path)
            if (url.scheme not in {"http", "https"} or not url.hostname or url.username is not None
                    or url.netloc.endswith(":") or url.port == 0
                    or any(c.isspace() for c in url.netloc) or "\\" in url.netloc):
                return None
        except ValueError:
            return None
    elif kind == "terminal":
        from .message_attachments import terminal_attachment
        if not terminal_attachment({"terminalId": path, "name": item.get("name", path)}):
            return None
    else:
        if not _is_remote(item) and strict_local:
            if not Path(path).is_absolute() or os.path.normpath(path) != path:
                return None
    result = {}
    for key in PERSISTED_ATTACHMENT_FIELDS.intersection(item):
        value = item[key]
        if key in ("localFile", "databaseSource", "unavailable", "retryable"):
            if type(value) is not bool:
                return None
        elif key == "size":
            if type(value) is not int or value < 0:
                return None
        elif type(value) is not str or value.lower().startswith("data:"):
            return None
        result[key] = value
    result["path"] = path
    result.setdefault("kind", kind)
    if "name" not in result:
        result["name"] = Path(path).name or path
    return result


def persistable_attachments(items, *, limit=MAX_ATTACHMENTS):
    """Serialize at most ``limit`` attachment references, preserving order."""
    result = []
    for item in items or ():
        value = persistable_attachment(item)
        if value is not None:
            result.append(value)
        if len(result) >= limit:
            break
    return result


def capture_attachment_metadata(item):
    """Capture only constant-cost metadata on the editor thread."""
    result = dict(item) if isinstance(item, dict) else {}
    path = result.get("path", "")
    if result.get("localFile") and not _is_remote(result):
        try:
            stat = Path(path).stat()
            result["size"] = int(stat.st_size)
            result["mtimeNs"] = str(getattr(stat, "st_mtime_ns", int(stat.st_mtime * 1_000_000_000)))
        except (OSError, ValueError, TypeError):
            result["unavailable"] = True
    return result


def _is_remote(item):
    return item.get("source") == "remote" or bool(item.get("environment"))


def restore_attachments(items, *, limit=MAX_ATTACHMENTS):
    """Validate references loaded from disk.

    Missing local files are pruned and reported to the caller.  Remote
    references are retained while offline because their availability can only
    be checked by the remote workspace service.
    """
    valid, missing = [], []
    for raw in items or ():
        item = persistable_attachment(raw)
        if item is None:
            continue
        path = item.get("path", "")
        if item.get("kind") == "terminal":
            item.setdefault("initialFolder", "")
        if item.get("kind") == "web":
            valid.append(item)
        elif _is_remote(item) or item.get("kind") == "terminal":
            item["restoredReference"] = True
            valid.append(item)
        else:
            try:
                stat = Path(path).stat()
            except (FileNotFoundError, NotADirectoryError):
                item["unavailable"] = True
                missing.append(item)
                continue
            except (OSError, ValueError, TypeError):
                # Access errors are not proof of deletion.
                item.update(unavailable=True, uploadError=UNVERIFIED_TEXT)
            else:
                if local_file_changed(item, stat):
                    item.update(unavailable=True, uploadError=FILE_CHANGED_TEXT)
            item.update(localFile=True, restoredLocal=True)
            valid.append(item)
        if len(valid) >= limit:
            break
    return valid, missing


def report_removed(controller, missing):
    names = [Path(item["path"]).name or item["name"] for item in missing]
    from PySide6.QtCore import QTimer
    message = ("Removed missing draft attachments: " + ", ".join(names)
               if getattr(controller, "language", "") == "en"
               else "已移除不存在的草稿附件：" + "、".join(names))
    # Startup hydration precedes the QML toast connection.
    QTimer.singleShot(0, controller, lambda: controller.toast.emit(message))


def _local_image_bytes(path):
    """Encode a local image using the same bounded PNG path as the composer."""
    try:
        if not path.is_file() or path.stat().st_size > MAX_IMAGE_BYTES:
            return None
        from PySide6.QtCore import QBuffer, QIODevice, Qt
        from PySide6.QtGui import QImageReader

        reader = QImageReader(str(path))
        size = reader.size()
        if size.isValid() and size.width() * size.height() > MAX_IMAGE_PIXELS:
            return None
        image = reader.read()
        if image.isNull():
            return None
        if max(image.width(), image.height()) > MAX_IMAGE_EDGE:
            image = image.scaled(MAX_IMAGE_EDGE, MAX_IMAGE_EDGE, Qt.KeepAspectRatio,
                                 Qt.SmoothTransformation)
        buffer = QBuffer()
        if not buffer.open(QIODevice.WriteOnly) or not image.save(buffer, "PNG"):
            return None
        return base64.b64encode(bytes(buffer.data())).decode("ascii")
    except (OSError, ValueError, RuntimeError, TypeError):
        return None


UNVERIFIED_TEXT = "无法验证原附件，请重新选择文件后再发送。"
FILE_CHANGED_TEXT = "附件文件已发生变化，请重新选择后再发送。"


def unavailable_attachment_message(items):
    if any(isinstance(item, dict) and item.get("uploadError") == FILE_CHANGED_TEXT for item in items):
        return FILE_CHANGED_TEXT
    if any(isinstance(item, dict) and item.get("uploadError") == UNVERIFIED_TEXT for item in items):
        return UNVERIFIED_TEXT
    return "草稿附件不可用，请移除或重新添加"


def local_file_changed(item, stat):
    return ((item.get("size") is not None and int(item["size"]) != stat.st_size)
            or (item.get("mtimeNs") is not None and str(item["mtimeNs"]) != str(stat.st_mtime_ns)))


def prepare_attachments_for_send(items, *, image_paths_only=False):
    """Prepare ephemeral prompt attachments and image payloads.

    Returns ``(prepared_items, images, error)``.  ``prepared_items`` never
    contains generated base64.  A local image that disappeared is an error so
    sending cannot silently turn a user attachment into a different message.
    Remote and path-only images are safely represented as file references.
    """
    prepared, images = [], []
    for raw in items or ():
        item = dict(raw) if isinstance(raw, dict) else None
        if not item:
            continue
        if item.get("unavailable"):
            return [], [], "附件已移动、删除或不可用，请重新选择后再发送。"
        if item.get("localFile") and not _is_remote(item) and item.get("path"):
            try:
                stat = Path(item["path"]).stat()
                if local_file_changed(item, stat):
                    return [], [], FILE_CHANGED_TEXT
            except (OSError, ValueError, TypeError):
                return [], [], "附件已移动、删除或不可用，请重新选择后再发送。"
        if item.get("kind") != "image" or image_paths_only:
            if item.get("kind") == "image" and image_paths_only:
                item["kind"] = "file"
            prepared.append(item)
            continue
        encoded = item.get("data")
        mime = item.get("mime") or "image/png"
        if not encoded:
            path_text = item.get("path", "")
            if _is_remote(item) or not bool(item.get("localFile", False)):
                # The remote path is readable by the remote runtime.  It does
                # not belong in the local image payload list.
                item["kind"] = "file"
                prepared.append(item)
                continue
            encoded = _local_image_bytes(Path(path_text))
            if not encoded:
                return [], [], "附件图片已移动、删除或无法读取，请重新选择。"
            mime = "image/png"
        images.append({"type": "image", "data": encoded, "mimeType": mime})
        # The prompt still carries a path reference.  Keep the transient data
        # out of the attachment object that may be persisted by the caller.
        item.pop("data", None)
        item.pop("mime", None)
        prepared.append(item)
    return prepared, images, ""


def restored_reference_unavailable(controller, record, item):
    if item.get("unavailable"):
        return True
    if not item.get("restoredReference"):
        return False
    if item.get("kind") == "terminal":
        # Only a live terminal can grant a new reference after restart.
        return True
    remote = controller._remote_project_for_workspace(record.workspace)
    return not (remote and remote["environment"] == item.get("environment")
                and any(row["name"] == remote["environment"] and row["state"] == "connected"
                        for row in controller.remoteEnvironments))


def attachment_is_available(item):
    """Cheap on-demand availability check used before a queued send."""
    if not isinstance(item, dict):
        return False
    if item.get("kind") in {"web", "terminal"} or _is_remote(item):
        return True
    try:
        return Path(item.get("path", "")).exists()
    except (OSError, ValueError, TypeError):
        return False
