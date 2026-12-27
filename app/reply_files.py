"""Parse reply file references and validate them in the scanner and again on click."""
from pathlib import Path, PureWindowsPath
import re
import stat
from urllib.parse import unquote


_LOCATION = re.compile(r"(?::\d+(?::\d+|-\d+)?|#L\d+(?:-L?\d+)?)$")
_DRIVE = re.compile(r"^[a-zA-Z]:/")
_SPECIAL = {"makefile", "dockerfile", "cmakelists.txt", "readme", "license", ".gitignore", ".env"}
_TOKEN = re.compile(r"""[^\s<>"'`，。；！？、：【】《》（）,;]+""")
_ABSOLUTE = re.compile(
    r"""(?:file:///(?:[a-z]:/)?|[a-z]:[\\/]|/(?![\\/]))"""
    r"""(?:[\w@+.-]+(?: +[\w@+.-]+)*[\\/])+""" + _TOKEN.pattern, re.I)


def file_path(raw, *, explicit=False):
    """Return a local path without a source location, or None for non-file text."""
    if not raw or len(raw) > 4096 or raw != raw.strip() or "\ufffd" in raw:
        return None
    uri = raw.lower().startswith("file:///")
    value = raw
    if uri:
        value = unquote(raw[7:])
        if not value.startswith("/") or value.startswith(("//", "/\\")):
            return None
        if _DRIVE.match(value[1:]):
            value = value[1:]
    if value.startswith(("\\", "#")):
        return None
    value = value.replace("\\", "/")
    path = _LOCATION.sub("", value)
    drive = _DRIVE.match(path)
    tail = path[3:] if drive else path
    if (not tail or tail.startswith("//") or (drive and tail.startswith("/"))
            or re.search(r'[:*?"<>|\x00-\x1f]', tail)
            or path.lower().startswith(("www.", "~/"))
            or (not drive and not uri and re.match(r"[\w-]+(?:\.[\w-]+)+/", path))):
        return None
    if not (drive or uri or explicit or "/" in path or path != value):
        return None
    name = tail.rsplit("/", 1)[-1]
    if "/" not in path and name.lower().endswith((".com", ".net", ".org", ".edu", ".gov", ".io")):
        return None
    if explicit and name.lower() in _SPECIAL and not uri:
        return path
    if not re.search(r"[^/.]\.(?![0-9]+$)[a-zA-Z0-9]{1,10}$", name):
        return None
    return path


def inline_file(text):
    """Accept code filenames as well as qualified paths, including localized names."""
    if not file_path(text, explicit=True):
        return False
    if "/" in text or "\\" in text:
        return True
    from . import native_core
    native = native_core.is_code_path(text)
    if native is not None:
        return native or bool(_LOCATION.search(text))
    return len(text) <= 260 and bool(re.fullmatch(r"[\w@+.-]+", _LOCATION.sub("", text), re.ASCII))


def file_spans(text):
    """Scan whole tokens so UNC paths, URLs and domains never yield inner links."""
    from .conversation_links import _trim
    offset = 0
    while match := _TOKEN.search(text, offset):
        start, end = _trim(text, *match.span())
        offset = match.end()
        if "." not in match[0] and not re.match(r"(?:[a-z]:[\\/]|file:///|/)", text[start:end], re.I):
            continue
        if file_path(text[start:end]):
            yield start, end
            continue
        absolute = _ABSOLUTE.match(text, start, start + 4096)
        if absolute and end < absolute.end() and not (absolute.end() == start + 4096 < len(text)):
            start, end = _trim(text, start, absolute.end())
            if file_path(text[start:end]):
                yield start, end
                offset = max(offset, end)


def local_stat(path):
    try:
        return path.lstat()
    except (OSError, ValueError):
        return None


def workspace_file(workspace, raw, *, lookup=local_stat):
    """Reject non-local roots, traversal and redirection before accessing a file."""
    value = file_path(raw, explicit=True)
    if not value or not workspace or str(workspace).replace("\\", "/").startswith("//"):
        return None
    root = Path(workspace)
    path = Path(value)
    if not root.is_absolute() or (not path.is_absolute() and (path.anchor or _DRIVE.match(value))):
        return None
    candidate = root / path
    if not candidate.is_relative_to(root):
        return None
    parts = candidate.relative_to(root).parts
    if not parts or any(p == ".." or p.endswith((" ", ".")) or PureWindowsPath(p).is_reserved()
                        for p in parts):
        return None
    current = root
    for part in ("", *parts):
        current /= part
        info = lookup(current)
        if (info is None or stat.S_ISLNK(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            return None
    if not stat.S_ISREG(info.st_mode):
        return None
    return current
