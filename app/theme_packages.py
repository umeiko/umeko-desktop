"""Validate pure-data theme bundles and export shareable JSON/ZIP skin packages."""
from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImageReader

from .chat_wallpaper import DEFAULTS, MAX_IMAGE_BYTES, _prepare_image, validate_options
from .themes import MAX_JSON_BYTES, PREVIEW_SUFFIXES, normalize_theme

IMAGE_SUFFIXES = set(PREVIEW_SUFFIXES)
MAX_PREVIEW_BYTES = 4 * 1024 * 1024
MAX_PREVIEW_DIMENSION = 2048
MAX_ZIP_MEMBERS = 6
MAX_ZIP_BYTES = MAX_IMAGE_BYTES + MAX_PREVIEW_BYTES + 4 * MAX_JSON_BYTES
FORBIDDEN_SUFFIXES = frozenset({
    '.qml', '.js', '.mjs', '.cjs', '.ts', '.py', '.pyc', '.pyw',
    '.sh', '.bash', '.zsh', '.bat', '.cmd', '.ps1', '.vbs',
    '.exe', '.dll', '.so', '.dylib', '.msi', '.app', '.dmg',
    '.html', '.htm', '.svg', '.xml',
})


def _is_link(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, 'is_junction', None)
        if is_junction is not None and is_junction():
            return True
        if os.name == 'nt':
            tag = getattr(os.lstat(path), 'st_reparse_tag', None)
            return tag in (stat.IO_REPARSE_TAG_SYMLINK, stat.IO_REPARSE_TAG_MOUNT_POINT)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return False


def _members(archive: ZipFile):
    entries = archive.infolist()
    if not 1 <= len(entries) <= MAX_ZIP_MEMBERS:
        raise ValueError('主题 ZIP 应包含 1–6 个纯数据文件（配色 JSON 及可选预览图/背景图）')
    members = {}
    total_uncompressed = 0
    for item in entries:
        raw_name = item.filename
        name = raw_name.casefold()
        kind = stat.S_IFMT(item.external_attr >> 16)
        if (name in members or not name or name in ('.', '..') or item.is_dir()
                or kind not in (0, stat.S_IFREG)
                or any(char in raw_name for char in ('/', '\\', ':', '\x00'))
                or not raw_name.isprintable()
                or item.flag_bits & 1):
            raise ValueError('主题 ZIP 仅支持根目录中的普通纯数据文件，文件名不能重复或包含路径')
        suffix = PurePosixPath(name).suffix
        if suffix in FORBIDDEN_SUFFIXES:
            raise ValueError(f'主题 ZIP 禁止包含脚本或可执行文件（{raw_name}）')
        if not (suffix == '.json' or suffix in IMAGE_SUFFIXES or name in ('readme.txt', 'readme.md')):
            raise ValueError(f'主题 ZIP 包含不支持的文件类型（{raw_name}）')
        if item.file_size < 0:
            raise ValueError('主题 ZIP 文件大小无效')
        total_uncompressed += item.file_size
        if total_uncompressed > MAX_ZIP_BYTES:
            raise ValueError('主题 ZIP 解压后总大小超出安全上限')
        members[name] = item
    return members


def _read_bounded(archive: ZipFile, item, limit: int) -> bytes:
    if item.file_size > limit:
        raise ValueError('主题 ZIP 成员超出大小限制')
    chunks = []
    size = 0
    with archive.open(item) as stream:
        while True:
            block = stream.read(65536)
            if not block:
                break
            size += len(block)
            if size > limit:
                raise ValueError('主题 ZIP 成员超出大小限制')
            chunks.append(block)
    return b''.join(chunks)


def _json(archive: ZipFile, item):
    raw = _read_bounded(archive, item, MAX_JSON_BYTES)
    return json.loads(raw.decode('utf-8-sig'))


def _prepare_preview_image(source: Path, staging_root: Path):
    if not source.is_file() or _is_link(source):
        raise ValueError('无法读取主题预览图')
    if source.stat().st_size > MAX_PREVIEW_BYTES:
        raise ValueError('主题预览图不能超过 4 MiB')
    reader = QImageReader(str(source))
    try:
        reader.setDecideFormatFromContent(True)
        reader.setAutoTransform(True)
        size = reader.size()
        if bytes(reader.format()) not in (b'png', b'jpeg', b'webp') or size.isEmpty():
            raise ValueError('主题预览图须为有效的 PNG、JPG 或 WebP 图片')
        if size.width() > MAX_PREVIEW_DIMENSION or size.height() > MAX_PREVIEW_DIMENSION:
            raise ValueError('主题预览图分辨率不能超过 2048×2048')
        if max(size.width(), size.height()) > 960:
            reader.setScaledSize(size.scaled(QSize(960, 960), Qt.KeepAspectRatio))
        image = reader.read()
        if image.isNull():
            raise ValueError('主题预览图解码失败')
    finally:
        del reader

    staging_root.mkdir(parents=True, exist_ok=True)
    staging = TemporaryDirectory(prefix='.theme-preview-', dir=staging_root, ignore_cleanup_errors=True)
    suffix = 'png' if image.hasAlphaChannel() else 'jpg'
    target = Path(staging.name) / f'preview-{uuid4().hex}.{suffix}'
    if not image.save(str(target), quality=90 if suffix == 'jpg' else -1):
        staging.cleanup()
        raise ValueError('无法保存主题预览图')
    return staging, target, source.name


