"""Validate a theme bundle and stage its image without extracting archive paths."""

import json
from pathlib import Path, PurePosixPath
import shutil
import stat
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

from .chat_wallpaper import DEFAULTS, MAX_IMAGE_BYTES, _prepare_image, validate_options
from .themes import normalize_theme

MAX_JSON_BYTES = 64 * 1024
IMAGE_SUFFIXES = {'.png', '.jpg', '.jpeg', '.webp'}


def _members(archive):
    entries = archive.infolist()
    if not 2 <= len(entries) <= 4:
        raise ValueError('主题 ZIP 应包含一个配色 JSON 和一张背景图')
    members = {}
    for item in entries:
        name = item.filename.casefold()
        kind = stat.S_IFMT(item.external_attr >> 16)
        if (name in members or not name or name in ('.', '..') or item.is_dir() or kind not in (0, stat.S_IFREG)
                or any(char in item.filename for char in ('/', '\\', ':')) or item.flag_bits & 1):
            raise ValueError('主题 ZIP 仅支持根目录中的普通文件，文件名不能重复')
        members[name] = item
    return members


def _json(archive, item):
    if item.file_size > MAX_JSON_BYTES:
        raise ValueError('主题 ZIP 中的 JSON 不能超过 64 KiB')
    return json.loads(archive.read(item).decode('utf-8-sig'))


def prepare_theme_package(source, staging_root):
    if source.stat().st_size >= MAX_IMAGE_BYTES + 4 * MAX_JSON_BYTES:
        raise ValueError('主题 ZIP 超出大小限制')
    try:
        with ZipFile(source) as archive:
            members = _members(archive)
            options_file = members.pop('wallpaper.json', None)
            guides = [name for name in ('readme.txt', 'readme.md') if name in members]
            for name in guides:
                members.pop(name)
            theme_names = [name for name in members if name.endswith('.json')]
            image_names = [name for name in members if PurePosixPath(name).suffix in IMAGE_SUFFIXES]
            if len(theme_names) != 1 or len(image_names) != 1 or len(members) != 2:
                raise ValueError('主题 ZIP 应包含一个配色 JSON 和一张 PNG、JPG 或 WebP 背景图')
            theme = normalize_theme(_json(archive, members[theme_names[0]]))
            config = _json(archive, options_file) if options_file else {}
            if not isinstance(config, dict):
                raise ValueError('wallpaper.json 须为背景设置对象')
            validate_options(config)
            image_file = members[image_names[0]]
            if image_file.file_size >= MAX_IMAGE_BYTES:
                raise ValueError('主题 ZIP 中的背景图须小于 64 MiB')
            staging_root.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix='.theme-', dir=staging_root) as folder:
                source_image = Path(folder) / ('wallpaper' + PurePosixPath(image_names[0]).suffix)
                with archive.open(image_file) as member, source_image.open('wb') as target:
                    shutil.copyfileobj(member, target)
                stage, asset, _ = _prepare_image(source_image, staging_root)
            return (stage, asset, image_file.filename), {**DEFAULTS, **config}, theme
    except (BadZipFile, NotImplementedError) as error:
        raise ValueError('无法读取主题 ZIP，请检查压缩包和压缩格式') from error
