"""Dedicated Frontend Interface Skin (Theme) Marketplace & Multi-Repo Git Catalog.

Strictly pure-data: only JSON palettes/tokens and validated raster images
(PNG/JPG/WebP) are ever loaded from built-in, Git, or HTTPS repositories.
No QML, JavaScript, Python, or executable files are ever fetched or run.
"""
from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import datetime, timezone
import hashlib
import http.client
import ipaddress
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import socket
import ssl
from tempfile import TemporaryDirectory
from threading import Event
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from PySide6.QtCore import QObject, Property, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QImageReader

from .chat_wallpaper import DEFAULTS as WALLPAPER_DEFAULTS, validate_options
from .git_install import (
    GitInstallCancelled,
    GitInstallError,
    GitSource,
    _validate_theme_repo_path,
    fetch_theme_repo_files,
    parse_git_source,
    sanitize_git_url,
)
from .theme_packages import (
    IMAGE_SUFFIXES,
    MAX_PREVIEW_BYTES,
    MAX_ZIP_BYTES,
    _is_link,
    _prepare_preview_image,
    export_theme_package,
    unpack_theme_package,
)
from .themes import (
    BASES,
    MAX_JSON_BYTES,
    normalize_theme,
    read_theme,
    resolve_theme_palette,
)

OFFICIAL_THEME_REPO_ID = 'official'
MAX_CATALOG_BYTES = 2 * 1024 * 1024
MAX_CATALOG_ENTRIES = 128

_ID_RE = re.compile(r'[a-z0-9][a-z0-9-]{0,47}')
_VERSION_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,31}')
_SHA256_RE = re.compile(r'[0-9a-fA-F]{64}')
_PREVIEW_PATH_RE = re.compile(r'^preview/(?:[\w-][\w.-]*/)*[\w-][\w.-]*\.(?:png|jpg|jpeg|webp)$', re.ASCII)
_PACKAGE_PATH_RE = re.compile(r'^(?:dist|themes)/(?:[\w-][\w.-]*/)*[\w-][\w.-]*\.(?:json|zip)$', re.ASCII)

OFFICIAL_THEME_REPO = {
    'id': OFFICIAL_THEME_REPO_ID,
    'name': 'Umeko 官方界面皮肤',
    'englishName': 'Umeko Official Theme Store',
    'description': '内置精选纯数据界面皮肤集合，支持离线即刻预览、安装与切换。',
    'url': 'builtin://umeko-official-themes',
    'displayUrl': 'Built-in Curated Catalog',
    'transport': 'builtin',
    'builtin': True,
    'enabled': True,
}

# Curated high-craft official starter skins (all verified pure-data + WCAG >= 4.5:1 contrast).
BUILTIN_STORE_THEMES: tuple[dict, ...] = (
    {
        'format': 'umeko-theme',
        'version': 2,
        'id': 'paper-ink',
        'name': '宣纸墨韵',
        'englishName': 'Paper & Ink',
        'author': 'Umeko Studio',
        'skinVersion': '1.0.0',
        'description': '温润米白宣纸质感与朱砂点缀，舒朗阅读间距，适合长时间写作与深度阅读。',
        'tags': ['浅色', '护眼', '阅读', 'editorial'],
        'base': 'light',
        'colors': {
            'bg': '#FAF7F0',
            'sidebar': '#F1ECE1',
            'surface': '#FFFDF8',
            'userBubble': '#EFE8DA',
            'hover': '#EAE2D2',
            'line': '#DDD3C1',
            'ink': '#231F1B',
            'muted': '#5E554B',
            'accent': '#9E3424',
            'accentBg': '#F7E7E2',
            'selectionBg': '#9E3424',
            'selectionText': '#FFFDF8',
            'button': '#9E3424',
            'buttonText': '#FFFDF8',
            'danger': '#B42318',
        },
        'tokens': {
            'radiusScale': 0.85,
            'surfaceStyle': 'soft',
            'density': 'comfortable',
            'sidebarOpacity': 1.0,
        },
    },
    {
        'format': 'umeko-theme',
        'version': 2,
        'id': 'midnight-slate',
        'name': '午夜石板',
        'englishName': 'Midnight Slate',
        'author': 'Umeko Studio',
        'skinVersion': '1.0.0',
        'description': '深邃蓝灰夜间工作台，清冽天青强调色，附带浅色/深色双态切换。',
        'tags': ['深色', '编程', '双色', 'slate'],
        'base': 'dark',
        'colors': {
            'bg': '#0F141E',
            'sidebar': '#0B0F17',
            'surface': '#171E2C',
            'userBubble': '#1E2A3F',
            'hover': '#222F46',
            'line': '#2B3850',
            'ink': '#EEF3FB',
            'muted': '#9AA9C2',
            'accent': '#56C2F6',
            'accentBg': '#183247',
            'selectionBg': '#56C2F6',
            'selectionText': '#091521',
            'button': '#38BDF8',
            'buttonText': '#081421',
            'danger': '#F87171',
        },
        'tokens': {
            'radiusScale': 1.0,
            'surfaceStyle': 'solid',
            'density': 'standard',
            'sidebarOpacity': 0.96,
        },
        'variants': {
            'dark': {
                'bg': '#0F141E',
                'sidebar': '#0B0F17',
                'surface': '#171E2C',
                'userBubble': '#1E2A3F',
                'ink': '#EEF3FB',
                'muted': '#9AA9C2',
                'accent': '#56C2F6',
                'button': '#38BDF8',
                'buttonText': '#081421',
            },
            'light': {
                'bg': '#F4F7FB',
                'sidebar': '#E8EEF6',
                'surface': '#FFFFFF',
                'userBubble': '#E3EEFB',
                'hover': '#DCE8F8',
                'line': '#CFDCEB',
                'ink': '#101B2D',
                'muted': '#4D5F79',
                'accent': '#0369A1',
                'accentBg': '#E0F2FE',
                'selectionBg': '#0369A1',
                'selectionText': '#FFFFFF',
                'button': '#0369A1',
                'buttonText': '#FFFFFF',
                'danger': '#B91C1C',
            },
        },
    },
    {
        'format': 'umeko-theme',
        'version': 2,
        'id': 'sakura-mist',
        'name': '樱雾晴岚',
        'englishName': 'Sakura Mist',
        'author': 'Umeko Studio',
        'skinVersion': '1.0.0',
        'description': '柔润花瓣粉白基底配深莓红强调色，柔和圆角与轻染色表面卡片。',
        'tags': ['浅色', '柔和', '圆角', 'sakura'],
        'base': 'white',
        'colors': {
            'bg': '#FFF8FA',
            'sidebar': '#FCEEF3',
            'surface': '#FFFFFF',
            'userBubble': '#FBE6EE',
            'hover': '#F8DCE7',
            'line': '#EED0DC',
            'ink': '#2C1B24',
            'muted': '#6B4E5C',
            'accent': '#B42362',
            'accentBg': '#FCE4EE',
            'selectionBg': '#B42362',
            'selectionText': '#FFFFFF',
            'button': '#B42362',
            'buttonText': '#FFFFFF',
            'danger': '#BE123C',
        },
        'tokens': {
            'radiusScale': 1.25,
            'surfaceStyle': 'tinted',
            'density': 'comfortable',
            'sidebarOpacity': 1.0,
        },
    },
    {
        'format': 'umeko-theme',
        'version': 2,
        'id': 'nordic-frost',
        'name': '北欧霜雪',
        'englishName': 'Nordic Frost',
        'author': 'Umeko Studio',
        'skinVersion': '1.0.0',
        'description': '极简北极岩蓝深色界面，高信息密度紧凑排版，支持浅色霜雪变体。',
        'tags': ['深色', '紧凑', '双色', 'nord'],
        'base': 'dark',
        'colors': {
            'bg': '#222731',
            'sidebar': '#1C2029',
            'surface': '#2B313E',
            'userBubble': '#343D4E',
            'hover': '#3A4457',
            'line': '#434E63',
            'ink': '#ECEFF4',
            'muted': '#B4C0D2',
            'accent': '#88C0D0',
            'accentBg': '#2D414D',
            'selectionBg': '#88C0D0',
            'selectionText': '#18222B',
            'button': '#88C0D0',
            'buttonText': '#18222B',
            'danger': '#F2939B',
        },
        'tokens': {
            'radiusScale': 0.95,
            'surfaceStyle': 'soft',
            'density': 'compact',
            'sidebarOpacity': 0.98,
        },
        'variants': {
            'dark': {
                'bg': '#222731',
                'sidebar': '#1C2029',
                'surface': '#2B313E',
                'userBubble': '#343D4E',
                'ink': '#ECEFF4',
                'muted': '#B4C0D2',
                'accent': '#88C0D0',
                'button': '#88C0D0',
                'buttonText': '#18222B',
            },
            'light': {
                'bg': '#F3F6FA',
                'sidebar': '#E6ECF4',
                'surface': '#FFFFFF',
                'userBubble': '#E2EAF4',
                'hover': '#D8E3F0',
                'line': '#CAD6E5',
                'ink': '#232B38',
                'muted': '#505E73',
                'accent': '#2E6280',
                'accentBg': '#DFEEF6',
                'selectionBg': '#2E6280',
                'selectionText': '#FFFFFF',
                'button': '#2E6280',
                'buttonText': '#FFFFFF',
                'danger': '#B42318',
            },
        },
    },
    {
        'format': 'umeko-theme',
        'version': 2,
        'id': 'matcha-studio',
        'name': '抹茶书房',
        'englishName': 'Matcha Studio',
        'author': 'Umeko Studio',
        'skinVersion': '1.0.0',
        'description': '清新暖灰抹茶色调，柔和护眼低眩光，兼具优雅圆角与清晰层次。',
        'tags': ['浅色', '护眼', '自然', 'matcha'],
        'base': 'light',
        'colors': {
            'bg': '#F6F8F2',
            'sidebar': '#EBF0E4',
            'surface': '#FCFDF9',
            'userBubble': '#E5EDD9',
            'hover': '#DCE7CD',
            'line': '#CEDAC0',
            'ink': '#1F2B1D',
            'muted': '#4E5F4B',
            'accent': '#2E6B3E',
            'accentBg': '#E1F0E4',
            'selectionBg': '#2E6B3E',
            'selectionText': '#FFFFFF',
            'button': '#2E6B3E',
            'buttonText': '#FFFFFF',
            'danger': '#B43229',
        },
        'tokens': {
            'radiusScale': 1.1,
            'surfaceStyle': 'tinted',
            'density': 'standard',
            'sidebarOpacity': 1.0,
        },
    },
    {
        'format': 'umeko-theme',
        'version': 2,
        'id': 'amber-studio',
        'name': '琥珀工坊',
        'englishName': 'Amber Studio',
        'author': 'Umeko Studio',
        'skinVersion': '1.0.0',
        'description': '暖炭黑底色搭配琥珀金高对比点缀，利落硬朗圆角与紧凑布局。',
        'tags': ['深色', '紧凑', '暖色', 'amber'],
        'base': 'dark',
        'colors': {
            'bg': '#191614',
            'sidebar': '#13100E',
            'surface': '#24201C',
            'userBubble': '#312A22',
            'hover': '#3A3127',
            'line': '#483E33',
            'ink': '#F5EFE6',
            'muted': '#BEB2A2',
            'accent': '#F5B841',
            'accentBg': '#3A2E19',
            'selectionBg': '#F5B841',
            'selectionText': '#1E1608',
            'button': '#F5B841',
            'buttonText': '#1E1608',
            'danger': '#F88A80',
        },
        'tokens': {
            'radiusScale': 0.75,
            'surfaceStyle': 'solid',
            'density': 'compact',
            'sidebarOpacity': 1.0,
        },
    },
    {
        'format': 'umeko-theme',
        'version': 2,
        'id': 'cobalt-daylight',
        'name': '钴蓝晴空',
        'englishName': 'Cobalt Daylight',
        'author': 'Umeko Studio',
        'skinVersion': '1.0.0',
        'description': '明快建筑感冷白界面与深钴蓝操作焦点，清晰克制，适合工程与多任务。',
        'tags': ['浅色', '工程', '紧凑', 'cobalt'],
        'base': 'white',
        'colors': {
            'bg': '#F7FAFF',
            'sidebar': '#EDF3FC',
            'surface': '#FFFFFF',
            'userBubble': '#E4EEFF',
            'hover': '#DAE8FF',
            'line': '#CDDDF5',
            'ink': '#111D35',
            'muted': '#4B5B78',
            'accent': '#1D4ED8',
            'accentBg': '#E2ECFF',
            'selectionBg': '#1D4ED8',
            'selectionText': '#FFFFFF',
            'button': '#1D4ED8',
            'buttonText': '#FFFFFF',
            'danger': '#C81E1E',
        },
        'tokens': {
            'radiusScale': 0.9,
            'surfaceStyle': 'solid',
            'density': 'compact',
            'sidebarOpacity': 1.0,
        },
    },
    {
        'format': 'umeko-theme',
        'version': 2,
        'id': 'moon-violet',
        'name': '月夜紫',
        'englishName': 'Moon Violet',
        'author': 'Umeko Studio',
        'skinVersion': '1.0.0',
        'description': '静谧紫罗兰夜色与柔亮薰衣草紫强调色，温和对比，适合夜间灵感创作。',
        'tags': ['深色', '柔和', '紫色', 'violet'],
        'base': 'dark',
        'colors': {
            'bg': '#1B1924',
            'sidebar': '#16141E',
            'surface': '#242130',
            'userBubble': '#342D49',
            'hover': '#3A324C',
            'line': '#494059',
            'ink': '#F1EDF8',
            'muted': '#B8AEC8',
            'accent': '#CBB4FF',
            'accentBg': '#393049',
            'selectionBg': '#CAB4F4',
            'selectionText': '#231B32',
            'button': '#C9B2F1',
            'buttonText': '#241A36',
            'danger': '#FFB4B2',
        },
        'tokens': {
            'radiusScale': 1.15,
            'surfaceStyle': 'soft',
            'density': 'standard',
            'sidebarOpacity': 0.97,
        },
    },
)


