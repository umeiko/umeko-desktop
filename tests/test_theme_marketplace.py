"""Comprehensive tests for Issue #536: Frontend Interface Skin Marketplace,
multi-repo Git sources, export/import round-trip, extended pure-data tokens,
thread-safety, SSRF/DNS-pinning, and strict pure-data security boundaries.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import threading
from threading import Event
import unittest
from unittest.mock import MagicMock, patch
from zipfile import ZipFile, ZipInfo

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import git_install
from app.storage import Store
from app.theme_catalog import (
    BUILTIN_STORE_THEMES,
    OFFICIAL_THEME_REPO_ID,
    ThemeCatalogStore,
    _PinnedHTTPSConnection,
    _check_git_ssrf,
    _check_resolved_ssrf,
    fetch_theme_https,
    normalize_theme_repository_spec,
    validate_theme_catalog,
)
from app.theme_packages import (
    export_theme_package,
    unpack_theme_package,
)
from app.themes import (
    contrast_ratio,
    normalize_theme,
    read_theme,
    resolve_theme_palette,
)
from app.window_chrome import NativeWindowChrome


def _git(*args):
    return subprocess.run(
        ['git', *args],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    ).stdout.decode('utf-8', 'replace')


def _make_png(path: Path, width: int = 80, height: int = 60, color: int = 0xFF336699) -> Path:
    image = QImage(width, height, QImage.Format_ARGB32)
    image.fill(color)
    assert image.save(str(path), 'PNG')
    return path


def _zip_bytes(entries: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with ZipFile(buf, 'w') as archive:
        for name, payload in entries.items():
            archive.writestr(name, payload.encode('utf-8') if isinstance(payload, str) else payload)
    return buf.getvalue()


class PureDataThemeSecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='umeko-theme-sec-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.base_theme = {
            'format': 'umeko-theme',
            'version': 1,
            'id': 'safe-skin',
            'name': 'Safe Skin',
            'base': 'dark',
            'colors': {'bg': '#151922', 'ink': '#EEF2F8'},
        }
        self.png_path = _make_png(self.root / 'sample.png')
        self.png_bytes = self.png_path.read_bytes()

    def test_builtin_curated_skins_pass_schema_and_wcag_contrast(self):
        self.assertGreaterEqual(len(BUILTIN_STORE_THEMES), 6)
        seen_ids = set()
        for raw in BUILTIN_STORE_THEMES:
            item = normalize_theme(raw)
            self.assertNotIn(item['id'], seen_ids)
            seen_ids.add(item['id'])
            for variant in [None, *list(item.get('variants', {}).keys())]:
                pal = resolve_theme_palette(item['base'], item['colors'], item.get('variants'), variant or '')
                for fg, bg in (
                    ('ink', 'bg'), ('ink', 'surface'), ('ink', 'userBubble'),
                    ('muted', 'bg'), ('buttonText', 'button'),
                    ('selectionText', 'selectionBg'), ('accent', 'surface'),
                ):
                    ratio = contrast_ratio(pal[fg], pal[bg])
                    self.assertGreaterEqual(ratio, 4.5, f"{item['id']} ({variant}): {fg}/{bg} = {ratio:.2f}")

    def test_legacy_flat_theme_roundtrips_without_extra_fields(self):
        legacy = {
            'format': 'umeko-theme',
            'version': 1,
            'id': 'legacy-15',
            'name': 'Legacy Flat',
            'base': 'white',
            'colors': {
                'bg': '#FFFFFF', 'sidebar': '#F5F7FA', 'surface': '#FFFFFF',
                'userBubble': '#EEF3FF', 'hover': '#E7EEFF', 'line': '#DCE4F0',
                'ink': '#162033', 'muted': '#5E6B80', 'accent': '#2458D6',
                'accentBg': '#EAF0FF', 'selectionBg': '#2458D6',
                'selectionText': '#FFFFFF', 'button': '#2458D6',
                'buttonText': '#FFFFFF', 'danger': '#C62828',
            },
        }
        normalized = normalize_theme(legacy)
        self.assertEqual(normalized, legacy)
        self.assertNotIn('tokens', normalized)
        self.assertNotIn('variants', normalized)

    def test_extended_tokens_and_metadata_validation_and_bounds(self):
        extended = {
            **self.base_theme,
            'version': 2,
            'englishName': 'Safe Skin',
            'author': 'Design Team',
            'meta': {'version': '1.2.3', 'description': 'Pure data skin', 'tags': ['dark', 'compact']},
            'preview': 'preview.png',
            'tokens': {
                'radiusScale': 1.25,
                'cardRadius': 16,
                'controlRadius': 10,
                'sidebarOpacity': 0.92,
                'surfaceStyle': 'tinted',
                'density': 'compact',
                'fontFamily': 'Segoe UI',
            },
            'variants': {
                'light': {'bg': '#F8FAFC', 'ink': '#0F172A'},
                'dark': {'bg': '#0F172A', 'ink': '#F8FAFC'},
            },
        }
        norm = normalize_theme(extended)
        self.assertEqual(norm['skinVersion'], '1.2.3')
        self.assertEqual(norm['author'], 'Design Team')
        self.assertEqual(norm['preview'], 'preview.png')
        self.assertEqual(norm['tokens']['radiusScale'], 1.25)
        self.assertEqual(norm['tokens']['surfaceStyle'], 'tinted')
        self.assertEqual(norm['tokens']['density'], 'compact')
        self.assertEqual(norm['tokens']['fontFamily'], 'Segoe UI')
        self.assertEqual(set(norm['variants'].keys()), {'light', 'dark'})
        self.assertEqual(normalize_theme(norm), norm)

        # Out-of-range / invalid tokens, single-variant trap, & dangerous fields must be rejected
        bad_cases = [
            {'tokens': {'radiusScale': 0.49}},
            {'tokens': {'radiusScale': 1.61}},
            {'tokens': {'radiusScale': float('nan')}},
            {'tokens': {'radiusScale': float('inf')}},
            {'tokens': {'radiusScale': True}},
            {'tokens': {'cardRadius': 3}},
            {'tokens': {'cardRadius': 25}},
            {'tokens': {'controlRadius': 2}},
            {'tokens': {'controlRadius': 21}},
            {'tokens': {'sidebarOpacity': 0.5}},
            {'tokens': {'sidebarOpacity': 1.05}},
            {'tokens': {'surfaceStyle': 'glass-shader'}},
            {'tokens': {'density': 'ultra-tiny'}},
            {'tokens': {'fontFamily': 'http://evil.invalid/font.ttf'}},
            {'tokens': {'fontFamily': 'Arial; import QtQuick'}},
            {'tokens': {'unknownToken': 1}},
            {'preview': '../escape.png'},
            {'preview': 'https://evil.invalid/p.png'},
            {'preview': 'evil.qml'},
            {'variants': {'neon': {'bg': '#000000'}}},
            {'variants': {'light': {'bg': '#FFFFFF'}}},  # Single variant rejected (I4)
            {'variants': {'dark': {'bg': '#000000'}}},   # Single variant rejected (I4)
            {'variants': {'light': {}, 'dark': {'bg': '#000000'}}},  # Empty variant rejected (I4)
            {'variants': {'light': {'bg': '#FFFFFF'}, 'dark': {'bg': 'red'}}},
            {'qml': 'Item {}'},
            {'script': 'alert(1)'},
            {'author': '<script>x</script>'},
        ]
        for patch_data in bad_cases:
            with self.subTest(patch=patch_data), self.assertRaises(ValueError):
                normalize_theme({**self.base_theme, **patch_data})

    def test_zip_rejects_scripts_executables_symlinks_traversal_and_zip_bombs(self):
        for bad_name in ('inject.qml', 'hook.js', 'evil.py', 'run.sh', 'payload.exe', 'index.html', 'vec.svg'):
            bundle = self.root / f'bad-{bad_name}.zip'
            bundle.write_bytes(_zip_bytes({
                'skin.umeko-theme.json': json.dumps(self.base_theme),
                bad_name: 'console.log("nope")',
            }))
            with self.subTest(bad_name=bad_name), self.assertRaises(ValueError):
                unpack_theme_package(bundle, self.root / 'stage')

        for bad_path in ('../evil.png', 'sub/preview.png', 'a\\b.png', 'C:evil.png'):
            bundle = self.root / 'traversal.zip'
            bundle.write_bytes(_zip_bytes({
                'skin.umeko-theme.json': json.dumps(self.base_theme),
                bad_path: self.png_bytes,
            }))
            with self.subTest(bad_path=bad_path), self.assertRaises(ValueError):
                unpack_theme_package(bundle, self.root / 'stage')

        sym_bundle = self.root / 'symlink.zip'
        with ZipFile(sym_bundle, 'w') as archive:
            archive.writestr('skin.umeko-theme.json', json.dumps(self.base_theme))
            info = ZipInfo('preview.png')
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, '/etc/passwd')
        with self.assertRaises(ValueError):
            unpack_theme_package(sym_bundle, self.root / 'stage')

        many_bundle = self.root / 'many.zip'
        with ZipFile(many_bundle, 'w') as archive:
            archive.writestr('skin.umeko-theme.json', json.dumps(self.base_theme))
            for idx in range(6):
                archive.writestr(f'img{idx}.png', self.png_bytes)
        with self.assertRaises(ValueError):
            unpack_theme_package(many_bundle, self.root / 'stage')

        bomb_bundle = self.root / 'bomb.zip'
        with ZipFile(bomb_bundle, 'w') as archive:
            archive.writestr('skin.umeko-theme.json', json.dumps(self.base_theme))
            archive.writestr('preview.png', self.png_bytes)
        with patch('app.theme_packages.MAX_ZIP_BYTES', 50):
            with self.assertRaises(ValueError):
                unpack_theme_package(bomb_bundle, self.root / 'stage')

        big_png = _make_png(self.root / 'big.png', 2049, 10)
        big_bundle = self.root / 'big-preview.zip'
        big_bundle.write_bytes(_zip_bytes({
            'skin.umeko-theme.json': json.dumps({**self.base_theme, 'preview': 'preview.png'}),
            'preview.png': big_png.read_bytes(),
        }))
        with self.assertRaises(ValueError):
            unpack_theme_package(big_bundle, self.root / 'stage')

        huge_json = self.root / 'huge.umeko-theme.json'
        huge_json.write_bytes(b' ' * 65537)
        with self.assertRaises(ValueError):
            read_theme(huge_json)

    def test_unsafe_git_credentials_ssrf_and_non_canonical_ips_rejected(self):
        bad_urls = (
            '',
            'http://example.com/themes.git',
            'http://example.com/themes/',
            'file:///etc/passwd',
            'file:///C:/repo',
            'C:\\local\\repo',
            'ext::sh -c evil',
            'javascript:alert(1)',
            'git@-oProxyCommand=calc:org/repo.git',
            'ssh://-oProxyCommand=calc@host/org/repo.git',
            'https://example.com/org/repo.git#main:../escape',
            'https://example.com/org/repo.git#main:.git',
            # B2: Embedded credentials rejected on BOTH https-raw and git transports!
            'https://user:secret@git.example.com/team/themes.git',
            'https://token@git.example.com/team/themes.git',
            'ssh://user:pass@git.example.com/team/themes.git',
            'ssh://alice@git.example.com/team/themes.git',
            'https://user:pass@example.com/themes/',
            'https://example.com/themes/?token=1',
            # B3: SSRF on https-raw AND git-transport URLs (without trailing slash)
            'https://localhost/themes/',
            'https://localhost/team/themes.git',
            'https://sub.localhost/team/themes.git',
            'https://127.0.0.1/themes/',
            'https://127.0.0.1:8443/internal',
            'ssh://127.0.0.1/team/themes.git',
            'git@127.0.0.1:team/themes.git',
            'https://169.254.169.254/latest/meta-data',
            'https://169.254.169.254/latest/meta-data/',
            'https://100.100.100.200/latest/meta-data',
            'https://[fd00:ec2::254]/latest/meta-data',
            'https://[::1]/themes/',
            'https://[::1]/team/themes.git',
            'https://[::ffff:127.0.0.1]/team/themes.git',
            'https://[2002:7f00:0001::1]/team/themes.git',
            'https://metadata.google.internal/computeMetadata/v1',
            'https://0.0.0.0/themes/',
            # Non-canonical numeric IPv4 & percent-encoded host bypasses
            'https://2130706433/team/themes.git',
            'https://0x7f000001/team/themes.git',
            'https://0177.0.0.1/team/themes.git',
            'https://127.1/team/themes.git',
            'https://127.0.1/themes/',
            'https://%31%32%37.0.0.1/team/themes.git',
            # Bad port & traversal on https-raw
            'https://themes.example.com:99999/catalog/',
            'https://themes.example.com/a/../secret/',
        )
        for bad in bad_urls:
            with self.subTest(url=bad), self.assertRaises(ValueError):
                normalize_theme_repository_spec(bad)

        # Valid Git (public + enterprise RFC1918 LAN) & HTTPS URLs accepted cleanly
        git_spec = normalize_theme_repository_spec('https://git.example.com/team/themes.git#main:skins')
        self.assertEqual(git_spec['transport'], 'git')
        lan_spec = normalize_theme_repository_spec('https://10.10.20.5/team/themes.git#main')
        self.assertEqual(lan_spec['transport'], 'git')
        ssh_spec = normalize_theme_repository_spec('ssh://git@git.corp.internal/team/themes.git#:skins')
        self.assertEqual(ssh_spec['ref'], '')
        self.assertEqual(ssh_spec['subdir'], 'skins')
        https_spec = normalize_theme_repository_spec('https://themes.example.com/catalog/')
        self.assertEqual(https_spec['transport'], 'https-raw')

    def test_https_dns_rebinding_pinning_redirects_and_truncated_downloads(self):
        dest = self.root / 'out.json'

        # 1. DNS rebinding: getaddrinfo called ONCE and _PinnedHTTPSConnection connects to that validated IP
        dns_calls = []

        def fake_getaddrinfo(host, port, type=0):
            dns_calls.append((host, port))
            if len(dns_calls) == 1:
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', port))]
            # Second call would rebind to loopback if code re-resolved!
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', port))]

        class FakeResponse:
            def __init__(self, status, headers, chunks):
                self.status = status
                self._headers = headers
                self._chunks = list(chunks)
            def getheader(self, name):
                return self._headers.get(name)
            def read(self, _n):
                return self._chunks.pop(0) if self._chunks else b''

        connected_targets = []
        fake_sock = MagicMock()
        fake_tls_sock = MagicMock()

        def make_fake_socket(family, sock_type):
            s = MagicMock()
            s.connect.side_effect = lambda addr: connected_targets.append((family, addr))
            return s

        fake_ctx = MagicMock()
        fake_ctx.wrap_socket.return_value = fake_tls_sock

        with patch('app.theme_catalog._http_proxy_for', return_value=''), \
                patch('app.theme_catalog.socket.getaddrinfo', side_effect=fake_getaddrinfo), \
                patch('app.theme_catalog.socket.socket', side_effect=make_fake_socket), \
                patch('app.theme_catalog.ssl.create_default_context', return_value=fake_ctx), \
                patch.object(_PinnedHTTPSConnection, 'request', lambda self, *a, **kw: self.connect()), \
                patch.object(_PinnedHTTPSConnection, 'getresponse', return_value=FakeResponse(200, {'Content-Length': '2'}, [b'{}'])):
            fetch_theme_https('https://rebind.example.com/', 'catalog.json', dest, 1024)
        self.assertEqual(dest.read_bytes(), b'{}')
        self.assertEqual(len(dns_calls), 1)
        self.assertEqual(connected_targets, [(socket.AF_INET, ('93.184.216.34', 443))])
        self.assertEqual(fake_ctx.wrap_socket.call_args.kwargs['server_hostname'], 'rebind.example.com')

        # 2. DNS resolving to forbidden loopback/metadata IP blocked on BOTH HTTPS and Git transports
        for bad_ip in ('127.0.0.1', '169.254.169.254', '100.100.100.200', '::1'):
            with self.subTest(bad_ip=bad_ip), patch(
                'app.theme_catalog.socket.getaddrinfo',
                return_value=[(socket.AF_INET6 if ':' in bad_ip else socket.AF_INET, socket.SOCK_STREAM, 6, '', (bad_ip, 443))],
            ):
                with self.assertRaises(ValueError):
                    _check_resolved_ssrf('evil.example.com', 443)
                with self.assertRaises(ValueError):
                    _check_git_ssrf('https://evil.example.com/team/themes.git')

        # 3. Redirect blocked, invalid/negative Content-Length rejected, truncated download rejected
        def run_https_with_response(resp):
            with patch('app.theme_catalog._http_proxy_for', return_value=''), \
                    patch('app.theme_catalog.socket.getaddrinfo', return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 443))]), \
                    patch.object(_PinnedHTTPSConnection, 'request', lambda self, *a, **kw: None), \
                    patch.object(_PinnedHTTPSConnection, 'getresponse', return_value=resp):
                fetch_theme_https('https://themes.example.com/', 'catalog.json', self.root / 'check.json', 1024)

        with self.assertRaisesRegex(OSError, 'Redirect blocked'):
            run_https_with_response(FakeResponse(302, {'Location': 'https://127.0.0.1/'}, []))
        with self.assertRaisesRegex(OSError, 'Invalid Content-Length'):
            run_https_with_response(FakeResponse(200, {'Content-Length': '-5'}, [b'{}']))
        with self.assertRaisesRegex(OSError, 'Invalid Content-Length'):
            run_https_with_response(FakeResponse(200, {'Content-Length': 'abc'}, [b'{}']))
        with self.assertRaisesRegex(OSError, 'Truncated response'):
            run_https_with_response(FakeResponse(200, {'Content-Length': '100'}, [b'partial']))
        self.assertFalse((self.root / 'check.json').exists())

        # 4. HTTPS catalog fetch does NOT mask HTTP 500 as 404 fallback
        store = Store(self.root / 'https-err-profile')
        cat = ThemeCatalogStore(store)
        https_repo = normalize_theme_repository_spec('https://themes.example.com/catalog/')
        with patch('app.theme_catalog.fetch_theme_https', side_effect=OSError('HTTP 500')) as fetcher:
            with self.assertRaisesRegex(OSError, 'HTTP 500'):
                cat._fetch_catalog_file(https_repo, self.root / 'cat.json')
            self.assertEqual(fetcher.call_count, 1)

    def test_catalog_rejects_script_packages_reserved_names_and_builtin_collisions(self):
        for bad_pkg in (
            'themes/evil.qml', 'dist/run.js', 'themes/x.py', '../themes/a.json', 'other/a.json',
            # I8: Windows reserved device names rejected
            'themes/CON.json', 'themes/NUL.zip', 'dist/COM1.zip', 'themes/LPT9/a.json',
        ):
            bad_cat = {
                'format': 'umeko-theme-catalog',
                'version': 1,
                'themes': [{
                    'id': 'custom-one', 'name': 'One', 'base': 'dark', 'version': '1.0.0',
                    'colors': {'bg': '#111111'}, 'package': bad_pkg,
                }],
            }
            with self.subTest(bad_pkg=bad_pkg), self.assertRaises(ValueError):
                validate_theme_catalog(bad_cat)

        with self.assertRaises(ValueError):
            git_install._validate_theme_repo_path('preview/PRN.png')

        with self.assertRaises(ValueError):
            validate_theme_catalog({
                'format': 'umeko-theme-catalog', 'version': 1,
                'themes': [{'id': 'white', 'name': 'Override', 'base': 'white', 'version': '1.0.0', 'colors': {'bg': '#FFFFFF'}}],
            })

        # Verify git_install._command disables HTTP redirects when follow_redirects=False
        cmd = git_install._command('git', self.root, ['fetch'], follow_redirects=False)
        self.assertIn('http.followRedirects=false', cmd)


class RealBareGitThemeRepoTests(unittest.TestCase):
    """End-to-end multi-repo Git theme catalog tests using real local bare Git repositories."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='umeko-theme-git-')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.profile_dir = self.base / 'profile'
        self.store = Store(self.profile_dir)
        self.catalog = ThemeCatalogStore(self.store)

        self.bare = self.base / 'theme-repo.git'
        self.work = self.base / 'work'
        _git('init', '--bare', str(self.bare))
        _git('-C', str(self.bare), 'config', 'uploadpack.allowFilter', 'true')
        _git('init', str(self.work))
        for k, v in (('user.email', 'tests@example.invalid'), ('user.name', 'Theme Tests')):
            _git('-C', str(self.work), 'config', k, v)

        self.preview_src = _make_png(self.base / 'preview.png', 160, 100, 0xFF1E3A5F)
        self.wallpaper_src = _make_png(self.base / 'wallpaper.png', 200, 120, 0xFF0E2238)

        self._commit_repo_version('1.0.0', bg='#102030', accent='#38BDF8', radius=1.2)
        _git('-C', str(self.work), 'branch', '-M', 'main')
        _git('-C', str(self.work), 'remote', 'add', 'origin', str(self.bare))
        _git('-C', str(self.work), 'push', '-q', 'origin', 'main')

        self.ssh_shim = self.base / 'git-ssh-shim.py'
        self.ssh_shim.write_text(
            'import os, subprocess, sys\n'
            'path = os.environ["UMEKO_TEST_GIT_SOURCE"]\n'
            'sys.exit(subprocess.call(["git", "upload-pack", path]))\n',
            encoding='utf-8',
        )

    def _commit_repo_version(self, version: str, *, bg: str, accent: str, radius: float):
        (self.work / 'preview').mkdir(exist_ok=True)
        (self.work / 'themes').mkdir(exist_ok=True)
        (self.work / 'preview' / 'ocean-glass.png').write_bytes(self.preview_src.read_bytes())

        ocean_theme = {
            'format': 'umeko-theme',
            'version': 2,
            'id': 'ocean-glass',
            'name': '深海晴蓝',
            'englishName': 'Ocean Glass',
            'author': 'Community Designer',
            'skinVersion': version,
            'description': 'Real Git bare repo skin package',
            'tags': ['dark', 'ocean'],
            'base': 'dark',
            'preview': 'preview.png',
            'colors': {
                'bg': bg, 'sidebar': '#0B1622', 'surface': '#16283B',
                'ink': '#EEF6FF', 'muted': '#9BB5CE', 'accent': accent,
                'button': accent, 'buttonText': '#061522',
            },
            'tokens': {
                'radiusScale': radius, 'surfaceStyle': 'soft', 'density': 'compact', 'sidebarOpacity': 0.95,
            },
            'variants': {
                'dark': {'bg': bg, 'ink': '#EEF6FF'},
                'light': {'bg': '#F1F7FC', 'ink': '#0F2238'},
            },
        }
        ocean_zip = _zip_bytes({
            'ocean-glass.umeko-theme.json': json.dumps(ocean_theme, ensure_ascii=False),
            'preview.png': self.preview_src.read_bytes(),
            'wallpaper.png': self.wallpaper_src.read_bytes(),
            'wallpaper.json': json.dumps({'mode': 'fit', 'opacity': 22}),
        })
        (self.work / 'themes' / 'ocean-glass.zip').write_bytes(ocean_zip)

        solar_theme = {
            'format': 'umeko-theme',
            'version': 1,
            'id': 'solar-paper',
            'name': '日光暖纸',
            'englishName': 'Solar Paper',
            'author': 'Community Designer',
            'skinVersion': version,
            'base': 'light',
            'colors': {'bg': '#FDF6E3', 'ink': '#2B2B2B', 'accent': '#B58900'},
        }
        solar_bytes = json.dumps(solar_theme, ensure_ascii=False).encode('utf-8')
        (self.work / 'themes' / 'solar-paper.umeko-theme.json').write_bytes(solar_bytes)

        # Colliding ID with built-in official 'paper-ink' at an older version (tests I1 cross-repo isolation!)
        colliding_theme = {
            'format': 'umeko-theme', 'version': 1, 'id': 'paper-ink', 'name': 'Other Paper',
            'base': 'light', 'colors': {'bg': '#FFFDF5', 'ink': '#1F1B16'},
        }
        (self.work / 'evil.qml').write_text('import QtQuick; Item {}', encoding='utf-8')

        catalog_data = {
            'format': 'umeko-theme-catalog',
            'version': 1,
            'repository': {'name': 'Community Skin Lab', 'description': 'Pure-data UI themes'},
            'themes': [
                {
                    'id': 'ocean-glass',
                    'name': '深海晴蓝',
                    'englishName': 'Ocean Glass',
                    'author': 'Community Designer',
                    'version': version,
                    'description': 'Real Git bare repo skin package',
                    'base': 'dark',
                    'tags': ['dark', 'ocean'],
                    'colors': ocean_theme['colors'],
                    'tokens': ocean_theme['tokens'],
                    'variants': ocean_theme['variants'],
                    'preview': 'preview/ocean-glass.png',
                    'package': 'themes/ocean-glass.zip',
                    'bytes': len(ocean_zip),
                    'sha256': hashlib.sha256(ocean_zip).hexdigest(),
                },
                {
                    'id': 'solar-paper',
                    'name': '日光暖纸',
                    'englishName': 'Solar Paper',
                    'author': 'Community Designer',
                    'version': version,
                    'description': 'Standalone JSON skin in Git repo',
                    'base': 'light',
                    'tags': ['light', 'warm'],
                    'colors': solar_theme['colors'],
                    'package': 'themes/solar-paper.umeko-theme.json',
                    'bytes': len(solar_bytes),
                    'sha256': hashlib.sha256(solar_bytes).hexdigest(),
                },
                {
                    'id': 'paper-ink',
                    'name': 'Other Paper',
                    'version': '0.5.0',
                    'base': 'light',
                    'colors': colliding_theme['colors'],
                },
            ],
        }
        (self.work / 'catalog.json').write_text(json.dumps(catalog_data, ensure_ascii=False, indent=2), encoding='utf-8')
        _git('-C', str(self.work), 'add', '.')
        _git('-C', str(self.work), 'commit', '-qm', f'release {version}')

    def _local_git_transport(self):
        real_env = git_install._environment

        def test_env(url, global_config, template_dir):
            env = real_env(url, global_config, template_dir)
            env['GIT_SSH_COMMAND'] = f'"{Path(sys.executable).as_posix()}" "{self.ssh_shim.as_posix()}"'
            env['GIT_SSH_VARIANT'] = 'ssh'
            env['UMEKO_TEST_GIT_SOURCE'] = str(self.bare)
            return env

        return patch.object(git_install, '_environment', side_effect=test_env)

    def test_add_toggle_browse_install_update_collision_and_remove_real_git_repo(self):
        cancel = Event()
        repo_url = 'ssh://git@themes.example.invalid/team/umeko-themes.git#main'
        with self._local_git_transport():
            spec, parsed = self.catalog.add_repository(repo_url, '', cancel=cancel)
            self.assertEqual(spec['transport'], 'git')
            self.assertEqual(spec['name'], 'Community Skin Lab')
            self.assertEqual(len(parsed['themes']), 3)

            # B2: Public repositories() omits raw url/rawBase, only exposes displayUrl
            pub_repos = self.catalog.repositories()
            for r in pub_repos:
                self.assertNotIn('url', r)
                self.assertNotIn('rawBase', r)
                self.assertIn('displayUrl', r)

            # I8: Empty-ref subdir repo_id remains identical across reload!
            subdir_spec = normalize_theme_repository_spec('ssh://git@themes.example.invalid/team/sub.git#:packs')
            self.store.data['themeRepositories'].append({
                'id': subdir_spec['id'], 'name': subdir_spec['name'], 'url': subdir_spec['url'],
                'ref': '', 'subdir': 'packs', 'displayUrl': subdir_spec['displayUrl'],
                'transport': 'git', 'enabled': True,
            })
            self.store.save()
            reloaded_store = Store(self.profile_dir)
            reloaded = ThemeCatalogStore(reloaded_store)
            self.assertTrue(any(r['id'] == subdir_spec['id'] for r in reloaded.repositories()))
            reloaded.remove_repository(subdir_spec['id'])

            # Merged items include official + custom repo, with re-encoded cached local .png preview
            items = reloaded.list_catalog_items([], 'white')
            ocean = next(item for item in items if item['id'] == 'ocean-glass')
            self.assertEqual(ocean['repoId'], spec['id'])
            self.assertTrue(ocean['previewUrl'].startswith('file:///') and ocean['previewUrl'].endswith('.png'))
            self.assertTrue(ocean['hasVariants'])

            # I1: Cross-repo ID collision ('paper-ink' installed from official MUST NOT show active/updateAvailable on custom repo!)
            official_paper = next(i for i in items if i['id'] == 'paper-ink' and i['repoId'] == OFFICIAL_THEME_REPO_ID)
            reloaded.record_installed('paper-ink', repo_id=OFFICIAL_THEME_REPO_ID, version=official_paper['version'], sha256=official_paper['sha256'])
            collision_items = reloaded.list_catalog_items([{'id': 'custom:paper-ink', 'skinVersion': '1.0.0'}], 'custom:paper-ink')
            off_row = next(i for i in collision_items if i['id'] == 'paper-ink' and i['repoId'] == OFFICIAL_THEME_REPO_ID)
            cust_row = next(i for i in collision_items if i['id'] == 'paper-ink' and i['repoId'] == spec['id'])
            self.assertTrue(off_row['installed'] and off_row['active'] and not off_row['updateAvailable'])
            self.assertFalse(cust_row['installed'] or cust_row['active'] or cust_row['updateAvailable'])
            reloaded.forget_installed('paper-ink')

            # Toggle custom repo off -> hidden from merged list; toggle back on -> visible
            reloaded.toggle_repository(spec['id'], False)
            self.assertFalse(any(i['id'] == 'ocean-glass' for i in reloaded.list_catalog_items([], 'white')))
            reloaded.toggle_repository(spec['id'], True)
            self.assertTrue(any(i['id'] == 'ocean-glass' for i in reloaded.list_catalog_items([], 'white')))

            # Prepare install v1.0.0 ZIP from real bare Git repo
            staged = reloaded.prepare_install(spec['id'], 'ocean-glass', cancel=cancel)
            try:
                self.assertEqual(staged['theme']['id'], 'ocean-glass')
                self.assertEqual(staged['theme']['colors']['bg'], '#102030')
                self.assertEqual(staged['theme']['tokens']['radiusScale'], 1.2)
                self.assertIsNotNone(staged['preview'])
                self.assertIsNotNone(staged['wallpaper'])
                self.assertEqual(staged['wallpaper_config']['opacity'], 22)
                reloaded.save_theme_assets(
                    'ocean-glass',
                    preview_source=staged['preview'][1],
                    wallpaper_source=staged['wallpaper'][1],
                    wallpaper_config=staged['wallpaper_config'],
                    replace=True,
                )
                reloaded.record_installed('ocean-glass', repo_id=spec['id'], version='1.0.0', sha256=staged['sha256'])
                installed_list = [dict(staged['theme'], id='custom:ocean-glass')]
            finally:
                if staged['preview']:
                    staged['preview'][0].cleanup()
                if staged['wallpaper']:
                    staged['wallpaper'][0].cleanup()

            # I2: Overwriting assets with preview-only prunes stale wallpaper & wallpaper.json cleanly!
            self.assertIsNotNone(reloaded.theme_asset_info('ocean-glass')['wallpaperPath'])
            reloaded.save_theme_assets('ocean-glass', preview_source=self.preview_src, wallpaper_source=None, replace=True)
            info_after = reloaded.theme_asset_info('ocean-glass')
            self.assertIsNotNone(info_after['previewPath'])
            self.assertIsNone(info_after['wallpaperPath'])
            self.assertIsNone(info_after['wallpaperConfig'])

            # Standalone JSON package install from the same Git repo
            staged_json = reloaded.prepare_install(spec['id'], 'solar-paper', cancel=cancel)
            self.assertEqual(staged_json['theme']['id'], 'solar-paper')
            self.assertIsNone(staged_json['wallpaper'])

            # Push v1.1.0 to the bare Git repo -> refresh -> updateAvailable becomes True!
            self._commit_repo_version('1.1.0', bg='#0D2B3E', accent='#67E8F9', radius=1.35)
            _git('-C', str(self.work), 'push', '-q', 'origin', 'main')
            reloaded.refresh_repository(spec['id'], cancel=cancel)
            updated_items = reloaded.list_catalog_items(installed_list, 'custom:ocean-glass')
            ocean_after = next(i for i in updated_items if i['id'] == 'ocean-glass')
            self.assertTrue(ocean_after['installed'] and ocean_after['active'] and ocean_after['updateAvailable'])
            self.assertEqual(ocean_after['version'], '1.1.0')

            # B1: Remove-vs-refresh race: commit_refreshed_repository after remove_repository MUST NOT resurrect repo!
            snap = reloaded.get_repository(spec['id'])
            rid, parsed_snap, synced_at = reloaded.fetch_repository_snapshot(snap, cancel=cancel)
            reloaded.remove_repository(spec['id'])
            self.assertFalse(reloaded.commit_refreshed_repository(rid, parsed_snap, synced_at))
            self.assertEqual(len(reloaded.repositories()), 1)
            self.assertFalse(reloaded._repo_cache_dir(spec['id']).exists())

            with self.assertRaises(ValueError):
                reloaded.remove_repository(OFFICIAL_THEME_REPO_ID)

    def test_fetch_theme_repo_files_blocks_script_paths_on_real_repo(self):
        with self._local_git_transport():
            with self.assertRaises(ValueError):
                git_install.fetch_theme_repo_files(
                    'ssh://git@themes.example.invalid/team/umeko-themes.git#main',
                    {'evil.qml': (self.base / 'out.qml', 1024)},
                    parent=self.base,
                )


