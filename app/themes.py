"""Versioned, declarative pure-data frontend interface skins (themes)."""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

COLORS = frozenset(
    'bg sidebar surface userBubble hover line ink muted iconMuted accent accentBg '
    'selectionBg selectionText button buttonText danger success successBg '
    'warning warningBg info tintBlue tintSage tintViolet'.split()
)
BASES = ('white', 'light', 'dark', 'yanami', 'lemon-yellow')
LIMIT = 32
MAX_JSON_BYTES = 64 * 1024

SURFACE_STYLES = ('solid', 'soft', 'tinted')
DENSITIES = ('compact', 'standard', 'comfortable')
RADIUS_SCALE_RANGE = (0.5, 1.6)
CARD_RADIUS_RANGE = (4, 24)
CONTROL_RADIUS_RANGE = (4, 20)
SIDEBAR_OPACITY_RANGE = (0.75, 1.0)
PREVIEW_SUFFIXES = frozenset({'.png', '.jpg', '.jpeg', '.webp'})

BASE_PALETTES = {
    'white': {
        'bg': '#ffffff', 'sidebar': '#f7f9fc', 'surface': '#ffffff', 'userBubble': '#f0f5ff',
        'hover': '#edf3ff', 'line': '#e3e8f0', 'ink': '#182238', 'muted': '#667085',
        'accent': '#2864f0', 'accentBg': '#edf3ff', 'selectionBg': '#2864f0',
        'selectionText': '#ffffff', 'button': '#2864f0', 'buttonText': '#ffffff', 'danger': '#c24141',
    },
    'light': {
        'bg': '#fcfcfa', 'sidebar': '#f2f3ef', 'surface': '#ffffff', 'userBubble': '#f0f1ee',
        'hover': '#e9ede7', 'line': '#e5e8e1', 'ink': '#252d28', 'muted': '#828b83',
        'accent': '#365e47', 'accentBg': '#eaf0e8', 'selectionBg': '#315e47',
        'selectionText': '#ffffff', 'button': '#365e47', 'buttonText': '#ffffff', 'danger': '#a25a44',
    },
    'dark': {
        'bg': '#191c1b', 'sidebar': '#141716', 'surface': '#212523', 'userBubble': '#2b302e',
        'hover': '#2a302c', 'line': '#343a36', 'ink': '#e7eae5', 'muted': '#929e95',
        'accent': '#9dc5ac', 'accentBg': '#2b3c31', 'selectionBg': '#a5cdb3',
        'selectionText': '#13271a', 'button': '#8dbd9e', 'buttonText': '#19271e', 'danger': '#e7a791',
    },
    'yanami': {
        'bg': '#f4f7ff', 'sidebar': '#e9effd', 'surface': '#ffffff', 'userBubble': '#e5ecfc',
        'hover': '#dce6fc', 'line': '#d6e1f7', 'ink': '#283957', 'muted': '#7b8dac',
        'accent': '#456fbe', 'accentBg': '#e6edff', 'selectionBg': '#2f5597',
        'selectionText': '#ffffff', 'button': '#4d75c1', 'buttonText': '#ffffff', 'danger': '#a25a44',
    },
    'lemon-yellow': {
        'bg': '#FFFCED', 'sidebar': '#FFF2BF', 'surface': '#FFFFF8', 'userBubble': '#FFF0B1',
        'hover': '#F8E6A3', 'line': '#DED09B', 'ink': '#292719', 'muted': '#635941',
        'accent': '#2D6846', 'accentBg': '#E7F2DC', 'selectionBg': '#CFE6BF',
        'selectionText': '#203B26', 'button': '#F2D474', 'buttonText': '#35280C', 'danger': '#A23432',
    },
}

_TOP_LEVEL_KEYS = frozenset({
    'format', 'version', 'id', 'name', 'base', 'colors',
    'englishName', 'author', 'skinVersion', 'description', 'tags', 'preview',
    'tokens', 'variants', 'meta',
})
_META_KEYS = frozenset({'author', 'version', 'description', 'tags', 'preview', 'englishName'})
_TOKEN_KEYS = frozenset({
    'radiusScale', 'cardRadius', 'controlRadius', 'sidebarOpacity',
    'surfaceStyle', 'density', 'fontFamily',
})
_VARIANT_KEYS = frozenset({'light', 'dark'})
_ID_RE = re.compile(r'[a-z0-9][a-z0-9-]{0,47}')
_COLOR_RE = re.compile(r'#[0-9a-fA-F]{6}')
_SKIN_VERSION_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,31}')
_PREVIEW_NAME_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}')
_FONT_FAMILY_RE = re.compile(r'[A-Za-z0-9 \u4e00-\u9fff._+-]{1,64}')