def _extract_member_bounded(archive: ZipFile, item, dest: Path, limit: int):
    if item.file_size > limit:
        raise ValueError('主题 ZIP 中的图片超出大小限制')
    written = 0
    with archive.open(item) as member, dest.open('wb') as target:
        while True:
            chunk = member.read(256 * 1024)
            if not chunk:
                break
            written += len(chunk)
            if written > limit:
                raise ValueError('主题 ZIP 中的图片超出大小限制')
            target.write(chunk)


def unpack_theme_package(source, staging_root):
    """Validate and stage a pure-data theme ZIP (JSON + optional preview + optional wallpaper)."""
    source = Path(source)
    staging_root = Path(staging_root)
    if _is_link(source) or not source.is_file():
        raise ValueError('主题 ZIP 文件不存在或为不安全链接')
    if source.stat().st_size > MAX_ZIP_BYTES:
        raise ValueError('主题 ZIP 超出大小限制')
    preview_staged = None
    wallpaper_staged = None
    try:
        with ZipFile(source) as archive:
            members = _members(archive)
            options_file = members.pop('wallpaper.json', None)
            for guide in ('readme.txt', 'readme.md'):
                members.pop(guide, None)
            theme_names = [name for name in members if name.endswith('.json')]
            image_names = [name for name in members if PurePosixPath(name).suffix in IMAGE_SUFFIXES]
            if len(theme_names) != 1 or len(theme_names) + len(image_names) != len(members):
                raise ValueError('主题 ZIP 应包含一个配色 JSON，以及可选的预览图或背景图')
            theme = normalize_theme(_json(archive, members[theme_names[0]]))

            preview_item = None
            declared_preview = theme.get('preview', '').casefold()
            if declared_preview:
                if declared_preview not in image_names:
                    raise ValueError('主题 ZIP 缺少声明的预览图文件')
                preview_item = members[declared_preview]
                image_names.remove(declared_preview)
            elif len(image_names) == 2:
                preview_candidates = [n for n in image_names if PurePosixPath(n).stem == 'preview']
                if len(preview_candidates) != 1:
                    raise ValueError('主题 ZIP 含两张图片时须通过 preview 字段或 preview.* 文件名区分预览图')
                preview_item = members[preview_candidates[0]]
                image_names.remove(preview_candidates[0])
            elif len(image_names) == 1 and options_file is None and PurePosixPath(image_names[0]).stem == 'preview':
                preview_item = members[image_names[0]]
                image_names.remove(image_names[0])

            if len(image_names) > 1:
                raise ValueError('主题 ZIP 最多包含一张背景图和一张预览图')
            wallpaper_item = members[image_names[0]] if image_names else None
            if options_file is not None and wallpaper_item is None:
                raise ValueError('包含 wallpaper.json 时须同时提供背景图')

            config = _json(archive, options_file) if options_file else {}
            if not isinstance(config, dict):
                raise ValueError('wallpaper.json 须为背景设置对象')
            if wallpaper_item is not None:
                validate_options(config)

            staging_root.mkdir(parents=True, exist_ok=True)
            if preview_item is not None:
                with TemporaryDirectory(prefix='.theme-pv-', dir=staging_root) as folder:
                    src_img = Path(folder) / ('preview' + PurePosixPath(preview_item.filename.casefold()).suffix)
                    _extract_member_bounded(archive, preview_item, src_img, MAX_PREVIEW_BYTES)
                    preview_staged = _prepare_preview_image(src_img, staging_root)

            if wallpaper_item is not None:
                if wallpaper_item.file_size >= MAX_IMAGE_BYTES:
                    raise ValueError('主题 ZIP 中的背景图须小于 64 MiB')
                with TemporaryDirectory(prefix='.theme-wp-', dir=staging_root) as folder:
                    src_img = Path(folder) / ('wallpaper' + PurePosixPath(wallpaper_item.filename.casefold()).suffix)
                    _extract_member_bounded(archive, wallpaper_item, src_img, MAX_IMAGE_BYTES - 1)
                    stage, asset, _ = _prepare_image(src_img, staging_root)
                    wallpaper_staged = (stage, asset, wallpaper_item.filename)

            return {
                'theme': theme,
                'wallpaper': wallpaper_staged,
                'wallpaper_config': ({**DEFAULTS, **config} if wallpaper_staged is not None else None),
                'preview': preview_staged,
            }
    except (BadZipFile, NotImplementedError) as error:
        if preview_staged is not None:
            preview_staged[0].cleanup()
        if wallpaper_staged is not None:
            wallpaper_staged[0].cleanup()
        raise ValueError('无法读取主题 ZIP，请检查压缩包和压缩格式') from error
    except BaseException:
        if preview_staged is not None:
            preview_staged[0].cleanup()
        if wallpaper_staged is not None:
            wallpaper_staged[0].cleanup()
        raise


