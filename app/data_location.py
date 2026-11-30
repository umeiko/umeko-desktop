"""Resolve and move the desktop profile independently of the program directory."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import time
import uuid

from .platform_support import data_directory, refresh_verified_task_file_versions, rewrite_profile_paths


LOCATION_FILE = 'data-location.json'
IDENTITY_FILE = '.umeko-profile.json'
TRANSIENT = {'desktop-instance.lock', 'tasks.lock'}
METADATA = {LOCATION_FILE, IDENTITY_FILE}
CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True)
class DataLocation:
    anchor: Path
    directory: Path
    unavailable: str | None = None


def data_anchor():
    return Path(os.environ.get('UMEKO_DATA_DIR') or data_directory()).expanduser().resolve()


def read_marker(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('Invalid data directory marker')
    with path.open(encoding='utf-8') as stream:
        value = json.loads(stream.read(32768))
    if not isinstance(value, dict) or value.get('version') != 1:
        raise ValueError('Unsupported data directory marker')
    token = value.get('id')
    if not isinstance(token, str) or not re.fullmatch(r'[0-9a-f]{32}', token):
        raise ValueError('Invalid data directory identity')
    return value


def write_marker(path, value):
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump({'version': 1, **value}, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def profile_settings(directory):
    file = directory / 'settings.json'
    if file.is_symlink() or not file.is_file():
        raise ValueError('The data directory has no Umeko settings file')
    settings = json.loads(file.read_text(encoding='utf-8'))
    if (not isinstance(settings, dict)
            or any(not isinstance(settings.get(key, {}), dict) for key in ('server', 'agent'))
            or any(not isinstance(settings.get(key, []), list)
                   or any(not isinstance(row, dict) for row in settings.get(key, []))
                   for key in ('providers', 'projects'))):
        raise ValueError('Invalid Umeko settings file')
    return settings


def resolve_data_location(anchor=None):
    anchor = Path(anchor if anchor is not None else data_anchor()).expanduser().resolve()
    pointer = anchor / LOCATION_FILE
    if not pointer.exists() and not pointer.is_symlink():
        return DataLocation(anchor, anchor)
    selected = ''
    try:
        location = read_marker(pointer)
        selected = location.get('directory', '')
        target = Path(selected)
        if (not target.is_absolute() or target.resolve(strict=True) != target or target == anchor
                or not os.access(target, os.W_OK)):
            raise ValueError('Invalid Umeko data directory')
        if read_marker(target / IDENTITY_FILE)['id'] != location['id']:
            raise ValueError('Data directory identity does not match')
        profile_settings(target)
        return DataLocation(anchor, target)
    except (OSError, ValueError, TypeError, RuntimeError):
        return DataLocation(anchor, anchor, selected if isinstance(selected, str) else '')


def migration_lock_path(anchor):
    return anchor.parent / ('.' + anchor.name + '.data-migration.lock')


def validate_destination(source, target, anchor, install_root, *, create_missing=False):
    if (source == target or target.is_relative_to(source) or source.is_relative_to(target)
            or target.is_relative_to(install_root)
            or target != anchor and (anchor.is_relative_to(target) or target.is_relative_to(anchor))):
        raise ValueError('请选择一个独立空目录，不能使用当前目录、其父子目录或安装目录。')
    if target.is_mount() or target.exists() and not target.is_dir():
        raise ValueError('请选择有效的目录，移动磁盘请使用其下的子目录。')
    if not target.is_dir():
        if not create_missing:
            raise ValueError('目标目录不存在。请确认创建目录后重试。')
        ancestor = next((parent for parent in target.parents if parent.exists()), None)
        if ancestor is None or not ancestor.is_dir():
            raise ValueError('无法创建目标目录，请检查上级路径。')
    if target.exists():
        allowed = {LOCATION_FILE} if target == anchor else set()
        if any(child.name not in allowed for child in target.iterdir()):
            raise ValueError('目标目录不是空的。请选择空目录，现有文件不会被覆盖。')


def raise_scan_error(error):
    raise error


def file_identity(info):
    return (info.st_mode, info.st_size, info.st_mtime_ns, info.st_ino)


def snapshot(root):
    """Remember source entries so an outside edit cannot be discarded after copying."""
    entries = {}
    for directory, dirs, files in os.walk(root, followlinks=False, onerror=raise_scan_error):
        folder = Path(directory)
        if folder == root:
            dirs[:] = [name for name in dirs if name not in METADATA | TRANSIENT]
            files = [name for name in files if name not in METADATA | TRANSIENT]
        for name in dirs + files:
            path = folder / name
            if getattr(path, 'is_junction', lambda: False)():
                raise ValueError(f'无法迁移目录联接：{path}')
            info = path.lstat()
            if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)):
                raise ValueError(f'无法迁移特殊文件：{path}')
            entries[path.relative_to(root)] = file_identity(info)
    return entries


def copy_profile(source, target, stage, entries, publish):
    total = sum(size for mode, size, *_ in entries.values() if stat.S_ISREG(mode))
    copied = 0
    next_update = 0.0
    directories = []
    for relative, identity in entries.items():
        mode = identity[0]
        old, new = source / relative, stage / relative
        if stat.S_ISDIR(mode):
            new.mkdir()
            directories.append((old, new))
        elif stat.S_ISLNK(mode):
            link = Path(os.readlink(old))
            absolute = Path(os.path.abspath(old.parent / link))
            if absolute.is_relative_to(source):
                moved = target / absolute.relative_to(source)
                link = moved if link.is_absolute() else Path(os.path.relpath(moved, (target / relative).parent))
            elif not link.is_absolute():
                link = absolute
            new.symlink_to(link, target_is_directory=old.is_dir())
        else:
            digest = hashlib.sha256()
            with old.open('rb') as reader, new.open('xb') as writer:
                opened = os.fstat(reader.fileno())
                # Windows only adds executable permission bits to path-based stat.
                if not stat.S_ISREG(opened.st_mode) or file_identity(opened)[1:] != identity[1:]:
                    raise OSError(f'迁移期间文件发生变化：{relative}')
                for chunk in iter(lambda: reader.read(CHUNK_SIZE), b''):
                    writer.write(chunk)
                    digest.update(chunk)
                    copied += len(chunk)
                    if time.monotonic() >= next_update:
                        publish('copying', min(.9, .9 * copied / max(1, total)))
                        next_update = time.monotonic() + .1
                writer.flush()
                os.fsync(writer.fileno())
            with new.open('rb') as reader:
                if hashlib.file_digest(reader, 'sha256').digest() != digest.digest():
                    raise OSError(f'数据校验失败：{relative}')
            shutil.copystat(old, new)
    return directories


def remove_verified_entries(source, entries):
    complete = True
    for relative, identity in reversed(entries.items()):
        path = source / relative
        try:
            old_mode, _, _, old_inode = identity
            current = path.lstat()
            if path.parent.resolve() != path.parent:
                complete = False
            elif stat.S_ISDIR(old_mode):
                if current.st_mode == old_mode and current.st_ino == old_inode:
                    path.rmdir()
                else:
                    complete = False
            elif file_identity(current) == identity:
                path.unlink()
            else:
                complete = False
        except OSError:
            complete = False
    return complete


def activate_default(stage, anchor):
    """Keep the old redirect until all restored files have reached the default directory."""
    moved = []
    try:
        for entry in stage.iterdir():
            destination = anchor / entry.name
            if destination.exists() or destination.is_symlink():
                raise FileExistsError(destination)
            entry.rename(destination)
            moved.append(destination)
        (anchor / LOCATION_FILE).unlink(missing_ok=True)
    except BaseException:
        for destination in reversed(moved):
            destination.rename(stage / destination.name)
        raise


def move_data(location, target, install_root, publish, *, create_missing=False):
    """Stage, verify and activate; the source remains authoritative until activation."""
    source, anchor = location.directory, location.anchor
    target = target.resolve()
    validate_destination(source, target, anchor, install_root, create_missing=create_missing)
    profile_settings(source)
    publish('scanning', -1)
    entries = snapshot(source)
    if create_missing:
        target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.umeko-migration-', dir=target.parent) as temporary:
        stage = Path(temporary) / 'profile'
        stage.mkdir(mode=0o700)
        directories = copy_profile(source, target, stage, entries, publish)
        publish('verifying', .92)
        verified_task_files = rewrite_profile_paths(source, target, stage, full=True)
        profile_settings(stage)
        for old, new in reversed(directories):
            shutil.copystat(old, new)
        if snapshot(source) != entries:
            raise OSError('迁移期间数据发生了变化。原数据仍在，请关闭使用该目录的程序后重试。')
        validate_destination(source, target, anchor, install_root, create_missing=create_missing)
        publish('activating', .98)
        if target == anchor:
            activate_default(stage, anchor)
        else:
            token = uuid.uuid4().hex
            write_marker(stage / IDENTITY_FILE, {'id': token})
            if target.exists():
                target.rmdir()
            stage.rename(target)
            try:
                write_marker(anchor / LOCATION_FILE, {'id': token, 'directory': str(target)})
            except OSError:
                # The old pointer is untouched. Recover the destination for a retry.
                target.rename(stage)
                target.mkdir(exist_ok=True)
                raise
        refresh_verified_task_file_versions(target / 'tasks.sqlite3', verified_task_files)

    # Only remove entries in the verified source snapshot. Keep the default
    # directory and its redirect, even when the desktop binary is uninstalled.
    try:
        if resolve_data_location(anchor).directory != target:
            return False
        profile_settings(target)
        if snapshot(source) != entries:
            return False
        if not remove_verified_entries(source, entries):
            return False
        (source / IDENTITY_FILE).unlink(missing_ok=True)
    except (OSError, ValueError):
        return False
    return True