def _clean_text(value, limit: int, label: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f'{label}须为文本')
    stripped = value.strip()
    if not allow_empty and not stripped:
        raise ValueError(f'{label}不能为空')
    if len(stripped) > limit or (stripped and (not stripped.isprintable() or '<' in stripped or '>' in stripped)):
        raise ValueError(f'{label}包含非法字符或超过 {limit} 个字符')
    return stripped


def _validate_color_map(colors) -> dict[str, str]:
    if not isinstance(colors, dict) or colors.keys() - COLORS or any(
        not isinstance(color, str) or not _COLOR_RE.fullmatch(color) for color in colors.values()
    ):
        raise ValueError('颜色需使用支持的颜色名称及 #RRGGBB 格式')
    return dict(colors)


def _validate_preview_name(value) -> str:
    if not isinstance(value, str):
        raise ValueError('preview 须为压缩包根目录中的安全图片文件名')
    name = value.strip()
    if (not name or name in ('.', '..') or any(ch in name for ch in ('/', '\\', ':', '?', '#'))
            or '..' in name or not _PREVIEW_NAME_RE.fullmatch(name)):
        raise ValueError('preview 仅支持不含路径或链接的本地图片文件名')
    suffix = Path(name).suffix.lower()
    if suffix not in PREVIEW_SUFFIXES:
        raise ValueError('preview 仅支持 PNG、JPG 或 WebP 图片')
    return name


def _validate_tags(raw) -> list[str]:
    if not isinstance(raw, list) or len(raw) > 12:
        raise ValueError('tags 须为最多 12 项的标签数组')
    tags = []
    for item in raw:
        text = _clean_text(item, 32, '标签')
        if text not in tags:
            tags.append(text)
    return tags


def _validate_number(value, low: float, high: float, label: str) -> float:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f'{label} 须为有效数字')
    if not low <= float(value) <= high:
        raise ValueError(f'{label} 须在 {low}–{high} 范围内')
    return float(value)


def _validate_tokens(raw) -> dict:
    if not isinstance(raw, dict):
        raise ValueError('tokens 须为纯数据样式对象')
    unknown = set(raw) - _TOKEN_KEYS
    if unknown:
        raise ValueError('tokens 包含不支持的字段')
    tokens: dict = {}
    if 'radiusScale' in raw:
        tokens['radiusScale'] = round(_validate_number(raw['radiusScale'], *RADIUS_SCALE_RANGE, 'radiusScale'), 3)
    if 'cardRadius' in raw:
        tokens['cardRadius'] = int(round(_validate_number(raw['cardRadius'], *CARD_RADIUS_RANGE, 'cardRadius')))
    if 'controlRadius' in raw:
        tokens['controlRadius'] = int(round(_validate_number(raw['controlRadius'], *CONTROL_RADIUS_RANGE, 'controlRadius')))
    if 'sidebarOpacity' in raw:
        tokens['sidebarOpacity'] = round(_validate_number(raw['sidebarOpacity'], *SIDEBAR_OPACITY_RANGE, 'sidebarOpacity'), 3)
    if 'surfaceStyle' in raw:
        style = raw['surfaceStyle']
        if not isinstance(style, str) or style not in SURFACE_STYLES:
            raise ValueError('surfaceStyle 须为 ' + '、'.join(SURFACE_STYLES) + ' 之一')
        tokens['surfaceStyle'] = style
    if 'density' in raw:
        density = raw['density']
        if not isinstance(density, str) or density not in DENSITIES:
            raise ValueError('density 须为 ' + '、'.join(DENSITIES) + ' 之一')
        tokens['density'] = density
    if 'fontFamily' in raw:
        family = raw['fontFamily']
        if not isinstance(family, str):
            raise ValueError('fontFamily 须为字体名称文本')
        cleaned = family.strip()
        if cleaned:
            if (len(cleaned) > 64 or not cleaned.isprintable()
                    or not _FONT_FAMILY_RE.fullmatch(cleaned)
                    or '://' in cleaned or '..' in cleaned):
                raise ValueError('fontFamily 包含不安全字符或过长')
            tokens['fontFamily'] = cleaned
    return tokens


def _validate_variants(raw) -> dict[str, dict[str, str]]:
    if not isinstance(raw, dict):
        raise ValueError('variants 须为包含 light 与 dark 的配色对象')
    if set(raw) - _VARIANT_KEYS:
        raise ValueError('variants 仅支持 light 与 dark')
    if not raw:
        return {}
    if set(raw) != _VARIANT_KEYS:
        raise ValueError('variants 须同时包含非空的 light 与 dark 配色')
    variants: dict[str, dict[str, str]] = {}
    for key in ('light', 'dark'):
        color_map = _validate_color_map(raw[key])
        if not color_map:
            raise ValueError('variants 须同时包含非空的 light 与 dark 配色')
        variants[key] = color_map
    return variants


