"""Local copies of server files: atomic installs, locked copies, size cap.

Remote previews and whole-file copies live under
``<data dir>/cache/remote-previews`` (copies for system programs in its
``open`` folder). Several requests may write the same copy at once, and a
system program may hold an older copy open, so:

* every write goes to its own uniquely named ``.part`` file and is moved into
  place with ``os.replace``;
* when Windows refuses the move because a program holds the old copy (a
  ``PermissionError``), the old copy is left as it was (read-only stays
  read-only) and the new one is installed next to it as ``name (2).ext``,
  ``name (3).ext`` ... the way browsers number a download whose name is taken;
* the folder is kept under :data:`CACHE_LIMIT_BYTES` by deleting the least
  recently used copies first (Firefox's disk cache evicts the same way), never
  a copy a viewer holds now (:func:`mark_in_use` until :func:`release`), one
  used or written in the last :data:`RECENT_SECONDS`, or one Windows reports as
  open. Cleanup and installs take the same lock, so a cleanup never deletes or
  changes the mode of a copy while it is being replaced.
"""
from __future__ import annotations

import os
import stat
import threading
import time
import uuid
from pathlib import Path

# Firefox's disk cache capacity default: browser.cache.disk.capacity = 256000
# (KiB), modules/libpref/init/StaticPrefList.yaml.
CACHE_LIMIT_BYTES = 256000 * 1024
# Files changed this recently may still be written by another request (Python
# or the runtime's chunked download) and are never removed by the cleanup.
RECENT_SECONDS = 10 * 60
MAX_NUMBERED = 99

_lock = threading.Lock()
# Viewers holding a copy now: key -> number of holders. Released on close.
_in_use: dict[str, int] = {}
# Last time a copy was handed out in this run (key -> time.time()); the cleanup
# orders by the later of this and the file's mtime (least recently used first).
_last_used: dict[str, float] = {}
# Installs and the cleanup run one at a time: on Windows a replace over a copy
# another thread has just made read-only fails, which would look like a locked
# copy, and a cleanup must not delete a copy in the middle of a replace.
_install_lock = threading.Lock()


def _key(path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def mark_in_use(path) -> None:
    """A viewer shows ``path`` now: the cleanup keeps it until :func:`release`."""
    key = _key(path)
    with _lock:
        _in_use[key] = _in_use.get(key, 0) + 1
        _last_used[key] = time.time()


def release(path) -> None:
    """The viewer closed ``path`` (or shows another file): the copy may be cleaned up again."""
    key = _key(path)
    with _lock:
        count = _in_use.get(key, 0) - 1
        if count > 0:
            _in_use[key] = count
        else:
            _in_use.pop(key, None)
        _last_used[key] = time.time()


def touch(path) -> None:
    """``path`` was used now (handed out again): it moves to the end of the cleanup order."""
    with _lock:
        _last_used[_key(path)] = time.time()


def in_use(path) -> bool:
    with _lock:
        return _key(path) in _in_use


def _last_use(path, mtime: float) -> float:
    with _lock:
        return max(mtime, _last_used.get(_key(path), 0.0))


def temp_path(target: Path) -> Path:
    """A ``.part`` name next to ``target`` that no other writer uses."""
    return target.with_name(f'.{target.name}.{uuid.uuid4().hex}.part')


def numbered(target: Path, number: int) -> Path:
    """``name (2).ext`` for ``name.ext``."""
    return target.with_name(f'{target.stem} ({number}){target.suffix}')


def _read_only(path: Path) -> bool:
    try:
        return not (os.stat(path).st_mode & stat.S_IWRITE)
    except OSError:
        return False


def _try_replace(temp: Path, dest: Path) -> bool:
    was_read_only = _read_only(dest)
    if was_read_only:
        os.chmod(dest, stat.S_IWRITE | stat.S_IREAD)
    try:
        os.replace(temp, dest)
        return True
    except PermissionError:
        # A program holds the old copy: leave it exactly as it was.
        if was_read_only and dest.exists():
            os.chmod(dest, stat.S_IREAD)
        return False


def install(temp: Path, target: Path, *, read_only: bool = False) -> Path:
    """Move the finished ``temp`` file into place; returns the path actually used."""
    try:
        with _install_lock:
            for number in range(1, MAX_NUMBERED + 1):
                dest = target if number == 1 else numbered(target, number)
                if _try_replace(temp, dest):
                    if read_only:
                        os.chmod(dest, stat.S_IREAD)
                    return dest
        raise PermissionError(f'Every copy of {target.name} is in use')
    finally:
        if temp.exists():
            temp.unlink()


def write_bytes(target: Path, raw: bytes, *, read_only: bool = False) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = temp_path(target)
    try:
        temp.write_bytes(raw)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    return install(temp, target, read_only=read_only)


def trim(root: Path, limit: int | None = None, *, now: float | None = None) -> list[Path]:
    """Delete the least recently used copies under ``root`` until it holds at most ``limit`` bytes.

    ``limit`` defaults to :data:`CACHE_LIMIT_BYTES`. Holds the install lock, so
    it never runs while :func:`install` replaces a copy.
    """
    with _install_lock:
        return _trim(root, CACHE_LIMIT_BYTES if limit is None else limit, time.time() if now is None else now)


def _trim(root: Path, limit: int, now: float) -> list[Path]:
    files = []
    total = 0
    try:
        walker = list(Path(root).rglob('*'))
    except OSError:
        return []
    for path in walker:
        try:
            info = path.stat()
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        total += info.st_size
        files.append((_last_use(path, info.st_mtime), info.st_size, path))
    removed = []
    if total <= limit:
        return removed
    for used, size, path in sorted(files, key=lambda row: row[0]):
        if total <= limit:
            break
        if now - used < RECENT_SECONDS or in_use(path):
            continue
        was_read_only = _read_only(path)
        try:
            if was_read_only:
                os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            path.unlink()
        except OSError:
            # Windows refuses to delete a file a program holds open.
            if was_read_only and path.exists():
                try:
                    os.chmod(path, stat.S_IREAD)
                except OSError:
                    pass
            continue
        total -= size
        removed.append(path)
        with _lock:
            _last_used.pop(_key(path), None)
        parent = path.parent
        while parent != Path(root):
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent
    return removed