def prepare_theme_package(source, staging_root):
    """Legacy wrapper returning ``(wallpaper_tuple, wallpaper_options, theme)`` for wallpaper ZIPs."""
    unpacked = unpack_theme_package(source, staging_root)
    if unpacked['wallpaper'] is None:
        if unpacked['preview'] is not None:
            unpacked['preview'][0].cleanup()
        raise ValueError('主题 ZIP 应包含一个配色 JSON 和一张 PNG、JPG 或 WebP 背景图')
    if unpacked['preview'] is not None:
        unpacked['preview'][0].cleanup()
    return unpacked['wallpaper'], unpacked['wallpaper_config'], unpacked['theme']


def _check_export_destination(dest: Path) -> None:
    raw = str(dest)
    if raw.startswith('\\\\') or dest.drive.startswith('\\\\'):
        raise ValueError('导出路径不支持网络 UNC 路径')
    if _is_link(dest):
        raise ValueError('导出路径不能是符号链接')
    # Reject symlinks/junctions on every existing ancestor BEFORE creating missing parents.
    for ancestor in (dest.parent, *dest.parent.parents):
        if _is_link(ancestor):
            raise ValueError('导出目录不能包含符号链接')


def export_theme_package(theme: dict, destination, *, preview_path: Path | None = None,
                         wallpaper_path: Path | None = None,
                         wallpaper_config: dict | None = None) -> Path:
    """Export a pure-data theme to ``.umeko-theme.json``/``.json`` or a shareable ``.zip`` package."""
    clean = normalize_theme(theme)
    dest = Path(destination)
    _check_export_destination(dest)
    suffix = dest.suffix.lower()
    if suffix not in ('.json', '.zip'):
        raise ValueError('导出文件格式仅支持 .umeko-theme.json、.json 或 .zip')
    dest.parent.mkdir(parents=True, exist_ok=True)
    if _is_link(dest.parent):
        raise ValueError('导出目录不能是符号链接')

    if suffix == '.json':
        exported = dict(clean)
        exported.pop('preview', None)
        payload = json.dumps(exported, ensure_ascii=False, indent=2) + '\n'
        raw = payload.encode('utf-8')
        if len(raw) > MAX_JSON_BYTES:
            raise ValueError('导出的主题 JSON 超出 64 KiB 限制')
        tmp = dest.parent / f'.export-{uuid4().hex}.tmp'
        try:
            tmp.write_bytes(raw)
            tmp.replace(dest)
        finally:
            tmp.unlink(missing_ok=True)
        return dest

    # ZIP package export (normalized pure-data files only, root-level, zero symlinks)
    exported = dict(clean)
    safe_preview: tuple[Path, str] | None = None
    if preview_path is not None:
        pv = Path(preview_path)
        if pv.is_file() and not _is_link(pv) and pv.suffix.lower() in IMAGE_SUFFIXES and pv.stat().st_size <= MAX_PREVIEW_BYTES:
            pv_name = 'preview' + pv.suffix.lower()
            exported['preview'] = pv_name
            safe_preview = (pv, pv_name)
    if safe_preview is None:
        exported.pop('preview', None)

    safe_wallpaper: tuple[Path, str] | None = None
    clean_wp_config: dict | None = None
    if wallpaper_path is not None:
        wp = Path(wallpaper_path)
        if wp.is_file() and not _is_link(wp) and wp.suffix.lower() in IMAGE_SUFFIXES and wp.stat().st_size < MAX_IMAGE_BYTES:
            wp_name = 'wallpaper' + wp.suffix.lower()
            safe_wallpaper = (wp, wp_name)
            if isinstance(wallpaper_config, dict):
                filtered = {k: v for k, v in wallpaper_config.items() if k in DEFAULTS}
                validate_options(filtered)
                if filtered:
                    clean_wp_config = filtered

    theme_json_bytes = (json.dumps(exported, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    if len(theme_json_bytes) > MAX_JSON_BYTES:
        raise ValueError('导出的主题 JSON 超出 64 KiB 限制')

    tmp = dest.parent / f'.export-{uuid4().hex}.zip.tmp'
    try:
        with ZipFile(tmp, 'w', compression=ZIP_DEFLATED) as archive:
            archive.writestr(f"{exported['id']}.umeko-theme.json", theme_json_bytes)
            if safe_preview is not None:
                archive.write(safe_preview[0], safe_preview[1])
            if safe_wallpaper is not None:
                archive.write(safe_wallpaper[0], safe_wallpaper[1])
                if clean_wp_config:
                    archive.writestr(
                        'wallpaper.json',
                        (json.dumps(clean_wp_config, ensure_ascii=False, indent=2) + '\n').encode('utf-8'),
                    )
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)
    return dest