def normalize_theme(value):
    if (not isinstance(value, dict) or value.get('format') != 'umeko-theme'
            or type(value.get('version')) is not int or value['version'] not in (1, 2)):
        raise ValueError('需要 format 为 umeko-theme、version 为 1 或 2 的 JSON 主题')
    unknown = set(value) - _TOP_LEVEL_KEYS
    if unknown:
        raise ValueError('主题包含不支持的字段')
    if not isinstance(value.get('id'), str) or not _ID_RE.fullmatch(value['id']):
        raise ValueError('主题 id 只能使用小写字母、数字和短横线，最多 48 位')
    name = value.get('name')
    if not isinstance(name, str) or not name.strip() or len(name) > 48 or not name.isprintable() or '<' in name or '>' in name:
        raise ValueError('主题名称应为 1–48 个字符')
    if value.get('base') not in BASES:
        raise ValueError('base 应为 ' + '、'.join(BASES) + ' 之一')
    colors = _validate_color_map(value.get('colors'))

    result: dict = {
        'format': 'umeko-theme',
        'version': value['version'],
        'id': value['id'],
        'name': name.strip(),
        'base': value['base'],
        'colors': colors,
    }

    merged_meta: dict = {}
    if 'meta' in value:
        raw_meta = value['meta']
        if not isinstance(raw_meta, dict) or set(raw_meta) - _META_KEYS:
            raise ValueError('meta 包含不支持的字段')
        merged_meta.update(raw_meta)

    english = value.get('englishName', merged_meta.get('englishName'))
    if english is not None and english != '':
        result['englishName'] = _clean_text(english, 64, 'englishName')

    author = value.get('author', merged_meta.get('author'))
    if author is not None and author != '':
        result['author'] = _clean_text(author, 64, 'author')

    skin_version = value.get('skinVersion', merged_meta.get('version'))
    if skin_version is not None and skin_version != '':
        if not isinstance(skin_version, str) or not _SKIN_VERSION_RE.fullmatch(skin_version.strip()):
            raise ValueError('skinVersion 须为 1–32 位版本号文本（如 1.0.0）')
        result['skinVersion'] = skin_version.strip()

    description = value.get('description', merged_meta.get('description'))
    if description is not None and description != '':
        result['description'] = _clean_text(description, 400, 'description', allow_empty=True)

    tags = value.get('tags', merged_meta.get('tags'))
    if tags is not None:
        clean_tags = _validate_tags(tags)
        if clean_tags:
            result['tags'] = clean_tags

    preview = value.get('preview', merged_meta.get('preview'))
    if preview is not None and preview != '':
        result['preview'] = _validate_preview_name(preview)

    if 'tokens' in value and value['tokens'] is not None:
        clean_tokens = _validate_tokens(value['tokens'])
        if clean_tokens:
            result['tokens'] = clean_tokens

    if 'variants' in value and value['variants'] is not None:
        clean_variants = _validate_variants(value['variants'])
        if clean_variants:
            result['variants'] = clean_variants

    return result


def resolve_theme_palette(base: str, colors: dict[str, str] | None = None,
                          variants: dict[str, dict[str, str]] | None = None,
                          variant: str = '') -> dict[str, str]:
    effective_base = base if base in BASE_PALETTES else 'white'
    variant_colors: dict[str, str] = {}
    if isinstance(variants, dict) and variant in ('light', 'dark') and variant in variants:
        effective_base = 'dark' if variant == 'dark' else ('white' if effective_base == 'dark' else effective_base)
        variant_colors = variants[variant]
    merged = dict(BASE_PALETTES[effective_base])
    if isinstance(colors, dict):
        merged.update(colors)
    if variant_colors:
        merged.update(variant_colors)
    return merged


def _relative_luminance(hex_color: str) -> float:
    raw = hex_color.lstrip('#')
    channels = []
    for index in (0, 2, 4):
        c = int(raw[index:index + 2], 16) / 255.0
        channels.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast_ratio(fg: str, bg: str) -> float:
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def theme_library(values):
    result = []
    for value in values[:LIMIT] if isinstance(values, list) else []:
        try:
            item = normalize_theme(value)
            if not any(row['id'] == item['id'] for row in result):
                result.append(item)
        except ValueError:
            continue
    return result


def read_theme(file):
    path = Path(file)
    if path.is_symlink():
        raise ValueError('主题文件不能是符号链接')
    with path.open('rb') as source:
        raw = source.read(MAX_JSON_BYTES + 1)
    if len(raw) > MAX_JSON_BYTES:
        raise ValueError('主题文件不能超过 64 KiB')
    return normalize_theme(json.loads(raw.decode('utf-8-sig')))