class ExportImportThreadingAndControlTests(unittest.TestCase):
    """Export/re-import round-trip, main-thread Store.save(), B5 rollback, I4/I5/I6 checks."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='umeko-theme-rt-')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()

    def test_export_zip_and_json_roundtrip_and_symlink_unc_rejection(self):
        preview_src = _make_png(self.base / 'pv.png', 120, 80, 0xFF335577)
        wallpaper_src = _make_png(self.base / 'wp.png', 160, 100, 0xFF223344)

        theme = normalize_theme({
            'format': 'umeko-theme',
            'version': 2,
            'id': 'atelier-rose',
            'name': '玫瑰画室',
            'englishName': 'Atelier Rose',
            'author': 'Theme Author',
            'skinVersion': '2.1.0',
            'description': 'Exportable pure-data skin with wallpaper and preview',
            'tags': ['light', 'soft'],
            'base': 'light',
            'colors': {
                'bg': '#FFF9FA', 'sidebar': '#F8ECF0', 'surface': '#FFFFFF',
                'ink': '#261820', 'accent': '#A62B5C', 'button': '#A62B5C', 'buttonText': '#FFFFFF',
            },
            'tokens': {
                'radiusScale': 1.3, 'surfaceStyle': 'tinted', 'density': 'comfortable',
                'sidebarOpacity': 0.94, 'fontFamily': 'Segoe UI',
            },
            'variants': {
                'light': {'bg': '#FFF9FA', 'ink': '#261820'},
                'dark': {'bg': '#1E151B', 'ink': '#F9EDF2'},
            },
        })

        # I5: Export rejects UNC path and symlink ancestor BEFORE mkdir!
        with self.assertRaises(ValueError):
            export_theme_package(theme, Path('\\\\server\\share\\atelier.zip'))
        nested_dest = self.base / 'fake-link-parent' / 'sub' / 'atelier.zip'
        with patch('app.theme_packages._is_link', side_effect=lambda p: p == self.base / 'fake-link-parent'):
            with self.assertRaises(ValueError):
                export_theme_package(theme, nested_dest)
        self.assertFalse((self.base / 'fake-link-parent').exists())

        zip_out = self.base / 'atelier-rose.zip'
        export_theme_package(
            theme, zip_out,
            preview_path=preview_src,
            wallpaper_path=wallpaper_src,
            wallpaper_config={'mode': 'fit', 'opacity': 26},
        )
        self.assertTrue(zip_out.is_file())
        with ZipFile(zip_out) as zf:
            names = sorted(zf.namelist())
            self.assertEqual(names, ['atelier-rose.umeko-theme.json', 'preview.png', 'wallpaper.json', 'wallpaper.png'])
            self.assertTrue(all('/' not in n and '\\' not in n for n in names))

        fresh_stage = self.base / 'fresh-profile' / 'staging'
        unpacked = unpack_theme_package(zip_out, fresh_stage)
        try:
            self.assertEqual(unpacked['theme']['id'], 'atelier-rose')
            self.assertEqual(unpacked['theme']['tokens'], theme['tokens'])
            self.assertEqual(unpacked['theme']['colors'], theme['colors'])
            self.assertEqual(unpacked['theme']['variants'], theme['variants'])
            self.assertEqual(unpacked['theme']['author'], 'Theme Author')
            self.assertEqual(unpacked['theme']['skinVersion'], '2.1.0')
            self.assertIsNotNone(unpacked['preview'])
            self.assertIsNotNone(unpacked['wallpaper'])
            self.assertEqual(unpacked['wallpaper_config']['mode'], 'fit')
            self.assertEqual(unpacked['wallpaper_config']['opacity'], 26)
        finally:
            if unpacked['preview']:
                unpacked['preview'][0].cleanup()
            if unpacked['wallpaper']:
                unpacked['wallpaper'][0].cleanup()

        json_out = self.base / 'atelier-rose.umeko-theme.json'
        export_theme_package(theme, json_out)
        reimported_json = read_theme(json_out)
        self.assertEqual(reimported_json['tokens'], theme['tokens'])
        self.assertEqual(reimported_json['colors'], theme['colors'])
        self.assertEqual(reimported_json['variants'], theme['variants'])
        self.assertNotIn('preview', reimported_json)

    def test_native_window_chrome_updates_on_controller_changed_and_variant_switch(self):
        class FakeWindow(QObject):
            def installEventFilter(self, _f): pass

        class FakeController(QObject):
            changed = Signal()
            appearanceChanged = Signal()
            def __init__(self):
                super().__init__()
                self.themeStyle = {'base': 'dark', 'activeVariant': 'dark'}
                self.config = {'theme': 'custom:midnight-slate'}

        win = FakeWindow()
        ctrl = FakeController()
        applied_dark = []
        with patch('app.window_chrome._configure_windows_dwm', side_effect=lambda _w, dark=False: applied_dark.append(dark)), \
                patch('app.window_chrome.sys.platform', 'win32'):
            chrome = NativeWindowChrome(win, ctrl)
            self.assertEqual(applied_dark[-1], True)
            # Switching variant to light emits changed -> DWM dark updates to False!
            ctrl.themeStyle = {'base': 'dark', 'activeVariant': 'light'}
            ctrl.changed.emit()
            self.assertEqual(applied_dark[-1], False)
            # Duplicate emit with same dark state is a no-op
            count_before = len(applied_dark)
            ctrl.changed.emit()
            self.assertEqual(len(applied_dark), count_before)

    def test_controller_threading_b5_rollback_i2_i4_i5_and_umeko_control(self):
        from main import create_application
        import shiboken6

        profile = self.base / 'ctrl-profile'
        env_keys = (
            'UMEKO_DATA_DIR', 'PI_CODING_AGENT_DIR', 'UMEKO_LANGUAGE',
            'QT_QPA_PLATFORM', 'QT_QUICK_BACKEND', 'UMEKO_PET_TEST_MUTE',
        )
        env_backup = {k: os.environ.get(k) for k in env_keys}
        os.environ.update(
            UMEKO_DATA_DIR=str(profile),
            PI_CODING_AGENT_DIR=str(profile / 'agent'),
            UMEKO_LANGUAGE='zh',
            QT_QPA_PLATFORM='offscreen',
            QT_QUICK_BACKEND='software',
            UMEKO_PET_TEST_MUTE='1',
        )
        try:
            app, engine, backend = create_application()
            try:
                ctrl = backend._umeko_control
                main_tid = threading.get_ident()

                # B1: Verify addRepository runs Store.save() EXCLUSIVELY on the Qt main thread!
                save_threads = []
                real_save = backend.store.save

                def spy_save():
                    save_threads.append(threading.get_ident())
                    return real_save()

                fake_spec = normalize_theme_repository_spec('https://themes.example.com/catalog/', 'MainThreadRepo')
                fake_parsed = {
                    'version': 1,
                    'repository': {'name': 'MainThreadRepo'},
                    'themes': [{
                        'id': 'mt-skin', 'name': 'MT Skin', 'englishName': 'MT Skin', 'author': 'Test',
                        'version': '1.0.0', 'description': 'Test', 'base': 'light',
                        'colors': {'bg': '#FFFFFF', 'ink': '#111111'}, 'tokens': {}, 'variants': {},
                        'tags': [], 'preview': '', 'package': '', 'bytes': 100, 'sha256': '',
                        'inlineTheme': normalize_theme({
                            'format': 'umeko-theme', 'version': 1, 'id': 'mt-skin',
                            'name': 'MT Skin', 'base': 'light', 'colors': {'bg': '#FFFFFF', 'ink': '#111111'},
                        }),
                    }],
                }
                with patch.object(backend.store, 'save', side_effect=spy_save), \
                        patch.object(backend.themeMarketplace.catalog, 'probe_repository', return_value=(fake_spec, fake_parsed, '2026-12-25T00:00:00+00:00')):
                    backend.themeMarketplace.addRepository('MainThreadRepo', 'https://themes.example.com/catalog/')
                    for _ in range(150):
                        QTest.qWait(20)
                        if not backend.themeMarketplace.state['repoBusy']:
                            break
                self.assertTrue(save_threads)
                self.assertTrue(all(tid == main_tid for tid in save_threads), f'Off-main-thread Store.save: {save_threads} vs {main_tid}')
                backend.themeMarketplace.removeRepository(fake_spec['id'])

                # B2: themes.repos exposes displayUrl only, no raw url/rawBase
                repos_res = ctrl.execute({'operation': 'themes.repos'})
                self.assertTrue(repos_res['ok'])
                self.assertEqual(repos_res['repositories'][0]['id'], OFFICIAL_THEME_REPO_ID)
                self.assertNotIn('url', repos_res['repositories'][0])

                cat_res = ctrl.execute({'operation': 'themes.catalog'})
                self.assertTrue(cat_res['ok'])
                self.assertGreaterEqual(len(cat_res['items']), 8)

                # Install two paired-variant skins (midnight-slate + nordic-frost) & verify I4 variant reset on switch!
                for skin_id in ('midnight-slate', 'nordic-frost'):
                    inst = ctrl.execute({'operation': 'themes.installFromCatalog', 'arguments': {'id': skin_id, 'repoId': 'official'}})
                    self.assertTrue(inst['ok'] and inst['status'] == 'accepted')
                    for _ in range(150):
                        QTest.qWait(20)
                        job = ctrl.execute({'operation': 'jobs.get', 'arguments': {'id': inst['jobId']}})['jobs'][0]
                        if job['status'] in ('done', 'failed'):
                            self.assertEqual(job['status'], 'done', job)
                            break

                backend.setTheme('custom:midnight-slate')
                backend.setThemeVariant('light')
                self.assertFalse(backend.config['dark'])
                self.assertEqual(backend.themeStyle['activeVariant'], 'light')
                # Switching to nordic-frost MUST reset themeVariant to '' (default dark), not carry over 'light'!
                backend.setTheme('custom:nordic-frost')
                self.assertEqual(Store(profile).data['themeVariant'], '')
                self.assertTrue(backend.config['dark'])
                self.assertNotIn('activeVariant', backend.themeStyle)

                # B5: Failed async wallpaper-skin install keeps _installing_key busy until finish AND preserves existing theme-assets!
                existing_pv = _make_png(self.base / 'existing-pv.png', 60, 60, 0xFF112233)
                backend.themeMarketplace.catalog.save_theme_assets('midnight-slate', preview_source=existing_pv, replace=True)
                old_bytes = backend.themeMarketplace.catalog.theme_asset_info('midnight-slate')['previewPath'].read_bytes()

                wp_stage_dir = tempfile.TemporaryDirectory(dir=self.base)
                wp_img = _make_png(Path(wp_stage_dir.name) / 'wp.png', 80, 80, 0xFF445566)
                pv_stage_dir = tempfile.TemporaryDirectory(dir=self.base)
                pv_img = _make_png(Path(pv_stage_dir.name) / 'pv.png', 80, 80, 0xFF778899)
                staged_fail = {
                    'theme': normalize_theme({
                        'format': 'umeko-theme', 'version': 1, 'id': 'midnight-slate',
                        'name': 'Fail Test', 'base': 'dark', 'colors': {'bg': '#101010'},
                    }),
                    'preview': (pv_stage_dir, pv_img, 'preview.png'),
                    'wallpaper': (wp_stage_dir, wp_img, 'wallpaper.png'),
                    'wallpaper_config': {'mode': 'fill', 'opacity': 20},
                    'repo_id': 'official',
                    'version': '2.0.0',
                    'sha256': 'a' * 64,
                }
                deferred = []

                def fake_prepare_replacement(prepare, finish, theme_config):
                    deferred.append(finish)

                try:
                    backend.themeMarketplace._installing_key = 'official:midnight-slate'
                    with patch.object(backend.chatWallpaper, 'prepare_replacement', side_effect=fake_prepare_replacement):
                        backend.themeMarketplace._commit_staged_install(staged_fail)
                        # Still busy while wallpaper replacement is in flight!
                        self.assertEqual(backend.themeMarketplace._installing_key, 'official:midnight-slate')
                        self.assertEqual(len(deferred), 1)
                        # Existing assets untouched before commit completes!
                        self.assertEqual(
                            backend.themeMarketplace.catalog.theme_asset_info('midnight-slate')['previewPath'].read_bytes(),
                            old_bytes,
                        )
                        # Fail the replacement -> _installing_key clears and old preview asset is STILL intact!
                        deferred[0]('Simulated wallpaper write failure')
                finally:
                    wp_stage_dir.cleanup()
                    pv_stage_dir.cleanup()
                self.assertEqual(backend.themeMarketplace._installing_key, '')
                self.assertEqual(
                    backend.themeMarketplace.catalog.theme_asset_info('midnight-slate')['previewPath'].read_bytes(),
                    old_bytes,
                )

                # I2: Local JSON overwrite clears stale theme-assets & catalog provenance
                local_json = self.base / 'midnight-slate.umeko-theme.json'
                local_json.write_text(json.dumps({
                    'format': 'umeko-theme', 'version': 1, 'id': 'midnight-slate',
                    'name': 'Local Override', 'base': 'dark', 'colors': {'bg': '#121212'},
                }), encoding='utf-8')
                self.assertTrue(backend.importTheme(str(local_json)))
                self.assertIsNone(backend.themeMarketplace.catalog.theme_asset_info('midnight-slate')['previewPath'])
                self.assertNotIn('midnight-slate', backend.themeMarketplace.catalog._load_installed_meta())

                # I5: themes.export rejects relative paths, UNC paths, and symlink paths without dereferencing
                self.assertFalse(ctrl.execute({'operation': 'themes.export', 'arguments': {'id': 'custom:midnight-slate', 'path': 'relative.zip'}})['ok'])
                self.assertFalse(ctrl.execute({'operation': 'themes.export', 'arguments': {'id': 'custom:midnight-slate', 'path': '\\\\server\\share\\x.zip'}})['ok'])
                sym_target = self.base / 'sym-export.zip'
                with patch('app.theme_packages._is_link', side_effect=lambda p: p == sym_target):
                    self.assertFalse(ctrl.execute({'operation': 'themes.export', 'arguments': {'id': 'custom:midnight-slate', 'path': str(sym_target)}})['ok'])

                # Minor: Exporting a wallpaper-less skin does NOT bundle user's unrelated personal chatWallpaper!
                personal_wp = _make_png(self.base / 'personal-wp.png', 100, 100, 0xFF993311)
                wp_res = ctrl.execute({'operation': 'wallpaper.set', 'arguments': {'path': str(personal_wp)}})
                self.assertTrue(wp_res['ok'])
                for _ in range(100):
                    QTest.qWait(20)
                    j = ctrl.execute({'operation': 'jobs.get', 'arguments': {'id': wp_res['jobId']}})['jobs'][0]
                    if j['status'] in ('done', 'failed'):
                        self.assertEqual(j['status'], 'done')
                        break
                exported_zip = self.base / 'exported-slate.zip'
                exp_res = ctrl.execute({'operation': 'themes.export', 'arguments': {'id': 'custom:midnight-slate', 'path': str(exported_zip)}})
                self.assertTrue(exp_res['ok'], exp_res)
                with ZipFile(exported_zip) as zf:
                    self.assertEqual(zf.namelist(), ['midnight-slate.umeko-theme.json'])

                # Clean uninstall
                self.assertTrue(ctrl.execute({'operation': 'themes.remove', 'arguments': {'id': 'custom:midnight-slate'}})['ok'])
                self.assertTrue(ctrl.execute({'operation': 'themes.remove', 'arguments': {'id': 'custom:nordic-frost'}})['ok'])
                self.assertEqual(Store(profile).data['themes'], [])
            finally:
                backend.close()
                shiboken6.delete(engine)
                app.processEvents()
        finally:
            for k, v in env_backup.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


if __name__ == '__main__':
    unittest.main()