_METADATA_IPS = frozenset({
    ipaddress.ip_address('169.254.169.254'),
    ipaddress.ip_address('100.100.100.200'),
    ipaddress.ip_address('fd00:ec2::254'),
})
_FORBIDDEN_HOSTNAMES = frozenset({
    'localhost', 'ip6-localhost', 'ip6-loopback',
    'metadata.google.internal', 'metadata.goog',
    'instance-data', 'instance-data.ec2.internal',
})
_NUMERIC_LABEL_RE = re.compile(r'^(?:0[xX][0-9a-fA-F]+|[0-9]+)$')
_CANONICAL_IPV4_RE = re.compile(r'^(?:0|[1-9][0-9]{0,2})(?:\.(?:0|[1-9][0-9]{0,2})){3}$')


class _HttpNotFoundError(FileNotFoundError):
    """HTTP 404 error distinct from TLS, redirect, SSRF, or server failures."""


def _is_forbidden_ssrf_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if ip in _METADATA_IPS or ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast:
        return True
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None and _is_forbidden_ssrf_ip(ip.ipv4_mapped):
            return True
        if ip.sixtofour is not None and _is_forbidden_ssrf_ip(ip.sixtofour):
            return True
        if ip.teredo is not None:
            for part in ip.teredo:
                if _is_forbidden_ssrf_ip(part):
                    return True
    return False


def _validate_ssrf_hostname(hostname: str) -> str:
    if not isinstance(hostname, str) or not hostname.strip():
        raise ValueError('出于安全限制，仓库地址缺少有效主机名')
    raw = hostname.strip()
    if '%' in raw or any(ch.isspace() or ord(ch) < 32 for ch in raw):
        raise ValueError('出于安全限制，仓库主机名包含非法或编码字符')
    lower = raw.lower().rstrip('.')
    if lower.startswith('[') and lower.endswith(']'):
        lower = lower[1:-1]
    if not lower or lower in _FORBIDDEN_HOSTNAMES or lower.endswith('.localhost'):
        raise ValueError('出于安全限制，界面皮肤仓库不支持本机回环或元数据地址')
    # Reject non-canonical numeric IPv4 encodings (decimal 2130706433, hex 0x7f000001, octal 0177.0.0.1, shortened 127.1).
    labels = lower.split('.')
    if all(_NUMERIC_LABEL_RE.fullmatch(label) for label in labels):
        if not _CANONICAL_IPV4_RE.fullmatch(lower):
            raise ValueError('出于安全限制，不支持非标准数字 IP 地址形式')
        try:
            ip = ipaddress.IPv4Address(lower)
        except ValueError as exc:
            raise ValueError('出于安全限制，仓库 IP 地址无效') from exc
        if _is_forbidden_ssrf_ip(ip):
            raise ValueError('出于安全限制，界面皮肤仓库不支持本机回环或元数据地址')
        return lower
    try:
        ip = ipaddress.ip_address(lower)
    except ValueError:
        return lower
    if _is_forbidden_ssrf_ip(ip):
        raise ValueError('出于安全限制，界面皮肤仓库不支持本机回环或元数据地址')
    return lower


