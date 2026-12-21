"""Data-only desktop pet packs (v1 frame animations & v2 Live2D/2.5D rigs).

Imports never execute user code or load user-supplied shaders/scripts.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import stat
import sys
import tempfile
import time
import uuid
import zipfile
from pathlib import Path

from PySide6.QtGui import QImageReader

from .git_install import _is_link_or_junction

STATES = ('idle', 'thinking', 'working', 'waiting', 'done', 'error')
BUILTIN_APPEARANCES = ('yanami', 'komari', 'tiara', 'whale-girl')
MAX_BYTES = 128 * 1024 * 1024
MAX_RIG_BYTES = 256 * 1024
LIVE_KEYS = ('rig', 'atlas', 'hit', 'faces')
# Layers omitted from auto-generated resting silhouette hit masks (floating FX & closed-only/alt mouths).
_HIT_MASK_SKIP = {
    'fx_sparkle', 'fx_music', 'fx_heart', 'fx_sweat', 'fx_question', 'fx_anger',
    'eye_shut_l', 'eye_shut_r', 'eye_happy_l', 'eye_happy_r',
    'eye_star_l', 'eye_star_r', 'eye_tear_l', 'eye_tear_r',
    'mouth_open', 'mouth_wide', 'mouth_oh', 'mouth_cat', 'mouth_tongue', 'mouth_pout',
    'blush_rosy', 'bangs_shadow',
}


def image_files(value):
    states = value.get('states') if isinstance(value.get('states'), dict) else {}
    return dict.fromkeys([*states.values(),
                          *([value['rareIdle']['image']] if 'rareIdle' in value else [])])


def live_files(value):
    live = value.get('live')
    if not isinstance(live, dict):
        return {}
    return dict.fromkeys(live[k] for k in LIVE_KEYS if isinstance(live.get(k), str) and live[k])


def relative(name):
    if not isinstance(name, str) or not name or '\\' in name or ':' in name or name.startswith('/'):
        raise ValueError('形象文件必须使用包内相对路径：' + str(name))
    parts = name.rstrip('/').split('/')
    if any(p in ('', '.', '..') or p.endswith(('.', ' ')) or re.fullmatch(r'(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', p, re.I) for p in parts):
        raise ValueError('形象路径包含不安全的目录段：' + name)
    return '/'.join(parts)


def _safe_pack_path(folder: Path, name: str) -> Path:
    path = folder / relative(name)
    if not path.resolve().is_relative_to(folder) or any(
        _is_link_or_junction(p) for p in (path, *path.parents)
        if p != folder and p.is_relative_to(folder)
    ):
        raise ValueError('形象不能使用链接或指向包外：' + name)
    return path


def _is_finite_number(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def inspect_image(path):
    if path.suffix.lower() not in ('.webp', '.gif', '.png') or not path.is_file() or path.stat().st_size > 32 * 1024 * 1024:
        raise ValueError('形象支持最多 32 MiB 的 WebP、GIF 或 PNG：' + path.name)
    reader = QImageReader(str(path))
    size = reader.size()
    count = max(1, reader.imageCount())
    if not reader.canRead() or not 1 <= size.width() <= 1024 or not 1 <= size.height() <= 1024 or count > 240 or size.width() * size.height() * count > 60_000_000:
        raise ValueError('无法读取形象，或动画超过 1024px / 240 帧 / 6000 万像素限制：' + path.name)
    duration = 0
    for _ in range(count):
        image = reader.read()
        if image.isNull():
            raise ValueError('形象包含无法解码的帧：' + path.name)
        duration += max(0, reader.nextImageDelay())
    if duration > 30000:
        raise ValueError('单段动画不能超过 30 秒：' + path.name)
    return {'animated': count > 1, 'width': size.width(), 'height': size.height(), 'frames': count}


def inspect_live_texture(path: Path, max_edge: int, label: str) -> dict:
    if path.suffix.lower() not in ('.png', '.webp') or not path.is_file() or path.stat().st_size > 32 * 1024 * 1024:
        raise ValueError(f'2.0 {label} 必须是最多 32 MiB 的 PNG 或 WebP：{path.name}')
    reader = QImageReader(str(path))
    size = reader.size()
    count = max(1, reader.imageCount())
    if not reader.canRead() or count != 1 or not 1 <= size.width() <= max_edge or not 1 <= size.height() <= max_edge:
        raise ValueError(f'无法读取 2.0 {label}，或尺寸超过 {max_edge}px / 非静态图：{path.name}')
    image = reader.read()
    if image.isNull():
        raise ValueError(f'2.0 {label} 无法解码：{path.name}')
    return {'width': size.width(), 'height': size.height()}


DESK_KEYS = {ord(c): c for c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'}
DESK_KEYS.update(zip(map(ord, " -=,./;'[]\\"), (
    'Space', 'Minus', 'Equal', 'Comma', 'Period', 'Slash', 'Semicolon',
    'Quote', 'LeftBracket', 'RightBracket', 'Backslash',
)))


def validate_desk(desk, ids):
    """Require two named rest layers and local overlay references only."""
    if not isinstance(desk, dict) or set(desk) != {'rest', 'pointer', 'keys'}:
        raise ValueError('Invalid desk manifest')

    def pair(value, rest=False, optional_left=False):
        if not isinstance(value, list) or len(value) != 2:
            raise ValueError('Invalid desk pair')
        for index, name in enumerate(value):
            if optional_left and index == 0 and name == '':
                continue
            if not isinstance(name, str) or name not in ids or name.startswith('desk_') == rest:
                raise ValueError('Invalid desk layer')
        if value[0] == value[1]:
            raise ValueError('Duplicate desk layer')

    pair(desk['rest'], rest=True)
    pair(desk['pointer'])
    keys = desk['keys']
    if not isinstance(keys, dict) or not keys or not keys.keys() <= set(DESK_KEYS.values()):
        raise ValueError('Invalid desk keys')
    for value in keys.values():
        pair(value, optional_left=True)
    return desk


def inspect_live_rig(path: Path, atlas_size: tuple[int, int]) -> dict:
    if path.suffix.lower() != '.json' or not path.is_file() or path.stat().st_size > MAX_RIG_BYTES:
        raise ValueError('2.0 rig.json 不存在或超过 256 KiB：' + path.name)
    try:
        rig = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f'无法解析 2.0 rig.json：{exc}') from exc
    if not isinstance(rig, dict) or rig.get('format') != 'umeko-live25d' or type(rig.get('version')) is not int or rig['version'] != 1:
        raise ValueError('2.0 rig.json 需要 format 为 umeko-live25d 且 version 为 1')
    canvas = rig.get('canvas')
    if (not isinstance(canvas, list) or len(canvas) != 2
            or any(type(v) is not int or not 256 <= v <= 2048 for v in canvas)):
        raise ValueError('2.0 rig.json 的 canvas 必须是 [w, h]（256–2048 整数）')
    atlas = rig.get('atlas')
    if (not isinstance(atlas, list) or len(atlas) != 2
            or any(type(v) is not int or not 1 <= v <= 4096 for v in atlas)):
        raise ValueError('2.0 rig.json 的 atlas 必须是 [w, h]（1–4096 整数）')
    if (atlas[0], atlas[1]) != atlas_size:
        raise ValueError(f'2.0 rig.json 的 atlas 尺寸 {atlas} 与 atlas.png 实际尺寸 {list(atlas_size)} 不一致')
    if 'contentTop' in rig and (not _is_finite_number(rig['contentTop']) or not 0 <= rig['contentTop'] <= 1):
        raise ValueError('2.0 rig.json 的 contentTop 必须在 0–1 之间')
    if 'useAtlasOpenMouth' in rig and type(rig['useAtlasOpenMouth']) is not bool:
        raise ValueError('2.0 rig.json 的 useAtlasOpenMouth 必须是布尔值')
    if 'pivots' in rig:
        pivots = rig['pivots']
        if not isinstance(pivots, dict) or pivots.keys() - {'head', 'ground', 'held', 'mouth', 'tearL', 'tearR'}:
            raise ValueError('2.0 rig.json 的 pivots 仅支持 head、ground、held、mouth、tearL、tearR')
        for pkey, pval in pivots.items():
            if not isinstance(pval, list) or len(pval) != 2 or not all(_is_finite_number(v) for v in pval):
                raise ValueError(f'2.0 rig.json 的 pivots.{pkey} 必须是 [x, y] 数值')
    if 'expressions' in rig:
        exprs = rig['expressions']
        if not isinstance(exprs, list) or len(exprs) > 64 or any(not isinstance(e, str) or not e or len(e) > 48 for e in exprs):
            raise ValueError('2.0 rig.json 的 expressions 最多包含 64 个非空字符串')
    layers = rig.get('layers')
    if not isinstance(layers, list) or not 1 <= len(layers) <= 96:
        raise ValueError('2.0 rig.json 的 layers 必须包含 1–96 个图层')
    seen_ids = set()
    aw, ah = atlas_size
    for layer in layers:
        if not isinstance(layer, dict):
            raise ValueError('2.0 rig.json 的图层条目必须是对象')
        lid = layer.get('id')
        if not isinstance(lid, str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,47}', lid) or lid in seen_ids:
            raise ValueError('2.0 rig.json 包含无效或重复的图层 id：' + str(lid))
        seen_ids.add(lid)
        rect = layer.get('rect')
        if (not isinstance(rect, list) or len(rect) != 4
                or not all(_is_finite_number(v) for v in rect) or rect[2] < 1 or rect[3] < 1):
            raise ValueError(f'2.0 图层 {lid} 的 rect 必须是有效的 [x, y, w, h]')
        ar = layer.get('atlasRect')
        if (not isinstance(ar, list) or len(ar) != 4
                or any(type(v) is not int for v in ar)
                or ar[0] < 0 or ar[1] < 0 or ar[2] < 1 or ar[3] < 1
                or ar[0] + ar[2] > aw or ar[1] + ar[3] > ah):
            raise ValueError(f'2.0 图层 {lid} 的 atlasRect 超出 atlas.png 范围')
        uv = layer.get('uv')
        if (not isinstance(uv, list) or len(uv) != 4
                or not all(_is_finite_number(v) for v in uv)
                or uv[0] < 0 or uv[1] < 0 or uv[2] <= 0 or uv[3] <= 0
                or uv[0] + uv[2] > 1.001 or uv[1] + uv[3] > 1.001):
            raise ValueError(f'2.0 图层 {lid} 的 uv 必须在 [0, 1] 范围内')
        piv = layer.get('pivot')
        if not isinstance(piv, list) or len(piv) != 2 or not all(_is_finite_number(v) for v in piv):
            raise ValueError(f'2.0 图层 {lid} 的 pivot 必须是 [x, y]')
        mode = layer.get('mode', 0)
        if type(mode) is not int or not 0 <= mode <= 5:
            raise ValueError(f'2.0 图层 {lid} 的 mode 必须是 0–5 整数')
        anchor_y = layer.get('anchorY', 0.5)
        if not _is_finite_number(anchor_y) or not 0 <= anchor_y <= 1:
            raise ValueError(f'2.0 图层 {lid} 的 anchorY 必须在 0–1 之间')
        mesh = layer.get('mesh', [4, 4])
        if (not isinstance(mesh, list) or len(mesh) != 2
                or any(type(v) is not int or not 1 <= v <= 32 for v in mesh)):
            raise ValueError(f'2.0 图层 {lid} 的 mesh 必须是 [mx, my]（1–32 整数）')
    if 'desk' in rig:
        validate_desk(rig['desk'], seen_ids)
    if 'iris_l' in seen_ids and 'sclera_l' not in seen_ids:
        raise ValueError('2.0 rig.json 包含 iris_l 时必须同时提供 sclera_l 眼白蒙版图层')
    if 'iris_r' in seen_ids and 'sclera_r' not in seen_ids:
        raise ValueError('2.0 rig.json 包含 iris_r 时必须同时提供 sclera_r 眼白蒙版图层')
    return rig


def _generate_live_hit_mask(folder: Path, rig: dict, atlas_rel: str, hit_rel: str) -> None:
    """Auto-generate a clean 320x320 opaque silhouette hit.png from rest-pose atlas layers."""
    from PIL import Image, ImageFilter

    cw, ch = int(rig['canvas'][0]), int(rig['canvas'][1])
    atlas = Image.open(folder / atlas_rel).convert('RGBA')
    comp_alpha = Image.new('L', (cw, ch), 0)
    for layer in rig['layers']:
        if layer['id'] in _HIT_MASK_SKIP or ('desk' in rig and layer['id'].startswith('desk_')):
            continue
        ax, ay, aw, ah = layer['atlasRect']
        rx, ry, rw, rh = [int(round(v)) for v in layer['rect']]
        crop_a = atlas.crop((ax, ay, ax + aw, ay + ah)).getchannel('A')
        if crop_a.size != (rw, rh):
            crop_a = crop_a.resize((max(1, rw), max(1, rh)), Image.Resampling.BILINEAR)
        # Union alpha into rest-pose silhouette
        box_x0 = max(0, rx)
        box_y0 = max(0, ry)
        box_x1 = min(cw, rx + rw)
        box_y1 = min(ch, ry + rh)
        if box_x1 <= box_x0 or box_y1 <= box_y0:
            continue
        sub = crop_a.crop((box_x0 - rx, box_y0 - ry, box_x1 - rx, box_y1 - ry))
        existing = comp_alpha.crop((box_x0, box_y0, box_x1, box_y1))
        from PIL import ImageChops
        comp_alpha.paste(ImageChops.lighter(existing, sub), (box_x0, box_y0))
    dil = comp_alpha.resize((320, 320), Image.Resampling.LANCZOS)
    for _ in range(3):
        dil = dil.filter(ImageFilter.MaxFilter(5))
    mask = Image.new('RGBA', (320, 320), (0, 0, 0, 0))
    black = Image.new('RGBA', (320, 320), (0, 0, 0, 255))
    mask.paste(black, (0, 0), dil.point(lambda v: 255 if v > 8 else 0))
    out_path = _safe_pack_path(folder, hit_rel)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    mask.save(out_path, optimize=True)


def read_pack(folder, check=False, *, include_voice=True):
    folder = Path(folder).resolve()
    manifest = folder / 'pet.json'
    if manifest.stat().st_size > 65536:
        raise ValueError('pet.json 不能超过 64 KiB')
    value = json.loads(manifest.read_text(encoding='utf-8-sig'))
    version = value.get('version') if isinstance(value, dict) else None
    if not isinstance(value, dict) or value.get('format') != 'umeko-pet' or type(version) is not int or version not in (1, 2):
        raise ValueError('需要 format 为 umeko-pet、version 为 1 或 2 的 pet.json')
    if not isinstance(value.get('id'), str) or not re.fullmatch('[a-z][a-z0-9-]{0,47}', value['id']):
        raise ValueError('形象 id 需要 1–48 位小写字母、数字或短横线，以字母开头')
    if not isinstance(value.get('name'), str) or not value['name'].strip() or len(value['name']) > 48:
        raise ValueError('形象名称需要 1–48 个字符')
    if 'persona' in value and (not isinstance(value['persona'], str) or len(value['persona']) > 1000):
        raise ValueError('可选 persona 人物设定必须是最多 1000 字符的文本')

    has_live = 'live' in value and value['live'] is not None
    if version == 2 and not has_live:
        raise ValueError('2.0 形象包（version: 2）必须包含 live 配置（rig 与 atlas）')
    if has_live:
        live = value['live']
        if not isinstance(live, dict) or live.keys() - set(LIVE_KEYS):
            raise ValueError('live 仅支持 rig、atlas、hit、faces 字段')
        if not isinstance(live.get('rig'), str) or not isinstance(live.get('atlas'), str):
            raise ValueError('live 必须提供包内相对路径 rig 和 atlas')
        for optional_key in ('hit', 'faces'):
            if optional_key in live and not isinstance(live[optional_key], str):
                raise ValueError(f'live.{optional_key} 必须是包内相对路径字符串')

    states = value.get('states')
    if states is None and version == 2:
        states = {}
    if not isinstance(states, dict) or (version == 1 and 'idle' not in states) or states.keys() - set(STATES):
        raise ValueError('states 必须包含 idle（2.0 纯 Live2D 包可省略 states），其余可选状态为 thinking、working、waiting、done、error')
    if states and 'idle' not in states:
        raise ValueError('填写 states 时必须包含 idle')
    if 'rareIdle' in value:
        rare = value['rareIdle']
        if (not isinstance(rare, dict) or not isinstance(rare.get('image'), str)
                or not isinstance(rare.get('line'), str) or not rare['line'].strip()
                or len(rare['line']) > 120):
            raise ValueError('rareIdle 需要包内 image 和最多 120 字的 line')

    info = {}
    total = manifest.stat().st_size
    if include_voice:
        total += sum((folder / name).stat().st_size for name in voice_files(folder, value))
    pixels = 0
    for name in image_files({**value, 'states': states}):
        path = _safe_pack_path(folder, name)
        total += path.stat().st_size
        if check:
            info[name] = inspect_image(path)
            pixels += info[name]['width'] * info[name]['height'] * info[name]['frames']

    live_meta = None
    if has_live:
        live = value['live']
        rig_path = _safe_pack_path(folder, live['rig'])
        atlas_path = _safe_pack_path(folder, live['atlas'])
        total += rig_path.stat().st_size + atlas_path.stat().st_size
        if 'hit' in live:
            total += _safe_pack_path(folder, live['hit']).stat().st_size
        if 'faces' in live:
            total += _safe_pack_path(folder, live['faces']).stat().st_size
        if check:
            atlas_info = inspect_live_texture(atlas_path, 4096, 'atlas')
            pixels += atlas_info['width'] * atlas_info['height']
            rig_data = inspect_live_rig(rig_path, (atlas_info['width'], atlas_info['height']))
            if 'hit' in live:
                hit_info = inspect_live_texture(_safe_pack_path(folder, live['hit']), 1024, 'hit')
                pixels += hit_info['width'] * hit_info['height']
            if 'faces' in live:
                faces_info = inspect_live_texture(_safe_pack_path(folder, live['faces']), 2048, 'faces')
                pixels += faces_info['width'] * faces_info['height']
            live_meta = {'canvas': rig_data['canvas'], 'atlas': rig_data['atlas'],
                         'layers': len(rig_data['layers']), 'contentTop': rig_data.get('contentTop', 0.072)}

    if total > MAX_BYTES or pixels > 220_000_000:
        raise ValueError('形象资源总量超过 128 MiB 或 2.2 亿像素')
    dialogue = value.get('dialogue', {})
    if not isinstance(dialogue, dict) or dialogue.keys() - {'tap', 'hover', 'drag', 'done', 'error'}:
        raise ValueError('dialogue 支持 tap、hover、drag、done、error')
    for lines in dialogue.values():
        if not isinstance(lines, list) or not 1 <= len(lines) <= 16 or any(not isinstance(s, str) or not s.strip() or len(s) > 120 for s in lines):
            raise ValueError('每种互动台词需要 1–16 条、每条最多 120 字')
    result = {**value, 'states': states, 'images': info or value.get('images', {})}
    if live_meta is not None:
        result['liveInfo'] = live_meta
    return result


def voice_files(folder, value):
    if 'voice' not in value:
        return set()
    from .pet_voice_pack import VoicePack
    return VoicePack(folder, value['voice']).files


def _reject_directory_links(source: Path) -> None:
    """Reject links in an extracted pack while ignoring its VCS metadata."""
    if _is_link_or_junction(source):
        raise ValueError('形象目录不能是链接')
    count = total = 0
    for root, dirs, files in os.walk(source, topdown=True, followlinks=False):
        root_path = Path(root)
        # Check .git itself before skipping checkout metadata. A symlink or
        # junction named .git must never be allowed to redirect the scan.
        entries = list(dirs) + list(files)
        for name in entries:
            path = root_path / name
            if _is_link_or_junction(path):
                raise ValueError('形象目录不能包含链接：' + path.relative_to(source).as_posix())
            try:
                info = path.lstat()
            except OSError as exc:
                raise ValueError('无法读取形象文件：' + path.relative_to(source).as_posix()) from exc
            if name in dirs and not stat.S_ISDIR(info.st_mode):
                raise ValueError('形象目录包含非目录特殊文件：' + path.relative_to(source).as_posix())
            if name in files and not stat.S_ISREG(info.st_mode):
                raise ValueError('形象目录包含非普通文件：' + path.relative_to(source).as_posix())
        # A checkout may retain ordinary .git metadata. It is never part of a
        # pet pack, but it still counts as a regular tree while being scanned.
        dirs[:] = [name for name in dirs if name != '.git']
        files = [name for name in files if name != '.git']

        count += len(files)
        for name in files:
            path = root_path / name
            info = path.lstat()
            total += info.st_size
        if count > 256 or total > MAX_BYTES:
            raise ValueError('形象最多包含 256 个文件、解压后不超过 128 MiB')


def _is_transient_rename_error(error: OSError) -> bool:
    return (getattr(error, 'winerror', None) in (5, 32)
            or (os.name == 'nt' and isinstance(error, PermissionError))
            or getattr(error, 'errno', None) in (13, 16))


def _rename_with_retry(source: Path, destination: Path) -> None:
    """Retry atomic swaps across short Windows AV/Indexer locks."""
    for attempt in range(5):
        try:
            source.rename(destination)
            return
        except OSError as error:
            if not _is_transient_rename_error(error) or attempt == 4:
                raise
            time.sleep(0.05)


def _copy_declared_file(source: Path, stage: Path, name: str) -> None:
    if '.git' in relative(name).lower().split('/'):
        raise ValueError('形象文件不存在：' + name)
    source_file = _safe_pack_path(source, name)
    if not source_file.is_file():
        raise ValueError('形象文件不存在：' + name)
    target = stage / relative(name)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source_file, target)


def import_pack(source, destination, *, overwrite=False):
    source, destination = Path(source).expanduser(), Path(destination)
    if not source.is_file() and not source.is_dir():
        raise ValueError('请选择本机形象目录、ZIP、pet.json 或动画文件')
    if _is_link_or_junction(source):
        raise ValueError('形象目录不能是链接')
    if _is_link_or_junction(destination):
        raise ValueError('形象安装目录不能是链接或目录联接')
    source = source.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.import-', dir=destination) as temporary:
        stage = Path(temporary) / 'pack'
        stage.mkdir()
        if source.is_file() and source.suffix.lower() == '.zip':
            if source.stat().st_size > MAX_BYTES:
                raise ValueError('形象 ZIP 不能超过 128 MiB')
            with zipfile.ZipFile(source) as archive:
                entries = archive.infolist()
                if len(entries) > 256 or sum(e.file_size for e in entries) > MAX_BYTES:
                    raise ValueError('形象最多包含 256 个文件、解压后不超过 128 MiB')
                seen = set()
                names = []
                for entry in entries:
                    name = relative(entry.filename)
                    if name.casefold() in seen or stat.S_IFMT(entry.external_attr >> 16) not in (0, stat.S_IFREG, stat.S_IFDIR):
                        raise ValueError('形象包含重复路径或链接：' + name)
                    if entry.flag_bits & 1:
                        raise ValueError('不支持加密的形象 ZIP')
                    seen.add(name.casefold())
                    names.append((entry, name))
                roots = [name for entry, name in names if not entry.is_dir() and name.split('/')[-1] == 'pet.json']
                prefix = '' if 'pet.json' in roots else roots[0].rsplit('/', 1)[0] + '/' if len(roots) == 1 and roots[0].count('/') == 1 else None
                if prefix is None:
                    raise ValueError('ZIP 根目录或单层目录中需要 pet.json')
                if archive.getinfo(prefix + 'pet.json').file_size > 65536:
                    raise ValueError('pet.json 不能超过 64 KiB')
                meta = json.loads(archive.read(prefix + 'pet.json').decode('utf-8-sig'))
                voiced = isinstance(meta, dict) and 'voice' in meta
                if len(entries) > 96 and not voiced:
                    raise ValueError('普通形象最多包含 96 个文件')
                extracted = 0
                for entry, name in names:
                    if entry.is_dir():
                        continue
                    if not name.startswith(prefix):
                        raise ValueError('形象 ZIP 包含目录外文件：' + name)
                    if voiced and Path(name).suffix.lower() not in (
                            '.json', '.webp', '.png', '.gif', '.ogg', '.wav', '.md', '.txt'
                    ) and Path(name).name != '.DS_Store':
                        raise ValueError('语音形象包只能包含数据文件')
                    target = stage / relative(name[len(prefix):])
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(entry) as src, target.open('xb') as out:
                        while chunk := src.read(65536):
                            extracted += len(chunk)
                            if extracted > MAX_BYTES:
                                raise ValueError('形象解压后不能超过 128 MiB')
                            out.write(chunk)
        elif source.is_dir():
            _reject_directory_links(source)
            manifest = source / 'pet.json'
            if not manifest.is_file():
                raise ValueError('形象目录根目录需要 pet.json')
            value = read_pack(source)
            shutil.copyfile(manifest, stage / 'pet.json')
            for name in dict.fromkeys([*image_files(value), *live_files(value), *voice_files(source, value)]):
                _copy_declared_file(source, stage, name)
        elif source.name.lower() == 'pet.json':
            value = read_pack(source.parent)
            names = set(image_files(value)) | set(live_files(value)) | voice_files(source.parent, value)
            if len(names) + 1 > (256 if 'voice' in value else 96):
                raise ValueError('形象文件过多')
            (stage / 'pet.json').write_bytes(source.read_bytes())
            for name in names:
                target = stage / relative(name)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(_safe_pack_path(source.parent, name), target)
        else:
            inspect_image(source)
            name = 'animation' + source.suffix.lower()
            shutil.copyfile(source, stage / name)
            value = {'format': 'umeko-pet', 'version': 1, 'id': 'custom-' + uuid.uuid4().hex[:12], 'name': source.stem[:48], 'states': {'idle': name}}
            (stage / 'pet.json').write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')

        value = read_pack(stage, check=True)
        if value['id'] in BUILTIN_APPEARANCES or ((destination / value['id']).exists() and not overwrite):
            raise ValueError('该形象 id 已存在，请修改 pet.json 中的 id 后再导入')

        # Auto-generate hit.png for 2.0 Live2D packs if the author omitted it!
        if isinstance(value.get('live'), dict) and not value['live'].get('hit'):
            rig_rel = relative(value['live']['rig'])
            atlas_rel = relative(value['live']['atlas'])
            rig_data = json.loads((stage / rig_rel).read_text(encoding='utf-8-sig'))
            hit_parent = Path(rig_rel).parent
            hit_rel = (hit_parent / 'hit.png').as_posix() if str(hit_parent) != '.' else 'hit.png'
            _generate_live_hit_mask(stage, rig_data, atlas_rel, hit_rel)
            value['live'] = {**value['live'], 'hit': hit_rel}
            (stage / 'pet.json').write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
            value = read_pack(stage, check=True)

        # Retain ONLY declared data files, never shaders/Python/QML/HTML/JS from the ZIP.
        keep = {'pet.json', *(relative(n) for n in image_files(value)), *(relative(n) for n in live_files(value))}
        if 'voice' in value:
            from .pet_voice_pack import VoicePack
            voice = VoicePack(stage, value['voice'])
            keep.update(voice.files)
            voice.verify_opus()
        if any(Path(n).suffix.lower() not in ('.json', '.webp', '.png', '.gif', '.ogg', '.wav') for n in keep):
            raise ValueError('不支持的形象资源')
        for path in list(stage.rglob('*')):
            if path.is_file() and path.relative_to(stage).as_posix() not in keep:
                path.unlink()
        for path in sorted((p for p in stage.rglob('*') if p.is_dir()), reverse=True):
            try:
                path.rmdir()
            except OSError:
                pass
        (stage / 'pet.json').write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
        target = destination / value['id']
        backup = None
        if _is_link_or_junction(target):
            raise ValueError('该形象目标不能是链接或目录联接')
        if target.exists():
            if not overwrite or not target.is_dir():
                raise ValueError('该形象 id 已存在，请修改 pet.json 中的 id 后再导入')
            backup = destination / ('.replace-' + uuid.uuid4().hex)
            _rename_with_retry(target, backup)
        try:
            _rename_with_retry(stage, target)
        except Exception:
            if backup is not None and not target.exists():
                _rename_with_retry(backup, target)
            raise
        if backup is not None:
            try:
                def remove_readonly(fn, path, exc):
                    os.chmod(path, stat.S_IWRITE)
                    fn(path)

                if sys.version_info >= (3, 12):
                    shutil.rmtree(backup, onexc=remove_readonly)
                else:
                    shutil.rmtree(backup, onerror=remove_readonly)
            except OSError:
                # The replacement is already committed. A stale backup locked
                # by Defender or the indexer must not report a false failure.
                pass
        return value
