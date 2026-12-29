"""Bounded, cached presentation of local references from Pi tool results."""
from functools import lru_cache
from pathlib import Path
from PySide6.QtCore import QUrl
from PySide6.QtGui import QImageIOHandler, QImageReader
from .text_limits import clip_text
from .document_preview import document_kind

AUDIO_SUFFIXES = frozenset(('.wav', '.mp3', '.m4a', '.aac', '.ogg', '.opus', '.flac'))
VIDEO_SUFFIXES = frozenset(('.mp4', '.mov', '.webm', '.mkv', '.avi', '.mpeg', '.mpg', '.m4v', '.flv', '.wmv', '.m2ts'))
REMOTE_FIELDS = ("source", "environment", "host", "platform", "serverPath", "display")


def result_media(name, result):
    details = (result or {}).get("details")
    payload = details.get("umekoChatbox") if isinstance(details, dict) else None
    if not isinstance(payload, dict): return []
    if name not in ("submit_to_chatbox", "image_gen", "voice_gen", "video_gen") or (result or {}).get("isError") or payload.get("version") != 1:
        return []
    items = payload.get("items")
    return items[:12] if isinstance(items, list) else []


def _byte_count(value):
    # JSON exponents can decode as infinity. Only expose integral file sizes to Qt.
    return type(value) in (int, float) and 0 <= value < 2**63 and int(value) == value


def media_view(items):
    out = []
    for item in items[:12]:
        if not isinstance(item, dict): continue
        path, kind = item.get("path"), item.get("kind")
        if isinstance(path, str): kind = document_kind(path, kind) or kind
        if isinstance(path, str) and kind in ('file', 'audio', 'video'):
            suffix = Path(path).suffix.lower()
            if suffix in AUDIO_SUFFIXES:
                kind = 'audio'
            elif suffix in VIDEO_SUFFIXES:
                # Older submit_to_chatbox and video_gen entries stored videos as files.
                kind = 'video'
            elif kind == 'video':
                kind = 'file'
        if kind=='web' and isinstance(path,str):
            url=QUrl(path,QUrl.StrictMode)
            if url.isValid() and url.scheme() in ('http','https') and url.host() and not url.userInfo():
                out.append({'path':url.toString(),'url':url.toString(),'kind':'web','name':url.host(),'title':clip_text(str(item.get('title') or url.host()), 160),'caption':clip_text(str(item.get('caption') or ''), 1000)})
            continue
        if not isinstance(path, str) or not Path(path).is_absolute() or any(c in path for c in "\0\r\n") or kind not in ("image", "audio", "video", "file", "folder", "markdown", "code", "text"):
            continue
        title, caption = item.get("title"), item.get("caption")
        try:
            # The tool result's `modified` is fixed when the card is created; key the cache on
            # the file as it is now so a replaced image does not keep its old size and bytes.
            info = Path(path).stat()
            stamp = (info.st_mtime_ns, info.st_size)
        except OSError:
            stamp = None
        row = dict(_media_item(path, kind, clip_text(str(title or Path(path).name), 160), clip_text(str(caption or ""), 1000), str(item.get("modified", "")), stamp))
        if item.get("source") == "remote" and isinstance(item.get("serverPath"), str) and item["serverPath"]:
            # A copy of a server file: keep where it really lives so menus and
            # previews use the server path, never the cache path.
            row.update({key: str(item.get(key) or "") for key in REMOTE_FIELDS})
            if not row["display"]:
                row["display"] = (row["host"] or row["environment"]) + ":" + row["serverPath"]
            if item.get("previewNote") and not row["previewNote"]:
                row["previewNote"] = clip_text(str(item["previewNote"]), 300)
            # serverBytes: size of the server file; set when the runtime holds a whole copy here.
            if _byte_count(item.get("serverBytes")):
                row["serverBytes"] = int(item["serverBytes"])
            known = item.get("serverBytes", item.get("bytes"))
            if _byte_count(known) and not row["bytes"]:
                row["bytes"] = int(known)
        out.append(row)
    return out


@lru_cache(maxsize=256)
def _media_item(path, kind, title, caption, modified, stamp=None):
    file = Path(path)
    try:
        exists, size = file.exists(), file.stat().st_size
    except OSError:
        exists, size = False, 0
    row = {"path": path, "name": file.name, "title": title, "caption": caption, "kind": kind,
           "bytes": size, "url": QUrl.fromLocalFile(path).toString(QUrl.FullyEncoded), "preview": False, "previewNote": ""}
    if kind == "video":
        # Never probe or decode video while scrolling through the transcript.
        row["preview"] = exists and size > 0 and file.is_file()
    elif kind == "image":
        reader = QImageReader(path)
        dimensions = reader.size()
        if reader.transformation() & QImageIOHandler.Transformation.TransformationRotate90:
            # Layout uses the upright size. Qt scales the stored pixels before autoTransform.
            dimensions.transpose()
            row["transposed"] = True
        row.update(pixelWidth=dimensions.width(), pixelHeight=dimensions.height())
        image_format = bytes(reader.format()).decode('ascii', errors='ignore')
        row['mime'] = 'image/' + ('jpeg' if image_format == 'jpg' else image_format)
        row["preview"] = exists and 0 < size <= 20 * 1024 * 1024 and dimensions.width() > 0 and dimensions.height() > 0 and dimensions.width() * dimensions.height() <= 16_000_000
        if row["preview"] and reader.supportsAnimation():
            row["animated"] = True
        row["previewNote"] = "" if row["preview"] else "图片过大或暂不可预览，可打开原文件查看"
    return row
