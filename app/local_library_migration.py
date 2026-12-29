"""Move the managed capabilities library independently of the desktop profile."""
from contextlib import suppress
from pathlib import Path
import shutil
import stat

from . import data_location


KINDS = ('engines', 'weights')


def _require_empty_folder(folder):
    if folder.is_symlink() or folder.resolve() != folder or (folder.exists() and any(folder.iterdir())):
        raise ValueError('目标目录已有引擎或权重，请选择空文件夹')


def _copy_plan(source, entries):
    files = {}
    links = {}
    total = 0
    for path, (mode, size, _, inode) in entries.items():
        if stat.S_ISLNK(mode):
            raise ValueError('资产目录中存在符号链接，请检查后重试')
        if stat.S_ISREG(mode):
            identity = ((source / path).lstat().st_dev, inode)
            if inode and identity in files:
                links[path] = files[identity]
            else:
                files[identity] = path
                total += size
    return total, links


def validate_library_target(source, target):
    if source.is_relative_to(target) or target.is_relative_to(source):
        raise ValueError('请选择与当前资产目录互相独立的文件夹')
    for kind in KINDS:
        _require_empty_folder(target / kind)


def move_library(source, target, catalog, request, activate, publish):
    validate_library_target(source, target)
    allowed = {kind: {row['id'] for row in catalog['assets'] if row['kind'] == kind} for kind in KINDS}
    allowed['weights'].add('.tts-runtime')

    def include(folder, name):
        if not folder.parts:
            return name in KINDS
        return len(folder.parts) > 1 or name in allowed[folder.name]

    entries = data_location.snapshot(source, include=include) if source.exists() else {}
    total, links = _copy_plan(source, entries)
    target.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(target).free < total:
        raise ValueError('目标磁盘空间不足，请选择其他位置')

    with data_location._staging_directory(target) as stage:
        data_location.copy_profile(source, target, stage, entries, publish, links=links)
        publish('verifying', .92)
        if (data_location.snapshot(source, include=include) if source.exists() else {}) != entries:
            raise ValueError('迁移期间资产发生变化，请重试')
        moved = {}
        try:
            for kind in KINDS:
                _require_empty_folder(target / kind)
                (target / kind).mkdir(exist_ok=True)
                if (stage / kind).is_dir():
                    moved[kind] = data_location._move_entries(stage / kind, target / kind)
            current = request(target, 'initialize')
            previous = {row['id'] for row in catalog['assets'] if row['state'] == 'installed'}
            installed = {row['id'] for row in current['assets'] if row['state'] == 'installed'}
            if not previous.issubset(installed) or current['platform'] != catalog['platform']:
                raise ValueError('新目录中的资产未通过检查，请重试')
            publish('activating', .96)
            activate(current, target)
        except BaseException:
            for kind, paths in moved.items():
                data_location._rollback_entries(paths, stage / kind)
            raise
    for kind in KINDS:
        entries.pop(Path(kind), None)
    return {'selectedRoot': str(target), 'snapshot': current, 'cleanup': (source, entries)}


def clean_source(source, entries):
    complete = data_location.remove_verified_entries(source, entries, retries=10)
    for kind in KINDS:
        with suppress(OSError):
            (source / kind).rmdir()
    return complete