def _check_resolved_ssrf(hostname: str, port: int) -> list[tuple[int, tuple]]:
    clean_host = _validate_ssrf_hostname(hostname)
    try:
        infos = socket.getaddrinfo(clean_host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise OSError('ENOTFOUND') from exc
    endpoints: list[tuple[int, tuple]] = []
    for family, _type, _proto, _canon, sockaddr in infos:
        ip_str = sockaddr[0].split('%', 1)[0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError as exc:
            raise ValueError('出于安全限制，仓库主机解析到了无效 IP 地址') from exc
        if _is_forbidden_ssrf_ip(ip):
            raise ValueError('出于安全限制，界面皮肤仓库解析到了受限本机或元数据地址')
        endpoints.append((family, sockaddr))
    if not endpoints:
        raise OSError('ENOTFOUND')
    return endpoints


def _extract_git_host_port(url: str) -> tuple[str, str, int]:
    if url.startswith('git@') and ':' in url and '://' not in url:
        host_part = url[4:].split(':', 1)[0]
        return 'ssh', host_part, 22
    parsed = urlsplit(url)
    port = parsed.port or (443 if parsed.scheme == 'https' else 22)
    return parsed.scheme.lower(), parsed.hostname or '', port


def _check_git_ssrf(url: str) -> None:
    scheme, host, port = _extract_git_host_port(url)
    clean_host = _validate_ssrf_hostname(host)
    if scheme == 'https':
        proxy = _http_proxy_for(url)
        if not proxy:
            _check_resolved_ssrf(clean_host, port)
            return
        # Even behind an HTTP proxy, if local DNS resolves the hostname to a forbidden IP, block it!
        try:
            _check_resolved_ssrf(clean_host, port)
        except OSError:
            return
        return
    # For ssh:// and git@: if DNS resolves, reject any forbidden target IP;
    # tolerate ENOTFOUND for SSH config aliases (static hostname checks already ran).
    try:
        infos = socket.getaddrinfo(clean_host, port, type=socket.SOCK_STREAM)
    except OSError:
        return
    for _family, _type, _proto, _canon, sockaddr in infos:
        ip_str = sockaddr[0].split('%', 1)[0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        if _is_forbidden_ssrf_ip(ip):
            raise ValueError('出于安全限制，界面皮肤仓库解析到了受限本机或元数据地址')


def normalize_theme_repository_spec(url: str, name: str = '', *, enabled: bool = True) -> dict:
    """Validate and normalize a custom frontend theme repository URL (Git or HTTPS static root)."""
    if not isinstance(url, str) or not url.strip():
        raise ValueError('请输入界面皮肤仓库地址')
    raw = url.strip()
    if len(raw) > 2048 or any(ord(c) < 32 for c in raw):
        raise ValueError('界面皮肤仓库地址包含非法字符')
    clean_name = ''
    if isinstance(name, str) and name.strip():
        clean_name = name.strip()[:80]
        if '<' in clean_name or '>' in clean_name or not clean_name.isprintable():
            raise ValueError('仓库名称包含非法字符')

    # HTTPS static mirror (explicit trailing slash, not a .git repo URL, no #ref fragment)
    if raw.startswith('https://') and raw.endswith('/') and not raw.rstrip('/').endswith('.git') and '#' not in raw:
        try:
            parsed = urlsplit(raw)
            _ = parsed.port
        except ValueError as exc:
            raise ValueError('HTTPS 静态源地址格式或端口无效') from exc
        if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError('HTTPS 静态源仅支持不含凭据与查询参数的 https:// 目录地址')
        # Reject percent-encoded hostname or path traversal segments
        raw_netloc_host = parsed.netloc.rsplit('@', 1)[-1]
        if '%' in raw_netloc_host:
            raise ValueError('出于安全限制，仓库主机名包含非法或编码字符')
        raw_path_parts = [unquote(part) for part in parsed.path.split('/') if part]
        if any(part in ('.', '..') or '/' in part or '\\' in part or any(ord(c) < 32 for c in part)
               for part in raw_path_parts):
            raise ValueError('HTTPS 静态源路径包含不安全路径段')
        _validate_ssrf_hostname(parsed.hostname)
        repo_id = 'theme-repo-' + hashlib.sha256(raw.encode('utf-8')).hexdigest()[:12]
        return {
            'id': repo_id,
            'name': clean_name or parsed.hostname,
            'url': raw,
            'displayUrl': raw,
            'rawBase': raw,
            'transport': 'https-raw',
            'builtin': False,
            'enabled': bool(enabled),
        }

    # Standard Git repository (https://, ssh://, git@host:owner/repo.git, #ref:subdir, /tree/)
    git_source = parse_git_source(raw)
    if git_source.url.startswith(('https://', 'ssh://')):
        parsed_git = urlsplit(git_source.url)
        raw_netloc_host = parsed_git.netloc.rsplit('@', 1)[-1]
        if '%' in raw_netloc_host:
            raise ValueError('出于安全限制，仓库主机名包含非法或编码字符')
        if parsed_git.password is not None:
            raise ValueError('界面皮肤仓库地址不支持内嵌账号或令牌，请改用 SSH 密钥或系统凭据管理器')
        if parsed_git.scheme == 'https' and parsed_git.username is not None:
            raise ValueError('界面皮肤仓库地址不支持内嵌账号或令牌，请改用 SSH 密钥或系统凭据管理器')
        if parsed_git.scheme == 'ssh' and parsed_git.username not in (None, '', 'git'):
            raise ValueError('界面皮肤 SSH 仓库仅支持无凭据或 git@ 形式，不支持内嵌账号或令牌')
        _validate_ssrf_hostname(parsed_git.hostname or '')
    else:
        # SCP-like git@host:owner/repo.git
        _, scp_host, _ = _extract_git_host_port(git_source.url)
        _validate_ssrf_hostname(scp_host)

    canonical = git_source.url + (f'#{git_source.ref}' if git_source.ref else '') + (
        f':{git_source.subdir}' if git_source.subdir else ''
    )
    repo_id = 'theme-repo-' + hashlib.sha256(canonical.encode('utf-8')).hexdigest()[:12]
    inferred_name = clean_name
    if not inferred_name:
        tail = git_source.url.rstrip('/').rsplit('/', 1)[-1].rsplit(':', 1)[-1]
        inferred_name = tail[:-4] if tail.endswith('.git') else (tail or '自定义界面皮肤仓库')
    return {
        'id': repo_id,
        'name': inferred_name[:80],
        'url': git_source.url,
        'ref': git_source.ref,
        'subdir': git_source.subdir,
        'displayUrl': sanitize_git_url(git_source.url) + (
            f'#{git_source.ref}' if git_source.ref else ''
        ) + (f':{git_source.subdir}' if git_source.subdir else ''),
        'transport': 'git',
        'builtin': False,
        'enabled': bool(enabled),
    }


def _clean_catalog_text(value, limit: int, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError('Invalid catalog text')
    stripped = value.strip()
    if not allow_empty and not stripped:
        raise ValueError('Invalid catalog text')
    if len(stripped) > limit or (stripped and (not stripped.isprintable() or '<' in stripped or '>' in stripped)):
        raise ValueError('Invalid catalog text')
    return stripped


def validate_theme_catalog(data: dict) -> dict:
    """Strictly validate a pure-data ``umeko-theme-catalog`` JSON payload."""
    if (not isinstance(data, dict) or data.get('format') != 'umeko-theme-catalog'
            or type(data.get('version')) is not int or data['version'] != 1
            or not isinstance(data.get('themes'), list)):
        raise ValueError('无效的界面皮肤仓库目录（需要 format 为 umeko-theme-catalog、version 为 1）')
    if len(data['themes']) > MAX_CATALOG_ENTRIES:
        raise ValueError(f'皮肤仓库条目数量超过上限（{MAX_CATALOG_ENTRIES}）')

    repo_meta: dict = {}
    raw_repo = data.get('repository')
    if isinstance(raw_repo, dict):
        if raw_repo.get('name'):
            repo_meta['name'] = _clean_catalog_text(raw_repo['name'], 80)
        if raw_repo.get('description'):
            repo_meta['description'] = _clean_catalog_text(raw_repo['description'], 300, allow_empty=True)

    seen: set[str] = set()
    entries: list[dict] = []
    for row in data['themes']:
        if not isinstance(row, dict):
            raise ValueError('皮肤目录条目须为对象')
        theme_id = row.get('id')
        if not isinstance(theme_id, str) or not _ID_RE.fullmatch(theme_id) or theme_id in BASES or theme_id in seen:
            raise ValueError('皮肤条目 id 无效、重复或与内置主题冲突')
        seen.add(theme_id)

        name = _clean_catalog_text(row.get('name', ''), 48)
        base = row.get('base')
        if base not in BASES:
            raise ValueError('皮肤条目 base 无效')
        skin_version = row.get('version', row.get('skinVersion', '1.0.0'))
        if not isinstance(skin_version, str) or not _VERSION_RE.fullmatch(skin_version.strip()):
            raise ValueError('皮肤条目 version 无效')
        skin_version = skin_version.strip()

        package_path = row.get('package', row.get('download', ''))
        if package_path is None:
            package_path = ''
        if package_path:
            if not isinstance(package_path, str) or not _PACKAGE_PATH_RE.fullmatch(package_path):
                raise ValueError('皮肤条目 package 仅支持 dist/ 或 themes/ 下的纯数据 .json/.zip 路径')
            _validate_theme_repo_path(package_path)

        preview_path = row.get('preview', '')
        if preview_path is None:
            preview_path = ''
        if preview_path:
            if not isinstance(preview_path, str) or not _PREVIEW_PATH_RE.fullmatch(preview_path):
                raise ValueError('皮肤条目 preview 仅支持 preview/ 下的 PNG/JPG/WebP 路径')
            _validate_theme_repo_path(preview_path)

        raw_bytes = row.get('bytes')
        byte_size = 0
        if raw_bytes is not None:
            if type(raw_bytes) is not int or not 1 <= raw_bytes <= MAX_ZIP_BYTES:
                raise ValueError('皮肤条目 bytes 超出安全范围')
            byte_size = raw_bytes

        sha256 = row.get('sha256', '')
        if sha256 is None:
            sha256 = ''
        if sha256:
            if not isinstance(sha256, str) or not _SHA256_RE.fullmatch(sha256):
                raise ValueError('皮肤条目 sha256 格式无效')
            sha256 = sha256.lower()

        # Build a normalized pure-data preview theme object to validate colors, tokens, variants, metadata!
        probe = {
            'format': 'umeko-theme',
            'version': 2 if ('tokens' in row or 'variants' in row) else 1,
            'id': theme_id,
            'name': name,
            'base': base,
            'colors': row.get('colors') if isinstance(row.get('colors'), dict) else {},
        }
        for opt_key in ('englishName', 'author', 'description', 'tags', 'tokens', 'variants'):
            if opt_key in row and row[opt_key] is not None:
                probe[opt_key] = row[opt_key]
        probe['skinVersion'] = skin_version
        normalized = normalize_theme(probe)

        if not package_path and not row.get('colors'):
            raise ValueError('皮肤条目须提供 colors 配色定义或 package 下载路径')

        entry = {
            'id': theme_id,
            'name': normalized['name'],
            'englishName': normalized.get('englishName', ''),
            'author': normalized.get('author', ''),
            'version': skin_version,
            'description': normalized.get('description', ''),
            'base': normalized['base'],
            'colors': normalized['colors'],
            'tokens': normalized.get('tokens', {}),
            'variants': normalized.get('variants', {}),
            'tags': normalized.get('tags', []),
            'preview': preview_path,
            'package': package_path,
            'bytes': byte_size,
            'sha256': sha256,
            'inlineTheme': normalized if not package_path else None,
        }
        entries.append(entry)

    return {'version': 1, 'repository': repo_meta, 'themes': entries}


def parse_theme_catalog(path: Path) -> dict:
    if _is_link(path) or not path.is_file():
        raise ValueError('目录文件不存在')
    if path.stat().st_size > MAX_CATALOG_BYTES:
        raise ValueError('目录文件超过大小限制')
    data = json.loads(path.read_bytes().decode('utf-8-sig'))
    return validate_theme_catalog(data)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection that connects directly to pre-validated IP endpoints (prevents DNS rebinding)."""

    def __init__(self, sni_hostname: str, port: int, *, endpoints: list[tuple[int, tuple]],
                 timeout: float, context: ssl.SSLContext):
        super().__init__(sni_hostname, port, timeout=timeout, context=context)
        self._sni_hostname = sni_hostname
        self._endpoints = endpoints

    def connect(self):
        last_error: OSError | None = None
        for family, sockaddr in self._endpoints:
            raw_sock = None
            try:
                raw_sock = socket.socket(family, socket.SOCK_STREAM)
                raw_sock.settimeout(self.timeout)
                raw_sock.connect(sockaddr)
                self.sock = self._context.wrap_socket(raw_sock, server_hostname=self._sni_hostname)
                return
            except OSError as exc:
                last_error = exc
                if raw_sock is not None:
                    with suppress(OSError):
                        raw_sock.close()
        raise last_error or OSError('ECONNREFUSED')


def _sha256_file(path: Path, cancel=None) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        while True:
            if cancel is not None and cancel.is_set():
                raise InterruptedError('已取消')
            chunk = stream.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _http_proxy_for(url: str) -> str:
    with suppress(ImportError, OSError, RuntimeError, ValueError):
        from .update_proxy import system_proxy
        return system_proxy(url) or ''
    return ''


def fetch_theme_https(raw_base: str, rel_path: str, destination: Path, limit: int,
                      cancel=None, timeout: float = 45.0) -> None:
    """Strictly bounded, DNS-pinned, no-redirect, SSRF-checked HTTPS fetch for pure-data theme files."""
    if cancel is not None and cancel.is_set():
        raise InterruptedError('已取消')
    clean_rel = _validate_theme_repo_path(rel_path)
    if not isinstance(raw_base, str) or not raw_base.startswith('https://') or not raw_base.endswith('/'):
        raise ValueError('Invalid HTTPS origin')
    try:
        parsed = urlsplit(raw_base + clean_rel)
        port = parsed.port or 443
    except ValueError as exc:
        raise ValueError('Invalid HTTPS URL') from exc
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('Invalid HTTPS URL')
    if '%' in parsed.netloc.rsplit('@', 1)[-1]:
        raise ValueError('出于安全限制，仓库主机名包含非法或编码字符')
    clean_host = _validate_ssrf_hostname(parsed.hostname)

    ctx = ssl.create_default_context()
    for env_key in ('SSL_CERT_FILE', 'REQUESTS_CA_BUNDLE'):
        ca = os.environ.get(env_key)
        if ca and Path(ca).is_file():
            ctx.load_verify_locations(cafile=ca)
            break

    proxy_url = _http_proxy_for(raw_base + clean_rel)
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp = destination.parent / f'.fetch-{uuid4().hex}.tmp'
    conn = None
    try:
        if proxy_url and proxy_url.lower().startswith(('http://', 'https://')):
            # Even when proxied, reject if local DNS resolves to a forbidden loopback/metadata IP.
            try:
                _check_resolved_ssrf(clean_host, port)
            except OSError:
                pass
            proxy_parsed = urlsplit(proxy_url)
            if not proxy_parsed.hostname:
                raise OSError('PROXY')
            proxy_port = proxy_parsed.port or (443 if proxy_parsed.scheme.lower() == 'https' else 8080)
            conn = http.client.HTTPSConnection(proxy_parsed.hostname, proxy_port, timeout=timeout, context=ctx)
            tunnel_headers = {}
            if proxy_parsed.username is not None or proxy_parsed.password is not None:
                creds = f'{unquote(proxy_parsed.username or "")}:{unquote(proxy_parsed.password or "")}'.encode('utf-8')
                tunnel_headers['Proxy-Authorization'] = 'Basic ' + base64.b64encode(creds).decode('ascii')
            conn.set_tunnel(clean_host, port, headers=tunnel_headers or None)
        else:
            endpoints = _check_resolved_ssrf(clean_host, port)
            conn = _PinnedHTTPSConnection(clean_host, port, endpoints=endpoints, timeout=timeout, context=ctx)

        conn.request('GET', parsed.path, headers={'User-Agent': 'Umeko-Themes/1.0'})
        response = conn.getresponse()
        if 300 <= response.status < 400:
            raise OSError('Redirect blocked')
        if response.status == 404:
            raise _HttpNotFoundError('HTTP 404')
        if response.status != 200:
            raise OSError(f'HTTP {response.status}')

        expected_len: int | None = None
        content_len = response.getheader('Content-Length')
        if content_len is not None:
            raw_len = content_len.strip()
            if not re.fullmatch(r'\d+', raw_len):
                raise OSError('Invalid Content-Length')
            expected_len = int(raw_len)
            if expected_len > limit:
                raise OSError('Size limit exceeded')

        written = 0
        with tmp.open('wb') as target:
            while True:
                if cancel is not None and cancel.is_set():
                    raise InterruptedError('已取消')
                chunk = response.read(65536)
                if not chunk:
                    break
                written += len(chunk)
                if written > limit:
                    raise OSError('Size limit exceeded')
                target.write(chunk)
        if expected_len is not None and written != expected_len:
            raise OSError('Truncated response')
        tmp.replace(destination)
    finally:
        if conn is not None:
            with suppress(OSError):
                conn.close()
        tmp.unlink(missing_ok=True)


def _valid_raster_preview(path: Path) -> bool:
    if not path.is_file() or _is_link(path) or path.stat().st_size > MAX_PREVIEW_BYTES:
        return False
    reader = QImageReader(str(path))
    reader.setDecideFormatFromContent(True)
    size = reader.size()
    return (bytes(reader.format()) in (b'png', b'jpeg', b'webp')
            and 1 <= size.width() <= 2048 and 1 <= size.height() <= 2048
            and not reader.read().isNull())


def _builtin_catalog_entries() -> list[dict]:
    items = []
    for raw in BUILTIN_STORE_THEMES:
        norm = normalize_theme(raw)
        digest = hashlib.sha256(json.dumps(norm, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()
        items.append({
            'id': norm['id'],
            'name': norm['name'],
            'englishName': norm.get('englishName', ''),
            'author': norm.get('author', ''),
            'version': norm.get('skinVersion', '1.0.0'),
            'description': norm.get('description', ''),
            'base': norm['base'],
            'colors': norm['colors'],
            'tokens': norm.get('tokens', {}),
            'variants': norm.get('variants', {}),
            'tags': norm.get('tags', []),
            'preview': '',
            'package': '',
            'bytes': len(json.dumps(norm, ensure_ascii=False).encode('utf-8')),
            'sha256': digest,
            'inlineTheme': norm,
        })
    return items


class ThemeCatalogStore:
    """Pure-Python storage, multi-repo catalog, preview cache & installed theme assets manager."""

    def __init__(self, store):
        self.store = store
        self.directory = Path(store.directory).resolve()
        self.cache_dir = self.directory / 'theme-catalog'
        self.staging_dir = self.cache_dir / 'staging'
        self.assets_dir = self.directory / 'theme-assets'
        self.installed_file = self.cache_dir / 'installed.json'
        self._builtin_entries = _builtin_catalog_entries()
        self._remote_catalogs: dict[str, dict] = {}
        self._repo_status: dict[str, dict] = {}
        self._repositories: list[dict] = []
        self._asset_info_cache: dict[str, dict] = {}
        self._load_repositories()
        self._load_cached_remote_catalogs()
        self.sweep()

    def sweep(self):
        shutil.rmtree(self.staging_dir, ignore_errors=True)
        roots = [self.cache_dir]
        repos_root = self.cache_dir / 'repos'
        if repos_root.is_dir():
            for repo_dir in repos_root.iterdir():
                if repo_dir.is_dir() and not _is_link(repo_dir):
                    roots.append(repo_dir)
                    pv_dir = repo_dir / 'previews'
                    if pv_dir.is_dir() and not _is_link(pv_dir):
                        roots.append(pv_dir)
        for folder in roots:
            if not folder.is_dir():
                continue
            for pattern in ('tmp-*', '.fetch-*.tmp', '.pv-*.tmp', '.installed-*.tmp'):
                for path in folder.glob(pattern):
                    if path.is_dir() and not _is_link(path):
                        shutil.rmtree(path, ignore_errors=True)
                    else:
                        with suppress(OSError):
                            path.unlink(missing_ok=True)

    def _load_repositories(self):
        raw_list = self.store.data.get('themeRepositories')
        official_enabled = True
        custom: list[dict] = []
        seen = {OFFICIAL_THEME_REPO_ID}
        if isinstance(raw_list, list):
            for item in raw_list:
                if not isinstance(item, dict):
                    continue
                if item.get('id') == OFFICIAL_THEME_REPO_ID or item.get('builtin'):
                    if isinstance(item.get('enabled'), bool):
                        official_enabled = item['enabled']
                    continue
                try:
                    url = item.get('url', '')
                    if item.get('transport') == 'git':
                        if item.get('ref'):
                            url = f"{url}#{item['ref']}" + (f":{item['subdir']}" if item.get('subdir') else '')
                        elif item.get('subdir'):
                            url = f"{url}#:{item['subdir']}"
                    spec = normalize_theme_repository_spec(
                        url,
                        item.get('name', ''),
                        enabled=item.get('enabled', True) is not False,
                    )
                except ValueError:
                    continue
                if spec['id'] in seen:
                    continue
                seen.add(spec['id'])
                custom.append(spec)
        self._repositories = [{**OFFICIAL_THEME_REPO, 'enabled': official_enabled}, *custom]

    def _persist_repositories(self):
        saved = []
        for repo in self._repositories:
            if repo.get('builtin'):
                saved.append({'id': OFFICIAL_THEME_REPO_ID, 'builtin': True, 'enabled': bool(repo.get('enabled', True))})
            else:
                saved.append({k: v for k, v in repo.items() if k in (
                    'id', 'name', 'url', 'ref', 'subdir', 'displayUrl', 'rawBase', 'transport', 'enabled',
                )})
        self.store.data['themeRepositories'] = saved
        self.store.save()

    def _repo_cache_dir(self, repo_id: str) -> Path:
        return self.cache_dir / 'repos' / repo_id

    def _load_cached_remote_catalogs(self):
        for repo in self._repositories:
            if repo.get('builtin'):
                continue
            cached = self._repo_cache_dir(repo['id']) / 'catalog.json'
            if cached.is_file():
                try:
                    self._remote_catalogs[repo['id']] = parse_theme_catalog(cached)
                except (OSError, ValueError):
                    pass

    def repositories(self) -> list[dict]:
        """Return credential-free repository summaries for UI and desktop control."""
        rows = []
        for repo in self._repositories:
            rid = repo['id']
            if repo.get('builtin'):
                count = len(self._builtin_entries)
            else:
                count = len(self._remote_catalogs.get(rid, {}).get('themes', []))
            status = self._repo_status.get(rid, {})
            public = {
                'id': repo['id'],
                'name': repo['name'],
                'englishName': repo.get('englishName', repo['name']),
                'description': repo.get('description', ''),
                'displayUrl': repo.get('displayUrl', ''),
                'transport': repo.get('transport', 'builtin'),
                'builtin': bool(repo.get('builtin')),
                'enabled': bool(repo.get('enabled', True)),
                'themeCount': count,
                'lastError': status.get('error', ''),
                'lastSyncedAt': status.get('syncedAt', ''),
            }
            rows.append(public)
        return rows

    def get_repository(self, repo_id: str) -> dict | None:
        for repo in self._repositories:
            if repo['id'] == repo_id:
                return dict(repo)
        return None

    def _fetch_from_repo(self, repo: dict, rel_path: str, destination: Path, limit: int,
                         cancel=None, timeout: float = 120.0, progress=None):
        if repo.get('transport') == 'git':
            _check_git_ssrf(repo['url'])
            self.staging_dir.mkdir(parents=True, exist_ok=True)
            source = GitSource(repo['url'], repo.get('ref', ''), repo.get('subdir', ''))
            _, fetched = fetch_theme_repo_files(
                source,
                {rel_path: (destination, limit)},
                cancel=cancel,
                parent=self.staging_dir,
                timeout=timeout,
                progress=progress,
            )
            if rel_path not in fetched or not destination.is_file():
                raise FileNotFoundError(rel_path)
            return
        if repo.get('transport') == 'https-raw':
            fetch_theme_https(repo['rawBase'], rel_path, destination, limit, cancel=cancel, timeout=min(timeout, 60.0))
            return
        raise ValueError('不支持的仓库传输类型')

    def _fetch_catalog_file(self, repo: dict, dest: Path, cancel=None, progress=None) -> dict:
        if repo.get('transport') == 'git':
            _check_git_ssrf(repo['url'])
            self.staging_dir.mkdir(parents=True, exist_ok=True)
            source = GitSource(repo['url'], repo.get('ref', ''), repo.get('subdir', ''))
            with TemporaryDirectory(prefix='tmp-cat-', dir=dest.parent) as tmp:
                primary = Path(tmp) / 'catalog.json'
                fallback = Path(tmp) / 'theme-catalog.json'
                _, fetched = fetch_theme_repo_files(
                    source,
                    {'catalog.json': (primary, MAX_CATALOG_BYTES), 'theme-catalog.json': (fallback, MAX_CATALOG_BYTES)},
                    cancel=cancel,
                    parent=self.staging_dir,
                    timeout=90.0,
                    progress=progress,
                )
                chosen = primary if 'catalog.json' in fetched else (fallback if 'theme-catalog.json' in fetched else None)
                if chosen is None or not chosen.is_file():
                    raise ValueError('未能从仓库读取有效的 catalog.json 或 theme-catalog.json')
                parsed = parse_theme_catalog(chosen)
                chosen.replace(dest)
                return parsed

        # HTTPS static mirror: only fall back to theme-catalog.json on HTTP 404 (never mask TLS/500/redirect/SSRF).
        for idx, filename in enumerate(('catalog.json', 'theme-catalog.json')):
            try:
                self._fetch_from_repo(repo, filename, dest, MAX_CATALOG_BYTES, cancel=cancel, timeout=90.0, progress=progress)
                return parse_theme_catalog(dest)
            except (InterruptedError, GitInstallCancelled):
                raise
            except _HttpNotFoundError:
                dest.unlink(missing_ok=True)
                if idx == 1:
                    raise ValueError('未能从仓库读取有效的 catalog.json 或 theme-catalog.json') from None
                continue
        raise ValueError('未能从仓库读取有效的 catalog.json 或 theme-catalog.json')

    def _commit_cached_preview(self, source_file: Path, target_path: Path) -> None:
        """Re-encode/downscale a fetched preview as clean PNG and commit atomically via os.replace()."""
        target_path.parent.mkdir(parents=True, exist_ok=True)
        staging, clean_path, _ = _prepare_preview_image(source_file, target_path.parent)
        tmp = target_path.parent / f'.pv-{uuid4().hex}.png'
        try:
            reader = QImageReader(str(clean_path))
            reader.setDecideFormatFromContent(True)
            img = reader.read()
            if img.isNull() or not img.save(str(tmp), 'PNG'):
                raise ValueError('无法保存主题预览图')
            tmp.replace(target_path)
        finally:
            tmp.unlink(missing_ok=True)
            staging.cleanup()

    def _fetch_previews_for_repo(self, repo: dict, entries: list[dict], cancel=None) -> None:
        if repo.get('builtin'):
            return
        previews_dir = self._repo_cache_dir(repo['id']) / 'previews'
        previews_dir.mkdir(parents=True, exist_ok=True)
        missing: list[tuple[dict, Path]] = []
        for entry in entries:
            rel = entry.get('preview', '')
            if not rel:
                continue
            target = self._cached_preview_path(repo['id'], entry)
            if not _valid_raster_preview(target):
                missing.append((entry, target))
        if not missing:
            return
        if repo.get('transport') == 'git':
            _check_git_ssrf(repo['url'])
            self.staging_dir.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix='tmp-pv-', dir=previews_dir) as tmp:
                req_map = {}
                rel_to_targets: dict[str, list[Path]] = {}
                for entry, target in missing:
                    rel = entry['preview']
                    rel_to_targets.setdefault(rel, []).append(target)
                    if rel not in req_map:
                        ext = PurePosixPath(rel).suffix.lower()
                        req_map[rel] = (Path(tmp) / f'{len(req_map)}{ext}', MAX_PREVIEW_BYTES)
                source = GitSource(repo['url'], repo.get('ref', ''), repo.get('subdir', ''))
                try:
                    _, fetched = fetch_theme_repo_files(
                        source, req_map, cancel=cancel, parent=self.staging_dir, timeout=120.0,
                    )
                except (InterruptedError, GitInstallCancelled):
                    raise
                except (GitInstallError, OSError, ValueError):
                    return
                for rel in fetched:
                    if cancel is not None and cancel.is_set():
                        raise InterruptedError('已取消')
                    temp_file = req_map[rel][0]
                    for target in rel_to_targets[rel]:
                        with suppress(OSError, ValueError):
                            self._commit_cached_preview(temp_file, target)
            return
        for entry, target in missing:
            if cancel is not None and cancel.is_set():
                raise InterruptedError('已取消')
            try:
                with TemporaryDirectory(prefix='tmp-pv-', dir=previews_dir) as tmp:
                    temp_file = Path(tmp) / ('pv' + PurePosixPath(entry['preview']).suffix.lower())
                    self._fetch_from_repo(repo, entry['preview'], temp_file, MAX_PREVIEW_BYTES, cancel=cancel, timeout=30.0)
                    self._commit_cached_preview(temp_file, target)
            except (InterruptedError, GitInstallCancelled):
                raise
            except (OSError, ValueError):
                continue

    def _cached_preview_path(self, repo_id: str, entry: dict) -> Path:
        previews_dir = self._repo_cache_dir(repo_id) / 'previews'
        tag = (entry.get('sha256') or hashlib.sha256(entry['version'].encode('utf-8')).hexdigest())[:16]
        return previews_dir / f"{entry['id']}-{tag}.png"

    # ---- Pure-I/O worker methods (zero shared state mutation, zero Store.save()) ----

    def probe_repository(self, url: str, name: str = '', cancel=None, progress=None) -> tuple[dict, dict, str]:
        """Pure I/O: validate and fetch a repository catalog + previews without mutating in-memory state or Store."""
        spec = normalize_theme_repository_spec(url, name, enabled=True)
        cache_dir = self._repo_cache_dir(spec['id'])
        existed = cache_dir.exists()
        cache_dir.mkdir(parents=True, exist_ok=True)
        try:
            with TemporaryDirectory(prefix='tmp-add-', dir=cache_dir) as tmp:
                temp_cat = Path(tmp) / 'catalog.json'
                parsed = self._fetch_catalog_file(spec, temp_cat, cancel=cancel, progress=progress)
                if not name.strip() and parsed.get('repository', {}).get('name'):
                    spec['name'] = parsed['repository']['name']
                temp_cat.replace(cache_dir / 'catalog.json')
            self._fetch_previews_for_repo(spec, parsed['themes'], cancel=cancel)
            synced_at = datetime.now(timezone.utc).isoformat(timespec='seconds')
            return dict(spec), parsed, synced_at
        except BaseException:
            if not existed and cache_dir.is_dir():
                shutil.rmtree(cache_dir, ignore_errors=True)
            raise

    def commit_added_repository(self, spec: dict, parsed: dict, synced_at: str) -> tuple[dict, dict]:
        """Main-thread only: commit a probed repository into in-memory catalog and persist Store."""
        self._remote_catalogs[spec['id']] = parsed
        self._repo_status[spec['id']] = {'error': '', 'syncedAt': synced_at}
        existing = next((i for i, r in enumerate(self._repositories) if r['id'] == spec['id']), None)
        if existing is not None:
            self._repositories[existing] = dict(spec)
        else:
            self._repositories.append(dict(spec))
        self._persist_repositories()
        return dict(spec), parsed

    def add_repository(self, url: str, name: str = '', cancel=None, progress=None) -> tuple[dict, dict]:
        """Synchronous convenience wrapper: probe + commit a custom theme repository."""
        spec, parsed, synced_at = self.probe_repository(url, name, cancel=cancel, progress=progress)
        return self.commit_added_repository(spec, parsed, synced_at)

    def fetch_repository_snapshot(self, repo: dict, cancel=None, progress=None) -> tuple[str, dict, str]:
        """Pure I/O: refresh one repository snapshot without mutating in-memory state or Store."""
        repo_id = repo['id']
        if repo.get('builtin'):
            synced_at = datetime.now(timezone.utc).isoformat(timespec='seconds')
            return repo_id, {'version': 1, 'repository': {'name': repo['name']}, 'themes': self._builtin_entries}, synced_at
        cache_dir = self._repo_cache_dir(repo_id)
        cache_dir.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix='tmp-ref-', dir=cache_dir) as tmp:
            temp_cat = Path(tmp) / 'catalog.json'
            parsed = self._fetch_catalog_file(repo, temp_cat, cancel=cancel, progress=progress)
            temp_cat.replace(cache_dir / 'catalog.json')
        self._fetch_previews_for_repo(repo, parsed['themes'], cancel=cancel)
        synced_at = datetime.now(timezone.utc).isoformat(timespec='seconds')
        return repo_id, parsed, synced_at

    def commit_refreshed_repository(self, repo_id: str, parsed: dict | None, synced_at: str = '',
                                    error: str = '') -> bool:
        """Main-thread only: apply a refresh result only if the repo still exists."""
        if not any(r['id'] == repo_id for r in self._repositories):
            # Repo was removed while refresh was in flight; clean up any stale cache directory.
            shutil.rmtree(self._repo_cache_dir(repo_id), ignore_errors=True)
            return False
        if error:
            self._repo_status[repo_id] = {
                'error': error,
                'syncedAt': self._repo_status.get(repo_id, {}).get('syncedAt', ''),
            }
            return False
        if parsed is not None and repo_id != OFFICIAL_THEME_REPO_ID:
            self._remote_catalogs[repo_id] = parsed
        self._repo_status[repo_id] = {'error': '', 'syncedAt': synced_at}
        return True

    def toggle_repository(self, repo_id: str, enabled: bool) -> dict:
        for repo in self._repositories:
            if repo['id'] == repo_id:
                repo['enabled'] = bool(enabled)
                self._persist_repositories()
                return dict(repo)
        raise ValueError('未找到指定的界面皮肤仓库')

    def remove_repository(self, repo_id: str) -> None:
        if repo_id == OFFICIAL_THEME_REPO_ID:
            raise ValueError('不能删除官方内置界面皮肤源')
        remaining = [r for r in self._repositories if r['id'] != repo_id]
        if len(remaining) == len(self._repositories):
            raise ValueError('未找到指定的界面皮肤仓库')
        self._repositories = remaining
        self._remote_catalogs.pop(repo_id, None)
        self._repo_status.pop(repo_id, None)
        self._persist_repositories()
        shutil.rmtree(self._repo_cache_dir(repo_id), ignore_errors=True)

    def refresh_repository(self, repo_id: str, cancel=None, progress=None) -> dict:
        """Synchronous convenience wrapper: fetch + commit one repository."""
        repo = self.get_repository(repo_id)
        if repo is None:
            raise ValueError('未找到指定的界面皮肤仓库')
        try:
            _, parsed, synced_at = self.fetch_repository_snapshot(repo, cancel=cancel, progress=progress)
            self.commit_refreshed_repository(repo_id, parsed, synced_at)
            return parsed
        except (InterruptedError, GitInstallCancelled):
            raise
        except Exception as exc:
            self.commit_refreshed_repository(repo_id, None, error=str(exc) or '刷新界面皮肤仓库失败')
            raise

    def refresh_all(self, cancel=None, progress=None) -> list[str]:
        errors: list[str] = []
        for repo in [dict(r) for r in self._repositories]:
            if cancel is not None and cancel.is_set():
                raise InterruptedError('已取消')
            if not repo.get('enabled', True) or repo.get('builtin'):
                continue
            try:
                self.refresh_repository(repo['id'], cancel=cancel, progress=progress)
            except (InterruptedError, GitInstallCancelled):
                raise
            except Exception as exc:
                errors.append(f"{repo['name']}: {exc}")
        return errors

    # ---- Installed provenance & local pure-data asset cache (preview + wallpaper copy for export) ----

    def _load_installed_meta(self) -> dict[str, dict]:
        if not self.installed_file.is_file() or _is_link(self.installed_file):
            return {}
        try:
            raw = json.loads(self.installed_file.read_text(encoding='utf-8'))
            return raw if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_installed_meta(self, mapping: dict[str, dict]) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.cache_dir / f'.installed-{uuid4().hex}.tmp'
        try:
            tmp.write_text(json.dumps(mapping, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            tmp.replace(self.installed_file)
        finally:
            tmp.unlink(missing_ok=True)

    def record_installed(self, theme_id: str, *, repo_id: str, version: str, sha256: str = '') -> None:
        meta = self._load_installed_meta()
        meta[theme_id] = {
            'repoId': repo_id,
            'version': version,
            'sha256': sha256,
            'installedAt': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        }
        self._save_installed_meta(meta)

    def forget_installed(self, theme_id: str) -> None:
        meta = self._load_installed_meta()
        if theme_id in meta:
            del meta[theme_id]
            self._save_installed_meta(meta)

    def _theme_asset_folder(self, theme_id: str) -> Path:
        if not _ID_RE.fullmatch(theme_id):
            raise ValueError('无效的主题 ID')
        target = (self.assets_dir / theme_id).resolve()
        if not target.is_relative_to(self.assets_dir.resolve()):
            raise ValueError('不安全的主题资产路径')
        return target

    def save_theme_assets(self, theme_id: str, *, preview_source: Path | None = None,
                          wallpaper_source: Path | None = None,
                          wallpaper_config: dict | None = None,
                          replace: bool = True) -> None:
        folder = self._theme_asset_folder(theme_id)
        self._asset_info_cache.pop(theme_id, None)
        has_preview = preview_source is not None and preview_source.is_file() and not _is_link(preview_source)
        has_wallpaper = wallpaper_source is not None and wallpaper_source.is_file() and not _is_link(wallpaper_source)
        if replace and not has_preview and not has_wallpaper:
            shutil.rmtree(folder, ignore_errors=True)
            return
        folder.mkdir(parents=True, exist_ok=True)
        if replace or has_preview:
            for old in folder.glob('preview.*'):
                old.unlink(missing_ok=True)
            if has_preview:
                ext = preview_source.suffix.lower()
                if ext in IMAGE_SUFFIXES:
                    tmp = folder / f'.pv-{uuid4().hex}.tmp'
                    try:
                        shutil.copyfile(preview_source, tmp)
                        tmp.replace(folder / f'preview{ext}')
                    finally:
                        tmp.unlink(missing_ok=True)
        if replace or has_wallpaper:
            for old in folder.glob('wallpaper.*'):
                old.unlink(missing_ok=True)
            (folder / 'wallpaper.json').unlink(missing_ok=True)
            if has_wallpaper:
                ext = wallpaper_source.suffix.lower()
                if ext in IMAGE_SUFFIXES:
                    tmp = folder / f'.wp-{uuid4().hex}.tmp'
                    try:
                        shutil.copyfile(wallpaper_source, tmp)
                        tmp.replace(folder / f'wallpaper{ext}')
                    finally:
                        tmp.unlink(missing_ok=True)
                    if isinstance(wallpaper_config, dict):
                        clean_cfg = {k: v for k, v in wallpaper_config.items() if k in WALLPAPER_DEFAULTS}
                        validate_options(clean_cfg)
                        cfg_tmp = folder / f'.wpcfg-{uuid4().hex}.tmp'
                        try:
                            cfg_tmp.write_text(
                                json.dumps(clean_cfg, ensure_ascii=False, indent=2) + '\n', encoding='utf-8',
                            )
                            cfg_tmp.replace(folder / 'wallpaper.json')
                        finally:
                            cfg_tmp.unlink(missing_ok=True)

    def remove_theme_assets(self, theme_id: str) -> None:
        self._asset_info_cache.pop(theme_id, None)
        try:
            folder = self._theme_asset_folder(theme_id)
        except ValueError:
            return
        shutil.rmtree(folder, ignore_errors=True)

    def theme_asset_info(self, theme_id: str) -> dict:
        cached = self._asset_info_cache.get(theme_id)
        if cached is not None:
            return dict(cached)
        try:
            folder = self._theme_asset_folder(theme_id)
        except ValueError:
            return {'previewPath': None, 'previewUrl': '', 'wallpaperPath': None, 'wallpaperConfig': None}
        preview_path = None
        wallpaper_path = None
        wallpaper_config = None
        if folder.is_dir() and not _is_link(folder):
            for ext in ('.png', '.jpg', '.jpeg', '.webp'):
                cand = folder / f'preview{ext}'
                if cand.is_file() and not _is_link(cand):
                    preview_path = cand
                    break
            for ext in ('.png', '.jpg', '.jpeg', '.webp'):
                cand = folder / f'wallpaper{ext}'
                if cand.is_file() and not _is_link(cand):
                    wallpaper_path = cand
                    break
            cfg_file = folder / 'wallpaper.json'
            if wallpaper_path is not None and cfg_file.is_file() and not _is_link(cfg_file):
                with suppress(OSError, ValueError):
                    raw = json.loads(cfg_file.read_text(encoding='utf-8'))
                    if isinstance(raw, dict):
                        validate_options(raw)
                        wallpaper_config = raw
        info = {
            'previewPath': preview_path,
            'previewUrl': QUrl.fromLocalFile(str(preview_path)).toString() if preview_path else '',
            'wallpaperPath': wallpaper_path,
            'wallpaperConfig': wallpaper_config,
        }
        self._asset_info_cache[theme_id] = info
        return dict(info)

    # ---- Browsing & installing ----

    def _entries_for_repo(self, repo: dict) -> list[dict]:
        if repo.get('builtin'):
            return list(self._builtin_entries)
        return list(self._remote_catalogs.get(repo['id'], {}).get('themes', []))

    def get_repo_and_entry(self, repo_id: str, theme_id: str) -> tuple[dict, dict]:
        repo = self.get_repository(repo_id)
        if repo is None:
            raise ValueError('未找到指定的界面皮肤仓库')
        entry = next((row for row in self._entries_for_repo(repo) if row['id'] == theme_id), None)
        if entry is None:
            raise ValueError('未在指定仓库中找到该界面皮肤')
        return repo, dict(entry)

    def list_catalog_items(self, installed_themes: list[dict], active_theme_id: str,
                           repo_id: str = '') -> list[dict]:
        installed_map = {row['id']: row for row in installed_themes if isinstance(row, dict) and row.get('id')}
        prov_map = self._load_installed_meta()
        items: list[dict] = []
        for repo in self._repositories:
            if repo_id:
                if repo['id'] != repo_id:
                    continue
            elif not repo.get('enabled', True):
                continue
            for entry in self._entries_for_repo(repo):
                tid = entry['id']
                custom_key = 'custom:' + tid
                installed_row = installed_map.get(tid) or installed_map.get(custom_key)
                prov = prov_map.get(tid, {})
                prov_repo = prov.get('repoId', '')
                # Only treat a skin as installed/active/updatable for the repo that owns it
                # (or legacy installs with no recorded repoId); prevents cross-repo ID collisions.
                owned_by_repo = installed_row is not None and (not prov_repo or prov_repo == repo['id'])
                installed = owned_by_repo
                active = owned_by_repo and active_theme_id == custom_key
                installed_version = (prov.get('version') or (installed_row.get('skinVersion', '') if installed_row else '')) if owned_by_repo else ''
                installed_sha = prov.get('sha256', '') if owned_by_repo else ''
                update_available = False
                if owned_by_repo and prov_repo == repo['id']:
                    if installed_version and entry['version'] and installed_version != entry['version']:
                        update_available = True
                    elif installed_sha and entry.get('sha256') and installed_sha != entry['sha256']:
                        update_available = True

                preview_url = ''
                if entry.get('preview'):
                    cached_pv = self._cached_preview_path(repo['id'], entry)
                    if cached_pv.is_file() and not _is_link(cached_pv):
                        preview_url = QUrl.fromLocalFile(str(cached_pv)).toString()
                if not preview_url and owned_by_repo:
                    preview_url = self.theme_asset_info(tid)['previewUrl']

                palette = resolve_theme_palette(entry['base'], entry['colors'])
                variants = entry.get('variants') or {}
                items.append({
                    'key': f"{repo['id']}:{tid}",
                    'id': tid,
                    'customId': custom_key,
                    'repoId': repo['id'],
                    'repoName': repo['name'],
                    'repoEnglishName': repo.get('englishName', repo['name']),
                    'repoBuiltin': bool(repo.get('builtin')),
                    'name': entry['name'],
                    'englishName': entry.get('englishName', ''),
                    'author': entry.get('author', ''),
                    'version': entry['version'],
                    'installedVersion': installed_version,
                    'description': entry.get('description', ''),
                    'base': entry['base'],
                    'isDark': entry['base'] == 'dark',
                    'hasVariants': bool(variants.get('light') and variants.get('dark')),
                    'colors': entry['colors'],
                    'palette': palette,
                    'tokens': entry.get('tokens', {}),
                    'tags': entry.get('tags', []),
                    'previewUrl': preview_url,
                    'bytes': entry.get('bytes', 0),
                    'sha256': entry.get('sha256', ''),
                    'installed': installed,
                    'active': active,
                    'updateAvailable': update_available,
                })
        return items

    def prepare_install_entry(self, repo: dict, entry: dict, cancel=None, progress=None) -> dict:
        """Pure I/O: download (if remote) and validate a pure-data skin package from immutable repo/entry snapshots."""
        theme_id = entry['id']
        # Inline / builtin theme
        if not entry.get('package'):
            theme = normalize_theme(entry['inlineTheme'])
            preview_staged = None
            if entry.get('preview'):
                cached_pv = self._cached_preview_path(repo['id'], entry)
                if not _valid_raster_preview(cached_pv):
                    self._fetch_previews_for_repo(repo, [entry], cancel=cancel)
                if _valid_raster_preview(cached_pv):
                    preview_staged = _prepare_preview_image(cached_pv, self.staging_dir)
            return {
                'theme': theme,
                'wallpaper': None,
                'wallpaper_config': None,
                'preview': preview_staged,
                'repo_id': repo['id'],
                'version': entry['version'],
                'sha256': entry.get('sha256', ''),
            }

        # Remote .json or .zip package
        pkg_rel = entry['package']
        suffix = PurePosixPath(pkg_rel).suffix.lower()
        limit = MAX_JSON_BYTES if suffix == '.json' else MAX_ZIP_BYTES
        if entry.get('bytes'):
            limit = min(limit, entry['bytes'])
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix='tmp-pkg-', dir=self.staging_dir) as tmp:
            pkg_file = Path(tmp) / f'skin{suffix}'
            self._fetch_from_repo(repo, pkg_rel, pkg_file, limit, cancel=cancel, timeout=180.0, progress=progress)
            if cancel is not None and cancel.is_set():
                raise InterruptedError('安装已取消')
            if entry.get('bytes') and pkg_file.stat().st_size != entry['bytes']:
                raise ValueError('皮肤包大小与目录声明不一致')
            actual_sha = _sha256_file(pkg_file, cancel=cancel)
            if entry.get('sha256') and actual_sha != entry['sha256']:
                raise ValueError('皮肤包 SHA-256 校验失败')

            if suffix == '.json':
                theme = read_theme(pkg_file)
                if theme['id'] != theme_id:
                    raise ValueError('皮肤包内 id 与目录条目不一致')
                if not theme.get('skinVersion') and entry.get('version'):
                    theme['skinVersion'] = entry['version']
                preview_staged = None
                if entry.get('preview'):
                    cached_pv = self._cached_preview_path(repo['id'], entry)
                    if not _valid_raster_preview(cached_pv):
                        self._fetch_previews_for_repo(repo, [entry], cancel=cancel)
                    if _valid_raster_preview(cached_pv):
                        preview_staged = _prepare_preview_image(cached_pv, self.staging_dir)
                return {
                    'theme': theme,
                    'wallpaper': None,
                    'wallpaper_config': None,
                    'preview': preview_staged,
                    'repo_id': repo['id'],
                    'version': entry['version'],
                    'sha256': actual_sha,
                }

            unpacked = unpack_theme_package(pkg_file, self.staging_dir)
            if unpacked['theme']['id'] != theme_id:
                if unpacked['preview']:
                    unpacked['preview'][0].cleanup()
                if unpacked['wallpaper']:
                    unpacked['wallpaper'][0].cleanup()
                raise ValueError('皮肤 ZIP 内 id 与目录条目不一致')
            if not unpacked['theme'].get('skinVersion') and entry.get('version'):
                unpacked['theme']['skinVersion'] = entry['version']
            if unpacked['preview'] is None and entry.get('preview'):
                cached_pv = self._cached_preview_path(repo['id'], entry)
                if not _valid_raster_preview(cached_pv):
                    self._fetch_previews_for_repo(repo, [entry], cancel=cancel)
                if _valid_raster_preview(cached_pv):
                    unpacked['preview'] = _prepare_preview_image(cached_pv, self.staging_dir)
            return {
                **unpacked,
                'repo_id': repo['id'],
                'version': entry['version'],
                'sha256': actual_sha,
            }

    def prepare_install(self, repo_id: str, theme_id: str, cancel=None, progress=None) -> dict:
        """Download (if remote) and validate a pure-data skin package from a catalog repo."""
        repo, entry = self.get_repo_and_entry(repo_id, theme_id)
        return self.prepare_install_entry(repo, entry, cancel=cancel, progress=progress)


class ThemeMarketplace(QObject):
    """Qt-facing controller for the Frontend Interface Skin Marketplace & Multi-Repo Sources."""

    changed = Signal()
    storeRequested = Signal()
    _workerFinished = Signal(object)

    def __init__(self, controller):
        super().__init__(controller)
        self._controller = controller
        self.catalog = ThemeCatalogStore(controller.store)
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix='theme-marketplace')
        self._closed = False
        self._loading = False
        self._repo_busy = False
        self._installing_key = ''
        self._error = ''
        self._status = ''
        self._repo_error = ''
        self._cancel = Event()
        self._install_callbacks: dict[str, object] = {}
        self._workerFinished.connect(self._on_worker_finished, Qt.QueuedConnection)

    def close(self):
        self._closed = True
        self._cancel.set()
        self._executor.shutdown(wait=False, cancel_futures=True)

    def sync_state(self):
        if not self._closed:
            self.changed.emit()

    @Property('QVariantMap', notify=changed)
    def state(self):
        installed = self._controller.customThemes
        active = self._controller.store.data.get('theme', 'white')
        items = self.catalog.list_catalog_items(installed, active)
        return {
            'repositories': self.catalog.repositories(),
            'items': items,
            'loading': self._loading,
            'busy': self._loading or self._repo_busy or bool(self._installing_key),
            'repoBusy': self._repo_busy,
            'installingKey': self._installing_key,
            'error': self._error,
            'status': self._status,
            'repoError': self._repo_error,
        }

    @Slot()
    def openStore(self):
        self.changed.emit()
        self.storeRequested.emit()

    @Slot()
    def clearRepoError(self):
        if self._repo_error:
            self._repo_error = ''
            self.changed.emit()

    @Slot(str)
    def refreshCatalog(self, repo_id=''):
        if self._closed or self._loading:
            return
        if repo_id:
            target = self.catalog.get_repository(repo_id)
            if target is None:
                self._error = '未找到指定的界面皮肤仓库'
                self.changed.emit()
                return
            snapshots = [target]
        else:
            snapshots = [dict(r) for r in self.catalog._repositories if r.get('enabled', True) and not r.get('builtin')]
        self._loading = True
        self._error = ''
        self._status = '正在刷新界面皮肤目录…'
        self.changed.emit()
        cancel = self._cancel

        def work():
            results = []
            for snap in snapshots:
                if cancel.is_set():
                    raise InterruptedError('已取消')
                try:
                    rid, parsed, synced_at = self.catalog.fetch_repository_snapshot(snap, cancel=cancel)
                    results.append((rid, snap['name'], parsed, synced_at, ''))
                except (InterruptedError, GitInstallCancelled):
                    raise
                except Exception as exc:
                    results.append((snap['id'], snap['name'], None, '', str(exc) or '刷新界面皮肤仓库失败'))
            return results

        fut = self._executor.submit(work)
        fut.add_done_callback(lambda f: self._emit_done(('refresh', repo_id, f)))

    @Slot(str, str)
    def addRepository(self, name, url):
        if self._closed or self._repo_busy:
            return
        self._repo_busy = True
        self._repo_error = ''
        self._status = '正在验证并接入界面皮肤仓库…'
        self.changed.emit()
        cancel = self._cancel

        def work():
            return self.catalog.probe_repository(url, name, cancel=cancel)

        fut = self._executor.submit(work)
        fut.add_done_callback(lambda f: self._emit_done(('add_repo', '', f)))

    @Slot(str, bool)
    def toggleRepository(self, repo_id, enabled):
        if self._closed or self._repo_busy:
            return
        try:
            self.catalog.toggle_repository(repo_id, enabled)
            self._repo_error = ''
            self._status = ''
        except ValueError as exc:
            self._repo_error = str(exc)
        self.changed.emit()

    @Slot(str)
    def removeRepository(self, repo_id):
        if self._closed or self._repo_busy or self._loading or self._installing_key:
            return
        try:
            self.catalog.remove_repository(repo_id)
            self._repo_error = ''
            self._status = '已移除皮肤仓库'
        except ValueError as exc:
            self._repo_error = str(exc)
        self.changed.emit()

    @Slot(str, str)
    def installTheme(self, repo_id, theme_id):
        if self._closed or self._installing_key:
            return
        try:
            self.start_install(repo_id, theme_id, completed=None)
        except ValueError as exc:
            self._error = str(exc)
            self.changed.emit()

    def start_install(self, repo_id: str, theme_id: str, completed=None) -> str:
        if self._closed or self._installing_key:
            raise ValueError('已有界面皮肤正在安装中，请稍候')
        repo, entry = self.catalog.get_repo_and_entry(repo_id, theme_id)
        key = f'{repo_id}:{theme_id}'
        self._installing_key = key
        self._error = ''
        self._status = '正在安装界面皮肤…'
        if completed is not None:
            self._install_callbacks[key] = completed
        self.changed.emit()
        cancel = self._cancel

        def work():
            return self.catalog.prepare_install_entry(repo, entry, cancel=cancel)

        fut = self._executor.submit(work)
        fut.add_done_callback(lambda f: self._emit_done(('install', key, f)))
        return key

    @Slot(str, result=bool)
    def applyTheme(self, theme_id):
        target = theme_id if theme_id.startswith('custom:') or theme_id in BASES else 'custom:' + theme_id
        self._controller.setTheme(target)
        ok = self._controller.store.data.get('theme') == target
        if ok:
            self._status = ''
            self.changed.emit()
        return ok

    @Slot(str)
    def uninstallTheme(self, theme_id):
        target = theme_id if theme_id.startswith('custom:') else 'custom:' + theme_id
        self._controller.removeTheme(target)
        self._status = '已卸载界面皮肤'
        self.changed.emit()

    @Slot(str, str, result=bool)
    def exportTheme(self, theme_id, destination_url):
        return self._controller.exportTheme(theme_id, destination_url)

    def _emit_done(self, payload):
        if self._closed:
            # Clean up any staged temp directories if closed before dispatch
            kind, _key, future = payload
            if kind == 'install' and not future.cancelled() and future.exception() is None:
                staged = future.result()
                if isinstance(staged, dict):
                    if staged.get('preview'):
                        staged['preview'][0].cleanup()
                    if staged.get('wallpaper'):
                        staged['wallpaper'][0].cleanup()
            return
        with suppress(RuntimeError):
            self._workerFinished.emit(payload)

    def _on_worker_finished(self, payload):
        kind, key, future = payload
        if self._closed:
            if kind == 'install' and not future.cancelled() and future.exception() is None:
                staged = future.result()
                if isinstance(staged, dict):
                    if staged.get('preview'):
                        staged['preview'][0].cleanup()
                    if staged.get('wallpaper'):
                        staged['wallpaper'][0].cleanup()
            return

        if kind == 'refresh':
            self._loading = False
            try:
                results = future.result()
                errors = []
                for rid, rname, parsed, synced_at, err in results:
                    self.catalog.commit_refreshed_repository(rid, parsed, synced_at, err)
                    if err:
                        errors.append(f'{rname}: {err}')
                if errors:
                    self._error = '；'.join(errors)
                    self._status = ''
                else:
                    self._error = ''
                    self._status = ''
            except (InterruptedError, GitInstallCancelled):
                self._status = ''
            except Exception as exc:
                self._error = str(exc) or '刷新界面皮肤目录失败'
                self._status = ''
            self.changed.emit()
            return

        if kind == 'add_repo':
            self._repo_busy = False
            try:
                spec, parsed, synced_at = future.result()
                spec, _ = self.catalog.commit_added_repository(spec, parsed, synced_at)
                self._repo_error = ''
                self._status = f"已接入皮肤仓库：{spec['name']}"
                self._controller.toast.emit(self._status)
            except (InterruptedError, GitInstallCancelled):
                self._status = ''
            except Exception as exc:
                self._repo_error = str(exc) or '界面皮肤仓库校验失败'
                self._status = ''
            self.changed.emit()
            return

        if kind == 'install':
            callback = self._install_callbacks.pop(key, None)
            try:
                staged = future.result()
            except Exception as exc:
                self._installing_key = ''
                err = str(exc) or '安装界面皮肤失败'
                self._error = err
                self._status = ''
                self._controller.toast.emit('界面皮肤安装失败：' + err)
                if callable(callback):
                    callback(err)
                self.changed.emit()
                return
            self._commit_staged_install(staged, callback)

    def _commit_staged_install(self, staged: dict, callback=None):
        theme = staged['theme']
        preview = staged.get('preview')
        wallpaper = staged.get('wallpaper')
        wallpaper_config = staged.get('wallpaper_config')
        had_wallpaper = wallpaper is not None

        def cleanup_staged():
            if preview is not None:
                preview[0].cleanup()
            if staged.get('wallpaper') is not None:
                staged['wallpaper'][0].cleanup()

        def finish_commit(error):
            try:
                self._installing_key = ''
                if error:
                    self._error = error
                    self._status = ''
                    self._controller.toast.emit('界面皮肤安装失败：' + error)
                else:
                    wp_source = None
                    if had_wallpaper:
                        stored_wp = self._controller.chatWallpaper._stored()
                        if stored_wp.get('asset'):
                            cand = self._controller.chatWallpaper._directory / stored_wp['asset']
                            if cand.is_file():
                                wp_source = cand
                    self.catalog.save_theme_assets(
                        theme['id'],
                        preview_source=preview[1] if preview is not None else None,
                        wallpaper_source=wp_source,
                        wallpaper_config=wallpaper_config if wp_source is not None else None,
                        replace=True,
                    )
                    self.catalog.record_installed(
                        theme['id'],
                        repo_id=staged['repo_id'],
                        version=staged['version'],
                        sha256=staged.get('sha256', ''),
                    )
                    self._error = ''
                    self._status = f"已安装并应用「{theme['name']}」"
                    self._controller.changed.emit()
                    self._controller.toast.emit(self._status)
                if callable(callback):
                    callback(error)
                self.changed.emit()
            finally:
                cleanup_staged()

        if had_wallpaper:
            wp_tuple = wallpaper
            staged['wallpaper'] = None

            def prepare(_directory):
                return wp_tuple, wallpaper_config, theme

            try:
                self._controller.chatWallpaper.prepare_replacement(
                    prepare, finish_commit, self._controller._theme_config,
                )
            except Exception as exc:
                wp_tuple[0].cleanup()
                finish_commit(str(exc))
            return

        # Pure-data JSON or JSON+preview install (does not disturb current wallpaper)
        previous = dict(self._controller.store.data)
        try:
            self._controller.store.data.update(self._controller._theme_config(theme))
            self._controller.store.save()
        except (OSError, ValueError, RuntimeError) as exc:
            self._controller.store.data = previous
            finish_commit(str(exc))
            return
        finish_commit(None)
